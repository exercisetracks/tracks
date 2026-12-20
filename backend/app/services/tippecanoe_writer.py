# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Generate vector tiles with tippecanoe — replaces the pure-Python MVT tiler.

The per-region thematic layers (trails/water/areas/infra/landuse) used to be
clipped + MVT-encoded + gzipped tile-by-tile in pure Python (one builder at a
time, serialised by a global lock), and emitted as five separate master
archives. This module instead:

  1. Streams each layer's features to a newline-delimited GeoJSON file
     (``features_to_ndjson``), carrying per-feature ``min_zoom`` as tippecanoe's
     native per-feature ``minzoom`` (so a feature first appears at its zoom).
  2. Runs ONE ``tippecanoe`` over all the layer files (``build_overlay``) to
     produce a single multi-layer ``overlay.pmtiles`` — far faster (C++, all
     cores) and one source instead of five (no per-source zoom-boundary pop).
     With coarse coordinates below z13 (off; see "Coordinate precision") it
     takes two runs instead, concatenated into one archive.
  3. Stitches every region's ``overlay.pmtiles`` into ``master_overlay.pmtiles``
     with ``tile-join`` (``merge_overlays``).

tippecanoe emits standard MVT (MapLibre renders it directly); it preserves the
``-L`` layer names so the frontend keeps its ``source-layer`` values.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Sequence

from shapely.geometry import mapping

logger = logging.getLogger(__name__)

# Overlay archive zoom span. Per-feature minzoom (carried from each builder's
# length/area grading) drives LOD — big public-land polygons are graded down to
# z4 (see landuse_builder._area_min_zoom) so they fade in with the state labels,
# long before the detail band (docs/public-lands-plan.md). Every zoom is
# assembled the same way (a real tile-join); see region_merger.rebuild_master_overlay.
OVERLAY_MIN_ZOOM = 4
OVERLAY_MAX_ZOOM = 15

# z4-5 are for public lands alone. Every other layer starts at z6, as the whole
# archive used to: a z4 tile spans sixteen z6 tiles' ground, and the features
# graded below z6 (the national trails, at 3) were drawn from z6 only because
# the archive began there. A layer's floor is applied as its features are
# written (overlay_min_zoom), not by tippecanoe, which has one range per run.
# Public land is no longer in an area's part: its `landuse` layer is
# master_publiclands (map_store.rebuild_publiclands), written through the same
# attribute list and floor, so an area's part now has nothing below z6.
OVERLAY_DETAIL_MIN_ZOOM = 6
# The shields (master_publiclands, shield_points) start at z6, written a zoom
# early to fade in (FADE_LEAD).
OVERLAY_LAYER_MIN_ZOOM: dict[str, int] = {"landuse": OVERLAY_MIN_ZOOM, "shields": 5}

# A feature is drawn whole from the zoom it is graded (its `min_zoom`, or a
# public-land name's `label_z`), and fades in over the zoom before it
# (frontend style/fade.js). The map's zoom buttons step by whole zooms, so a
# fade that ran on from the grade left every newly due name and area invisible
# exactly where a press of + lands. For the fade to run before the grade, the
# tiles must already hold the feature there: an overlay layer named here is
# written FADE_LEAD zooms ahead of its grade. Each zoom carried early is weight
# in every tile of it, so a layer is listed only where that weight was
# measured and found worth it; the others still fade in after their grade.
# Measured on a real area (2026-12): public land grows by a third to a half at
# z4-6 and by a fifth or less above, tens of KB over the whole area at most,
# 2% of its archive. The detail layers grow
# far more, because each zoom grades in so much: trails at z9 doubled and z8
# went from a sliver to 3.5 MB, water at z10 grew sixfold, areas and infra by
# a third to most of again. They are not led. The frontend mirrors this list
# (style/fade.js, OVERLAY_LEAD). The shields are points, a few to a tile, and
# are led as well.
FADE_LEAD: dict[str, int] = {"landuse": 1, "shields": 1}


