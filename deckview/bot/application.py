# Gevent monkey patch disabled: conflicts with aiogram's asyncio (LoopExit in thread pool).
# from gevent.monkey import patch_all
# patch_all(thread=False, select=False)

import asyncio
import glob as _glob
import html
import os
import re
import time
import traceback

_BOT_START_TIME = time.monotonic()
import uuid
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router, types
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    BotCommandScopeChat,
    CopyTextButton,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    LinkPreviewOptions,
)

from deckview.config import (
    ADMIN_IDS, CHANNEL_ID, DISCUSSION_GROUP_ID, HSJSON_CARDS_URL, HSGURU_INTERVAL_SECONDS, TOKEN,
    TELEGRAM_API_BASE_URL,
    DECKVIEW_SOURCE_CODE_URL,
    DECKVIEW_UPDATE_MODE,
    DECKVIEW_WEBHOOK_DROP_PENDING_UPDATES,
    DECKVIEW_WEBHOOK_HOST,
    DECKVIEW_WEBHOOK_MAX_BODY_BYTES,
    DECKVIEW_WEBHOOK_PATH,
    DECKVIEW_WEBHOOK_PORT,
    DECKVIEW_WEBHOOK_SECRET,
    DECKVIEW_WEBHOOK_URL,
    CLASS_EMOJI_ID_MAP,
    normalize_deck_class_name,
)
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from deckview.bot.publishing import publish_deck
from deckview.bot.routers import create_modular_router
from deckview.handlers.managed_chats import claim_group, connect_group
from deckview.handlers.settings import open_settings
from deckview.i18n import (
    LANGUAGE_EN,
    LANGUAGE_RU,
    class_name,
    current_language,
    format_number,
    mode_name,
    tr,
    use_language,
)
from deckview.infrastructure.render_cache import (
    lookup_render_cache,
    materialize_render_cache,
    store_render_cache,
)
from deckview.integrations.hsguru_archetype import get_cached_archetype, recognize_archetype
from deckview.integrations.hsguru_fetch import get_new_decks, get_one_new_deck, mark_deck_published
from deckview.integrations.manacost_api import (
    api_deck_to_bot as manacost_api_deck_to_bot,
    archetype_name as manacost_archetype_name,
    best_decks_by_archetype as manacost_best_decks_by_archetype,
    card_web_url as manacost_card_web_url,
    find_decks_with_cards as manacost_find_decks_with_cards,
    get_card as manacost_get_card,
    get_card_by_dbf_id as manacost_get_card_by_dbf_id,
    get_card_bundle_with_fallback as manacost_get_card_bundle_with_fallback,
    get_card_full_art as manacost_get_card_full_art,
    get_card_with_fallback as manacost_get_card_with_fallback,
    get_deck as manacost_get_deck,
    get_decks as manacost_get_decks,
    get_meta as manacost_get_meta,
    remember_search as manacost_remember_search,
    remembered_search as manacost_remembered_search,
    search_cards as manacost_search_cards,
    search_cards_flexible as manacost_search_cards_flexible,
)
from deckview.integrations.manacost_identity import (
    AuthorizationPending,
    ManacostIdentityError,
    exchange_device_code as manacost_exchange_device_code,
    get_authorized_profile as manacost_get_authorized_profile,
    revoke_refresh_token as manacost_revoke_refresh_token,
    start_device_authorization as manacost_start_device_authorization,
)
from deckview.keyboards.deck_actions import build_deck_action_keyboard
from deckview.keyboards.main_menu import bot_commands, main_menu_keyboard, menu_labels
from deckview.keyboards.settings import parse_group_claim, switch_to_english_keyboard
from deckview.middlewares.chat_commands import ManagedChatCommandMiddleware
from deckview.middlewares.flood_protection import TelegramFloodProtectionMiddleware
from deckview.middlewares.language import LanguageMiddleware
from deckview.services.card_text import (
    card_caption,
    card_name,
    card_search_option,
    localized,
)
from deckview.services.deck_caption import build_deck_caption, caption_with_archetype
from deckview.services.deck_download_service import (
    build_download_reference,
    resolve_cached_download,
)
from deckview.services.deck_errors import (
    friendly_deck_error,
    render_failed,
    unreadable_deck_code,
)
from deckview.services.deck_text import deck_code_token, find_deck_code
from deckview.services.image_theme import job_payload, render_options, theme_for_context
from deckview.services.meta_service import (
    META_SOURCE_LIMIT,
    META_VIEW_LIMIT,
    rank_meta_by_winrate,
)
from deckview.workers.queue import enqueue_deck_render, enqueue_hsguru_cycle, enqueue_hsguru_publish
from framework.hearthstonejson_api import (
    configure as hsjson_configure,
    find_cards_by_query,
    get_card_by_dbfid,
    get_card_en_name,
    get_random_card,
    search_cards_fuzzy,
    suggest_cards_by_name,
)
from image_creator import create_picture
from image_creator.card_showcase import build_card_showcase, build_full_art_showcase
from image_creator.cost_getter import get_cost_of_deck
from image_creator.deck_retriever import retrieve_deck
from deckview.repositories.card_ratings import init_ratings_db
from deckview.repositories.web import (
    add_bot_event,
    add_generated_with_cards,
    add_publish_log,
    ensure_bot_user,
    get_all_bot_user_ids,
    get_bot_events_count,
    get_bot_stats_for_dashboard,
    get_bot_users_count,
    get_deck_by_id,
    get_manacost_identity,
    get_saved_decks_for_user,
    get_user_language,
    init_db as init_web_db,
    remove_manacost_identity,
    remove_saved_deck,
    save_deck_for_user,
    save_manacost_identity,
)


def _build_bot() -> Bot:
    default = DefaultBotProperties(parse_mode="HTML")
    if TELEGRAM_API_BASE_URL:
        session = AiohttpSession(
            api=TelegramAPIServer.from_base(TELEGRAM_API_BASE_URL, is_local=True)
        )
        return Bot(token=TOKEN, session=session, default=default)
    return Bot(token=TOKEN, default=default)


bot = _build_bot()
dp = Dispatcher()
router = Router()

# Папка для временных файлов (создаётся при старте)
_TMP_DIR = "tmp_decks"
os.makedirs(_TMP_DIR, exist_ok=True)

# Максимальный возраст временного файла: 2 часа
_TMP_MAX_AGE_SEC = 2 * 3600


def _cleanup_tmp_files(max_age_sec: int = _TMP_MAX_AGE_SEC) -> int:
    """Удаляет временные файлы колод старше max_age_sec секунд. Возвращает число удалённых файлов."""
    now = time.time()
    removed = 0
    # Новые файлы в tmp_decks/
    for path in _glob.glob(os.path.join(_TMP_DIR, "_tmp_dl_*.jpg")):
        try:
            if now - os.path.getmtime(path) > max_age_sec:
                os.remove(path)
                removed += 1
        except OSError:
            pass
    # Старые файлы в корне проекта (накопились до переезда в tmp_decks)
    for path in _glob.glob("_tmp_dl_*.jpg"):
        try:
            if now - os.path.getmtime(path) > max_age_sec:
                os.remove(path)
                removed += 1
        except OSError:
            pass
    return removed


async def _recognize_archetype_async(deck_code: str) -> dict:
    try:
        cached = get_cached_archetype(deck_code)
        if cached:
            return cached
        return await asyncio.to_thread(
            recognize_archetype,
            deck_code,
            use_cache=False,
            network_timeout=0.8,
        )
    except Exception as e:
        print(f"[Deckview] Ошибка распознавания архетипа HSGuru: {e}")
        return {"success": False, "error": str(e)}


async def _periodic_cleanup_task():
    """Каждые 2 часа удаляет устаревшие временные файлы колод."""
    while True:
        await asyncio.sleep(_TMP_MAX_AGE_SEC)
        try:
            n = _cleanup_tmp_files()
            if n:
                print(f"[Deckview] Очистка tmp: удалено {n} файлов")
        except Exception as e:
            print(f"[Deckview] Ошибка очистки tmp: {e}")


async def _prewarm_manacost_cache() -> None:
    """Warm API data in the background so the first user does not pay cold latency."""
    try:
        await asyncio.gather(
            asyncio.to_thread(manacost_get_decks, "standard", all_pages=True),
            asyncio.to_thread(manacost_get_decks, "wild", all_pages=True),
            asyncio.to_thread(
                manacost_get_meta,
                "standard",
                limit=META_SOURCE_LIMIT,
            ),
            asyncio.to_thread(
                manacost_get_meta,
                "wild",
                limit=META_SOURCE_LIMIT,
            ),
        )
        await asyncio.gather(
            _load_manacost_meta(1),
            _load_manacost_meta(2),
        )
        print("[Deckview] Manacost API cache warmed")
    except Exception as e:
        print(f"[Deckview] Manacost API cache warmup skipped: {str(e)[:200]}")


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


async def _set_bot_commands() -> None:
    """Обновляет список команд в меню Telegram."""
    try:
        await bot.set_my_commands(bot_commands())
    except Exception as e:
        print(f"[Deckview] Не удалось обновить меню команд: {e}")
    # Диагностика нужна только админам: показываем её в их личных чатах.
    for admin_id in ADMIN_IDS:
        try:
            with use_language(get_user_language(admin_id)):
                await bot.set_my_commands(
                    bot_commands(admin=True),
                    scope=BotCommandScopeChat(chat_id=admin_id),
                )
        except Exception as e:
            print(f"[Deckview] Не удалось обновить меню команд админа {admin_id}: {e}")


def _log_failure(context: str, exc: BaseException) -> None:
    """Exception details belong to the log: users cannot act on them."""
    print(f"[Deckview] {context}: {type(exc).__name__}: {str(exc)[:300]}")


def _log_bot_event(event_type: str, chat_type: str | None = None, payload: dict | None = None) -> None:
    """Логирование события бота для дашборда. Не прерывает работу при ошибке."""
    try:
        add_bot_event(event_type, chat_type or "", payload)
    except Exception as e:
        print(f"[Deckview] log event: {e}")


# /findwith: колод на странице и кнопок в ряд
FINDWITH_PER_PAGE = 8
FINDWITH_BUTTONS_PER_ROW = 2
_MANACOST_AUTH_PENDING: dict[int, dict] = {}


def _build_profile_display(
    decks: list,
    manacost_identity: dict | None = None,
    *,
    show_manacost: bool = True,
) -> tuple[str, list]:
    """Строит текст и клавиатуру для отображения сохранённых колод.

    Возвращает (html_text, inline_keyboard_rows).
    """
    _DECK_EMOJI_ID  = "5440521926671886884"
    _DUST_EMOJI_ID  = "5440749199161322936"
    _DEL_EMOJI_ID   = "5879915802815107172"

    dust_icon = f'<tg-emoji emoji-id="{_DUST_EMOJI_ID}">💨</tg-emoji>'
    deck_icon = f'<tg-emoji emoji-id="{_DECK_EMOJI_ID}">🃏</tg-emoji>'

    lines = [tr("👤 <b>Мой профиль</b>", "👤 <b>My profile</b>")]
    buttons: list[list[InlineKeyboardButton]] = []

    if show_manacost:
        if manacost_identity:
            access_label = (
                tr("✅ активна", "✅ active")
                if manacost_identity.get("has_access")
                else tr("не активна", "not active")
            )
            if manacost_identity.get("subscription_stale"):
                access_label += tr(" · данные устарели", " · data is outdated")
            lines.extend(
                [
                    "",
                    tr(
                        "🪪 <b>Manacost ID подключён</b>",
                        "🪪 <b>Manacost ID is connected</b>",
                    ),
                    f"{tr('Имя', 'Name')}: <b>{html.escape(str(manacost_identity.get('display_name') or ''))}</b>",
                    "ID: "
                    f"<code>{html.escape(str(manacost_identity.get('public_profile_id') or ''))}</code>",
                    f"{tr('Доступ к подписке', 'Subscription')}: <b>{access_label}</b>",
                ]
            )
        else:
            lines.extend(
                [
                    "",
                    tr(
                        "🪪 Manacost ID: <b>не подключён</b>",
                        "🪪 Manacost ID: <b>not connected</b>",
                    ),
                    tr(
                        "Вход подтверждается на официальном сайте Manacost. "
                        "Пароль и токены бот не хранит.",
                        "You sign in on the official Manacost site. "
                        "The bot stores neither the password nor tokens.",
                    ),
                ]
            )

    lines.extend(["", tr("🃏 <b>Сохранённые колоды</b>", "🃏 <b>Saved decks</b>")])
    if not decks:
        lines.append(
            tr(
                "Пока пусто. Нажмите «Сохранить» под понравившейся колодой.",
                "Nothing here yet. Tap “Save” under a deck you like.",
            )
        )

    for i, deck in enumerate(decks, 1):
        name = deck.get("deck_name") or tr(f"Колода {i}", f"Deck {i}")
        cost = deck.get("cost")
        cls = class_name(deck.get("deck_class"))

        # Кнопка — plain text, строка сообщения — HTML с премиум-эмодзи.
        details = [cls] if cls else []
        if cost is not None:
            details.append(format_number(cost))
        line = " · ".join(
            [f"{i}. {deck_icon} <b>{html.escape(name)}</b>", *map(html.escape, details)]
        )
        lines.append(f"{line} {dust_icon}" if cost is not None else line)
        btn_label = " · ".join([name, *details])
        if len(btn_label) > 38:
            btn_label = btn_label[:35] + "…"

        buttons.append([
            InlineKeyboardButton(
                text=btn_label,
                icon_custom_emoji_id=_DECK_EMOJI_ID,
                callback_data=f"profile_deck:{deck['id']}",
            ),
            InlineKeyboardButton(
                text=" ",
                style="danger",
                icon_custom_emoji_id=_DEL_EMOJI_ID,
                callback_data=f"profile_remove:{deck['id']}",
            ),
        ])

    if show_manacost:
        if manacost_identity:
            buttons.append(
                [
                    InlineKeyboardButton(
                        text=tr("🌐 Профиль Manacost", "🌐 Manacost profile"),
                        url=str(manacost_identity["profile_url"]),
                    ),
                    InlineKeyboardButton(
                        text=tr("🔄 Обновить", "🔄 Refresh"),
                        callback_data="profile_manacost_login",
                    ),
                ]
            )
            buttons.append(
                [
                    InlineKeyboardButton(
                        text=tr("🔓 Отвязать Manacost ID", "🔓 Disconnect Manacost ID"),
                        callback_data="profile_manacost_unlink",
                    )
                ]
            )
        else:
            buttons.append(
                [
                    InlineKeyboardButton(
                        text=tr("🔐 Войти через Manacost ID", "🔐 Sign in with Manacost ID"),
                        callback_data="profile_manacost_login",
                    )
                ]
            )

    return "\n".join(lines), buttons


