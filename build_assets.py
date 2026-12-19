"""Generate skulitom-inspired pixel-art SVGs for Samara Ferreira's GitHub README.

All SVGs use pure inline CSS @keyframes (step-end) + base64 PNGs with
image-rendering: pixelated so they render crisply inside GitHub <img> tags
with zero JavaScript. Matching *-still.svg variants are emitted for
prefers-reduced-motion: reduce.
"""

from __future__ import annotations

import base64
import io
import math
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
TOOLKIT_DIR = ASSETS / "toolkit"
LINKS_DIR = ASSETS / "links"
DEBUG_DIR = ROOT / "_debug"

Color = Tuple[int, int, int, int]

# Ordered 4x4 Bayer matrix normalized to [0, 1)
BAYER_4X4 = [
    [0 / 16, 8 / 16, 2 / 16, 10 / 16],
    [12 / 16, 4 / 16, 14 / 16, 6 / 16],
    [3 / 16, 11 / 16, 1 / 16, 9 / 16],
    [15 / 16, 7 / 16, 13 / 16, 5 / 16],
]


def hex_rgba(h: str, a: int = 255) -> Color:
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def lerp_color(c1: Color, c2: Color, t: float) -> Color:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
        int(round(c1[3] + (c2[3] - c1[3]) * t)),
    )


def blend_px(img: Image.Image, x: int, y: int, color: Color) -> None:
    if not (0 <= x < img.width and 0 <= y < img.height):
        return
    if color[3] >= 255:
        img.putpixel((x, y), color)
        return
    if color[3] <= 0:
        return
    dr, dg, db, da = img.getpixel((x, y))
    sa = color[3] / 255.0
    inv = 1.0 - sa
    out_a = sa + (da / 255.0) * inv
    if out_a <= 0:
        return
    r = int(round((color[0] * sa + dr * (da / 255.0) * inv) / out_a))
    g = int(round((color[1] * sa + dg * (da / 255.0) * inv) / out_a))
    b = int(round((color[2] * sa + db * (da / 255.0) * inv) / out_a))
    img.putpixel((x, y), (r, g, b, int(round(out_a * 255))))


def put_px(img: Image.Image, x: int, y: int, color: Color) -> None:
    if 0 <= x < img.width and 0 <= y < img.height:
        blend_px(img, x, y, color)


def fill_rect(img: Image.Image, x: int, y: int, w: int, h: int, color: Color) -> None:
    for yy in range(y, y + h):
        for xx in range(x, x + w):
            blend_px(img, xx, yy, color)


def stroke_rect(img: Image.Image, x: int, y: int, w: int, h: int, color: Color) -> None:
    for xx in range(x, x + w):
        blend_px(img, xx, y, color)
        blend_px(img, xx, y + h - 1, color)
    for yy in range(y, y + h):
        blend_px(img, x, yy, color)
        blend_px(img, x + w - 1, yy, color)


def draw_line(img: Image.Image, x0: int, y0: int, x1: int, y1: int, color: Color) -> None:
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    while True:
        blend_px(img, x0, y0, color)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def draw_radial_glow(
    img: Image.Image,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    color_rgb: Tuple[int, int, int],
    max_alpha: int,
    dither: bool = True,
) -> None:
    x0 = max(0, int(cx - rx - 1))
    x1 = min(img.width, int(cx + rx + 2))
    y0 = max(0, int(cy - ry - 1))
    y1 = min(img.height, int(cy + ry + 2))
    for y in range(y0, y1):
        for x in range(x0, x1):
            dx = (x + 0.5 - cx) / rx
            dy = (y + 0.5 - cy) / ry
            d = math.sqrt(dx * dx + dy * dy)
            if d >= 1.0:
                continue
            strength = (1.0 - d) ** 1.7
            if dither:
                levels = 4
                scaled = strength * levels
                base = int(scaled)
                frac = scaled - base
                threshold = BAYER_4X4[y % 4][x % 4]
                q = (base + (1 if frac > threshold else 0)) / levels
                a = int(round(max_alpha * min(1.0, q)))
            else:
                a = int(round(max_alpha * strength))
            if a > 0:
                blend_px(img, x, y, (color_rgb[0], color_rgb[1], color_rgb[2], a))


def draw_sprite(
    img: Image.Image,
    ox: int,
    oy: int,
    rows: Sequence[str],
    palette: Dict[str, Color],
) -> None:
    for dy, row in enumerate(rows):
        for dx, ch in enumerate(row):
            col = palette.get(ch)
            if col is not None:
                blend_px(img, ox + dx, oy + dy, col)


