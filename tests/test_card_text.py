"""Texts about one card in both languages."""

import unittest

from deckview.i18n import class_name, format_number, mode_name, use_language
from deckview.services import card_text
from deckview.services.deck_caption import build_deck_caption, caption_with_archetype

CARD = {
    "id": "TTN_850",
    "dbfId": 91007,
    "name": {"ru": "Эонар, Хранительница Жизни", "en": "Eonar, the Life-Binder"},
    "text": {
        "ru": "[x]<b>Титан.</b> После\xa0этого<br/>призывает 5/5.",
        "en": "[x]<b>Titan</b><br>After this uses an ability, summon a 5/5.",
    },
    "flavor": {"ru": "Шутка & только", "en": "A joke & nothing else"},
    "type": {"id": "MINION", "nameRu": "Существо"},
    "rarity": "LEGENDARY",
    "mechanics": ["TITAN", "TRIGGER_VISUAL"],
    "set": "TITANS",
    "formats": ["wild"],
    "collectible": True,
}


class CardCaptionTests(unittest.TestCase):
    def test_both_languages(self):
        russian = card_text.card_caption(CARD)
        self.assertIn("<b>Эонар, Хранительница Жизни</b>\nСущество · Легендарная", russian)
        self.assertIn("<i>Eonar, the Life-Binder</i>", russian)
        self.assertIn("Титан. После этого\nпризывает 5/5.", russian)
        self.assertIn("<b>Механики:</b> Титан\n", russian)
        self.assertIn("Шутка &amp; только", russian)
        with use_language("en"):
            english = card_text.card_caption(CARD)
        self.assertIn("<b>Eonar, the Life-Binder</b>\nMinion · Legendary", english)
        self.assertIn("Titan\nAfter this uses an ability", english)
        self.assertIn("<b>Mechanics:</b> Titan\n", english)
        self.assertNotRegex(
            english.replace("Эонар, Хранительница Жизни", ""), "[а-яА-ЯёЁ]"
        )

    def test_a_long_joke_gives_way_to_the_text(self):
        card = {**CARD, "flavor": {"ru": "ха" * 600}}
        caption = card_text.card_caption(card)
        self.assertLessEqual(len(caption), 1024)
        self.assertNotIn("🎨", caption)
        self.assertTrue(caption.endswith("<code>TTN_850 · dbfId 91007</code>"))

    def test_a_search_result_names_the_set_and_the_format(self):
        self.assertEqual(
            card_text.card_search_option(CARD),
            (91007, "Эонар, Хранительница Жизни", "ТИТАНЫ · Вольный"),
        )
        with use_language("en"):
            card = {**CARD, "set": "BATTLE_OF_THE_BANDS", "formats": ["standard"]}
            self.assertEqual(
                card_text.card_search_option(card)[1:],
                ("Eonar, the Life-Binder", "Festival of Legends · Standard"),
            )
            card = {"name": "Coin", "set": "NEW_SET", "collectible": False}
            self.assertEqual(
                card_text.card_search_option(card), (None, "Coin", "New Set · Special mode")
            )


class DeckCaptionTests(unittest.TestCase):
    archetype = {"success": True, "archetype": "Маг <огня>", "archetype_raw": "Fire Mage"}

    def test_both_languages(self):
        russian = caption_with_archetype(
            build_deck_caption("Маг", "Стандарт", 12_340), self.archetype
        )
        self.assertIn("Архетип:</b> Маг &lt;огня&gt; <i>(Fire Mage)</i>", russian)
        self.assertIn("Класс:</b> Маг", russian)
        self.assertIn("Пыль:</b> 12\N{NARROW NO-BREAK SPACE}340", russian)
        with use_language("en"):
            english = caption_with_archetype(
                build_deck_caption("Маг", "Стандарт", 12_340), self.archetype
            )
        self.assertNotRegex(english, "[а-яА-ЯёЁ]")
        for part in ("Archetype:</b> Fire Mage", "Class:</b> Mage", "Format:</b> Standard", "12,340"):
            self.assertIn(part, english)

    def test_names_unknown_to_the_dictionary_stay_as_they_are(self):
        self.assertEqual(class_name("Монах", "en"), "Монах")
        self.assertIsNone(mode_name(None, "en"))
        self.assertEqual(format_number(1_600), "1\N{NARROW NO-BREAK SPACE}600")


if __name__ == "__main__":
    unittest.main()
