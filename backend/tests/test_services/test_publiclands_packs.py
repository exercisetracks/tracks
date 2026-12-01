# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Public-lands packs (services.publiclands_packs): fetched, checked, installed
atomically, imported by hand, and joined into the master the map serves.

A pack is data this server fetches and then serves to every browser and phone,
so most of these tests are of what must *not* get in: the wrong host, the
wrong bytes, too many bytes, the wrong file. GitHub is played by an
httpx.MockTransport, so nothing here touches the network.
"""

import gzip
import hashlib
import json
import os
import shutil
import socket
import threading
import time
from types import SimpleNamespace

import httpx
import mapbox_vector_tile
import pytest
from pmtiles.reader import MmapSource, all_tiles
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write

from app.config import settings
from app.services import global_download_tracker as tracker_module
from app.services import map_hosts, map_store, region_registry
from app.services import publiclands_packs as plp

# Taken before the conftest replaces it for every test (silence_publiclands_checks).
_real_request_refresh = plp.request_refresh
tracker = tracker_module.global_download_tracker

INDEX = "https://github.com/example/packs/releases/download/publiclands/index.json"
RELEASE = "https://github.com/example/packs/releases/download/publiclands/{r}.pmtiles"
ASSET = "https://release-assets.githubusercontent.com/example/{r}.pmtiles"
AREA = [10.0, 10.0, 11.0, 11.0]
NEAR = [5.0, 5.0, 15.0, 15.0]
FAR = [50.0, 50.0, 60.0, 60.0]
LEFT, RIGHT = (256, 256, 1024, 1024), (2048, 2048, 3072, 3072)


def _tile(region, square):
    x0, y0, x1, y1 = square
    return gzip.compress(mapbox_vector_tile.encode([{"name": "landuse", "features": [{
        "geometry": f"POLYGON (({x0} {y0}, {x1} {y0}, {x1} {y1}, {x0} {y1}, {x0} {y0}))",
        "properties": {"cat": "federal", "region": region}}]}]), mtime=0)


def make_pack(path, region="us", zxys=((4, 3, 5), (5, 6, 10)), *, square=LEFT, tag="default",
              tile_compression=Compression.GZIP):
    """A small, real public-lands pack: gzipped vector tiles with one square of
    public land each, and the metadata tag a pack carries."""
    if tag == "default":
        tag = {"schema": 1, "region": region, "name": region.upper(), "built": "2026-01-01",
               "source": "test", "classify_version": 1}
    meta = {"name": f"{region} public lands", "format": "pbf",
            "vector_layers": [{"id": "landuse", "fields": {"cat": "String", "region": "String"}}]}
    if tag is not None:
        meta[plp.META_KEY] = tag
    path.parent.mkdir(parents=True, exist_ok=True)
    with write(str(path)) as w:
        for zxy in sorted(zxys, key=lambda t: zxy_to_tileid(*t)):
            w.write_tile(zxy_to_tileid(*zxy), _tile(region, square))
        w.finalize({"tile_type": TileType.MVT, "tile_compression": tile_compression,
                    "min_lon_e7": -1800000000, "min_lat_e7": -850000000,
                    "max_lon_e7": 1800000000, "max_lat_e7": 850000000,
                    "center_lon_e7": 0, "center_lat_e7": 0, "center_zoom": 0}, meta)
    return path


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tiles(path):
    """{tile id: decoded tile} of an archive."""
    out = {}
    with open(path, "rb") as f:
        for (z, x, y), data in all_tiles(MmapSource(f)):
            if data[:2] == b"\x1f\x8b":
                data = gzip.decompress(data)
            out[zxy_to_tileid(z, x, y)] = mapbox_vector_tile.decode(data)
    return out


def _streamed(body):
    """A 200 whose body arrives as a stream, as from the network. (A Response
    made from bytes has already read them, and cannot be streamed raw.)"""
    return httpx.Response(200, headers={"content-length": str(len(body))},
                          stream=httpx.ByteStream(body))


class Web:
    """A pretend GitHub: answers by URL, 404 for anything else, and keeps a
    list of everything it was asked for."""

    def __init__(self):
        self.routes = {}
        self.asked = []

    def __call__(self, request):
        url = str(request.url)
        self.asked.append(url)
        answer = self.routes.get(url)
        return answer(request) if answer else httpx.Response(404)

    def file(self, url, body):
        self.routes[url] = lambda request: _streamed(body)

    def redirect(self, url, to):
        self.routes[url] = lambda request: httpx.Response(302, headers={"location": to})

    def offer(self, pack, region="us", *, bbox=NEAR, sha=None, size=None):
        """Publish `pack` as a release asset, the way GitHub serves one (a
        redirect to its asset host); returns its index entry."""
        self.redirect(RELEASE.format(r=region), ASSET.format(r=region))
        self.file(ASSET.format(r=region), pack.read_bytes())
        return {"region": region, "name": region.upper(), "url": RELEASE.format(r=region),
                "size": pack.stat().st_size if size is None else size,
                "sha256": _sha(pack) if sha is None else sha, "built": "2026-01-01", "bbox": bbox}

    def publish(self, *entries):
        body = json.dumps({"schema": 1, "packs": list(entries)}).encode()
        self.file(INDEX, body)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A map directory of its own, one area, the index at INDEX, and a tracker
    that writes beside them rather than into the real /map-data."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path / "map-data"))
    monkeypatch.setattr(settings, "publiclands_index_url", INDEX)
    monkeypatch.setattr(tracker_module, "_STATE_FILE", tmp_path / "download_state.json")
    areas = [{"id": 1, "status": "installed", "bbox": list(AREA)}]
    monkeypatch.setattr(region_registry, "list_active", lambda: [dict(a) for a in areas])
    web = Web()
    monkeypatch.setattr(plp, "_transport", httpx.MockTransport(web))
    reloads = []
    monkeypatch.setattr(map_store, "write_reload_trigger", lambda: reloads.append(1))
    return SimpleNamespace(web=web, areas=areas, reloads=reloads, built=tmp_path / "built")


def _import(env, pack, name=None):
    plp.import_dir().mkdir(parents=True, exist_ok=True)
    return shutil.copyfile(pack, plp.import_dir() / (name or pack.name))


# ── Fetching ─────────────────────────────────────────────────────────────────

def test_a_pack_an_area_reaches_is_fetched_checked_and_served(env):
    """The whole way through: from the index, through GitHub's redirect, onto
    disk, into the master, with the record that lets the next check skip it
    and a reload so the tile server opens it."""
    pack = make_pack(env.built / "us.pmtiles", "us")
    env.web.publish(env.web.offer(pack, "us"))

    state = plp.ensure_publiclands()

    assert state["errors"] == [] and state["index_error"] is None
    assert plp.pack_path("us").read_bytes() == pack.read_bytes()
    record = json.loads(plp.record_path("us").read_text())
    assert (record["sha256"], record["size"], record["built"]) == (
        _sha(pack), pack.stat().st_size, "2026-01-01")
    assert os.path.samefile(plp.master_path(), plp.pack_path("us"))
    assert plp.master_regions() == ["us"]
    assert env.reloads
    assert ASSET.format(r="us") in env.web.asked
    assert tracker.get_state("publiclands")["status"] == "complete"
    assert not list(plp.packs_dir().glob("*.downloading.pmtiles"))


def test_a_pack_already_installed_is_not_fetched_again(env):
    """The record's sha256 is what says a pack is current. Without it every
    start and every area change would download gigabytes again."""
    pack = make_pack(env.built / "us.pmtiles", "us")
    env.web.publish(env.web.offer(pack, "us"))
    plp.ensure_publiclands()
    env.web.asked.clear()
    env.reloads.clear()

    plp.ensure_publiclands()

    assert env.web.asked == [INDEX]
    assert env.reloads == [], "nothing changed, so the tile server is not told to reopen"


def test_a_pack_no_area_reaches_is_offered_but_not_fetched(env):
    """A pack is wanted only where there is an area. Fetching every pack the
    index lists would put a country's public land on every server."""
    pack = make_pack(env.built / "us.pmtiles", "us")
    env.web.publish(env.web.offer(pack, "us", bbox=FAR))

    plp.ensure_publiclands()

    assert not plp.pack_path("us").exists()
    assert ASSET.format(r="us") not in env.web.asked
    offered = plp.status()["offered"]
    assert [(o["region"], o["wanted"], o["installed"]) for o in offered] == [("us", False, False)]