def png_data_uri(img: Image.Image, indexed: bool = True) -> str:
    buf = io.BytesIO()
    if indexed:
        # Preserve transparency safely via FASTOCTREE quantization
        rgba = img.convert("RGBA")
        # Check if fully opaque
        extrema = rgba.getextrema()
        if extrema[3][0] == 255:
            q = rgba.convert("RGB").quantize(colors=64, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
            q.save(buf, format="PNG", optimize=True)
        else:
            q = rgba.quantize(colors=64, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
            q.save(buf, format="PNG", optimize=True)
    else:
        img.convert("RGBA").save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def build_step_keyframes(frame_count: int, anim_prefix: str, duration_s: float) -> Tuple[str, List[str]]:
    """Return CSS rules and class names for N evenly spaced step-end frames."""
    step = 100.0 / frame_count
    css_parts = []
    classes = []
    for i in range(frame_count):
        cls = f"{anim_prefix}{i}"
        classes.append(cls)
        start = round(i * step, 4)
        end = round((i + 1) * step, 4)
        if i == 0:
            kf = f"@keyframes {cls}{{0%{{opacity:1}}{end}%{{opacity:0}}100%{{opacity:1}}}}"
        elif i == frame_count - 1:
            kf = f"@keyframes {cls}{{0%{{opacity:0}}{start}%{{opacity:1}}100%{{opacity:0}}}}"
        else:
            kf = f"@keyframes {cls}{{0%{{opacity:0}}{start}%{{opacity:1}}{end}%{{opacity:0}}100%{{opacity:0}}}}"
        rule = f".{cls}{{animation:{cls} {duration_s:.2f}s step-end infinite;opacity:{1 if i == 0 else 0}}}"
        css_parts.append(kf + rule)
    return "".join(css_parts), classes


def crop_nonzero_bbox(img: Image.Image) -> Optional[Tuple[int, int, int, int]]:
    return img.getbbox()


def wrap_animated_svg(
    width_px: int,
    height_px: int,
    display_scale: int,
    rx: int,
    border_stroke: str,
    title: str,
    desc: str,
    base_img: Image.Image,
    overlay_frames: Optional[List[Image.Image]],
    duration_s: float,
    overlay_svg: str,
    anim_prefix: str = "f",
    still: bool = False,
) -> str:
    dw = width_px * display_scale
    dh = height_px * display_scale
    base_uri = png_data_uri(base_img, indexed=True)

    anim_css = ""
    frame_nodes = ""
    if overlay_frames:
        if still:
            f0 = overlay_frames[0]
            bbox = crop_nonzero_bbox(f0)
            if bbox:
                x0, y0, x1, y1 = bbox
                crop = f0.crop(bbox)
                uri = png_data_uri(crop, indexed=True)
                frame_nodes = (
                    f'<image x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" '
                    f'href="{uri}"/>'
                )
        else:
            anim_css, classes = build_step_keyframes(len(overlay_frames), anim_prefix, duration_s)
            parts = []
            for cls, frame in zip(classes, overlay_frames):
                bbox = crop_nonzero_bbox(frame)
                if not bbox:
                    continue
                x0, y0, x1, y1 = bbox
                crop = frame.crop(bbox)
                uri = png_data_uri(crop, indexed=True)
                parts.append(
                    f'<image class="{cls}" x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" '
                    f'href="{uri}"/>'
                )
            frame_nodes = "".join(parts)

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{dw}" height="{dh}" '
        f'viewBox="0 0 {width_px} {height_px}" role="img" aria-labelledby="t d" '
        f'shape-rendering="crispEdges">'
        f'<title id="t">{escape(title)}</title>'
        f'<desc id="d">{escape(desc)}</desc>'
        f"<style>"
        f"image{{image-rendering:pixelated;image-rendering:crisp-edges}}"
        f"text{{font-family:'Segoe UI',-apple-system,BlinkMacSystemFont,Arial,sans-serif}}"
        f".mono{{font-family:Consolas,'Liberation Mono','Courier New',monospace}}"
        f".ov{{shape-rendering:geometricPrecision;text-rendering:geometricPrecision}}"
        f"{anim_css}"
        f"</style>"
        f'<defs><clipPath id="r"><rect width="{width_px}" height="{height_px}" rx="{rx}"/></clipPath></defs>'
        f'<g clip-path="url(#r)">'
        f'<image x="0" y="0" width="{width_px}" height="{height_px}" href="{base_uri}"/>'
        f"{frame_nodes}"
        f'<g class="ov">{overlay_svg}</g>'
        f"</g>"
        f'<rect x="0.25" y="0.25" width="{width_px - 0.5}" height="{height_px - 0.5}" rx="{rx}" '
        f'fill="none" stroke="{border_stroke}" stroke-width="1" '
        f'vector-effect="non-scaling-stroke" shape-rendering="geometricPrecision"/>'
        f"</svg>\n"
    )


# ---------------------------------------------------------------------------
# Color Palette (Samara's Pink + Midnight Plum)
# ---------------------------------------------------------------------------
C_SKY_TOP = hex_rgba("#0d0a1a")
C_SKY_MID = hex_rgba("#161028")
C_SKY_BOT = hex_rgba("#231738")
C_WALL_TOP = hex_rgba("#171126")
C_WALL_BOT = hex_rgba("#241936")
C_WIN_FRAME_DARK = hex_rgba("#120d1d")
C_WIN_FRAME = hex_rgba("#312244")
C_WIN_FRAME_HI = hex_rgba("#4d3666")
C_DESK_EDGE = hex_rgba("#473057")
C_DESK_TOP = hex_rgba("#2e1e3f")
C_DESK_MID = hex_rgba("#231732")
C_DESK_FRONT = hex_rgba("#181024")
C_DESK_SHADOW = hex_rgba("#120c1c")

C_PINK_LIGHT = hex_rgba("#ffd9e2")
C_PINK = hex_rgba("#ffb6c1")
C_PINK_HOT = hex_rgba("#ff69b4")
C_PINK_DEEP = hex_rgba("#ff1493")
C_PINK_MUTE = hex_rgba("#9c4d7a")
C_LAV = hex_rgba("#d8b4fe")
C_LAV_DARK = hex_rgba("#6e4f96")
C_CREAM = hex_rgba("#fff5fa")
C_CYAN = hex_rgba("#7dd3fc")
C_MINT = hex_rgba("#86efac")
C_GREEN = hex_rgba("#4ade80")
C_GREEN_DARK = hex_rgba("#166534")
C_POT = hex_rgba("#e28aa0")
C_POT_DARK = hex_rgba("#a85872")
C_POT_HI = hex_rgba("#ffc2d1")
C_MONITOR_CASE = hex_rgba("#2a203b")
C_MONITOR_HI = hex_rgba("#46355e")
C_MONITOR_DARK = hex_rgba("#150f20")
C_SCREEN_BG = hex_rgba("#120b1f")
C_SCREEN_SCAN = hex_rgba("#1a102b")
C_PCB = hex_rgba("#1e3d3a")
C_PCB_HI = hex_rgba("#2f635c")
C_GOLD = hex_rgba("#f6d477")


HEART_7 = [
    ".##.##.",
    "#######",
    "#######",
    ".#####.",
    "..###..",
    "...#...",
]

HEART_9 = [
    ".##...##.",
    "####.####",
    "#########",
    "#########",
    ".#######.",
    "..#####..",
    "...###...",
    "....#....",
]

HEART_5 = [
    ".#.#.",
    "#####",
    ".###.",
    "..#..",
]

SPARKLE_3 = [
    ".#.",
    "#*#",
    ".#.",
]

MOON_SPRITE = [
    "...#####..",
    "..##...#..",
    ".##.......",
    "##........",
    "##........",
    "##........",
    "##........",
    ".##.......",
    "..##...#..",
    "...#####..",
]

MOON_FILLED = [
    "...####...",
    "..#####...",
    ".####.....",
    "####......",
    "####......",
    "####......",
    "#####.....",
    ".######.#.",
    "..######..",
    "...####...",
]


def draw_dither_gradient_rect(
    img: Image.Image,
    x0: int,
    y0: int,
    w: int,
    h: int,
    colors: Sequence[Color],
    horizontal: bool = False,
) -> None:
    if len(colors) < 2:
        fill_rect(img, x0, y0, w, h, colors[0])
        return
    segs = len(colors) - 1
    for y in range(y0, y0 + h):
        for x in range(x0, x0 + w):
            t = ((x - x0) / max(1, w - 1)) if horizontal else ((y - y0) / max(1, h - 1))
            pos = t * segs
            idx = min(segs - 1, int(pos))
            frac = pos - idx
            threshold = BAYER_4X4[y % 4][x % 4]
            col = colors[idx + 1] if frac > threshold else colors[idx]
            blend_px(img, x, y, col)


def draw_hero() -> Tuple[Image.Image, List[Image.Image], str]:
    W, H = 416, 144
    base = Image.new("RGBA", (W, H), (0, 0, 0, 255))

    # 1. Dithered midnight plum sky/wall background
    draw_dither_gradient_rect(base, 0, 0, W, H, [C_SKY_TOP, C_SKY_MID, C_SKY_BOT, C_WALL_TOP])

    # Subtle ambient glow behind the hero title and behind the desk scene
    draw_radial_glow(base, 86, 62, 108, 52, (255, 105, 180), 22, dither=True)
    draw_radial_glow(base, 326, 72, 100, 68, (255, 105, 180), 34, dither=True)
    draw_radial_glow(base, 355, 34, 48, 32, (216, 180, 254), 30, dither=True)

    # Left subtle sparse static stars (stay clear of text legibility)
    left_stars = [
        (14, 14, C_LAV), (42, 10, C_PINK), (78, 17, C_CREAM), (118, 11, C_LAV),
        (162, 14, C_PINK_LIGHT), (198, 20, C_LAV), (218, 12, C_PINK),
        (230, 38, C_LAV), (222, 68, C_PINK_LIGHT), (206, 92, C_LAV_DARK),
        (228, 108, C_PINK_MUTE), (12, 92, C_LAV_DARK), (204, 132, C_LAV_DARK),
    ]
    for sx, sy, sc in left_stars:
        put_px(base, sx, sy, (sc[0], sc[1], sc[2], 150))

    # Subtle glowing horizontal pixel separator behind left edge? No, keep vector divider crisp.
    # Add cute little pixel constellation dots near x=206..234, y=28..62
    constellation = [(210, 44), (220, 36), (229, 48), (222, 58)]
    for i in range(len(constellation) - 1):
        x0, y0 = constellation[i]
        x1, y1 = constellation[i + 1]
        draw_line(base, x0, y0, x1, y1, (180, 140, 220, 45))
    for cx, cy in constellation:
        put_px(base, cx, cy, (255, 217, 226, 160))

    # 2. Right side moonlit window (x: 256..396, y: 10..78)
    wx, wy, ww, wh = 254, 10, 144, 68
    # Window outer frame shadow
    fill_rect(base, wx - 2, wy - 2, ww + 4, wh + 4, C_WIN_FRAME_DARK)
    # Window frame bevel
    stroke_rect(base, wx - 1, wy - 1, ww + 2, wh + 2, C_WIN_FRAME_HI)
    stroke_rect(base, wx, wy, ww, wh, C_WIN_FRAME)

    # Sky inside window
    ix, iy, iw, ih = wx + 3, wy + 3, ww - 6, wh - 6
    draw_dither_gradient_rect(
        base,
        ix,
        iy,
        iw,
        ih,
        [hex_rgba("#0c0820"), hex_rgba("#180f33"), hex_rgba("#2b1745"), hex_rgba("#452154")],
    )
    # Soft moon halo inside window
    draw_radial_glow(base, 368, 28, 34, 24, (255, 214, 232), 55, dither=True)
    # Crescent moon
    draw_sprite(
        base,
        362,
        20,
        MOON_FILLED,
        {"#": C_CREAM},
    )
    # Soft lavender/pink shade on bottom-right edge of moon
    put_px(base, 366, 20, C_PINK_LIGHT)
    put_px(base, 365, 21, C_PINK_LIGHT)
    put_px(base, 363, 27, C_PINK_LIGHT)
    put_px(base, 364, 28, C_PINK_LIGHT)

    # Distant soft pixel skyline / hills inside window bottom
    hill_heights = [
        (0, 12, 8), (12, 16, 12), (28, 10, 7), (38, 18, 14), (56, 14, 9),
        (70, 22, 11), (92, 16, 8), (108, 12, 13), (120, 18, 9),
    ]
    for hx, hw, hh in hill_heights:
        fill_rect(base, ix + hx, iy + ih - hh, hw, hh, hex_rgba("#160e2a"))
        # tiny warm/pink distant window dots
        if hh >= 10:
            put_px(base, ix + hx + 3, iy + ih - hh + 3, (255, 182, 193, 180))
            put_px(base, ix + hx + hw - 4, iy + ih - hh + 6, (216, 180, 254, 150))
        if hh >= 13:
            put_px(base, ix + hx + 6, iy + ih - hh + 8, (255, 105, 180, 160))

    # Drifting soft lavender-pink fog wisps over hills
    for fx, fy, fw in [(260, 62, 22), (294, 59, 30), (344, 61, 28), (370, 65, 20)]:
        fill_rect(base, fx, fy, fw, 2, (216, 180, 254, 38))
        fill_rect(base, fx + 4, fy - 1, fw - 8, 1, (255, 182, 193, 30))

    # Window static twinkling stars
    win_stars = [
        (264, 21, C_CREAM), (275, 31, C_LAV), (289, 18, C_PINK_LIGHT),
        (312, 24, C_CREAM), (334, 19, C_LAV), (346, 36, C_PINK),
        (382, 41, C_LAV), (268, 44, C_PINK_LIGHT),
    ]
    for sx, sy, sc in win_stars:
        put_px(base, sx, sy, (sc[0], sc[1], sc[2], 210))

    # Floating connected distributed system / microservice nodes inside window
    # Node coordinates: (cx, cy)
    nodes = [(274, 36), (308, 28), (338, 40)]
    draw_line(base, nodes[0][0], nodes[0][1], nodes[1][0], nodes[1][1], (125, 211, 252, 95))
    draw_line(base, nodes[1][0], nodes[1][1], nodes[2][0], nodes[2][1], (255, 182, 193, 105))
    for nx, ny in nodes:
        fill_rect(base, nx - 2, ny - 2, 5, 5, hex_rgba("#2b1c47"))
        stroke_rect(base, nx - 2, ny - 2, 5, 5, C_PINK)
        put_px(base, nx, ny, C_CREAM)

    # Window mullion crossbars (drawn over sky/fog so scene reads as viewed through window)
    fill_rect(base, wx + 49, wy + 2, 2, wh - 4, C_WIN_FRAME)
    fill_rect(base, wx + 49, wy + 2, 1, wh - 4, C_WIN_FRAME_HI)
    fill_rect(base, wx + 95, wy + 2, 2, wh - 4, C_WIN_FRAME)
    fill_rect(base, wx + 95, wy + 2, 1, wh - 4, C_WIN_FRAME_HI)

    # Window sill
    fill_rect(base, wx - 4, wy + wh, ww + 8, 4, C_WIN_FRAME_HI)
    fill_rect(base, wx - 4, wy + wh + 1, ww + 8, 3, C_WIN_FRAME)
    fill_rect(base, wx - 4, wy + wh + 4, ww + 8, 2, C_WIN_FRAME_DARK)

    # 3. Workbench / Desk surface (x: 238..416, y: 102..144)
    # Soft gradient wall-to-desk shadow behind desk
    draw_dither_gradient_rect(base, 240, 86, 176, 16, [C_WALL_TOP, C_WALL_BOT])

    # Desk top horizontal plane (x: 238..416, y: 102..118)
    fill_rect(base, 238, 102, 178, 1, C_DESK_EDGE)
    draw_dither_gradient_rect(base, 238, 103, 178, 15, [C_DESK_TOP, C_DESK_MID])
    # Diagonal left side bevel of desk
    for i in range(16):
        put_px(base, 238 - i // 3, 102 + i, C_DESK_EDGE)

    # Soft pink monitor glow bounced across the desk top
    draw_radial_glow(base, 322, 104, 48, 12, (255, 105, 180), 80, dither=True)
    # Tiny moonlight pool on desk edge right
    draw_radial_glow(base, 384, 107, 24, 8, (216, 180, 254), 38, dither=True)

    # Desk front fascia (y: 118..144)
    fill_rect(base, 236, 118, 180, 2, C_DESK_EDGE)
    draw_dither_gradient_rect(base, 236, 120, 180, 24, [C_DESK_FRONT, C_DESK_SHADOW])
    # Drawer line & cute pixel pink knob
    fill_rect(base, 270, 126, 108, 1, C_DESK_TOP)
    fill_rect(base, 270, 126, 1, 14, C_DESK_TOP)
    fill_rect(base, 377, 126, 1, 14, C_DESK_TOP)
    fill_rect(base, 320, 132, 8, 2, C_PINK_MUTE)
    fill_rect(base, 321, 132, 6, 1, C_PINK)

    # Subtle pink edge accent strip along front of desk
    fill_rect(base, 240, 118, 174, 1, (255, 182, 193, 95))

    # 4. Left Desk Object: IoT Microcontroller / Sensor Board (x: 249..279, y: 100..113)
    # Contact shadow
    fill_rect(base, 248, 112, 33, 2, (12, 6, 20, 130))
    # Gold header pins
    for px in range(251, 277, 3):
        fill_rect(base, px, 110, 1, 2, C_GOLD)
        fill_rect(base, px, 100, 1, 1, C_GOLD)
    # PCB body
    fill_rect(base, 249, 101, 30, 9, C_PCB)
    fill_rect(base, 249, 101, 30, 1, C_PCB_HI)
    stroke_rect(base, 249, 101, 30, 9, hex_rgba("#122624"))
    # Chip in center
    fill_rect(base, 258, 103, 9, 5, hex_rgba("#1d1a26"))
    fill_rect(base, 259, 104, 7, 1, hex_rgba("#383147"))
    # Tiny metallic USB port on left
    fill_rect(base, 247, 103, 3, 5, hex_rgba("#9ca3af"))
    put_px(base, 247, 103, hex_rgba("#e5e7eb"))
    # Tiny antenna stub
    fill_rect(base, 274, 93, 1, 8, hex_rgba("#b6aecb"))
    put_px(base, 274, 92, C_PINK_LIGHT)
    # Copper traces
    fill_rect(base, 252, 105, 5, 1, C_GOLD)
    fill_rect(base, 268, 105, 5, 1, C_GOLD)
    # Tiny LED base (animated pulse overlaid)
    put_px(base, 271, 103, C_PINK_DEEP)

    # 5. Center Hero Object: Retro Pixel Monitor (x: 288..356, y: 50..102)
    mx, my, mw, mh = 288, 50, 68, 48
    # Soft backlight halo behind monitor
    draw_radial_glow(base, mx + mw / 2, my + mh / 2, 48, 34, (255, 105, 180), 46, dither=True)
    # Monitor stand shadow
    fill_rect(base, 302, 104, 40, 3, (12, 6, 20, 145))
    # Stand neck & base
    fill_rect(base, 316, 97, 12, 5, C_MONITOR_DARK)
    fill_rect(base, 317, 97, 10, 4, C_MONITOR_CASE)
    fill_rect(base, 306, 101, 32, 3, C_MONITOR_CASE)
    fill_rect(base, 307, 101, 30, 1, C_MONITOR_HI)
    # Monitor outer casing
    fill_rect(base, mx, my, mw, mh, C_MONITOR_DARK)
    fill_rect(base, mx + 1, my + 1, mw - 2, mh - 2, C_MONITOR_CASE)
    # Top/left rim highlight
    fill_rect(base, mx + 1, my + 1, mw - 2, 1, C_MONITOR_HI)
    fill_rect(base, mx + 1, my + 1, 1, mh - 2, C_MONITOR_HI)
    # Cute little pink sticker/accent bar on monitor top-left corner
    fill_rect(base, mx + 4, my + 2, 6, 1, C_PINK_HOT)
    # Power LED on bottom right bezel
    put_px(base, mx + mw - 6, my + mh - 3, C_PINK)
    put_px(base, mx + mw - 9, my + mh - 3, C_LAV)

    # Inner CRT Screen (x: 292..352, y: 54..92)
    sx, sy, sw, sh = mx + 4, my + 4, mw - 8, mh - 10
    fill_rect(base, sx, sy, sw, sh, C_SCREEN_BG)
    # Subtle CRT scanlines
    for y in range(sy, sy + sh, 2):
        fill_rect(base, sx, y, sw, 1, C_SCREEN_SCAN)
    # Top screen glass glint
    fill_rect(base, sx + 1, sy + 1, sw - 2, 1, (255, 217, 226, 26))
    # Tiny window title bar dots inside screen
    put_px(base, sx + 3, sy + 3, C_PINK_DEEP)
    put_px(base, sx + 6, sy + 3, C_PINK)
    put_px(base, sx + 9, sy + 3, C_LAV)
    fill_rect(base, sx + 1, sy + 6, sw - 2, 1, hex_rgba("#2f1f4a"))
    # Stylized pixel code lines inside screen
    code_lines = [
        (sy + 10, [(0, 6, C_PINK_HOT), (8, 12, C_CREAM), (22, 6, C_LAV)]),
        (sy + 14, [(2, 8, C_CYAN), (12, 14, C_PINK_LIGHT)]),
        (sy + 18, [(2, 6, C_PINK), (10, 10, C_MINT), (22, 8, C_CREAM)]),
        (sy + 22, [(2, 12, C_LAV), (16, 10, C_PINK_HOT)]),
        (sy + 26, [(0, 5, C_PINK_HOT), (7, 9, C_CYAN)]),
        (sy + 31, [(0, 3, C_PINK)]),  # prompt >
    ]
    for ly, segs in code_lines:
        for lx, lw, lc in segs:
            fill_rect(base, sx + 4 + lx, ly, lw, 2, lc)
    # Tiny glowing heart badge in right side of monitor screen
    draw_sprite(
        base,
        sx + sw - 13,
        sy + 13,
        HEART_7,
        {"#": C_PINK_HOT},
    )
    put_px(base, sx + sw - 12, sy + 14, C_PINK_LIGHT)

    # 6. Keyboard in front of monitor (x: 292..352, y: 106..113)
    fill_rect(base, 291, 112, 62, 2, (12, 6, 20, 145))
    fill_rect(base, 292, 107, 60, 6, C_MONITOR_DARK)
    fill_rect(base, 293, 106, 58, 5, C_MONITOR_CASE)
    # Pink backlit keycaps (2 rows)
    for kx in range(295, 349, 4):
        fill_rect(base, kx, 107, 3, 1, C_PINK_LIGHT if kx % 8 == 3 else C_LAV)
        if 307 <= kx <= 335:
            continue
        fill_rect(base, kx, 109, 3, 1, C_PINK)
    # Spacebar
    fill_rect(base, 308, 109, 26, 1, C_PINK_HOT)

    # 7. Cute Soft-Pink Ceramic Mug (x: 365..381, y: 95..112)
    fill_rect(base, 364, 111, 18, 2, (12, 6, 20, 130))
    # Handle
    fill_rect(base, 379, 98, 3, 1, C_PINK_HI := C_PINK_LIGHT)
    fill_rect(base, 381, 99, 1, 7, C_PINK)
    fill_rect(base, 379, 106, 3, 1, C_PINK_MUTE)
    # Mug body
    fill_rect(base, 365, 96, 14, 15, C_PINK)
    fill_rect(base, 365, 96, 2, 15, C_PINK_HI)
    fill_rect(base, 376, 96, 3, 15, C_POT_DARK)
    fill_rect(base, 366, 110, 12, 1, C_POT_DARK)
    # Rim & dark coffee/tea inside
    fill_rect(base, 365, 95, 14, 2, C_CREAM)
    fill_rect(base, 366, 96, 12, 1, hex_rgba("#523244"))
    # Tiny heart decal on mug
    draw_sprite(base, 369, 101, HEART_5, {"#": C_CREAM})

    # 8. Cute Potted Pixel Sprout (x: 389..406, y: 88..112)
    fill_rect(base, 389, 111, 16, 2, (12, 6, 20, 130))
    # Pot body (soft pink/terracotta)
    fill_rect(base, 391, 101, 12, 10, C_POT)
    fill_rect(base, 392, 101, 2, 10, C_POT_HI)
    fill_rect(base, 400, 101, 3, 10, C_POT_DARK)
    fill_rect(base, 392, 110, 10, 1, C_POT_DARK)
    # Pot rim
    fill_rect(base, 390, 99, 14, 3, C_POT)
    fill_rect(base, 390, 99, 14, 1, C_POT_HI)
    fill_rect(base, 391, 102, 12, 1, C_POT_DARK)
    # Soil
    fill_rect(base, 392, 99, 10, 1, hex_rgba("#3d222e"))
    # Sprout stem & leaves
    fill_rect(base, 396, 91, 2, 8, C_GREEN_DARK)
    fill_rect(base, 396, 91, 1, 7, C_GREEN)
    # Left leaf
    fill_rect(base, 391, 90, 5, 2, C_GREEN)
    fill_rect(base, 392, 89, 3, 1, C_MINT)
    put_px(base, 390, 91, C_GREEN_DARK)
    put_px(base, 393, 92, C_GREEN_DARK)
    # Right leaf
    fill_rect(base, 398, 92, 5, 2, C_GREEN)
    fill_rect(base, 399, 91, 3, 1, C_MINT)
    put_px(base, 403, 93, C_GREEN_DARK)
    put_px(base, 400, 94, C_GREEN_DARK)
    # Cute tiny pink flower bud on top
    put_px(base, 396, 89, C_PINK_HOT)
    put_px(base, 397, 89, C_PINK_LIGHT)
    put_px(base, 396, 88, C_PINK_LIGHT)

    # 9. Left-side pixel heart beside "hi, I'm Samara" (positioned cleanly after text)
    # "hi, I'm Samara" at x=18, font-size=18, bold -> ends around x=142..145
    # Draw crisp glowing pixel heart at x=149, y=56
    draw_radial_glow(base, 153, 60, 11, 9, (255, 105, 180), 55, dither=True)
    draw_sprite(
        base,
        149,
        56,
        HEART_9,
        {"#": C_PINK_HOT},
    )
    # Cute highlight pixels on the heart
    put_px(base, 151, 57, C_CREAM)
    put_px(base, 150, 58, C_PINK_LIGHT)
    put_px(base, 152, 62, C_PINK_DEEP)
    put_px(base, 153, 63, C_PINK_DEEP)

    # -----------------------------------------------------------------------
    # Build 8 Animation Overlay Frames
    # -----------------------------------------------------------------------
    frames: List[Image.Image] = []
    steam_paths = [
        [(370, 93), (369, 91), (370, 89), (371, 87), (370, 85), (371, 83)],
        [(371, 92), (370, 90), (369, 88), (370, 86), (372, 84), (371, 82)],
    ]
    twinkles = [
        (42, 10, 0), (118, 11, 2), (198, 20, 4), (264, 21, 1),
        (289, 18, 3), (334, 19, 5), (382, 41, 6), (220, 36, 7),
    ]

    for fi in range(8):
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))

        # A. Blinking terminal cursor inside monitor
        if fi in (0, 1, 2, 3):
            fill_rect(ov, sx + 9, sy + 30, 4, 4, C_PINK_LIGHT)
        else:
            fill_rect(ov, sx + 9, sy + 33, 4, 1, (255, 182, 193, 90))

        # B. Pulsing monitor heart glow
        if fi in (0, 1, 4, 5):
            put_px(ov, sx + sw - 12, sy + 14, C_CREAM)
            put_px(ov, sx + sw - 9, sy + 14, C_PINK_LIGHT)
        else:
            put_px(ov, sx + sw - 12, sy + 14, C_PINK_LIGHT)

        # C. Left greeting pixel heart subtle sparkle
        if fi in (0, 1, 7):
            put_px(ov, 147, 54, C_CREAM)
            put_px(ov, 160, 56, C_PINK_LIGHT)
        elif fi in (2, 3):
            put_px(ov, 160, 55, C_CREAM)
            put_px(ov, 148, 62, C_PINK_LIGHT)
        elif fi in (4, 5):
            put_px(ov, 158, 63, C_PINK_LIGHT)
            put_px(ov, 146, 56, C_PINK)

        # D. IoT blinking LED + rising wireless signal arcs
        if fi % 4 in (0, 1):
            put_px(ov, 271, 103, C_PINK_LIGHT)
            draw_radial_glow(ov, 271, 103, 4, 4, (255, 20, 147), 120, dither=False)
        else:
            put_px(ov, 271, 103, C_PINK_DEEP)

        # Wireless signal arcs above antenna (274, 92)
        wave_step = fi % 4
        if wave_step >= 1:
            # inner arc
            for dx, dy in [(-2, -1), (-1, -2), (0, -2), (1, -2), (2, -1)]:
                put_px(ov, 274 + dx, 91 + dy, (255, 182, 193, 210 if wave_step == 1 else 130))
        if wave_step >= 2:
            # middle arc
            for dx, dy in [(-4, -2), (-3, -3), (-1, -4), (0, -4), (1, -4), (3, -3), (4, -2)]:
                put_px(ov, 274 + dx, 91 + dy, (255, 105, 180, 210 if wave_step == 2 else 115))
        if wave_step == 3:
            # outer arc
            for dx, dy in [(-6, -3), (-4, -5), (-2, -6), (0, -6), (2, -6), (4, -5), (6, -3)]:
                put_px(ov, 274 + dx, 91 + dy, (216, 180, 254, 180))

        # E. Data packet travelling between distributed nodes in the window
        seg_t = (fi % 4) / 3.0
        if fi < 4:
            p0, p1 = nodes[0], nodes[1]
            pk_col = C_CYAN
        else:
            p0, p1 = nodes[1], nodes[2]
            pk_col = C_PINK_LIGHT
        px = int(round(p0[0] + (p1[0] - p0[0]) * seg_t))
        py = int(round(p0[1] + (p1[1] - p0[1]) * seg_t))
        put_px(ov, px, py, C_CREAM)
        put_px(ov, px - 1, py, (pk_col[0], pk_col[1], pk_col[2], 180))
        put_px(ov, px + 1, py, (pk_col[0], pk_col[1], pk_col[2], 180))

        # Highlight active node
        active_node = nodes[0] if fi in (0, 7) else (nodes[1] if fi in (3, 4) else (nodes[2] if fi in (5, 6) else None))
        if active_node:
            put_px(ov, active_node[0], active_node[1], C_PINK_LIGHT)
            stroke_rect(ov, active_node[0] - 2, active_node[1] - 2, 5, 5, C_CREAM)

        # F. Rising pixel steam from pink mug
        for p_idx, path in enumerate(steam_paths):
            offset = (fi + p_idx * 3) % len(path)
            for k in range(3):
                idx = (offset + k) % len(path)
                sx_p, sy_p = path[idx]
                alpha = 185 - k * 45 if idx > 0 else 120
                put_px(ov, sx_p + (1 if p_idx == 1 else 0), sy_p, (255, 240, 248, max(50, alpha)))

        # G. Twinkling stars
        for tx, ty, phase in twinkles:
            if (fi - phase) % 8 in (0, 1):
                put_px(ov, tx, ty, C_CREAM)
                put_px(ov, tx - 1, ty, (255, 217, 226, 130))
                put_px(ov, tx + 1, ty, (255, 217, 226, 130))
                put_px(ov, tx, ty - 1, (216, 180, 254, 130))
                put_px(ov, tx, ty + 1, (216, 180, 254, 130))

        # H. Tiny drifting pixel sparkle near monitor/sprout
        sp_pos = [(359, 86), (360, 84), (361, 82), (360, 80), (397, 84), (398, 82), (399, 80), (397, 79)]
        sx_sp, sy_sp = sp_pos[fi]
        put_px(ov, sx_sp, sy_sp, (255, 217, 226, 220))

        frames.append(ov)

    overlay_svg = (
        '<text x="18" y="34" fill="#d8b4cc" font-size="4.6" font-weight="600" '
        'class="mono" letter-spacing="0.65">SAMARA FERREIRA · COMPUTER ENGINEERING @ UEFS</text>'
        '<text x="18" y="66" fill="#fff5fa" font-size="18" font-weight="700" '
        'letter-spacing="-0.3">hi, I&#39;m Samara</text>'
        '<text x="18" y="85" fill="#ffb6c1" font-size="7.6" font-weight="500">'
        'Welcome to my GitHub profile! :)</text>'
        '<line x1="18" y1="98" x2="196" y2="98" stroke="#ff69b4" stroke-opacity="0.38" stroke-width="0.6"/>'
        '<text x="18" y="112" fill="#d6c8e6" font-size="4.6" class="mono" letter-spacing="0.1">'
        'Focus: Distributed Systems · Microservices · OCR &amp; Automation</text>'
        '<text x="18" y="124" fill="#c9bcd9" font-size="4.6" class="mono" letter-spacing="0.1">'
        'Interests: Full-Stack Web · IoT · Data Mining · Cybersecurity</text>'
    )
    return base, frames, overlay_svg


