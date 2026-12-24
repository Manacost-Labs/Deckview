"""Explicit high resolution document delivery via /hq CODE [title]."""

import asyncio
from collections.abc import Callable
from typing import Any

from aiogram import Router, types
from aiogram.filters import Command, CommandObject

from deckview.i18n import tr
from deckview.services.high_resolution_service import HighResolutionService
from deckview.services.image_theme import job_payload, theme_for_context


def create_high_resolution_router(
    *,
    service: HighResolutionService | None = None,
    image_theme_provider: Callable[..., dict[str, Any]] = theme_for_context,
) -> Router:
    router = Router(name="high_resolution")
    renderer = service or HighResolutionService()

    @router.message(Command("hq"))
    async def high_resolution_command(
        message: types.Message, command: CommandObject
    ) -> None:
        args = (command.args or "").strip().split(maxsplit=1)
        if not args:
            await message.reply(
                tr(
                    "Отправьте <code>/hq КОД_КОЛОДЫ</code>, и я пришлю JPG до "
                    "3840 px файлом, без сжатия Telegram. После кода можно "
                    "добавить название.",
                    "Send <code>/hq DECK_CODE</code> and get a JPG up to "
                    "3840 px as a file, without Telegram compression. A title "
                    "can follow the code.",
                )
            )
            return
        user = message.from_user
        theme = await asyncio.to_thread(
            image_theme_provider, user.id if user else None, message.chat.id
        )
        status = await message.reply(
            tr(
                "Собираю колоду в высоком разрешении…",
                "Drawing the deck in high resolution…",
            )
        )
        payload = {
            "deck_code": args[0],
            "deck_name": args[1] if len(args) > 1 else None,
            "chat_id": message.chat.id,
            "chat_type": message.chat.type,
            "message_thread_id": message.message_thread_id,
            "reply_to_message_id": message.message_id,
            "status_chat_id": message.chat.id,
            "status_message_id": status.message_id,
            "user": {"id": user.id} if user else {},
            **job_payload(theme),
        }
        try:
            job_id = await renderer.submit(payload)
        except (ValueError, TypeError, IndexError):
            await status.edit_text(
                tr(
                    "Не удалось прочитать код колоды. Проверьте код после /hq.",
                    "The deck code could not be read. Check the code after /hq.",
                )
            )
            return
        if not job_id:
            await status.edit_text(
                tr(
                    "Очередь генерации сейчас недоступна. Повторите /hq чуть позже.",
                    "The render queue is not available now. Try /hq a bit later.",
                )
            )

    return router