@router.message(Command("profile"))
@router.message(F.text.in_(menu_labels("profile")))
async def cmd_profile(message: types.Message):
    """Показать сохранённые колоды пользователя."""
    user = message.from_user
    if not user:
        return
    decks = get_saved_decks_for_user(user.id, limit=20)
    is_private = message.chat.type == "private"
    identity = get_manacost_identity(user.id) if is_private else None
    text, buttons = _build_profile_display(
        decks,
        identity,
        show_manacost=is_private,
    )
    await message.answer(
        text,
        reply_markup=(
            InlineKeyboardMarkup(inline_keyboard=buttons)
            if buttons
            else main_menu_keyboard() if is_private else None
        ),
    )


# Telegram in one of these languages suggests that Russian texts are fine.
_RUSSIAN_FRIENDLY_LANGUAGES = {"", "ru", "uk", "be", "kk"}


@router.message(Command('start'))
async def process_start_command(message: types.Message):
    user = message.from_user
    is_private = message.chat.type == "private"
    if is_private and user:
        ensure_bot_user(user.id, username=user.username, first_name=user.first_name)
    parts = (message.text or "").split(maxsplit=1)
    argument = parts[1].strip().lower() if len(parts) > 1 else ""
    if argument == "settings":
        await (open_settings(message) if is_private else connect_group(message))
        return
    if is_private and (chat_id := parse_group_claim(argument)) is not None:
        await claim_group(message, chat_id)
        return

    name = html.escape(user.first_name) if user and user.first_name else ""
    source_code = html.escape(DECKVIEW_SOURCE_CODE_URL, quote=True)
    text = tr(
        f"{f'Привет, {name}!' if name else 'Привет!'}\n\n"
        "Пришлите код колоды (начинается с <code>AA</code>), и я нарисую её "
        "картинкой.\n\n"
        "• /settings — вид картинок и язык\n"
        "• /meta — мета и коды колод\n"
        "• /card — карта по названию\n"
        "• /help — все команды\n\n"
        f'<a href="{source_code}">Исходный код</a> · AGPL-3.0-or-later',
        f"{f'Hi, {name}!' if name else 'Hi!'}\n\n"
        "Send me a deck code (it starts with <code>AA</code>) and I will draw "
        "the deck as a picture.\n\n"
        "• /settings — image look and language\n"
        "• /meta — the meta and deck codes\n"
        "• /card — a card by name\n"
        "• /help — all commands\n\n"
        f'<a href="{source_code}">Source code</a> · AGPL-3.0-or-later',
    )
    await message.answer(
        text, reply_markup=main_menu_keyboard() if is_private else None
    )
    telegram_language = str(getattr(user, "language_code", None) or "").split("-")[0]
    if (
        is_private
        and current_language() == LANGUAGE_RU
        and telegram_language.lower() not in _RUSSIAN_FRIENDLY_LANGUAGES
    ):
        await message.answer(
            "The bot also speaks English, and so do the cards on its pictures.",
            reply_markup=switch_to_english_keyboard(),
        )


@router.message(Command("menu"))
async def cmd_menu(message: types.Message):
    """Обновить клавиатуру (показать кнопки меню)."""
    if message.chat.type == "private":
        await message.answer(
            tr("Меню обновлено 👇", "Here is the menu 👇"),
            reply_markup=main_menu_keyboard(),
        )
    else:
        await message.answer(
            tr(
                "Кнопки меню доступны только в личном чате.",
                "The menu buttons work only in a private chat.",
            )
        )


@router.message(Command("help"))
@router.message(F.text.in_(menu_labels("help")))
async def cmd_help(message: types.Message):
    """Справка по всем пользовательским командам."""
    text = tr(
        "📖 <b>Что умеет бот</b>\n"
        "\n"
        "🃏 <b>Колоды</b>\n"
        "• Пришлите код колоды (<code>AA…</code>), и я нарисую её картинкой\n"
        "• <b>/hq</b> <code>AA…</code> — файл до 3840 px, без сжатия Telegram\n"
        "• <b>/compare</b> <code>AA… AA…</code> — чем отличаются две колоды\n"
        "• <b>/findwith</b> <code>Карта1; Карта2</code> — колоды с этими картами\n"
        "\n"
        "🔍 <b>Карты</b>\n"
        "• <b>/card</b> <code>Название</code> — по-русски, по-английски или с опечаткой\n"
        "• <b>/card random</b> — случайная карта; можно уточнить: "
        "<code>random mage</code>, <code>random legendary</code>, "
        "<code>random spell</code>\n"
        "\n"
        "📊 <b>Статистика</b>\n"
        "• <b>/meta</b> — архетипы Стандарта и Вольного с кодами колод\n"
        "• <b>/arena</b> — винрейты классов Арены\n"
        "• <b>/comps</b> — стратегии Полей сражений\n"
        "\n"
        "👤 <b>Для вас</b>\n"
        "• <b>/settings</b> — вид картинок, язык и настройки групп\n"
        "• <b>/profile</b> — сохранённые колоды и Manacost ID\n"
        "• Под колодой есть кнопки: сохранить её в профиль или скачать файлом",
        "📖 <b>What the bot can do</b>\n"
        "\n"
        "🃏 <b>Decks</b>\n"
        "• Send a deck code (<code>AA…</code>) and I will draw the deck\n"
        "• <b>/hq</b> <code>AA…</code> — a file up to 3840 px, no Telegram compression\n"
        "• <b>/compare</b> <code>AA… AA…</code> — how two decks differ\n"
        "• <b>/findwith</b> <code>Card1; Card2</code> — decks with these cards\n"
        "\n"
        "🔍 <b>Cards</b>\n"
        "• <b>/card</b> <code>Name</code> — in English or Russian, typos are fine\n"
        "• <b>/card random</b> — a random card; you can narrow it down: "
        "<code>random mage</code>, <code>random legendary</code>, "
        "<code>random spell</code>\n"
        "\n"
        "📊 <b>Statistics</b>\n"
        "• <b>/meta</b> — Standard and Wild archetypes with deck codes\n"
        "• <b>/arena</b> — Arena class win rates\n"
        "• <b>/comps</b> — Battlegrounds strategies\n"
        "\n"
        "👤 <b>For you</b>\n"
        "• <b>/settings</b> — image look, language and group settings\n"
        "• <b>/profile</b> — saved decks and Manacost ID\n"
        "• Buttons under a deck save it to your profile or send it as a file",
    )
    if message.from_user and is_admin(message.from_user.id):
        text += tr(
            "\n\n🛠 <b>/health</b> — диагностика источников и токенов (админ)",
            "\n\n🛠 <b>/health</b> — diagnostics of sources and tokens (admin)",
        )
    await message.answer(
        text,
        reply_markup=main_menu_keyboard() if message.chat.type == "private" else None,
    )


def _load_manacost_card_data_sync(
    dbf_id: int, local_card: dict | None = None
) -> dict:
    return manacost_get_card_with_fallback(
        dbf_id,
        local_card,
        card_format="wild",
    )


def _load_manacost_card_sync(
    dbf_id: int,
    local_card: dict | None = None,
    view: str = "card",
    card_language: str = LANGUAGE_RU,
) -> tuple[dict, bytes]:
    if view == "art":
        api_card = _load_manacost_card_data_sync(dbf_id, local_card or {})
        art = manacost_get_card_full_art(str(api_card["id"]))
        return api_card, build_full_art_showcase(art, card_name(api_card))
    api_card, image_bytes = manacost_get_card_bundle_with_fallback(
        dbf_id,
        local_card or {},
        card_format="wild",
        language=card_language,
    )
    return api_card, build_card_showcase(image_bytes, card_name(api_card))


async def _send_one_card(
    target: types.Message | types.CallbackQuery,
    dbf_id: int,
    card: dict | None = None,
    status_message: types.Message | None = None,
    view: str = "card",
):
    """Show one card and allow switching between card render and full art."""
    local_card = card or get_card_by_dbfid(dbf_id)
    chat = (target.message if isinstance(target, types.CallbackQuery) else target).chat
    user = target.from_user
    theme = theme_for_context(user.id if user else None, chat.id)
    try:
        # to_thread, unlike run_in_executor, keeps the language of the update.
        api_card, image_bytes = await asyncio.to_thread(
            _load_manacost_card_sync,
            dbf_id,
            local_card,
            view,
            theme["card_language"],
        )
    except Exception as e:
        _log_failure("card failed", e)
        detail = str(e).lower()
        msg = (
            tr(
                "Эта версия карты недоступна в базе данных Манакоста. "
                "Попробуйте снова через /card и выберите другой вариант.",
                "This version of the card is not in the Manacost database. "
                "Try /card again and pick another one.",
            )
            if "404" in detail or "not found" in detail or "не найдена" in detail
            else tr(
                "Сервис карт временно недоступен. Попробуйте ещё раз чуть позже.",
                "The card service is not available now. Please try a bit later.",
            )
        )
        if isinstance(target, types.CallbackQuery):
            await target.answer(msg, show_alert=True)
        else:
            if status_message:
                try:
                    await status_message.delete()
                except Exception:
                    pass
            await target.answer(msg)
        return
    caption = card_caption(api_card)
    card_prefix = "✅ " if view == "card" else ""
    art_prefix = "✅ " if view == "art" else ""
    keyboard_rows = [
        [
            InlineKeyboardButton(
                text=card_prefix + tr("Карта", "Card"),
                callback_data=f"card_view:card:{dbf_id}",
            ),
            InlineKeyboardButton(
                text=art_prefix + tr("Арт карты", "Card art"),
                callback_data=f"card_view:art:{dbf_id}",
            ),
        ],
    ]
    if not api_card.get("_metadataFallback"):
        keyboard_rows.append([
            InlineKeyboardButton(
                text=tr("Подробнее о карте", "More about the card"),
                url=manacost_card_web_url(api_card),
            )
        ])
    reply_markup = InlineKeyboardMarkup(inline_keyboard=keyboard_rows)
    photo = BufferedInputFile(image_bytes, filename=f"{api_card['id']}.jpg")
    if isinstance(target, types.CallbackQuery):
        await target.message.edit_media(InputMediaPhoto(media=photo, caption=caption), reply_markup=reply_markup)
        await target.answer()
    else:
        if status_message:
            try:
                await status_message.delete()
            except Exception:
                pass
        await target.answer_photo(photo, caption=caption, reply_markup=reply_markup)