def test_a_pack_whose_sha256_is_not_the_indexs_is_not_installed(env):
    """The bytes must be the bytes the index describes: a corrupted, cut or
    swapped transfer is refused, and leaves nothing behind."""
    pack = make_pack(env.built / "us.pmtiles", "us")
    env.web.publish(env.web.offer(pack, "us", sha="0" * 64))

    state = plp.ensure_publiclands()

    assert not plp.pack_path("us").exists() and not plp.master_path().exists()
    assert any("sha256" in e for e in state["errors"])
    assert tracker.get_state("publiclands")["status"] == "error"
    assert not list(plp.packs_dir().glob("*.downloading.pmtiles"))


@pytest.mark.parametrize("how", ["declared", "streamed"])
def test_a_pack_larger_than_the_index_says_is_cut_off(env, how):
    """The index's size is a cap, checked against the Content-Length and
    again against every byte streamed, so a host that sends more (or never
    stops) cannot fill the disk."""
    pack = make_pack(env.built / "us.pmtiles", "us")
    body = pack.read_bytes()
    entry = env.web.offer(pack, "us")
    if how == "declared":
        entry["size"] = len(body) - 10
        expect = "the index says"
    else:
        # No Content-Length: chunked, and more than declared.
        env.web.routes[ASSET.format(r="us")] = lambda request: httpx.Response(
            200, content=iter([body, b"\0" * 4096]))
        expect = "ran past"
    env.web.publish(entry)

    state = plp.ensure_publiclands()

    assert not plp.pack_path("us").exists()
    assert any(expect in e for e in state["errors"]), state["errors"]
    assert not list(plp.packs_dir().glob("*.downloading.pmtiles"))


