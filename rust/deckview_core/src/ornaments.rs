//! Brass-and-leather ornaments of a deck image.
//!
//! `image_creator/deck_ornaments.py` draws the same shapes with the same
//! signed-distance formula for the Pillow fallback. Change both together.

use ab_glyph::{Font, FontArc, PxScale, ScaleFont, point};
use image::{Rgba, RgbaImage};
use imageproc::drawing::draw_text_mut;

type Color = [u8; 4];
type Bounds = (f32, f32, f32, f32);

/// Empty space kept between a card frame and the multiplier under it.
const X2_BADGE_MARGIN: u32 = 8;
const X2_BADGE_MIN_HEIGHT: u32 = 24;
const X2_BADGE_ASPECT: f32 = 2.7;
const X2_TEXT_EM: f32 = 1.02;

const INK: Color = [63, 39, 25, 255];
const CREAM: Color = [239, 207, 140, 220];
const BRASS_LIGHT: Color = [240, 205, 128, 255];
const BRASS: Color = [224, 178, 87, 255];
const BRASS_DARK: Color = [168, 114, 48, 255];
const OUTLINE: Color = [73, 45, 24, 255];
const LEATHER_LIGHT: Color = [178, 108, 47, 255];
const LEATHER_DARK: Color = [91, 50, 23, 255];

/// Convert a typographic size to the pixel scale expected by `ab_glyph`, so a
/// size means the same here and in Pillow whatever the font metrics are.
pub fn em_scale(font: &FontArc, em: f32) -> PxScale {
    let units = font.units_per_em().unwrap_or(1000.0).max(1.0);
    PxScale::from(em * font.height_unscaled().abs().max(1.0) / units)
}

/// Visible glyph bounds relative to the origin passed to `draw_text_mut`.
fn ink_bounds(font: &FontArc, scale: PxScale, text: &str) -> Option<Bounds> {
    let scaled = font.as_scaled(scale);
    let mut pen = 0.0f32;
    let mut previous = None;
    let mut bounds: Option<Bounds> = None;
    for character in text.chars() {
        let id = scaled.glyph_id(character);
        let glyph = id.with_scale_and_position(scale, point(pen, scaled.ascent()));
        pen += scaled.h_advance(id);
        if let Some(outline) = scaled.outline_glyph(glyph) {
            if let Some(previous) = previous {
                pen += scaled.kern(id, previous);
            }
            previous = Some(id);
            let area = outline.px_bounds();
            bounds = Some(match bounds {
                None => (area.min.x, area.min.y, area.max.x, area.max.y),
                Some((x0, y0, x1, y1)) => (
                    x0.min(area.min.x),
                    y0.min(area.min.y),
                    x1.max(area.max.x),
                    y1.max(area.max.y),
                ),
            });
        }
    }
    bounds
}

/// Centre the visible glyphs, not the font box; return their width.
pub fn draw_centered_ink(
    image: &mut RgbaImage,
    font: &FontArc,
    text: &str,
    center: (f32, f32),
    em: f32,
    fill: Color,
    stroke: Color,
) -> f32 {
    let scale = em_scale(font, em.max(8.0));
    let Some((x0, y0, x1, y1)) = ink_bounds(font, scale, text) else {
        return 0.0;
    };
    let x = (center.0 - (x0 + x1) / 2.0).round() as i32;
    let y = (center.1 - (y0 + y1) / 2.0).round() as i32;
    for dx in -2i32..=2 {
        for dy in -2i32..=2 {
            let reach = dx * dx + dy * dy;
            if reach > 0 && reach <= 5 {
                draw_text_mut(image, Rgba(stroke), x + dx, y + dy, scale, font, text);
            }
        }
    }
    draw_text_mut(image, Rgba(fill), x, y, scale, font, text);
    x1 - x0
}

