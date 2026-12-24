#!/usr/bin/env python3
"""Refresh Deckview's local card metadata, craft prices and English card art."""

from __future__ import annotations

import argparse
import json
import os

from db.dust_catalog import CARDS_API_ROOT, fetch_catalog_cards, refresh_dust_catalog
from deckview.config import MANACOST_PUBLIC_API_BASE_URL, MANACOST_PUBLIC_API_KEY
from deckview.i18n import LANGUAGE_EN
from deckview.integrations.hq_renders import warm_renders
from image_creator.card_catalog_snapshot import (
    fetch_standard_dbf_ids,
    refresh_snapshot,
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target")
    parser.add_argument("--api-root", default="https://kolodahs.ru/api/v1")
    parser.add_argument("--locale", default="ruru")
    parser.add_argument("--page-size", type=int, default=500)
    parser.add_argument("--timeout", type=float, default=10.0)
    parser.add_argument("--dust-target")
    parser.add_argument("--cards-api-root", default=CARDS_API_ROOT)
    parser.add_argument(
        "--dust-only",
        action="store_true",
        help="refresh only the craft-price catalog",
    )
    args = parser.parse_args()
    if args.dust_only:
        return _refresh_from_cards_api(args)
    arena_origin = os.getenv(
        "MANACOST_PUBLIC_API_ORIGIN_URL",
        MANACOST_PUBLIC_API_BASE_URL,
    ).strip().rstrip("/")
    standard = fetch_standard_dbf_ids(
        api_root=f"{arena_origin}/api/v1",
        api_key=MANACOST_PUBLIC_API_KEY,
        timeout=args.timeout,
    )
    result = refresh_snapshot(
        target_path=args.target,
        api_root=args.api_root,
        locale=args.locale,
        page_size=args.page_size,
        timeout=args.timeout,
        standard_dbf_ids=standard["dbf_ids"],
        standard_revision=standard["revision"],
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    # Prices come from another API. Its outage must not hold back the metadata
    # snapshot above, but the timer unit still has to report the failure.
    return _refresh_from_cards_api(args)


def _refresh_from_cards_api(args: argparse.Namespace) -> int:
    try:
        cards = fetch_catalog_cards(
            api_root=args.cards_api_root, timeout=max(30.0, args.timeout)
        )
        result = refresh_dust_catalog(
            target_path=args.dust_target, api_root=args.cards_api_root, cards=cards
        )
    except Exception as exc:
        print(
            "[Deckview dust catalog] refresh failed, previous prices kept: "
            f"{type(exc).__name__}: {str(exc)[:200]}"
        )
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if not args.dust_only:
        standard = [
            str(card.get("id") or "")
            for card in cards
            if card.get("collectible") and "standard" in (card.get("formats") or [])
        ]
        missing = warm_renders(standard, language=LANGUAGE_EN)
        print(json.dumps({"english_cards": len(standard), "missing": missing}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
