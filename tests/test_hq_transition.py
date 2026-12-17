"""Non-rendering cache and deadline checks."""
import hashlib
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from deckview.infrastructure import render_cache as cache, telegram_photo_cache as photo
from deckview.integrations import hq_renders as hq


class TransitionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.enterContext(patch.dict(os.environ, {
            "WEB_DATABASE_PATH": str(self.root / "cache.db"),
            "DECKVIEW_RENDER_CACHE_ROOT": str(self.root / "artifacts"),
            "DECKVIEW_RENDER_CACHE_WRITE": "1",
            "DECKVIEW_RENDER_CACHE_READ": "1",
        }))
        self.enterContext(patch.object(hq, "FOLDER", tmp.name))
        self.folder = self.root / "normal-512"
        self.folder.mkdir()
        (self.folder / ".sweep").touch()
        self.redis = Mock()
        self.enterContext(patch.object(photo, "_redis_client", return_value=self.redis))

    def store(self, fallback=False):
        source = self.root / "source.jpg"
        source.write_bytes(b"fixture")
        return cache.store_render_cache(
            deck_code="deck", deck_name="name", source_path=source, cost=1,
            deck_class=None, deck_mode=None, card_dbf_ids=[1], fallback=fallback,
        )

    def test_v2_hit_preserves_file_id_and_v3_wins(self):
        with patch.object(cache, "_KEY_VERSION", 2), patch.dict(
            os.environ, DECKVIEW_CARD_ASSET_VERSION="arena-image-v2"
        ):
            old = self.store()
        hit = cache.lookup_render_cache("deck", "name")
        self.assertEqual(hit["cache_key"], old["cache_key"])
        self.assertEqual(hit["source"], "legacy")
        self.redis.get.return_value = "telegram"
        self.assertEqual(photo.get_telegram_photo_file_id(hit["cache_key"]), "telegram")
        self.redis.get.assert_called_once_with(photo._key(old["cache_key"]))
        current = self.store()
        self.assertEqual(cache.lookup_render_cache("deck", "name")["cache_key"],
                         current["cache_key"])

    def test_fallback_expiry_and_recovery(self):
        old = self.store(True)
        self.assertNotEqual(old["cache_key"], cache.build_render_cache_key("deck", "name"))
        hit = cache.lookup_render_cache("deck", "name")
        self.assertEqual(hit["source"], "fallback")
        remaining = datetime.fromisoformat(hit["expires_at"]) - datetime.now(timezone.utc)
        self.assertTrue(0 < remaining.total_seconds() <= 300)
        photo.store_telegram_photo_file_id(hit["cache_key"], "reserve",
                                           expires_at=hit["expires_at"])
        self.assertTrue(0 < self.redis.setex.call_args.args[1] <= 300)
        self.store()
        self.assertEqual(cache.lookup_render_cache("deck", "name")["source"], "hq")

    def test_verified_stale_and_shared_pause(self):
        data = b"previously checked"
        digest = hashlib.sha256(data).digest()
        path = self.folder / f"A.{digest.hex()}.webp"
        path.write_bytes(data)
        pointer = self.folder / "A.sha256"
        pointer.write_bytes(digest)
        os.utime(pointer, (0, 0))
        with patch.object(hq, "_fetch", side_effect=hq.requests.Timeout) as fetch:
            self.assertEqual(hq.render_path("A"), path)
            path.write_bytes(b"corrupt")
            self.assertIsNone(hq.render_path("A"))
            self.assertIsNone(hq.render_path("B"))
            fetch.assert_called_once()
        os.utime(self.folder / ".outage", (0, 0))
        with patch.object(hq, "_fetch", return_value=data), patch.object(hq.Image, "open") as op:
            image = op.return_value.__enter__.return_value
            image.width, image.height, image.is_animated = 512, 718, False
            self.assertEqual(hq.render_path("A").read_bytes(), data)

    def test_two_decks_share_bounded_workers_and_deadline(self):
        release = threading.Event()

        def slow(key):
            release.wait(2)
            return None

        with ThreadPoolExecutor(6) as pool, patch.object(hq, "_POOL", pool), \
                patch.object(hq, "_BUDGET", 0.1), patch.object(hq, "_fetch", side_effect=slow) as fetch:
            try:
                start = time.monotonic()
                with ThreadPoolExecutor(2) as callers:
                    results = list(callers.map(hq.render_paths, [[f"C{i}" for i in range(40)]] * 2))
                self.assertLess(time.monotonic() - start, 0.8)
                self.assertTrue(0 < fetch.call_count <= 6)
                self.assertTrue(all(len(r) == 40 and not any(r.values()) for r in results))
            finally:
                release.set()

    def test_prune_skips_locked_and_removes_expired(self):
        files = [self.folder / name for name in (".sweep", "A.miss", "B.miss", "C.webp")]
        for path in files:
            path.write_bytes(b"old")
            os.utime(path, (0, 0))
        with hq._lock(self.folder, "A"):
            hq._prune(self.folder)
        self.assertTrue(files[1].exists())
        self.assertFalse(files[2].exists() or files[3].exists())

    def test_deadline_includes_headers(self):
        session = MagicMock()
        response = session.get.return_value.__enter__.return_value
        response.status_code = 200
        response.raw.read1.side_effect = [b"a", b""]
        with patch.object(hq, "get_http_session", return_value=session), \
                patch.object(hq, "time", Mock(monotonic=Mock(side_effect=[1, 5]))):
            with self.assertRaises(hq.requests.Timeout):
                hq._fetch("A")

    def test_unchanged_refresh_preserves_native_cache_key(self):
        with patch.object(hq, "_fetch", side_effect=[b"one", b"one", b"two"]), \
                patch.object(hq.Image, "open") as op:
            image = op.return_value.__enter__.return_value
            image.width, image.height, image.is_animated = 512, 718, False
            first = hq.render_path("A")
            stamp = first.stat().st_mtime_ns
            pointer = self.folder / "A.sha256"
            os.utime(pointer, (0, 0))
            self.assertEqual(hq.render_path("A"), first)
            self.assertEqual(first.stat().st_mtime_ns, stamp)
            os.utime(pointer, (0, 0))
            self.assertNotEqual(hq.render_path("A"), first)
            self.assertEqual(first.read_bytes(), b"one")
