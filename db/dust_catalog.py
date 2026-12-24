"""Fail-open local catalog of craft prices, keyed by dbfId.

The public Manacost Cards API is the only source that knows both the current
Core set and every reprint of a card. The catalog is refreshed outside the
render path (``tools.refresh_card_catalog_snapshot``) and read from one atomic
JSON file, so a render never waits for the network to price a deck.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import requests

from db.constants import CRAFT_COST_BY_RARITY


CARDS_API_ROOT = os.getenv(
    "DECKVIEW_CARDS_API_BASE_URL",
    "https://api.hs-manacost.ru/v1",
).strip().rstrip("/")

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SCHEMA_VERSION = 1
_PAGE_SIZE = 200
_MAX_PAGES = 500
_CORE_SET = "CORE"
# Printings a player cannot own or craft any more. They never make a card
# cheaper: rotated Core copies are taken back, Vanilla belongs to Classic.
_UNOBTAINABLE_SETS = {"CORE_HIDDEN", "VANILLA"}

_lock = threading.RLock()
_signature: tuple[Any, ...] | None = None
_prices: dict[int, int] = {}
_revision = ""
# Revision reported while prices come from the bundled database instead.
_LOCAL_REVISION = "local"


def dust_catalog_path() -> Path:
    raw = os.getenv(
        "DECKVIEW_DUST_CATALOG_PATH",
        str(_PROJECT_ROOT / "cache" / "card-catalog" / "dust-current.json"),
    )
    path = Path(raw)
    return path if path.is_absolute() else _PROJECT_ROOT / path


def _rarity_price(card: dict[str, Any]) -> int:
    rarity = str(card.get("rarity") or "").strip().lower()
    return CRAFT_COST_BY_RARITY.get(rarity, 0)


def _set_name(card: dict[str, Any]) -> str:
    return str(card.get("set") or "").strip().upper()


def _identity(card: dict[str, Any]) -> str:
    """Reprints share the English name; a nameless row only matches itself."""
    name = card.get("name")
    english = name.get("en") if isinstance(name, dict) else name
    return str(english or "").strip().casefold() or f"dbf:{card.get('dbf')}"


def build_dust_prices(cards: Iterable[dict[str, Any]]) -> dict[int, int]:
    """Price every card the way the collection manager does.

    * tokens, Zilliax modules and other non-collectible cards cost nothing;
    * a card with a printing in the current Core set or in the free Basic set
      costs nothing whichever printing the deck code names;
    * every other card costs its rarity, using the cheapest craftable printing.
    """
    rows = [card for card in cards if isinstance(card, dict)]
    printings: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for card in rows:
        if card.get("collectible"):
            printings[_identity(card)].append(card)

    prices: dict[int, int] = {}
    for card in rows:
        try:
            dbf_id = int(card.get("dbf"))
        except (TypeError, ValueError):
            continue
        if dbf_id <= 0:
            continue
        if not card.get("collectible"):
            # A collectible row wins if the source ever repeats a dbfId.
            prices.setdefault(dbf_id, 0)
            continue
        same_card = printings[_identity(card)]
        if any(_set_name(printing) == _CORE_SET for printing in same_card):
            prices[dbf_id] = 0
            continue
        obtainable = [
            printing
            for printing in same_card
            if _set_name(printing) not in _UNOBTAINABLE_SETS
        ]
        prices[dbf_id] = min(
            _rarity_price(printing) for printing in (obtainable or [card])
        )
    return prices


def _file_signature(path: Path) -> tuple[Any, ...]:
    stat = path.stat()
    return (str(path), stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)


def _load() -> dict[int, int]:
    global _signature, _prices, _revision

    path = dust_catalog_path()
    try:
        signature = _file_signature(path)
    except OSError:
        return {}
    with _lock:
        if signature == _signature:
            return _prices
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("schema") != _SCHEMA_VERSION:
                raise ValueError("unsupported dust catalog schema")
            raw_prices = payload.get("prices")
            if not isinstance(raw_prices, dict):
                raise ValueError("dust catalog prices must be an object")
            loaded = {int(dbf_id): int(price) for dbf_id, price in raw_prices.items()}
            revision = str(payload.get("revision") or "")
        except (OSError, ValueError, TypeError) as exc:
            print(f"[Deckview dust catalog] load fallback: {type(exc).__name__}")
            loaded = {}
            revision = ""
        _prices = loaded
        _revision = revision
        _signature = signature
        return _prices


def get_dust_price(dbf_id: int) -> int | None:
    """Return the craft price, or ``None`` when the catalog does not know it."""
    try:
        return _load().get(int(dbf_id))
    except (TypeError, ValueError):
        return None


def dust_catalog_revision() -> str:
    """Identify the prices behind a render, so new prices retire old images."""
    return _revision if _load() and _revision else _LOCAL_REVISION


def fetch_catalog_cards(
    *,
    api_root: str = CARDS_API_ROOT,
    timeout: float = 30.0,
    session: requests.Session | None = None,
) -> list[dict[str, Any]]:
    """Read the whole card catalog; an incomplete one is an error."""
    client = session or requests.Session()
    cards: list[dict[str, Any]] = []
    total: int | None = None
    for page in range(1, _MAX_PAGES + 1):
        response = client.get(
            f"{api_root.rstrip('/')}/cards",
            params={"per_page": _PAGE_SIZE, "page": page},
            headers={"Accept": "application/json", "User-Agent": "DeckviewBot/1.0"},
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.json()
        rows = payload.get("data") if isinstance(payload, dict) else None
        pagination = payload.get("pagination") if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not isinstance(pagination, dict):
            raise ValueError("Cards API response is invalid")
        if total is None:
            total = int(pagination.get("total") or 0)
        cards.extend(rows)
        if not pagination.get("has_next"):
            break
        if not rows:
            raise RuntimeError("Cards API pagination did not advance")
    else:
        raise RuntimeError("Cards API pagination did not end")
    if not cards or len(cards) < (total or 0):
        raise ValueError(f"Cards API catalog is incomplete: {len(cards)} of {total}")
    return cards


def refresh_dust_catalog(
    *,
    target_path: str | os.PathLike[str] | None = None,
    api_root: str = CARDS_API_ROOT,
    timeout: float = 30.0,
    session: requests.Session | None = None,
    cards: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Replace the catalog atomically; ``cards`` saves a second download."""
    target = Path(target_path) if target_path is not None else dust_catalog_path()
    if not target.is_absolute():
        target = _PROJECT_ROOT / target
    if cards is None:
        cards = fetch_catalog_cards(api_root=api_root, timeout=timeout, session=session)
    prices = build_dust_prices(cards)
    if not any(prices.values()):
        # A source without rarities would silently make every deck free.
        raise ValueError("Cards API catalog has no craft prices")
    serialized = {str(dbf_id): prices[dbf_id] for dbf_id in sorted(prices)}
    revision = hashlib.sha256(
        json.dumps(serialized, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    encoded = json.dumps(
        {
            "schema": _SCHEMA_VERSION,
            "revision": revision,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source": f"{api_root.rstrip('/')}/cards",
            "card_count": len(serialized),
            "prices": serialized,
        },
        separators=(",", ":"),
    ).encode("utf-8")

    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("xb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "path": str(target),
        "revision": revision,
        "card_count": len(serialized),
        "size_bytes": len(encoded),
    }


def _reset_dust_catalog_cache() -> None:
    """Reset process-local state for tests."""
    global _signature, _prices, _revision
    with _lock:
        _signature = None
        _prices = {}
        _revision = ""