@router.message(Command("card"))
async def cmd_card(message: types.Message):
    """Команда /card: строгий поиск, при отсутствии — нечёткий; одна карта — показ, несколько — кнопки выбора; поддержка /card random [класс|редкость]."""
    text = (message.text or "").strip()
    parts = text.split(maxsplit=1)
    query = (parts[1].strip() if len(parts) > 1 else "").strip()
    if not query:
        await message.answer(
            tr(
                "Напишите название карты или id:\n"
                "• <code>/card Терран</code>\n"
                "• <code>/card 12345</code> (dbfId)\n"
                "• <code>/card CORE_CS3_027</code>\n"
                "• <code>/card random</code>, <code>/card random mage</code>, <code>/card random legendary</code>\n"
                "• <code>/card random minion</code>, <code>/card random spell</code>",
                "Send a card name or id:\n"
                "• <code>/card Terran</code>\n"
                "• <code>/card 12345</code> (dbfId)\n"
                "• <code>/card CORE_CS3_027</code>\n"
                "• <code>/card random</code>, <code>/card random mage</code>, <code>/card random legendary</code>\n"
                "• <code>/card random minion</code>, <code>/card random spell</code>",
            )
        )
        return

    hsjson_configure(HSJSON_CARDS_URL)
    q_lower = query.lower().strip()

    # Режим случайной карты
    if q_lower == "random" or q_lower.startswith("random "):
        rest = q_lower[6:].strip()
        card_class = None
        rarity = None
        card_type = None
        type_map = {
            "minion": "minion", "существо": "minion",
            "spell": "spell", "заклинание": "spell",
            "weapon": "weapon", "оружие": "weapon",
            "hero": "hero", "локация": "location", "location": "location",
        }
        if rest:
            class_map = {
                "mage": "mage", "маг": "mage", "воин": "warrior", "warrior": "warrior",
                "охотник": "hunter", "hunter": "hunter", "друид": "druid", "druid": "druid",
                "жрец": "priest", "priest": "priest", "разбойник": "rogue", "rogue": "rogue",
                "шаман": "shaman", "shaman": "shaman", "warlock": "warlock", "демонолог": "warlock",
                "паладин": "paladin", "paladin": "paladin",
            }
            rarity_map = {
                "legendary": "legendary", "легендарная": "legendary", "epic": "epic", "эпик": "epic",
                "rare": "rare", "редкая": "rare", "common": "common", "обычная": "common",
            }
            tokens = rest.lower().split()
            for t in tokens:
                if t in type_map:
                    card_type = type_map[t]
                elif t in class_map:
                    card_class = class_map[t]
                elif t in rarity_map:
                    rarity = rarity_map[t]
                elif t in ("mage", "warrior", "hunter", "druid", "priest", "rogue", "shaman", "warlock", "paladin"):
                    card_class = t
                elif t in ("legendary", "epic", "rare", "common"):
                    rarity = t
        card = await asyncio.to_thread(
            get_random_card, card_class=card_class, rarity=rarity, card_type=card_type
        )
        if card:
            status_msg = await message.answer(tr("Загружаю карту…", "Loading the card…"))
            await _send_one_card(message, card["id"], card=card, status_message=status_msg)
        else:
            await message.answer(
                tr(
                    "Не найдено карт по заданным фильтрам.",
                    "No cards match these filters.",
                )
            )
        _log_bot_event("card", getattr(message.chat, "type", None), {"query": query})
        return

    status_msg = await message.answer(
        tr(
            "🔎 Ищу карту в базе данных Манакоста…",
            "🔎 Searching the Manacost database…",
        )
    )
    try:
        matches = await asyncio.to_thread(
            manacost_search_cards_flexible, query, card_format="wild", limit=15
        )
    except Exception as e:
        _log_failure("card search failed", e)
        try:
            await status_msg.delete()
        except Exception:
            pass
        await message.answer(
            tr(
                "Сервис поиска карт временно недоступен. "
                "Попробуйте ещё раз чуть позже.",
                "The card search is not available now. Please try a bit later.",
            )
        )
        return

    if not matches:
        local_hints = await asyncio.to_thread(
            lambda: (
                find_cards_by_query(query)
                or search_cards_fuzzy(query, limit=5)
                or suggest_cards_by_name(query, limit=5)
            )
        )
        try:
            await status_msg.delete()
        except Exception:
            pass
        if local_hints:
            names = []
            for card in local_hints:
                name = str(card.get("name") or "").strip()
                if name and name not in names:
                    names.append(name)
            suffix = (
                tr(
                    "\n\nПохожие названия из других режимов: ",
                    "\n\nSimilar names from other modes: ",
                )
                + ", ".join(html.escape(name) for name in names[:4])
                + "."
                if names
                else ""
            )
            await message.answer(
                tr(
                    f"По запросу <b>{html.escape(query)}</b> нет доступной "
                    f"карты в базе данных Манакоста.{suffix}\n\n"
                    "Можно искать по части названия, на русском или английском — "
                    "бот также исправляет небольшие опечатки и неверную раскладку.",
                    f"The Manacost database has no card for <b>{html.escape(query)}</b>."
                    f"{suffix}\n\n"
                    "You can search by a part of the name in English or Russian. "
                    "Small typos are fine.",
                )
            )
        else:
            await message.answer(
                tr(
                    f"По запросу <b>{html.escape(query)}</b> ничего не найдено.\n\n"
                    "Попробуйте часть названия, английское название, CardID "
                    "или dbfId. Небольшие опечатки и раскладку бот исправляет сам.",
                    f"Nothing found for <b>{html.escape(query)}</b>.\n\n"
                    "Try a part of the name, a CardID or a dbfId. "
                    "Small typos are fine.",
                )
            )
        return

    if len(matches) == 1:
        card = matches[0]
        dbf_id, _name, _details = card_search_option(card)
        if dbf_id is None:
            try:
                await status_msg.delete()
            except Exception:
                pass
            await message.answer(
                tr("У найденной карты отсутствует dbfId.", "This card has no dbfId.")
            )
            return
        try:
            await status_msg.edit_text(tr("Загружаю карту…", "Loading the card…"))
        except Exception:
            pass
        await _send_one_card(message, dbf_id, card=card, status_message=status_msg)
        _log_bot_event("card", getattr(message.chat, "type", None), {"query": query})
        return

    # Несколько вариантов — список с инлайн-кнопками
    try:
        await status_msg.delete()
    except Exception:
        pass
    lines = [
        tr(
            f"По запросу <b>{html.escape(query)}</b> найдено несколько карт. "
            "Выберите нужную:",
            f"Several cards match <b>{html.escape(query)}</b>. Pick one:",
        )
    ]
    buttons = []
    for i, card in enumerate(matches[:15], 1):
        dbf_id, name, details = card_search_option(card)
        if dbf_id is None:
            continue
        escaped_details = f" — {html.escape(details)}" if details else ""
        lines.append(f"{i}. <b>{html.escape(name)}</b>{escaped_details}")
        label = f"{name} · {details}" if details else name
        buttons.append(
            InlineKeyboardButton(
                text=label[:60],
                callback_data=f"card_pick:{dbf_id}",
            )
        )
    keyboard = InlineKeyboardMarkup(inline_keyboard=[buttons[i : i + 2] for i in range(0, len(buttons), 2)])
    await message.answer("\n".join(lines), reply_markup=keyboard)
    _log_bot_event("card", getattr(message.chat, "type", None), {"query": query})


def _outdated_button() -> str:
    return tr(
        "Эта кнопка больше не работает. Повторите команду.",
        "This button no longer works. Please repeat the command.",
    )


@router.callback_query(F.data.startswith("card_pick:"))
async def cb_card_pick(callback: types.CallbackQuery):
    """Показать выбранную по кнопке карту (заменить сообщение со списком на фото карты)."""
    raw = callback.data.split(":", 1)[1].strip()
    dbf_id = int(raw) if raw.isdigit() else None
    if dbf_id is None:
        await callback.answer(_outdated_button(), show_alert=True)
        return
    await _send_one_card(callback, dbf_id)


@router.callback_query(F.data.startswith("card_view:"))
async def cb_card_view(callback: types.CallbackQuery):
    parts = callback.data.split(":")
    if len(parts) != 3 or parts[1] not in {"card", "art"} or not parts[2].isdigit():
        await callback.answer(_outdated_button(), show_alert=True)
        return
    await _send_one_card(callback, int(parts[2]), view=parts[1])


def _build_findwith_api_keyboard(
    decks: list[dict], search_token: str, page: int
) -> InlineKeyboardMarkup:
    """Deck buttons and pagination for an API-backed /findwith result."""
    offset = page * FINDWITH_PER_PAGE
    rows = []
    for i, deck in enumerate(decks[offset : offset + FINDWITH_PER_PAGE]):
        num = offset + i + 1
        label = deck.get("deck_name") or tr(f"Колода {num}", f"Deck {num}")
        wr = deck.get("winrate")
        details = [f"{wr:.1f}%"] if isinstance(wr, (int, float)) else []
        details.append(f"{format_number(deck.get('games') or 0)} {tr('игр', 'games')}")
        button_text = " · ".join([f"{num}. {label}", *details])
        rows.append([
            InlineKeyboardButton(
                text=button_text[:60],
                callback_data=f"findapi_deck:{deck['deck_id']}",
            )
        ])
    total_pages = max(1, (len(decks) + FINDWITH_PER_PAGE - 1) // FINDWITH_PER_PAGE)
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"findapi_page:{search_token}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="findwith_noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"findapi_page:{search_token}:{page + 1}"))
        rows.append(nav)
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render_deck(
    deck_code: str, deck_name: str | None, theme: dict, path: str
) -> dict | None:
    """Draw a deck into ``path``, cache the result and describe it."""
    timings: dict = {}
    image, cost, deck_class, deck_mode, card_dbf_ids = await create_picture(
        deck_code, deck_name=deck_name, timings=timings, **render_options(theme)
    )
    if not image:
        return None
    await asyncio.to_thread(image.save, path, format="JPEG", quality=92, optimize=True)
    rendered = {
        "cost": cost,
        "deck_class": normalize_deck_class_name(deck_class),
        "deck_mode": deck_mode,
        "card_dbf_ids": card_dbf_ids,
    }
    cache_entry = await asyncio.to_thread(
        store_render_cache,
        deck_code=deck_code,
        deck_name=deck_name,
        source_path=path,
        image_style=theme["cache_style"],
        card_language=theme["card_language"],
        fallback=bool(timings.get("hq_fallback")),
        **rendered,
    )
    return {**rendered, "cache_entry": cache_entry}


def _new_temporary_picture() -> tuple[str, str]:
    """Key for the "download" button and the path it stands for."""
    key = uuid.uuid4().hex[:12]
    return key, os.path.join(_TMP_DIR, f"_tmp_dl_{key}.jpg")


async def _deck_photo_caption(deck_code: str, deck: dict) -> str:
    return caption_with_archetype(
        build_deck_caption(deck["deck_class"], deck["deck_mode"], deck["cost"]),
        await _recognize_archetype_async(deck_code),
    )


def _remember_generated_deck(
    deck_code: str, deck_name: str | None, deck: dict, user: types.User | None
) -> int | None:
    """Give the deck an id, so the "save" button can refer to it."""
    try:
        if user:
            ensure_bot_user(user.id, username=user.username, first_name=user.first_name)
        return add_generated_with_cards(
            deck_code=deck_code,
            deck_name=deck_name,
            cost=deck["cost"],
            filename=f"bot:{uuid.uuid4().hex}",
            dbf_ids=deck["card_dbf_ids"],
            source="telegram",
            deck_class=deck["deck_class"],
            deck_mode=deck["deck_mode"],
            user_id=user.id if user else None,
        )
    except Exception as e:
        print(f"[Deckview] Не удалось сохранить колоду в БД: {e}")
        return None


async def _send_deck_photo(
    chat_id: int,
    deck: dict,
    reply_to_message_id: int | None = None,
    user_id: int | None = None,
):
    """Собрать колоду, отправить фото с кнопками «Скопировать», «Скачать», «Сохранить»."""
    deck_code = deck["deck_code"]
    deck_name = deck.get("deck_name")
    theme = theme_for_context(user_id, chat_id)
    download_key, tmp_path = _new_temporary_picture()
    cache_entry = await asyncio.to_thread(
        lookup_render_cache,
        deck_code,
        deck_name,
        scope="telegram",
        image_style=theme["cache_style"],
        card_language=theme["card_language"],
    )
    if cache_entry and await asyncio.to_thread(
        materialize_render_cache, cache_entry, tmp_path
    ):
        rendered = {
            "cost": cache_entry["cost"],
            "deck_class": cache_entry.get("deck_class"),
            "deck_mode": cache_entry.get("deck_mode"),
            "cache_entry": cache_entry,
        }
    else:
        try:
            rendered = await _render_deck(deck_code, deck_name, theme, tmp_path)
        except Exception as e:
            _log_failure("deck photo failed", e)
            return False
        if rendered is None:
            return False
    if archetype := str(deck.get("archetype_name") or "").strip():
        caption = caption_with_archetype(
            build_deck_caption(
                rendered["deck_class"],
                rendered["deck_mode"] or deck.get("deck_mode"),
                rendered["cost"],
            ),
            {"success": True, "archetype": archetype},
        )
    else:
        caption = await _deck_photo_caption(deck_code, rendered)
    await bot.send_photo(
        chat_id,
        FSInputFile(tmp_path),
        caption=caption,
        reply_markup=build_deck_action_keyboard(
            deck_code,
            build_download_reference(
                rendered["cache_entry"], fallback_reference=download_key
            ),
            deck.get("id"),
            theme["button_layout"],
        ),
        reply_to_message_id=reply_to_message_id,
    )
    return True


@router.callback_query(F.data.startswith("save_deck:"))
async def cb_save_deck(callback: types.CallbackQuery):
    """Сохранить колоду в профиль пользователя."""
    raw = callback.data.removeprefix("save_deck:").strip()
    if not raw or not raw.isdigit():
        await callback.answer(_outdated_button(), show_alert=True)
        return
    gen_id = int(raw)
    user_id = callback.from_user.id if callback.from_user else 0
    added = save_deck_for_user(user_id, gen_id)
    await callback.answer(
        tr("Колода сохранена в профиль.", "The deck is in your profile.")
        if added
        else tr("Колода уже в профиле.", "The deck is already in your profile.")
    )


