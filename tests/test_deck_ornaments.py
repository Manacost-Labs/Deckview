"""Layout rules the deck image must keep in both renderers."""

import asyncio
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from image_creator.cards_placer import (
    _build_rust_payload,
    _clear_card_cell_cache,
    _grid_cell_size,
    place_cards,
)
from image_creator.deck_ornaments import (
    deck_row_gap,
    draw_parchment_mana_curve,
    x2_badge_origin,
    x2_badge_size,
)
from image_creator.font_catalog import FONT_OPTIONS, font_label


class X2BadgeLayoutTests(unittest.TestCase):
    def test_badge_stays_inside_the_gap_for_every_card_size(self):
        for base_size in range(300, 501, 25):
            with self.subTest(base_size=base_size):
                cell_w, cell_h = _grid_cell_size(base_size)
                gap = deck_row_gap(cell_h)
                width, height = x2_badge_size(gap)
                x, y = x2_badge_origin(0, 0, (cell_w, cell_h), gap, (width, height))
                self.assertGreater(y, cell_h)
                self.assertLess(y + height, cell_h + gap)
                self.assertGreaterEqual(x, 0)
                self.assertLessEqual(x + width, cell_w)


class RenderedX2BadgeTests(unittest.TestCase):
    """Compare a deck of single cards with the same deck of double cards."""

    COLUMNS = 2
    CARDS = 6

    def _render(self, directory, copies, style, backend):
        slugs = [f"card-{index}" for index in range(self.CARDS)]
        paths = {}
        for index, slug in enumerate(slugs):
            path = Path(directory) / f"{slug}.png"
            if not path.exists():
                # Opaque art fills the whole cell, so any overlap would show.
                Image.new(
                    "RGBA", (550, 677), (40 + 30 * index, 60, 90, 255)
                ).save(path)
            paths[slug] = str(path)
        environment = {
            "DECKVIEW_RUST_RENDER": "1" if backend == "rust" else "0",
            "DECKVIEW_RUST_REQUIRED": "1" if backend == "rust" else "0",
        }
        _clear_card_cell_cache()
        with (
            patch.dict(os.environ, environment),
            patch(
                "image_creator.cards_placer.resolve_cards_per_row",
                return_value=self.COLUMNS,
            ),
            # The native renderer reads cards only from this folder.
            patch("image_creator.cards_placer.FOLDER", f"{directory}/"),
            patch("image_creator.cards_placer.load_prepared_card", return_value=None),
            patch("image_creator.cards_placer.store_prepared_card"),
        ):
            image = asyncio.run(
                place_cards(
                    {slug: copies for slug in slugs},
                    {slug: 1 for slug in slugs},
                    4,
                    0,
                    {
                        "cards": [],
                        "class": {"slug": "mage"},
                        "_render_paths": paths,
                    },
                    image_style=style,
                    image_dust_display="hidden",
                    image_mana_curve={"mode": "hidden", "path": None},
                )
            )
        self.assertEqual(image.info["deckview_renderer"], backend)
        return np.asarray(image.convert("L"), dtype=np.int16)

    def _assert_badges_only_in_gaps(self, backend):
        for style in ("classic", "parchment"):
            with (
                self.subTest(backend=backend, style=style),
                tempfile.TemporaryDirectory() as directory,
            ):
                single = self._render(directory, 1, style, backend)
                double = self._render(directory, 2, style, backend)
                self.assertEqual(single.shape, double.shape)
                changed = np.abs(single - double) > 30

                cell_w, cell_h = _grid_cell_size(500)
                gap = deck_row_gap(cell_h)
                rows = self.CARDS // self.COLUMNS
                height = rows * (cell_h + gap) + 800
                padding = 36 if style == "parchment" else 0
                scale = changed.shape[0] / (height + padding * 2)
                for row in range(rows):
                    top = padding + row * (cell_h + gap)
                    # Two pixels absorb the final downscale.
                    card = changed[
                        round(top * scale) + 2 : round((top + cell_h) * scale) - 2
                    ]
                    strip = changed[
                        round((top + cell_h) * scale) : round((top + cell_h + gap) * scale)
                    ]
                    self.assertFalse(card.any(), f"row {row}: badge over a card")
                    half = strip.shape[1] // 2
                    self.assertGreater(int(strip[:, :half].sum()), 100)
                    self.assertGreater(int(strip[:, half:].sum()), 100)

    def test_pillow_renderer(self):
        self._assert_badges_only_in_gaps("pillow")

    @unittest.skipUnless(
        importlib.util.find_spec("deckview_core"), "native wheel is not installed"
    )
    def test_native_renderer(self):
        self._assert_badges_only_in_gaps("rust")


class TitleFontTests(unittest.TestCase):
    def _payload(self, style, font="auto"):
        return _build_rust_payload(
            {"card": 1},
            {"card": 1},
            0,
            {"cards": [], "class": {"slug": "mage"}},
            deck_name="Маг",
            image_style=style,
            image_font=font,
        )

    def test_automatic_font_does_not_depend_on_the_style(self):
        belwe = os.path.abspath(FONT_OPTIONS["belwe"]["path"])
        for style in ("classic", "parchment", "custom"):
            with self.subTest(style=style):
                payload = self._payload(style)
                self.assertEqual(payload["assets"]["font_path"], belwe)
                self.assertEqual(payload["typography"]["font_key"], "belwe")

    def test_explicit_font_is_respected_in_every_style(self):
        for style in ("classic", "parchment", "custom"):
            with self.subTest(style=style):
                self.assertEqual(
                    self._payload(style, "oswald")["typography"]["font_key"],
                    "oswald",
                )

    def test_label_names_the_real_font(self):
        self.assertEqual(font_label("auto"), font_label("belwe"))


class ParchmentManaCurveTests(unittest.TestCase):
    def test_palette_is_warm_and_bars_follow_the_counts(self):
        canvas = Image.new("RGBA", (1100, 600), (230, 208, 160, 255))
        draw_parchment_mana_curve(
            canvas, {0: 0, 1: 2, 2: 8, 3: 4, 7: 1}, (80, 60, 900, 380)
        )
        pixels = np.asarray(canvas, dtype=np.int16)
        self.assertTrue((pixels[:, :, 0] >= pixels[:, :, 2]).all())

        def leather_height(bucket):
            bar_w = (900 - 16 * 7) // 8
            start = 80 + (900 - bar_w * 8 - 16 * 7) // 2
            column = pixels[60:438, start + bucket * (bar_w + 16) + bar_w // 2]
            return int((column[:, 0] < 190).sum())

        self.assertGreater(leather_height(2), leather_height(3))
        self.assertGreater(leather_height(3), leather_height(1))
        self.assertLess(leather_height(5), 20)


if __name__ == "__main__":
    unittest.main()