fn blend(image: &mut RgbaImage, x: u32, y: u32, color: [f32; 4], coverage: f32) {
    let source = (color[3] / 255.0 * coverage).clamp(0.0, 1.0);
    if source <= 0.0 {
        return;
    }
    let below = image.get_pixel(x, y).0;
    let backdrop = f32::from(below[3]) / 255.0 * (1.0 - source);
    let alpha = source + backdrop;
    let mut out = [0u8; 4];
    for channel in 0..3 {
        out[channel] = ((color[channel] * source + f32::from(below[channel]) * backdrop) / alpha)
            .round()
            .clamp(0.0, 255.0) as u8;
    }
    out[3] = (alpha * 255.0).round() as u8;
    image.put_pixel(x, y, Rgba(out));
}

fn as_f32(color: Color) -> [f32; 4] {
    color.map(f32::from)
}

/// Call `paint(x, y, distance)` for every pixel that the shape may touch.
fn for_each_pixel(
    size: (u32, u32),
    rect: Bounds,
    radius: f32,
    clip_bottom: Option<i32>,
    mut paint: impl FnMut(u32, u32, f32),
) {
    let (x0, y0, x1, y1) = rect;
    if x1 <= x0 || y1 <= y0 {
        return;
    }
    let left = (x0.floor() - 1.0).max(0.0) as u32;
    let top = (y0.floor() - 1.0).max(0.0) as u32;
    let right = (x1.ceil() + 1.0).clamp(0.0, size.0 as f32) as u32;
    let mut bottom = (y1.ceil() + 1.0).clamp(0.0, size.1 as f32) as u32;
    if let Some(clip) = clip_bottom {
        bottom = bottom.min(clip.max(0) as u32);
    }
    let (half_w, half_h) = ((x1 - x0) / 2.0, (y1 - y0) / 2.0);
    let (center_x, center_y) = ((x0 + x1) / 2.0, (y0 + y1) / 2.0);
    let radius = radius.min(half_w).min(half_h);
    for y in top..bottom {
        let qy = (y as f32 + 0.5 - center_y).abs() - (half_h - radius);
        for x in left..right {
            let qx = (x as f32 + 0.5 - center_x).abs() - (half_w - radius);
            let distance = qx.max(0.0).hypot(qy.max(0.0)) + qx.max(qy).min(0.0) - radius;
            paint(x, y, distance);
        }
    }
}

/// Anti-aliased rounded rectangle with a vertical gradient.
fn fill_round_rect(
    image: &mut RgbaImage,
    rect: Bounds,
    radius: f32,
    colors: (Color, Color),
    clip_bottom: Option<i32>,
) {
    let (top, bottom) = (as_f32(colors.0), as_f32(colors.1));
    let end = clip_bottom.map_or(rect.3, |clip| rect.3.min(clip as f32));
    let span = (end - rect.1).max(1.0);
    for_each_pixel(
        image.dimensions(),
        rect,
        radius,
        clip_bottom,
        |x, y, distance| {
            let coverage = (0.5 - distance).clamp(0.0, 1.0);
            if coverage > 0.0 {
                let ratio = ((y as f32 + 0.5 - rect.1) / span).clamp(0.0, 1.0);
                let color = std::array::from_fn(|i| top[i] + (bottom[i] - top[i]) * ratio);
                blend(image, x, y, color, coverage);
            }
        },
    );
}

fn stroke_round_rect(image: &mut RgbaImage, rect: Bounds, radius: f32, width: f32, color: Color) {
    let color = as_f32(color);
    for_each_pixel(image.dimensions(), rect, radius, None, |x, y, distance| {
        let coverage = (0.5 - distance).clamp(0.0, 1.0) - (0.5 - distance - width).clamp(0.0, 1.0);
        blend(image, x, y, color, coverage);
    });
}

fn dot(image: &mut RgbaImage, center: (f32, f32), radius: f32, color: Color) {
    fill_round_rect(
        image,
        (
            center.0 - radius,
            center.1 - radius,
            center.0 + radius,
            center.1 + radius,
        ),
        radius,
        (color, color),
        None,
    );
}

pub fn x2_badge_size(row_gap: u32) -> (u32, u32) {
    let height = row_gap
        .saturating_sub(2 * X2_BADGE_MARGIN)
        .max(X2_BADGE_MIN_HEIGHT);
    ((height as f32 * X2_BADGE_ASPECT).round() as u32, height)
}