@router.message(Command("findwith"))
async def cmd_findwith(message: types.Message):
    """Find current Manacost database decks containing every requested card."""
    text = (message.text or "").strip()
    parts = text.split(maxsplit=1)
    query = (parts[1].strip() if len(parts) > 1 else "").strip()
    if not query:
        await message.answer(
            tr(
                "Укажите название карты или id.\n"
                "Пример: <code>/findwith Лейрой</code>, <code>/findwith 559</code>\n"
                "Несколько карт: <code>/findwith Карта1; Карта2</code> — найду колоды со всеми картами.",
                "Send a card name or id.\n"
                "Example: <code>/findwith Leeroy</code>, <code>/findwith 559</code>\n"
                "Several cards: <code>/findwith Card1; Card2</code> finds decks with all of them.",
            )
        )
        return

    tokens = [t.strip() for t in re.split(r"[;|\n\r]+", query) if t.strip()]
    if not tokens:
        await message.answer(tr("Укажите хотя бы одну карту.", "Name at least one card."))
        return

    def resolve_all():
        out: list[int] = []
        names: list[str] = []
        seen: set[int] = set()
        unresolved: list[str] = []
        for token in tokens:
            if token.isdigit():
                local_card = get_card_by_dbfid(int(token))
                card_id = str((local_card or {}).get("cardId") or "").strip()
                try:
                    best = (
                        manacost_get_card(card_id, card_format="wild")
                        if card_id
                        else manacost_get_card_by_dbf_id(int(token), card_format="wild")
                    )
                except Exception:
                    best = None
                matches = [best] if best else []
            else:
                matches = manacost_search_cards(token, card_format="wild", limit=5)
            best = next(
                (
                    card
                    for card in matches
                    if str(card.get("dbfId")) == token
                    or str(card.get("id") or "").lower() == token.lower()
                    or token.lower()
                    in {
                        localized(card.get("name"), LANGUAGE_RU).lower(),
                        localized(card.get("name"), LANGUAGE_EN).lower(),
                    }
                ),
                matches[0] if matches else None,
            )
            if not best or best.get("dbfId") is None:
                unresolved.append(token)
                continue
            dbf_id = int(best["dbfId"])
            if dbf_id not in seen:
                seen.add(dbf_id)
                out.append(dbf_id)
                names.append(localized(best.get("name")) or token)
        return out, names, unresolved

    status = await message.answer(
        tr(
            "🔎 Ищу актуальные колоды в базе Манакоста…",
            "🔎 Searching current decks in the Manacost database…",
        )
    )
    search_failed = tr(
        "Поиск колод сейчас не отвечает. Повторите /findwith чуть позже.",
        "The deck search is not responding. Try /findwith again a bit later.",
    )
    try:
        dbf_ids, card_names, unresolved = await asyncio.to_thread(resolve_all)
    except Exception as e:
        _log_failure("findwith cards failed", e)
        await status.edit_text(search_failed)
        return
    if not dbf_ids:
        await status.edit_text(
            tr(
                "Карты не найдены в базе данных Манакоста. "
                "Проверьте названия или dbfId.",
                "The Manacost database has no such cards. "
                "Check the names or dbfId.",
            )
        )
        _log_bot_event("findwith", getattr(message.chat, "type", None), {"query": query, "found": False})
        return

    unresolved_line = ""
    if unresolved:
        unresolved_line = (
            "\n⚠️ "
            + tr("Не распознаны: ", "Not recognized: ")
            + ", ".join(html.escape(x) for x in unresolved)
        )
    cards_text = html.escape(", ".join(card_names))
    try:
        decks = await asyncio.to_thread(manacost_find_decks_with_cards, dbf_ids)
    except Exception as e:
        _log_failure("findwith decks failed", e)
        await status.edit_text(search_failed)
        return
    if not decks:
        await status.edit_text(
            tr(
                "В актуальной базе данных Манакоста нет колод со всеми картами: "
                f"<b>{cards_text}</b>.",
                "The current Manacost database has no decks with all of these "
                f"cards: <b>{cards_text}</b>.",
            )
            + unresolved_line
        )
        _log_bot_event("findwith", getattr(message.chat, "type", None), {"query": query, "found": False, "multi": True})
        return
    search_token = manacost_remember_search(decks)
    await status.edit_text(
        tr(
            f"Найдено актуальных колод: <b>{len(decks)}</b>\n"
            f"Карты: <b>{cards_text}</b>{unresolved_line}\n\nВыберите колоду:",
            f"Current decks found: <b>{len(decks)}</b>\n"
            f"Cards: <b>{cards_text}</b>{unresolved_line}\n\nPick a deck:",
        ),
        reply_markup=_build_findwith_api_keyboard(decks, search_token, 0),
    )
    _log_bot_event(
        "findwith",
        getattr(message.chat, "type", None),
        {"query": query, "found": True, "total": len(decks), "source": "manacost_api"},
    )


@router.callback_query(F.data.startswith("findapi_deck:"))
async def cb_findwith_api_deck(callback: types.CallbackQuery):
    deck_id = callback.data.removeprefix("findapi_deck:").strip()
    await callback.answer(tr("Собираю колоду…", "Drawing the deck…"))
    try:
        raw_deck = await asyncio.to_thread(manacost_get_deck, deck_id)
    except Exception:
        raw_deck = None
    if not raw_deck:
        await callback.message.answer(
            tr(
                "Данные колоды устарели. Повторите /findwith.",
                "This deck is outdated. Repeat /findwith.",
            )
        )
        return
    deck = manacost_api_deck_to_bot(raw_deck)
    ok = await _send_deck_photo(
        callback.message.chat.id,
        deck,
        reply_to_message_id=callback.message.message_id,
        user_id=callback.from_user.id,
    )
    if not ok:
        await callback.message.answer(render_failed())


@router.callback_query(F.data.startswith("findapi_page:"))
async def cb_findwith_api_page(callback: types.CallbackQuery):
    rest = callback.data.removeprefix("findapi_page:").strip()
    parts = rest.split(":", 1)
    if len(parts) != 2 or not parts[1].lstrip("-").isdigit():
        await callback.answer(_outdated_button(), show_alert=True)
        return
    token, page = parts[0], int(parts[1])
    decks = manacost_remembered_search(token)
    if not decks:
        await callback.answer(
            tr(
                "Поиск устарел. Повторите /findwith.",
                "This search is outdated. Repeat /findwith.",
            ),
            show_alert=True,
        )
        return
    total_pages = max(1, (len(decks) + FINDWITH_PER_PAGE - 1) // FINDWITH_PER_PAGE)
    if page < 0 or page >= total_pages:
        await callback.answer()
        return
    try:
        await callback.message.edit_reply_markup(
            reply_markup=_build_findwith_api_keyboard(decks, token, page)
        )
    except Exception:
        pass
    await callback.answer()


@router.callback_query(F.data == "findwith_noop")
async def cb_findwith_noop(callback: types.CallbackQuery):
    """Кнопка «Стр. N/K» — только подтверждение нажатия."""
    await callback.answer()


# ─────────────────────────────────────────────────────────────────────────────
# /compare — сравнение двух колод
# ─────────────────────────────────────────────────────────────────────────────

# Premium-эмодзи редкости для сравнения (по rarityId)
_COMPARE_RARITY_EMOJI_ID = {
    5: "5440706176473917538",  # Легендарная
    4: "5440642671087479069",  # Эпическая
    3: "5438477376210103271",  # Редкая
    2: "5438166708340682874",  # Обычная
    1: "5438166708340682874",  # Бесплатная (как обычная)
}
_COMPARE_RARITY_FALLBACK = {5: "🟠", 4: "🟣", 3: "🔵", 2: "⬜", 1: "⬜"}


def _rarity_tgemoji(rarity_id) -> str:
    """Возвращает <tg-emoji> тег для иконки редкости карты."""
    eid = _COMPARE_RARITY_EMOJI_ID.get(rarity_id, _COMPARE_RARITY_EMOJI_ID[2])
    fb = _COMPARE_RARITY_FALLBACK.get(rarity_id, "⬜")
    return f'<tg-emoji emoji-id="{eid}">{fb}</tg-emoji>'


# Кэш кодов колод для кнопок сравнения: key -> (code1, code2), макс. 200 записей
_compare_cache: dict[str, tuple[str, str]] = {}
_COMPARE_CACHE_MAX = 200


def _build_card_map_for_compare(cards: list) -> dict:
    """Строит словарь {dbfId: (name, qty, rarityId)} из списка карт Blizzard API.

    Пропускает неколлекционируемые карты (Fabled-компаньоны),
    которые идут через sideboard автоматически.
    """
    result: dict = {}
    for c in cards:
        dbf_id = c.get("id")
        if dbf_id is None:
            continue
        # Пропускаем явно неколлекционируемые (Blizzard возвращает collectible=0)
        raw_coll = c.get("collectible")
        if raw_coll is not None and not raw_coll:
            continue
        qty = c.get("deckQuantity") or c.get("quantity") or 1
        try:
            qty = int(qty)
        except (TypeError, ValueError):
            qty = 1
        name = (c.get("name") or "").strip() or tr(f"Карта {dbf_id}", f"Card {dbf_id}")
        rarity = c.get("rarityId") or 2
        if dbf_id in result:
            # Если карта встречается дважды в списке (иногда бывает с дублями API) — суммируем
            prev_name, prev_qty, prev_rarity = result[dbf_id]
            result[dbf_id] = (prev_name, prev_qty + qty, prev_rarity)
        else:
            result[dbf_id] = (name, qty, rarity)
    return result


def _with_english_names(card_map: dict) -> dict:
    return {
        dbf_id: (get_card_en_name(dbf_id) or name, qty, rarity)
        for dbf_id, (name, qty, rarity) in card_map.items()
    }


def _compare_keyboard(code1: str, code2: str) -> InlineKeyboardMarkup:
    """Buttons that draw the compared decks; the codes stay in memory."""
    key = uuid.uuid4().hex[:12]
    if len(_compare_cache) >= _COMPARE_CACHE_MAX:
        for old_key in list(_compare_cache.keys())[:20]:
            _compare_cache.pop(old_key, None)
    _compare_cache[key] = (code1, code2)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=tr(f"🖼 Колода {number}", f"🖼 Deck {number}"),
                    callback_data=f"cmp_img:{key}:{number}",
                )
                for number in (1, 2)
            ]
        ]
    )


@router.message(Command("compare"))
async def cmd_compare(message: types.Message):
    """Сравнить две колоды: показывает уникальные карты каждой и общий состав."""
    raw = (message.text or "").strip()

    codes = [code for word in raw.split() if (code := deck_code_token(word))]

    if len(codes) < 2:
        await message.answer(
            tr(
                "Укажите два кода колоды через пробел или с новой строки:\n\n"
                "<code>/compare AA… AA…</code>\n\n"
                "Код начинается с <code>AA</code>: скопируйте колоду в Hearthstone.",
                "Send two deck codes, separated by a space or a new line:\n\n"
                "<code>/compare AA… AA…</code>\n\n"
                "A code starts with <code>AA</code>: copy a deck in Hearthstone.",
            )
        )
        return

    code1, code2 = codes[0], codes[1]

    if code1 == code2:
        await message.answer(
            tr(
                "⚠️ Оба кода одинаковые. Пришлите два <b>разных</b> кода.",
                "⚠️ Both codes are the same. Send two <b>different</b> codes.",
            )
        )
        return

    status_msg = await message.answer(
        tr("⏳ <b>Читаю обе колоды…</b>", "⏳ <b>Reading both decks…</b>")
    )

    try:
        # Декодируем обе колоды параллельно
        results = await asyncio.gather(
            retrieve_deck(code1),
            retrieve_deck(code2),
            return_exceptions=True,
        )

        errors = []
        for i, res in enumerate(results, 1):
            if isinstance(res, Exception):
                _log_failure(f"compare deck {i} failed", res)
            if not isinstance(res, tuple) or res[0] == 0:
                errors.append(
                    tr(
                        f"Колоду {i} не удалось прочитать, проверьте её код.",
                        f"Deck {i} could not be read, check its code.",
                    )
                )
        if errors:
            await status_msg.edit_text("❌ " + "\n".join(errors))
            return

        (resp1, cls1_id, side1), (resp2, cls2_id, side2) = results

        # Считаем пыль параллельно (включая sideboard для корректного учёта Fabled)
        cost1, cost2 = await asyncio.gather(
            get_cost_of_deck(resp1["cards"] + side1),
            get_cost_of_deck(resp2["cards"] + side2),
        )

        # Метаданные
        unknown_class = tr("Неизвестно", "Unknown")
        class1_name = (resp1.get("class") or {}).get("name") or unknown_class
        class2_name = (resp2.get("class") or {}).get("name") or unknown_class
        _fmt_map = {
            "standard": "Стандарт", "wild": "Вольный",
            "classic": "Классический", "twist": "Потасовка",
        }
        mode1 = mode_name(_fmt_map.get((resp1.get("format") or "").lower(), "Стандарт"))
        mode2 = mode_name(_fmt_map.get((resp2.get("format") or "").lower(), "Стандарт"))

        # Карточные словари (только коллекционируемые карты из основной колоды)
        map1 = _build_card_map_for_compare(resp1["cards"])
        map2 = _build_card_map_for_compare(resp2["cards"])
        if current_language() == LANGUAGE_EN:
            map1, map2 = await asyncio.to_thread(
                lambda: (_with_english_names(map1), _with_english_names(map2))
            )

        ids1, ids2 = set(map1), set(map2)
        only1 = ids1 - ids2
        only2 = ids2 - ids1
        shared = ids1 & ids2
        # Общие карты с разным количеством
        diff_qty = {d for d in shared if map1[d][1] != map2[d][1]}
        pure_shared = shared - diff_qty

        def _sort_key(dbf_id: int, card_map: dict) -> tuple:
            name, qty, rarity = card_map[dbf_id]
            return (-rarity, name.lower())  # Легендарные первыми, потом по алфавиту

        def _card_line(dbf_id: int, card_map: dict) -> str:
            name, qty, rarity = card_map[dbf_id]
            icon = _rarity_tgemoji(rarity)
            prefix = f"{qty}× " if qty > 1 else ""
            return f"{icon} {prefix}{html.escape(name)}"

        dust_word = tr("пыли", "dust")

        # Заголовок с классами
        def _deck_header(cls_name: str, mode: str, cost: int) -> str:
            norm = normalize_deck_class_name(cls_name)
            emoji_id = CLASS_EMOJI_ID_MAP.get(norm or "")
            emoji_str = f'<tg-emoji emoji-id="{emoji_id}">🛡️</tg-emoji> ' if emoji_id else ""
            return (
                f"{emoji_str}<b>{html.escape(class_name(norm) or cls_name)}</b> · {mode} · "
                f"{format_number(cost)} {dust_word}"
            )

        lines = [
            tr("🆚 <b>Сравнение колод</b>\n", "🆚 <b>Deck comparison</b>\n"),
            f"1️⃣  {_deck_header(class1_name, mode1, cost1)}",
            f"2️⃣  {_deck_header(class2_name, mode2, cost2)}",
        ]

        # Разница стоимости
        cost_diff = abs(cost1 - cost2)
        if cost_diff > 0:
            cheaper_num = "1️⃣" if cost1 < cost2 else "2️⃣"
            difference = f"<b>{format_number(cost_diff)}</b> {dust_word}"
            lines.append(
                tr(
                    f"💰 Колода {cheaper_num} дешевле на {difference}",
                    f"💰 Deck {cheaper_num} is cheaper by {difference}",
                )
            )
        else:
            lines.append(tr("💰 Стоимость одинакова", "💰 Both decks cost the same"))

        if not only1 and not only2 and not diff_qty:
            lines.append(
                tr(
                    "\n✅ Колоды <b>одинаковые</b> по составу!",
                    "\n✅ The decks have <b>the same</b> cards!",
                )
            )
            await status_msg.edit_text(
                "\n".join(lines), reply_markup=_compare_keyboard(code1, code2)
            )
            return

        for icon, number, only, card_map in (("🔴", 1, only1, map1), ("🔵", 2, only2, map2)):
            if not only:
                continue
            title = tr(f"Только в колоде {number}", f"Only in deck {number}")
            lines.append(f"\n{icon} <b>{title}</b> ({len(only)}):")
            for dbf in sorted(only, key=lambda d: _sort_key(d, card_map)):
                lines.append("  • " + _card_line(dbf, card_map))

        if diff_qty:
            title = tr("Разное количество", "Different number of copies")
            lines.append(f"\n🔄 <b>{title}</b> ({len(diff_qty)}):")
            for dbf in sorted(diff_qty, key=lambda d: _sort_key(d, map1)):
                name, qty1, rarity = map1[dbf]
                _, qty2, _ = map2[dbf]
                icon = _rarity_tgemoji(rarity)
                lines.append(
                    f"  {icon} {html.escape(name)}: "
                    f"1️⃣ {qty1}× → 2️⃣ {qty2}×"
                )

        total_diff = len(only1) + len(only2) + len(diff_qty)
        lines.append(
            tr(
                f"\n✅ <b>Общих карт:</b> {len(pure_shared)}\n"
                f"📊 <b>Различий:</b> {total_diff}",
                f"\n✅ <b>Cards in common:</b> {len(pure_shared)}\n"
                f"📊 <b>Differences:</b> {total_diff}",
            )
        )
        await status_msg.edit_text(
            "\n".join(lines), reply_markup=_compare_keyboard(code1, code2)
        )

    except Exception as e:
        _log_failure("compare failed", e)
        try:
            await status_msg.edit_text(
                tr(
                    "❌ Не получилось сравнить колоды. Попробуйте ещё раз чуть позже.",
                    "❌ The decks could not be compared. Please try a bit later.",
                )
            )
        except Exception:
            pass


