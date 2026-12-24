import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from db import cards_db, dust_catalog
from image_creator.cost_getter import get_cost_of_deck
from tools import refresh_card_catalog_snapshot as tool


def _card(dbf, name, set_name, rarity, *, collectible=True):
    return {
        "dbf": dbf,
        "name": {"ru": name, "en": name},
        "set": set_name,
        "rarity": rarity,
        "collectible": collectible,
    }


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _Session:
    def __init__(self, pages, total=None):
        self.pages = pages
        self.total = total
        self.requested = []

    def get(self, url, *, params, headers, timeout):
        self.requested.append((url, params["page"], params["per_page"]))
        page = params["page"]
        return _Response(
            {
                "data": self.pages[page - 1],
                "pagination": {
                    "total": (
                        self.total
                        if self.total is not None
                        else sum(len(rows) for rows in self.pages)
                    ),
                    "has_next": page < len(self.pages),
                },
            }
        )


class BuildDustPricesTests(unittest.TestCase):
    def test_paid_expansions_cost_their_rarity(self):
        prices = dust_catalog.build_dust_prices(
            [
                _card(1, "Ysera", "EMERALD_DREAM", "LEGENDARY"),
                _card(2, "Beast", "THE_LOST_CITY", "EPIC"),
                _card(3, "Asphyxiate", "PATH_OF_ARTHAS", "RARE"),
                _card(4, "New", "CATACLYSM", "COMMON"),
            ]
        )
        self.assertEqual(prices, {1: 1600, 2: 400, 3: 100, 4: 40})

    def test_tokens_and_zilliax_modules_are_free(self):
        prices = dust_catalog.build_dust_prices(
            [
                _card(1, "Zilliax Deluxe 3000", "WHIZBANGS_WORKSHOP", "LEGENDARY"),
                _card(
                    2,
                    "Perfect Module",
                    "WHIZBANGS_WORKSHOP",
                    "LEGENDARY",
                    collectible=False,
                ),
                _card(3, "Token", "TIME_TRAVEL", None, collectible=False),
            ]
        )
        self.assertEqual(prices, {1: 1600, 2: 0, 3: 0})

    def test_any_printing_of_a_core_or_basic_card_is_free(self):
        prices = dust_catalog.build_dust_prices(
            [
                _card(1, "Alexstrasza", "EXPERT1", "LEGENDARY"),
                _card(2, "Alexstrasza", "CORE", "LEGENDARY"),
                _card(3, "Wild Growth", "LEGACY", "FREE"),
                _card(4, "Wild Growth", "CORE_HIDDEN", "COMMON"),
            ]
        )
        self.assertEqual(prices, {1: 0, 2: 0, 3: 0, 4: 0})

    def test_rotated_core_and_classic_printings_do_not_make_a_card_free(self):
        prices = dust_catalog.build_dust_prices(
            [
                _card(1, "Leeroy", "EXPERT1", "LEGENDARY"),
                _card(2, "Leeroy", "CORE_HIDDEN", "FREE"),
                _card(3, "Leeroy", "VANILLA", "FREE"),
                _card(4, "Lonely", "CORE_HIDDEN", "EPIC"),
            ]
        )
        self.assertEqual(prices, {1: 1600, 2: 1600, 3: 1600, 4: 400})

    def test_nameless_cards_are_not_treated_as_reprints(self):
        prices = dust_catalog.build_dust_prices(
            [_card(1, "", "CORE", "RARE"), _card(2, "", "CATACLYSM", "EPIC")]
        )
        self.assertEqual(prices, {1: 0, 2: 400})