def draw_footer() -> Tuple[Image.Image, List[Image.Image], str]:
    W, H = 416, 42
    base = Image.new("RGBA", (W, H), (0, 0, 0, 255))

    draw_dither_gradient_rect(base, 0, 0, W, H, [hex_rgba("#0d0a1a"), hex_rgba("#19112b"), hex_rgba("#231636")])
    # Soft right glow echoing the hero desk
    draw_radial_glow(base, 366, 26, 62, 26, (255, 105, 180), 48, dither=True)
    draw_radial_glow(base, 34, 18, 45, 22, (216, 180, 254), 18, dither=True)

    # Moonlit workbench edge along the bottom
    fill_rect(base, 0, 34, W, 1, C_DESK_EDGE)
    fill_rect(base, 0, 35, W, 7, C_DESK_TOP)
    fill_rect(base, 0, 39, W, 3, C_DESK_SHADOW)
    fill_rect(base, 292, 34, 124, 1, (255, 182, 193, 145))

    # Sparse stars along upper sky
    for sx, sy in [(248, 8), (272, 14), (296, 7), (318, 12), (336, 9), (382, 11), (404, 7)]:
        put_px(base, sx, sy, (216, 180, 254, 165))

    # Tiny workbench props on the right (x: 344..404)
    # Mini IoT LED node
    fill_rect(base, 340, 29, 14, 5, C_PCB)
    fill_rect(base, 340, 29, 14, 1, C_PCB_HI)
    fill_rect(base, 344, 30, 5, 3, hex_rgba("#1d1a26"))
    put_px(base, 351, 30, C_PINK_DEEP)

    # Tiny heart emblem floating softly above right desk
    draw_sprite(base, 365, 17, HEART_7, {"#": C_PINK_HOT})
    put_px(base, 366, 18, C_PINK_LIGHT)

    # Tiny potted sprout on the far right
    fill_rect(base, 386, 28, 10, 6, C_POT)
    fill_rect(base, 385, 27, 12, 2, C_POT_HI)
    fill_rect(base, 386, 29, 10, 1, C_POT_DARK)
    fill_rect(base, 390, 20, 2, 7, C_GREEN_DARK)
    fill_rect(base, 387, 19, 3, 2, C_GREEN)
    fill_rect(base, 392, 21, 3, 2, C_GREEN)
    put_px(base, 390, 18, C_PINK_LIGHT)

    frames: List[Image.Image] = []
    for fi in range(8):
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        # Blinking LED
        if fi in (0, 1, 4, 5):
            put_px(ov, 351, 30, C_CREAM)
            draw_radial_glow(ov, 351, 30, 3, 3, (255, 20, 147), 120, dither=False)
        # Heart pulse sparkle
        if fi in (0, 1, 7):
            put_px(ov, 366, 18, C_CREAM)
            put_px(ov, 374, 15, C_PINK_LIGHT)
        elif fi in (3, 4):
            put_px(ov, 362, 16, C_LAV)
        # Twinkling stars
        star_seq = [(248, 8), (296, 7), (336, 9), (382, 11)]
        sx, sy = star_seq[fi % len(star_seq)]
        put_px(ov, sx, sy, C_CREAM)
        put_px(ov, sx - 1, sy, (255, 217, 226, 130))
        put_px(ov, sx + 1, sy, (255, 217, 226, 130))
        put_px(ov, sx, sy - 1, (216, 180, 254, 130))
        put_px(ov, sx, sy + 1, (216, 180, 254, 130))
        # Gentle floating sparkle
        fx_pos = [(377, 22), (378, 20), (379, 18), (378, 16), (359, 22), (358, 20), (357, 18), (358, 16)]
        put_px(ov, fx_pos[fi][0], fx_pos[fi][1], C_PINK_LIGHT)
        frames.append(ov)

    overlay_svg = (
        '<text x="14" y="15" fill="#d8b4cc" font-size="4.6" font-weight="600" '
        'class="mono" letter-spacing="0.65">SAMARA FERREIRA</text>'
        '<text x="14" y="26.5" fill="#fff5fa" font-size="6.8" font-weight="500">'
        'Computer Engineering · UEFS · Distributed Systems · Web &amp; Security</text>'
    )
    return base, frames, overlay_svg


