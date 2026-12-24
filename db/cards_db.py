"""
Цена карты в пыли по dbfId.

Основной источник — каталог цен из публичного API карт Манакоста
(``db.dust_catalog``). Локальная SQLite-база (импорт из cards_ru.sql) устаревает
и остаётся резервом, пока каталог не загружен.
"""
import os
import sqlite3
import threading

from db.constants import CRAFT_COST_BY_RARITY
from db.dust_catalog import get_dust_price

_DB_PATH = os.path.join(os.path.dirname(__file__), "cards_local.db")

# Наборы, карты из которых бесплатны для всех игроков. Обычные дополнения и
# «Путь Артаса» сюда не входят: их карты создаются за пыль по редкости.
FREE_SETS = {"core"}

_local = threading.local()


def _conn() -> sqlite3.Connection:
    """Возвращает thread-local соединение с БД."""
    if not hasattr(_local, "conn") or _local.conn is None:
        conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        _local.conn = conn
    return _local.conn


def get_card_by_dbf(dbf_id: int) -> dict | None:
    """Возвращает запись карты по dbfId или None если не найдена."""
    try:
        cur = _conn().execute(
            "SELECT card_id, rarity, collectible, set_name FROM cards_ru WHERE dbf = ?",
            (int(dbf_id),)
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {
            "card_id":    row["card_id"],
            "rarity":     row["rarity"],
            "collectible": row["collectible"],
            "set_name":   row["set_name"],
        }
    except Exception:
        return None


def get_card_cost(dbf_id: int) -> int | None:
    """
    Возвращает стоимость крафта карты в пыли по dbfId.
    None если цена неизвестна ни каталогу, ни локальной базе.
    """
    catalog_price = get_dust_price(dbf_id)
    if catalog_price is not None:
        return catalog_price

    card = get_card_by_dbf(dbf_id)
    if card is None:
        return None

    # Некол. карты (collectible='0') — не крафтятся, стоят 0
    if str(card["collectible"]) == "0":
        return 0

    # Карты из бесплатных наборов
    set_norm = (card["set_name"] or "").strip().lower()
    if set_norm in FREE_SETS:
        return 0

    rarity_norm = (card["rarity"] or "").strip().lower()
    return CRAFT_COST_BY_RARITY.get(rarity_norm)
