"""Public static renders shared by deck workers and individual card replies."""
from concurrent.futures import ThreadPoolExecutor, wait
import hashlib
import io
import os
import re
import tempfile
import time
from pathlib import Path

import requests
import urllib3
from filelock import FileLock, Timeout
from PIL import Image

from db.config import FOLDER
from framework.http_session import get_http_session

_BASE = "https://api.hs-manacost.ru/v1/renders"
_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="hq")
_BUDGET = 3.0
_QUOTA = 512 * 1024 * 1024
_ID = re.compile(r"[a-zA-Z0-9_-]{1,100}")


def _fetch(card_id):
    # No Arena credentials, metadata round trip or retries on the render path.
    deadline = time.monotonic() + _BUDGET
    with get_http_session().get(
        f"{_BASE}/{card_id}/normal_512.webp",
        timeout=(1, 3), stream=True, allow_redirects=False,
    ) as response:
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise requests.HTTPError(str(response.status_code))
        data = bytearray()
        # read1 returns after one socket read, even for trickling bodies.
        while chunk := response.raw.read1(8192, decode_content=True):
            if time.monotonic() > deadline:
                raise requests.Timeout()
            data.extend(chunk)
            if len(data) > 2_000_000:
                return None
        return bytes(data)


def _write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)


def _fresh(path, seconds):
    try:
        return time.time() - path.stat().st_mtime < seconds
    except OSError:
        return False


def _lock(root, key):
    # Fixed stripes bound the number of lock files. Never unlink a live inode.
    stripe = hashlib.sha256(key.encode()).hexdigest()[:2]
    return FileLock(str(root / f".stripe-{stripe}.lock"))


def _cached(root, key):
    try:
        digest = (root / f"{key}.sha256").read_bytes()
        if len(digest) == 32:
            path = root / f"{key}.{digest.hex()}.webp"
            if hashlib.sha256(path.read_bytes()).digest() == digest:
                return path
    except OSError:
        pass
    return None


def _prune(root):
    try:
        with FileLock(str(root / ".cleanup.lock"), timeout=0):
            if _fresh(root / ".sweep", 300):
                return
            entries = []
            for path in root.iterdir():
                if path.suffix not in {".webp", ".miss", ".sha256"}:
                    continue
                stat = path.stat()
                entries.append((max(stat.st_atime, stat.st_mtime), path, stat.st_size))
            total = sum(size for _, _, size in entries)
            for stamp, path, size in sorted(entries):
                age = time.time() - stamp
                if age < 300 or (age < 30 * 86400 and total <= _QUOTA
                                 and path.suffix != ".miss"):
                    continue
                try:
                    with _lock(root, path.name.split(".")[0]).acquire(timeout=0):
                        current = path.stat()
                        if max(current.st_atime, current.st_mtime) == stamp:
                            path.unlink()
                            total -= size
                except (OSError, Timeout):
                    continue
            (root / ".sweep").touch()
    except (OSError, Timeout):
        pass


def _resolve(root, key, deadline):
    pointer = root / f"{key}.sha256"
    miss = root / f"{key}.miss"
    pause = root / ".outage"
    stale = None
    try:
        with _lock(root, key).acquire(timeout=max(0, deadline - time.monotonic())):
            stale = _cached(root, key)
            if stale and time.time() - stale.stat().st_atime > 60:
                # Preserve mtime (part of the native cache key) on hits.
                stat = stale.stat()
                os.utime(stale, ns=(time.time_ns(), stat.st_mtime_ns))
            if stale and _fresh(pointer, 86400):
                return stale, False
            if _fresh(miss, 300) or _fresh(pause, 15) or time.monotonic() >= deadline:
                return stale, stale is not None
            try:
                data = _fetch(key)
            except (requests.RequestException, urllib3.exceptions.HTTPError, OSError):
                pause.touch()
                return stale, stale is not None
            if data:
                try:
                    with Image.open(io.BytesIO(data), formats=["WEBP"]) as source:
                        if (source.width == 512 and 512 < source.height <= 1024
                                and not source.is_animated and source.getbbox()):
                            digest = hashlib.sha256(data).digest()
                            image = root / f"{key}.{digest.hex()}.webp"
                            if image != stale:
                                _write(image, data)
                            _write(pointer, digest)
                            return image, False
                except (OSError, ValueError, Image.DecompressionBombError):
                    pass
            _write(miss, b"")
    except (OSError, Timeout):
        pass
    return stale, stale is not None


def render_paths(ids, *, stale_ids=None):
    """Bound caller latency even if an HTTP read trickles past its timeout."""
    deadline = time.monotonic() + _BUDGET
    root = Path(FOLDER) / "normal-512"
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        return {}
    jobs = {key: _POOL.submit(_resolve, root, key, deadline) for key in set(ids)
            if _ID.fullmatch(key) and not key.isdigit()}
    if not jobs:
        return {}
    done, pending = wait(jobs.values(), timeout=max(0, deadline - time.monotonic()))
    for job in pending:
        job.cancel()
    if not _fresh(root / ".sweep", 300):
        _POOL.submit(_prune, root)
    paths = {}
    for key, job in jobs.items():
        # A timed-out refresh cannot attest freshness. Keep the verified file
        # usable, but never let it promote the deck to the long-lived cache.
        path, stale = job.result() if job in done else (_cached(root, key), True)
        if path and stale and stale_ids is not None:
            stale_ids.add(key)
        paths[key] = path
    return paths


def render_path(card_id):
    key = str(card_id or "").strip()
    return render_paths([key]).get(key)