@router.callback_query(F.data.startswith("cmp_img:"))
async def cb_compare_img(callback: types.CallbackQuery):
    """Кнопка «🖼 Колода N» в сравнении — генерирует и отправляет картинку колоды со стандартными кнопками."""
    _, _, rest = callback.data.partition(":")
    key, _, deck_num = rest.partition(":")
    codes = _compare_cache.get(key)
    if not codes:
        await callback.answer(
            tr(
                "Сравнение устарело. Запустите /compare ещё раз.",
                "This comparison is outdated. Run /compare again.",
            ),
            show_alert=True,
        )
        return

    number = 1 if deck_num == "1" else 2
    code = codes[number - 1]
    label = tr(f"Колода {number}", f"Deck {number}")
    await callback.answer()
    status = await callback.message.answer(
        tr(f"⏳ Рисую колоду {number}…", f"⏳ Drawing deck {number}…")
    )
    try:
        theme = theme_for_context(callback.from_user.id, callback.message.chat.id)
        download_key, tmp_path = _new_temporary_picture()
        rendered = await _render_deck(code, None, theme, tmp_path)
        if rendered is None:
            await status.edit_text(unreadable_deck_code())
            return
        caption = await _deck_photo_caption(code, rendered)
        gen_id = _remember_generated_deck(code, label, rendered, callback.from_user)
        await callback.message.answer_photo(
            FSInputFile(tmp_path, filename=f"deck{number}.jpg"),
            caption=f"🖼 <b>{label}</b>\n{caption}",
            reply_markup=build_deck_action_keyboard(
                code,
                build_download_reference(
                    rendered["cache_entry"], fallback_reference=download_key
                ),
                gen_id,
                theme["button_layout"],
            ),
        )
        await status.delete()
    except Exception as e:
        _log_failure("compare picture failed", e)
        try:
            await status.edit_text(friendly_deck_error(e))
        except Exception:
            pass


# ─────────────────────────────────────────────────────────────────────────────
# /meta — текущая мета Hearthstone (Standard / Wild)
# ─────────────────────────────────────────────────────────────────────────────

def _meta_keyboard(active: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text=("✅ " if active == 1 else "") + "⚔️ " + mode_name("Стандарт"),
                callback_data="meta_fmt:1",
            ),
            InlineKeyboardButton(
                text=("✅ " if active == 2 else "") + "🌙 " + mode_name("Вольный"),
                callback_data="meta_fmt:2",
            ),
        ],
        [
            InlineKeyboardButton(
                text=tr("📊 Все мета-таблицы", "📊 All meta tables"),
                url="https://arena.hs-manacost.ru/standard/meta",
            )
        ],
    ])


_META_CLASS_ID_TO_RU = {
    "warrior": "Воин",
    "demonhunter": "Охотник на демонов",
    "deathknight": "Рыцарь Смерти",
    "hunter": "Охотник",
    "druid": "Друид",
    "paladin": "Паладин",
    "mage": "Маг",
    "priest": "Жрец",
    "rogue": "Разбойник",
    "shaman": "Шаман",
    "warlock": "Чернокнижник",
}


def _meta_class_icon(class_id: str | None) -> str:
    ru_class = _META_CLASS_ID_TO_RU.get(str(class_id or "").strip().lower())
    emoji_id = CLASS_EMOJI_ID_MAP.get(ru_class or "")
    if not emoji_id:
        return "🃏"
    return f'<tg-emoji emoji-id="{emoji_id}">🛡️</tg-emoji>'


def _format_manacost_meta(
    payload: dict, best_decks: dict[str, dict], deck_meta: dict
) -> str:
    card_format = payload.get("format") or "standard"
    format_label = mode_name("Вольный" if card_format == "wild" else "Стандарт")
    period = (payload.get("meta") or {}).get("period") or {}
    patch = period.get("patch") or deck_meta.get("patch") or "—"
    lines = [
        tr(
            f"📊 <b>Мета Hearthstone — {format_label}</b>",
            f"📊 <b>Hearthstone meta — {format_label}</b>",
        ),
        tr(
            f"Патч <b>{html.escape(str(patch))}</b> · Легенда",
            f"Patch <b>{html.escape(str(patch))}</b> · Legend",
        ),
        "",
    ]
    ranked_archetypes = rank_meta_by_winrate(
        payload.get("items") or [],
        limit=META_VIEW_LIMIT,
    )
    for index, archetype in enumerate(ranked_archetypes, 1):
        name = manacost_archetype_name(archetype) or tr("Архетип", "Archetype")
        slug = str(archetype.get("slug") or "")
        metrics = archetype.get("metrics") or {}
        links = archetype.get("links") or {}
        web_url = str(links.get("web") or "https://arena.hs-manacost.ru/standard")
        wr = metrics.get("winratePercent")
        popularity = metrics.get("popularityPercent")
        games = int(metrics.get("games") or 0)
        class_icon = _meta_class_icon(archetype.get("classId"))
        lines.append(
            f'{index}. {class_icon} <b><a href="{html.escape(web_url, quote=True)}">'
            f"{html.escape(str(name))}</a></b>"
        )
        stat_parts = []
        if isinstance(wr, (int, float)):
            stat_parts.append(f"{wr:.1f}% WR")
        if isinstance(popularity, (int, float)):
            stat_parts.append(f"{popularity:.1f}% " + tr("популярность", "popularity"))
        stat_parts.append(f"{format_number(games)} " + tr("игр", "games"))
        lines.append("   " + " · ".join(stat_parts))
        deck = best_decks.get(slug)
        code = str((deck or {}).get("deckCode") or "").strip()
        no_code = tr("Код пока недоступен", "No code yet")
        lines.append(
            f"   <code>{html.escape(code)}</code>" if code else f"   <i>{no_code}</i>"
        )
        lines.append("")
    lines.append(
        tr(
            "<i>Источник: arena.hs-manacost.ru · данные текущего патча</i>",
            "<i>Source: arena.hs-manacost.ru · current patch</i>",
        )
    )
    return "\n".join(lines)


async def _load_manacost_meta(format_id: int) -> tuple[str, InlineKeyboardMarkup]:
    now = time.monotonic()
    cache_key = (int(format_id), current_language())
    cached = _META_VIEW_CACHE.get(cache_key)
    if cached and now - cached[0] < _META_VIEW_CACHE_TTL_SECONDS:
        return cached[1], _meta_keyboard(format_id)

    payload, deck_result = await asyncio.gather(
        asyncio.to_thread(
            manacost_get_meta,
            format_id,
            limit=META_SOURCE_LIMIT,
        ),
        asyncio.to_thread(
            manacost_best_decks_by_archetype,
            format_id,
            (),
        ),
    )
    base_decks, deck_meta = deck_result
    ranked_items = rank_meta_by_winrate(
        payload.get("items") or [],
        limit=META_VIEW_LIMIT,
    )
    payload = {**payload, "items": ranked_items}
    slugs = [
        item.get("slug")
        for item in payload.get("items") or []
        if item.get("slug")
    ]
    missing = [slug for slug in slugs if slug not in base_decks]
    if missing:
        deck_result = await asyncio.to_thread(
            manacost_best_decks_by_archetype,
            format_id,
            slugs,
        )
    best_decks, deck_meta = deck_result
    text = _format_manacost_meta(payload, best_decks, deck_meta)
    _META_VIEW_CACHE[cache_key] = (time.monotonic(), text)
    return text, _meta_keyboard(format_id)


_META_VIEW_CACHE_TTL_SECONDS = 5 * 60
_META_VIEW_CACHE: dict[tuple[int, str], tuple[float, str]] = {}
_META_SWITCH_TASKS: dict[tuple[int, int], asyncio.Task] = {}


async def _cancel_previous_meta_switch(
    callback: types.CallbackQuery,
) -> tuple[tuple[int, int], asyncio.Task | None]:
    key = (
        int(callback.message.chat.id),
        int(callback.message.message_id),
    )
    current = asyncio.current_task()
    previous = _META_SWITCH_TASKS.get(key)
    if previous is not None and previous is not current and not previous.done():
        previous.cancel()
        await asyncio.sleep(0)
    if current is not None:
        _META_SWITCH_TASKS[key] = current
    return key, current


def _finish_meta_switch(
    key: tuple[int, int],
    current: asyncio.Task | None,
) -> None:
    if current is not None and _META_SWITCH_TASKS.get(key) is current:
        _META_SWITCH_TASKS.pop(key, None)


def _meta_unavailable() -> str:
    return tr(
        "❌ Мета сейчас не загружается. Попробуйте чуть позже.",
        "❌ The meta is not loading right now. Please try a bit later.",
    )


