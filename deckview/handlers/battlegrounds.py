"""Telegram-facing Battlegrounds handlers."""

from __future__ import annotations

from aiogram import F, Router, types
from aiogram.filters import Command

from deckview.i18n import tr
from deckview.keyboards.battlegrounds import battlegrounds_period_keyboard
from deckview.keyboards.main_menu import menu_labels
from deckview.services.battlegrounds_service import BattlegroundsService


def _unavailable(exc: Exception) -> str:
    print(f"[Deckview] battlegrounds data failed: {type(exc).__name__}: {str(exc)[:300]}")
    return tr(
        "Данные Полей сражений сейчас не загружаются. Попробуйте чуть позже.",
        "Battlegrounds data is not loading right now. Please try a bit later.",
    )


def create_battlegrounds_router(
    service: BattlegroundsService | None = None,
) -> Router:
    """Create an isolated Battlegrounds router with an injectable service."""

    battlegrounds_service = service or BattlegroundsService()
    router = Router(name="battlegrounds")

    @router.message(Command("comps"))
    @router.message(F.text.in_(menu_labels("battlegrounds")))
    async def battlegrounds_overview(message: types.Message) -> None:
        status = await message.answer(
            tr(
                "⏳ <b>Загружаю данные Полей сражений…</b>",
                "⏳ <b>Loading Battlegrounds data…</b>",
            )
        )
        try:
            text = await battlegrounds_service.overview("last-patch")
            await status.edit_text(
                text,
                reply_markup=battlegrounds_period_keyboard("last-patch"),
            )
        except Exception as exc:
            await status.edit_text(_unavailable(exc))

    @router.callback_query(F.data.startswith("comps_period:"))
    async def battlegrounds_period(callback: types.CallbackQuery) -> None:
        period = callback.data.split(":", 1)[1]
        if period not in battlegrounds_service.periods:
            await callback.answer(
                tr("Неверный период.", "Unknown period."), show_alert=True
            )
            return
        await callback.answer()
        try:
            text = await battlegrounds_service.overview(period)
            await callback.message.edit_text(
                text,
                reply_markup=battlegrounds_period_keyboard(period),
            )
        except Exception as exc:
            # Keep the period buttons: another period may still load.
            await callback.message.edit_text(
                _unavailable(exc), reply_markup=battlegrounds_period_keyboard(period)
            )

    return router
