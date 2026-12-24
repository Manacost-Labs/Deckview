"""Resolve how a deck image looks and which language it speaks.

One place answers this for every entry point: private chats, groups, /hq,
previews in the settings and the render worker. Group settings that say
"inherit" follow the administrator who configured the group, never the author
of the current message, so the same deck looks the same for everybody there.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from deckview.i18n import DEFAULT_LANGUAGE, normalize_language
from deckview.keyboards.deck_actions import (
    DECK_BUTTON_LAYOUT_FULL,
    normalize_deck_button_layout,
)
from deckview.repositories.web import (
    DEFAULT_IMAGE_STYLE,
    get_managed_chat,
    get_user_image_settings,
    get_user_language,
)
from image_creator.custom_background import normalize_background_blur
from image_creator.font_catalog import normalize_font_key
from image_creator.personalization import (
    normalize_class_art_mode,
    normalize_dust_display,
    normalize_mana_curve_mode,
)
from image_creator.text_size import normalize_title_size

INHERIT = "inherit"
# Card-row customization was removed from the interface. The layout is always
# automatic, also for accounts that still store old values.
_AUTO_LAYOUT = {"normal": 0, "extended": 0, "highlander": 0}
_LAYOUT_CACHE_TAG = "layout:auto-v7"


def _background(kind: Any, value: Any, blur: Any) -> dict[str, Any] | None:
    if not kind or not value:
        return None
    return {
        "kind": kind,
        "value": value,
        "blur": normalize_background_blur(blur) if kind == "image" else 0,
    }


def _class_art(mode: Any, path: Any) -> dict[str, Any]:
    path = str(path or "").strip()
    if normalize_class_art_mode(mode) == "logo" and path:
        return {"mode": "logo", "path": path}
    return {"mode": "class", "path": None}


def _mana_curve(mode: Any, path: Any) -> dict[str, Any]:
    path = str(path or "").strip()
    mode = normalize_mana_curve_mode(mode)
    if mode == "image":
        return {"mode": mode, "path": path} if path else {"mode": "chart", "path": None}
    return {"mode": mode, "path": None}


def _cache_style(theme: dict[str, Any]) -> str:
    """Name a look by what it draws, never by who saved it or how often.

    Two people share a cached image exactly when their pictures are the same.
    Uploaded files get a new path on every upload, so a path identifies them.
    """
    look = {
        key: theme[key]
        for key in (
            "style",
            "background",
            "font",
            "text_size",
            "dust_display",
            "class_art",
            "mana_curve",
        )
    }
    digest = hashlib.sha256(
        json.dumps(look, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:16]
    return f"{theme['style']}:look:{digest}:{_LAYOUT_CACHE_TAG}"


def theme_for_user(user_id: int | None) -> dict[str, Any]:
    """The personal theme; an unknown user gets the default one."""
    settings: dict[str, Any] = {}
    if user_id:
        try:
            settings = get_user_image_settings(int(user_id))
        except Exception as exc:
            print(f"[Deckview] image theme lookup failed: {type(exc).__name__}: {exc}")
    style = str(settings.get("style") or DEFAULT_IMAGE_STYLE)
    background = None
    if style == "custom":
        background = _background(
            settings.get("background_kind"),
            settings.get("background_value"),
            settings.get("blur"),
        )
        if background is None:
            style = DEFAULT_IMAGE_STYLE
    language = normalize_language(settings.get("language"))
    theme = {
        "style": style,
        "background": background,
        "font": normalize_font_key(settings.get("font")),
        "text_size": normalize_title_size(settings.get("text_size")),
        "dust_display": normalize_dust_display(settings.get("dust_display")),
        "class_art": _class_art(
            settings.get("class_art_mode"), settings.get("custom_logo_path")
        ),
        "layout": dict(_AUTO_LAYOUT),
        "mana_curve": _mana_curve(
            settings.get("mana_curve_mode"), settings.get("mana_curve_image_path")
        ),
        "button_layout": DECK_BUTTON_LAYOUT_FULL,
        "personalization_revision": int(settings.get("personalization_revision") or 0),
        "language": language,
        "card_language": normalize_language(settings.get("card_language"), language),
    }
    return {**theme, "cache_style": _cache_style(theme)}


def theme_for_context(user_id: int | None, chat_id: int | None) -> dict[str, Any]:
    """The theme for one message: the group's own one, or the sender's."""
    sender_theme = theme_for_user(user_id)
    chat = get_managed_chat(int(chat_id)) if chat_id else None
    if not chat or not chat.get("is_active"):
        return sender_theme
    owner_id = chat.get("added_by")
    owner = theme_for_user(int(owner_id)) if owner_id is not None else sender_theme

    def pick(column: str, inherited: Any, normalize) -> Any:
        value = str(chat.get(column) or INHERIT)
        return inherited if value == INHERIT else normalize(value)

    style = str(chat.get("image_style") or INHERIT)
    background = None
    if style == "custom":
        background = _background(
            chat.get("custom_background_kind"),
            chat.get("custom_background_value"),
            chat.get("custom_background_blur"),
        )
    if style == INHERIT or (style == "custom" and background is None):
        style = owner["style"]
        background = owner["background"]
    theme = {
        "style": style,
        "background": background,
        "font": pick("image_font", owner["font"], normalize_font_key),
        "text_size": pick("image_text_size", owner["text_size"], normalize_title_size),
        "dust_display": pick(
            "image_dust_display", owner["dust_display"], normalize_dust_display
        ),
        "class_art": pick(
            "class_art_mode",
            dict(owner["class_art"]),
            lambda mode: _class_art(mode, chat.get("custom_logo_path")),
        ),
        "layout": dict(_AUTO_LAYOUT),
        "mana_curve": pick(
            "mana_curve_mode",
            dict(owner["mana_curve"]),
            lambda mode: _mana_curve(mode, chat.get("mana_curve_image_path")),
        ),
        "button_layout": normalize_deck_button_layout(chat.get("deck_button_layout")),
        "personalization_revision": owner["personalization_revision"],
        "language": pick("language", owner["language"], normalize_language),
        "card_language": pick("language", owner["card_language"], normalize_language),
    }
    return {**theme, "cache_style": _cache_style(theme)}


def language_for_context(user_id: int | None, chat_id: int | None) -> str:
    """The language of bot texts: the managed group's one, or the sender's.

    Asked for every update, so it reads only the rows it needs.
    """
    chat = get_managed_chat(int(chat_id)) if chat_id else None
    if chat and chat.get("is_active"):
        if (language := str(chat.get("language") or INHERIT)) != INHERIT:
            return normalize_language(language)
        if chat.get("added_by") is not None:
            user_id = int(chat["added_by"])
    return get_user_language(int(user_id)) if user_id else DEFAULT_LANGUAGE


def render_options(theme: dict[str, Any]) -> dict[str, Any]:
    """Keyword arguments of ``create_picture`` for a theme."""
    return {
        "image_style": theme["style"],
        "image_background": theme["background"],
        "image_font": theme["font"],
        "image_text_size": theme["text_size"],
        "image_dust_display": theme["dust_display"],
        "image_class_art": theme["class_art"],
        "image_layout": theme["layout"],
        "image_mana_curve": theme["mana_curve"],
        "card_language": theme["card_language"],
    }


def job_payload(theme: dict[str, Any]) -> dict[str, Any]:
    """The theme part of a queued render job."""
    return {
        **render_options(theme),
        "cache_style": theme["cache_style"],
        "theme_revision": theme["personalization_revision"],
        "button_layout": theme["button_layout"],
        "language": theme["language"],
    }
