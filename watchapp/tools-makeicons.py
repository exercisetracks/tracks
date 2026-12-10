#!/usr/bin/env python3
"""Generate the app's icons as PNGs: the player's control menu, the menus'
row icons, and the cover shown for an album with no art.

No drawing library here, so this rasterises by hand: thick lines via a
distance test, filled triangles for arrowheads, discs, and rings. Colour with
an alpha channel, except the cover, which is opaque.
"""
import struct
import zlib
import math
import sys

S = 36          # canvas, square
W = (255, 255, 255)   # set per run; see main


def canvas():
    return [[(0, 0, 0, 0) for _ in range(S)] for _ in range(S)]


def put(img, x, y, a=255):
    if 0 <= x < S and 0 <= y < S:
        _, _, _, old = img[y][x]
        if a > old:
            img[y][x] = (W[0], W[1], W[2], a)


def seg(img, x0, y0, x1, y1, width=3.0):
    """Thick anti-aliased line segment."""
    half = width / 2.0
    minx, maxx = int(min(x0, x1) - half - 2), int(max(x0, x1) + half + 2)
    miny, maxy = int(min(y0, y1) - half - 2), int(max(y0, y1) + half + 2)
    dx, dy = x1 - x0, y1 - y0
    ll = dx * dx + dy * dy
    for y in range(miny, maxy + 1):
        for x in range(minx, maxx + 1):
            px, py = x + 0.5, y + 0.5
            t = 0.0 if ll == 0 else max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / ll))
            cx, cy = x0 + t * dx, y0 + t * dy
            d = math.hypot(px - cx, py - cy)
            if d <= half - 0.5:
                put(img, x, y, 255)
            elif d < half + 0.5:
                put(img, x, y, int(255 * (half + 0.5 - d)))


def tri(img, pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    for y in range(int(min(ys)) - 1, int(max(ys)) + 2):
        for x in range(int(min(xs)) - 1, int(max(xs)) + 2):
            px, py = x + 0.5, y + 0.5
            inside = True
            sign = None
            for i in range(3):
                ax, ay = pts[i]
                bx, by = pts[(i + 1) % 3]
                cross = (bx - ax) * (py - ay) - (by - ay) * (px - ax)
                s = cross > 0
                if sign is None:
                    sign = s
                elif s != sign:
                    inside = False
                    break
            if inside:
                put(img, x, y, 255)


def ring(img, cx, cy, r, width=3.0, start=0.0, end=360.0):
    half = width / 2.0
    for y in range(S):
        for x in range(S):
            px, py = x + 0.5, y + 0.5
            d = math.hypot(px - cx, py - cy)
            if abs(d - r) > half + 0.5:
                continue
            ang = (math.degrees(math.atan2(py - cy, px - cx)) + 360) % 360
            lo, hi = start % 360, end % 360
            ok = (lo <= ang <= hi) if lo <= hi else (ang >= lo or ang <= hi)
            if not ok:
                continue
            e = abs(d - r)
            put(img, x, y, 255 if e <= half - 0.5 else int(255 * (half + 0.5 - e)))


def write_png(path, img):
    raw = b"".join(
        b"\x00" + b"".join(struct.pack("BBBB", *img[y][x]) for x in range(S))
        for y in range(S)
    )

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", S, S, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9))
           + chunk(b"IEND", b""))
    open(path, "wb").write(png)
    print("wrote", path, len(png), "bytes")


def arrow_right(img, tipx, y, size=6):
    tri(img, [(tipx, y), (tipx - size, y - size), (tipx - size, y + size)])


def shuffle(crossed=True):
    """Two arrows crossing (on) or running straight (off)."""
    img = canvas()
    if crossed:
        seg(img, 4, 10, 26, 26)
        seg(img, 4, 26, 26, 10)
    else:
        seg(img, 4, 10, 26, 10)
        seg(img, 4, 26, 26, 26)
    arrow_right(img, 32, 26)
    arrow_right(img, 32, 10)
    return img


def repeat(one=False, off=False):
    """A loop open at the top, an arrowhead on the open end.

    "1" inside for repeat-one; a slash across it for off, because off and all
    were otherwise the same drawing and the menu showed no difference.
    """
    img = canvas()
    c = S / 2.0
    # Gap across the top so the arrowhead has somewhere to sit.
    ring(img, c, c, 11, 3.2, start=310, end=230)
    # Arrowhead at the clockwise end of the arc, pointing along the tangent.
    tri(img, [(28.5, 12.5), (20.0, 7.0), (23.5, 15.5)])
    if one:
        seg(img, c, 13, c, 24, 3.0)
        seg(img, c - 3.5, 16, c, 13, 3.0)
    if off:
        seg(img, 7, 29, 29, 7, 3.4)
    return img


