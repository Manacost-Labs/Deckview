"""Battlegrounds navigation keyboards."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from deckview.i18n import tr

_PERIOD_BUTTONS: tuple[tuple[str, str, str], ...] = (
    ("last-patch", "⚡ Патч", "⚡ Patch"),
    ("past-seven", "📅 7 дней", "📅 7 days"),
    ("past-three", "🗓️ 3 дня", "🗓️ 3 days"),
)


def battlegrounds_period_keyboard(active: str) -> InlineKeyboardMarkup:
    """Build a stable, scannable period selector."""

    buttons = [
        InlineKeyboardButton(
            text=("✅ " if active == period else "") + tr(label_ru, label_en),
            callback_data=f"comps_period:{period}",
        )
        for period, label_ru, label_en in _PERIOD_BUTTONS
    ]
    return InlineKeyboardMarkup(inline_keyboard=[buttons])