def test_a_redirect_off_githubs_release_hosts_is_refused_not_followed(env):
    """Each hop is checked before it is requested, so a redirect elsewhere
    (a compromised link, a misconfigured mirror) never reaches that host."""
    pack = make_pack(env.built / "us.pmtiles", "us")
    entry = env.web.offer(pack, "us")
    env.web.redirect(RELEASE.format(r="us"), "https://downloads.example.net/us.pmtiles")
    env.web.file("https://downloads.example.net/us.pmtiles", pack.read_bytes())
    env.web.publish(entry)

    state = plp.ensure_publiclands()

    assert not plp.pack_path("us").exists()
    assert not any("example.net" in url for url in env.web.asked)
    assert any("release hosts" in e for e in state["errors"]), state["errors"]


@pytest.mark.parametrize("url", [
    "http://github.com/example/packs/releases/download/publiclands/index.json",
    "https://github.com:8443/example/index.json",
    "https://someone:secret@github.com/example/index.json",
    "https://github.com.example.net/index.json",
    "https://raw.githubusercontent.com/example/index.json",
    "ftp://github.com/index.json",
    "not a url at all",
])
def test_only_plain_https_addresses_on_githubs_release_hosts_are_fetched(url):
    """The setting can point at another release, but never at another host,
    port or scheme: a planted or mistyped address cannot make this server
    fetch from (or probe) anything else."""
    with pytest.raises(plp.Refused):
        plp._check_url(url)


def test_an_http_index_address_is_refused_before_anything_is_fetched(env, monkeypatch):
    """Over plain http anyone on the path could hand this server an index and
    the packs to go with it."""
    monkeypatch.setattr(settings, "publiclands_index_url", INDEX.replace("https://", "http://"))

    state = plp.ensure_publiclands()

    assert env.web.asked == []
    assert "https" in state["index_error"]


