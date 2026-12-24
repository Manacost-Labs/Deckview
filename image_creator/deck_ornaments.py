"""Shared geometry and brass-and-leather ornaments of a deck image.

The native renderer (``rust/deckview_core/src/ornaments.rs``) draws the same
shapes with the same signed-distance formula. Change both together.
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .card_showcase import BELWE_FONT_PATH


Color = tuple[int, int, int, int]

# Empty space kept between a card frame and the multiplier under it.
X2_BADGE_MARGIN = 8
_X2_BADGE_MIN_HEIGHT = 24
_X2_BADGE_ASPECT = 2.7
_X2_TEXT_EM = 1.02

INK: Color = (63, 39, 25, 255)
CREAM: Color = (239, 207, 140, 220)
BRASS_LIGHT: Color = (240, 205, 128, 255)
BRASS: Color = (224, 178, 87, 255)
BRASS_DARK: Color = (168, 114, 48, 255)
OUTLINE: Color = (73, 45, 24, 255)
LEATHER_LIGHT: Color = (178, 108, 47, 255)
LEATHER_DARK: Color = (91, 50, 23, 255)


def deck_row_gap(cell_h: int) -> int:
    """Leave a full strip for the ×2 multiplier below every row of cards."""
    return max(92, round(cell_h * 0.17))


def x2_badge_size(row_gap: int) -> tuple[int, int]:
    height = max(_X2_BADGE_MIN_HEIGHT, int(row_gap) - 2 * X2_BADGE_MARGIN)
    return round(height * _X2_BADGE_ASPECT), height


def x2_badge_origin(
    col: int,
    row: int,
    cell_size: tuple[int, int],
    row_gap: int,
    badge_size: tuple[int, int],
) -> tuple[int, int]:
    """Centre the badge in the strip between two rows, never over a card."""
    return (
        col + (cell_size[0] - badge_size[0]) // 2,
        row + cell_size[1] + (row_gap - badge_size[1]) // 2,
    )


def _distance(
    size: tuple[int, int],
    rect: tuple[float, float, float, float],
    radius: float,
) -> tuple[np.ndarray, tuple[int, int, int, int]] | None:
    x0, y0, x1, y1 = rect
    left = max(0, math.floor(x0) - 1)
    top = max(0, math.floor(y0) - 1)
    right = min(size[0], math.ceil(x1) + 1)
    bottom = min(size[1], math.ceil(y1) + 1)
    if right <= left or bottom <= top or x1 <= x0 or y1 <= y0:
        return None
    half_w, half_h = (x1 - x0) / 2, (y1 - y0) / 2
    radius = min(radius, half_w, half_h)
    xs = np.abs(np.arange(left, right) + 0.5 - (x0 + x1) / 2) - (half_w - radius)
    ys = np.abs(np.arange(top, bottom) + 0.5 - (y0 + y1) / 2) - (half_h - radius)
    qx, qy = np.meshgrid(xs, ys)
    distance = (
        np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
        + np.minimum(np.maximum(qx, qy), 0)
        - radius
    )
    return distance, (left, top, right, bottom)


def _blend(
    image: Image.Image,
    coverage: np.ndarray,
    box: tuple[int, int, int, int],
    colors: np.ndarray,
) -> None:
    layer = np.empty((*coverage.shape, 4), dtype=np.uint8)
    layer[:, :, :3] = np.rint(colors[:, None, :3])
    layer[:, :, 3] = np.rint(np.clip(coverage, 0, 1) * colors[:, None, 3])
    image.alpha_composite(Image.fromarray(layer, mode="RGBA"), (box[0], box[1]))


def fill_round_rect(
    image: Image.Image,
    rect: tuple[float, float, float, float],
    radius: float,
    top_color: Color,
    bottom_color: Color | None = None,
    *,
    clip_bottom: int | None = None,
) -> None:
    """Anti-aliased rounded rectangle with an optional vertical gradient."""
    found = _distance(image.size, rect, radius)
    if found is None:
        return
    distance, box = found
    if clip_bottom is not None:
        rows = max(0, min(box[3], clip_bottom) - box[1])
        if rows == 0:
            return
        distance = distance[:rows]
    end = min(rect[3], clip_bottom) if clip_bottom is not None else rect[3]
    steps = np.arange(box[1], box[1] + distance.shape[0]) + 0.5
    ratio = np.clip((steps - rect[1]) / max(1.0, end - rect[1]), 0, 1)[:, None]
    start = np.asarray(top_color, dtype=float)
    stop = np.asarray(bottom_color or top_color, dtype=float)
    _blend(image, 0.5 - distance, box, start + (stop - start) * ratio)


def stroke_round_rect(
    image: Image.Image,
    rect: tuple[float, float, float, float],
    radius: float,
    width: float,
    color: Color,
) -> None:
    found = _distance(image.size, rect, radius)
    if found is None:
        return
    distance, box = found
    coverage = np.clip(0.5 - distance, 0, 1) - np.clip(0.5 - distance - width, 0, 1)
    colors = np.repeat(np.asarray(color, dtype=float)[None, :], distance.shape[0], 0)
    _blend(image, coverage, box, colors)


def dot(
    image: Image.Image, center: tuple[float, float], radius: float, color: Color
) -> None:
    x, y = center
    fill_round_rect(image, (x - radius, y - radius, x + radius, y + radius), radius, color)


def draw_centered_ink(
    image: Image.Image,
    text: str,
    center: tuple[float, float],
    em: float,
    fill: Color,
    stroke: Color,
) -> tuple[int, int]:
    """Centre the visible glyphs, not the font box; return their size."""
    font = ImageFont.truetype(str(BELWE_FONT_PATH), max(8, round(em)))
    # A detached layer lets translucent strokes blend instead of overwriting.
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    mask_box = font.getmask(text).getbbox() or (0, 0, 1, 1)
    offset = font.getbbox(text)
    left, top = offset[0] + mask_box[0], offset[1] + mask_box[1]
    width, height = mask_box[2] - mask_box[0], mask_box[3] - mask_box[1]
    draw.text(
        (center[0] - width / 2 - left, center[1] - height / 2 - top),
        text,
        font=font,
        fill=fill,
        stroke_width=2,
        stroke_fill=stroke,
    )
    image.alpha_composite(layer)
    return width, height


def make_x2_badge(row_gap: int, *, on_parchment: bool) -> Image.Image:
    """Multiplier with two ornamental rules, sized to the gap between rows."""
    width, height = x2_badge_size(row_gap)
    badge = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ink: Color = INK if on_parchment else (255, 255, 255, 255)
    stroke: Color = (224, 178, 87, 230) if on_parchment else (20, 25, 32, 235)
    rule: Color = (137, 89, 41, 230) if on_parchment else (255, 255, 255, 225)
    tip: Color = (181, 127, 55, 255) if on_parchment else (255, 255, 255, 240)
    center = (width / 2, height / 2)
    ink_width, _ = draw_centered_ink(
        badge, "×2", center, height * _X2_TEXT_EM, ink, stroke
    )
    tip_radius = max(2.0, height * 0.055)
    inner = ink_width / 2 + height * 0.16
    for side in (-1, 1):
        near = center[0] + side * inner
        far = center[0] + side * (width / 2 - tip_radius - 1)
        left, right = min(near, far), max(near, far)
        if right - left < tip_radius:
            continue
        thickness = max(1.5, height * 0.04) / 2
        fill_round_rect(
            badge,
            (left, center[1] - thickness, right, center[1] + thickness),
            thickness,
            rule,
        )
        dot(badge, (far, center[1]), tip_radius, tip)
    return badge


def draw_parchment_mana_curve(
    image: Image.Image,
    curve: dict[int, int],
    chart: tuple[int, int, int, int],
) -> None:
    """Leather bars in brass frames on a slightly darker parchment plate."""
    chart_x, chart_y, chart_w, chart_h = chart
    base_y = chart_y + chart_h
    plate = (chart_x - 34, chart_y - 26, chart_x + chart_w + 34, base_y + 88)
    fill_round_rect(image, plate, 22, (122, 78, 36, 30), (122, 78, 36, 52))
    stroke_round_rect(image, plate, 22, 4, (137, 89, 41, 190))
    inset = (plate[0] + 10, plate[1] + 10, plate[2] - 10, plate[3] - 10)
    stroke_round_rect(image, inset, 14, 2, (181, 127, 55, 150))

    gap = 16
    bar_w = max(10, (chart_w - gap * 7) // 8)
    start_x = chart_x + (chart_w - bar_w * 8 - gap * 7) // 2
    highest = max(1, *(int(curve.get(bucket, 0)) for bucket in range(8)))
    for bucket in range(8):
        count = int(curve.get(bucket, 0))
        x0 = start_x + bucket * (bar_w + gap)
        x1 = x0 + bar_w
        center_x = x0 + bar_w / 2
        if count > 0:
            bar_h = max(30, round(count / highest * (chart_h - 62)))
            y0 = base_y - bar_h
            deep = base_y + 24
            fill_round_rect(
                image, (x0 + 1, y0 + 5, x1 + 9, deep), 12, (76, 43, 23, 70),
                clip_bottom=base_y,
            )
            fill_round_rect(
                image, (x0 - 3, y0 - 3, x1 + 3, deep), 13, OUTLINE,
                clip_bottom=base_y,
            )
            fill_round_rect(
                image, (x0, y0, x1, deep), 10, BRASS_LIGHT, BRASS_DARK,
                clip_bottom=base_y,
            )
            fill_round_rect(
                image, (x0 + 6, y0 + 6, x1 - 6, deep), 6, LEATHER_LIGHT, LEATHER_DARK,
                clip_bottom=base_y,
            )
            fill_round_rect(
                image, (x0 + 12, y0 + 13, x0 + 17, base_y - 10), 2.5,
                (255, 226, 160, 105),
            )
            draw_centered_ink(
                image, str(count), (center_x, y0 - 28), 42, INK, CREAM
            )
        else:
            fill_round_rect(
                image, (x0, base_y - 9, x1, base_y + 9), 5, (137, 89, 41, 105),
                clip_bottom=base_y,
            )
        draw_centered_ink(
            image,
            "7+" if bucket == 7 else str(bucket),
            (center_x, base_y + 45),
            42,
            INK,
            CREAM,
        )

    rail = (chart_x - 10, base_y - 2, chart_x + chart_w + 10, base_y + 8)
    fill_round_rect(
        image, (rail[0] - 3, rail[1] - 3, rail[2] + 3, rail[3] + 3), 8, OUTLINE
    )
    fill_round_rect(image, rail, 5, BRASS_LIGHT, BRASS_DARK)
    for x in (rail[0], rail[2]):
        dot(image, (x, base_y + 3), 13, OUTLINE)
        dot(image, (x, base_y + 3), 10, BRASS)
        dot(image, (x - 3, base_y), 3, (255, 236, 186, 210))
