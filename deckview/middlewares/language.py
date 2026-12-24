"""Answer every update in the language chosen by the person or the group."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware, types

from deckview.i18n import DEFAULT_LANGUAGE, use_language
from deckview.services.image_theme import language_for_context

LanguageResolver = Callable[[int | None, int | None], str]


class LanguageMiddleware(BaseMiddleware):
    def __init__(self, resolver: LanguageResolver = language_for_context) -> None:
        self._resolver = resolver

    async def __call__(
        self,
        handler: Callable[[Any, dict[str, Any]], Awaitable[Any]],
        event: Any,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        carrier = event.message if isinstance(event, types.CallbackQuery) else event
        chat = getattr(carrier, "chat", None)
        group_id = chat.id if chat is not None and chat.type != "private" else None
        try:
            language = self._resolver(user.id if user else None, group_id)
        except Exception as exc:
            # The language must never cost the user an answer.
            print(f"[Deckview] language lookup failed: {type(exc).__name__}: {exc}")
            language = DEFAULT_LANGUAGE
        with use_language(language):
            return await handler(event, data)