def test_an_index_that_is_not_published_yet_is_no_toast(env):
    """Until the maintainer publishes the first pack, the default address is a
    404 on every server. That must cost nothing: no error in the download
    toast, only a line in the status."""
    state = plp.ensure_publiclands()

    assert "404" in state["index_error"]
    assert state["errors"] == []
    assert tracker.get_state("publiclands") is None


def test_an_index_larger_than_its_cap_is_refused(env):
    """The index is read into memory, so it is capped too (1 MiB)."""
    env.web.file(INDEX, b" " * (plp.MAX_INDEX_BYTES + 1))

    state = plp.ensure_publiclands()

    assert "larger than 1 MiB" in state["index_error"]


def test_a_dns_filter_blocking_github_is_shown_with_every_host_to_allow(env, monkeypatch):
    """A filter answering 0.0.0.0 for GitHub fails quietly otherwise. Say so
    where downloads are shown, naming every host to allow in one go."""
    def resolve(host, port, *a, **kw):
        ip = "0.0.0.0" if host == "github.com" else "203.0.113.7"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]
    monkeypatch.setattr(map_hosts, "_resolve", resolve)

    plp.ensure_publiclands()

    assert env.web.asked == []
    error = tracker.get_state("publiclands")["error"]
    assert "public-lands packs cannot download" in error
    for host in map_hosts.PUBLICLANDS_HOSTS:
        assert host in error


def test_an_index_entry_that_fails_a_check_is_skipped_and_the_rest_kept():
    """One bad line in the index must not stop every other region's pack, and
    no entry can name a path, a host or a size outside the rules."""
    good = {"region": "us", "name": "US", "url": RELEASE.format(r="us"), "size": 1000,
            "sha256": "A" * 64, "built": "2026-01-01", "bbox": NEAR}
    entries = plp.parse_index({"schema": 1, "packs": [
        good,
        {**good, "region": "../etc"},
        {**good, "region": "ca", "size": 5 << 30},
        {**good, "region": "mx", "size": True},
        {**good, "region": "fr", "url": "http://github.com/x.pmtiles"},
        {**good, "region": "de", "sha256": "not hex"},
        {**good, "region": "it", "bbox": [0, 10, 1, 5]},
        {**good, "region": "es", "bbox": [0, 0, 1, float("nan")]},
        dict(good),
        "not an object",
    ]})
    assert [e["region"] for e in entries] == ["us"]
    assert entries[0]["sha256"] == "a" * 64
    with pytest.raises(plp.Refused):
        plp.parse_index({"schema": 2, "packs": []})


def test_a_bbox_across_180_degrees_reaches_areas_on_both_sides_and_not_between():
    """west > east is a box that crosses 180°. Read as west < east it would
    span the rest of the globe, and every server would fetch the pack."""
    box = [170.0, -10.0, -170.0, 10.0]
    assert plp._intersects(box, [175.0, 0.0, 176.0, 1.0])
    assert plp._intersects(box, [-175.0, 0.0, -174.0, 1.0])
    assert not plp._intersects(box, [0.0, 0.0, 1.0, 1.0])
    assert not plp._intersects(box, [175.0, 20.0, 176.0, 21.0])


# ── Checking ─────────────────────────────────────────────────────────────────

def test_a_file_that_is_not_a_pmtiles_archive_is_refused(env):
    """The sha256 only says the bytes are the index's. What is installed must
    also be an archive the tile server can read."""
    junk = env.built / "us.pmtiles"
    junk.parent.mkdir(parents=True)
    junk.write_bytes(b"not a map " * 50)
    env.web.publish(env.web.offer(junk, "us"))

    state = plp.ensure_publiclands()

    assert not plp.pack_path("us").exists()
    assert any("not a PMTiles archive" in e for e in state["errors"]), state["errors"]


def test_a_pack_whose_metadata_names_another_region_is_refused(env):
    """The index says which region a URL is for; a pack that says otherwise is
    in the wrong place, and installed it would be listed (and filtered) as the
    wrong region."""
    pack = make_pack(env.built / "us.pmtiles", "ca")
    env.web.publish(env.web.offer(pack, "us"))

    state = plp.ensure_publiclands()

    assert not plp.pack_path("us").exists() and not plp.pack_path("ca").exists()
    assert any("pack for ca, not us" in e for e in state["errors"]), state["errors"]


