import os
from concurrent.futures import ThreadPoolExecutor

from db.config import FOLDER
from deckview.infrastructure.async_tools import to_thread
from deckview.integrations.hq_renders import render_path
from framework import GRequestsDownloader


@to_thread
def download_cards(cards, *, deck=False):
    os.makedirs(FOLDER, exist_ok=True)

    if deck:
        return prepare_deck(cards)
    cards_api = GRequestsDownloader()
    cards_api.process_cards(cards)


def prepare_deck(cards):
    ids = {str(c.get("cardId") or "").strip() for c in cards}
    with ThreadPoolExecutor(max_workers=6) as pool:
        paths = dict(zip(ids, pool.map(render_path, ids)))
    overrides = {}
    fallback = []
    for card in cards:
        path = paths.get(str(card.get("cardId") or "").strip())
        if path and card.get("slug"):
            overrides[card["slug"]] = str(path)
        else:
            fallback.append(card)
    if fallback:
        GRequestsDownloader().process_cards(fallback)
    return overrides