class DustCatalogFileTests(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.root = Path(self._directory.name)
        self.path = self.root / "dust-current.json"
        environment = patch.dict(
            os.environ, {"DECKVIEW_DUST_CATALOG_PATH": str(self.path)}
        )
        environment.start()
        self.addCleanup(environment.stop)
        dust_catalog._reset_dust_catalog_cache()
        self.addCleanup(dust_catalog._reset_dust_catalog_cache)

    def _local_database(self, rows):
        path = self.root / "cards_local.db"
        with sqlite3.connect(path) as connection:
            connection.execute(
                "CREATE TABLE cards_ru "
                "(dbf INTEGER, card_id TEXT, rarity TEXT, collectible TEXT, set_name TEXT)"
            )
            connection.executemany(
                "INSERT INTO cards_ru VALUES (?, ?, ?, ?, ?)", rows
            )
        for target, value in (("_DB_PATH", str(path)), ("_local", type("L", (), {})())):
            patcher = patch.object(cards_db, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_refresh_reads_every_page_and_hot_reloads(self):
        session = _Session(
            [
                [_card(1, "A", "CATACLYSM", "EPIC")],
                [_card(2, "B", "CORE", "EPIC")],
            ]
        )
        result = dust_catalog.refresh_dust_catalog(
            api_root="https://cards.test/v1/", session=session
        )
        self.assertEqual(result["card_count"], 2)
        self.assertEqual(
            session.requested,
            [
                ("https://cards.test/v1/cards", 1, 200),
                ("https://cards.test/v1/cards", 2, 200),
            ],
        )
        self.assertEqual(dust_catalog.get_dust_price(1), 400)
        self.assertEqual(dust_catalog.get_dust_price(2), 0)
        self.assertIsNone(dust_catalog.get_dust_price(3))

        dust_catalog.refresh_dust_catalog(
            session=_Session([[_card(1, "A", "CATACLYSM", "RARE")]])
        )
        self.assertEqual(dust_catalog.get_dust_price(1), 100)
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_incomplete_or_priceless_catalog_keeps_the_previous_file(self):
        dust_catalog.refresh_dust_catalog(
            session=_Session([[_card(1, "A", "CATACLYSM", "EPIC")]])
        )
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            dust_catalog.refresh_dust_catalog(
                session=_Session([[_card(1, "A", "CATACLYSM", "RARE")]], total=5)
            )
        with self.assertRaisesRegex(ValueError, "no craft prices"):
            dust_catalog.refresh_dust_catalog(
                session=_Session([[_card(1, "A", "CATACLYSM", None)]])
            )
        self.assertEqual(self.path.read_bytes(), before)

    def test_corrupt_catalog_fails_open(self):
        self.path.write_text("not json", encoding="utf-8")
        self.assertIsNone(dust_catalog.get_dust_price(1))

    def test_deck_cost_counts_copies_and_sideboard(self):
        self.path.write_text(
            json.dumps({"schema": 1, "prices": {"1": 400, "2": 1600, "3": 0}}),
            encoding="utf-8",
        )
        deck = [
            {"dbfId": 1, "deckQuantity": 1},
            {"dbfId": 1, "deckQuantity": 1},
            {"id": 2, "deckviewSideboard": True},
            {"dbfId": 3, "rarityId": 5},
        ]
        self.assertEqual(asyncio.run(get_cost_of_deck(deck)), 2400)

    def test_catalog_overrides_the_outdated_local_database(self):
        self._local_database([(1, "OLD_1", "common", "1", "Emerald_Dream")])
        self.path.write_text(
            json.dumps({"schema": 1, "prices": {"1": 1600}}), encoding="utf-8"
        )
        self.assertEqual(cards_db.get_card_cost(1), 1600)

    def test_local_database_fallback_charges_for_expansions(self):
        self._local_database(
            [
                (1, "EDR_1", "legendary", "1", "Emerald_Dream"),
                (2, "TLC_1", "epic", "1", "The_Lost_City"),
                (3, "CORE_1", "epic", "1", "Core"),
                (4, "NEW_1", "", "1", "Cataclysm"),
            ]
        )
        self.assertEqual(cards_db.get_card_cost(1), 1600)
        self.assertEqual(cards_db.get_card_cost(2), 400)
        self.assertEqual(cards_db.get_card_cost(3), 0)
        # A row without a rarity is unknown, not free: rarityId decides.
        self.assertIsNone(cards_db.get_card_cost(4))
        self.assertEqual(
            asyncio.run(get_cost_of_deck([{"dbfId": 4, "rarityId": 4}])), 400
        )


class RefreshToolTests(unittest.TestCase):
    def run_tool(self, cards, *arguments):
        standard = {"dbf_ids": {1}, "revision": "r"}
        with (
            patch("sys.argv", ["refresh", *arguments]),
            patch.object(tool, "fetch_standard_dbf_ids", return_value=standard),
            patch.object(tool, "refresh_snapshot", return_value={}) as snapshot,
            patch.object(tool, "fetch_catalog_cards", side_effect=cards),
            patch.object(tool, "refresh_dust_catalog", return_value={}) as prices,
            patch.object(tool, "warm_renders", return_value=0) as warm,
        ):
            code = tool.main()
        return code, snapshot, prices, warm

    def test_price_outage_keeps_the_snapshot_and_reports_failure(self):
        code, snapshot, _prices, warm = self.run_tool(requests.Timeout())
        self.assertEqual(code, 1)
        snapshot.assert_called_once()
        warm.assert_not_called()

    def test_english_pictures_of_standard_cards_are_prepared(self):
        def card(card_id, collectible, *formats):
            return {"id": card_id, "collectible": collectible, "formats": formats}

        cards = [
            card("CATA_1", True, "standard", "wild"),
            card("CATA_1t", False, "standard"),
            card("GVG_1", True, "wild"),
        ]
        code, _snapshot, prices, warm = self.run_tool([cards])
        self.assertEqual(code, 0)
        self.assertIs(prices.call_args.kwargs["cards"], cards)
        warm.assert_called_once_with(["CATA_1"], language="en")

    def test_prices_can_be_refreshed_alone(self):
        code, snapshot, prices, warm = self.run_tool([[]], "--dust-only")
        self.assertEqual(code, 0)
        prices.assert_called_once()
        snapshot.assert_not_called()
        warm.assert_not_called()


if __name__ == "__main__":
    unittest.main()
