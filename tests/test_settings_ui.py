"""The settings as people use them: every tap goes through the real dispatcher."""

import asyncio
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, patch

from aiogram import Bot, Dispatcher, Router, methods, types
from aiogram.exceptions import TelegramNetworkError
from PIL import Image

from deckview.bot.routers import create_modular_router
from deckview.handlers import settings as settings_handlers
from deckview.handlers.managed_chats import can_manage_chat, claim_group
from deckview.keyboards import settings as kb
from deckview.middlewares.language import LanguageMiddleware
from deckview.repositories import web as web_db
from deckview.services import bot_settings, managed_groups
from tests.telegram_stub import (
    GROUP_ID,
    FakeTelegram,
    Person,
    TemporaryDatabase,
)

DECK_CODE = "AAECAa0GBuWwBKi2BJ3UBA=="


def _picture(size=(640, 480), *, mode="RGB", format="PNG", color="#47302a") -> bytes:
    buffer = BytesIO()
    Image.new(mode, size, color).save(buffer, format=format)
    return buffer.getvalue()


class SettingsTestCase(TemporaryDatabase, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.telegram = FakeTelegram()
        self.bot = Bot("42:TEST", session=self.telegram)
        self.dispatcher = Dispatcher()
        for observer in (self.dispatcher.message, self.dispatcher.callback_query):
            observer.outer_middleware(LanguageMiddleware())
        self.dispatcher.include_router(create_modular_router())
        # Messages that no settings handler wants; the application reads them.
        self.passed_on = []
        application = Router()
        application.message.register(self._remember)
        self.dispatcher.include_router(application)
        self.person = Person(self.dispatcher, self.bot, self.telegram)

        self.preview = AsyncMock(return_value=b"preview")
        replaced = patch.object(settings_handlers, "render_preview", self.preview)
        replaced.start()
        self.addCleanup(replaced.stop)

    async def _remember(self, message: types.Message) -> None:
        self.passed_on.append(message.text)

    def look(self, chat_id: int = 0) -> bot_settings.LookSettings:
        return bot_settings.load_look(bot_settings.Scope(self.person.user.id, chat_id))

    def connect_group(self) -> None:
        self.telegram.group_admins.add(self.person.user.id)
        managed_groups.register(GROUP_ID, "Таверна <Рога>", "supergroup", self.person.user.id)


class NavigationTests(SettingsTestCase):
    async def _walk(self) -> set[str]:
        """Tap every button that opens a screen and come back with the parent."""
        await self.person.send("/settings")
        seen: set[str] = set()
        queue = [button.callback_data for button in self.person.buttons if button.callback_data]
        # Choosing "Свой фон" opens this screen; walking around chooses nothing.
        queue += [
            kb.SettingsCallback(action="open", name="background", chat=chat).pack()
            for chat in (0, GROUP_ID)
        ]
        while queue:
            data = queue.pop()
            if data in seen:
                continue
            seen.add(data)
            callback = kb.SettingsCallback.unpack(data)
            if callback.action not in {"open", "upload"} and callback.name != "save":
                continue
            message = await self.telegram.make_request(
                self.bot, methods.SendMessage(chat_id=self.person.user.id, text="screen")
            )
            await self.person.tap_data(data, message)
            answers = self.telegram.sent(methods.AnswerCallbackQuery)
            self.assertIsNone(answers[-1].text, data)
            buttons = self.person.buttons
            self.assertTrue(buttons, data)
            if callback.name != "home":
                self.assertTrue(buttons[-1].text.startswith("←"), data)
            queue += [button.callback_data for button in buttons if button.callback_data]
        return seen

    async def test_every_screen_opens_and_leads_back_in_both_languages(self):
        self.connect_group()
        scope = bot_settings.Scope(self.person.user.id)
        bot_settings.save_design(scope, "Очень длинное название макета")
        web_db.set_user_custom_background(self.person.user.id, "image", "a.jpg")
        web_db.set_managed_chat_custom_background(GROUP_ID, "image", "a.jpg")
        screens = {}
        for language in ("ru", "en"):
            bot_settings.set_language(scope, language)
            screens[language] = await self._walk()
        self.assertEqual(screens["ru"], screens["en"])
        opened = {
            (callback.name, bool(callback.chat))
            for callback in map(kb.SettingsCallback.unpack, screens["ru"])
            if callback.action == "open"
        }
        both = ("design", "font", "size", "dust", "curve", "art", "designs") + (
            "background", "gradients", "blur", "language",
        )
        for chat in (True, False):
            self.assertLessEqual({(name, chat) for name in both}, opened)
        self.assertLessEqual({("home", False), ("groups", False)}, opened)
        self.assertLessEqual(
            {("group", True), ("buttons", True), ("commands", True)}, opened
        )

    async def test_english_screens_have_no_russian_words(self):
        self.connect_group()
        managed_groups.register(GROUP_ID, "Tavern", "supergroup", self.person.user.id)
        bot_settings.set_language(bot_settings.Scope(self.person.user.id), "en")
        await self._walk()
        for call in self.telegram.calls:
            markup = getattr(call, "reply_markup", None)
            texts = [getattr(call, "text", None), getattr(call, "caption", None)]
            if isinstance(markup, types.InlineKeyboardMarkup):
                texts += [button.text for row in markup.inline_keyboard for button in row]
            for text in filter(None, texts):
                self.assertNotRegex(text.replace("Русский", ""), "[а-яА-ЯёЁ]")

    async def test_walking_around_keeps_one_message(self):
        await self.person.send("/settings")
        await self.person.tap("Вид картинки")
        first = self.person.screen.message_id
        for label in ("Размер", "Назад", "Пыль", "Назад", "Шрифт", "Назад"):
            await self.person.tap(label)
            self.assertEqual(self.person.screen.message_id, first, label)
        self.assertEqual(len(self.telegram.messages), 1)

    async def test_close_removes_the_settings(self):
        await self.person.send("⚙️ Настройки")
        await self.person.tap("Закрыть")
        self.assertFalse(self.telegram.messages)

    async def test_buttons_of_the_previous_release_open_the_new_settings(self):
        await self.person.send("/settings")
        for data in ("settings_home", "settings_font:oswald", "set:open:nothing:0:", "set:pick:size:0:bad"):
            await self.person.tap_data(data)
            self.assertIn("Настройки", self.person.text)
            self.assertIn(
                "обновились", self.telegram.sent(methods.AnswerCallbackQuery)[-1].text
            )


class ChoiceTests(SettingsTestCase):
    async def asyncSetUp(self):
        await self.person.send("/settings")
        await self.person.tap("Вид картинки")

    async def test_parchment_is_the_default(self):
        self.assertIn("Стиль: <b>Пергамент</b>", self.person.text)
        self.assertIn("✅ Пергамент", [button.text for button in self.person.buttons])

    async def test_a_tap_is_saved_and_shown_at_once(self):
        await self.person.tap("Пыль")
        drawn = self.preview.await_count
        await self.person.tap("Скрыта")
        self.assertEqual(self.look().choices["dust"], "hidden")
        self.assertIn("✅ Скрыта", [button.text for button in self.person.buttons])
        self.assertEqual(self.preview.await_count, drawn + 1)

    async def test_tapping_the_active_value_is_harmless(self):
        await self.person.tap("Классика")
        await self.person.tap("Классика")
        self.assertEqual(self.look().choices["style"], "classic")

    async def test_values_that_need_an_upload_are_not_offered(self):
        await self.person.tap("Арт внизу")
        self.assertFalse(any("Свой логотип" == b.text for b in self.person.buttons))
        await self.person.tap("Назад")
        await self.person.tap("Свой фон")
        self.assertIn("Загрузите картинку или выберите градиент", self.person.text)
        self.assertEqual(self.look().choices["style"], "parchment")

    async def test_gradient_turns_the_own_background_on(self):
        await self.person.tap("Свой фон")
        await self.person.tap("Градиенты")
        await self.person.send("два цвета: #112233 и #AABBCC")
        look = self.look()
        self.assertEqual(look.choices["style"], "custom")
        self.assertEqual(look.background_value, "#112233,#AABBCC")
        await self.person.tap("Убрать фон")
        self.assertEqual(self.look().choices["style"], "parchment")

    async def test_wrong_colors_are_explained_and_awaited_again(self):
        await self.person.tap("Свой фон")
        await self.person.tap("Градиенты")
        await self.person.send("синий")
        self.assertIn("Нужны два цвета", self.person.text)
        await self.person.send("#112233 #AABBCC")
        self.assertEqual(self.look().choices["style"], "custom")

    async def test_the_gradient_list_goes_away_with_the_answer(self):
        await self.person.tap("Свой фон")
        await self.person.tap("Градиенты")
        shown = self.person.screen.message_id
        await self.person.send("#112233 #AABBCC")
        self.assertNotIn((self.person.user.id, shown), self.telegram.messages)

    async def test_a_late_screen_does_not_replace_a_newer_one(self):
        await self.person.tap("Свой фон")
        background = {b.text: b.callback_data for b in self.person.buttons}
        gradients = next(data for text, data in background.items() if "Градиенты" in text)
        back = next(data for text, data in background.items() if "←" in text)
        release = asyncio.Event()
        build = settings_handlers.screens.build

        async def slow(scope, name, **options):
            if name == "gradients":
                await release.wait()
            return await build(scope, name, **options)

        with patch.object(settings_handlers.screens, "build", slow):
            late = asyncio.create_task(self.person.tap_data(gradients))
            await asyncio.sleep(0.05)
            await self.person.tap_data(back)
            release.set()
            await late
        self.assertIn("Вид картинки колоды", self.person.text)
        # The bot is not waiting for two colors either.
        await self.person.send("просто текст")
        self.assertEqual(self.passed_on, ["просто текст"])

    async def test_a_newer_tap_cancels_the_waiting_for_an_answer(self):
        show = settings_handlers._show

        async def overtaken(callback, scope, screen, tap):
            shown = await show(callback, scope, screen, tap)
            settings_handlers._taps.begin(scope.user_id)
            return shown

        for action, name in (
            ("open", "gradients"),
            ("upload", "background"),
            ("design", "save"),
        ):
            data = kb.SettingsCallback(action=action, name=name).pack()
            with patch.object(settings_handlers, "_show", overtaken):
                await self.person.tap_data(data)
            await self.person.send(name)
        self.assertEqual(self.passed_on, ["gradients", "background", "save"])

    async def test_a_double_tap_on_an_old_button_opens_one_screen(self):
        answer = types.CallbackQuery.answer

        async def slow(callback, *args, **options):
            await asyncio.sleep(0.02)
            return await answer(callback, *args, **options)

        before = len(self.telegram.sent(methods.SendMessage))
        with patch.object(types.CallbackQuery, "answer", slow):
            await asyncio.gather(
                *(self.person.tap_data("settings_home") for _ in range(3))
            )
        self.assertEqual(len(self.telegram.sent(methods.SendMessage)), before + 1)
        self.assertIn("Настройки", self.person.text)

    async def test_a_broken_preview_does_not_block_the_settings(self):
        self.preview.side_effect = RuntimeError("no cards")
        await self.person.tap("Пыль")
        await self.person.tap("Крупная")
        self.assertEqual(self.look().choices["dust"], "large")
        self.assertIn("✅ Крупная", [button.text for button in self.person.buttons])

    async def test_only_the_latest_of_rapid_taps_is_shown(self):
        await self.person.tap("Пыль")
        release = asyncio.Event()

        async def slow(_scope):
            await release.wait()
            return b"slow"

        self.preview.side_effect = slow
        before = len(self.telegram.sent(methods.EditMessageMedia))
        data = {button.text: button.callback_data for button in self.person.buttons}
        taps = [
            asyncio.create_task(self.person.tap_data(data[label]))
            for label in ("Скрыта", "Крупная", "✅ Обычная", "Крупная")
        ]
        await asyncio.sleep(0.05)
        release.set()
        await asyncio.gather(*taps)
        self.assertEqual(len(self.telegram.sent(methods.EditMessageMedia)), before + 1)
        self.assertEqual(self.look().choices["dust"], "large")
        self.assertIn("✅ Крупная", [button.text for button in self.person.buttons])


class DesignTests(SettingsTestCase):
    async def test_a_design_is_saved_applied_and_deleted(self):
        user_id = self.person.user.id
        web_db.set_user_image_font(user_id, "oswald")
        await self.person.send("/settings")
        await self.person.tap("Вид картинки")
        await self.person.tap("Мои дизайны")
        await self.person.tap("Сохранить текущий")
        await self.person.send("  Тёмная   <тема> ")
        self.assertIn("Дизайн «Тёмная &lt;тема&gt;» сохранён", self.person.text)
        web_db.set_user_image_font(user_id, "auto")
        await self.person.tap("Тёмная <тема>")
        self.assertEqual(self.look().choices["font"], "oswald")
        await self.person.tap("🗑")
        self.assertEqual(len(bot_settings.saved_designs(user_id)), 1)
        await self.person.tap("Удалить «Тёмная <тема>»")
        self.assertEqual(bot_settings.saved_designs(user_id), [])

    async def test_a_long_name_is_refused(self):
        await self.person.send("/settings")
        await self.person.tap("Вид картинки")
        await self.person.tap("Мои дизайны")
        await self.person.tap("Сохранить текущий")
        await self.person.send("н" * 33)
        self.assertIn("до 32 символов", self.person.text)
        self.assertEqual(bot_settings.saved_designs(self.person.user.id), [])


class UploadTests(SettingsTestCase):
    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name, value in {
            "PROJECT_ROOT": self.root,
            "BACKGROUND_DIR": self.root / "backgrounds",
            "LOGO_DIR": self.root / "logos",
        }.items():
            replaced = patch.object(bot_settings, name, value)
            replaced.start()
            self.addCleanup(replaced.stop)

    async def _ask_for_background(self):
        await self.person.send("/settings")
        await self.person.tap("Вид картинки")
        await self.person.tap("Свой фон")
        await self.person.tap("Загрузить")

    async def test_background_is_stored_as_jpeg_and_switched_on(self):
        await self._ask_for_background()
        prompt = self.person.screen.message_id
        await self.person.send_photo(_picture())
        look = self.look()
        self.assertEqual((look.choices["style"], look.background_kind), ("custom", "image"))
        with Image.open(self.root / look.background_value) as image:
            self.assertEqual(image.format, "JPEG")
        self.assertIn("Картинка загружена", self.person.text)
        self.assertNotIn((self.person.user.id, prompt), self.telegram.messages)
        await self.person.tap("Размытие")
        await self.person.tap("50%")
        self.assertEqual(self.look().blur, 50)

    async def test_logo_keeps_transparency_without_empty_margins(self):
        await self.person.send("/settings")
        await self.person.tap("Вид картинки")
        await self.person.tap("Арт внизу")
        await self.person.tap("Загрузить логотип")
        logo = Image.new("RGBA", (300, 300))
        logo.paste((120, 40, 220, 128), (50, 60, 250, 160))
        buffer = BytesIO()
        logo.save(buffer, format="PNG")
        await self.person.send_photo(buffer.getvalue())
        self.assertEqual(self.look().choices["art"], "logo")
        path = web_db.get_user_image_settings(self.person.user.id)["custom_logo_path"]
        with Image.open(self.root / path) as image:
            self.assertEqual((image.format, image.mode, image.size), ("PNG", "RGBA", (200, 100)))

    async def test_bad_files_are_explained_and_the_bot_keeps_waiting(self):
        await self._ask_for_background()
        await self.person.send_photo(b"not an image")
        self.assertIn("файл не похож на изображение", self.person.text)
        await self.person.send_photo(_picture((100, 100)))
        self.assertIn("минимум 320×320", self.person.text)
        with patch.object(bot_settings, "MAX_UPLOAD_BYTES", 10):
            await self.person.send_photo(_picture())
        self.assertIn("20 МБ", self.person.text)
        await self.person.send("а куда нажимать?")
        self.assertIn("Жду картинку", self.person.text)
        await self.person.send_photo(_picture())
        self.assertEqual(self.look().choices["style"], "custom")

    async def test_other_requests_interrupt_the_waiting(self):
        for text in (DECK_CODE, "🏆 Мета", "/start"):
            await self._ask_for_background()
            await self.person.send(text)
            self.assertEqual(self.passed_on[-1], text)
            # Nothing is awaited any more: a photo is just a photo.
            await self.person.send_photo(_picture())
            self.assertIsNone(self.passed_on[-1])
        self.assertEqual(self.look().choices["style"], "parchment")

    async def test_cancel_stops_the_waiting(self):
        await self._ask_for_background()
        await self.person.tap("Отмена")
        await self.person.send("просто текст")
        self.assertEqual(self.passed_on, ["просто текст"])


class LanguageSettingTests(SettingsTestCase):
    async def test_english_changes_texts_menu_and_commands(self):
        await self.person.send("/settings")
        await self.person.tap("Язык")
        await self.person.tap("English")
        menu = self.telegram.sent(methods.SendMessage)[-1]
        self.assertIn("in English", menu.text)
        self.assertIn("⚙️ Settings", [b.text for row in menu.reply_markup.keyboard for b in row])
        commands = self.telegram.sent(methods.SetMyCommands)[-1]
        self.assertEqual(commands.scope.chat_id, self.person.user.id)
        self.assertNotIn("health", [command.command for command in commands.commands])
        await self.person.send("⚙️ Settings")
        self.assertIn("Settings", self.person.text)
        # The old keyboard may still be on another device.
        await self.person.send("⚙️ Настройки")
        self.assertIn("Settings", self.person.text)

    async def test_the_same_language_again_is_not_announced(self):
        await self.person.send("/settings")
        await self.person.tap("Язык")
        before = len(self.telegram.sent(methods.SendMessage))
        await self.person.tap("Русский")
        self.assertEqual(len(self.telegram.sent(methods.SendMessage)), before)

    async def test_cards_can_speak_another_language(self):
        await self.person.send("/settings")
        await self.person.tap("Язык")
        await self.person.tap("Английские")
        self.assertEqual(bot_settings.card_language_choice(self.person.user.id), "en")
        self.assertEqual(web_db.get_user_language(self.person.user.id), "ru")


class GroupSettingsTests(SettingsTestCase):
    async def test_a_group_has_its_own_look_language_buttons_and_commands(self):
        self.connect_group()
        await self.person.send("/settings")
        await self.person.tap("Мои группы")
        await self.person.tap("Таверна")
        self.assertIn("Таверна &lt;Рога&gt;", self.person.text)
        await self.person.tap("Вид картинки")
        self.assertIn("✅ Как у меня", [button.text for button in self.person.buttons])
        await self.person.tap("Классика")
        await self.person.tap("Назад")
        await self.person.tap("Кнопки под колодой")
        await self.person.tap("Код и сохранить")
        await self.person.tap("Назад")
        await self.person.tap("Команды")
        await self.person.tap("Арена")
        self.assertIn("🚫 Арена", [button.text for button in self.person.buttons])
        await self.person.tap("Назад")
        self.assertIn("Отключено команд: <b>1</b>", self.person.text)
        await self.person.tap("Язык")
        await self.person.tap("English")
        chat = web_db.get_managed_chat(GROUP_ID)
        self.assertEqual(
            (chat["image_style"], chat["deck_button_layout"], chat["language"]),
            ("classic", "compact", "en"),
        )
        self.assertEqual(chat["disabled_commands"], ["arena"])
        self.assertEqual(self.look().choices["style"], "parchment")
        self.assertEqual(web_db.get_user_language(self.person.user.id), "ru")
        await self.person.tap("Как у меня")
        self.assertEqual(web_db.get_managed_chat(GROUP_ID)["language"], "inherit")

    async def test_another_administrator_learns_whose_settings_are_repeated(self):
        note = "кто подключил группу"
        self.connect_group()
        second = Person(self.dispatcher, self.bot, self.telegram, user_id=8)
        self.telegram.group_admins.add(second.user.id)
        for screen in ("design", "language"):
            data = kb.SettingsCallback(action="open", name=screen, chat=GROUP_ID).pack()
            for person in (self.person, second):
                await person.send("/settings")
                await person.tap_data(data)
            self.assertNotIn(note, self.person.text)
            self.assertIn(note, second.text)

    async def test_the_connecting_person_is_trusted_while_telegram_is_silent(self):
        self.connect_group()
        silent = AsyncMock(
            side_effect=TelegramNetworkError(
                method=methods.GetChatMember(chat_id=GROUP_ID, user_id=1), message="timeout"
            )
        )
        with patch.object(Bot, "get_chat_member", silent):
            self.assertTrue(
                await can_manage_chat(self.bot, self.person.user.id, GROUP_ID)
            )
            self.assertFalse(await can_manage_chat(self.bot, 8, GROUP_ID))
            self.assertFalse(await can_manage_chat(self.bot, self.person.user.id, -5))

    async def test_a_change_held_back_by_the_rights_check_is_shown(self):
        self.connect_group()
        await self.person.send("/settings")
        data = kb.SettingsCallback(action="open", name="commands", chat=GROUP_ID)
        await self.person.tap_data(data.pack())
        taps = {button.text: button.callback_data for button in self.person.buttons}
        arena, meta = (
            next(data for text, data in taps.items() if label in text)
            for label in ("Арена", "Мета")
        )
        release = asyncio.Event()

        async def held(*_):
            return await release.wait()

        with patch.object(settings_handlers, "can_manage_chat", held):
            late = asyncio.create_task(self.person.tap_data(arena))
            await asyncio.sleep(0.05)
        await self.person.tap_data(meta)
        release.set()
        await late
        shown = [button.text for button in self.person.buttons]
        self.assertIn("🚫 Арена", shown)
        self.assertIn("🚫 Мета", shown)

    async def test_a_late_change_ends_the_waiting_for_a_file(self):
        self.connect_group()
        await self.person.send("/settings")
        pick = kb.SettingsCallback(action="pick", name="dust", chat=GROUP_ID, value="hidden")
        release = asyncio.Event()

        async def held(*_):
            return await release.wait()

        with patch.object(settings_handlers, "can_manage_chat", held):
            late = asyncio.create_task(self.person.tap_data(pick.pack()))
            await asyncio.sleep(0.05)
        upload = kb.SettingsCallback(action="upload", name="background")
        await self.person.tap_data(upload.pack())
        release.set()
        await late
        self.assertIn("✅ Скрыта", [button.text for button in self.person.buttons])
        await self.person.send("просто текст")
        self.assertEqual(self.passed_on, ["просто текст"])

    async def test_someone_who_lost_the_rights_cannot_change_the_group(self):
        self.connect_group()
        await self.person.send("/settings")
        await self.person.tap("Мои группы")
        await self.person.tap("Таверна")
        self.telegram.group_admins.clear()
        await self.person.tap("Вид картинки")
        answer = self.telegram.sent(methods.AnswerCallbackQuery)[-1]
        self.assertTrue(answer.show_alert)
        self.assertIn("только её администраторам", answer.text)
        stranger = kb.SettingsCallback(action="pick", name="style", chat=GROUP_ID, value="classic")
        await self.person.tap_data(stranger.pack())
        self.assertEqual(web_db.get_managed_chat(GROUP_ID)["image_style"], "inherit")

    async def test_rights_are_checked_again_when_the_answer_arrives(self):
        self.connect_group()
        prompt = kb.SettingsCallback(action="design", name="save", chat=GROUP_ID)
        await self.person.send("/settings")
        await self.person.tap_data(prompt.pack())
        self.telegram.group_admins.clear()
        await self.person.send("Дизайн группы")
        self.assertIn("только её администраторам", self.person.text)
        self.assertEqual(bot_settings.saved_designs(self.person.user.id), [])

    async def test_a_forgotten_group_leads_to_the_current_settings(self):
        self.telegram.group_admins.add(self.person.user.id)
        await self.person.send("/settings")
        for screen in ("group", "design", "language", "commands"):
            data = kb.SettingsCallback(action="open", name=screen, chat=GROUP_ID)
            await self.person.tap_data(data.pack())
            self.assertIn("Настройки", self.person.text)

    async def test_channels_are_not_listed(self):
        managed_groups.register(-5, "Канал", "channel", self.person.user.id)
        await self.person.send("/settings")
        self.assertIn("Группы: <b>0</b>", self.person.text)
        await self.person.tap("Мои группы")
        link = next(button.url for button in self.person.buttons if button.url)
        self.assertIn("startgroup=settings", link)
        self.assertIn("admin=manage_chat", link)


class GroupConnectionTests(SettingsTestCase):
    async def test_settings_in_a_group_connect_it_to_an_admin(self):
        self.telegram.group_admins.add(self.person.user.id)
        await self.person.send("/settings", chat_id=GROUP_ID)
        self.assertEqual(
            [chat["chat_id"] for chat in managed_groups.groups_of(self.person.user.id)],
            [GROUP_ID],
        )
        self.assertIn("Группа подключена", self.telegram.last_message(GROUP_ID).text)

    async def test_an_administrator_replaces_a_person_without_rights(self):
        # A plain member may add a bot, and an administrator may lose the role.
        first, me = 8, self.person.user.id

        async def in_the_group():
            await self.person.send("/settings", chat_id=GROUP_ID)

        async def in_private():
            message = types.Message(
                message_id=1,
                date=0,
                chat=types.Chat(id=me, type="private"),
                from_user=self.person.user,
            )
            await claim_group(message.as_(self.bot), GROUP_ID)

        for connect in (in_the_group, in_private):
            with self.subTest(connect.__name__):
                managed_groups.register(
                    GROUP_ID, "Таверна", "supergroup", first, replace_owner=True
                )
                self.telegram.group_admins = {first, me}
                await connect()
                self.assertEqual(managed_groups.owner(GROUP_ID), first)
                self.telegram.group_admins = {me}
                await connect()
                self.assertEqual(managed_groups.owner(GROUP_ID), me)

    async def test_members_without_rights_are_refused(self):
        await self.person.send("/settings", chat_id=GROUP_ID)
        self.assertIn("только её администраторам", self.telegram.last_message(GROUP_ID).text)
        self.assertIsNone(web_db.get_managed_chat(GROUP_ID))

    async def test_an_anonymous_admin_finishes_in_private(self):
        anonymous = Person(
            self.dispatcher, self.bot, self.telegram, managed_groups.ANONYMOUS_ADMIN_ID
        )
        group = types.Chat(id=GROUP_ID, type="supergroup", title="Таверна")
        await anonymous.send("/settings", chat_id=GROUP_ID, sender_chat=group)
        button = self.telegram.last_message(GROUP_ID).reply_markup.inline_keyboard[0][0]
        self.assertEqual(button.url, kb.group_claim_url(GROUP_ID))
        self.assertIsNone(web_db.get_managed_chat(GROUP_ID)["added_by"])

    def test_the_private_link_keeps_the_group_id(self):
        for chat_id in (GROUP_ID, 42):
            argument = kb.group_claim_url(chat_id).split("start=", 1)[1]
            self.assertEqual(kb.parse_group_claim(argument), chat_id)
        self.assertIsNone(kb.parse_group_claim("manage_nabc"))

    async def test_a_group_is_remembered_when_the_bot_is_added_and_removed(self):
        def change(status_class, **fields):
            bot_user = types.User(id=9000, is_bot=True, first_name="Deckview")
            left = types.ChatMemberLeft(status="left", user=bot_user)
            now = status_class(user=bot_user, **fields)
            return types.Update(
                update_id=1,
                my_chat_member=types.ChatMemberUpdated(
                    chat=types.Chat(id=GROUP_ID, type="supergroup", title="Таверна"),
                    from_user=self.person.user,
                    date=0,
                    old_chat_member=left,
                    new_chat_member=now,
                ),
            )

        await self.dispatcher.feed_update(
            self.bot, change(types.ChatMemberMember, status="member")
        )
        self.assertEqual(len(managed_groups.groups_of(self.person.user.id)), 1)
        await self.dispatcher.feed_update(
            self.bot, change(types.ChatMemberLeft, status="left")
        )
        self.assertEqual(managed_groups.groups_of(self.person.user.id), [])


if __name__ == "__main__":
    unittest.main()
