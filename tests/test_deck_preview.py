"""The sample deck of the settings screens is cached only while it is right."""

import unittest
from unittest.mock import patch

from PIL import Image

from deckview.i18n import use_language
from deckview.repositories import web as web_db
from deckview.services import deck_preview
from deckview.services.bot_settings import Scope
from tests.telegram_stub import TemporaryDatabase

USER = Scope(1)


class DeckPreviewTests(TemporaryDatabase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.drawn = []
        self.fallback = False
        self.enterContext(patch.object(deck_preview, "create_picture", self.draw))
        self.enterContext(
            patch.object(deck_preview, "dust_catalog_revision", lambda: self.prices)
        )
        self.prices = "monday"
        deck_preview._cache.clear()
        self.addCleanup(deck_preview._cache.clear)

    async def draw(self, _code, *, deck_name, timings, **options):
        self.drawn.append((deck_name, options.get("card_language")))
        timings["hq_fallback"] = self.fallback
        return Image.new("RGB", (8, 8)), 0, None, None, []

    async def test_the_same_look_is_drawn_once(self):
        await deck_preview.render_preview(USER)
        await deck_preview.render_preview(Scope(2))
        self.assertEqual(len(self.drawn), 1)

    async def test_language_and_prices_draw_a_new_picture(self):
        await deck_preview.render_preview(USER)
        web_db.set_user_card_language(USER.user_id, "en")
        await deck_preview.render_preview(USER)
        with use_language("en"):
            await deck_preview.render_preview(USER)
        self.assertEqual(
            self.drawn,
            [("Контроль Жрец", "ru"), ("Контроль Жрец", "en"), ("Control Priest", "en")],
        )
        self.prices = "tuesday"
        await deck_preview.render_preview(USER)
        self.assertEqual(len(self.drawn), 4)

    async def test_a_picture_with_missing_cards_is_not_kept(self):
        self.fallback = True
        await deck_preview.render_preview(USER)
        self.fallback = False
        await deck_preview.render_preview(USER)
        await deck_preview.render_preview(USER)
        self.assertEqual(len(self.drawn), 2)


if __name__ == "__main__":
    unittest.main()
