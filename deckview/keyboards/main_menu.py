"""The reply keyboard and the command menu of a private chat."""

from __future__ import annotations

from aiogram.types import BotCommand, KeyboardButton, ReplyKeyboardMarkup

from deckview.i18n import tr

_LABELS = {
    "profile": ("👤 Профиль", "👤 Profile"),
    "settings": ("⚙️ Настройки", "⚙️ Settings"),
    "meta": ("🏆 Мета", "🏆 Meta"),
    "arena": ("🏟️ Арена", "🏟️ Arena"),
    "battlegrounds": ("🎮 Поля сражений", "🎮 Battlegrounds"),
    "help": ("❓ Помощь", "❓ Help"),
}
# A keyboard stays on the phone until the bot sends a new one, so buttons of
# previous releases must keep working.
_PREVIOUS_LABELS = {
    "profile": ("Мой профиль",),
    "meta": ("🏆 Посмотреть мету",),
    "help": ("О боте",),
}
_ROWS = (("profile", "settings"), ("meta", "arena"), ("battlegrounds", "help"))


def menu_labels(section: str) -> frozenset[str]:
    """Every text a button of this section has or had, in both languages."""
    return frozenset((*_LABELS[section], *_PREVIOUS_LABELS.get(section, ())))


_ALL_LABELS = frozenset().union(*(menu_labels(section) for section in _LABELS))


def is_menu_label(text: str | None) -> bool:
    return (text or "").strip() in _ALL_LABELS


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=tr(*_LABELS[section])) for section in row]
            for row in _ROWS
        ],
        resize_keyboard=True,
        input_field_placeholder=tr(
            "Код колоды или кнопка меню", "Deck code or a menu button"
        ),
    )


def bot_commands(*, admin: bool = False) -> list[BotCommand]:
    """The list behind the Telegram "/" button, in the active language."""
    commands = [
        ("settings", tr("Вид картинок и язык", "Image look and language")),
        ("meta", tr("Мета: Стандарт и Вольный", "Meta: Standard and Wild")),
        ("arena", tr("Винрейты классов Арены", "Arena class win rates")),
        ("comps", tr("Стратегии Полей сражений", "Battlegrounds strategies")),
        ("card", tr("Карта по названию или id", "A card by name or id")),
        ("compare", tr("Сравнить две колоды", "Compare two decks")),
        ("findwith", tr("Найти колоды по картам", "Find decks by cards")),
        ("hq", tr("Колода файлом до 3840 px", "Deck as a file up to 3840 px")),
        ("profile", tr("Профиль и сохранённые колоды", "Profile and saved decks")),
        ("menu", tr("Показать кнопки меню", "Show the menu buttons")),
        ("help", tr("Все команды", "All commands")),
    ]
    if admin:
        commands.append(("health", tr("Диагностика бота", "Bot diagnostics")))
    return [BotCommand(command=name, description=text) for name, text in commands]