# ---------------------------------------------------------------------------
# Social Link Cards (140 x 32 pixel canvas)
# ---------------------------------------------------------------------------
def build_link_card(
    kind: str,
    title: str,
    subtitle: str,
    accent_hex: str,
    icon_rows: Sequence[str],
    icon_pal: Dict[str, Color],
) -> Tuple[Image.Image, List[Image.Image], str]:
    W, H = 140, 32
    accent = hex_rgba(accent_hex)
    base = Image.new("RGBA", (W, H), (0, 0, 0, 255))
    draw_dither_gradient_rect(base, 0, 0, W, H, [hex_rgba("#120e21"), hex_rgba("#1b132b")])
    draw_radial_glow(base, 18, 16, 22, 18, accent[:3], 42, dither=True)

    # Pixel-art mini vignette box on left (x: 5..27, y: 5..27)
    fill_rect(base, 5, 5, 22, 22, hex_rgba("#0d0919"))
    stroke_rect(base, 5, 5, 22, 22, (accent[0], accent[1], accent[2], 120))
    # Subtle divider line glow inside bottom of card
    fill_rect(base, 1, 30, W - 2, 1, (accent[0], accent[1], accent[2], 32))

    # Draw 10x10 or 12x12 sprite centered in box
    sh = len(icon_rows)
    sw = len(icon_rows[0])
    ox = 5 + (22 - sw) // 2
    oy = 5 + (22 - sh) // 2 + (2 if kind == "gmail" else 0)
    draw_sprite(base, ox, oy, icon_rows, icon_pal)

    frames: List[Image.Image] = []
    for fi in range(4):
        ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if kind == "instagram":
            # Animated camera lens glint + flash dot cleanly inside frame
            if fi == 0:
                put_px(ov, ox + 5, oy + 4, C_CREAM)
                put_px(ov, ox + 8, oy + 2, C_PINK_LIGHT)
            elif fi == 1:
                put_px(ov, ox + 6, oy + 4, C_CREAM)
                put_px(ov, ox + 8, oy + 2, C_PINK_HOT)
            elif fi == 2:
                put_px(ov, ox + 6, oy + 5, C_PINK_LIGHT)
                put_px(ov, ox + 8, oy + 2, C_PINK_LIGHT)
            else:
                put_px(ov, ox + 5, oy + 5, C_CREAM)
                put_px(ov, ox + 8, oy + 2, C_CREAM)
        elif kind == "linkedin":
            # Subtle shimmer dot orbiting corner of the badge without touching "in"
            corners = [(ox + 1, oy + 1), (ox + sw - 2, oy + 1), (ox + sw - 2, oy + sh - 2), (ox + 1, oy + sh - 2)]
            cx_s, cy_s = corners[fi]
            put_px(ov, cx_s, cy_s, C_CREAM)
            put_px(ov, ox + 5, oy + 1, (255, 245, 250, 90 if fi % 2 == 0 else 40))
        elif kind == "gmail":
            # Tiny floating pink pixel heart cleanly above envelope
            hy = [oy - 4, oy - 5, oy - 6, oy - 5][fi]
            hx = ox + 4
            if hy >= 6:
                put_px(ov, hx, hy, C_PINK_HOT)
                put_px(ov, hx + 2, hy, C_PINK_HOT)
                put_px(ov, hx, hy + 1, C_PINK_HOT)
                put_px(ov, hx + 1, hy + 1, C_PINK_LIGHT)
                put_px(ov, hx + 2, hy + 1, C_PINK_HOT)
                put_px(ov, hx + 1, hy + 2, C_PINK_HOT)
            if fi in (0, 1):
                put_px(ov, ox + 6, oy + 4, C_CREAM)
        frames.append(ov)

    sub_size = "4.8" if len(subtitle) > 18 else "5.3"
    overlay_svg = (
        f'<text x="34" y="14" fill="#fff5fa" font-size="7.8" font-weight="600">{escape(title)}</text>'
        f'<text x="34" y="23" fill="#c9bcd9" font-size="{sub_size}" font-weight="400">{escape(subtitle)}</text>'
        f'<path d="M124.5 16h6.5m-2.3-2.3 2.3 2.3-2.3 2.3" fill="none" '
        f'stroke="{accent_hex}" stroke-width="0.9" stroke-linecap="round" stroke-linejoin="round"/>'
    )
    return base, frames, overlay_svg


