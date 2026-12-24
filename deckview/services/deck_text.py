"""Find deck codes in text people paste."""

from __future__ import annotations

_WRAPPERS = "\"'«»“”„.,;:!?()[]<>"


def deck_code_token(word: str) -> str | None:
    """Return ``word`` without quotes and punctuation if it looks like a code."""
    token = word.strip(_WRAPPERS)
    return token if token.startswith("AA") and len(token) > 10 else None


def find_deck_code(text: str | None) -> str | None:
    """The first token of ``text`` that looks like a deck code."""
    for word in (text or "").split():
        if token := deck_code_token(word):
            return token
    return None
