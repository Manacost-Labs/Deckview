import asyncio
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
        self.enterContext(patch.object(hq, "_prune"))

    def test_singleflight_and_corruption(self):
        with ThreadPoolExecutor(4) as pool:
            paths = list(pool.map(hq.render_path, ["TEST_1"] * 8))
        self.fetch.assert_called_once_with("TEST_1", hq._SOURCES["ru"])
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
        self.fetch.side_effect = lambda key, source: self.data if key == "TEST_1" else None
        cards = [{"slug": slug, "cardId": key} for slug, key in
                 [("a", "TEST_1"), ("a-side", "TEST_1"), ("b", "TEST_2")]]
        with patch.object(cards_downloader, "GRequestsDownloader") as legacy:
            paths = cards_downloader.prepare_deck(cards)
            legacy.return_value.process_cards.assert_called_once_with(cards[2:])
        self.assertEqual(paths["a"], paths["a-side"])
        self.assertEqual(self.fetch.call_count, 2)

    def test_english_cards_have_their_own_source_and_folder(self):
        english = hq.render_path("TEST_1", language="en")
        russian = hq.render_path("TEST_1")
        self.assertEqual(
            [(call.args[0], call.args[1].base) for call in self.fetch.call_args_list],
            [("TEST_1", f"{hq._BASE}/en"), ("TEST_1", hq._BASE)],
        )
        self.assertNotEqual(english.parent, russian.parent)
        self.assertIsNot(hq._SOURCES["en"].pool, hq._SOURCES["ru"].pool)

    def test_a_deck_passes_the_language_and_the_budget_on(self):
        cards = [{"slug": "a", "cardId": "TEST_1"}]
        with patch.object(
            cards_downloader, "render_paths", return_value={"TEST_1": self.root}
        ) as render, patch.object(cards_downloader, "FOLDER", str(self.root)):
            asyncio.run(
                cards_downloader.download_cards(
                    cards, deck=True, language="en", budget=1.5
                )
            )
        render.assert_called_once_with(
            {"TEST_1"}, stale_ids=None, language="en", budget=1.5
        )

    def test_missing_english_card_falls_back_to_the_russian_one(self):
        self.fetch.side_effect = lambda key, source: (
            None if source.base.endswith("/en") and key == "TEST_2" else self.data
        )
        cards = [{"slug": "a", "cardId": "TEST_1"}, {"slug": "b", "cardId": "TEST_2"}]
        stale = set()
        with patch.object(cards_downloader, "GRequestsDownloader") as legacy:
            paths = cards_downloader.prepare_deck(cards, stale_ids=stale, language="en")
            legacy.return_value.process_cards.assert_not_called()
        self.assertIn("normal-512-en", str(paths["a"]))
        self.assertNotIn("normal-512-en", str(paths["b"]))
        # The mixed deck is cached briefly, so the translation shows up soon.
        self.assertEqual(stale, {"TEST_2"})

    def test_warming_downloads_only_new_pictures(self):
        hq.render_path("TEST_1", language="en")
        self.fetch.reset_mock()
        self.fetch.side_effect = lambda key, _source: (
            None if key == "TEST_3" else self.data
        )
        ids = ["TEST_1", "TEST_2", "TEST_3", "TEST_2"]
        self.assertEqual(hq.warm_renders(ids, language="en"), 1)
        self.assertEqual(
            {call.args[0] for call in self.fetch.call_args_list}, {"TEST_2", "TEST_3"}
        )

    def test_warming_waits_out_a_pause_and_gives_up_on_an_outage(self):
        with patch.object(hq, "_PAUSE", 0.05):
            self.fetch.side_effect = [hq.requests.Timeout(), self.data]
            self.assertEqual(hq.warm_renders(["TEST_1"], language="en"), 0)
            (self.root / "normal-512-en" / ".alive").unlink()
            self.fetch.reset_mock()
            self.fetch.side_effect = hq.requests.Timeout()
            ids = [f"TEST_{number}" for number in range(2, 42)]
            self.assertEqual(hq.warm_renders(ids, language="en"), 40)
            self.assertLess(self.fetch.call_count, 40)

    def test_card_command_uses_the_requested_language(self):
        with patch.object(manacost_api, "get_card_with_fallback", return_value={}):
            manacost_api.get_card_bundle_with_fallback(
                1, {"cardId": "TEST_1"}, language="en"
            )
        self.fetch.assert_called_once_with("TEST_1", hq._SOURCES["en"])

    def test_outage_stops_remaining_requests(self):
        self.fetch.side_effect = hq.requests.Timeout()
        self.assertIsNone(hq.render_path("TEST_1"))
        self.assertIsNone(hq.render_path("TEST_2"))
        self.fetch.assert_called_once()

    def test_one_slow_card_does_not_stop_the_others(self):
        def fetch(key, _source):
            if key == "TEST_2":
                raise hq.requests.Timeout()
            return self.data

        self.fetch.side_effect = fetch
        found = [hq.render_path(f"TEST_{number}") for number in (1, 2, 3)]
        self.assertEqual([path is not None for path in found], [True, False, True])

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
        os.utime(path.parent / "TEST_1.sha256", (0, 0))
        self.assertEqual(hq.render_path("TEST_1"), path)
        self.assertEqual(self.fetch.call_count, 2)

    def test_expired_fallback_preview_pixels(self):
        import os
        from deckview.infrastructure import render_cache as cache

        with patch.dict(os.environ, {
            "WEB_DATABASE_PATH": str(self.root / "cache.db"),
            "DECKVIEW_RENDER_CACHE_ROOT": str(self.root / "artifacts"),
            "DECKVIEW_RENDER_CACHE_WRITE": "1",
            "DECKVIEW_RENDER_CACHE_READ_API": "1",
        }):
            for channel, color in [(0, "red"), (2, "blue")]:
                source = self.root / f"{color}.jpg"
                Image.new("RGB", (32, 32), color).save(source, "JPEG")
                entry = cache.store_render_cache(
                    deck_code="deck", deck_name="name", source_path=source, cost=1,
                    deck_class=None, deck_mode=None, card_dbf_ids=[1],
                    fallback=True, generate_preview=True,
                )
                hit = cache.lookup_render_cache("deck", "name", scope="api")
                self.assertEqual(hit["preview_filename"], entry["preview_filename"])
                with Image.open(hit["preview_artifact_path"]) as preview:
                    pixel = preview.convert("RGB").getpixel((16, 16))
                    self.assertGreater(pixel[channel], 220)
                if color == "red":
                    with cache._connect() as db:
                        db.execute("UPDATE render_cache SET expires_at=? WHERE cache_key=?",
                                   ("2000-01-01T00:00:00+00:00", entry["cache_key"]))
                    cache._hot_cache.pop(cache._hot_cache_token(entry["cache_key"]), None)
                    self.assertIsNone(cache.lookup_render_cache("deck", "name", scope="api"))
