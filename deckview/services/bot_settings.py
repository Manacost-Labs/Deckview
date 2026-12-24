"""Settings use cases: one vocabulary for a person and for a group chat.

A group stores ``inherit`` for everything it takes from the administrator who
configured it, so every screen works the same for both scopes.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from deckview.i18n import LANGUAGE_LABELS, tr
from deckview.repositories import web as storage
from image_creator.custom_background import (
    BLUR_STRENGTHS,
    GRADIENT_PRESETS,
    normalize_gradient,
)
from image_creator.font_catalog import DEFAULT_FONT_KEY, FONT_OPTIONS
from image_creator.personalization import (
    CLASS_ART_OPTIONS,
    DUST_DISPLAY_OPTIONS,
    MANA_CURVE_OPTIONS,
)
from image_creator.text_size import TITLE_SIZE_SCALES

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKGROUND_DIR = PROJECT_ROOT / "user_assets" / "backgrounds"
LOGO_DIR = PROJECT_ROOT / "user_assets" / "logos"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_DESIGN_NAME_LENGTH = 32
INHERIT = "inherit"


class UploadRequired(ValueError):
    """The chosen value needs a picture that has not been uploaded yet."""


@dataclass(frozen=True, slots=True)
class Scope:
    """Whose settings are open: the user's own or those of a group."""

    user_id: int
    chat_id: int = 0

    @property
    def is_chat(self) -> bool:
        return self.chat_id != 0


@dataclass(frozen=True, slots=True)
class LookSettings:
    """Stored choices, before inheritance is resolved."""

    choices: dict[str, str]
    background_kind: str | None
    background_value: str | None
    blur: int
    has_logo: bool
    has_curve_image: bool

    @property
    def has_background(self) -> bool:
        return bool(self.background_kind and self.background_value)

    def available(self, option: str) -> tuple[str, ...]:
        """Values that can be chosen right now, without a missing upload."""
        missing = {
            "style": None if self.has_background else "custom",
            "art": None if self.has_logo else "logo",
            "curve": None if self.has_curve_image else "image",
        }.get(option)
        return tuple(value for value in OPTIONS[option].values if value != missing)


@dataclass(frozen=True, slots=True)
class _Option:
    values: tuple[str, ...]
    user_key: str
    chat_column: str
    save_user: Callable[[int, str], Any]
    save_chat: Callable[[int, str], Any]


OPTIONS: dict[str, _Option] = {
    "style": _Option(
        ("parchment", "classic", "custom"),
        "style",
        "image_style",
        storage.set_user_image_style,
        storage.set_managed_chat_image_style,
    ),
    "font": _Option(
        (DEFAULT_FONT_KEY, *FONT_OPTIONS),
        "font",
        "image_font",
        storage.set_user_image_font,
        storage.set_managed_chat_image_font,
    ),
    "size": _Option(
        tuple(TITLE_SIZE_SCALES),
        "text_size",
        "image_text_size",
        storage.set_user_image_text_size,
        storage.set_managed_chat_image_text_size,
    ),
    "dust": _Option(
        DUST_DISPLAY_OPTIONS,
        "dust_display",
        "image_dust_display",
        storage.set_user_dust_display,
        storage.set_managed_chat_dust_display,
    ),
    "curve": _Option(
        MANA_CURVE_OPTIONS,
        "mana_curve_mode",
        "mana_curve_mode",
        storage.set_user_mana_curve_mode,
        storage.set_managed_chat_mana_curve_mode,
    ),
    "art": _Option(
        CLASS_ART_OPTIONS,
        "class_art_mode",
        "class_art_mode",
        storage.set_user_class_art_mode,
        storage.set_managed_chat_class_art_mode,
    ),
}


def load_look(scope: Scope) -> LookSettings | None:
    """Read the stored look; ``None`` when the group is unknown."""
    if scope.is_chat:
        row = storage.get_managed_chat(scope.chat_id)
        if row is None:
            return None
        return LookSettings(
            choices={
                name: str(row.get(option.chat_column) or INHERIT)
                for name, option in OPTIONS.items()
            },
            background_kind=row.get("custom_background_kind"),
            background_value=row.get("custom_background_value"),
            blur=storage.normalize_background_blur(row.get("custom_background_blur")),
            has_logo=bool(row.get("custom_logo_path")),
            has_curve_image=bool(row.get("mana_curve_image_path")),
        )
    row = storage.get_user_image_settings(scope.user_id)
    return LookSettings(
        choices={name: str(row[option.user_key]) for name, option in OPTIONS.items()},
        background_kind=row.get("background_kind"),
        background_value=row.get("background_value"),
        blur=int(row.get("blur") or 0),
        has_logo=bool(row.get("custom_logo_path")),
        has_curve_image=bool(row.get("mana_curve_image_path")),
    )


def choose(scope: Scope, option: str, value: str) -> str:
    """Save one choice. Raises ``UploadRequired`` or ``ValueError``."""
    spec = OPTIONS[option]
    if value == INHERIT and scope.is_chat:
        return str(spec.save_chat(scope.chat_id, value))
    if value not in spec.values:
        raise ValueError(f"Unknown {option}: {value}")
    look = load_look(scope)
    if look is None:
        raise ValueError("Unknown chat")
    if value not in look.available(option):
        raise UploadRequired(option)
    if scope.is_chat:
        return str(spec.save_chat(scope.chat_id, value))
    return str(spec.save_user(scope.user_id, value))


def set_blur(scope: Scope, value: str) -> int:
    strength = int(value)
    if strength not in BLUR_STRENGTHS:
        raise ValueError(f"Unknown blur: {value}")
    if scope.is_chat:
        return storage.set_managed_chat_background_blur(scope.chat_id, strength)
    return storage.set_user_background_blur(scope.user_id, strength)