@pytest.mark.parametrize("change, expect", [
    ({"tag": None}, "not a public-lands pack"),
    ({"tag": {"schema": 2, "region": "us"}}, "not a public-lands pack"),
    ({"tag": {"schema": 1, "region": "../x"}}, "names no region"),
    ({"tile_compression": Compression.NONE}, "not gzipped"),
    ({"truncate": True}, "incomplete"),
])
def test_what_is_not_a_public_lands_pack_is_refused(tmp_path, change, expect):
    """The checks a file must pass whatever route it came by, the index or a
    drop into import/."""
    path = make_pack(tmp_path / "x.pmtiles", "us",
                     **{k: v for k, v in change.items() if k != "truncate"})
    if change.get("truncate"):
        with open(path, "r+b") as f:
            f.truncate(path.stat().st_size - 10)
    with pytest.raises(plp.Refused, match=expect):
        plp.check_pack(path)


def test_a_tag_written_as_a_json_string_is_read(tmp_path):
    """tippecanoe's tools keep only string-valued metadata, so a pack built
    through them carries its tag as JSON in a string."""
    tag = json.dumps({"schema": 1, "region": "us", "name": "US", "built": "2026-01-01"})
    path = make_pack(tmp_path / "x.pmtiles", "us", tag=tag)
    assert plp.check_pack(path, "us")["region"] == "us"


# ── Installing ───────────────────────────────────────────────────────────────

def test_an_updated_pack_replaces_the_old_one_only_once_it_has_been_checked(env):
    """While the new pack streams in, the old pack and master serve; then
    both are swapped by rename, so no reader ever sees half a pack."""
    v1 = make_pack(env.built / "v1" / "us.pmtiles", "us", square=LEFT)
    env.web.publish(env.web.offer(v1, "us"))
    plp.ensure_publiclands()
    old_master = plp.master_path().stat().st_ino

    v2 = make_pack(env.built / "v2" / "us.pmtiles", "us", square=RIGHT)
    entry = env.web.offer(v2, "us")
    seen = {}

    def serve_v2(request):
        seen["pack"] = plp.pack_path("us").read_bytes()
        seen["master"] = plp.master_path().read_bytes()
        return _streamed(v2.read_bytes())
    env.web.routes[ASSET.format(r="us")] = serve_v2
    env.web.publish(entry)

    plp.ensure_publiclands()

    assert seen == {"pack": v1.read_bytes(), "master": v1.read_bytes()}
    assert plp.pack_path("us").read_bytes() == v2.read_bytes()
    assert plp.master_path().read_bytes() == v2.read_bytes()
    assert plp.master_path().stat().st_ino != old_master
    assert json.loads(plp.record_path("us").read_text())["sha256"] == _sha(v2)


def test_a_failed_update_leaves_the_old_pack_serving(env):
    """A refused download must not take the pack it would have replaced with
    it: the map keeps the public land it had."""
    v1 = make_pack(env.built / "v1" / "us.pmtiles", "us", square=LEFT)
    env.web.publish(env.web.offer(v1, "us"))
    plp.ensure_publiclands()

    v2 = make_pack(env.built / "v2" / "us.pmtiles", "us", square=RIGHT)
    env.web.publish(env.web.offer(v2, "us", sha="0" * 64))
    plp.ensure_publiclands()

    assert plp.pack_path("us").read_bytes() == v1.read_bytes()
    assert plp.master_path().read_bytes() == v1.read_bytes()
    assert plp.master_regions() == ["us"]