def overlay_min_zoom(layer: str | None, mz: int, max_zoom: int = OVERLAY_MAX_ZOOM) -> int:
    """The tile minzoom of a feature graded `mz` in overlay `layer`: its grade
    less the layer's FADE_LEAD, no lower than the layer's floor, and no higher
    than `max_zoom` (overzoomed, the last zoom's tiles serve the ones above). A
    `layer` that is not an overlay layer (the POI and long-trail archives write
    through features_to_ndjson too) is only clamped to `max_zoom`."""
    if layer in OVERLAY_ATTRIBUTES:
        floor = OVERLAY_LAYER_MIN_ZOOM.get(layer, OVERLAY_DETAIL_MIN_ZOOM)
        lead = FADE_LEAD.get(layer, 0)
    else:
        floor = lead = 0
    return max(floor, min(int(mz) - lead, max_zoom))

# ── Coordinate precision ─────────────────────────────────────────────────────
#
# The overlay can be built with fewer bits per coordinate below z13 (audit
# §4.2 item 5: its trails are 65% of a z10 tile). An MVT tile of detail d has
# 2^d units across; MapLibre draws a vector tile 512 CSS px wide at its own
# zoom and up to 1024 px just before the next zoom's tile replaces it, so one
# unit is 512/2^d to 1024/2^d px and rounding moves a vertex by at most half:
#
#   detail 12 (4096, tippecanoe's default): 0.06-0.13 px
#   detail 10 (1024):                        0.25-0.50 px   <- COARSE_DETAIL
#   detail  9 (512):                         0.50-1.00 px   (a visible wobble)
#
# Detail 10 is the coarsest that stays within half a pixel at any size the tile
# is shown. z13-15, where a trail is followed closely, would keep the full 4096.
#
# It is OFF (OVERLAY_COARSE_DETAIL is None) because it is not lossless in one
# respect, and the overlay's slimming was to be lossless only. A way shorter
# than one unit (~26 m at z10) collapses to a point and tippecanoe drops it;
# there is no option to keep it. Measured on one area's build (2026-11-29):
# z9-12 tiles 12-17% smaller (z8 8%, z13-15 unchanged, the archive 2.4%), but
# 4.4% of the z10 trail features gone, 1.3% at z11, 0.8% at z12, and more of
# the few at z6-9. They are short stubs, median 0.4 px at 512 px. Whether that is invisible enough is the maintainer's
# call; setting OVERLAY_COARSE_DETAIL = COARSE_DETAIL turns it on.
#
# tippecanoe has one detail for its top zoom (--full-detail) and one for all
# the zooms below (--low-detail), so a single run cannot coarsen z6-12 and
# keep z13-14: the overlay is built in two runs and their tiles concatenated
# (`overlay_passes`, `_concat_zoom_ranges`). Simplification is in tile units,
# so the coarse run divides it by the same factor as the units grew, and the
# lines are simplified exactly as far as before (simplifying 10 units at
# detail 10 instead made z10 tiles 27% smaller, by dropping shape); --base-zoom
# keeps the point thinning that of a z15 build.
#
# A tile two areas share is tile-joined (merge_overlays), and tile-join scales
# a coarse part's layer up to the finer one's extent, so parts built before and
# after a change of detail still join correctly (checked 2026-11-29).
COARSE_MAX_ZOOM = 12
COARSE_DETAIL = 10
FULL_DETAIL = 12
SIMPLIFICATION = 10
OVERLAY_COARSE_DETAIL: int | None = None

# ── Attributes ───────────────────────────────────────────────────────────────
#
# What each overlay layer keeps of the properties its builder emits. Everything
# else is dropped as the NDJSON is written: an attribute is paid for in every
# tile at every zoom it appears in, read by nothing. The lists are what the
# styles (`app/static/map_style.json`, the backdrops, the web map's own) and the
# code that reads tapped or ranked features use, as listed by
# `python3 backend/app/scripts/overlay_attributes.py`; the test beside this
# module fails when a style starts reading one that is not here.
#
# An allow-list rather than a list of drops, so a property a builder adds later
# is not shipped by default; tests/test_services/test_overlay_attributes.py
# fails until it is put in one list or the other.
OVERLAY_ATTRIBUTES: dict[str, frozenset[str]] = {
    "trails": frozenset({
        "kind", "use", "name", "paved", "sac_scale", "trail_visibility", "bridge",
        "oneway", "min_zoom", "piste_type", "piste_difficulty",
        # Long-distance route members (trail_builder._route_features).
        "route",
        # Copied into the tapped-trail chip by the web's usePointInfo, which
        # never shows it. Kept: a reader exists, and it is on route members only.
        "network",
        # Read by no overlay layer — the long-trail colours come from the routes
        # archive. Kept because the inventory cannot tell the phone's
        # `Expression.get("color")` (on its own GeoJSON layers) from a read of
        # this one; on route members only.
        "color",
    }),
    "water": frozenset({"kind", "name", "intermittent", "min_zoom"}),
    "areas": frozenset({"kind", "name", "min_zoom"}),
    "infra": frozenset({"kind", "name", "min_zoom"}),
    "landuse": frozenset({
        "cat", "land_type", "ownership", "name", "min_zoom",
        # The baked public-land label points (landuse_builder.dissolve_groups).
        "label", "edge_label", "side", "bearing",
        # The zoom a centre label's name shows from (ranked by landuse_labels).
        "label_z",
        # A border between two areas of one category, drawn softer than an
        # edge (landuse_builder._seam_lines).
        "seam",
    }),
    # Route shields (shield_points): which shield, its number, its zoom.
    "shields": frozenset({"network", "shield_text", "min_zoom"}),
}

