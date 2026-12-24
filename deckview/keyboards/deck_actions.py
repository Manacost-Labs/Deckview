"""Shared Telegram keyboard layouts shown under generated deck images."""

from __future__ import annotations

from aiogram.types import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup

from deckview.i18n import tr

DECK_BUTTON_LAYOUT_FULL = "full"
DECK_BUTTON_LAYOUT_COMPACT = "compact"
DECK_BUTTON_LAYOUT_COPY_ONLY = "copy_only"
DECK_BUTTON_LAYOUTS = (
    DECK_BUTTON_LAYOUT_FULL,
    DECK_BUTTON_LAYOUT_COMPACT,
    DECK_BUTTON_LAYOUT_COPY_ONLY,
)


def normalize_deck_button_layout(value: object) -> str:
    normalized = str(value or DECK_BUTTON_LAYOUT_FULL).strip().lower()
    return normalized if normalized in DECK_BUTTON_LAYOUTS else DECK_BUTTON_LAYOUT_FULL


def deck_button_layout_label(value: object) -> str:
    return {
        DECK_BUTTON_LAYOUT_FULL: tr(
            "Код, скачать, сохранить", "Code, download, save"
        ),
        DECK_BUTTON_LAYOUT_COMPACT: tr("Код и сохранить", "Code and save"),
        DECK_BUTTON_LAYOUT_COPY_ONLY: tr("Только код", "Code only"),
    }[normalize_deck_button_layout(value)]


def build_deck_action_keyboard(
    deck_code: str,
    download_key: str,
    generated_deck_id: int | None,
    layout: object = DECK_BUTTON_LAYOUT_FULL,
) -> InlineKeyboardMarkup:
    """Build a stable keyboard without touching storage or the render path.

    Copying the code is what people do with a deck, so it is the only
    highlighted button; downloading and saving stay neutral.
    """
    selected = normalize_deck_button_layout(layout)
    copy_button = InlineKeyboardButton(
        text=tr("Скопировать код", "Copy deck code"),
        style="primary",
        icon_custom_emoji_id="5877301185639091664",
        copy_text=CopyTextButton(text=str(deck_code)),
    )
    save_button = (
        InlineKeyboardButton(
            text=tr("Сохранить", "Save"),
            icon_custom_emoji_id="5843843420468024653",
            callback_data=f"save_deck:{int(generated_deck_id)}",
        )
        if generated_deck_id is not None
        else None
    )
    if selected == DECK_BUTTON_LAYOUT_COPY_ONLY:
        rows = [[copy_button]]
    elif selected == DECK_BUTTON_LAYOUT_COMPACT:
        rows = [[copy_button, save_button] if save_button else [copy_button]]
    else:
        actions = [
            InlineKeyboardButton(
                text=tr("Скачать", "Download"),
                icon_custom_emoji_id="5879883461711367869",
                callback_data=f"open_pack:{download_key}",
            )
        ]
        if save_button:
            actions.append(save_button)
        rows = [[copy_button], actions]
    return InlineKeyboardMarkup(inline_keyboard=rows)
