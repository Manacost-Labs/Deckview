"""Group chats whose deck images and commands are configured in the bot."""

from __future__ import annotations

from typing import Any

from deckview.keyboards.deck_actions import DECK_BUTTON_LAYOUTS
from deckview.repositories import web as storage

ANONYMOUS_ADMIN_ID = storage.TELEGRAM_GROUP_ANONYMOUS_BOT_ID
GROUP_CHAT_TYPES = frozenset({"group", "supergroup"})
# Commands an administrator can switch off in a group.
SWITCHABLE_COMMANDS = ("card", "meta", "arena", "comps", "compare", "findwith")


def is_group(chat_type: Any) -> bool:
    return str(getattr(chat_type, "value", chat_type) or "").lower() in GROUP_CHAT_TYPES


def group(chat_id: int) -> dict[str, Any] | None:
    return storage.get_managed_chat(chat_id)


def groups_of(user_id: int) -> list[dict[str, Any]]:
    """Groups of one administrator; channels are not managed here."""
    return [
        chat
        for chat in storage.get_managed_chats_for_user(user_id)
        if is_group(chat.get("chat_type"))
    ]


def register(
    chat_id: int,
    title: str | None,
    chat_type: Any,
    user_id: int | None,
    *,
    is_active: bool = True,
    replace_owner: bool = False,
) -> None:
    storage.register_managed_chat(
        chat_id,
        title or str(chat_id),
        str(getattr(chat_type, "value", chat_type)),
        user_id,
        is_active=is_active,
        replace_owner=replace_owner,
    )


def owner(chat_id: int) -> int | None:
    """The person whose settings the group follows."""
    added_by = (storage.get_managed_chat(chat_id) or {}).get("added_by")
    return int(added_by) if added_by else None


def configured_by(chat_id: int, user_id: int) -> bool:
    """Whether this user connected the group; used when Telegram cannot answer."""
    return owner(chat_id) == int(user_id)


def set_button_layout(chat_id: int, layout: str) -> str:
    if layout not in DECK_BUTTON_LAYOUTS:
        raise ValueError(f"Unknown button layout: {layout}")
    return storage.set_managed_chat_deck_button_layout(chat_id, layout)


def toggle_command(chat_id: int, command: str) -> bool:
    """Switch one command and return whether it is enabled now."""
    if command not in SWITCHABLE_COMMANDS:
        raise ValueError(f"Unknown command: {command}")
    chat = storage.get_managed_chat(chat_id) or {}
    disabled = set(chat.get("disabled_commands") or [])
    disabled ^= {command}
    storage.set_managed_chat_disabled_commands(chat_id, sorted(disabled))
    return command not in disabled