#: The properties the builders emit that are dropped, and why — kept beside the
#: allow-list so a later reader can see each was a decision, not an oversight.
OVERLAY_DROPPED: dict[str, dict[str, str]] = {
    "trails": {
        "surface": "only `paved`, derived from it, is drawn",
        "tracktype": "only `kind` (track or service), graded from it, is drawn",
        "piste_grooming": "no piste layer styles grooming",
        "abbr": "the long-trail badges read the routes archive's own `abbr`",
    },
    "infra": {"bridge": "no infrastructure layer styles bridges"},
    "landuse": {"boundary_host": "the label side is already baked into `side`",
                "edge": "the outline layer picks the edge lines by geometry type"},
}


def overlay_properties(layer: str, props: dict) -> dict:
    """`props` with only the attributes the overlay `layer` keeps."""
    keep = OVERLAY_ATTRIBUTES.get(layer)
    if keep is None:
        return props
    return {k: v for k, v in props.items() if k in keep}

# tippecanoe progress is printed to stderr as a "NN.N%" bar (carriage-returns,
# not newlines) — scrape the latest percentage to drive the download progress UI.
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)%")


def features_to_ndjson(feats, path: str | Path, max_zoom: int = OVERLAY_MAX_ZOOM,
                       layer: str | None = None) -> int:
    """Append ``[(geom, props, min_zoom), …]`` to a newline-delimited GeoJSON file.

    One GeoJSON Feature per line (the form tippecanoe reads fastest, in parallel
    with ``-P``). ``min_zoom`` is written as tippecanoe's per-feature
    ``{"tippecanoe":{"minzoom": mz}}`` (clamped to ``max_zoom``) so the feature
    first appears at that zoom; it stays in ``properties`` too (builders already
    include it) so existing zoom-based style filters keep working. Appends so a
    chunked (continent-scale) build can stream each cell's features into the same
    per-layer file. Returns the number of features written. An overlay
    ``layer`` name trims each feature to the attributes that layer keeps
    (``OVERLAY_ATTRIBUTES``) and holds it to the layer's zooms
    (``overlay_min_zoom``).
    """
    path = Path(path)
    n = 0
    with open(path, "a", encoding="utf-8") as fh:
        for geom, props, mz in feats:
            if geom is None or getattr(geom, "is_empty", False):
                continue
            feat = {
                "type": "Feature",
                "tippecanoe": {"minzoom": overlay_min_zoom(layer, mz, max_zoom)},
                "properties": overlay_properties(layer, props) if layer else props,
                "geometry": mapping(geom),
            }
            fh.write(json.dumps(feat, separators=(",", ":")))
            fh.write("\n")
            n += 1
    return n


