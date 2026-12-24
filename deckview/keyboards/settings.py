"""Settings keyboards, the same ones for a person and for a group.

``chat`` is 0 for personal settings. Every screen except the first one ends
with a way back, and a value that needs an upload is offered only after it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from deckview.i18n import LANGUAGE_EN, LANGUAGE_LABELS, LANGUAGE_RU, tr
from deckview.keyboards.deck_actions import (
    DECK_BUTTON_LAYOUTS,
    deck_button_layout_label,
    normalize_deck_button_layout,
)
from image_creator.custom_background import BLUR_STRENGTHS, GRADIENT_PRESETS
from image_creator.font_catalog import FONT_OPTIONS

INHERIT = "inherit"
BOT_URL = "https://t.me/manacostcard_bot"
# Asking for the smallest admin right keeps anti-spam bots from removing us.
ADD_TO_GROUP_URL = f"{BOT_URL}?startgroup=settings&admin=manage_chat"
PRIVATE_SETTINGS_URL = f"{BOT_URL}?start=settings"
_CLAIM_PREFIX = "manage_"
_MAX_GROUPS = 40


class SettingsCallback(CallbackData, prefix="set"):
    """``set:<action>:<name>:<chat>:<value>``, well below 64 bytes."""

    action: str
    name: str = ""
    chat: int = 0
    value: str = ""


# ── Labels ───────────────────────────────────────────────────────────────────

_CHOICE_LABELS = {
    ("style", "parchment"): ("Пергамент", "Parchment"),
    ("style", "classic"): ("Классика", "Classic"),
    ("style", "custom"): ("Свой фон", "Custom"),
    ("size", "small"): ("Маленький", "Small"),
    ("size", "normal"): ("Обычный", "Normal"),
    ("size", "large"): ("Крупный", "Large"),
    ("size", "xlarge"): ("Очень крупный", "Extra large"),
    ("size", "huge"): ("Огромный", "Huge"),
    ("dust", "normal"): ("Обычная", "Normal"),
    ("dust", "large"): ("Крупная", "Large"),
    ("dust", "hidden"): ("Скрыта", "Hidden"),
    ("curve", "chart"): ("График", "Chart"),
    ("curve", "hidden"): ("Скрыта", "Hidden"),
    ("curve", "image"): ("Своя картинка", "Own picture"),
    ("art", "class"): ("Арт класса", "Class art"),
    ("art", "logo"): ("Свой логотип", "Own logo"),
}
_COMMAND_LABELS = {
    "card": ("Карты", "Cards"),
    "meta": ("Мета", "Meta"),
    "arena": ("Арена", "Arena"),
    "comps": ("Поля сражений", "Battlegrounds"),
    "compare": ("Сравнение", "Compare"),
    "findwith": ("Поиск колод", "Deck search"),
}


def choice_label(option: str, value: str) -> str:
    if value == INHERIT:
        return tr("Как у меня", "Same as mine")
    if option == "font":
        if value in FONT_OPTIONS:
            return str(FONT_OPTIONS[value]["label"])
        return tr("Авто", "Auto")
    return tr(*_CHOICE_LABELS[option, value])


def language_label(value: str) -> str:
    if value == INHERIT:
        return choice_label("language", INHERIT)
    return LANGUAGE_LABELS[value]


def _button(
    text: str,
    action: str,
    name: str = "",
    *,
    chat: int = 0,
    value: Any = "",
    active: bool = False,
) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text=f"✅ {text}" if active else text,
        callback_data=SettingsCallback(
            action=action, name=name, chat=chat, value=str(value)
        ).pack(),
    )


def _open(text: str, screen: str, chat: int = 0) -> InlineKeyboardButton:
    return _button(text, "open", screen, chat=chat)


def _back(screen: str, chat: int = 0, text: str | None = None) -> list[InlineKeyboardButton]:
    return [_open(f"← {text or tr('Назад', 'Back')}", screen, chat)]


def _rows(
    buttons: Iterable[InlineKeyboardButton], columns: int
) -> list[list[InlineKeyboardButton]]:
    items = list(buttons)
    return [items[index : index + columns] for index in range(0, len(items), columns)]


def _markup(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[row for row in rows if row])


# ── Home and language ────────────────────────────────────────────────────────


def home_keyboard(language: str, groups_count: int) -> InlineKeyboardMarkup:
    groups = tr("👥 Мои группы", "👥 My groups")
    return _markup(
        [_open(tr("🎨 Вид картинки колоды", "🎨 Deck image look"), "design")],
        [
            _open(f"🌐 {tr('Язык', 'Language')} · {language_label(language)}", "language"),
            _open(f"{groups} · {groups_count}" if groups_count else groups, "groups"),
        ],
        [_button(tr("✖️ Закрыть", "✖️ Close"), "close")],
    )


def language_keyboard(language: str, card_language: str) -> InlineKeyboardMarkup:
    """The interface language, then the language of the card pictures."""
    card_labels = {
        "auto": tr("🃏 Карты: как язык бота", "🃏 Cards: same as the bot"),
        LANGUAGE_RU: tr("🃏 Русские", "🃏 Russian"),
        LANGUAGE_EN: tr("🃏 Английские", "🃏 English"),
    }
    cards = [
        _button(text, "pick", "cards", value=code, active=code == card_language)
        for code, text in card_labels.items()
    ]
    return _markup(
        _language_buttons((LANGUAGE_RU, LANGUAGE_EN), language),
        cards[:1],
        cards[1:],
        _back("home"),
    )


def chat_language_keyboard(chat: int, language: str) -> InlineKeyboardMarkup:
    return _markup(
        _language_buttons((INHERIT,), language, chat),
        _language_buttons((LANGUAGE_RU, LANGUAGE_EN), language, chat),
        _back("group", chat),
    )


def _language_buttons(
    codes: Iterable[str], active: str, chat: int = 0
) -> list[InlineKeyboardButton]:
    return [
        _button(
            language_label(code),
            "pick",
            "language",
            chat=chat,
            value=code,
            active=code == active,
        )
        for code in codes
    ]


def switch_to_english_keyboard() -> InlineKeyboardMarkup:
    """Offered at /start to people whose Telegram is not in Russian."""
    return _markup([_button("🌐 English", "pick", "language", value=LANGUAGE_EN)])


# ── Deck image look ──────────────────────────────────────────────────────────


def design_keyboard(style: str, chat: int = 0) -> InlineKeyboardMarkup:
    def style_button(value: str) -> InlineKeyboardButton:
        return _button(
            choice_label("style", value),
            "pick",
            "style",
            chat=chat,
            value=value,
            active=value == style,
        )

    styles = [style_button(value) for value in ("parchment", "classic", "custom")]
    return _markup(
        *(
            ([style_button(INHERIT), styles[0]], styles[1:])
            if chat
            else (styles,)
        ),
        [
            _open(tr("🔤 Шрифт", "🔤 Font"), "font", chat),
            _open(tr("↕️ Размер", "↕️ Size"), "size", chat),
        ],
        [
            _open(tr("💎 Пыль", "💎 Dust"), "dust", chat),
            _open(tr("📊 Манакривая", "📊 Mana curve"), "curve", chat),
        ],
        [
            _open(tr("🛡 Арт внизу", "🛡 Bottom art"), "art", chat),
            _open(tr("📚 Мои дизайны", "📚 My designs"), "designs", chat),
        ],
        _back("group" if chat else "home", chat),
    )


_OPTION_COLUMNS = {"font": 2, "size": 2, "dust": 3, "curve": 2, "art": 2}


def option_keyboard(
    option: str, values: Iterable[str], active: str, chat: int = 0
) -> InlineKeyboardMarkup:
    """One setting of the look: its values, an upload if it takes one, back."""

    def value_button(value: str) -> InlineKeyboardButton:
        return _button(
            choice_label(option, value),
            "pick",
            option,
            chat=chat,
            value=value,
            active=value == active,
        )

    upload = {
        "curve": tr("⬆️ Загрузить картинку", "⬆️ Upload a picture"),
        "art": tr("⬆️ Загрузить логотип", "⬆️ Upload a logo"),
    }.get(option)
    return _markup(
        [value_button(INHERIT)] if chat else [],
        *_rows(map(value_button, values), _OPTION_COLUMNS[option]),
        [_button(upload, "upload", option, chat=chat)] if upload else [],
        _back("design", chat),
    )


def background_keyboard(
    kind: str | None, blur: int, chat: int = 0
) -> InlineKeyboardMarkup:
    return _markup(
        [
            _button(
                tr("🖼 Загрузить", "🖼 Upload"), "upload", "background", chat=chat
            ),
            _open(tr("🌈 Градиенты", "🌈 Gradients"), "gradients", chat),
        ],
        [_open(f"{tr('🫧 Размытие', '🫧 Blur')} · {blur}%", "blur", chat)]
        if kind == "image"
        else [],
        [_button(tr("🗑 Убрать фон", "🗑 Remove"), "clear", "background", chat=chat)]
        if kind
        else [],
        _back("design", chat),
    )


def blur_keyboard(active: int, chat: int = 0) -> InlineKeyboardMarkup:
    return _markup(
        *_rows(
            (
                _button(
                    f"{strength}%",
                    "pick",
                    "blur",
                    chat=chat,
                    value=strength,
                    active=strength == active,
                )
                for strength in BLUR_STRENGTHS
            ),
            2,
        ),
        _back("background", chat),
    )


def gradients_keyboard(active_colors: str | None, chat: int = 0) -> InlineKeyboardMarkup:
    return _markup(
        *_rows(
            (
                _button(
                    tr(label_ru, label_en),
                    "pick",
                    "gradient",
                    chat=chat,
                    value=key,
                    active=colors == active_colors,
                )
                for key, (label_ru, label_en, colors) in GRADIENT_PRESETS.items()
            ),
            2,
        ),
        _back("background", chat),
    )


def designs_keyboard(
    designs: Iterable[dict[str, Any]], chat: int = 0, *, deleting: int | None = None
) -> InlineKeyboardMarkup:
    rows = []
    for design in designs:
        design_id = int(design["id"])
        name = str(design["name"])
        if design_id == deleting:
            rows.append(
                [
                    _button(
                        tr(f"🗑 Удалить «{name}»", f"🗑 Delete “{name}”"),
                        "design",
                        "delete",
                        value=design_id,
                    )
                ]
            )
            rows.append([_open(tr("Отмена", "Cancel"), "designs")])
            continue
        row = [_button(f"🎨 {name}", "design", "apply", chat=chat, value=design_id)]
        if not chat:
            row.append(_button("🗑", "design", "ask", value=design_id))
        rows.append(row)
    return _markup(
        *rows,
        [
            _button(
                tr("💾 Сохранить текущий", "💾 Save the current one"),
                "design",
                "save",
                chat=chat,
            )
        ],
        _back("design", chat),
    )


def cancel_keyboard(screen: str, chat: int = 0) -> InlineKeyboardMarkup:
    """The only button while the bot waits for a file or a text."""
    return _markup([_open(tr("← Отмена", "← Cancel"), screen, chat)])


# ── Groups ───────────────────────────────────────────────────────────────────


def groups_keyboard(groups: Iterable[dict[str, Any]]) -> InlineKeyboardMarkup:
    return _markup(
        *(
            [
                _open(
                    f"💬 {str(chat.get('title') or chat['chat_id'])[:40]}",
                    "group",
                    int(chat["chat_id"]),
                )
            ]
            for chat in list(groups)[:_MAX_GROUPS]
        ),
        [
            InlineKeyboardButton(
                text=tr("➕ Добавить бота в группу", "➕ Add the bot to a group"),
                url=ADD_TO_GROUP_URL,
            )
        ],
        _back("home"),
    )


def group_keyboard(chat: int, language: str) -> InlineKeyboardMarkup:
    return _markup(
        [_open(tr("🎨 Вид картинки колоды", "🎨 Deck image look"), "design", chat)],
        [
            _open(tr("🔘 Кнопки под колодой", "🔘 Deck buttons"), "buttons", chat),
            _open(tr("🧩 Команды", "🧩 Commands"), "commands", chat),
        ],
        [
            _open(
                f"🌐 {tr('Язык', 'Language')} · {language_label(language)}",
                "language",
                chat,
            )
        ],
        _back("groups", text=tr("Мои группы", "My groups")),
    )


def deck_buttons_keyboard(chat: int, layout: Any) -> InlineKeyboardMarkup:
    active = normalize_deck_button_layout(layout)
    return _markup(
        *(
            [
                _button(
                    deck_button_layout_label(value),
                    "pick",
                    "buttons",
                    chat=chat,
                    value=value,
                    active=value == active,
                )
            ]
            for value in DECK_BUTTON_LAYOUTS
        ),
        _back("group", chat),
    )


def commands_keyboard(chat: int, disabled: Iterable[str]) -> InlineKeyboardMarkup:
    switched_off = set(disabled)
    return _markup(
        *_rows(
            (
                _button(
                    f"{'🚫' if command in switched_off else '✅'} {tr(*labels)}",
                    "pick",
                    "command",
                    chat=chat,
                    value=command,
                )
                for command, labels in _COMMAND_LABELS.items()
            ),
            2,
        ),
        _back("group", chat),
    )


# ── Connecting a group ───────────────────────────────────────────────────────


def group_claim_url(chat_id: int) -> str:
    """A private link that attaches a group to the person who opens it."""
    sign = "n" if chat_id < 0 else "p"
    return f"{BOT_URL}?start={_CLAIM_PREFIX}{sign}{abs(chat_id)}"


def parse_group_claim(argument: str) -> int | None:
    """The group id from the /start argument made by ``group_claim_url``."""
    match = re.fullmatch(rf"{_CLAIM_PREFIX}([np])(\d{{1,20}})", argument)
    if match is None:
        return None
    number = int(match.group(2))
    return -number if match.group(1) == "n" else number


def group_connected_keyboard() -> InlineKeyboardMarkup:
    return _markup(
        [
            InlineKeyboardButton(
                text=tr("⚙️ Настроить группу", "⚙️ Set up the group"),
                url=PRIVATE_SETTINGS_URL,
            )
        ]
    )


def group_claim_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    return _markup(
        [
            InlineKeyboardButton(
                text=tr("🔗 Привязать к моему профилю", "🔗 Attach to my profile"),
                url=group_claim_url(chat_id),
            )
        ]
    )


def group_claimed_keyboard(chat_id: int) -> InlineKeyboardMarkup:
    return _markup(
        [_open(tr("⚙️ Настроить группу", "⚙️ Set up the group"), "group", chat_id)],
        [_open(tr("👥 Мои группы", "👥 My groups"), "groups")],
    )
