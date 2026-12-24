"""Public static renders shared by deck workers and individual card replies."""
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import suppress
import hashlib
import io
import os
import re
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

import requests
import urllib3
from filelock import FileLock, Timeout
from PIL import Image

from db.config import FOLDER
from deckview.i18n import DEFAULT_LANGUAGE, LANGUAGE_EN, LANGUAGE_RU
from framework.http_session import get_http_session

_BASE = "https://api.hs-manacost.ru/v1/renders"


class _Source(NamedTuple):
    base: str
    folder: str
    budget: float  # Seconds one deck may wait for its pictures.
    pool: ThreadPoolExecutor


# Each language is an independent card set: its own URL, cache folder, threads
# and outage pause, so a slow English source never holds Russian decks back.
_SOURCES = {
    LANGUAGE_RU: _Source(
        _BASE, "normal-512", 3.0, ThreadPoolExecutor(6, thread_name_prefix="hq")
    ),
    # A Russian deck has another source of Russian pictures. An English one would
    # get cards in the wrong language, so a longer wait is the better deal.
    # Callers that hold a web worker ask for a shorter one.
    LANGUAGE_EN: _Source(
        f"{_BASE}/en",
        "normal-512-en",
        8.0,
        ThreadPoolExecutor(6, thread_name_prefix="hq-en"),
    ),
}
_PAUSE = 15
_QUOTA = 512 * 1024 * 1024
_ID = re.compile(r"[a-zA-Z0-9_-]{1,100}")


def _fetch(card_id, source):
    # No Arena credentials, metadata round trip or retries on the render path.
    deadline = time.monotonic() + source.budget
    with get_http_session().get(
        f"{source.base}/{card_id}/normal_512.webp",
        timeout=(1, source.budget), stream=True, allow_redirects=False,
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


def _on_disk(root, key):
    """Return the kept picture and whether it was verified within a day."""
    # Look at the age first: a pointer replaced meanwhile belongs to a newer
    # picture and must not vouch for the one read here.
    verified = _fresh(root / f"{key}.sha256", 86400)
    path = _cached(root, key)
    if path is None:
        return None, False
    stat = path.stat()
    if time.time() - stat.st_atime > 60:
        # Preserve mtime (part of the native cache key) on hits.
        os.utime(path, ns=(time.time_ns(), stat.st_mtime_ns))
    return path, verified


def _ready(root, key):
    """A verified picture, without queueing behind the downloads of others."""
    lock = _lock(root, key)
    try:
        # Many pictures share a lock. The pruner holds one for a moment; whoever
        # holds it longer downloads, and that never breaks a finished picture.
        with suppress(Timeout):
            lock.acquire(timeout=0.05, poll_interval=0.01)
        path, verified = _on_disk(root, key)
        return path if verified else None
    except OSError:
        return None
    finally:
        lock.release()


def _resolve(root, key, deadline, origin):
    pointer = root / f"{key}.sha256"
    miss = root / f"{key}.miss"
    pause = root / ".outage"
    alive = root / ".alive"
    stale = None
    try:
        with _lock(root, key).acquire(timeout=max(0, deadline - time.monotonic())):
            stale, verified = _on_disk(root, key)
            if verified:
                return stale, False
            if _fresh(miss, 300) or _fresh(pause, _PAUSE) or time.monotonic() >= deadline:
                return stale, stale is not None
            try:
                data = _fetch(key, origin)
            except (requests.RequestException, urllib3.exceptions.HTTPError, OSError):
                # One slow picture is not an outage while others still arrive.
                if not _fresh(alive, _PAUSE):
                    pause.touch()
                return stale, stale is not None
            alive.touch()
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


def render_paths(ids, *, stale_ids=None, language=DEFAULT_LANGUAGE, budget=None):
    """Bound caller latency even if an HTTP read trickles past its timeout.

    ``budget`` shortens the wait of this caller. A download that has started
    goes on for the budget of its source, so the next deck finds the picture.
    """
    origin = _SOURCES[language]
    deadline = time.monotonic() + min(origin.budget, budget or origin.budget)
    root = Path(FOLDER) / origin.folder
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError:
        return {}
    paths = {key: _ready(root, key) for key in set(ids)
             if _ID.fullmatch(key) and not key.isdigit()}
    jobs = {key: origin.pool.submit(_resolve, root, key, deadline, origin)
            for key, path in paths.items() if path is None}
    done, pending = wait(jobs.values(), timeout=max(0, deadline - time.monotonic()))
    for job in pending:
        job.cancel()
    if not _fresh(root / ".sweep", 300):
        origin.pool.submit(_prune, root)
    for key, job in jobs.items():
        # A timed-out refresh cannot attest freshness. Keep the verified file
        # usable, but never let it promote the deck to the long-lived cache.
        path, stale = job.result() if job in done else (_cached(root, key), True)
        if path and stale and stale_ids is not None:
            stale_ids.add(key)
        paths[key] = path
    return paths


def warm_renders(ids, *, language):
    """Download pictures that were never cached; return how many are missing.

    Called outside the render path. The first request for a picture can take
    seconds, and an English deck should not show Russian cards meanwhile.
    """
    root = Path(FOLDER) / _SOURCES[language].folder
    wanted = [key for key in dict.fromkeys(ids) if not (root / f"{key}.sha256").is_file()]
    missing = 0
    while wanted:
        batch, wanted = wanted[:12], wanted[12:]
        for attempt in range(3):
            paths = render_paths(batch, language=language)
            batch = [key for key in batch if not paths.get(key)]
            if not batch or not _fresh(root / ".outage", _PAUSE):
                break
            time.sleep(_PAUSE)
        else:
            return missing + len(batch) + len(wanted)  # Really down: try next time.
        missing += len(batch)
    return missing


def render_path(card_id, *, language=DEFAULT_LANGUAGE):
    key = str(card_id or "").strip()
    return render_paths([key], language=language).get(key)
