# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Long-trail emblems, drawn into the sprite: `traillogo-<trail id>`.

Each registry trail gets its logo (backend/trail_logo_defaults/<id>.png) or,
without one, a shield in its colour lettered with its abbreviation, exactly
the colour and letters its tiles carry (route_registry.route_identity).

These used to be drawn by each client at runtime: the style named an image
no sprite held, and a missing-image handler on the web and another on the
phone drew the shield, then asked the server which trails had a logo and
fetched each. Two copies of the drawing drifted, and a phone away from its
server never got a logo. In the sprite they are one drawing, they travel in
the phone's offline assets pack, and the style simply names them.

Licensing of the logos, decided by the maintainer: most are the trail
organisations' own marks, not freely licensed. Tracks is non-commercial and
uses each only to say which trail a line on the map is (nominative use), and
REUSE.toml names each organisation as the holder rather than claiming them
under this repository's licence. If a holder asks for its mark to be
removed, delete the file: the shield takes its place.

An admin can drop map-data/trail_logos/<id>.png to override or add one;
that folder wins over the bundled set. The sprite is rebuilt at the next
start (its version includes every logo file's size and time).
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.config import settings
from app.services.sprite_builder.palette import CLEAR

PREFIX = "traillogo-"
# @1x size; the web drew the same shield at 96 px for a pixel ratio of 3.
EMBLEM_PX = 32

_BUNDLED = Path(__file__).resolve().parents[3] / "trail_logo_defaults"
# A logo file's name is a trail id, held to the registry's slug shape.
_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,40}")


def _logo_dirs() -> list[Path]:
    return [d for d in (Path(settings.map_data_dir) / "trail_logos", _BUNDLED) if d.is_dir()]


def logo_path(trail_id: str) -> Path | None:
    """The logo for a trail id, the admin's copy first, or None."""
    if not _ID.fullmatch(trail_id):
        return None
    for d in _logo_dirs():
        p = d / f"{trail_id}.png"
        if p.is_file() and p.stat().st_size > 0:
            return p
    return None


def _identities() -> list[tuple[str, str, str]]:
    from app.services.route_registry import route_identity
    from app.services.trail_registry import TRAILS
    out = []
    for t in TRAILS:
        ident = route_identity(t.name, trail_id=t.id)
        out.append((t.id, ident["color"], ident["abbr"]))
    return out


def emblem_digest() -> str:
    """Changes with any trail's colour or letters, or any logo file."""
    files = sorted((str(d), p.name, p.stat().st_size, p.stat().st_mtime_ns)
                   for d in _logo_dirs() for p in d.glob("*.png"))
    blob = json.dumps([EMBLEM_PX, _identities(), files])
    return hashlib.sha1(blob.encode()).hexdigest()[:12]


def _rgb(color: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"#?([0-9a-fA-F]{2})([0-9a-fA-F]{2})([0-9a-fA-F]{2})", color or "")
    return tuple(int(g, 16) for g in m.groups()) if m else (63, 122, 63)


def _shade(rgb, amt: float) -> tuple[int, int, int]:
    """Toward white for amt > 0, toward black for amt < 0."""
    t = 255 if amt > 0 else 0
    return tuple(round((t - c) * abs(amt) + c) for c in rgb)


def _quad(p0, c, p1, n=16):
    return [((1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * c[0] + t * t * p1[0],
             (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * c[1] + t * t * p1[1])
            for t in (i / n for i in range(1, n + 1))]


def _arc(cx, cy, r, a0, a1, n=8):
    import math
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
             cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


def _shield(x, y, w, h) -> list[tuple[float, float]]:
    """A rounded-top shield with a soft point at the bottom: a trail blaze."""
    r, cx = w * 0.22, x + w / 2
    pts = _arc(x + w - r, y + r, r, -90, 0)
    pts.append((x + w, y + h * 0.58))
    pts += _quad((x + w, y + h * 0.58), (x + w, y + h * 0.82), (cx, y + h))
    pts += _quad((cx, y + h), (x, y + h * 0.82), (x, y + h * 0.58))
    pts += _arc(x + r, y + r, r, 180, 270)
    return pts


def badge(abbr: str, color: str, px: int) -> Image.Image:
    """The trail's shield: a vertical gradient in its colour, a white border
    with a dark keyline for light terrain, and its letters in bold white."""
    k = 4 * px / 96   # drawn on the web's 96 px layout, supersampled 4×
    s = round(96 * k)
    pad = 7 * k
    outline = _shield(pad, pad, s - 2 * pad, s - 2 * pad - 2 * k)
    rgb = _rgb(color)

    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).polygon(outline, fill=255)
    out = Image.new("RGBA", (s, s), CLEAR)
    shadow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    shadow.putalpha(mask.point(lambda a: a * 0.35))
    shadow = shadow.transform(shadow.size, Image.AFFINE, (1, 0, 0, 0, 1, -2 * k))
    out.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(5 * k / 2)))

    top, mid, bottom = _shade(rgb, 0.28), rgb, _shade(rgb, -0.22)
    grad = Image.new("RGBA", (1, s))
    for yy in range(s):
        f = min(1.0, max(0.0, (yy - pad) / (s - 2 * pad)))
        a, b, t = (top, mid, f / 0.55) if f < 0.55 else (mid, bottom, (f - 0.55) / 0.45)
        grad.putpixel((0, yy), tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)) + (255,))
    fill = grad.resize((s, s))
    fill.putalpha(mask)
    out.alpha_composite(fill)

    d = ImageDraw.Draw(out)
    ring = outline + outline[:1]
    d.line(ring, fill=(255, 255, 255, 255), width=round(6 * k), joint="curve")
    d.line(ring, fill=(0, 0, 0, 64), width=max(1, round(1.5 * k)), joint="curve")

    cy = s / 2 - 3 * k
    if abbr:
        n = len(abbr)
        size = (24 if n >= 4 else 30 if n == 3 else 38) * k
        font = ImageFont.load_default(size=size)
        # The built-in face has no bold: a stroke in the fill colour thickens it.
        bold = max(1, round(1.2 * k))
        glow = Image.new("RGBA", (s, s), CLEAR)
        ImageDraw.Draw(glow).text((s / 2, cy), abbr, font=font, anchor="mm",
                                  fill=(0, 0, 0, 115), stroke_width=bold, stroke_fill=(0, 0, 0, 115))
        out.alpha_composite(glow.filter(ImageFilter.GaussianBlur(3 * k / 2)))
        d.text((s / 2, cy), abbr, font=font, anchor="mm", fill="white",
               stroke_width=bold, stroke_fill="white")
    else:
        d.rectangle((s / 2 - 7 * k, cy - 20 * k, s / 2 + 7 * k, cy + 20 * k), fill="white")
    return out.resize((px, px), Image.LANCZOS)


def _logo(path: Path, px: int) -> Image.Image | None:
    try:
        im = Image.open(path).convert("RGBA")
    except Exception:
        return None
    im.thumbnail((px, px), Image.LANCZOS)
    tile = Image.new("RGBA", (px, px), CLEAR)
    tile.alpha_composite(im, ((px - im.width) // 2, (px - im.height) // 2))
    return tile


def emblem_images(ratio: int) -> dict[str, Image.Image]:
    """Every registry trail's emblem at this pixel ratio."""
    px = EMBLEM_PX * ratio
    out = {}
    for trail_id, color, abbr in _identities():
        path = logo_path(trail_id)
        out[PREFIX + trail_id] = (path and _logo(path, px)) or badge(abbr, color, px)
    return out