def build_overlay(layer_files: dict[str, str | Path], output_path: str | Path,
                  min_zoom: int = OVERLAY_MIN_ZOOM, max_zoom: int = OVERLAY_MAX_ZOOM,
                  progress_cb=None, cancel=None,
                  clip_bbox: "Sequence[float] | None" = None,
                  extra_args: "Sequence[str]" = (),
                  coarse_detail: int | None = None) -> int:
    """Run tippecanoe over per-layer NDJSON files → one multi-layer pmtiles.

    ``layer_files`` maps layer name → its NDJSON path; empty/missing files are
    skipped. No features are dropped (``--no-tile-size-limit``/``--no-feature-limit``)
    so fidelity matches the old tiler — per-feature ``minzoom`` controls density.
    Returns the number of layers built (0 if nothing to do). ``progress_cb(pct)``
    receives tippecanoe's 0-100 progress.

    ``coarse_detail`` builds the zooms up to ``COARSE_MAX_ZOOM`` at that detail
    and the rest at full detail, in two runs (``overlay_passes``); the overlay
    passes ``OVERLAY_COARSE_DETAIL``. None is one run at full detail.

    ``clip_bbox`` (w, s, e, n) cuts every feature to the region's own box, and is
    what makes two regions' archives *partition* space rather than overlap.
    Without it a region's archive spills well past its bbox — Overpass returns
    whole ways and relations that merely intersect the query box, so a trail or a
    national-forest polygon crossing the edge is carried in complete. Two regions
    that merely touch then hold thousands of identical features, and the two ways
    of combining archives both get it wrong: ``tile-join`` concatenates them
    (every feature drawn twice, semi-transparent fills compositing twice), and a
    last-wins tile merge drops one archive's whole tile. Clipping removes the
    overlap that both failure modes need. See region_merger.rebuild_master_overlay.
    """
    layers = {name: Path(p) for name, p in layer_files.items()
              if Path(p).exists() and Path(p).stat().st_size > 0}
    if not layers:
        logger.info("No overlay features — skipping tippecanoe")
        return 0

    output_path = Path(output_path)
    # The temp path MUST keep the .pmtiles suffix: tippecanoe picks its output
    # format from the extension, so writing to "*.tmp" silently emits MBTiles.
    tmp = output_path.with_suffix(".building" + output_path.suffix)
    tmp.unlink(missing_ok=True)
    passes = overlay_passes(min_zoom, max_zoom, coarse_detail)
    common = ["--no-tile-size-limit", "--no-feature-limit", "--no-tile-stats"]
    if clip_bbox is not None:
        w, s, e, n = clip_bbox
        common.append(f"--clip-bounding-box={w},{s},{e},{n}")
    common += list(extra_args)
    for name, p in layers.items():
        common += ["-L", f"{name}:{p}"]
    # Each pass writes its own archive; one pass writes the output directly.
    # The temp paths keep the .pmtiles suffix (see above).
    outs = [tmp] if len(passes) == 1 else [
        output_path.with_suffix(f".z{lo}-{hi}.building{output_path.suffix}")
        for lo, hi, _ in passes]
    try:
        # Progress shared by tile count, which quadruples with every zoom: the
        # coarse pass over z6-12 is a small fraction of the work.
        weight = [sum(4 ** z for z in range(lo, hi + 1)) for lo, hi, _ in passes]
        for i, ((lo, hi, flags), out) in enumerate(zip(passes, outs)):
            out.unlink(missing_ok=True)
            cmd = ["tippecanoe", "-o", str(out), "--force",
                   "-Z", str(lo), "-z", str(hi), "-P", *flags, *common]
            done, share = sum(weight[:i]) / sum(weight), weight[i] / sum(weight)
            cb = progress_cb if progress_cb is None or len(passes) == 1 else (
                lambda pct, done=done, share=share: progress_cb(100.0 * done + pct * share))
            _run(cmd, "tippecanoe overlay", progress_cb=cb, cancel=cancel)
        if len(passes) > 1:
            _concat_zoom_ranges(outs, tmp)
        os.replace(str(tmp), str(output_path))
    finally:
        tmp.unlink(missing_ok=True)
        for out in outs:
            out.unlink(missing_ok=True)
    logger.info("Built overlay %s (%d layers: %s)", output_path.name,
                len(layers), ", ".join(layers))
    return len(layers)


def overlay_passes(min_zoom: int, max_zoom: int,
                   coarse_detail: int | None) -> list[tuple[int, int, list[str]]]:
    """The tippecanoe runs that build ``min_zoom``-``max_zoom``: [(lo, hi, flags)].

    With ``coarse_detail``, zooms up to ``COARSE_MAX_ZOOM`` are one run at that
    detail and the zooms above another at full detail (see the precision note at
    the top of this module). The coarse run's simplification is scaled by the
    change in unit size, so a line keeps the same tolerance on the ground, and
    its ``--base-zoom`` is the whole build's top zoom, which a single run would
    have used.
    """
    full = [f"--simplification={SIMPLIFICATION:g}"]
    if coarse_detail is None or coarse_detail >= FULL_DETAIL or min_zoom > COARSE_MAX_ZOOM:
        return [(min_zoom, max_zoom, full)]
    coarse = [
        f"--full-detail={coarse_detail}", f"--low-detail={coarse_detail}",
        f"--simplification={SIMPLIFICATION * 2.0 ** (coarse_detail - FULL_DETAIL):g}",
        f"--base-zoom={max_zoom}",
    ]
    top = min(max_zoom, COARSE_MAX_ZOOM)
    passes = [(min_zoom, top, coarse)]
    if max_zoom > top:
        passes.append((top + 1, max_zoom, full))
    return passes


