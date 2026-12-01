# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The overlay keeps only the attributes something reads.

Every attribute is carried in every tile at every zoom a feature appears in,
so one nothing reads is pure weight (docs/map-performance-audit.md §4.2 item
5). tippecanoe_writer.OVERLAY_ATTRIBUTES is the allow-list; these tests hold it
to the styles that read the tiles and to the builders that write them.
"""

import json
import shutil
from pathlib import Path

import pytest
from shapely.geometry import LineString, box

from app.routes.regions import thematic
from app.scripts import overlay_attributes as inventory
from app.services import (area_builder, infra_builder, landuse_builder, trail_builder,
                          trail_classify, water_builder)
from app.services import tippecanoe_writer as tw

STATIC = Path(__file__).resolve().parents[2] / "app" / "static"


def _emitted_by_builders() -> dict[str, set[str]]:
    """Every property key the overlay builders emit, over tags that reach each
    of their optional fields (pistes, long-distance routes, nested public land)."""
    keys = {layer: set() for layer in tw.OVERLAY_ATTRIBUTES}
    for tags in ({"highway": "path", "surface": "gravel", "sac_scale": "hiking"},
                 {"highway": "track", "tracktype": "grade3"},
                 {"piste:type": "downhill", "piste:difficulty": "easy", "piste:grooming": "classic"}):
        keys["trails"] |= set(trail_classify.classify(tags, 1000.0)[0])
    relation = {"type": "relation", "tags": {"route": "hiking", "network": "nwn", "name": "A Long Trail"},
                "members": [{"type": "way", "geometry": [{"lon": 10.0, "lat": 45.0}, {"lon": 10.1, "lat": 45.1}]}]}
    for _, props, _ in trail_builder._route_features([relation]):
        keys["trails"] |= set(props)
    keys["water"] |= set(water_builder.classify_water({"waterway": "stream", "intermittent": "yes"}, 900.0)[0])
    keys["infra"] |= set(infra_builder.classify_infra({"power": "line", "bridge": "yes"}, 900.0)[0])
    keys["areas"] |= set(area_builder.classify_feature({"natural": "wood"}, box(10.0, 45.0, 10.1, 45.1))[0])
    # A wilderness inside a forest: the nested case is the one that bakes the
    # enclosing area's name onto the inner boundary. Both in a region, so the
    # `region` tag is emitted too.
    groups = {("us", "forest", "National Forest", "public", "A Forest"): [4, [box(10.0, 45.0, 10.6, 45.5)]],
              ("us", "wilderness", "Wilderness Area", "public", "A Wilderness"): [4, [box(10.2, 45.15, 10.4, 45.3)]]}
    for _, props, _ in landuse_builder.dissolve_groups(groups):
        keys["landuse"] |= set(props)
    return keys


def test_every_attribute_a_builder_emits_is_kept_or_dropped_on_purpose():
    """A property a builder starts emitting must be put in the allow-list or
    the drop list. Without this, a new attribute would vanish from the tiles
    silently and the style written for it would match nothing."""
    for layer, emitted in _emitted_by_builders().items():
        known = tw.OVERLAY_ATTRIBUTES[layer] | set(tw.OVERLAY_DROPPED.get(layer, {}))
        assert emitted - known == set(), layer
        assert not tw.OVERLAY_ATTRIBUTES[layer] & set(tw.OVERLAY_DROPPED.get(layer, {})), layer


def test_every_attribute_a_served_style_reads_from_the_overlay_is_kept():
    """The phone's style and the backdrops are built from the same layer code as
    the web map's. If one starts reading an overlay attribute that the build
    drops, the layer silently matches nothing: on the phone and the web both."""
    styles = sorted(STATIC.glob("*style*.json"))
    assert any(p.name == "map_style.json" for p in styles)
    for path in styles:
        reads = inventory.style_reads(json.loads(path.read_text()))
        for layer, keys in reads.items():
            assert "*" not in keys, f"{path.name} reads every property of {layer}"
            missing = set(keys) - tw.OVERLAY_ATTRIBUTES[layer]
            assert missing == set(), f"{path.name} reads {sorted(missing)} from {layer}"


def test_the_inventory_finds_reads_in_expressions_legacy_filters_and_text_tokens():
    """The allow-list is only as good as the inventory behind it: a read it
    misses is an attribute dropped from under a layer."""
    style = {"layers": [
        {"id": "a", "source": "overlay", "source-layer": "trails",
         "filter": ["all", ["==", ["get", "kind"], "path"], ["has", "bridge"]],
         "layout": {"text-field": "{name}"}},
        {"id": "b", "source": "tiles", "source-layer": "ov_water", "filter": ["==", "intermittent", 1]},
        {"id": "c", "source": "tiles", "source-layer": "ov_landuse", "paint": {"text-color": ["get", "cat"]}},
        {"id": "d", "source": "basemap", "source-layer": "roads", "filter": ["get", "surface"]},
    ]}
    reads = inventory.style_reads(style)
    assert set(reads["trails"]) == {"kind", "bridge", "name"}
    assert set(reads["water"]) == {"intermittent"}
    assert set(reads["landuse"]) == {"cat"}
    assert "roads" not in reads and "surface" not in str(dict(reads))


def test_a_trail_is_written_without_the_attributes_nothing_reads():
    """surface and tracktype are on every trail and read by no layer (only
    `paved` and `kind`, derived from them, are drawn)."""
    props, mz = trail_classify.classify(
        {"highway": "track", "tracktype": "grade3", "surface": "gravel", "name": "A Track"}, 2000.0)
    feat = json.loads(thematic._ndjson_feature_line(LineString([(0, 0), (1, 1)]), props, mz, "trails"))
    written = feat["properties"]
    assert "surface" not in written and "tracktype" not in written
    assert written["kind"] == "track" and written["paved"] == 0 and written["name"] == "A Track"
    assert feat["tippecanoe"] == {"minzoom": mz}


def test_features_to_ndjson_trims_only_an_overlay_layer(tmp_path):
    """The landuse dissolve writes through features_to_ndjson; the POI and
    long-trail archives write through it too, and must keep what they pass."""
    props = {"cat": "forest", "name": "A Forest", "boundary_host": 1, "side": 1, "min_zoom": 7}
    trimmed, kept = tmp_path / "landuse.ndjson", tmp_path / "routes.ndjson"
    tw.features_to_ndjson([(box(0, 0, 1, 1), dict(props), 7)], trimmed, layer="landuse")
    tw.features_to_ndjson([(box(0, 0, 1, 1), dict(props), 7)], kept)
    assert json.loads(trimmed.read_text())["properties"] == {
        "cat": "forest", "name": "A Forest", "side": 1, "min_zoom": 7}
    assert json.loads(kept.read_text())["properties"] == props


def test_public_land_keeps_its_region_and_label_z(tmp_path):
    """The style shows an overlay's public land only where no installed pack
    holds its `region`, and a name from its `label_z`. Trimmed off, every
    overlay feature would be drawn again under the pack, and every name would
    wait for the z11 fall-back."""
    groups = {("us", "forest", "National Forest", "public", "A Forest"): [4, [box(10.0, 45.0, 10.6, 45.5)]]}
    out = tmp_path / "landuse.ndjson"
    tw.features_to_ndjson(landuse_builder.dissolve_groups(groups), out, layer="landuse")
    written = [json.loads(line) for line in out.read_text().splitlines()]
    assert written and all(f["properties"]["region"] == "us" for f in written)
    [label] = [f for f in written if f["properties"].get("label") == 1]
    assert label["properties"]["label_z"] == label["tippecanoe"]["minzoom"]


@pytest.mark.skipif(shutil.which("tippecanoe") is None, reason="tippecanoe not installed")
def test_the_inventory_reads_the_attributes_a_built_archive_carries(tmp_path):
    """The inventory script reads archives with its own minimal PMTiles/MVT
    decoder (so it runs on a host without the backend's packages); it must
    see what tippecanoe wrote."""
    nd = tmp_path / "trails.ndjson"
    tw.features_to_ndjson([(LineString([(-122.4, 37.7), (-122.3, 37.8)]),
                            {"kind": "path", "name": "A Path", "surface": "dirt", "min_zoom": 9}, 9)],
                          nd, layer="trails")
    out = tmp_path / "overlay.pmtiles"
    tw.build_overlay({"trails": nd}, out, min_zoom=9, max_zoom=11)
    found = inventory.tile_attributes(out)
    assert set(found["trails"]) == {"kind", "name", "min_zoom"}
    assert found["trails"]["kind"][1:] == [9, 11]
