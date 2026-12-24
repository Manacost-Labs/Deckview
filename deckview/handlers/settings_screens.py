"""What every settings screen says and which buttons it has.

A screen is data: the handlers decide how to put it into the chat. Look
screens keep the picture of the sample deck and change only its caption, so
walking through the settings does not make the message jump.
"""

from __future__ import annotations

import asyncio
import html
from dataclasses import dataclass

from aiogram.types import InlineKeyboardMarkup

from deckview.i18n import current_language, tr
from deckview.keyboards import settings as kb
from deckview.keyboards.deck_actions import deck_button_layout_label
from deckview.services import bot_settings, managed_groups
from deckview.services.bot_settings import LookSettings, Scope
from image_creator.background_preview import build_gradient_preview
from image_creator.font_preview import build_font_preview


@dataclass(slots=True)
class Screen:
    text: str
    keyboard: InlineKeyboardMarkup
    photo: bytes | None = None
    # Draw the sample deck with the current look as the photo.
    needs_preview: bool = False
    # Stay on the photo that is already shown, if there is one.
    keeps_photo: bool = False


class ScreenUnavailable(Exception):
    """The group is gone, so there is nothing to configure."""


_OPTION_TITLES = {
    "font": ("🔤 <b>Шрифт названия</b>", "🔤 <b>Title font</b>"),
    "size": ("↕️ <b>Размер названия</b>", "↕️ <b>Title size</b>"),
    "dust": ("💎 <b>Стоимость в пыли</b>", "💎 <b>Dust cost</b>"),
    "curve": ("📊 <b>Манакривая</b>", "📊 <b>Mana curve</b>"),
    "art": ("🛡 <b>Арт внизу картинки</b>", "🛡 <b>Bottom art</b>"),
}
_OPTION_HINTS = {
    "font": (
        "«Авто» одинаков в личном чате и в группах.",
        "“Auto” is the same in private chats and in groups.",
    ),
    "size": (
        "Длинное название само уменьшится, чтобы поместиться.",
        "A long title shrinks to fit.",
    ),
    "dust": (
        "Сколько пыли нужно, чтобы создать всю колоду.",
        "How much dust it takes to craft the whole deck.",
    ),
    "curve": (
        "Вместо графика можно поставить свою картинку.",
        "Your own picture can replace the chart.",
    ),
    "art": (
        "Персонаж класса или ваш логотип, лучше всего PNG без фона.",
        "The class hero or your logo, ideally a PNG without a background.",
    ),
}


def _look(scope: Scope) -> LookSettings:
    look = bot_settings.load_look(scope)
    if look is None:
        raise ScreenUnavailable
    return look


def _group(chat_id: int) -> dict:
    chat = managed_groups.group(chat_id)
    if chat is None:
        raise ScreenUnavailable
    return chat


def _group_title(chat_id: int) -> str:
    return html.escape(str(_group(chat_id).get("title") or chat_id))


def _line(label: str, value: str) -> str:
    return f"{label}: <b>{html.escape(value)}</b>"


def _inherit_note(scope: Scope) -> str:
    """Say whose settings "same as mine" means to any other administrator."""
    if managed_groups.configured_by(scope.chat_id, scope.user_id):
        return ""
    return "\n\n" + tr(
        "«Как у меня» здесь повторяет настройки того, кто подключил группу.",
        "“Same as mine” here follows the person who connected the group.",
    )


def home(user_id: int) -> Screen:
    scope = Scope(user_id)
    look = _look(scope)
    groups = managed_groups.groups_of(user_id)
    language = bot_settings.language_choice(scope)
    return Screen(
        "\n".join(
            (
                tr("⚙️ <b>Настройки</b>", "⚙️ <b>Settings</b>"),
                "",
                _line(
                    tr("Картинка", "Image"),
                    kb.choice_label("style", look.choices["style"]),
                ),
                _line(tr("Язык", "Language"), kb.language_label(language)),
                _line(tr("Группы", "Groups"), str(len(groups))),
            )
        ),
        kb.home_keyboard(language, len(groups)),
    )


def language(scope: Scope) -> Screen:
    if scope.is_chat:
        return Screen(
            tr(
                f"🌐 <b>Язык в группе</b>\n{_group_title(scope.chat_id)}\n\n"
                "Относится к текстам бота и к картинкам карт.",
                f"🌐 <b>Group language</b>\n{_group_title(scope.chat_id)}\n\n"
                "Applies to the bot texts and to the card pictures.",
            )
            + _inherit_note(scope),
            kb.chat_language_keyboard(
                scope.chat_id, bot_settings.language_choice(scope)
            ),
        )
    return Screen(
        tr(
            "🌐 <b>Язык</b>\n\n"
            "Язык бота и язык карт на картинках колод можно выбрать отдельно.",
            "🌐 <b>Language</b>\n\n"
            "The bot and the cards on deck images can use different languages.",
        ),
        kb.language_keyboard(
            bot_settings.language_choice(scope),
            bot_settings.card_language_choice(scope.user_id),
        ),
    )


