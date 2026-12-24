"""Interface language and card-art language shared by the bot, workers and API.

Texts stay next to the code that shows them as ``tr("русский", "English")``
pairs, so a string cannot exist in one language only.  The active language
lives in a context variable: the bot sets it per update and a worker sets it
per job, and both ``asyncio`` tasks and ``asyncio.to_thread`` inherit it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

LANGUAGE_RU = "ru"
LANGUAGE_EN = "en"
DEFAULT_LANGUAGE = LANGUAGE_RU
LANGUAGE_LABELS = {
    LANGUAGE_RU: "Русский",
    LANGUAGE_EN: "English",
}

_active_language: ContextVar[str] = ContextVar(
    "deckview_language", default=DEFAULT_LANGUAGE
)


def normalize_language(value: Any, default: str = DEFAULT_LANGUAGE) -> str:
    """Accept ``en``, ``en-US`` or ``en_US``; anything unknown is ``default``."""
    code = str(value or "").strip().lower().replace("_", "-").split("-", 1)[0]
    return code if code in LANGUAGE_LABELS else default


def current_language() -> str:
    return _active_language.get()


@contextmanager
def use_language(language: Any) -> Iterator[str]:
    selected = normalize_language(language)
    token = _active_language.set(selected)
    try:
        yield selected
    finally:
        _active_language.reset(token)


def tr(ru: str, en: str) -> str:
    """Return the text for the active language."""
    return en if current_language() == LANGUAGE_EN else ru


def format_number(value: int | float) -> str:
    """Group thousands the way the active language writes them."""
    grouped = f"{int(value):,}"
    if current_language() == LANGUAGE_EN:
        return grouped
    return grouped.replace(",", "\N{NARROW NO-BREAK SPACE}")


# Class and mode names are stored in Russian (statistics, the site and premium
# emoji are keyed by them) and translated only when they are shown.
_CLASS_EN = {
    "воин": "Warrior",
    "друид": "Druid",
    "жрец": "Priest",
    "маг": "Mage",
    "охотник": "Hunter",
    "охотник на демонов": "Demon Hunter",
    "паладин": "Paladin",
    "разбойник": "Rogue",
    "рыцарь смерти": "Death Knight",
    "чернокнижник": "Warlock",
    "шаман": "Shaman",
    "нейтральный": "Neutral",
}
_MODE_EN = {
    "стандарт": "Standard",
    "вольный": "Wild",
    "классический": "Classic",
    "потасовка": "Twist / Tavern Brawl",
}


def _localized(value: str | None, names: dict[str, str], language: str | None) -> str | None:
    if not value:
        return value
    if normalize_language(language or current_language()) != LANGUAGE_EN:
        return value
    return names.get(str(value).strip().lower(), value)


def class_name(value: str | None, language: str | None = None) -> str | None:
    return _localized(value, _CLASS_EN, language)


def mode_name(value: str | None, language: str | None = None) -> str | None:
    return _localized(value, _MODE_EN, language)
