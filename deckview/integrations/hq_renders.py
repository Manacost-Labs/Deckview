"""Public static renders shared by deck workers and individual card replies."""
import hashlib
import io
import os
import re
import tempfile
import time
from pathlib import Path

import requests
from filelock import FileLock
from PIL import Image

from db.config import FOLDER
from framework.http_session import get_http_session

_BASE = "https://api.hs-manacost.ru/v1/renders"
_retry_after = 0.0


def _fetch(card_id):
    # No Arena credentials, metadata round trip or retries on the render path.
    with get_http_session().get(
        f"{_BASE}/{card_id}/normal_512.webp",
        timeout=(1, 3), stream=True, allow_redirects=False,
    ) as response:
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise requests.HTTPError(str(response.status_code))
        deadline = time.monotonic() + 3
        data = bytearray()
        for chunk in response.iter_content(65536):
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
    return path.is_file() and time.time() - path.stat().st_mtime < seconds


def render_path(card_id):
    """Return a verified WebP or let the caller use its original provider."""
    global _retry_after
    card_id = str(card_id or "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", card_id) or card_id.isdigit():
        return None
    root = Path(FOLDER) / "normal-512"
    image = root / f"{card_id}.webp"
    digest = image.with_suffix(".sha256")
    miss = image.with_suffix(".miss")
    try:
        root.mkdir(parents=True, exist_ok=True)
        with FileLock(str(image) + ".lock", timeout=5):
            if _fresh(digest, 86400) and image.is_file():
                if hashlib.sha256(image.read_bytes()).digest() == digest.read_bytes():
                    return image
            if _fresh(miss, 300) or time.monotonic() < _retry_after:
                return None
            try:
                data = _fetch(card_id)
            except requests.RequestException:
                _retry_after = time.monotonic() + 15
                return None
            if data:
                try:
                    with Image.open(io.BytesIO(data), formats=["WEBP"]) as source:
                        if (
                            source.width == 512
                            and 512 < source.height <= 1024
                            and not source.is_animated
                        ):
                            source.load()
                            if not source.getbbox():
                                _write(miss, b"")
                                return None
                            _write(image, data)
                            _write(digest, hashlib.sha256(data).digest())
                            return image
                except (OSError, ValueError, Image.DecompressionBombError):
                    pass
            _write(miss, b"")
    except OSError:
        pass
    return None