# ---------------------------------------------------------------------------
# Toolkit Pills (132 x 40 matching skulitom/skulitom/assets/toolkit/v1/*.svg)
# ---------------------------------------------------------------------------
# Each icon is a 10x10 pixel art grid rendered into the 20x20 icon slot (2x2 px cells)
TOOLKIT_ICONS: Dict[str, Tuple[str, str, List[str], Dict[str, str]]] = {
    "python": (
        "PYTHON",
        "#f6d477",
        [
            "..####....",
            ".##.##....",
            ".######...",
            "####.####.",
            "##.#####..",
            "..#####.##",
            ".####.####",
            "...######.",
            "....##.##.",
            "....####..",
        ],
        {"#": "#f6d477"},
    ),
    "c": (
        "C",
        "#7dd3fc",
        [
            "...#####..",
            "..##...##.",
            ".##.....#.",
            ".##.......",
            ".##.......",
            ".##.......",
            ".##.......",
            ".##.....#.",
            "..##...##.",
            "...#####..",
        ],
        {"#": "#7dd3fc"},
    ),
    "java": (
        "JAVA",
        "#fb923c",
        [
            "...#..#...",
            "..#..#....",
            "...#..#...",
            ".######...",
            ".######.##",
            ".######..#",
            ".######.##",
            "..####....",
            ".########.",
            "..######..",
        ],
        {"#": "#fb923c"},
    ),
    "typescript": (
        "TYPESCRIPT",
        "#60a5fa",
        [
            "##########",
            "##########",
            "##...#####",
            "#.#.##.###",
            "##.###.###",
            "##.###.###",
            "##.###..##",
            "##.######.",
            "##.####..#",
            "##########",
        ],
        {"#": "#60a5fa"},
    ),
    "go": (
        "GO",
        "#67e8f9",
        [
            "..###..##.",
            ".#...#.#.#",
            ".#..#..#.#",
            ".#...#.#.#",
            "..###..##.",
            "..........",
            "..##..##..",
            ".####.###.",
            "..##..##..",
            "..........",
        ],
        {"#": "#67e8f9"},
    ),
    "assembly": (
        "ASSEMBLY",
        "#d8b4fe",
        [
            "..#.#.#.#.",
            ".########.",
            "#.##..##.#",
            ".#..##..#.",
            "#.##..##.#",
            ".#..##..#.",
            "#.##..##.#",
            ".#..##..#.",
            ".########.",
            "..#.#.#.#.",
        ],
        {"#": "#d8b4fe"},
    ),
    "nodejs": (
        "NODE.JS",
        "#86efac",
        [
            "....##....",
            "..######..",
            ".##....##.",
            "##..##..##",
            "##.#..#.##",
            "##.#..#.##",
            "##..##..##",
            ".##....##.",
            "..######..",
            "....##....",
        ],
        {"#": "#86efac"},
    ),
    "flask": (
        "FLASK",
        "#ffb6c1",
        [
            "...####...",
            "....##....",
            "....##....",
            "...####...",
            "...#..#...",
            "..#....#..",
            ".#..##..#.",
            "#..####..#",
            "#.######.#",
            ".########.",
        ],
        {"#": "#ffb6c1"},
    ),
    "express": (
        "EXPRESS",
        "#c4b5fd",
        [
            "..........",
            ".####.....",
            ".#........",
            ".###..#..#",
            ".#.....##.",
            ".####..##.",
            "......#..#",
            ".....#....",
            "..........",
            "..........",
        ],
        {"#": "#c4b5fd"},
    ),
    "react": (
        "REACT",
        "#7dd3fc",
        [
            "..#....#..",
            ".#.#..#.#.",
            ".#..##..#.",
            "#..####..#",
            ".#.#..#.#.",
            ".#.#..#.#.",
            "#..####..#",
            ".#..##..#.",
            ".#.#..#.#.",
            "..#....#..",
        ],
        {"#": "#7dd3fc"},
    ),
    "tailwind": (
        "TAILWIND",
        "#5eead4",
        [
            "...###....",
            "..##.##...",
            ".##...##.#",
            "........#.",
            "..........",
            ".###......",
            "##.##...#.",
            "#...##.##.",
            ".....###..",
            "..........",
        ],
        {"#": "#5eead4"},
    ),
    "mysql": (
        "MYSQL",
        "#5eead4",
        [
            "..######..",
            ".#......#.",
            "..######..",
            ".#......#.",
            "..######..",
            ".#......#.",
            "..######..",
            ".#......#.",
            "..######..",
            "...####...",
        ],
        {"#": "#5eead4"},
    ),
    "mongodb": (
        "MONGODB",
        "#86efac",
        [
            "....##....",
            "...####...",
            "..######..",
            ".###.###..",
            ".###.###..",
            ".###.###..",
            "..##.##...",
            "...###....",
            "....#.....",
            "....#.....",
        ],
        {"#": "#86efac"},
    ),
    "vscode": (
        "VS CODE",
        "#7dd3fc",
        [
            "......###.",
            ".....####.",
            "#...##.##.",
            ".#.##..##.",
            "..##...##.",
            "..##...##.",
            ".#.##..##.",
            "#...##.##.",
            ".....####.",
            "......###.",
        ],
        {"#": "#7dd3fc"},
    ),
    "intellij": (
        "INTELLIJ",
        "#ff69b4",
        [
            "##########",
            "#........#",
            "#.##..##.#",
            "#..#...#.#",
            "#..#...#.#",
            "#..#.#.#.#",
            "#.##..##.#",
            "#........#",
            "#.####...#",
            "##########",
        ],
        {"#": "#ff69b4"},
    ),
    "latex": (
        "LATEX",
        "#d8b4fe",
        [
            ".#...#..#.",
            ".#....##..",
            ".#....##..",
            ".#...#..#.",
            ".###......",
            ".....###..",
            ".#...#.#..",
            ".#.#.###..",
            ".###.#.#..",
            "..........",
        ],
        {"#": "#d8b4fe"},
    ),
    "figma": (
        "FIGMA",
        "#ffb6c1",
        [
            "..###.###.",
            "..#.#.#.#.",
            "..###.###.",
            "..###.###.",
            "..#.#.#.#.",
            "..###.###.",
            "..###.....",
            "..#.#.....",
            "..###.....",
            "..........",
        ],
        {"#": "#ffb6c1"},
    ),
    "git": (
        "GIT",
        "#fda4af",
        [
            "....##....",
            "...####...",
            "..##.#.#..",
            ".###.#.##.",
            "####.#.###",
            "###.###.##",
            ".####.#.#.",
            "..######..",
            "...####...",
            "....##....",
        ],
        {"#": "#fda4af"},
    ),
    "javascript": (
        "JAVASCRIPT",
        "#facc15",
        [
            "##########",
            "##########",
            "##########",
            "###.##...#",
            "###.#.####",
            "###.##..##",
            "#.#.####.#",
            "##.##...##",
            "##########",
            "##########",
        ],
        {"#": "#facc15"},
    ),
    "django": (
        "DJANGO",
        "#4ade80",
        [
            "....##....",
            "....##..##",
            ".#####..##",
            "##..##....",
            "##..##..##",
            "##..##..##",
            "##..##..##",
            ".#####..##",
            "........##",
            "......###.",
        ],
        {"#": "#4ade80"},
    ),
    "grpc": (
        "gRPC",
        "#67e8f9",
        [
            "..........",
            "......#...",
            ".#######..",
            "......#...",
            "..........",
            "...#......",
            "..#######.",
            "...#......",
            "..........",
            "..........",
        ],
        {"#": "#67e8f9"},
    ),
    "docker": (
        "DOCKER",
        "#60a5fa",
        [
            "....#.#...",
            "..#.#.#...",
            ".##.#.#...",
            "........#.",
            "########.#",
            "#.######.#",
            "##########",
            ".########.",
            "..######..",
            "..........",
        ],
        {"#": "#60a5fa"},
    ),
    "rabbitmq": (
        "RABBITMQ",
        "#fb923c",
        [
            ".##..##...",
            ".##..##...",
            ".##..##...",
            ".######...",
            ".#######..",
            ".######.#.",
            ".######.#.",
            ".########.",
            ".########.",
            "..######..",
        ],
        {"#": "#fb923c"},
    ),
    "linux": (
        "LINUX",
        "#fde68a",
        [
            "...####...",
            "..######..",
            "..#.##.#..",
            "..######..",
            "..#o##o#..",
            ".##oooo##.",
            "##o####o##",
            "##oooooo##",
            ".###..###.",
            "..##..##..",
        ],
        {"#": "#fde68a", "o": "#fb923c"},
    ),
}


