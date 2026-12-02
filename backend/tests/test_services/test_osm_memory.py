# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reading OSM data on a server with 4 GB of memory, where the defaults of
osmium and pyosmium alone needed more than that for one area."""

import textwrap

import pytest

from app.services import machine
from app.services.osm_source import osmium_runner, streaming


@pytest.fixture
def osmium_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(osmium_runner, "_osm_dir", lambda: tmp_path)
    calls = []

    def run(args, timeout=1800, cancel=None):
        calls.append(args)
        out = args[args.index("-o") + 1]
        open(out, "wb").write(b"pbf")
        return True
    monkeypatch.setattr(osmium_runner, "_run_osmium", run)
    return calls


def _sources(tmp_path, n):
    paths = []
    for i in range(n):
        p = tmp_path / f"s{i}.filtered.osm.pbf"
        p.write_bytes(b"source")
        paths.append(p)
    return paths


def test_without_room_to_cut_the_box_the_sources_are_read_whole(tmp_path, osmium_calls, monkeypatch):
    """`osmium extract` needs about 4 GB whatever its input, and was killed
    on every attempt on a small server."""
    monkeypatch.setattr(machine, "available_bytes", lambda: 3 * 1024**3)
    out = osmium_runner._extract_region((0, 0, 1, 1), _sources(tmp_path, 2))
    assert [c[0] for c in osmium_calls] == ["merge"]
    assert out.exists()


def test_one_source_read_whole_is_a_temp_name_not_the_cache(tmp_path, osmium_calls, monkeypatch):
    """The build deletes the file it is given; the cached extract must survive."""
    monkeypatch.setattr(machine, "available_bytes", lambda: 3 * 1024**3)
    [source] = _sources(tmp_path, 1)
    out = osmium_runner._extract_region((0, 0, 1, 1), source)
    out.unlink()
    assert source.read_bytes() == b"source"
    assert osmium_calls == []


def test_reading_the_sources_whole_is_refused_on_a_disk_too_small_for_it(tmp_path, osmium_calls, monkeypatch):
    """The build's disk check sizes the area from its box; read whole, the
    export is several times larger and filled the disk after the merge."""
    from collections import namedtuple
    monkeypatch.setattr(machine, "available_bytes", lambda: 3 * 1024**3)
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr("shutil.disk_usage", lambda path: usage(0, 0, 1 << 29))
    with pytest.raises(RuntimeError, match="Not enough disk space"):
        osmium_runner._extract_region((0, 0, 1, 1), _sources(tmp_path, 2))
    assert osmium_calls == []


def test_with_room_the_box_is_cut_out(tmp_path, osmium_calls, monkeypatch):
    monkeypatch.setattr(machine, "available_bytes", lambda: 16 * 1024**3)
    osmium_runner._extract_region((0, 0, 1, 1), _sources(tmp_path, 2))
    assert [c[0] for c in osmium_calls] == ["extract", "extract", "merge"]


def test_osmium_reads_ahead_only_a_little(monkeypatch):
    """Its default read-ahead held 1.3 GB merging ten extracts; 372 MB at two
    blocks, for the same file."""
    seen = {}
    monkeypatch.setattr(osmium_runner.subprocess, "run", lambda cmd, **kw: seen.update(kw["env"]))
    osmium_runner._run_osmium(["fileinfo", "x"])
    assert seen["OSMIUM_MAX_INPUT_QUEUE_SIZE"] == "2"


def test_the_export_keeps_node_locations_on_file(tmp_path, monkeypatch):
    """In memory, osmium's index held 1.2 GB for one area."""
    args = []
    monkeypatch.setattr(streaming, "_run_osmium", lambda a, **kw: args.extend(a) or False)
    streaming.export_geojson(tmp_path / "area.osm.pbf")
    assert args[args.index("-i") + 1] == "sparse_file_array"


def test_route_relations_come_out_with_their_ways_geometry(tmp_path):
    """The pass was rewritten to hold less (4 GB at peak for one area); what
    it hands the trail builder must be what it was."""
    osm = tmp_path / "routes.osm"
    osm.write_text(textwrap.dedent("""\
        <?xml version='1.0' encoding='UTF-8'?>
        <osm version="0.6">
          <node id="1" lat="45.0" lon="-120.0"/>
          <node id="2" lat="45.1" lon="-120.1"/>
          <node id="3" lat="45.2" lon="-120.2"/>
          <way id="10"><nd ref="1"/><nd ref="2"/></way>
          <way id="11"><nd ref="2"/><nd ref="3"/></way>
          <way id="12"><nd ref="1"/><nd ref="3"/></way>
          <relation id="100">
            <member type="way" ref="10" role=""/><member type="way" ref="11" role="main"/>
            <tag k="route" v="hiking"/><tag k="name" v="Ridge Trail"/>
          </relation>
          <relation id="101"><member type="way" ref="12" role=""/><tag k="route" v="bicycle"/></relation>
        </osm>
        """))
    rels = list(streaming.parse_route_relations(osm))
    assert len(rels) == 1
    rel = rels[0]
    assert rel["id"] == 100 and rel["tags"]["name"] == "Ridge Trail"
    assert [m["role"] for m in rel["members"]] == ["", "main"]
    assert rel["members"][1]["geometry"] == [{"lon": -120.1, "lat": 45.1}, {"lon": -120.2, "lat": 45.2}]
