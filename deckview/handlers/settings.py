"""Bot settings: one message that turns into the screen of the tapped button."""

from __future__ import annotations

import asyncio
import html
import re
from collections.abc import Callable
from contextlib import suppress
from io import BytesIO
from weakref import WeakValueDictionary

from aiogram import Bot, F, Router, types
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

from deckview.handlers import settings_screens as screens
from deckview.handlers.managed_chats import can_manage_chat, connect_group
from deckview.handlers.settings_screens import Screen, ScreenUnavailable
from deckview.i18n import tr, use_language
from deckview.keyboards.main_menu import (
    bot_commands,
    is_menu_label,
    main_menu_keyboard,
    menu_labels,
)
from deckview.keyboards.settings import (
    SettingsCallback,
    choice_label,
    language_label,
)
from deckview.services import bot_settings, managed_groups
from deckview.services.bot_settings import Scope, UploadRequired
from deckview.services.deck_preview import render_preview
from deckview.services.deck_text import find_deck_code

_DOWNLOAD_TIMEOUT_SECONDS = 45
_COLOR = re.compile(r"#[0-9a-fA-F]{6}\b")


class SettingsState(StatesGroup):
    """The bot waits for something that a button cannot say."""

    file = State()
    gradient = State()
    design_name = State()


class _Superseded(Exception):
    """A newer tap of the same person made this one pointless."""


class _LatestTap:
    """Draw one preview per person at a time, always for the latest tap."""

    def __init__(self) -> None:
        self._taps: dict[int, int] = {}
        self._locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

    def begin(self, user_id: int) -> int:
        # Re-inserting keeps the dictionary ordered by the last tap.
        tap = self._taps.pop(user_id, 0) + 1
        self._taps[user_id] = tap
        while len(self._taps) > 2_000:
            self._taps.pop(next(iter(self._taps)))
        return tap

    def check(self, user_id: int, tap: int) -> None:
        if self._taps.get(user_id) != tap:
            raise _Superseded

    async def preview(self, scope: Scope, tap: int) -> bytes | None:
        """The sample deck, or ``None`` when it cannot be drawn now."""
        lock = self._locks.setdefault(scope.user_id, asyncio.Lock())
        async with lock:
            self.check(scope.user_id, tap)
            try:
                photo = await render_preview(scope)
            except Exception as exc:
                print(
                    "[Deckview settings] preview failed: "
                    f"{type(exc).__name__}: {str(exc)[:160]}"
                )
                photo = None
        self.check(scope.user_id, tap)
        return photo


_taps = _LatestTap()


# ── Showing a screen ─────────────────────────────────────────────────────────


def _photo(data: bytes) -> types.BufferedInputFile:
    return types.BufferedInputFile(data, filename="deckview-preview.jpg")


async def _edit(message: types.Message, screen: Screen, photo: bytes | None) -> bool:
    """Turn the message into the screen; ``False`` if Telegram cannot do that."""
    has_photo = bool(message.photo)
    try:
        if photo is not None and has_photo:
            await message.edit_media(
                types.InputMediaPhoto(
                    media=_photo(photo), caption=screen.text, parse_mode="HTML"
                ),
                reply_markup=screen.keyboard,
            )
        elif photo is None and has_photo and (screen.keeps_photo or screen.needs_preview):
            await message.edit_caption(
                caption=screen.text, parse_mode="HTML", reply_markup=screen.keyboard
            )
        elif photo is None and message.text is not None:
            await message.edit_text(
                screen.text, parse_mode="HTML", reply_markup=screen.keyboard
            )
        else:
            return False
    except TelegramBadRequest as exc:
        return "not modified" in str(exc).lower()
    return True


async def _send(
    bot: Bot, chat_id: int, screen: Screen, photo: bytes | None
) -> types.Message:
    if photo is None:
        return await bot.send_message(
            chat_id, screen.text, parse_mode="HTML", reply_markup=screen.keyboard
        )
    return await bot.send_photo(
        chat_id,
        _photo(photo),
        caption=screen.text,
        parse_mode="HTML",
        reply_markup=screen.keyboard,
    )


async def _show(
    callback: types.CallbackQuery, scope: Scope, screen: Screen, tap: int
) -> int:
    """Show the screen in place of the tapped message and return its id."""
    if screen.needs_preview:
        photo = await _taps.preview(scope, tap)
    else:
        _taps.check(scope.user_id, tap)
        photo = screen.photo
    message = callback.message
    if isinstance(message, types.Message):
        if await _edit(message, screen, photo):
            return message.message_id
        with suppress(TelegramAPIError):
            await message.delete()
    sent = await _send(callback.bot, callback.from_user.id, screen, photo)
    return sent.message_id


