"""What the bot says about one card, in the active language."""

from __future__ import annotations

import html
import re
from typing import Any

from deckview.i18n import LANGUAGE_EN, LANGUAGE_RU, current_language, mode_name, tr

_TYPES = {
    "MINION": ("Существо", "Minion"),
    "SPELL": ("Заклинание", "Spell"),
    "WEAPON": ("Оружие", "Weapon"),
    "HERO": ("Герой", "Hero"),
    "LOCATION": ("Локация", "Location"),
    "HERO_POWER": ("Способность героя", "Hero Power"),
}
_RARITIES = {
    "FREE": ("Бесплатная", "Free"),
    "COMMON": ("Обычная", "Common"),
    "RARE": ("Редкая", "Rare"),
    "EPIC": ("Эпическая", "Epic"),
    "LEGENDARY": ("Легендарная", "Legendary"),
}
# Set codes of api.hs-manacost.ru with the names the site shows, newest first.
_SETS = {
    "BE": ("Власть Темной Империи", "Reign of the Black Empire"),
    "ESCAPEFROM_VIOLET_HOLD": ("Побег из Аметистовой крепости", "Escape from Violet Hold"),
    "CATACLYSM": ("Катаклизм", "Cataclysm"),
    "TIME_TRAVEL": ("Сквозь потоки времени", "Across the Timeways"),
    "THE_LOST_CITY": ("Затерянный город Ун'Горо", "The Lost City of Un'Goro"),
    "EMERALD_DREAM": ("Объятия Изумрудного сна", "Into the Emerald Dream"),
    "SPACE": ("Великая Запредельная Тьма", "The Great Dark Beyond"),
    "ISLAND_VACATION": ("Раздор в тропиках", "Perils in Paradise"),
    "WHIZBANGS_WORKSHOP": ("Мастерская Чудастера", "Whizbang's Workshop"),
    "WILD_WEST": ("Битва в Бесплодных землях", "Showdown in the Badlands"),
    "WONDERS": ("Пещеры Времени", "Caverns of Time"),
    "TITANS": ("ТИТАНЫ", "TITANS"),
    "BATTLE_OF_THE_BANDS": ("Фестиваль легенд", "Festival of Legends"),
    "RETURN_OF_THE_LICH_KING": ("Марш Короля-лича", "March of the Lich King"),
    "PATH_OF_ARTHAS": ("Путь Артаса", "Path of Arthas"),
    "REVENDRETH": ("Убийство в замке Нафрия", "Murder at Castle Nathria"),
    "THE_SUNKEN_CITY": ("Путешествие в Затонувший город", "Voyage to the Sunken City"),
    "ALTERAC_VALLEY": ("Разделенные Альтераком", "Fractured in Alterac Valley"),
    "STORMWIND": ("Сплоченные Штормградом", "United in Stormwind"),
    "THE_BARRENS": ("Закаленные Степями", "Forged in the Barrens"),
    "DARKMOON_FAIRE": ("Ярмарка безумия", "Madness at the Darkmoon Faire"),
    "SCHOLOMANCE": ("Некроситет", "Scholomance Academy"),
    "BLACK_TEMPLE": ("Руины Запределья", "Ashes of Outland"),
    "DEMON_HUNTER_INITIATE": ("Новичок охотник на демонов", "Demon Hunter Initiate"),
    "YEAR_OF_THE_DRAGON": ("Пробуждение Галакронда", "Galakrond's Awakening"),
    "DRAGONS": ("Натиск драконов", "Descent of Dragons"),
    "ULDUM": ("Спасители Ульдума", "Saviors of Uldum"),
    "DALARAN": ("Возмездие теней", "Rise of Shadows"),
    "TROLL": ("Растахановы игрища", "Rastakhan's Rumble"),
    "BOOMSDAY": ("Проект Бумного дня", "The Boomsday Project"),
    "GILNEAS": ("Ведьмин лес", "The Witchwood"),
    "LOOTAPALOOZA": ("Кобольды и катакомбы", "Kobolds & Catacombs"),
    "ICECROWN": ("Рыцари Ледяного Трона", "Knights of the Frozen Throne"),
    "UNGORO": ("Экспедиция в Ун'Горо", "Journey to Un'Goro"),
    "GANGS": ("Злачный город Прибамбасск", "Mean Streets of Gadgetzan"),
    "KARA": ("Вечеринка в Каражане", "One Night in Karazhan"),
    "OG": ("Пробуждение древних богов", "Whispers of the Old Gods"),
    "LOE": ("Лига исследователей", "The League of Explorers"),
    "TGT": ("Большой турнир", "The Grand Tournament"),
    "BRM": ("Черная гора", "Blackrock Mountain"),
    "GVG": ("Гоблины и гномы", "Goblins vs Gnomes"),
    "NAXX": ("Проклятие Наксрамаса", "Curse of Naxxramas"),
    "CORE": ("Основной набор", "Core"),
    "EXPERT1": ("Классический набор", "Classic"),
    "LEGACY": ("Наследие", "Legacy"),
    "VANILLA": ("Классика", "Vanilla"),
    "PLACEHOLDER_202204": ("Мини-наборы", "Mini-sets"),
    "PROMO": ("Промо", "Promo"),
    "REWARD": ("Награда", "Reward"),
    "EVENT": ("Событийный набор", "Event"),
    "BATTLEGROUNDS": ("Поля Сражений", "Battlegrounds"),
    "TB": ("Потасовка", "Tavern Brawl"),
    "LETTUCE": ("Наёмники", "Mercenaries"),
}
_MECHANICS_RU = {
    "BATTLECRY": "Боевой клич",
    "TAUNT": "Провокация",
    "DEATHRATTLE": "Предсмертный хрип",
    "RUSH": "Натиск",
    "CHARGE": "Рывок",
    "DIVINE_SHIELD": "Божественный щит",
    "LIFESTEAL": "Похищение жизни",
    "POISONOUS": "Яд",
    "WINDFURY": "Неистовство ветра",
    "SECRET": "Секрет",
    "DISCOVER": "Раскопка",
    "REBORN": "Перерождение",
    "TRADEABLE": "Обмен",
    "TITAN": "Титан",
    "COLOSSAL": "Колосс",
    "OVERLOAD": "Перегрузка",
    "COMBO": "Серия приёмов",
    "FREEZE": "Заморозка",
    "SILENCE": "Немота",
    "SPELLPOWER": "Сила заклинаний",
}
_HIDDEN_MECHANICS = {"TRIGGER_VISUAL", "APPEAR_FUNCTIONALLY_DEAD"}
_CAPTION_LIMIT = 1024  # Telegram allows no more under a photo.


