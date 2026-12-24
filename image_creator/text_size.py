"""Validated deck-title size presets shared by settings and renderers."""

from __future__ import annotations

from typing import Any


TITLE_SIZE_SCALES = {
    "small": 0.78,
    "normal": 1.0,
    "large": 1.35,
    "xlarge": 1.75,
    "huge": 2.1,
}


def normalize_title_size(value: Any, *, allow_inherit: bool = False) -> str:
    normalized = str(value or "").strip().lower()
    if allow_inherit and normalized == "inherit":
        return "inherit"
    return normalized if normalized in TITLE_SIZE_SCALES else "normal"


def title_size_scale(value: Any) -> float:
    return TITLE_SIZE_SCALES[normalize_title_size(value)]