def design(scope: Scope) -> Screen:
    look = _look(scope)
    title = tr("🎨 <b>Вид картинки колоды</b>", "🎨 <b>Deck image look</b>")
    if scope.is_chat:
        title += f"\n{_group_title(scope.chat_id)}"

    def value(option: str) -> str:
        return kb.choice_label(option, look.choices[option])

    return Screen(
        "\n".join(
            (
                title,
                "",
                _line(tr("Стиль", "Style"), value("style")),
                _line(tr("Шрифт", "Font"), value("font")),
                _line(tr("Размер названия", "Title size"), value("size")),
                _line(tr("Пыль", "Dust"), value("dust")),
                _line(tr("Манакривая", "Mana curve"), value("curve")),
                _line(tr("Арт внизу", "Bottom art"), value("art")),
            )
        )
        + (_inherit_note(scope) if scope.is_chat else ""),
        kb.design_keyboard(look.choices["style"], scope.chat_id),
        needs_preview=True,
    )


def option(scope: Scope, name: str) -> Screen:
    look = _look(scope)
    active = look.choices[name]
    return Screen(
        f"{tr(*_OPTION_TITLES[name])}\n\n{tr(*_OPTION_HINTS[name])}",
        kb.option_keyboard(name, look.available(name), active, scope.chat_id),
        keeps_photo=True,
    )


async def fonts(scope: Scope) -> Screen:
    """The font list opens with a sheet that shows every font."""
    screen = option(scope, "font")
    screen.photo = await asyncio.to_thread(
        build_font_preview, _look(scope).choices["font"], current_language()
    )
    return screen


def background(scope: Scope) -> Screen:
    look = _look(scope)
    kind = look.background_kind if look.has_background else None
    hint = {
        "image": tr("Сейчас: ваша картинка.", "Now: your picture."),
        "gradient": tr("Сейчас: градиент.", "Now: a gradient."),
        None: tr(
            "Загрузите картинку или выберите градиент.",
            "Upload a picture or pick a gradient.",
        ),
    }[kind]
    return Screen(
        f"{tr('🖼 <b>Свой фон</b>', '🖼 <b>Own background</b>')}\n\n{hint}",
        kb.background_keyboard(kind, look.blur, scope.chat_id),
        needs_preview=True,
    )


def blur(scope: Scope) -> Screen:
    return Screen(
        tr(
            "🫧 <b>Размытие фона</b>\n\nКарты и подписи остаются резкими.",
            "🫧 <b>Background blur</b>\n\nCards and captions stay sharp.",
        ),
        kb.blur_keyboard(_look(scope).blur, scope.chat_id),
        keeps_photo=True,
    )


def _active_gradient(scope: Scope) -> str | None:
    look = _look(scope)
    return look.background_value if look.background_kind == "gradient" else None


def gradient_choice(scope: Scope) -> Screen:
    return Screen(
        tr(
            "🌈 <b>Градиенты</b>\n\n"
            "Выберите готовый или пришлите два своих цвета: "
            "<code>#1E163D #A15BB4</code>",
            "🌈 <b>Gradients</b>\n\n"
            "Pick a ready one or send two colors of your own: "
            "<code>#1E163D #A15BB4</code>",
        ),
        kb.gradients_keyboard(_active_gradient(scope), scope.chat_id),
        keeps_photo=True,
    )


async def gradients(scope: Scope) -> Screen:
    """The gradient list opens with a sheet that shows every preset."""
    screen = gradient_choice(scope)
    screen.photo = await asyncio.to_thread(
        build_gradient_preview, _active_gradient(scope), current_language()
    )
    return screen


def designs(scope: Scope, *, deleting: int | None = None) -> Screen:
    saved = bot_settings.saved_designs(scope.user_id)
    if not saved:
        text = tr(
            "Здесь пока пусто. Сохраните текущий вид под своим названием, "
            "чтобы возвращаться к нему одним нажатием.",
            "Nothing here yet. Save the current look under a name to get "
            "back to it in one tap.",
        )
    else:
        text = tr(
            "Нажмите на название, чтобы применить дизайн.",
            "Tap a name to apply the design.",
        )
    return Screen(
        f"{tr('📚 <b>Мои дизайны</b>', '📚 <b>My designs</b>')}\n\n{text}",
        kb.designs_keyboard(saved, scope.chat_id, deleting=deleting),
        keeps_photo=True,
    )