def _concat_zoom_ranges(parts: list[Path], output: Path) -> None:
    """One archive from archives that cover disjoint zoom ranges, lowest first.

    PMTiles numbers tiles zoom by zoom, so every tile of a lower range has a
    smaller id than any of a higher one: the parts' tiles are copied byte for
    byte, in order, with no merge. The header is the top part's with the zoom
    range and bounds widened, and the metadata's per-layer zoom range and
    fields are the union, so the archive describes itself as one build would.
    """
    from pmtiles.reader import MmapSource, Reader
    from pmtiles.writer import write as pmtiles_write

    from app.services import tile_archives

    opened = []
    try:
        for p in parts:
            fh = open(p, "rb")
            opened.append((fh, MmapSource(fh), Reader(MmapSource(fh))))
        header = dict(opened[-1][2].header())
        metadata = dict(opened[-1][2].metadata())
        layers: dict[str, dict] = {}
        for _, _, reader in opened:
            h = reader.header()
            for key, pick in (("min_zoom", min), ("min_lon_e7", min), ("min_lat_e7", min),
                              ("max_zoom", max), ("max_lon_e7", max), ("max_lat_e7", max)):
                header[key] = pick(header[key], h[key])
            for vl in reader.metadata().get("vector_layers", []):
                have = layers.setdefault(vl["id"], dict(vl, fields=dict(vl.get("fields", {}))))
                have["minzoom"] = min(have.get("minzoom", vl.get("minzoom", 0)), vl.get("minzoom", 0))
                have["maxzoom"] = max(have.get("maxzoom", 0), vl.get("maxzoom", 0))
                have["fields"].update(vl.get("fields", {}))
        metadata["vector_layers"] = list(layers.values())
        metadata["minzoom"], metadata["maxzoom"] = str(header["min_zoom"]), str(header["max_zoom"])
        last = -1
        with pmtiles_write(str(output)) as writer:
            for _, get, reader in opened:
                for tid, off, length in tile_archives.iter_entries(get, reader.header()):
                    if tid <= last:
                        raise ValueError("overlay passes overlap or are out of order")
                    last = tid
                    writer.write_tile(tid, get(off, length))
            writer.finalize(header, metadata)
    finally:
        for fh, _, _ in opened:
            fh.close()


def merge_overlays(sources: list[str], output_path: str | Path, progress_cb=None,
                   cancel=None) -> int:
    """Stitch per-region overlay archives into one master via tile-join.

    A single source is copied directly (no re-tiling); multiple sources are
    tile-joined, which unions their features tile by tile. That is the only
    correct way to combine them: two regions share every tile along their common
    edge, and a tile-id merge would keep one archive's version of such a tile and
    silently drop the other's — the whole tile, every layer in it, not just the
    colliding feature. On screen that is a hard seam down the boundary.

    tile-join concatenates rather than de-duplicating, so it is only safe on
    archives that do not hold the same feature twice; ``build_overlay``'s
    ``clip_bbox`` is what guarantees that. ``progress_cb(pct)`` receives
    tile-join's 0-100 progress (multi-source path only). ``cancel`` lets the
    watcher kill the tile-join. Returns the source count.
    """
    srcs = [s for s in sources if Path(s).exists()]
    if not srcs:
        return 0
    output_path = Path(output_path)
    # Keep the .pmtiles suffix on the temp path — tile-join, like tippecanoe,
    # picks its output format from the extension (a "*.tmp" path emits MBTiles).
    tmp = output_path.with_suffix(".building" + output_path.suffix)
    tmp.unlink(missing_ok=True)
    try:
        if len(srcs) == 1:
            shutil.copy2(srcs[0], str(tmp))
        else:
            _join_shared_only(srcs, tmp, progress_cb=progress_cb, cancel=cancel)
        os.replace(str(tmp), str(output_path))
    finally:
        tmp.unlink(missing_ok=True)
    return len(srcs)