def test_what_a_killed_run_left_half_written_is_removed(env, monkeypatch):
    """A restart part-way through a download or a join leaves temp files of
    up to gigabytes; the next check removes them before anything else, and
    clears the "downloading" the toast was left showing."""
    monkeypatch.setattr(settings, "publiclands_index_url", "")
    plp.packs_dir().mkdir(parents=True)
    leftovers = [plp._partial_path("us"), plp.packs_dir() / "us.json.tmp",
                 plp._master_temp("linking"), plp._master_temp("joining"),
                 plp._master_temp("writing")]
    for p in leftovers:
        p.write_bytes(b"half")
    tracker.register("publiclands", "Public lands", "")
    tracker.start("publiclands")

    plp.ensure_publiclands()

    assert [p for p in leftovers if p.exists()] == []
    assert tracker.get_state("publiclands")["status"] == "complete"


# ── Importing ────────────────────────────────────────────────────────────────

def test_a_pack_dropped_into_import_is_installed(env, monkeypatch):
    """An offline server's route, and a hand-built pack's: the same checks
    but the sha256 (there is none to compare with), then moved into place."""
    monkeypatch.setattr(settings, "publiclands_index_url", "")
    pack = make_pack(env.built / "x.pmtiles", "us")
    dropped = _import(env, pack, "my-pack.pmtiles")

    state = plp.ensure_publiclands()

    assert state["errors"] == []
    assert not dropped.exists()
    assert plp.pack_path("us").read_bytes() == pack.read_bytes()
    record = json.loads(plp.record_path("us").read_text())
    assert record["source"] == "import" and record["sha256"] == _sha(pack)
    assert plp.master_regions() == ["us"]
    assert env.web.asked == []


def test_a_file_in_import_that_fails_its_checks_stays_where_it_is(env, monkeypatch):
    """An admin's file is never deleted for failing: it may be still copying,
    or worth a second look. The failure is reported where downloads are."""
    monkeypatch.setattr(settings, "publiclands_index_url", "")
    plp.import_dir().mkdir(parents=True)
    bad = plp.import_dir() / "broken.pmtiles"
    bad.write_bytes(b"x" * 300)

    state = plp.ensure_publiclands()

    assert bad.exists()
    assert any("broken.pmtiles" in e for e in state["errors"])
    assert tracker.get_state("publiclands")["status"] == "error"


def test_a_link_dropped_into_import_is_not_followed(env, monkeypatch, tmp_path):
    """Renamed into place, a symlink would serve whatever it points at on
    this server."""
    monkeypatch.setattr(settings, "publiclands_index_url", "")
    pack = make_pack(env.built / "x.pmtiles", "us")
    plp.import_dir().mkdir(parents=True)
    (plp.import_dir() / "us.pmtiles").symlink_to(pack)

    state = plp.ensure_publiclands()

    assert not plp.pack_path("us").exists()
    assert any("not a regular file" in e for e in state["errors"])


# ── The master ───────────────────────────────────────────────────────────────

def test_one_pack_is_the_master_itself_and_is_not_rebuilt_unchanged(env, monkeypatch):
    """With one pack the master is a link to it: no copy of a pack of
    gigabytes, and nothing to do while it stays the same."""
    monkeypatch.setattr(settings, "publiclands_index_url", "")
    _import(env, make_pack(env.built / "x.pmtiles", "us"))
    plp.ensure_publiclands()

    assert os.path.samefile(plp.master_path(), plp.pack_path("us"))
    assert plp._rebuild_master() is False
    assert not plp._master_temp("linking").exists()


@pytest.mark.skipif(shutil.which("tile-join") is None, reason="needs tippecanoe's tile-join")
def test_two_packs_are_tile_joined_and_the_master_lists_both(env, monkeypatch):
    """Where two regions meet they share tiles, and a tile-id merge would keep
    one region's tile and drop the other's; tile-join unions them. tile-join
    also drops the packs' tags, so the master's own lists the regions."""
    monkeypatch.setattr(settings, "publiclands_index_url", "")
    shared = (4, 4, 5)
    _import(env, make_pack(env.built / "a.pmtiles", "us", zxys=[(4, 3, 5), shared], square=LEFT))
    _import(env, make_pack(env.built / "b.pmtiles", "ca", zxys=[shared, (4, 5, 5)], square=RIGHT))

    state = plp.ensure_publiclands()

    assert state["errors"] == []
    assert plp.master_regions() == ["ca", "us"]
    tiles = _tiles(plp.master_path())
    assert set(tiles) == {zxy_to_tileid(4, 3, 5), zxy_to_tileid(*shared), zxy_to_tileid(4, 5, 5)}
    both = tiles[zxy_to_tileid(*shared)]["landuse"]["features"]
    assert sorted(f["properties"]["region"] for f in both) == ["ca", "us"]
    assert plp._rebuild_master() is False, "an unchanged set of packs is not joined again"

    plp.remove_pack("ca")
    assert plp.master_regions() == ["us"]
    assert os.path.samefile(plp.master_path(), plp.pack_path("us"))


