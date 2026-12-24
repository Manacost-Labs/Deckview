"""An in-memory Telegram: handlers run for real, only the network is replaced."""

from __future__ import annotations

import re
import tempfile
from collections.abc import AsyncGenerator
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from unittest.mock import patch

from aiogram import Bot, Dispatcher, methods, types
from aiogram.client.session.base import BaseSession
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest

from deckview.repositories import web as web_db

BOT = types.User(id=9000, is_bot=True, first_name="Deckview", username="deckview_test_bot")
GROUP_ID = -1001234567890


class _BalancedTags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.open: list[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        self.open.append(tag)

    def handle_endtag(self, tag: str) -> None:
        assert self.open and self.open.pop() == tag, f"unbalanced </{tag}>"


def check_text(text: str, limit: int) -> None:
    """Telegram refuses broken HTML and texts over the limit."""
    parser = _BalancedTags()
    parser.feed(text)
    parser.close()
    assert not parser.open, f"unclosed {parser.open}: {text}"
    visible = re.sub(r"<[^>]+>", "", text)
    assert 0 < len(visible) <= limit, f"{len(visible)} characters: {text}"


def check_keyboard(markup: Any) -> None:
    if not isinstance(markup, types.InlineKeyboardMarkup):
        return
    for row in markup.inline_keyboard:
        assert row, "an empty row"
        for button in row:
            assert button.text.strip() or button.icon_custom_emoji_id, button
            assert button.callback_data or button.url or button.copy_text, button
            assert len((button.callback_data or "").encode()) <= 64, button


class FakeTelegram(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[methods.TelegramMethod[Any]] = []
        self.messages: dict[tuple[int, int], types.Message] = {}
        self.files: dict[str, bytes] = {}
        self.group_admins: set[int] = set()
        self._next_id = 100

    async def close(self) -> None:
        return None

    def sent(self, kind: type) -> list[Any]:
        return [call for call in self.calls if isinstance(call, kind)]

    def last_message(self, chat_id: int) -> types.Message:
        return self.messages[max(key for key in self.messages if key[0] == chat_id)]

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,
        chunk_size: int = 65_536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes, None]:
        yield self.files[url.rsplit("/", 1)[1]]

    async def make_request(
        self, bot: Bot, method: methods.TelegramMethod[Any], timeout: int | None = None
    ) -> Any:
        self.calls.append(method)
        if isinstance(method, methods.GetMe):
            return BOT
        if isinstance(method, (methods.AnswerCallbackQuery, methods.SetMyCommands)):
            return True
        if isinstance(method, methods.GetFile):
            return types.File(
                file_id=method.file_id, file_unique_id="u", file_path=method.file_id
            )
        if isinstance(method, methods.GetChatMember):
            user = types.User(id=method.user_id, is_bot=False, first_name="Member")
            if method.user_id in self.group_admins:
                return types.ChatMemberOwner(
                    status=ChatMemberStatus.CREATOR, user=user, is_anonymous=False
                )
            return types.ChatMemberMember(status=ChatMemberStatus.MEMBER, user=user)
        if isinstance(method, methods.DeleteMessage):
            if self.messages.pop((method.chat_id, method.message_id), None) is None:
                raise TelegramBadRequest(method, "message to delete not found")
            return True
        if isinstance(
            method, (methods.SendMessage, methods.SendPhoto, methods.SendDocument)
        ):
            return self._store(bot, method, self._new_id(), int(method.chat_id))
        if isinstance(
            method,
            (methods.EditMessageText, methods.EditMessageCaption, methods.EditMessageMedia),
        ):
            return self._edit(bot, method)
        raise AssertionError(f"Unexpected Telegram method: {type(method).__name__}")

    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _edit(self, bot: Bot, method: Any) -> types.Message:
        key = (int(method.chat_id), int(method.message_id))
        old = self.messages.get(key)
        if old is None:
            raise TelegramBadRequest(method, "message to edit not found")
        is_text = isinstance(method, methods.EditMessageText)
        if is_text and old.photo or not is_text and not old.photo:
            raise TelegramBadRequest(method, "there is no such field to edit")
        new = self._store(bot, method, key[1], key[0])
        if not isinstance(method, methods.EditMessageMedia) and (
            (new.text, new.caption, new.reply_markup)
            == (old.text, old.caption, old.reply_markup)
        ):
            raise TelegramBadRequest(method, "message is not modified")
        return new

    def _store(self, bot: Bot, method: Any, message_id: int, chat_id: int) -> types.Message:
        media = getattr(method, "media", None)
        text = getattr(method, "text", None)
        caption = getattr(media or method, "caption", None)
        if text is not None:
            check_text(text, 4096)
        if caption is not None:
            check_text(caption, 1024)
        markup = getattr(method, "reply_markup", None)
        check_keyboard(markup)
        message = types.Message(
            message_id=message_id,
            date=datetime.now(timezone.utc),
            chat=types.Chat(id=chat_id, type="private" if chat_id > 0 else "supergroup"),
            from_user=BOT,
            text=text,
            caption=caption,
            photo=None
            if text is not None
            else [types.PhotoSize(file_id="p", file_unique_id="p", width=1, height=1)],
            reply_markup=markup
            if isinstance(markup, types.InlineKeyboardMarkup)
            else None,
        ).as_(bot)
        self.messages[chat_id, message_id] = message
        return message


class Person:
    """Somebody who writes to the bot and taps its buttons."""

    def __init__(
        self,
        dispatcher: Dispatcher,
        bot: Bot,
        telegram: FakeTelegram,
        user_id: int = 7,
        language_code: str = "ru",
    ) -> None:
        self.dispatcher = dispatcher
        self.bot = bot
        self.telegram = telegram
        self.user = types.User(
            id=user_id, is_bot=False, first_name="Игрок", language_code=language_code
        )

    async def _feed(self, **event: Any) -> None:
        await self.dispatcher.feed_update(self.bot, types.Update(update_id=1, **event))

    async def send(self, text: str | None = None, *, chat_id: int = 0, **content: Any) -> None:
        chat_id = chat_id or self.user.id
        private = chat_id > 0
        await self._feed(
            message=types.Message(
                message_id=self.telegram._new_id(),
                date=datetime.now(timezone.utc),
                chat=types.Chat(
                    id=chat_id,
                    type="private" if private else "supergroup",
                    title=None if private else "Таверна",
                ),
                from_user=self.user,
                text=text,
                **content,
            )
        )

    async def send_photo(self, data: bytes) -> None:
        self.telegram.files["upload"] = data
        await self.send(
            photo=[
                types.PhotoSize(
                    file_id="upload", file_unique_id="u", width=1, height=1, file_size=len(data)
                )
            ]
        )

    @property
    def screen(self) -> types.Message:
        return self.telegram.last_message(self.user.id)

    @property
    def text(self) -> str:
        return self.screen.text or self.screen.caption or ""

    @property
    def buttons(self) -> list[types.InlineKeyboardButton]:
        markup = self.screen.reply_markup
        return [button for row in markup.inline_keyboard for button in row] if markup else []

    async def tap_data(self, data: str, message: types.Message | None = None) -> None:
        await self._feed(
            callback_query=types.CallbackQuery(
                id="tap",
                chat_instance="chat",
                from_user=self.user,
                data=data,
                message=message or self.screen,
            )
        )

    async def tap(self, label: str) -> None:
        """Tap the only button whose text contains ``label``."""
        found = [button for button in self.buttons if label in button.text]
        assert len(found) == 1, (label, [button.text for button in self.buttons])
        await self.tap_data(found[0].callback_data)


class TemporaryDatabase:
    """Mixin for test cases: a fresh bot database for every test."""

    def setUp(self) -> None:
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        replaced = patch.object(
            web_db, "WEB_DATABASE_PATH", str(Path(directory.name) / "deckview.db")
        )
        replaced.start()
        self.addCleanup(replaced.stop)
        web_db._db_initialized = False
        self.addCleanup(setattr, web_db, "_db_initialized", False)
        web_db.init_db()