/// Centre the badge in the strip between two rows, never over a card.
pub fn x2_badge_origin(
    col: u32,
    row: u32,
    cell: (u32, u32),
    row_gap: u32,
    badge: (u32, u32),
) -> (i64, i64) {
    (
        i64::from(col) + (i64::from(cell.0) - i64::from(badge.0)).div_euclid(2),
        i64::from(row)
            + i64::from(cell.1)
            + (i64::from(row_gap) - i64::from(badge.1)).div_euclid(2),
    )
}

/// Multiplier with two ornamental rules, sized to the gap between rows.
pub fn make_x2_badge(row_gap: u32, font: Option<&FontArc>, on_parchment: bool) -> RgbaImage {
    let (width, height) = x2_badge_size(row_gap);
    let mut badge = RgbaImage::new(width, height);
    let Some(font) = font else {
        return badge;
    };
    let (ink, stroke, rule, tip) = if on_parchment {
        (
            INK,
            [224, 178, 87, 230],
            [137, 89, 41, 230],
            [181, 127, 55, 255],
        )
    } else {
        (
            [255, 255, 255, 255],
            [20, 25, 32, 235],
            [255, 255, 255, 225],
            [255, 255, 255, 240],
        )
    };
    let (width, height) = (width as f32, height as f32);
    let center = (width / 2.0, height / 2.0);
    let ink_width = draw_centered_ink(
        &mut badge,
        font,
        "×2",
        center,
        height * X2_TEXT_EM,
        ink,
        stroke,
    );
    let tip_radius = (height * 0.055).max(2.0);
    let inner = ink_width / 2.0 + height * 0.16;
    let thickness = (height * 0.04).max(1.5) / 2.0;
    for side in [-1.0f32, 1.0] {
        let near = center.0 + side * inner;
        let far = center.0 + side * (width / 2.0 - tip_radius - 1.0);
        let (left, right) = (near.min(far), near.max(far));
        if side * (far - near) < tip_radius {
            continue;
        }
        fill_round_rect(
            &mut badge,
            (left, center.1 - thickness, right, center.1 + thickness),
            thickness,
            (rule, rule),
            None,
        );
        dot(&mut badge, (far, center.1), tip_radius, tip);
    }
    badge
}