def build_toolkit_svg(key: str) -> str:
    label, color, rows, cmap = TOOLKIT_ICONS[key]
    if len(label) >= 10:
        font_size = "9.5"
    elif len(label) >= 8:
        font_size = "10"
    else:
        font_size = "10.5"

    rects = []
    # 10x10 grid rendered at 2x2 units inside (x=11..31, y=10..30)
    for ry, row in enumerate(rows):
        for rx, ch in enumerate(row):
            c = cmap.get(ch)
            if c:
                rects.append(f'<rect x="{11 + rx * 2}" y="{10 + ry * 2}" width="2" height="2" fill="{c}"/>')

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="132" height="40" viewBox="0 0 132 40" '
        f'role="img" aria-label="{escape(label)}">'
        f"<title>{escape(label)}</title>"
        f'<defs><clipPath id="pill"><rect x="1" y="4" width="130" height="32" rx="10"/></clipPath></defs>'
        f'<g clip-path="url(#pill)">'
        f'<rect x="1" y="4" width="130" height="32" fill="#120f1e"/>'
        f'<rect x="40" y="4" width="91" height="32" fill="{color}" fill-opacity=".16"/>'
        f'<path d="M40 5 V35" stroke="{color}" stroke-opacity=".26"/>'
        f"</g>"
        f'<rect x="1" y="4" width="130" height="32" rx="10" fill="none" stroke="{color}" stroke-opacity=".48"/>'
        f'<g shape-rendering="crispEdges">{"".join(rects)}</g>'
        f'<text x="85" y="24" text-anchor="middle" font-family="\'Segoe UI\',Arial,sans-serif" '
        f'font-size="{font_size}" font-weight="700" letter-spacing=".7" fill="#fff5fa">{escape(label)}</text>'
        f"</svg>\n"
    )