def set_gradient(scope: Scope, value: str) -> None:
    """Use a preset key or a ``#from,#to`` pair as the background."""
    colors = GRADIENT_PRESETS[value][2] if value in GRADIENT_PRESETS else value
    _save_background(scope, "gradient", normalize_gradient(colors))


def clear_background(scope: Scope) -> None:
    if scope.is_chat:
        storage.clear_managed_chat_custom_background(scope.chat_id)
    else:
        storage.clear_user_custom_background(scope.user_id)


def _save_background(scope: Scope, kind: str, value: str) -> None:
    if scope.is_chat:
        storage.set_managed_chat_custom_background(scope.chat_id, kind, value)
    else:
        storage.set_user_custom_background(scope.user_id, kind, value)


# ── Uploads ──────────────────────────────────────────────────────────────────


def _open_upload(data: bytes, mode: str, minimum: int) -> Image.Image:
    """Decode an uploaded picture. Error texts are shown to the user."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(tr("файл больше 20 МБ", "the file is larger than 20 MB"))
    try:
        with Image.open(BytesIO(data)) as source:
            source.load()
            image = source.convert(mode)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError(
            tr("файл не похож на изображение", "the file is not an image")
        ) from exc
    if image.width < minimum or image.height < minimum:
        raise ValueError(
            tr(
                f"изображение слишком маленькое, минимум {minimum}×{minimum}",
                f"the image is too small, at least {minimum}×{minimum} is needed",
            )
        )
    return image


def _write_background(data: bytes, scope: Scope) -> str:
    image = _open_upload(data, "RGB", 320)
    image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
    BACKGROUND_DIR.mkdir(parents=True, exist_ok=True)
    owner = f"chat_{scope.chat_id}" if scope.is_chat else f"user_{scope.user_id}"
    path = BACKGROUND_DIR / f"{owner}_{uuid.uuid4().hex[:12]}.jpg"
    image.save(path, format="JPEG", quality=91, optimize=True, progressive=True)
    return path.relative_to(PROJECT_ROOT).as_posix()


def _write_overlay(data: bytes, scope: Scope) -> str:
    """Store a logo or a mana-curve picture without its transparent margins."""
    image = _open_upload(data, "RGBA", 64)
    if visible := image.getchannel("A").getbbox():
        image = image.crop(visible)
    image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    LOGO_DIR.mkdir(parents=True, exist_ok=True)
    path = LOGO_DIR / f"user_{scope.user_id}_{uuid.uuid4().hex[:12]}.png"
    image.save(path, format="PNG", optimize=True)
    return path.relative_to(PROJECT_ROOT).as_posix()


def store_upload(scope: Scope, target: str, data: bytes) -> None:
    """Save an uploaded picture and switch it on. ``ValueError`` is for the user."""
    if target == "background":
        _save_background(scope, "image", _write_background(data, scope))
        return
    save_user, save_chat = {
        "art": (storage.set_user_custom_logo, storage.set_managed_chat_custom_logo),
        "curve": (
            storage.set_user_mana_curve_image,
            storage.set_managed_chat_mana_curve_image,
        ),
    }[target]
    path = _write_overlay(data, scope)
    if scope.is_chat:
        save_chat(scope.chat_id, path)
    else:
        save_user(scope.user_id, path)


# ── Saved designs ────────────────────────────────────────────────────────────


def saved_designs(user_id: int) -> list[dict[str, Any]]:
    return storage.get_user_image_designs(user_id)


def save_design(scope: Scope, name: str) -> str:
    """Save the look of the scope under a name and return the stored name."""
    if scope.is_chat:
        design = storage.save_managed_chat_image_design(
            scope.user_id, scope.chat_id, name
        )
    else:
        design = storage.save_user_image_design(scope.user_id, name)
    return str(design["name"])


def apply_design(scope: Scope, design_id: int) -> bool:
    if scope.is_chat:
        applied = storage.apply_user_image_design_to_chat(
            scope.user_id, design_id, scope.chat_id
        )
    else:
        applied = storage.apply_user_image_design(scope.user_id, design_id)
    return bool(applied)


def delete_design(user_id: int, design_id: int) -> bool:
    return storage.delete_user_image_design(user_id, design_id)


# ── Language ─────────────────────────────────────────────────────────────────


def language_choice(scope: Scope) -> str:
    """The stored language: ``ru``, ``en`` or, for a group, ``inherit``."""
    if scope.is_chat:
        chat = storage.get_managed_chat(scope.chat_id) or {}
        return str(chat.get("language") or INHERIT)
    return storage.get_user_language(scope.user_id)


def card_language_choice(user_id: int) -> str:
    """The card-art language: ``ru``, ``en`` or ``auto`` for the bot's one."""
    return str(storage.get_user_image_settings(user_id)["card_language"])


def set_language(scope: Scope, value: str) -> str:
    if value not in LANGUAGE_LABELS and not (scope.is_chat and value == INHERIT):
        raise ValueError(f"Unknown language: {value}")
    if scope.is_chat:
        return storage.set_managed_chat_language(scope.chat_id, value)
    return storage.set_user_language(scope.user_id, value)


def set_card_language(user_id: int, value: str) -> str:
    if value not in LANGUAGE_LABELS and value != "auto":
        raise ValueError(f"Unknown card language: {value}")
    return storage.set_user_card_language(user_id, value)


def remember_user(user_id: int, username: str | None, first_name: str | None) -> None:
    storage.ensure_bot_user(user_id, username=username, first_name=first_name)
