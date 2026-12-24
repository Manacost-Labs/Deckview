from db.constants import COST_OF_CARDS
from db.cards_db import get_card_cost
from deckview.infrastructure.async_tools import to_thread


@to_thread
def get_cost_of_deck(cards):
    """
    Стоимость создания колоды в пыли.

    Приоритет источников для каждой карты:
    1. ``db.cards_db.get_card_cost`` по dbfId: каталог цен из API карт
       Манакоста, а если он ещё не загружен — локальная SQLite.
    2. rarityId из данных колоды, если карта неизвестна обоим источникам.

    Модули Зиллиакса, жетоны и карты текущего Основного набора бесплатны;
    карты из запаса (E.T.C.) учитываются наравне с основной колодой.
    """
    cost = 0

    for card in cards:
        qty = card.get("deckQuantity") or card.get("quantity") or 1
        try:
            qty = int(qty)
        except (TypeError, ValueError):
            qty = 1
        if qty <= 0:
            qty = 1

        # Пробуем dbfId: Blizzard API кладёт его в 'id' или 'dbfId'
        raw_dbf = card.get("dbfId") if card.get("dbfId") is not None else card.get("id")
        dbf_id = None
        if raw_dbf is not None:
            try:
                dbf_id = int(raw_dbf)
            except (TypeError, ValueError):
                pass

        # ── 1. Каталог цен или локальная база ────────────────────────────
        if dbf_id is not None:
            known_cost = get_card_cost(dbf_id)
            if known_cost is not None:
                cost += known_cost * qty
                continue

        # ── 2. Fallback: Blizzard API rarityId ───────────────────────────
        rarity_id = card.get("rarityId")

        # Некол. карты (collectible=0/False) → бесплатно
        raw_collectible = card.get("collectible")
        if raw_collectible is not None and not raw_collectible:
            continue

        card_cost = COST_OF_CARDS.get(rarity_id, COST_OF_CARDS.get(None, 0))
        cost += card_cost * qty

    return cost
