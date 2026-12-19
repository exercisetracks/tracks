# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Route shields for highways, drawn into the sprite: `shield-<kind>-<width>`.

The basemap's roads carry each route's number (`shield_text`) and network
(`network`: "US:I", "US:US", "US:CA", …), and the map drew neither, so a
freeway was a nameless line until a zoom where its name appeared. The style
(labels.js, `road_shields`) puts the number on one of these backgrounds:

| kind | for | look |
|---|---|---|
| `interstate` | US:I | blue shield under a red band, white outline |
| `us` | US:US | white shield, black outline |
| `state` | the other US: networks | white oval, black outline |
| `other` | every other network | white plate, dark outline |

These are generic drawings of the signs' shapes, not copies of any state's
own design: fifty state shields would be fifty drawings to keep, and the
number is what is being read. The number itself is the style's text, not
drawn here, so one background serves every route of its width.

Three widths each (`2`, `3`, `4`: up to two characters, three, four or
five), rather than one background stretched to its text: a stretched shield
is a squashed or bloated one, and these are the only lengths routes have.
"""

from __future__ import annotations

from PIL import Image, ImageDraw

from app.services.sprite_builder.palette import CLEAR, SS

KINDS = ("interstate", "us", "state", "other")
#: @1x size: height, and width per text width.
HEIGHT = 18
WIDTHS = {"2": 20, "3": 26, "4": 34}

_WHITE = (255, 255, 255, 255)
_BLACK = (25, 25, 25, 255)
_I_BLUE = (0, 63, 135, 255)
_I_RED = (190, 30, 45, 255)
_PLATE_EDGE = (90, 90, 90, 255)


def _shield(w: float, h: float, inset: float) -> list[tuple[float, float]]:
    """A highway shield's outline, `inset` pixels inside the box: a flat top,
    straight sides down to under half way, then curving in to a point."""
    pts = []
    left, right, top, bottom = inset, w - inset, inset, h - inset
    shoulder = top + (bottom - top) * 0.45
    steps = 12
    # Right side, top to the point: a quadratic curve from the shoulder.
    pts += [(left + (right - left) * 0.06, top), (right - (right - left) * 0.06, top), (right, top + (bottom - top) * 0.1), (right, shoulder)]
    cx, cy = right - (right - left) * 0.05, bottom - (bottom - top) * 0.15
    mx = (left + right) / 2
    for i in range(1, steps + 1):
        t = i / steps
        x = (1 - t) ** 2 * right + 2 * (1 - t) * t * cx + t ** 2 * mx
        y = (1 - t) ** 2 * shoulder + 2 * (1 - t) * t * cy + t ** 2 * bottom
        pts.append((x, y))
    # Mirror for the left side, point back up to the top.
    for x, y in reversed(pts[3:-1]):
        pts.append((left + right - x, y))
    pts.append((left, top + (bottom - top) * 0.1))
    return pts


def _draw(kind: str, w: int, h: int) -> Image.Image:
    img = Image.new("RGBA", (w, h), CLEAR)
    d = ImageDraw.Draw(img)
    edge = max(1, round(h * 0.08))
    if kind == "interstate":
        d.polygon(_shield(w, h, 0), fill=_WHITE)
        inner = _shield(w, h, edge)
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).polygon(inner, fill=255)
        body = Image.new("RGBA", (w, h), _I_BLUE)
        ImageDraw.Draw(body).rectangle([0, 0, w, h * 0.3], fill=_I_RED)
        img.paste(body, (0, 0), mask)
    elif kind == "us":
        d.polygon(_shield(w, h, 0), fill=_BLACK)
        d.polygon(_shield(w, h, edge), fill=_WHITE)
    elif kind == "state":
        d.ellipse([0, 0, w - 1, h - 1], fill=_BLACK)
        d.ellipse([edge, edge, w - 1 - edge, h - 1 - edge], fill=_WHITE)
    else:
        r = h * 0.2
        d.rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=_PLATE_EDGE)
        d.rounded_rectangle([edge, edge, w - 1 - edge, h - 1 - edge], radius=max(1, r - edge), fill=_WHITE)
    return img


def shield_images(ratio: int) -> dict[str, Image.Image]:
    """Every shield at `ratio`, supersampled for clean edges."""
    out = {}
    for kind in KINDS:
        for width, w in WIDTHS.items():
            big = _draw(kind, w * ratio * SS, HEIGHT * ratio * SS)
            out[f"shield-{kind}-{width}"] = big.resize((w * ratio, HEIGHT * ratio), Image.LANCZOS)
    return out
