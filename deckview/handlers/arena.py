"""Telegram-facing Arena handlers."""

from __future__ import annotations

from aiogram import F, Router, types
from aiogram.filters import Command

from deckview.i18n import tr
from deckview.keyboards.main_menu import menu_labels
from deckview.services.arena_service import ArenaService


def _unavailable(exc: Exception) -> str:
    print(f"[Deckview] arena data failed: {type(exc).__name__}: {str(exc)[:300]}")
    return tr(
        "Данные Арены сейчас не загружаются. Попробуйте чуть позже.",
        "Arena data is not loading right now. Please try a bit later.",
    )


def create_arena_router(service: ArenaService | None = None) -> Router:
    """Create an isolated Arena router with an injectable service."""

    arena_service = service or ArenaService()
    router = Router(name="arena")

    @router.message(Command("arena"))
    @router.message(F.text.in_(menu_labels("arena")))
    async def arena_overview(message: types.Message) -> None:
        try:
            text = await arena_service.current_overview()
        except Exception as exc:
            text = _unavailable(exc)
        await message.answer(text)

    @router.callback_query(F.data.startswith("arena_view:"))
    @router.callback_query(F.data.startswith("arena_period:"))
    async def arena_legacy_button(callback: types.CallbackQuery) -> None:
        await callback.answer(
            tr("Показываю актуальные данные Арены.", "Showing current Arena data.")
        )
        try:
            text = await arena_service.current_overview()
        except Exception as exc:
            text = _unavailable(exc)
        await callback.message.edit_text(text)

    return router
