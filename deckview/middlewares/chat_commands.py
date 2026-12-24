"""Respect the commands an administrator switched off in a group."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware

from deckview.i18n import tr
from deckview.repositories.web import is_managed_chat_command_enabled


class ManagedChatCommandMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[Any, dict[str, Any]], Awaitable[Any]],
        event: Any,
        data: dict[str, Any],
    ) -> Any:
        text = str(event.text or "").strip()
        if event.chat.type != "private" and text.startswith("/") and len(text) > 1:
            command = text[1:].split(maxsplit=1)[0].split("@", 1)[0].lower()
            if command and not is_managed_chat_command_enabled(event.chat.id, command):
                await event.answer(
                    tr(
                        "Администратор отключил эту команду в группе.",
                        "An administrator switched this command off here.",
                    )
                )
                return None
        return await handler(event, data)