# ── Entry points ─────────────────────────────────────────────────────────────


async def open_settings(message: types.Message) -> None:
    """Send the first settings screen; in a group, connect the group."""
    user = message.from_user
    if message.chat.type != "private":
        await connect_group(message)
        return
    if user is None:
        return
    bot_settings.remember_user(user.id, user.username, user.first_name)
    screen = screens.home(user.id)
    await message.answer(screen.text, parse_mode="HTML", reply_markup=screen.keyboard)


async def on_settings_command(message: types.Message, state: FSMContext) -> None:
    await state.clear()
    await open_settings(message)


async def set_user_commands(bot: Bot, user_id: int, *, admin: bool) -> None:
    """Show the command menu of one private chat in the active language."""
    try:
        await bot.set_my_commands(
            bot_commands(admin=admin),
            scope=types.BotCommandScopeChat(chat_id=user_id),
        )
    except TelegramAPIError as exc:
        print(f"[Deckview settings] command menu failed: {type(exc).__name__}")


# ── Buttons ──────────────────────────────────────────────────────────────────


def _pick(scope: Scope, name: str, value: str) -> tuple[str, str]:
    """Save the tapped value; return a short notice and the screen to show."""
    if name in bot_settings.OPTIONS:
        try:
            saved = bot_settings.choose(scope, name, value)
        except UploadRequired:
            return "", "background" if name == "style" else name
        return choice_label(name, saved), {
            "style": "background" if saved == "custom" else "design"
        }.get(name, name)
    if name == "blur":
        return f"{bot_settings.set_blur(scope, value)}%", "blur"
    if name == "gradient":
        bot_settings.set_gradient(scope, value)
        return tr("Градиент выбран", "Gradient selected"), "gradients"
    if name == "language":
        return language_label(bot_settings.set_language(scope, value)), "language"
    if name == "cards" and not scope.is_chat:
        bot_settings.set_card_language(scope.user_id, value)
        return tr("Сохранено", "Saved"), "language"
    if name == "buttons" and scope.is_chat:
        managed_groups.set_button_layout(scope.chat_id, value)
        return tr("Сохранено", "Saved"), "buttons"
    if name == "command" and scope.is_chat:
        enabled = managed_groups.toggle_command(scope.chat_id, value)
        return (
            tr("Команда включена", "The command is on")
            if enabled
            else tr("Команда выключена", "The command is off")
        ), "commands"
    raise KeyError(name)


def _change_design(scope: Scope, name: str, value: str) -> str:
    """Apply or delete a saved design and return a short notice."""
    done = (
        bot_settings.apply_design(scope, int(value))
        if name == "apply"
        else bot_settings.delete_design(scope.user_id, int(value))
    )
    if not done:
        return tr("Этого дизайна уже нет", "This design is gone")
    if name == "apply":
        return tr("Дизайн применён", "Design applied")
    return tr("Дизайн удалён", "Design deleted")


async def _announce_language(
    callback: types.CallbackQuery, is_admin: Callable[[int], bool]
) -> None:
    """Reply-keyboard labels change only together with a new message."""
    user_id = callback.from_user.id
    await callback.bot.send_message(
        user_id,
        tr("Меню теперь на русском.", "The menu is in English now."),
        reply_markup=main_menu_keyboard(),
    )
    await set_user_commands(callback.bot, user_id, admin=is_admin(user_id))