def _takes_detail(cb) -> bool:
    import inspect
    try:
        return len(inspect.signature(cb).parameters) >= 2
    except (TypeError, ValueError):
        return False


def _join_shared_only(srcs: list[str], output: Path, progress_cb=None, cancel=None) -> None:
    """tile-join only the tiles two or more regions share; byte-copy the rest.

    A tile only one region has needs no union — its bytes already are the
    answer — and that is nearly every tile: regions share only the band along a
    common edge and the coarse zooms where one tile spans several. tile-joining
    everything decoded and re-encoded every tile of every region on every
    download, so adding a 20 km square beside a state-sized area spent 6.4 of its
    7.7 minutes re-joining the state (measured 2026-10-14). Now the shared tiles
    are pulled into small per-region archives, tile-joined, and laid over a
    byte-copy merge of everything, last so their union wins.
    """
    from pmtiles.reader import MmapSource, Reader, all_tiles
    from pmtiles.tile import zxy_to_tileid
    from pmtiles.writer import write as pmtiles_write

    from app.services import custom_merge

    from app.services import tile_archives

    def report(pct, detail):
        if progress_cb is not None:
            progress_cb(pct, detail) if _takes_detail(progress_cb) else progress_cb(pct)

    # Ids from the directories alone: which tiles two parts share is a
    # question about addresses, not contents (it used to read every tile).
    seen: set[int] = set()
    shared: set[int] = set()
    for src in srcs:
        for tid in tile_archives.tile_ids(src):
            if tid in seen:
                shared.add(tid)
            else:
                seen.add(tid)
    del seen
    if cancel is not None:
        cancel.raise_if_cancelled()
    report(10, "Finding shared tiles…")

    work = output.with_name(output.stem + ".shared")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        parts: list[str] = []
        if shared:
            for i, src in enumerate(srcs):
                part = work / f"part{i}.pmtiles"
                # Only the shared tiles' bytes are read.
                if tile_archives.copy_subset(src, part, shared.__contains__):
                    parts.append(str(part))

        layers = list(srcs)
        if len(parts) >= 2:
            joined = work / "joined.pmtiles"
            _run(["tile-join", "-o", str(joined), "--force", "--no-tile-size-limit", *parts],
                 "tile-join shared overlay tiles", cancel=cancel)
            layers.append(str(joined))
        logger.info("Overlay merge: %d sources, %d shared tiles tile-joined", len(srcs), len(shared))
        custom_merge.merge_archives(
            layers, str(output), prototype=srcs[-1],
            progress=lambda done, total: report(20 + 80 * done / max(total, 1), "Adding trails…"))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _run(cmd: list[str], label: str, progress_cb=None, timeout: int = 7200,
         cancel=None) -> None:
    """Run a subprocess, optionally scraping a stderr percentage into progress_cb.

    When ``cancel`` (a download_cancel.CancelToken) is given the process is run
    via Popen and registered so the cancel watcher can kill it; a cancel-kill is
    re-raised as DownloadCancelled rather than a generic failure.
    """
    logger.info("Running: %s", " ".join(str(c) for c in cmd))
    if progress_cb is None and cancel is None:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            raise RuntimeError(f"{label} failed (exit {r.returncode}): "
                               f"{((r.stderr or '') + (r.stdout or '')).strip()[:600]}")
        return

    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                            stderr=subprocess.PIPE, bufsize=0)
    if cancel is not None:
        cancel.add_proc(proc)
    tail = b""
    last = -1.0
    try:
        while True:
            chunk = proc.stderr.read(256) if proc.stderr else b""
            if not chunk:
                break
            tail = (tail + chunk)[-512:]
            if progress_cb is not None:
                for m in _PCT_RE.finditer(tail.decode("utf-8", "replace")):
                    pct = float(m.group(1))
                    if pct != last:
                        last = pct
                        try:
                            progress_cb(pct)
                        except Exception:
                            pass
    finally:
        proc.wait(timeout=timeout)
        if cancel is not None:
            cancel.discard_proc(proc)
    if cancel is not None and cancel.cancelled():
        from app.services.download_cancel import DownloadCancelled
        raise DownloadCancelled()
    if proc.returncode != 0:
        raise RuntimeError(f"{label} failed (exit {proc.returncode})")
