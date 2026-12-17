import io
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from deckview.integrations import hq_renders as hq, manacost_api
from image_creator import cards_downloader


class HQTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        buf = io.BytesIO()
        Image.new("RGBA", (512, 718), "blue").save(buf, "WEBP")
        self.data = buf.getvalue()
        self.fetch = self.enterContext(patch.object(hq, "_fetch", return_value=self.data))
        self.enterContext(patch.object(hq, "FOLDER", tmp.name))
        self.enterContext(patch.object(hq, "_retry_after", 0))

    def test_singleflight_and_corruption(self):
        with ThreadPoolExecutor(4) as pool:
            paths = list(pool.map(hq.render_path, ["TEST_1"] * 8))
        self.fetch.assert_called_once_with("TEST_1")
        self.assertEqual(paths[0].read_bytes(), self.data)
        paths[0].write_bytes(b"bad")
        self.assertEqual(hq.render_path("TEST_1").read_bytes(), self.data)
        self.assertEqual(self.fetch.call_count, 2)

    def test_missing_invalid_and_negative_cache(self):
        self.fetch.return_value = b"html"
        for key in ["../bad", "123", "TEST_1", "TEST_1"]:
            self.assertIsNone(hq.render_path(key))
        self.fetch.assert_called_once()

    def test_duplicates_and_legacy_fallback(self):
        self.fetch.side_effect = lambda key: self.data if key == "TEST_1" else None
        cards = [{"slug": slug, "cardId": key} for slug, key in
                 [("a", "TEST_1"), ("a-side", "TEST_1"), ("b", "TEST_2")]]
        with patch.object(cards_downloader, "GRequestsDownloader") as legacy:
            paths = cards_downloader.prepare_deck(cards)
            legacy.return_value.process_cards.assert_called_once_with(cards[2:])
        self.assertEqual(paths["a"], paths["a-side"])
        self.assertEqual(self.fetch.call_count, 2)

    def test_outage_stops_remaining_requests(self):
        self.fetch.side_effect = hq.requests.Timeout()
        self.assertIsNone(hq.render_path("TEST_1"))
        self.assertIsNone(hq.render_path("TEST_2"))
        self.fetch.assert_called_once()

    def test_bot_uses_shared_cache_then_arena_for_missing(self):
        hq.render_path("TEST_1")
        self.fetch.return_value = None
        with (
            patch.object(manacost_api, "get_card_with_fallback", return_value={}),
            patch.object(manacost_api, "get_card_image", return_value=b"old") as old,
        ):
            for key, expected in [("TEST_1", self.data), ("TEST_2", b"old")]:
                _, image = manacost_api.get_card_bundle_with_fallback(1, {"cardId": key})
                self.assertEqual(image, expected)
            old.assert_called_once_with("TEST_2", "full")

    def test_expired_direct_url_is_refreshed(self):
        path = hq.render_path("TEST_1")
        import os
        os.utime(path.with_suffix(".sha256"), (0, 0))
        self.assertEqual(hq.render_path("TEST_1"), path)
        self.assertEqual(self.fetch.call_count, 2)