# ---------------------------------------------------------------------------
# Debug raster preview renderer (to visually inspect with read_file)
# ---------------------------------------------------------------------------
def _load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    candidates = []
    if mono:
        candidates = ["C:/Windows/Fonts/consolab.ttf" if bold else "C:/Windows/Fonts/consola.ttf"]
    else:
        candidates = ["C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf"]
    candidates.append("C:/Windows/Fonts/arial.ttf")
    for p in candidates:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def save_debug_preview_hero(base: Image.Image, frame0: Image.Image) -> None:
    comp = Image.alpha_composite(base, frame0).resize((base.width * 2, base.height * 2), Image.Resampling.NEAREST)
    d = ImageDraw.Draw(comp)
    d.text((36, 56), "SAMARA FERREIRA · COMPUTER ENGINEERING @ UEFS", font=_load_font(9, True, True), fill="#d8b4cc")
    d.text((36, 94), "hi, I'm Samara", font=_load_font(36, True, False), fill="#fff5fa")
    d.text((36, 152), "Welcome to my GitHub profile! :)", font=_load_font(15, False, False), fill="#ffb6c1")
    d.line([(36, 196), (392, 196)], fill="#ff69b4", width=1)
    d.text((36, 214), "Focus: Distributed Systems · Microservices · OCR & Automation", font=_load_font(9, False, True), fill="#d6c8e6")
    d.text((36, 238), "Interests: Full-Stack Web · IoT · Data Mining · Cybersecurity", font=_load_font(9, False, True), fill="#c9bcd9")
    comp.save(DEBUG_DIR / "hero_preview.png")