@router.message(Command("meta"))
@router.message(F.text.in_(menu_labels("meta")))
async def cmd_meta(message: types.Message):
    """Show current patch meta from the official Manacost Public API."""
    try:
        text, keyboard = await _load_manacost_meta(1)
        await message.answer(
            text,
            reply_markup=keyboard,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        _log_bot_event("meta", getattr(message.chat, "type", None), {"format": "standard", "source": "manacost_api"})
    except Exception as e:
        _log_failure("meta failed", e)
        await message.answer(_meta_unavailable())


@router.callback_query(F.data.startswith("meta_fmt:"))
async def cb_meta_fmt(callback: types.CallbackQuery):
    """Переключение Стандарт ↔ Вольный в /meta."""
    parts = callback.data.split(":")
    if len(parts) != 2 or not parts[1].isdigit():
        await callback.answer(_outdated_button(), show_alert=True)
        return
    format_id = int(parts[1])
    current_buttons = (
        callback.message.reply_markup.inline_keyboard[0]
        if callback.message.reply_markup
        else []
    )
    if any(
        button.callback_data == callback.data and button.text.startswith("✅")
        for button in current_buttons
    ):
        await callback.answer(
            tr("Этот формат уже открыт.", "This format is already open.")
        )
        # A user can click back to the currently displayed format while the
        # opposite format is still loading. That click must cancel the pending
        # switch, otherwise the old request changes the message afterwards.
        switch_key, current_task = await _cancel_previous_meta_switch(callback)
        _finish_meta_switch(switch_key, current_task)
        return
    await callback.answer()
    switch_key, current_task = await _cancel_previous_meta_switch(callback)
    try:
        text, keyboard = await _load_manacost_meta(format_id)
        if _META_SWITCH_TASKS.get(switch_key) is not current_task:
            return
        await callback.message.edit_text(
            text,
            reply_markup=keyboard,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
    except asyncio.CancelledError:
        return
    except Exception as e:
        if _META_SWITCH_TASKS.get(switch_key) is not current_task:
            return
        _log_failure("meta failed", e)
        try:
            # The buttons stay, so the other format is one tap away.
            await callback.message.edit_text(
                _meta_unavailable(), reply_markup=_meta_keyboard(format_id)
            )
        except Exception:
            pass
    finally:
        _finish_meta_switch(switch_key, current_task)


@router.callback_query(F.data.startswith("archetip_"))
async def cb_archetip_removed(callback: types.CallbackQuery):
    """Закрыть старые inline-кнопки удалённой команды."""
    await callback.answer(
        tr("Раздел архетипов удалён.", "The archetypes section is gone."),
        show_alert=True,
    )


def _no_deck_code_hint() -> str:
    return tr(
        "Не нашёл в сообщении код колоды 🤔\n\n"
        "Код начинается с <code>AA</code>: скопируйте колоду в редакторе колод "
        "Hearthstone и вставьте код сюда.\n"
        "Ищете карту? Напишите <code>/card Название</code>.\n"
        "Все команды — /help",
        "There is no deck code in this message 🤔\n\n"
        "A code starts with <code>AA</code>: copy a deck in the Hearthstone "
        "deck editor and paste the code here.\n"
        "Looking for a card? Send <code>/card Name</code>.\n"
        "All commands: /help",
    )


# Максимальная длина названия колоды при вставке из HSReplay и т.п.
MAX_PASTED_DECK_NAME_LENGTH = 50
# Максимум слов в названии — длинные фразы (комментарии) не используем как название
MAX_PASTED_DECK_NAME_WORDS = 5


def _normalize_pasted_deck_name(text_before_code: str) -> str | None:
    """
    Из текста перед кодом колоды (вставка из HSReplay, комментарий и т.п.) извлечь короткое название.
    Игнорирует список карт, метаданные, длинные фразы и комментарии (предложения с запятыми).
    """
    if not text_before_code or not text_before_code.strip():
        return None
    s = text_before_code.strip()
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    for line in lines:
        # Пропускаем метаданные и строки со списком карт
        if line == "#" or line.startswith(
            ("# Класс:", "# Формат:", "# Class:", "# Format:", "# Year of")
        ):
            continue
        if "x (" in line and ")" in line:  # "2x (1) Название карты"
            continue
        if "скопируйте" in line.lower() or "использовать" in line.lower() or "создайте новую колоду" in line.lower():
            continue
        # Убираем ведущие # и ###
        name = line.lstrip("#").strip()
        if not name or len(name) < 2:
            continue
        # Не используем строку, если это похоже на код (только буквы/цифры без пробелов)
        if len(name) > 20 and " " not in name and name.isalnum():
            continue
        # Длинные фразы с запятой — это комментарий, не название
        if "," in name and len(name) > 30:
            continue
        # Слишком много слов — скорее предложение/комментарий, не заголовок
        if len(name.split()) > MAX_PASTED_DECK_NAME_WORDS:
            continue
        if len(name) > MAX_PASTED_DECK_NAME_LENGTH:
            name = name[:MAX_PASTED_DECK_NAME_LENGTH].rstrip()
        return name
    # Запасной вариант: первая строка только если короткая и без запятой
    if lines:
        first = lines[0].lstrip("#").strip()
        if first and "x (" not in first:
            if "," in first or len(first.split()) > MAX_PASTED_DECK_NAME_WORDS:
                return None
            if len(first) <= MAX_PASTED_DECK_NAME_LENGTH:
                return first
    return None


@router.message(Command('stat'))
async def cmd_stat(message: types.Message):
    """Статистика бота: пользователи, события. Только для админов."""
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("⛔ Команда доступна только администраторам.")
        return
    try:
        from deckview.repositories.web import _get_conn
        import psutil, os as _os

        # ── Сбор данных ──────────────────────────────────────────────
        users_total  = get_bot_users_count()
        events_total = get_bot_events_count()
        stats_7      = get_bot_stats_for_dashboard(days=7)
        by_type      = stats_7.get("by_type") or {}
        by_chat      = stats_7.get("by_chat_type") or {}
        by_day       = stats_7.get("by_day") or {}

        now_dt = datetime.now()
        today  = now_dt.strftime("%Y-%m-%d")
        week_ago = (now_dt - timedelta(days=7)).strftime("%Y-%m-%d")

        with _get_conn() as conn:
            new_today = conn.execute(
                "SELECT COUNT(*) FROM bot_users WHERE DATE(first_seen) = ?", (today,)
            ).fetchone()[0]
            new_7d = conn.execute(
                "SELECT COUNT(*) FROM bot_users WHERE DATE(first_seen) >= ?", (week_ago,)
            ).fetchone()[0]
            active_today = conn.execute(
                "SELECT COUNT(*) FROM bot_users WHERE DATE(last_seen) = ?", (today,)
            ).fetchone()[0]
            active_7d = conn.execute(
                "SELECT COUNT(*) FROM bot_users WHERE DATE(last_seen) >= ?", (week_ago,)
            ).fetchone()[0]
            events_today = conn.execute(
                "SELECT COUNT(*) FROM bot_events WHERE DATE(created_at) = ?", (today,)
            ).fetchone()[0]

        # ── Системные метрики ─────────────────────────────────────────
        proc   = psutil.Process(_os.getpid())
        mem_mb = proc.memory_info().rss / 1024 / 1024
        uptime_sec = time.monotonic() - _BOT_START_TIME
        uptime_h   = int(uptime_sec // 3600)
        uptime_m   = int((uptime_sec % 3600) // 60)

        # ── Иконки типов событий ──────────────────────────────────────
        _TYPE_ICON = {
            "deck_code": "🃏",
            "findwith":  "🔍",
            "card":      "🖼",
            "error":     "❗",
            "meta":      "📊",
            "compare":   "⚖️",
            "profile":   "👤",
        }

        # ── Мини-график по дням (последние 7) ─────────────────────────
        sorted_days = sorted(by_day.keys())[-7:]
        day_totals  = {d: sum(by_day[d].values()) for d in sorted_days}
        max_val     = max(day_totals.values(), default=1)
        BAR_CHARS   = "▁▂▃▄▅▆▇█"

        def _bar(val: int) -> str:
            idx = min(int(val / max_val * (len(BAR_CHARS) - 1)), len(BAR_CHARS) - 1)
            return BAR_CHARS[idx]

        chart_line = "  "
        for d in sorted_days:
            chart_line += _bar(day_totals.get(d, 0))
        # подписи крайних дат
        lbl_left  = sorted_days[0][5:]  if sorted_days else ""
        lbl_right = sorted_days[-1][5:] if sorted_days else ""

        # ── Сборка сообщения ──────────────────────────────────────────
        priv  = by_chat.get("private", 0)
        group = by_chat.get("supergroup", 0) + by_chat.get("group", 0)
        events_7d = stats_7.get("total_events", 0)

        lines = [
            "┌─────────────────────────────┐",
            "│  <b>📊 СТАТИСТИКА DECKVIEW</b>      │",
            "└─────────────────────────────┘",
            "",
            "👥 <b>АУДИТОРИЯ</b>",
            f"  Всего пользователей  <b>{users_total:,}</b>".replace(",", " "),
            f"  Новых сегодня        <b>+{new_today}</b>",
            f"  Новых за 7 дней      <b>+{new_7d}</b>",
            f"  Активных сегодня     <b>{active_today}</b>",
            f"  Активных за 7 дней   <b>{active_7d}</b>",
            "",
            "📡 <b>АКТИВНОСТЬ</b>",
            f"  Всего событий        <b>{events_total:,}</b>".replace(",", " "),
            f"  За сегодня           <b>{events_today}</b>",
            f"  За 7 дней            <b>{events_7d}</b>",
            f"  Личные чаты          <b>{priv}</b>",
            f"  Группы               <b>{group}</b>",
            "",
            "🎯 <b>ТОП КОМАНД (7 дней)</b>",
        ]

        for etype, cnt in sorted(by_type.items(), key=lambda x: -x[1]):
            icon  = _TYPE_ICON.get(etype, "•")
            label = etype.replace("_", " ").capitalize()
            bar   = "█" * min(cnt // max(max(by_type.values(), default=1) // 8, 1), 8)
            lines.append(f"  {icon} <b>{label:<18}</b> {cnt:>4}  <code>{bar}</code>")

        if not by_type:
            lines.append("  — нет данных")

        lines += [
            "",
            "📅 <b>ТРЕНД (7 дней)</b>",
            f"  <code>{chart_line}  {lbl_left}…{lbl_right}</code>",
        ]
        for d in sorted_days:
            cnt = day_totals.get(d, 0)
            bar = "█" * min(cnt // max(max_val // 10, 1), 12)
            suffix = " ◀ сегодня" if d == today else ""
            lines.append(f"  <code>{d[5:]}  {bar:<12} {cnt:>4}</code>{suffix}")

        lines += [
            "",
            "⚙️ <b>СЕРВЕР</b>",
            f"  Uptime    <b>{uptime_h}ч {uptime_m}м</b>",
            f"  RAM       <b>{mem_mb:.0f} МБ</b>",
            "",
            "<i>📣 Рассылка: /broadcast &lt;текст&gt;</i>",
        ]

        await message.answer("\n".join(lines))
    except Exception as e:
        await message.answer(f"Ошибка статистики: {html.escape(str(e)[:500])}")


@router.message(Command('broadcast'))
async def cmd_broadcast(message: types.Message):
    """Рассылка сообщения всем, кто хотя бы раз открывал бота (/start в личке). Только для админов."""
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("⛔ Команда доступна только администраторам.")
        return
    text = (message.text or "").strip()
    parts = text.split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        await message.answer(
            "Использование: /broadcast &lt;текст сообщения&gt;\n"
            "Сообщение будет отправлено всем пользователям, которые нажимали /start в личке."
        )
        return
    broadcast_text = parts[1].strip()
    user_ids = get_all_bot_user_ids()
    if not user_ids:
        await message.answer("Нет пользователей для рассылки (список пуст).")
        return
    status = await message.answer(f"Рассылка по {len(user_ids)} пользователям...")
    sent, failed = 0, 0
    for uid in user_ids:
        try:
            await bot.send_message(uid, broadcast_text)
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)
    try:
        await status.edit_text(f"Готово. Отправлено: {sent}, не доставлено (блок/удаление): {failed}.")
    except Exception:
        pass


@router.message(Command('publish'))
async def cmd_publish(message: types.Message):
    """Publish deck: /publish — взять колоду с HSGuru и опубликовать; /publish AAE... — опубликовать указанный код. Только для админов."""
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Команда доступна только администраторам.")
        return

    text = (message.text or "").strip()
    parts = text.split(maxsplit=1)
    deck_code = None
    deck_name = None
    from_hsguru = False
    if len(parts) > 1:
        rest = parts[1].strip()
        for word in rest.split():
            if word.startswith("AA") and len(word) > 10:
                deck_code = word
                before = rest.find(word)
                if before > 0:
                    deck_name = _normalize_pasted_deck_name(rest[:before]) or None
                break
    if not deck_code and message.reply_to_message and message.reply_to_message.text:
        deck_code = find_deck_code(message.reply_to_message.text)
        if deck_code:
            reply_text = message.reply_to_message.text
            idx = reply_text.find(deck_code)
            if idx > 0:
                deck_name = _normalize_pasted_deck_name(reply_text[:idx]) or None

    if not deck_code:
        # Режим: парсим одну колоду с HSGuru и публикуем
        status_msg = await message.answer("Загружаю HSGuru, ищу новую колоду...")
        try:
            payload = await asyncio.get_running_loop().run_in_executor(None, get_one_new_deck)
        except Exception as e:
            await status_msg.edit_text(f"Ошибка парсинга HSGuru: {e}")
            return
        if not payload:
            await status_msg.edit_text(
                "Нет подходящих колод: все уже опубликованы, с малым числом игр (<20) или дубликаты."
            )
            return
        # Убираем служебные поля перед publish_deck
        deck_code = payload["deck_code"]
        deck_name = payload.get("deck_name", "Deck")
        _norm = payload.pop("_normalized_format", None)
        _deck = payload.pop("_deck", None)
        await status_msg.edit_text(
            f"Найдена колода: {deck_name}\nСтример: {payload.get('streamer')}, игр: {payload.get('wins', 0)}-{payload.get('losses', 0)}\nПубликую..."
        )
        from_hsguru = True
    else:
        status_msg = await message.answer("Публикую колоду...")
        payload = {
            "deck_code": deck_code,
            "deck_name": deck_name or "Deck",
            "streamer": "Неизвестный",
            "wins": 0,
            "losses": 0,
        }

    try:
        result = await publish_deck(
            payload,
            to_telegram=bool(CHANNEL_ID),
            to_wordpress=True,
        )
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: {e}")
        return
    if not result["image_generated"]:
        await status_msg.edit_text(f"Не удалось сгенерировать изображение: {result.get('error', 'Unknown')}")
        return
    if from_hsguru and payload.get("deck_code") and result.get("wordpress_posted"):
        mark_deck_published({**payload, "_normalized_format": _norm or "Стандарт"})
    elif from_hsguru:
        print("[HSGuru] WordPress publish failed, deck remains unmarked for retry")
    lines = ["Готово."]
    if result.get("telegram"):
        lines.append("Опубликовано в Telegram канал.")
    elif CHANNEL_ID:
        lines.append("В Telegram канал не опубликовано (ошибка или CHANNEL_ID не настроен).")
    if result.get("wordpress"):
        lines.append("Опубликовано в WordPress.")
    else:
        lines.append("В WordPress не опубликовано (ошибка или WP не настроен).")
    await status_msg.edit_text("\n".join(lines))
    _log_bot_event("publish", getattr(message.chat, "type", None), {"source": "hsguru" if from_hsguru else "manual"})


@router.message(Command('wp_test'))
async def cmd_wp_test(message: types.Message):
    """Проверка публикации колоды в WordPress: генерирует картинку и создаёт пост. Только для админов. Использование: /wp_test AAE..."""
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("⛔ Команда доступна только администраторам.")
        return
    text = (message.text or "").strip()
    deck_code = find_deck_code(text.split(maxsplit=1)[-1] if len(text.split()) > 1 else text)
    if not deck_code:
        await message.answer("Укажите код колоды: /wp_test AAE...")
        return
    status_msg = await message.answer("Проверяю публикацию в WordPress...")
    payload = {"deck_code": deck_code, "deck_name": "Тест WP", "streamer": "Test", "wins": 0, "losses": 0}
    try:
        result = await publish_deck(payload, to_telegram=False, to_wordpress=True)
    except Exception as e:
        await status_msg.edit_text(f"Ошибка: {e}")
        return
    if not result["image_generated"]:
        await status_msg.edit_text(f"Не удалось сгенерировать изображение: {result.get('error', 'Unknown')}")
        return
    if result.get("wordpress"):
        await status_msg.edit_text("✅ Тест WordPress успешен: пост создан.")
    else:
        await status_msg.edit_text("❌ Публикация в WordPress не удалась. Проверьте WP_BASE_URL, WP_USER, WP_APP_PASSWORD и что сайт доступен.")


async def _resolve_discussion_chat_id(channel_chat_id: int) -> int | None:
    """ID группы обсуждения канала для комментариев (Telegram: linked_chat_id). Сначала из конфига, иначе getChat."""
    if DISCUSSION_GROUP_ID is not None:
        return DISCUSSION_GROUP_ID
    try:
        chat = await bot.get_chat(channel_chat_id)
        return getattr(chat, "linked_chat_id", None)
    except Exception:
        return None


def _not_command(message: types.Message) -> bool:
    """Фильтр: сообщение не является командой (не начинается с /), чтобы команды вроде /stat не перехватывались."""
    t = (message.text or "").strip()
    return not t.startswith("/")


@router.channel_post(F.text)
@router.message(F.text, _not_command)
async def find_code_in_message(event: types.Message):
    text = event.text
    # Пост в канале: отвечаем только в комментариях (группа обсуждения), не в самом канале — по документации Telegram
    is_channel_post = getattr(event.chat, "type", None) == "channel"
    discussion_chat_id: int | None = None
    thread_id: int | None = None
    if is_channel_post:
        discussion_chat_id = await _resolve_discussion_chat_id(event.chat.id)
        if discussion_chat_id is None:
            return  # Не отвечаем в канале без группы обсуждения, чтобы не ломать комментарии
        thread_id = event.message_id  # Для комментариев к постам thread_id = message_id поста (документация Telegram)

    async def _send_status(text: str):
        if discussion_chat_id is not None and thread_id is not None:
            return await bot.send_message(
                discussion_chat_id,
                text,
                message_thread_id=thread_id,
                reply_to_message_id=thread_id,
                allow_sending_without_reply=True,
                parse_mode="HTML",
            )
        return await event.reply(text)

    async def _send_error(text: str):
        if discussion_chat_id is not None and thread_id is not None:
            await bot.send_message(
                discussion_chat_id,
                text,
                message_thread_id=thread_id,
                reply_to_message_id=thread_id,
                allow_sending_without_reply=True,
                parse_mode="HTML",
            )
        else:
            await event.reply(text)

    async def _send_photo(photo, caption: str, reply_markup):
        if discussion_chat_id is not None and thread_id is not None:
            await bot.send_photo(
                discussion_chat_id,
                photo=photo,
                caption=caption,
                reply_markup=reply_markup,
                message_thread_id=thread_id,
                reply_to_message_id=thread_id,
                allow_sending_without_reply=True,
                parse_mode="HTML",
            )
        else:
            await event.reply_photo(photo, caption=caption, reply_markup=reply_markup)

    # Ищем все слова, похожие на коды колод (AA…)
    words = text.split()
    found_code = False
    for i, raw_word in enumerate(words):
        word = deck_code_token(raw_word)
        if word:
            found_code = True
            code_index = text.find(word)
            raw_before = text[:code_index].strip() if code_index > 0 else ""
            deck_name = _normalize_pasted_deck_name(raw_before)

            processing_msg = await _send_status(
                tr(
                    "✨ <b>Собираю колоду</b>\nПодготавливаю данные и картинку…",
                    "✨ <b>Drawing the deck</b>\nPreparing the cards and the picture…",
                )
            )
            sender = event.from_user
            theme = theme_for_context(sender.id if sender else None, event.chat.id)
            try:
                target_chat_id = discussion_chat_id if discussion_chat_id is not None else event.chat.id
                target_thread_id = thread_id if thread_id is not None else getattr(event, "message_thread_id", None)
                queued_job_id = enqueue_deck_render(
                    {
                        "deck_code": word,
                        "deck_name": deck_name,
                        "chat_id": target_chat_id,
                        "chat_type": getattr(event.chat, "type", None),
                        "message_thread_id": target_thread_id,
                        "reply_to_message_id": (
                            thread_id if discussion_chat_id is not None else event.message_id
                        ),
                        "status_chat_id": getattr(getattr(processing_msg, "chat", None), "id", target_chat_id),
                        "status_message_id": getattr(processing_msg, "message_id", None),
                        "source": "channel_comment" if is_channel_post else "chat",
                        **job_payload(theme),
                        "user": {
                            "id": sender.id,
                            "username": sender.username,
                            "first_name": sender.first_name,
                        }
                        if sender
                        else None,
                    }
                )
            except Exception as e:
                print(f"[Deckview queue] enqueue wrapper failed: {e}")
                queued_job_id = None
            if queued_job_id:
                _log_bot_event(
                    "deck_code_queued",
                    getattr(event.chat, "type", None),
                    {"source": "channel_comment" if is_channel_post else "chat", "job_id": queued_job_id},
                )
                return

            download_key, tmp_path = _new_temporary_picture()
            try:
                rendered = await _render_deck(word, deck_name, theme, tmp_path)
            except Exception as e:
                try:
                    await processing_msg.delete()
                except Exception:
                    pass
                await _send_error(friendly_deck_error(e))
                _log_bot_event("error", getattr(event.chat, "type", None), {"context": "deck_code", "error": str(e)[:300]})
                return

            if rendered is None:
                try:
                    await processing_msg.delete()
                except Exception:
                    pass
                await _send_error(unreadable_deck_code())
                _log_bot_event("error", getattr(event.chat, "type", None), {"context": "deck_code", "error": "image None"})
                return

            caption = await _deck_photo_caption(word, rendered)
            gen_id = _remember_generated_deck(word, deck_name, rendered, sender)
            reply_markup = build_deck_action_keyboard(
                word,
                build_download_reference(
                    rendered["cache_entry"], fallback_reference=download_key
                ),
                gen_id,
                theme["button_layout"],
            )

            try:
                await processing_msg.delete()
            except Exception:
                pass
            await _send_photo(FSInputFile(tmp_path), caption=caption, reply_markup=reply_markup)
            _log_bot_event(
                "deck_code",
                getattr(event.chat, "type", None),
                {"source": "channel_comment" if is_channel_post else "chat"},
            )

    # В группах молчим, а в личке объясняем, что прислать.
    if not found_code and getattr(event.chat, "type", None) == "private":
        await event.answer(_no_deck_code_hint())


def _file_unavailable() -> str:
    return tr(
        "Не удалось получить файл. Пришлите код колоды ещё раз.",
        "The file could not be received. Please send the deck code again.",
    )


@router.callback_query(F.data.startswith("open_pack:"))
async def cb_download_as_file(callback: types.CallbackQuery):
    """По нажатию «Скачать как файл» отправляем изображение документом."""
    key = callback.data.removeprefix("open_pack:")
    # Both legacy random keys and persistent base64url cache references are
    # path-safe and fit inside Telegram's 64-byte callback_data limit.
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,43}", key or ""):
        await callback.answer(_outdated_button(), show_alert=True)
        return
    await callback.answer()
    path = await asyncio.to_thread(resolve_cached_download, key)
    if path is None:
        legacy_path = os.path.join(_TMP_DIR, f"_tmp_dl_{key}.jpg")
        path = legacy_path if os.path.exists(legacy_path) else None
    try:
        if path is not None:
            await callback.message.answer_document(
                FSInputFile(path, filename="deck.jpg"),
                caption=tr("Изображение колоды", "Deck image"),
            )
            return

        # Compatibility for buttons already sent before persistent references:
        # Telegram retains the displayed photo even after our 2-hour temp file
        # is cleaned. Download that largest variant and return it as a document.
        photos = getattr(callback.message, "photo", None) or []
        largest_photo = photos[-1] if photos else None
        file_id = getattr(largest_photo, "file_id", None)
        if not file_id:
            await callback.message.answer(_file_unavailable())
            return
        telegram_file = await bot.get_file(file_id)
        buffer = BytesIO()
        await bot.download(telegram_file, destination=buffer)
        payload = buffer.getvalue()
        if not payload:
            raise ValueError("Telegram вернул пустой файл")
        await callback.message.answer_document(
            BufferedInputFile(payload, filename="deck.jpg"),
            caption=tr("Изображение колоды", "Deck image"),
        )
    except Exception as e:
        _log_failure("deck download failed", e)
        await callback.message.answer(_file_unavailable())


async def _edit_profile_message(
    callback: types.CallbackQuery,
    *,
    notice: str | None = None,
) -> None:
    user_id = callback.from_user.id
    # Everybody in a group sees the message, so it never names the account.
    private = callback.message.chat.type == "private"
    decks = get_saved_decks_for_user(user_id, limit=20)
    identity = get_manacost_identity(user_id) if private else None
    text, buttons = _build_profile_display(decks, identity, show_manacost=private)
    if notice:
        text = f"{html.escape(notice)}\n\n{text}"
    await callback.message.edit_text(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


def _manacost_auth_keyboard(flow: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=tr("🌐 Открыть Manacost", "🌐 Open Manacost"),
                    url=str(flow["verification_uri_complete"]),
                )
            ],
            [
                InlineKeyboardButton(
                    text=tr("📋 Скопировать код", "📋 Copy the code"),
                    copy_text=CopyTextButton(text=str(flow["user_code"])),
                ),
                InlineKeyboardButton(
                    text=tr("✅ Проверить вход", "✅ Check sign-in"),
                    callback_data="profile_manacost_check",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=tr("← Отмена", "← Cancel"),
                    callback_data="profile_manacost_cancel",
                )
            ],
        ]
    )


@router.callback_query(F.data == "profile_manacost_login")
async def cb_profile_manacost_login(callback: types.CallbackQuery):
    if callback.message.chat.type != "private":
        await callback.answer(
            tr(
                "Авторизация доступна только в личном чате с ботом.",
                "Sign-in works only in a private chat with the bot.",
            ),
            show_alert=True,
        )
        return
    try:
        flow = await asyncio.to_thread(manacost_start_device_authorization)
    except Exception as exc:
        # The message may hold a response of the identity service: type only.
        print(f"[Deckview] Manacost ID start failed: {type(exc).__name__}")
        await callback.answer(
            tr(
                "Не удалось открыть вход Manacost ID. Попробуйте позже.",
                "Manacost ID sign-in could not be opened. Try again later.",
            ),
            show_alert=True,
        )
        return
    now = time.monotonic()
    flow["expires_at"] = now + int(flow["expires_in"])
    flow["next_check_at"] = now
    _MANACOST_AUTH_PENDING[callback.from_user.id] = flow
    await callback.message.edit_text(
        tr(
            "🔐 <b>Вход через Manacost ID</b>\n\n"
            "1. Откройте официальный сайт кнопкой ниже.\n"
            "2. Войдите в Manacost и подтвердите подключение.\n"
            "3. Вернитесь сюда и нажмите «Проверить вход».\n\n"
            f"Одноразовый код: <code>{html.escape(str(flow['user_code']))}</code>\n"
            "Код действует 10 минут. Пароль вводится только на сайте Manacost.",
            "🔐 <b>Manacost ID sign-in</b>\n\n"
            "1. Open the official site with the button below.\n"
            "2. Sign in to Manacost and confirm the connection.\n"
            "3. Come back here and tap “Check sign-in”.\n\n"
            f"One-time code: <code>{html.escape(str(flow['user_code']))}</code>\n"
            "It works for 10 minutes. Enter the password only on the Manacost site.",
        ),
        reply_markup=_manacost_auth_keyboard(flow),
    )
    await callback.answer()


def _sign_in_failed() -> str:
    return tr(
        "Не удалось завершить вход. Попробуйте ещё раз.",
        "The sign-in could not be finished. Please try again.",
    )


@router.callback_query(F.data == "profile_manacost_check")
async def cb_profile_manacost_check(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    flow = _MANACOST_AUTH_PENDING.get(user_id)
    if not flow or time.monotonic() >= float(flow.get("expires_at") or 0):
        _MANACOST_AUTH_PENDING.pop(user_id, None)
        await callback.answer(
            tr("Код истёк. Начните вход заново.", "The code has expired. Start again."),
            show_alert=True,
        )
        await _edit_profile_message(callback)
        return
    now = time.monotonic()
    next_check_at = float(flow.get("next_check_at") or 0)
    if now < next_check_at:
        wait_seconds = max(1, int(next_check_at - now + 0.999))
        await callback.answer(
            tr(
                f"Подождите {wait_seconds} сек. перед следующей проверкой.",
                f"Wait {wait_seconds} s before the next check.",
            ),
            show_alert=True,
        )
        return
    flow["next_check_at"] = now + int(flow.get("interval") or 5)

    tokens = None
    try:
        tokens = await asyncio.to_thread(
            manacost_exchange_device_code,
            str(flow["device_code"]),
        )
        profile = await asyncio.to_thread(
            manacost_get_authorized_profile,
            str(tokens["access_token"]),
        )
        save_manacost_identity(user_id, profile)
    except AuthorizationPending:
        await callback.answer(
            tr(
                "Сайт ещё не подтвердил вход. Завершите авторизацию и попробуйте снова.",
                "The site has not confirmed the sign-in yet. Finish it and try again.",
            ),
            show_alert=True,
        )
        return
    except ValueError:
        _MANACOST_AUTH_PENDING.pop(user_id, None)
        await callback.answer(
            tr(
                "Этот Manacost ID уже привязан к другому пользователю Telegram.",
                "This Manacost ID is connected to another Telegram user.",
            ),
            show_alert=True,
        )
        return
    except (ManacostIdentityError, OSError) as exc:
        if isinstance(exc, ManacostIdentityError) and exc.code in {
            "access_denied",
            "expired_token",
            "invalid_grant",
        }:
            _MANACOST_AUTH_PENDING.pop(user_id, None)
        await callback.answer(tr(str(exc), _sign_in_failed()), show_alert=True)
        return
    except Exception as exc:
        print(
            "[Deckview] Manacost ID completion failed: "
            f"{type(exc).__name__}"
        )
        await callback.answer(
            _sign_in_failed(),
            show_alert=True,
        )
        return
    finally:
        if tokens and tokens.get("refresh_token"):
            await asyncio.to_thread(
                manacost_revoke_refresh_token,
                str(tokens["refresh_token"]),
            )

    _MANACOST_AUTH_PENDING.pop(user_id, None)
    await _edit_profile_message(
        callback,
        notice=tr("✅ Manacost ID подключён.", "✅ Manacost ID is connected."),
    )
    await callback.answer(tr("Manacost ID подключён.", "Manacost ID is connected."))


@router.callback_query(F.data == "profile_manacost_cancel")
async def cb_profile_manacost_cancel(callback: types.CallbackQuery):
    _MANACOST_AUTH_PENDING.pop(callback.from_user.id, None)
    await _edit_profile_message(callback)
    await callback.answer(tr("Отменено.", "Cancelled."))


@router.callback_query(F.data == "profile_manacost_unlink")
async def cb_profile_manacost_unlink(callback: types.CallbackQuery):
    await callback.message.edit_text(
        tr(
            "🔓 <b>Отвязать Manacost ID?</b>\n\n"
            "Сохранённые колоды останутся в профиле. Подключить аккаунт "
            "снова можно будет в любой момент.",
            "🔓 <b>Disconnect Manacost ID?</b>\n\n"
            "Saved decks stay in your profile. You can connect the account "
            "again at any time.",
        ),
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=tr("Да, отвязать", "Yes, disconnect"),
                        callback_data="profile_manacost_unlink_confirm",
                    ),
                    InlineKeyboardButton(
                        text=tr("Отмена", "Cancel"),
                        callback_data="profile_manacost_cancel",
                    ),
                ]
            ]
        ),
    )
    await callback.answer()


