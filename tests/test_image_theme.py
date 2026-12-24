"""How the look of a deck image is resolved for a person and for a group."""

import sqlite3
import unittest

from deckview.i18n import current_language, use_language
from deckview.repositories import web as web_db
from deckview.services import managed_groups
from deckview.services.image_theme import (
    job_payload,
    language_for_context,
    render_options,
    theme_for_context,
    theme_for_user,
)
from tests.telegram_stub import GROUP_ID, TemporaryDatabase

ADMIN = 77
MEMBER = 42


class PersonalThemeTests(TemporaryDatabase, unittest.TestCase):
    def test_a_new_user_gets_parchment(self):
        for user_id in (None, MEMBER):
            theme = theme_for_user(user_id)
            self.assertEqual(theme["style"], "parchment")
            self.assertIsNone(theme["background"])
            self.assertEqual((theme["language"], theme["card_language"]), ("ru", "ru"))

    def test_the_cache_name_follows_the_look_and_not_the_person(self):
        web_db.set_user_dust_display(ADMIN, "hidden")
        web_db.set_user_dust_display(MEMBER, "large")
        # Both changed one setting once, so their revisions are equal.
        self.assertNotEqual(
            theme_for_user(ADMIN)["cache_style"], theme_for_user(MEMBER)["cache_style"]
        )
        web_db.set_user_dust_display(MEMBER, "normal")
        web_db.set_user_dust_display(MEMBER, "hidden")
        self.assertEqual(
            theme_for_user(ADMIN)["cache_style"], theme_for_user(MEMBER)["cache_style"]
        )

    def test_every_option_of_the_look_changes_the_cache_name(self):
        seen = {theme_for_user(MEMBER)["cache_style"]}
        changes = (
            lambda: web_db.set_user_image_style(MEMBER, "classic"),
            lambda: web_db.set_user_image_font(MEMBER, "oswald"),
            lambda: web_db.set_user_image_text_size(MEMBER, "huge"),
            lambda: web_db.set_user_dust_display(MEMBER, "hidden"),
            lambda: web_db.set_user_mana_curve_mode(MEMBER, "hidden"),
            lambda: web_db.set_user_mana_curve_image(MEMBER, "curve.png"),
            lambda: web_db.set_user_custom_logo(MEMBER, "logo.png"),
            lambda: web_db.set_user_custom_background(MEMBER, "image", "a.jpg"),
            lambda: web_db.set_user_background_blur(MEMBER, 50),
        )
        for number, change in enumerate(changes, start=2):
            change()
            seen.add(theme_for_user(MEMBER)["cache_style"])
            self.assertEqual(len(seen), number)

    def test_a_custom_style_without_a_background_is_the_default_one(self):
        with web_db._get_conn() as connection:
            web_db.ensure_bot_user(MEMBER)
            connection.execute(
                "UPDATE bot_users SET image_style = 'custom', image_style_chosen = 1"
            )
        self.assertEqual(theme_for_user(MEMBER)["style"], "parchment")

    def test_a_queued_job_carries_the_whole_look(self):
        web_db.set_user_language(MEMBER, "en")
        theme = theme_for_user(MEMBER)
        payload = job_payload(theme)
        self.assertLessEqual(render_options(theme).items(), payload.items())
        self.assertEqual((payload["language"], payload["card_language"]), ("en", "en"))
        self.assertEqual(payload["cache_style"], theme["cache_style"])


