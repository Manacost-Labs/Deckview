"""Caption under a finished deck image, in the active language."""

from __future__ import annotations

import html
from typing import Any

from deckview.config import (
    CLASS_EMOJI_ID_MAP,
    MODE_EMOJI_ID_MAP,
    PREMIUM_EMOJI_ID,
    normalize_deck_class_name,
)
from deckview.i18n import (
    LANGUAGE_EN,
    class_name,
    current_language,
    format_number,
    mode_name,
    tr,
)


def _icon(emoji_id: str | None, fallback: str) -> str:
    return f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji> ' if emoji_id else ""


def dust_line(cost: int | None) -> str:
    return (
        f"<b>{tr('Пыль', 'Dust')}:</b> {format_number(cost or 0)}"
        f' <tg-emoji emoji-id="{PREMIUM_EMOJI_ID}">💎</tg-emoji>'
    )


def build_deck_caption(
    deck_class: str | None, deck_mode: str | None, cost: int | None
) -> str:
    """Class, mode and craft price. Class and mode arrive in Russian."""
    normalized_class = normalize_deck_class_name(deck_class)
    class_text = class_name(normalized_class) or tr("Неизвестно", "Unknown")
    mode = deck_mode or "Стандарт"
    return "\n".join(
        (
            f"{_icon(CLASS_EMOJI_ID_MAP.get(normalized_class or ''), '🛡️')}"
            f"<b>{tr('Класс', 'Class')}:</b> {html.escape(class_text)}",
            f"{_icon(MODE_EMOJI_ID_MAP.get(mode), '🎮')}"
            f"<b>{tr('Режим', 'Format')}:</b> {html.escape(mode_name(mode) or mode)}",
            dust_line(cost),
        )
    )


def caption_with_archetype(caption: str, archetype_info: dict[str, Any] | None) -> str:
    """Prepend the recognized archetype: Russian name plus the original one."""
    if not isinstance(archetype_info, dict) or not archetype_info.get("success"):
        return caption
    name = str(archetype_info.get("archetype") or "").strip()
    original = str(archetype_info.get("archetype_raw") or "").strip()
    if not name:
        return caption
    if current_language() == LANGUAGE_EN:
        text = html.escape(original or name)
    else:
        text = html.escape(name)
        if original and original.lower() != name.lower():
            text += f" <i>({html.escape(original)})</i>"
    return f"<b>{tr('Архетип', 'Archetype')}:</b> {text}\n{caption}"