@router.callback_query(F.data == "profile_manacost_unlink_confirm")
async def cb_profile_manacost_unlink_confirm(callback: types.CallbackQuery):
    removed = remove_manacost_identity(callback.from_user.id)
    _MANACOST_AUTH_PENDING.pop(callback.from_user.id, None)
    await _edit_profile_message(
        callback,
        notice=(
            tr("Manacost ID отвязан.", "Manacost ID is disconnected.")
            if removed
            else tr(
                "Manacost ID уже был отвязан.", "Manacost ID was already disconnected."
            )
        ),
    )
    await callback.answer(tr("Готово.", "Done."))


def _deck_not_found() -> str:
    return tr("Этой колоды в профиле уже нет.", "This deck is no longer in the profile.")


@router.callback_query(F.data.startswith("profile_remove:"))
async def cb_profile_remove(callback: types.CallbackQuery):
    """Удалить колоду из профиля и обновить список."""
    raw = callback.data.removeprefix("profile_remove:").strip()
    if not raw or not raw.isdigit():
        await callback.answer(_outdated_button(), show_alert=True)
        return
    gen_id = int(raw)
    user_id = callback.from_user.id if callback.from_user else 0
    removed = remove_saved_deck(user_id, gen_id)
    if not removed:
        await callback.answer(_deck_not_found(), show_alert=True)
        return
    decks = get_saved_decks_for_user(user_id, limit=20)
    if not decks:
        await _edit_profile_message(callback)
        await callback.answer(
            tr("Колода удалена из профиля.", "The deck is removed from your profile.")
        )
        return
    identity = (
        get_manacost_identity(user_id)
        if callback.message.chat.type == "private"
        else None
    )
    text, buttons = _build_profile_display(
        decks,
        identity,
        show_manacost=callback.message.chat.type == "private",
    )
    try:
        await callback.message.edit_text(
            text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        )
    except Exception:
        pass
    await callback.answer(
        tr("Колода удалена из профиля.", "The deck is removed from your profile.")
    )