def library():
    """Stacked bars: a list of things to play."""
    img = canvas()
    for i, y in enumerate((9, 18, 27)):
        seg(img, 7, y, 29, y, 3.4)
    return img


def disk(img, cx, cy, r):
    for y in range(S):
        for x in range(S):
            d = math.hypot(x + 0.5 - cx, y + 0.5 - cy)
            if d <= r - 0.5:
                put(img, x, y, 255)
            elif d < r + 0.5:
                put(img, x, y, int(255 * (r + 0.5 - d)))


# ── menu row icons, 32 px ─────────────────────────────────────────────────
# 32 px: the row's text starts after the icon, and on the fenix 6 a
# sublabel beside a 32 px icon already fits only about ten characters before
# the round edge cuts it.

def menu_download():
    img = canvas()
    seg(img, 16, 4, 16, 19, 3.2)
    tri(img, [(16, 24), (8, 15), (24, 15)])
    seg(img, 5, 28, 27, 28, 3.2)
    return img


def menu_note():
    img = canvas()
    seg(img, 12, 7, 12, 23, 3.0)
    seg(img, 25, 4, 25, 20, 3.0)
    seg(img, 12, 7, 25, 4, 3.4)
    seg(img, 12, 11, 25, 8, 3.0)
    disk(img, 8.5, 24, 4.2)
    disk(img, 21.5, 21, 4.2)
    return img


def menu_clock():
    img = canvas()
    # 359.9, not 360: ring() takes the ends modulo 360, and 0..0 is empty.
    ring(img, 16, 16, 12, 3.0, 0, 359.9)
    seg(img, 16, 16, 16, 9, 3.0)
    seg(img, 16, 16, 21, 19, 3.0)
    return img


def menu_heart():
    img = canvas()
    disk(img, 11, 12, 6.2)
    disk(img, 21, 12, 6.2)
    tri(img, [(5.2, 14.5), (26.8, 14.5), (16, 27)])
    return img


def menu_list():
    img = canvas()
    for y in (9, 16, 23):
        disk(img, 6, y, 2.2)
        seg(img, 11, y, 27, y, 3.0)
    return img


def menu_sync():
    img = canvas()
    ring(img, 16, 16, 10, 3.0, start=200, end=340)
    ring(img, 16, 16, 10, 3.0, start=20, end=160)
    tri(img, [(26, 16), (31, 10), (21, 10)])
    tri(img, [(6, 16), (1, 22), (11, 22)])
    return img


def menu_person():
    img = canvas()
    disk(img, 16, 10, 6)
    ring(img, 16, 31, 12, 3.4, start=200, end=340)
    return img


def menu_search():
    img = canvas()
    ring(img, 13, 13, 8, 3.0, 0, 359.9)
    seg(img, 19, 19, 27, 27, 3.6)
    return img


def default_art():
    """A white note on black, 96 px, for a song whose album has no art.

    Opaque, and only black, white and the greys of the edges: the fenix 6
    shows 64 colours, and anything off that palette is dithered into a
    speckled tile. Drawn white on transparent, then flattened onto black.
    """
    img = canvas()
    seg(img, 38, 26, 38, 66, 6)
    seg(img, 66, 20, 66, 60, 6)
    seg(img, 38, 26, 66, 20, 7)
    seg(img, 38, 35, 66, 29, 5)
    disk(img, 30, 67, 10)
    disk(img, 58, 61, 10)
    return [[(a, a, a, 255) for (_, _, _, a) in row] for row in img]


if __name__ == "__main__":
    out = sys.argv[1].rstrip("/")
    # Two of everything. The player draws these on a light row normally and on
    # a dark one when the row is selected, and it does not tint them, so a
    # single colour is invisible half the time — which is how the first set
    # came out only showing when highlighted.
    for suffix, colour in (("", (0, 0, 0)), ("_hi", (255, 255, 255))):
        W = colour
        globals()["W"] = colour
        write_png(f"{out}/icon_shuffle_on{suffix}.png", shuffle(True))
        write_png(f"{out}/icon_shuffle_off{suffix}.png", shuffle(False))
        write_png(f"{out}/icon_repeat{suffix}.png", repeat(False))
        write_png(f"{out}/icon_repeat_off{suffix}.png", repeat(False, True))
        write_png(f"{out}/icon_repeat_one{suffix}.png", repeat(True))
        write_png(f"{out}/icon_library{suffix}.png", library())

    # Menu rows: black only. The menus on the watches this targets draw the
    # icon on the selected row alone, and that row is always light.
    globals()["W"] = (0, 0, 0)
    globals()["S"] = 32
    for name in ("download", "note", "clock", "heart", "list", "sync", "person", "search"):
        write_png(f"{out}/menu_{name}.png", globals()[f"menu_{name}"]())

    globals()["W"] = (255, 255, 255)
    globals()["S"] = 96
    write_png(f"{out}/default_art.png", default_art())