def save_debug_preview_footer(base: Image.Image, frame0: Image.Image) -> None:
    comp = Image.alpha_composite(base, frame0).resize((base.width * 2, base.height * 2), Image.Resampling.NEAREST)
    d = ImageDraw.Draw(comp)
    d.text((28, 18), "SAMARA FERREIRA", font=_load_font(9, True, True), fill="#d8b4cc")
    d.text((28, 38), "Computer Engineering · UEFS · Distributed Systems · Web & Security", font=_load_font(14, False, False), fill="#fff5fa")
    comp.save(DEBUG_DIR / "footer_preview.png")


def save_debug_preview_link(name: str, base: Image.Image, frame0: Image.Image, title: str, sub: str) -> None:
    comp = Image.alpha_composite(base, frame0).resize((base.width * 2, base.height * 2), Image.Resampling.NEAREST)
    d = ImageDraw.Draw(comp)
    d.text((68, 14), title, font=_load_font(16, True, False), fill="#fff5fa")
    d.text((68, 36), sub, font=_load_font(11, False, False), fill="#c9bcd9")
    comp.save(DEBUG_DIR / f"link_{name}_preview.png")


def main() -> None:
    debug = "--debug" in sys.argv
    TOOLKIT_DIR.mkdir(parents=True, exist_ok=True)
    LINKS_DIR.mkdir(parents=True, exist_ok=True)
    if debug:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Hero
    hero_base, hero_frames, hero_ov = draw_hero()
    hero_svg = wrap_animated_svg(
        416, 144, 2, 8, "#ffb6c155",
        "Samara Ferreira — Computer Engineering @ UEFS",
        "Pixel art midnight desk scene: moonlit window with linked distributed system nodes, glowing monitor, IoT sensor board, pink mug with rising steam, and potted sprout.",
        hero_base, hero_frames, 2.4, hero_ov, anim_prefix="h", still=False,
    )
    hero_still = wrap_animated_svg(
        416, 144, 2, 8, "#ffb6c155",
        "Samara Ferreira — Computer Engineering @ UEFS",
        "Pixel art midnight desk scene: moonlit window with linked distributed system nodes, glowing monitor, IoT sensor board, pink mug with rising steam, and potted sprout.",
        hero_base, hero_frames, 2.4, hero_ov, anim_prefix="h", still=True,
    )
    (ASSETS / "hero.svg").write_text(hero_svg, encoding="utf-8")
    (ASSETS / "hero-still.svg").write_text(hero_still, encoding="utf-8")
    if debug:
        save_debug_preview_hero(hero_base, hero_frames[0])

    # 2. Footer
    foot_base, foot_frames, foot_ov = draw_footer()
    foot_svg = wrap_animated_svg(
        416, 42, 2, 8, "#ffb6c144",
        "Samara Ferreira",
        "Pixel art edge of a moonlit desk with blinking IoT node, pulsing pink heart, and tiny potted sprout.",
        foot_base, foot_frames, 2.4, foot_ov, anim_prefix="w", still=False,
    )
    foot_still = wrap_animated_svg(
        416, 42, 2, 8, "#ffb6c144",
        "Samara Ferreira",
        "Pixel art edge of a moonlit desk with blinking IoT node, pulsing pink heart, and tiny potted sprout.",
        foot_base, foot_frames, 2.4, foot_ov, anim_prefix="w", still=True,
    )
    (ASSETS / "footer.svg").write_text(foot_svg, encoding="utf-8")
    (ASSETS / "footer-still.svg").write_text(foot_still, encoding="utf-8")
    if debug:
        save_debug_preview_footer(foot_base, foot_frames[0])

    # 3. Social link cards
    ig_rows = [
        "..########..",
        ".#........#.",
        "#.......o..#",
        "#...####...#",
        "#..#....#..#",
        "#..#....#..#",
        "#..#....#..#",
        "#...####...#",
        ".#........#.",
        "..########..",
    ]
    ig_pal = {"#": C_PINK_HOT, "o": C_CREAM}

    li_rows = [
        ".##########.",
        "############",
        "##..########",
        "##..########",
        "##..##....##",
        "##..##.##.##",
        "##..##.##.##",
        "##..##.##.##",
        "############",
        ".##########.",
    ]
    li_pal = {"#": C_CYAN, ".": hex_rgba("#0d2238")}

    gm_rows = [
        ".##########.",
        "##..####..##",
        "#.##.##.##.#",
        "#..##..##..#",
        "#...####...#",
        "#..........#",
        "#..........#",
        ".##########.",
    ]
    gm_pal = {"#": C_PINK_LIGHT}

    link_specs = [
        ("linkedin", "LinkedIn", "Samara Ferreira", "#7dd3fc", li_rows, li_pal),
        ("gmail", "Email", "sferreira@ecomp.uefs.br", "#ffb6c1", gm_rows, gm_pal),
    ]
    for kind, title, sub, accent_hex, rows, pal in link_specs:
        l_base, l_frames, l_ov = build_link_card(kind, title, sub, accent_hex, rows, pal)
        svg = wrap_animated_svg(
            140, 32, 2, 6, f"{accent_hex}80",
            f"{title} — {sub}",
            f"Pixel art button linking to {title}.",
            l_base, l_frames, 2.0, l_ov, anim_prefix=kind[:2], still=False,
        )
        svg_s = wrap_animated_svg(
            140, 32, 2, 6, f"{accent_hex}80",
            f"{title} — {sub}",
            f"Pixel art button linking to {title}.",
            l_base, l_frames, 2.0, l_ov, anim_prefix=kind[:2], still=True,
        )
        (LINKS_DIR / f"{kind}.svg").write_text(svg, encoding="utf-8")
        (LINKS_DIR / f"{kind}-still.svg").write_text(svg_s, encoding="utf-8")
        if debug:
            save_debug_preview_link(kind, l_base, l_frames[0], title, sub)

    # 4. Toolkit pills (24 technologies)
    for key in TOOLKIT_ICONS:
        (TOOLKIT_DIR / f"{key}.svg").write_text(build_toolkit_svg(key), encoding="utf-8")

    # Debug preview sheet of the 6 newly added toolkit pills
    if debug:
        new_keys = ["javascript", "django", "grpc", "docker", "rabbitmq", "linux"]
        sheet = Image.new("RGBA", (132 * 3 + 40, 40 * 2 + 30), hex_rgba("#0d1117"))
        sd = ImageDraw.Draw(sheet)
        for idx, key in enumerate(new_keys):
            label, color, rows, cmap = TOOLKIT_ICONS[key]
            col_i = idx % 3
            row_i = idx // 3
            ox = 10 + col_i * (132 + 10)
            oy = 10 + row_i * (40 + 10)
            sd.rounded_rectangle([ox + 1, oy + 4, ox + 131, oy + 36], radius=10, fill=hex_rgba("#120f1e"), outline=hex_rgba(color, 125))
            sd.line([(ox + 40, oy + 5), (ox + 40, oy + 35)], fill=hex_rgba(color, 65))
            for ry, rstr in enumerate(rows):
                for rx, ch in enumerate(rstr):
                    c = cmap.get(ch)
                    if c:
                        fill_rect(sheet, ox + 11 + rx * 2, oy + 10 + ry * 2, 2, 2, hex_rgba(c))
            fsize = 9 if len(label) >= 10 else (10 if len(label) >= 8 else 11)
            sd.text((ox + 85, oy + 20), label, font=_load_font(fsize, True, False), fill="#fff5fa", anchor="mm")
        sheet.resize((sheet.width * 2, sheet.height * 2), Image.Resampling.NEAREST).save(DEBUG_DIR / "new_badges_preview.png")

    # Summary
    sizes = []
    for p in sorted(ASSETS.rglob("*.svg")):
        sizes.append((p.relative_to(ROOT).as_posix(), p.stat().st_size))
    print(f"Generated {len(sizes)} SVG files:")
    for name, sz in sizes:
        print(f"  {name}: {sz:,} bytes")


if __name__ == "__main__":
    main()