@router.callback_query(F.data.startswith("profile_deck:"))
async def cb_profile_deck(callback: types.CallbackQuery):
    """По нажатию на колоду из профиля — отправить её изображение."""
    raw = callback.data.removeprefix("profile_deck:").strip()
    if not raw or not raw.isdigit():
        await callback.answer(_outdated_button(), show_alert=True)
        return
    gen_id = int(raw)
    deck = get_deck_by_id(gen_id)
    if not deck:
        await callback.answer(_deck_not_found(), show_alert=True)
        return
    await callback.answer(tr("Собираю колоду…", "Drawing the deck…"))
    ok = await _send_deck_photo(
        callback.message.chat.id,
        deck,
        reply_to_message_id=callback.message.message_id,
        user_id=callback.from_user.id,
    )
    if not ok:
        await callback.message.answer(render_failed())


async def _publish_hsguru_payload(payload: dict, *, to_telegram: bool) -> bool:
    deck_code = payload["deck_code"]
    deck_name = payload.get("deck_name", "Deck")
    _norm = payload.pop("_normalized_format", None)
    payload.pop("_deck", None)
    print(f"[Periodic publish] Публикуем: {deck_name!r} ({deck_code[:20]}...)")
    result = await publish_deck(
        payload,
        to_telegram=to_telegram,
        to_wordpress=True,
    )
    tg_sent = result.get("telegram_sent", False)
    wp_posted = result.get("wordpress_posted", False)
    if result.get("image_generated"):
        if wp_posted:
            mark_deck_published({**payload, "deck_code": deck_code, "_normalized_format": _norm or "Стандарт"})
        else:
            print(f"[Periodic publish] WordPress не принял {deck_name!r}; колода не помечена seen и будет повторена")
        tg_ok = "✓" if tg_sent else "✗"
        wp_ok = "✓" if wp_posted else "✗"
        print(f"[Periodic publish] Готово: {deck_name!r} | TG:{tg_ok} WP:{wp_ok}")
        add_publish_log(
            deck_name=deck_name,
            deck_class=payload.get("deck_class"),
            deck_mode=_norm or payload.get("deck_mode"),
            deck_code=deck_code,
            telegram_sent=tg_sent,
            wordpress_posted=wp_posted,
        )
        return bool(wp_posted)

    err_msg = result.get("error") or "Изображение не создано"
    print(f"[Periodic publish] Изображение не создано для {deck_name!r}: {err_msg}")
    _BAD_DECK_ERRORS = (
        "invalid rune costs",
        "invalid hero",
        "unsupported string format or version",
    )
    if any(kw in err_msg.lower() for kw in _BAD_DECK_ERRORS):
        mark_deck_published({**payload, "deck_code": deck_code, "_normalized_format": _norm or "Стандарт"})
        print(f"[Periodic publish] Колода {deck_name!r} помечена как пропущенная (невалидный код)")
    add_publish_log(
        deck_name=deck_name,
        deck_class=payload.get("deck_class"),
        deck_mode=_norm or payload.get("deck_mode"),
        deck_code=deck_code,
        telegram_sent=False,
        wordpress_posted=False,
        error=err_msg,
    )
    return False


async def _periodic_publish_task():
    """Периодически публикует все новые HSGuru-колоды, подходящие под фильтр ленты."""
    if HSGURU_INTERVAL_SECONDS <= 0:
        return
    interval_sec = int(HSGURU_INTERVAL_SECONDS)
    loop = asyncio.get_running_loop()
    print(f"[Periodic publish] Запущен, интервал {interval_sec}с")
    while True:
        try:
            queued_cycle_id = enqueue_hsguru_cycle(to_telegram=bool(CHANNEL_ID))
            if queued_cycle_id:
                print(f"[Periodic publish] HSGuru cycle queued: {queued_cycle_id}")
            else:
                print("[Periodic publish] Получаем новые колоды с HSGuru...")
                payloads = await loop.run_in_executor(None, get_new_decks)
                if not payloads:
                    print("[Periodic publish] Нет новых колод, пропускаем")
                else:
                    print(f"[Periodic publish] Под фильтр подошло новых колод: {len(payloads)}")
                    for payload in payloads:
                        queued_job_id = enqueue_hsguru_publish(payload, to_telegram=bool(CHANNEL_ID))
                        if queued_job_id:
                            print(f"[Periodic publish] HSGuru publish queued: {queued_job_id}")
                        else:
                            await _publish_hsguru_payload(payload, to_telegram=bool(CHANNEL_ID))
        except Exception as e:
            print(f"[Periodic publish] Ошибка: {e}\n{traceback.format_exc()}")
            try:
                add_publish_log(
                    deck_name=None, deck_class=None, deck_mode=None, deck_code=None,
                    telegram_sent=False, wordpress_posted=False,
                    error=str(e)[:500],
                )
            except Exception:
                pass
        await asyncio.sleep(interval_sec)


_RUNTIME_STARTED = False
_ROUTER_INCLUDED = False


def _include_router_once() -> None:
    global _ROUTER_INCLUDED
    if _ROUTER_INCLUDED:
        return
    # The language comes first: every other answer, refusals included, uses it.
    language = LanguageMiddleware()
    flood_protection = TelegramFloodProtectionMiddleware()
    for observer in (dp.message, dp.channel_post, dp.callback_query):
        observer.outer_middleware(language)
        observer.outer_middleware(flood_protection)
    dp.message.outer_middleware(ManagedChatCommandMiddleware())
    # Migrated feature routers go first so legacy catch-all message handlers
    # cannot consume their commands.  New features must be registered in the
    # package composition root instead of growing this module.
    dp.include_router(
        create_modular_router(is_admin=is_admin, started_at=_BOT_START_TIME)
    )
    dp.include_router(router)
    _ROUTER_INCLUDED = True


async def _start_runtime_tasks() -> None:
    global _RUNTIME_STARTED
    if _RUNTIME_STARTED:
        return
    init_ratings_db()
    init_web_db()
    # Удаляем устаревшие tmp-файлы при старте (только старше TTL, свежие оставляем)
    n = _cleanup_tmp_files()
    if n:
        print(f"[Deckview] Startup: удалено {n} старых tmp-файлов")
    await _set_bot_commands()
    if HSGURU_INTERVAL_SECONDS > 0:
        asyncio.create_task(_periodic_publish_task())
    asyncio.create_task(_periodic_cleanup_task())
    asyncio.create_task(_prewarm_manacost_cache())
    _RUNTIME_STARTED = True


async def main():
    _include_router_once()
    await _start_runtime_tasks()
    try:
        await bot.delete_webhook(drop_pending_updates=False)
    except Exception as e:
        print(f"[Deckview] Не удалось удалить webhook перед polling: {e}")
    print("[Deckview] Starting in polling mode")
    await dp.start_polling(bot)


async def _set_webhook_after_startup() -> None:
    await asyncio.sleep(0.5)
    try:
        await bot.set_webhook(
            DECKVIEW_WEBHOOK_URL,
            secret_token=DECKVIEW_WEBHOOK_SECRET,
            drop_pending_updates=DECKVIEW_WEBHOOK_DROP_PENDING_UPDATES,
            # Telegram retains the previous subscription when this parameter
            # is omitted. Explicitly include membership updates so adding the
            # bot through "Мои чаты" always creates the managed-chat record.
            allowed_updates=dp.resolve_used_update_types(),
        )
        print(f"[Deckview] Webhook registered: {DECKVIEW_WEBHOOK_URL}")
    except Exception as e:
        print(f"[Deckview] Failed to register webhook {DECKVIEW_WEBHOOK_URL}: {e}")


async def _on_webhook_startup(app: web.Application) -> None:
    await _start_runtime_tasks()
    asyncio.create_task(_set_webhook_after_startup())
    print(f"[Deckview] Starting in webhook mode at {DECKVIEW_WEBHOOK_HOST}:{DECKVIEW_WEBHOOK_PORT}{DECKVIEW_WEBHOOK_PATH}")


async def _on_webhook_shutdown(app: web.Application) -> None:
    try:
        await bot.session.close()
    except Exception:
        pass


def run_webhook() -> None:
    _include_router_once()
    if not DECKVIEW_WEBHOOK_SECRET or len(DECKVIEW_WEBHOOK_SECRET) < 32:
        raise RuntimeError(
            "DECKVIEW_WEBHOOK_SECRET must be configured and contain at least 32 characters"
        )
    app = web.Application(client_max_size=DECKVIEW_WEBHOOK_MAX_BODY_BYTES)
    handler = SimpleRequestHandler(
        dispatcher=dp,
        bot=bot,
        secret_token=DECKVIEW_WEBHOOK_SECRET,
    )
    handler.register(app, path=DECKVIEW_WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    app.on_startup.append(_on_webhook_startup)
    app.on_shutdown.append(_on_webhook_shutdown)
    web.run_app(
        app,
        host=DECKVIEW_WEBHOOK_HOST,
        port=DECKVIEW_WEBHOOK_PORT,
        access_log=None,
    )


def run() -> None:
    """Run the packaged bot while preserving the historical project cwd."""

    os.chdir(PROJECT_ROOT)
    if DECKVIEW_UPDATE_MODE == "webhook":
        run_webhook()
    else:
        asyncio.run(main())


if __name__ == "__main__":
    run()