class GroupThemeTests(TemporaryDatabase, unittest.TestCase):
    def setUp(self):
        super().setUp()
        web_db.set_user_custom_background(ADMIN, "image", "admin.jpg")
        web_db.set_user_image_font(ADMIN, "belwe")
        web_db.set_user_language(ADMIN, "en")
        web_db.set_user_image_style(MEMBER, "classic")
        web_db.set_user_image_font(MEMBER, "oswald")

    def connect(self):
        managed_groups.register(GROUP_ID, "Таверна", "supergroup", ADMIN)

    def test_a_group_follows_the_person_who_connected_it(self):
        self.connect()
        private = theme_for_context(ADMIN, None)
        for sender in (ADMIN, MEMBER, None):
            theme = theme_for_context(sender, GROUP_ID)
            self.assertEqual(theme["style"], "custom")
            self.assertEqual(theme["background"]["value"], "admin.jpg")
            self.assertEqual(theme["language"], "en")
            # The same deck gets the same title font in private and in the group.
            self.assertEqual(theme["font"], private["font"])
            self.assertEqual(theme["cache_style"], private["cache_style"])

    def test_another_administrator_does_not_take_the_group_over(self):
        self.connect()
        managed_groups.register(GROUP_ID, "Таверна", "supergroup", MEMBER)
        self.assertEqual(theme_for_context(MEMBER, GROUP_ID)["font"], "belwe")
        self.assertEqual(language_for_context(MEMBER, GROUP_ID), "en")
        self.assertEqual(len(managed_groups.groups_of(MEMBER)), 1)
        # A design saved by them keeps what the group shows.
        web_db.save_managed_chat_image_design(MEMBER, GROUP_ID, "Группа")
        [design] = web_db.get_user_image_designs(MEMBER)
        self.assertEqual((design["image_style"], design["image_font"]), ("custom", "belwe"))

    def test_whoever_brings_the_bot_back_sets_the_look_again(self):
        self.connect()
        managed_groups.register(GROUP_ID, "Таверна", "supergroup", ADMIN, is_active=False)
        # An anonymous administrator is known only after the private link.
        managed_groups.register(GROUP_ID, "Таверна", "supergroup", None)
        self.assertIsNone(managed_groups.owner(GROUP_ID))
        managed_groups.register(GROUP_ID, "Таверна", "supergroup", MEMBER)
        self.assertEqual(theme_for_context(ADMIN, GROUP_ID)["font"], "oswald")

    def test_an_unknown_or_left_group_follows_the_sender(self):
        personal = theme_for_context(MEMBER, None)
        self.assertEqual(theme_for_context(MEMBER, GROUP_ID), personal)
        self.connect()
        managed_groups.register(GROUP_ID, "Таверна", "supergroup", ADMIN, is_active=False)
        self.assertEqual(theme_for_context(MEMBER, GROUP_ID), personal)
        self.assertEqual(language_for_context(MEMBER, GROUP_ID), "ru")

    def test_a_group_can_have_its_own_value_of_every_option(self):
        self.connect()
        web_db.set_managed_chat_custom_background(GROUP_ID, "gradient", "#112233,#AABBCC")
        web_db.set_managed_chat_image_font(GROUP_ID, "oswald")
        web_db.set_managed_chat_image_text_size(GROUP_ID, "xlarge")
        web_db.set_managed_chat_dust_display(GROUP_ID, "hidden")
        web_db.set_managed_chat_custom_logo(GROUP_ID, "group.png")
        web_db.set_managed_chat_mana_curve_mode(GROUP_ID, "hidden")
        web_db.set_managed_chat_deck_button_layout(GROUP_ID, "copy_only")
        web_db.set_managed_chat_language(GROUP_ID, "ru")
        theme = theme_for_context(MEMBER, GROUP_ID)
        self.assertEqual(
            theme["background"],
            {"kind": "gradient", "value": "#112233,#AABBCC", "blur": 0},
        )
        self.assertEqual(
            {key: theme[key] for key in ("font", "text_size", "dust_display")},
            {"font": "oswald", "text_size": "xlarge", "dust_display": "hidden"},
        )
        self.assertEqual(theme["class_art"], {"mode": "logo", "path": "group.png"})
        self.assertEqual(theme["mana_curve"], {"mode": "hidden", "path": None})
        self.assertEqual(theme["button_layout"], "copy_only")
        self.assertEqual((theme["language"], theme["card_language"]), ("ru", "ru"))
        self.assertEqual(theme_for_user(ADMIN)["font"], "belwe")

    def test_buttons_do_not_redraw_the_picture(self):
        self.connect()
        before = theme_for_context(MEMBER, GROUP_ID)["cache_style"]
        web_db.set_managed_chat_deck_button_layout(GROUP_ID, "compact")
        theme = theme_for_context(MEMBER, GROUP_ID)
        self.assertEqual((theme["button_layout"], theme["cache_style"]), ("compact", before))


class DefaultStyleMigrationTests(TemporaryDatabase, unittest.TestCase):
    """Old rows said 'classic' for everybody, chosen or not."""

    def setUp(self):
        super().setUp()
        connection = sqlite3.connect(web_db.WEB_DATABASE_PATH)
        connection.execute("ALTER TABLE bot_users DROP COLUMN image_style_chosen")
        connection.executemany(
            "INSERT INTO bot_users (user_id, image_style, personalization_revision,"
            " first_seen, last_seen) VALUES (?, ?, ?, '2026-01-01', '2026-01-01')",
            [(1, "classic", 0), (2, "classic", 3), (3, "parchment", 0)],
        )
        connection.commit()
        connection.close()
        web_db._db_initialized = False
        web_db.init_db()

    def test_only_people_who_never_chose_move_to_parchment(self):
        self.assertEqual(
            [web_db.get_user_image_style(user_id) for user_id in (1, 2, 3)],
            ["parchment", "classic", "parchment"],
        )

    def test_a_style_picked_during_a_rollback_is_kept(self):
        # The previous release does not know about ``image_style_chosen``.
        connection = sqlite3.connect(web_db.WEB_DATABASE_PATH)
        connection.execute(
            "UPDATE bot_users SET image_style = 'custom', image_style_chosen = 0"
            " WHERE user_id = 1"
        )
        connection.commit()
        connection.close()
        self.assertEqual(web_db.get_user_image_style(1), "custom")

    def test_a_restart_does_not_repeat_the_migration(self):
        web_db.set_user_image_style(1, "classic")
        web_db._db_initialized = False
        web_db.init_db()
        self.assertEqual(web_db.get_user_image_style(1), "classic")


class LanguageTests(TemporaryDatabase, unittest.TestCase):
    def test_a_group_can_speak_its_own_language(self):
        web_db.set_user_language(ADMIN, "en")
        managed_groups.register(GROUP_ID, "Таверна", "supergroup", ADMIN)
        self.assertEqual(language_for_context(MEMBER, GROUP_ID), "en")
        web_db.set_managed_chat_language(GROUP_ID, "ru")
        self.assertEqual(language_for_context(ADMIN, GROUP_ID), "ru")
        self.assertEqual(language_for_context(ADMIN, None), "en")

    def test_the_language_is_restored_after_the_block(self):
        with use_language("en-US"):
            self.assertEqual(current_language(), "en")
            with use_language("de"):
                self.assertEqual(current_language(), "ru")
            self.assertEqual(current_language(), "en")
        self.assertEqual(current_language(), "ru")


if __name__ == "__main__":
    unittest.main()
