"""The assembled bot: a person writes, the real dispatcher answers."""

import asyncio
import re
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import Bot, methods, types
from aiogram.client.default import DefaultBotProperties

from deckview.bot import application as main
from deckview.config import DECKVIEW_SOURCE_CODE_URL
from deckview.keyboards.deck_actions import build_deck_action_keyboard
from deckview.keyboards.main_menu import menu_labels
from deckview.keyboards.settings import group_claim_url
from deckview.middlewares.flood_protection import FloodProtectionConfig
from deckview.repositories import web as web_db
from deckview.services import managed_groups
from tests.telegram_stub import GROUP_ID, FakeTelegram, Person, TemporaryDatabase

DECK_CODE = "AAECAf0EBMABobcC7KkD67cDCqsElgWNCOypA+qpA+6pA+K7A9jsA6CKBKGKBAA="
ANONYMOUS_ADMIN = types.User(
    id=managed_groups.ANONYMOUS_ADMIN_ID, is_bot=True, first_name="Group"
)
_people = iter(range(1_000, 2_000))


class BotTestCase(TemporaryDatabase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        main._include_router_once()
        self.telegram = FakeTelegram()
        self.bot = Bot(
            "42:TEST",
            session=self.telegram,
            default=DefaultBotProperties(parse_mode="HTML"),
        )
        replaced = patch.object(main, "bot", self.bot)
        replaced.start()
        self.addCleanup(replaced.stop)
        self.person = self.new_person()

    def new_person(self, language_code="ru"):
        # A new id every time: the flood protection remembers people.
        return Person(
            main.dp, self.bot, self.telegram, next(_people), language_code=language_code
        )

    def texts(self, chat_id=None):
        return [
            call.text
            for call in self.telegram.sent(methods.SendMessage)
            if chat_id is None or call.chat_id == chat_id
        ]

    def connect_group(self):
        self.telegram.group_admins.add(self.person.user.id)
        managed_groups.register(GROUP_ID, "Таверна", "supergroup", self.person.user.id)


class StartTests(BotTestCase):
    async def test_the_greeting_offers_the_source_code_and_the_menu(self):
        await self.person.send("/start")
        [greeting] = self.telegram.sent(methods.SendMessage)
        self.assertIn("Привет, Игрок!", greeting.text)
        self.assertIn(f'href="{DECKVIEW_SOURCE_CODE_URL}"', greeting.text)
        self.assertIn("AGPL-3.0-or-later", greeting.text)
        labels = [button.text for row in greeting.reply_markup.keyboard for button in row]
        self.assertIn("⚙️ Настройки", labels)

    async def test_english_is_offered_only_to_those_who_may_need_it(self):
        for language_code, offers in (("ru", 0), ("uk", 0), ("en", 1), ("de-DE", 1)):
            person = self.new_person(language_code)
            await person.send("/start")
            self.assertEqual(len(self.texts(person.user.id)), 1 + offers, language_code)
        await person.tap("English")
        self.assertEqual(web_db.get_user_language(person.user.id), "en")
        await person.send("/start")
        self.assertIn("Send me a deck code", self.texts(person.user.id)[-1])

    async def test_every_menu_button_answers_in_both_languages(self):
        statistics = menu_labels("arena") | menu_labels("battlegrounds")
        meta = AsyncMock(return_value=("Meta", None))
        with patch.object(main, "_load_manacost_meta", meta):
            for language in ("ru", "en"):
                web_db.set_user_language(self.person.user.id, language)
                await self.person.send("/menu")
                menu = self.telegram.sent(methods.SendMessage)[-1].reply_markup
                labels = {button.text for row in menu.keyboard for button in row}
                self.assertEqual(len(labels & statistics), 2)
                # The statistics need the network and have their own tests.
                for label in sorted(labels - statistics):
                    before = len(self.texts())
                    await self.person.send(label)
                    self.assertEqual(len(self.texts()), before + 1, label)
                    self.assertNotEqual(self.texts()[-1], main._no_deck_code_hint())
                    self.assertNotIn("There is no deck code", self.texts()[-1])

    async def test_english_texts_have_no_russian_words(self):
        web_db.set_user_language(self.person.user.id, "en")
        self.person.user = self.person.user.model_copy(update={"first_name": "Sam"})
        commands = ("start", "help", "menu", "profile", "compare", "findwith", "card")
        for text in (*(f"/{command}" for command in commands), "hi"):
            await self.person.send(text)
            self.assertNotRegex(self.texts()[-1], "[а-яА-ЯёЁ]", text)


class GroupConnectionTests(BotTestCase):
    async def test_the_add_link_connects_the_group(self):
        self.telegram.group_admins.add(self.person.user.id)
        await self.person.send("/start settings", chat_id=GROUP_ID)
        self.assertEqual(
            web_db.get_managed_chat(GROUP_ID)["added_by"], self.person.user.id
        )
        self.assertIn("Группа подключена", self.texts(GROUP_ID)[-1])

    async def test_an_anonymous_admin_finishes_in_private(self):
        group = types.Chat(id=GROUP_ID, type="supergroup", title="Таверна")
        await main.dp.feed_update(
            self.bot,
            types.Update(
                update_id=1,
                message=types.Message(
                    message_id=1,
                    date=datetime.now(timezone.utc),
                    chat=group,
                    sender_chat=group,
                    from_user=ANONYMOUS_ADMIN,
                    text="/settings",
                ),
            ),
        )
        [button] = self.telegram.sent(methods.SendMessage)[-1].reply_markup.inline_keyboard[0]
        self.assertEqual(button.url, group_claim_url(GROUP_ID))
        start = "/start " + button.url.partition("?start=")[2]

        await self.person.send(start)
        self.assertIn("не подтвердил", self.texts()[-1])
        self.assertIsNone(web_db.get_managed_chat(GROUP_ID)["added_by"])

        self.telegram.group_admins.add(self.person.user.id)
        await self.person.send(start)
        self.assertEqual(
            web_db.get_managed_chat(GROUP_ID)["added_by"], self.person.user.id
        )
        await self.person.tap("Настроить группу")
        self.assertIn("Таверна", self.person.text)

    async def test_the_webhook_receives_membership_updates(self):
        with (
            patch.object(main.asyncio, "sleep", AsyncMock()),
            patch.object(main, "bot", SimpleNamespace(set_webhook=AsyncMock())) as bot,
        ):
            await main._set_webhook_after_startup()
        allowed = bot.set_webhook.await_args.kwargs["allowed_updates"]
        self.assertLessEqual({"message", "callback_query", "my_chat_member"}, set(allowed))

    async def test_a_switched_off_command_does_not_run_in_the_group(self):
        self.connect_group()
        for command in managed_groups.SWITCHABLE_COMMANDS:
            managed_groups.toggle_command(GROUP_ID, command)
        for command in managed_groups.SWITCHABLE_COMMANDS:
            await self.person.send(f"/{command}@deckview_test_bot", chat_id=GROUP_ID)
            self.assertIn("отключил эту команду", self.texts(GROUP_ID)[-1], command)
        self.assertEqual(
            len(self.texts(GROUP_ID)), len(managed_groups.SWITCHABLE_COMMANDS)
        )


class ProtectionTests(BotTestCase):
    async def test_a_flood_of_messages_and_taps_is_cut_off(self):
        limit = FloodProtectionConfig().user_limit
        for _ in range(limit + 5):
            await self.person.send("/menu")
        self.assertEqual(len(self.texts()), limit + 1)
        self.assertIn("Слишком много запросов", self.texts()[-1])

    async def test_a_group_never_sees_the_manacost_account(self):
        user_id = self.person.user.id
        web_db.save_manacost_identity(
            user_id,
            {
                "manacost_user_id": "1",
                "public_profile_id": "secret-id",
                "profile_url": "https://example.test/user/1",
                "display_name": "Секретное имя",
            },
        )
        deck = web_db.add_generated(DECK_CODE, "Маг", 100, "deck.jpg")
        for chat_id, visible in ((GROUP_ID, False), (user_id, True)):
            web_db.save_deck_for_user(user_id, deck)
            await self.person.send("/profile", chat_id=chat_id)
            shown = self.telegram.last_message(chat_id)
            self.assertEqual("Секретное имя" in shown.text, visible)
            await self.person.tap_data(f"profile_remove:{deck}", shown)
            shown = self.telegram.last_message(chat_id)
            self.assertNotIn(f"profile_remove:{deck}", str(shown.reply_markup))
            self.assertEqual("Секретное имя" in shown.text, visible)
            self.assertEqual("Manacost ID" in shown.text, visible)


class DeckMessageTests(BotTestCase):
    async def queued(self, chat_id=0):
        with patch.object(main, "enqueue_deck_render", return_value="job") as enqueue:
            await self.person.send(f"Маг {DECK_CODE}", chat_id=chat_id)
        return enqueue.call_args.args[0]

    async def test_private_and_group_pictures_have_the_same_title_font(self):
        self.connect_group()
        web_db.set_user_image_font(self.person.user.id, "oswald")
        private, group = await self.queued(), await self.queued(GROUP_ID)
        for key in ("deck_name", "image_font", "image_text_size", "image_style", "cache_style"):
            self.assertEqual(private[key], group[key], key)
        self.assertEqual(private["image_font"], "oswald")
        self.assertEqual((private["chat_id"], group["chat_id"]), (self.person.user.id, GROUP_ID))

    async def test_a_group_language_reaches_the_worker(self):
        self.connect_group()
        web_db.set_managed_chat_language(GROUP_ID, "en")
        payload = await self.queued(GROUP_ID)
        self.assertEqual((payload["language"], payload["card_language"]), ("en", "en"))
        self.assertIn("Drawing the deck", self.texts(GROUP_ID)[-1])

    def test_the_group_chooses_the_buttons_under_a_deck(self):
        def data(layout):
            keyboard = build_deck_action_keyboard("AAE", "key", 5, layout)
            return [
                [button.callback_data or button.copy_text.text for button in row]
                for row in keyboard.inline_keyboard
            ]

        self.assertEqual(data("full"), [["AAE"], ["open_pack:key", "save_deck:5"]])
        self.assertEqual(data("compact"), [["AAE", "save_deck:5"]])
        self.assertEqual(data("copy_only"), [["AAE"]])
        self.assertEqual(data("unknown"), data("full"))

    async def test_an_expired_file_comes_back_from_the_telegram_photo(self):
        self.telegram.files["photo"] = b"telegram-photo"
        await self.person.tap_data(
            "open_pack:legacy123",
            types.Message(
                message_id=1,
                date=datetime.now(timezone.utc),
                chat=types.Chat(id=self.person.user.id, type="private"),
                photo=[
                    types.PhotoSize(file_id="photo", file_unique_id="p", width=1, height=1)
                ],
            ),
        )
        [document] = self.telegram.sent(methods.SendDocument)
        self.assertEqual(document.document.data, b"telegram-photo")
        self.assertEqual(document.caption, "Изображение колоды")

    async def test_buttons_of_old_messages_always_answer(self):
        for data in ("archetip_1", "meta_fmt:x", "save_deck:x", "open_pack:../x", "card_pick:x", "settings_home"):
            await self.person.send("/menu")
            before = len(self.telegram.sent(methods.AnswerCallbackQuery))
            await self.person.tap_data(data)
            answers = self.telegram.sent(methods.AnswerCallbackQuery)
            self.assertGreater(len(answers), before, data)
            self.assertTrue(answers[-1].text, data)


class MetaTests(BotTestCase):
    async def test_a_new_format_cancels_the_one_still_loading(self):
        loading = asyncio.Event()

        async def load(format_id):
            if format_id == 1:
                loading.set()
                await asyncio.Event().wait()
            return f"format {format_id}", main._meta_keyboard(format_id)

        await self.person.send("/menu")
        message = self.telegram.last_message(self.person.user.id)
        with patch.object(main, "_load_manacost_meta", load):
            slow = asyncio.create_task(self.person.tap_data("meta_fmt:1", message))
            await loading.wait()
            await self.person.tap_data("meta_fmt:2", message)
            await slow
        edits = self.telegram.sent(methods.EditMessageText)
        self.assertEqual([edit.text for edit in edits], ["format 2"])
        self.assertFalse(main._META_SWITCH_TASKS)

    async def test_a_failure_hides_the_reason_and_keeps_the_buttons(self):
        broken = AsyncMock(side_effect=RuntimeError("https://api.example/?key=secret"))
        await self.person.send("/menu")
        with patch.object(main, "_load_manacost_meta", broken):
            await self.person.tap_data("meta_fmt:2")
            await self.person.send("/meta")
        [edit] = self.telegram.sent(methods.EditMessageText)
        self.assertTrue(edit.reply_markup.inline_keyboard)
        for text in (edit.text, self.texts()[-1]):
            self.assertIn("не загружается", text)
            self.assertIsNone(re.search("secret|RuntimeError", text))


if __name__ == "__main__":
    unittest.main()
