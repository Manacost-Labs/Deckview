"""Connect a group to the administrator who configures it."""

from __future__ import annotations

import html

from aiogram import Bot, Router, types
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError

from deckview.i18n import tr
from deckview.keyboards import settings as kb
from deckview.services import bot_settings, managed_groups


async def can_manage_chat(bot: Bot, user_id: int, chat_id: int) -> bool:
    """Ask Telegram; the person who connected the group passes if it is silent."""
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramAPIError:
        return managed_groups.configured_by(chat_id, user_id)
    return member.status in {ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR}


async def _connect(
    bot: Bot, user_id: int, chat_id: int, title: str | None, chat_type: str
) -> None:
    """The group keeps following the first administrator while they are one.

    Anybody may add a bot to some groups, and administrators change, so the
    stored person can turn out to have no rights.
    """
    owner = managed_groups.owner(chat_id)
    managed_groups.register(
        chat_id,
        title,
        chat_type,
        user_id,
        replace_owner=owner not in {None, user_id}
        and not await can_manage_chat(bot, owner, chat_id),
    )


async def connect_group(message: types.Message) -> None:
    """Handle /settings and the "add to a group" link inside the group."""
    chat = message.chat
    user = message.from_user
    if (
        message.sender_chat is not None
        and message.sender_chat.id == chat.id
        and user is not None
        and user.id == managed_groups.ANONYMOUS_ADMIN_ID
    ):
        # Writing as the group proves admin rights but hides the person, so a
        # private link finishes the connection.
        managed_groups.register(chat.id, chat.title, chat.type, None)
        await message.answer(
            tr(
                "Вы пишете от имени группы, поэтому я не вижу, кто вы. Нажмите "
                "кнопку: в личном чате я проверю права и добавлю группу в "
                "ваши настройки.",
                "You are writing as the group, so I cannot see who you are. "
                "Tap the button: in a private chat I will check your rights "
                "and add the group to your settings.",
            ),
            reply_markup=kb.group_claim_keyboard(chat.id),
        )
        return
    if user is None or not await can_manage_chat(message.bot, user.id, chat.id):
        await message.answer(
            tr(
                "Настройки группы доступны только её администраторам.",
                "Only administrators can change the group settings.",
            )
        )
        return
    bot_settings.remember_user(user.id, user.username, user.first_name)
    await _connect(message.bot, user.id, chat.id, chat.title, chat.type)
    await message.answer(
        tr(
            "✅ Группа подключена. Настройки открываются в личном чате.",
            "✅ The group is connected. Its settings open in a private chat.",
        ),
        reply_markup=kb.group_connected_keyboard(),
    )


async def claim_group(message: types.Message, chat_id: int) -> None:
    """Finish the connection of a group from a private chat."""
    user = message.from_user
    if user is None or not await can_manage_chat(message.bot, user.id, chat_id):
        await message.answer(
            tr(
                "Telegram не подтвердил, что вы администратор этой группы.",
                "Telegram did not confirm that you are an administrator of this group.",
            )
        )
        return
    known = managed_groups.group(chat_id)
    if known is None:
        try:
            chat = await message.bot.get_chat(chat_id)
        except TelegramAPIError:
            await message.answer(
                tr(
                    "Не удалось открыть группу. Добавьте в неё бота "
                    "администратором и попробуйте снова.",
                    "The group could not be opened. Add the bot to it as an "
                    "administrator and try again.",
                )
            )
            return
        title, chat_type = chat.title, chat.type
    else:
        title, chat_type = known.get("title"), known.get("chat_type")
    await _connect(message.bot, user.id, chat_id, title, chat_type or "supergroup")
    await message.answer(
        tr(
            f"✅ Группа <b>{html.escape(str(title or chat_id))}</b> "
            "добавлена в ваши настройки.",
            f"✅ <b>{html.escape(str(title or chat_id))}</b> "
            "is in your settings now.",
        ),
        reply_markup=kb.group_claimed_keyboard(chat_id),
    )


async def on_membership_change(event: types.ChatMemberUpdated) -> None:
    """Remember groups the bot was added to and forget those it left."""
    if not managed_groups.is_group(event.chat.type):
        return
    actor = event.from_user.id if event.from_user else None
    managed_groups.register(
        event.chat.id,
        event.chat.title,
        event.chat.type,
        None if actor == managed_groups.ANONYMOUS_ADMIN_ID else actor,
        is_active=event.new_chat_member.status
        not in {ChatMemberStatus.LEFT, ChatMemberStatus.KICKED},
    )


def create_managed_chats_router() -> Router:
    router = Router(name="managed_chats")
    router.my_chat_member.register(on_membership_change)
    return router