async def _handle_button(
    callback: types.CallbackQuery,
    data: SettingsCallback,
    scope: Scope,
    state: FSMContext,
    is_admin: Callable[[int], bool],
    tap: int,
) -> None:
    action, name = data.action, data.name
    if action == "open":
        await callback.answer()
        screen = await screens.build(scope, name)
        shown = await _show(callback, scope, screen, tap)
        if name == "gradients":
            _taps.check(scope.user_id, tap)
            await state.set_state(SettingsState.gradient)
            await state.set_data({"chat": scope.chat_id, "prompt": shown})
        return
    if action == "upload" and name in {"background", "art", "curve"}:
        await callback.answer()
        prompt = await _show(callback, scope, screens.upload_prompt(scope, name), tap)
        _taps.check(scope.user_id, tap)
        await state.set_state(SettingsState.file)
        await state.set_data(
            {"chat": scope.chat_id, "target": name, "prompt": prompt}
        )
        return
    if action == "design" and name == "save":
        await callback.answer()
        prompt = await _show(callback, scope, screens.design_name_prompt(scope), tap)
        _taps.check(scope.user_id, tap)
        await state.set_state(SettingsState.design_name)
        await state.set_data({"chat": scope.chat_id, "prompt": prompt})
        return
    if action == "design" and name == "ask":
        await callback.answer()
        screen = screens.designs(scope, deleting=int(data.value))
        await _show(callback, scope, screen, tap)
        return
    if action == "close":
        await callback.answer()
        if isinstance(callback.message, types.Message):
            with suppress(TelegramAPIError):
                await callback.message.delete()
        return

    old_language = bot_settings.language_choice(scope)
    if action == "pick":
        notice, next_screen = _pick(scope, name, data.value)
    elif action == "design" and name in {"apply", "delete"}:
        notice, next_screen = _change_design(scope, name, data.value), "designs"
    elif action == "clear" and name == "background":
        bot_settings.clear_background(scope)
        notice, next_screen = tr("Фон убран", "Background removed"), "background"
    else:
        raise KeyError(action)
    # The change is saved, so its screen is the current one, even if a rights
    # check held this tap back while a later one was already shown. An answer
    # that the later screen asked for is no longer expected.
    tap = _taps.begin(scope.user_id)
    await state.clear()

    if name == "language" and not scope.is_chat:
        with use_language(data.value):
            await callback.answer(notice)
            with suppress(_Superseded):
                await _show(callback, scope, screens.language(scope), tap)
            if data.value != old_language:
                await _announce_language(callback, is_admin)
        return
    await callback.answer(notice)
    screen = await screens.build(scope, next_screen, changed=True)
    await _show(callback, scope, screen, tap)


async def on_outdated_button(callback: types.CallbackQuery, state: FSMContext) -> None:
    """Open the current settings from a button of a previous release."""
    await state.clear()
    tap = _taps.begin(callback.from_user.id)
    with suppress(TelegramAPIError):  # The tap may have been answered already.
        await callback.answer(
            tr("Настройки обновились, открываю новые.", "The settings have changed.")
        )
    scope = Scope(callback.from_user.id)
    with suppress(_Superseded):
        await _show(callback, scope, screens.home(scope.user_id), tap)


# ── Messages the bot waits for ───────────────────────────────────────────────


def _means_something_else(message: types.Message) -> bool:
    """A command, a menu button or a deck code instead of the awaited answer."""
    text = (message.text or "").strip()
    return (
        text.startswith("/") or is_menu_label(text) or find_deck_code(text) is not None
    )


def _is_answer(message: types.Message) -> bool:
    return not _means_something_else(message)


async def on_something_else(message: types.Message, state: FSMContext) -> None:
    """Stop waiting and let the usual handler take the message."""
    await state.clear()
    raise SkipHandler


async def _answer_scope(message: types.Message, state: FSMContext) -> Scope | None:
    """Whose settings the answer belongs to, with the rights checked again."""
    scope = Scope(message.from_user.id, int((await state.get_data()).get("chat") or 0))
    if scope.is_chat and not await can_manage_chat(
        message.bot, scope.user_id, scope.chat_id
    ):
        await state.clear()
        await message.answer(_admins_only())
        return None
    return scope


async def _finish_answer(
    message: types.Message, state: FSMContext, scope: Scope, name: str, notice: str
) -> None:
    """Replace the prompt with the changed screen below the user's message."""
    prompt = (await state.get_data()).get("prompt")
    await state.clear()
    screen = await screens.build(scope, name, changed=True)
    screen.text = f"✅ {html.escape(notice)}\n\n{screen.text}"
    with suppress(_Superseded):
        photo = await _taps.preview(scope, _taps.begin(scope.user_id))
        await _send(message.bot, message.chat.id, screen, photo)
    if prompt:
        with suppress(TelegramAPIError):
            await message.bot.delete_message(message.chat.id, int(prompt))