def test_a_pack_an_admin_removed_is_fetched_again_only_when_they_ask(env):
    """Removing a pack would be pointless if the next area change fetched it
    straight back; an admin's refresh is the way back."""
    pack = make_pack(env.built / "us.pmtiles", "us")
    env.web.publish(env.web.offer(pack, "us"))
    plp.ensure_publiclands()
    env.reloads.clear()

    assert plp.remove_pack("us") == {"removed": "us", "regions": []}
    assert not plp.pack_path("us").exists() and not plp.master_path().exists()
    assert env.reloads, "the tile server is told the master is gone"

    plp.ensure_publiclands()
    assert not plp.pack_path("us").exists()

    plp.ensure_publiclands(explicit=True)
    assert plp.pack_path("us").exists()
    assert plp.status()["removed"] == []


def test_a_removal_is_refused_while_a_check_runs(env):
    """A check may be part-way through writing the master; a removal beside
    it would race it. The admin is told to try again instead."""
    with plp._exclusive():
        with pytest.raises(plp.Busy):
            plp.remove_pack("us")


# ── Triggers ─────────────────────────────────────────────────────────────────

def test_the_download_allowlist_and_the_dns_allow_list_name_the_same_hosts():
    """Allowing what the DNS message lists must be enough for the packs to
    download, and the download must not need a host it never names."""
    assert plp.ALLOWED_HOSTS == set(map_hosts.PUBLICLANDS_HOSTS)
    assert set(map_hosts.PUBLICLANDS_HOSTS) <= set(map_hosts.allow_hosts())


def test_an_overlay_rebuild_asks_for_a_public_lands_check(tmp_path, monkeypatch):
    """The overlay master is rebuilt exactly when an area is installed or
    removed, which is when the packs the areas want can change. It only asks:
    the check itself must not run under the map writer's lock."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    monkeypatch.setattr(region_registry, "list_active", lambda: [])
    asked = []
    monkeypatch.setattr(plp, "request_refresh", lambda **kw: asked.append(kw))

    map_store.rebuild_overlay()

    assert asked == [{}]


def test_checks_asked_for_during_one_fold_into_one_more(monkeypatch):
    """Area changes come in bursts (an install publishes phase by phase);
    each must not queue a check of its own. An explicit one is never lost."""
    started, release = threading.Event(), threading.Event()
    runs = []

    def ensure(*, explicit=False):
        runs.append(explicit)
        if len(runs) == 1:
            started.set()
            release.wait(10)
    monkeypatch.setattr(plp, "ensure_publiclands", ensure)
    monkeypatch.setattr(plp, "_maps_enabled", lambda: True)

    _real_request_refresh()
    assert started.wait(10)
    _real_request_refresh()
    _real_request_refresh(explicit=True)
    _real_request_refresh()
    release.set()
    deadline = time.monotonic() + 10
    while plp._running and time.monotonic() < deadline:
        time.sleep(0.01)

    assert runs == [False, True]


def test_an_automatic_check_does_nothing_while_maps_are_off(monkeypatch):
    """Nothing downloads until an admin turns maps on, even when an area kept
    from before changes. An admin's own refresh is asked for by hand."""
    runs = []
    monkeypatch.setattr(plp, "ensure_publiclands", lambda **kw: runs.append(kw))
    monkeypatch.setattr(plp, "_maps_enabled", lambda: False)

    plp._drain(False)
    assert runs == []
    plp._drain(True)
    assert runs == [{"explicit": True}]