def design_name_prompt(scope: Scope) -> Screen:
    return Screen(
        tr(
            "💾 <b>Название дизайна</b>\n\n"
            "Пришлите его сообщением, до 32 символов. Дизайн с таким же "
            "названием обновится.",
            "💾 <b>Design name</b>\n\n"
            "Send it as a message, up to 32 characters. A design with the "
            "same name will be updated.",
        ),
        kb.cancel_keyboard("designs", scope.chat_id),
        keeps_photo=True,
    )


def upload_prompt(scope: Scope, target: str) -> Screen:
    what = {
        "background": tr(
            "🖼 <b>Картинка для фона</b>", "🖼 <b>Background picture</b>"
        ),
        "art": tr("🛡 <b>Логотип</b>", "🛡 <b>Logo</b>"),
        "curve": tr(
            "📊 <b>Картинка вместо манакривой</b>",
            "📊 <b>Picture instead of the mana curve</b>",
        ),
    }[target]
    return Screen(
        what
        + "\n\n"
        + tr(
            "Пришлите её фотографией или файлом: JPEG, PNG или WEBP до 20 МБ.",
            "Send it as a photo or a file: JPEG, PNG or WEBP up to 20 MB.",
        ),
        kb.cancel_keyboard(target, scope.chat_id),
        keeps_photo=True,
    )


def groups(user_id: int) -> Screen:
    connected = managed_groups.groups_of(user_id)
    hint = (
        tr(
            "У каждой группы свой вид картинок, язык, кнопки и команды.",
            "Every group has its own image look, language, buttons and commands.",
        )
        if connected
        else tr(
            "Добавьте бота в группу, и она появится здесь. Telegram попросит "
            "одно минимальное право администратора.",
            "Add the bot to a group and it will appear here. Telegram will "
            "ask for one minimal admin right.",
        )
    )
    return Screen(
        f"{tr('👥 <b>Мои группы</b>', '👥 <b>My groups</b>')}\n\n{hint}",
        kb.groups_keyboard(connected),
    )


def group(scope: Scope) -> Screen:
    chat = _group(scope.chat_id)
    look = _look(scope)
    language_code = bot_settings.language_choice(scope)
    lines = [
        f"💬 <b>{_group_title(scope.chat_id)}</b>",
        "",
        _line(
            tr("Картинка", "Image"), kb.choice_label("style", look.choices["style"])
        ),
        _line(tr("Язык", "Language"), kb.language_label(language_code)),
        _line(
            tr("Кнопки под колодой", "Deck buttons"),
            deck_button_layout_label(chat.get("deck_button_layout")),
        ),
    ]
    if disabled := chat.get("disabled_commands"):
        lines.append(_line(tr("Отключено команд", "Commands off"), str(len(disabled))))
    return Screen("\n".join(lines), kb.group_keyboard(scope.chat_id, language_code))


def deck_buttons(chat_id: int) -> Screen:
    return Screen(
        tr(
            "🔘 <b>Кнопки под колодой</b>\n\nДействует на новые колоды в группе.",
            "🔘 <b>Deck buttons</b>\n\nApplies to new decks in the group.",
        ),
        kb.deck_buttons_keyboard(chat_id, _group(chat_id).get("deck_button_layout")),
    )


def commands(chat_id: int) -> Screen:
    return Screen(
        tr(
            "🧩 <b>Команды в группе</b>\n\nНажмите, чтобы включить или выключить.",
            "🧩 <b>Group commands</b>\n\nTap to turn a command on or off.",
        ),
        kb.commands_keyboard(chat_id, _group(chat_id).get("disabled_commands") or ()),
    )


async def build(scope: Scope, name: str, *, changed: bool = False) -> Screen:
    """The screen called ``name``; ``KeyError`` when there is no such screen.

    After a change the sample deck is drawn again, so the result of a tap is
    seen without leaving the list of values.
    """
    if scope.is_chat:
        special = {
            "group": lambda: group(scope),
            "buttons": lambda: deck_buttons(scope.chat_id),
            "commands": lambda: commands(scope.chat_id),
        }
    else:
        special = {
            "home": lambda: home(scope.user_id),
            "groups": lambda: groups(scope.user_id),
        }
    if name == "font" and not changed:
        return await fonts(scope)
    if name == "gradients" and not changed:
        return await gradients(scope)
    if name in _OPTION_TITLES:
        screen = option(scope, name)
    else:
        screen = {
            "language": lambda: language(scope),
            "design": lambda: design(scope),
            "background": lambda: background(scope),
            "blur": lambda: blur(scope),
            "gradients": lambda: gradient_choice(scope),
            "designs": lambda: designs(scope),
            **special,
        }[name]()
    if changed and screen.keeps_photo:
        screen.needs_preview = True
    return screen