async def on_file(message: types.Message, state: FSMContext) -> None:
    scope = await _answer_scope(message, state)
    if scope is None:
        return
    target = str((await state.get_data())["target"])
    file = message.photo[-1] if message.photo else message.document
    if (file.file_size or 0) > bot_settings.MAX_UPLOAD_BYTES:
        await message.answer(
            tr(
                "Файл больше 20 МБ. Пришлите картинку поменьше.",
                "The file is larger than 20 MB. Send a smaller picture.",
            )
        )
        return
    buffer = BytesIO()
    try:
        await asyncio.wait_for(
            message.bot.download(file, destination=buffer), _DOWNLOAD_TIMEOUT_SECONDS
        )
        await asyncio.to_thread(
            bot_settings.store_upload, scope, target, buffer.getvalue()
        )
    except ValueError as exc:
        await message.answer(
            tr("Картинка не подошла: ", "The picture was not accepted: ")
            + html.escape(str(exc))
            + "."
        )
        return
    except Exception as exc:
        print(f"[Deckview settings] upload failed: {type(exc).__name__}")
        await message.answer(
            tr(
                "Не удалось получить картинку. Пришлите её ещё раз.",
                "The picture could not be received. Please send it again.",
            )
        )
        return
    await _finish_answer(
        message, state, scope, target, tr("Картинка загружена.", "Picture uploaded.")
    )


async def on_gradient(message: types.Message, state: FSMContext) -> None:
    colors = _COLOR.findall(message.text or "")
    if len(colors) != 2:
        await message.answer(
            tr(
                "Нужны два цвета, например <code>#1E163D #A15BB4</code>.",
                "Two colors are needed, for example <code>#1E163D #A15BB4</code>.",
            ),
            parse_mode="HTML",
        )
        return
    scope = await _answer_scope(message, state)
    if scope is None:
        return
    bot_settings.set_gradient(scope, ",".join(colors))
    await _finish_answer(
        message, state, scope, "background", tr("Градиент выбран.", "Gradient selected.")
    )


async def on_design_name(message: types.Message, state: FSMContext) -> None:
    name = " ".join((message.text or "").split())
    if not 0 < len(name) <= bot_settings.MAX_DESIGN_NAME_LENGTH:
        await message.answer(
            tr(
                "Пришлите название текстом, до 32 символов.",
                "Send the name as text, up to 32 characters.",
            )
        )
        return
    scope = await _answer_scope(message, state)
    if scope is None:
        return
    saved = bot_settings.save_design(scope, name)
    await _finish_answer(
        message,
        state,
        scope,
        "designs",
        tr(f"Дизайн «{saved}» сохранён.", f"Design “{saved}” saved."),
    )


async def on_not_a_file(message: types.Message) -> None:
    await message.answer(
        tr(
            "Жду картинку: фотографию или файл JPEG, PNG или WEBP.",
            "Waiting for a picture: a photo or a JPEG, PNG or WEBP file.",
        )
    )


def _admins_only() -> str:
    return tr(
        "Настройки группы доступны только её администраторам.",
        "Only administrators can change the group settings.",
    )


def create_settings_router(*, is_admin: Callable[[int], bool]) -> Router:
    """The router must come first: it hands over everything it does not want."""
    router = Router(name="settings")

    async def on_button(
        callback: types.CallbackQuery,
        callback_data: SettingsCallback,
        state: FSMContext,
    ) -> None:
        await state.clear()
        scope = Scope(callback.from_user.id, callback_data.chat)
        tap = _taps.begin(scope.user_id)
        if scope.is_chat and not await can_manage_chat(
            callback.bot, scope.user_id, scope.chat_id
        ):
            await callback.answer(_admins_only(), show_alert=True)
            return
        try:
            await _handle_button(callback, callback_data, scope, state, is_admin, tap)
        except _Superseded:
            return
        except (KeyError, ValueError, ScreenUnavailable):
            await on_outdated_button(callback, state)

    router.message.register(on_settings_command, Command("settings"))
    router.message.register(
        on_settings_command, F.text.in_(menu_labels("settings"))
    )
    router.callback_query.register(on_button, SettingsCallback.filter())
    router.callback_query.register(
        on_outdated_button, F.data.startswith("settings_")
    )

    waits_for_file = StateFilter(SettingsState.file)
    router.message.register(on_file, waits_for_file, F.photo | F.document)
    router.message.register(on_not_a_file, waits_for_file, _is_answer)
    router.message.register(
        on_gradient, StateFilter(SettingsState.gradient), _is_answer
    )
    router.message.register(
        on_design_name, StateFilter(SettingsState.design_name), _is_answer
    )
    # Last on purpose: after SkipHandler the message goes to the next router.
    router.message.register(on_something_else, StateFilter(SettingsState))
    return router