def localized(value: Any, language: str | None = None) -> str:
    """One field of the Public API: ``{"ru": …, "en": …}`` or a plain value."""
    if not isinstance(value, dict):
        return str(value or "").strip()
    language = language or current_language()
    return str(
        value.get(language) or value.get(LANGUAGE_EN) or value.get(LANGUAGE_RU) or ""
    ).strip()


def _readable(code: str) -> str:
    return code.replace("_", " ").title()


def _named(names: dict[str, tuple[str, str]], code: str) -> str:
    return tr(*names[code]) if code in names else _readable(code)


def _clean(value: Any) -> str:
    text = re.sub(r"<br\s*/?>", "\n", localized(value), flags=re.I)
    text = re.sub(r"<[^>]+>|\[x\]", "", text, flags=re.I)
    return html.escape(html.unescape(text).replace("\xa0", " ").strip())


def card_name(card: dict[str, Any]) -> str:
    return localized(card.get("name")) or tr("Карта", "Card")


def _type_name(value: Any) -> str:
    code = str((value.get("id") if isinstance(value, dict) else value) or "").upper()
    if current_language() == LANGUAGE_RU and isinstance(value, dict):
        if name := localized(value.get("nameRu")):
            return name
    return _named(_TYPES, code) or "—"


def card_caption(card: dict[str, Any]) -> str:
    """A compact description of one card for the photo caption."""
    name = card_name(card)
    other = localized(
        card.get("name"),
        LANGUAGE_RU if current_language() == LANGUAGE_EN else LANGUAGE_EN,
    )
    rarity = _named(_RARITIES, str(card.get("rarity") or "").upper()) or "—"
    lines = [
        f"<b>{html.escape(name)}</b>",
        f"{html.escape(_type_name(card.get('type')))} · {html.escape(rarity)}",
    ]
    if other and other.lower() != name.lower():
        lines.append(f"<i>{html.escape(other)}</i>")
    lines += [
        "",
        f"<b>{tr('Описание', 'Text')}</b>",
        _clean(card.get("text")) or "—",
    ]
    mechanics = [
        tr(_MECHANICS_RU.get(code, _readable(code)), _readable(code))
        for code in (str(value or "").upper() for value in card.get("mechanics") or [])
        if code and code not in _HIDDEN_MECHANICS
    ]
    if mechanics:
        label = tr("Механики", "Mechanics")
        lines += ["", f"<b>{label}:</b> {html.escape(', '.join(mechanics))}"]
    identity = str(card.get("id") or "—")
    if card.get("dbfId") is not None:
        identity += f" · dbfId {card['dbfId']}"
    ending = ["", f"<code>{html.escape(identity)}</code>"]
    flavor = _clean(card.get("flavor"))
    if flavor:
        caption = "\n".join([*lines, "", f"🎨 <i>{flavor}</i>", *ending])
        # The joke goes first when there is no room: cutting the text itself
        # could split a tag, and Telegram would reject the message.
        if len(caption) <= _CAPTION_LIMIT:
            return caption
    return "\n".join([*lines, *ending])


def card_search_option(card: dict[str, Any]) -> tuple[int | None, str, str]:
    """dbfId, name and a short hint that tells versions of a card apart."""
    try:
        dbf_id = int(card.get("dbfId"))
    except (TypeError, ValueError):
        dbf_id = None
    name = localized(card.get("name")) or tr("Без имени", "No name")
    set_name = _named(_SETS, str(card.get("set") or "").upper().replace("-", "_"))
    formats = {str(value or "").strip().lower() for value in card.get("formats") or []}
    if "standard" in formats:
        mode = mode_name("Стандарт")
    elif "wild" in formats:
        mode = mode_name("Вольный")
    elif not card.get("collectible"):
        mode = tr("Особый режим", "Special mode")
    else:
        mode = ""
    return dbf_id, name, " · ".join(value for value in (set_name, mode) if value)