/// Leather bars in brass frames on a slightly darker parchment plate.
pub fn draw_parchment_mana_curve(
    image: &mut RgbaImage,
    curve: &[u32; 8],
    chart: (i32, i32, i32, i32),
    font: Option<&FontArc>,
) {
    let (chart_x, chart_y, chart_w, chart_h) = chart;
    let base_y = chart_y + chart_h;
    let base = base_y as f32;
    let clip = Some(base_y);
    let plate = (
        (chart_x - 34) as f32,
        (chart_y - 26) as f32,
        (chart_x + chart_w + 34) as f32,
        (base_y + 88) as f32,
    );
    fill_round_rect(
        image,
        plate,
        22.0,
        ([122, 78, 36, 30], [122, 78, 36, 52]),
        None,
    );
    stroke_round_rect(image, plate, 22.0, 4.0, [137, 89, 41, 190]);
    let inset = (
        plate.0 + 10.0,
        plate.1 + 10.0,
        plate.2 - 10.0,
        plate.3 - 10.0,
    );
    stroke_round_rect(image, inset, 14.0, 2.0, [181, 127, 55, 150]);

    let gap = 16;
    let bar_w = ((chart_w - gap * 7) / 8).max(10);
    let start_x = chart_x + (chart_w - bar_w * 8 - gap * 7) / 2;
    let highest = curve.iter().copied().max().unwrap_or(1).max(1) as f32;
    for (bucket, &count) in curve.iter().enumerate() {
        let left = start_x + bucket as i32 * (bar_w + gap);
        let (x0, x1) = (left as f32, (left + bar_w) as f32);
        let center_x = x0 + bar_w as f32 / 2.0;
        if count > 0 {
            let bar_h = (count as f32 / highest * (chart_h - 62) as f32)
                .round()
                .max(30.0);
            let y0 = base - bar_h;
            let deep = base + 24.0;
            let shade = [76, 43, 23, 70];
            fill_round_rect(
                image,
                (x0 + 1.0, y0 + 5.0, x1 + 9.0, deep),
                12.0,
                (shade, shade),
                clip,
            );
            fill_round_rect(
                image,
                (x0 - 3.0, y0 - 3.0, x1 + 3.0, deep),
                13.0,
                (OUTLINE, OUTLINE),
                clip,
            );
            fill_round_rect(
                image,
                (x0, y0, x1, deep),
                10.0,
                (BRASS_LIGHT, BRASS_DARK),
                clip,
            );
            fill_round_rect(
                image,
                (x0 + 6.0, y0 + 6.0, x1 - 6.0, deep),
                6.0,
                (LEATHER_LIGHT, LEATHER_DARK),
                clip,
            );
            let glint = [255, 226, 160, 105];
            fill_round_rect(
                image,
                (x0 + 12.0, y0 + 13.0, x0 + 17.0, base - 10.0),
                2.5,
                (glint, glint),
                None,
            );
            if let Some(font) = font {
                let text = count.to_string();
                draw_centered_ink(image, font, &text, (center_x, y0 - 28.0), 42.0, INK, CREAM);
            }
        } else {
            let stub = [137, 89, 41, 105];
            fill_round_rect(
                image,
                (x0, base - 9.0, x1, base + 9.0),
                5.0,
                (stub, stub),
                clip,
            );
        }
        if let Some(font) = font {
            let text = if bucket == 7 {
                "7+".to_string()
            } else {
                bucket.to_string()
            };
            draw_centered_ink(
                image,
                font,
                &text,
                (center_x, base + 45.0),
                42.0,
                INK,
                CREAM,
            );
        }
    }

    let rail = (
        (chart_x - 10) as f32,
        base - 2.0,
        (chart_x + chart_w + 10) as f32,
        base + 8.0,
    );
    fill_round_rect(
        image,
        (rail.0 - 3.0, rail.1 - 3.0, rail.2 + 3.0, rail.3 + 3.0),
        8.0,
        (OUTLINE, OUTLINE),
        None,
    );
    fill_round_rect(image, rail, 5.0, (BRASS_LIGHT, BRASS_DARK), None);
    for x in [rail.0, rail.2] {
        dot(image, (x, base + 3.0), 13.0, OUTLINE);
        dot(image, (x, base + 3.0), 10.0, BRASS);
        dot(image, (x - 3.0, base), 3.0, [255, 236, 186, 210]);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn x2_badge_never_touches_a_card_cell() {
        for (cell, row_gap) in [((330, 406), 92), ((412, 507), 92), ((550, 677), 115)] {
            let badge = x2_badge_size(row_gap);
            let (x, y) = x2_badge_origin(cell.0, 250, cell, row_gap, badge);
            let card_bottom = i64::from(250 + cell.1);
            let next_row = card_bottom + i64::from(row_gap);
            assert!(y > card_bottom, "badge overlaps its own card");
            assert!(
                y + i64::from(badge.1) < next_row,
                "badge overlaps the next row"
            );
            assert!(x >= i64::from(cell.0) && x + i64::from(badge.0) <= i64::from(2 * cell.0));
        }
    }

    #[test]
    fn round_rect_is_solid_inside_and_clipped_below() {
        let mut image = RgbaImage::new(40, 40);
        let color = [200, 100, 50, 255];
        fill_round_rect(
            &mut image,
            (5.0, 5.0, 35.0, 39.0),
            8.0,
            (color, color),
            Some(30),
        );
        assert_eq!(image.get_pixel(20, 20).0, color);
        assert_eq!(image.get_pixel(5, 5).0[3], 0);
        assert_eq!(image.get_pixel(20, 30).0[3], 0);
    }

    #[test]
    fn parchment_curve_uses_no_blue_bars() {
        let mut image = RgbaImage::from_pixel(1100, 600, Rgba([230, 208, 160, 255]));
        draw_parchment_mana_curve(
            &mut image,
            &[1, 4, 9, 5, 0, 3, 2, 1],
            (80, 60, 900, 380),
            None,
        );
        assert!(
            image
                .pixels()
                .all(|pixel| pixel.0[0] >= pixel.0[2] && pixel.0[3] == 255)
        );
    }
}
