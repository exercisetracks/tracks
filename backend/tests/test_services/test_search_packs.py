# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Search packs: a cell's search data, built here so the phone only reads it.

What a pack holds and leaves out, the street words worked out for the phone,
when a manifest offers one, and the shared fixture the phone's own tests
search (spec/fixtures/search_pack.sqlite), which must be what this builder
makes or the two sides read different tables.
"""

import hashlib
import sqlite3
from pathlib import Path

import pytest

from app.config import settings
from app.models.poi_search import PoiSearch
from app.models.streets import AddressRange, StreetAddress, StreetJunction
from app.routes.poi import categories
from app.services import map_builds, map_packs, region_registry, search_packs
from app.services.address_ranges import encode_line

# Open ocean, as every test here: the cell holding (-150.27, 40.02).
X, Y = map_packs._lonlat_to_tile(-150.27, 40.02, 8)
FIXTURES = Path("/spec/fixtures")

# A small category table, so the shared fixture does not move with every
# phrase the real one gains.
VOCABULARY = {"categories": {"cafe": ["cafe"], "coffee": ["cafe"], "gas station": ["fuel"]},
              "filler": ["me", "near", "nearest"]}

_ids = iter(range(1, 100_000))


def _poi(db, name, kind, lat=40.02, lng=-150.27, detail=None):
    db.add(PoiSearch(id=next(_ids), name=name, kind=kind, kind_detail=detail, lat=lat, lng=lng, min_zoom=12))


def _corner(db, node, lat, lng, *names):
    db.add(StreetJunction(id=node, lat=lat, lng=lng, names=list(names), tokens=[]))


def _house(db, number, street, lat, lng, city=None, value=None):
    db.add(StreetAddress(id=next(_ids), number=number, number_value=value, street=street,
                         tokens=[], city=city, lat=lat, lng=lng))


def _block(db, street, lat, lng, left=None, right=None):
    row = AddressRange(street=street, tokens=[], line=encode_line([(lng, lat), (lng + 0.002, lat)]),
                       lat=lat, lng=lng + 0.001)
    for side, numbers in (("left", left), ("right", right)):
        if numbers:
            setattr(row, f"{side}_from", numbers[0])
            setattr(row, f"{side}_to", numbers[1])
            setattr(row, f"{side}_parity", numbers[2])
    db.add(row)


def _seed(db):
    """The rows the shared fixture is built from. The phone's tests search
    them (OfflineSearchTest), so change them together."""
    _poi(db, "Juniper Trailhead", "trailhead", 40.021, -150.271)
    _poi(db, "Alder Cafe", "cafe", 40.022, -150.268)
    _poi(db, "Harbor Coffee", "cafe", 40.031, -150.251)
    _poi(db, "Café École", "restaurant", 40.024, -150.266, detail="pizza")
    _poi(db, "Maple Fuel", "fuel", 40.018, -150.262, detail="Fuel")
    _poi(db, "Bench", "bench", 40.02, -150.27, detail="bench")          # furniture
    _poi(db, "", "spring", 40.02, -150.27)                               # nothing to type
    _poi(db, "Fairview", "locality", 40.02, -150.27)                     # a basemap label
    _poi(db, "Far Spring", "spring", 10.0, -160.0)                       # another cell
    _corner(db, 101, 40.021, -150.27, "Juniper Lane", "N Alder Street")
    _corner(db, 102, 40.03, -150.25, "Juniper Lane", "Maple Street")
    _corner(db, 103, 10.0, -160.0, "Far Road", "Juniper Lane")
    _house(db, "120", "Juniper Lane", 40.0212, -150.2702, city="Fairview", value=120)
    _house(db, "124", "Juniper Lane", 40.0212, -150.2698, city="Fairview", value=124)
    _house(db, "12A", "N Alder Street", 40.0221, -150.2700)
    _house(db, "7", "Far Road", 10.0, -160.0)
    _block(db, "Juniper Ln", 40.021, -150.272, right=(100, 198, "E"), left=(101, 199, "O"))
    _block(db, "Alder Ct", 40.03, -150.261, left=(200, 298, "E"))
    _block(db, "Far Rd", 10.0, -160.0, left=(1, 99, "O"))
    db.flush()


def _build(tmp_path, db) -> Path:
    out = tmp_path / "search.sqlite"
    search_packs.build(X, Y, map_packs.cell_bounds(X, Y), out, db=db)
    return out


def _rows(path, sql):
    conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def _dump(path) -> list[str]:
    conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


class TestWhatAPackHolds:
    def test_a_cell_holds_its_own_rows_and_no_others(self, db, tmp_path):
        """Each row in one cell's pack only: a phone reads neighbouring packs
        side by side and would list a row held by two of them twice."""
        _seed(db)
        path = _build(tmp_path, db)
        names = {r[0] for r in _rows(path, "SELECT name FROM places")}
        assert names == {"Juniper Trailhead", "Alder Cafe", "Harbor Coffee", "Café École", "Maple Fuel"}
        assert {r[0] for r in _rows(path, "SELECT id FROM corners")} == {101, 102}
        assert sorted(r[0] for r in _rows(path, "SELECT number FROM houses")) == ["120", "124", "12A"]
        assert {r[0] for r in _rows(path, "SELECT s.name FROM blocks b JOIN streets s ON s.id = b.street")} \
            == {"Juniper Ln", "Alder Ct"}

    def test_furniture_and_blank_names_are_left_out_as_the_server_leaves_them(self, db, tmp_path):
        _seed(db)
        kinds = {r[0] for r in _rows(_build(tmp_path, db), "SELECT kind FROM places")}
        assert not kinds & {"bench", "locality", "spring"}

    def test_a_street_is_stored_once_with_its_words_written_out(self, db, tmp_path):
        """The phone compares the words of what was typed, written out the
        same way, with these: "N" is north, "Ln" no word at all."""
        _seed(db)
        path = _build(tmp_path, db)
        words = {}
        for name, word in _rows(path, "SELECT s.name, w.word FROM streets s JOIN street_words w ON w.street = s.id"):
            words.setdefault(name, set()).add(word)
        assert words["N Alder Street"] == {"north", "alder"}
        assert words["Juniper Ln"] == words["Juniper Lane"] == {"juniper"}
        counts = dict(_rows(path, "SELECT name, words FROM streets"))
        assert counts["N Alder Street"] == 2, "a street of these words and no others is that many"
        assert [r[0] for r in _rows(path, "SELECT count(*) FROM streets WHERE name = 'Juniper Lane'")] == [1]

    def test_a_corner_holds_every_word_of_the_streets_that_meet_there(self, db, tmp_path):
        _seed(db)
        path = _build(tmp_path, db)
        assert {r[0] for r in _rows(path, "SELECT word FROM corner_words WHERE corner = 101")} \
            == {"juniper", "north", "alder"}
        assert [r[0] for r in _rows(path, "SELECT s.name FROM corner_names n JOIN streets s ON s.id = n.street "
                                          "WHERE n.corner = 101 ORDER BY n.pos")] == ["Juniper Lane", "N Alder Street"]

    def test_a_name_is_searched_lower_cased_as_the_phone_lower_cases_a_query(self, db, tmp_path):
        """SQLite's lower() knows only ASCII: "École" would stay "École", and
        "école" typed on the phone would never find it."""
        _seed(db)
        assert ("café école",) in _rows(_build(tmp_path, db), "SELECT search FROM places")

    def test_a_detail_that_only_repeats_the_kind_is_left_out(self, db, tmp_path):
        _seed(db)
        details = dict(_rows(_build(tmp_path, db), "SELECT name, detail FROM places"))
        assert details["Café École"] == "pizza" and details["Maple Fuel"] is None

    def test_a_house_keeps_its_numbers_whole_value(self, db, tmp_path):
        _seed(db)
        values = dict(_rows(_build(tmp_path, db), "SELECT number, value FROM houses"))
        assert values == {"120": 120, "124": 124, "12A": 12}

    def test_a_side_of_a_block_with_no_numbers_is_null(self, db, tmp_path):
        _seed(db)
        alder = _rows(_build(tmp_path, db), "SELECT lf, lt, lp, rf, rt, rp FROM blocks b "
                                            "JOIN streets s ON s.id = b.street WHERE s.name = 'Alder Ct'")
        assert alder == [(200, 298, "E", None, None, None)]

    def test_a_cell_with_nothing_in_it_is_no_pack(self, db, tmp_path):
        out = tmp_path / "empty.sqlite"
        assert search_packs.build(X, Y, map_packs.cell_bounds(X, Y), out, db=db) == 0
        assert not out.exists()

    def test_the_same_rows_make_the_same_file(self, db, tmp_path):
        """A pack is fetched against the sha256 the manifest promised; a
        rebuild of the same rows must not look like a different pack."""
        _seed(db)
        a = _build(tmp_path, db).read_bytes()
        b = _build(tmp_path, db).read_bytes()
        assert hashlib.sha256(a).digest() == hashlib.sha256(b).digest()


class TestTheSharedFixture:
    """spec/fixtures/search_pack.sqlite and search_shared.sqlite are what the
    phone's OfflineSearchTest searches. When a test here fails, the builder
    and the fixture disagree: a fresh copy is left in /tmp in the backend
    container, and `docker cp backend:/tmp/<name> spec/fixtures/` takes it,
    once the phone's tests are changed to match."""

    def _same(self, built: Path, name: str):
        fixture = FIXTURES / name
        if not fixture.exists() or _dump(fixture) != _dump(built):
            Path("/tmp", name).write_bytes(built.read_bytes())
            pytest.fail(f"{name} is not what the builder makes; a fresh one is in /tmp/{name}")

    def test_the_cell_fixture_is_what_the_builder_makes(self, db, tmp_path):
        _seed(db)
        self._same(_build(tmp_path, db), "search_pack.sqlite")

    def test_the_shared_fixture_is_what_the_builder_makes(self, tmp_path, monkeypatch):
        monkeypatch.setattr(categories, "vocabulary", lambda: VOCABULARY)
        out = tmp_path / "shared.sqlite"
        search_packs.build_shared(out)
        self._same(out, "search_shared.sqlite")


class TestTheSharedPack:
    def test_it_holds_the_category_table_and_its_filler(self, tmp_path, monkeypatch):
        monkeypatch.setattr(categories, "vocabulary", lambda: VOCABULARY)
        out = tmp_path / "shared.sqlite"
        search_packs.build_shared(out)
        assert set(_rows(out, "SELECT phrase, kind FROM categories")) == \
            {("cafe", "cafe"), ("coffee", "cafe"), ("gas station", "fuel")}
        assert {r[0] for r in _rows(out, "SELECT word FROM filler")} == {"me", "near", "nearest"}

    def test_its_version_moves_with_the_table_alone(self, monkeypatch):
        """Its own pack, so a phrase added costs a phone one small file rather
        than every cell's search again."""
        monkeypatch.setattr(categories, "vocabulary", lambda: VOCABULARY)
        before = map_packs.shared_version("search")
        monkeypatch.setattr(categories, "vocabulary", lambda: {**VOCABULARY, "filler": ["near"]})
        assert map_packs.shared_version("search") != before


@pytest.fixture
def ocean(tmp_path, monkeypatch, db):
    """An installed area over the test cell, with every search index built."""
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    w, s, e, n = map_packs.cell_bounds(X, Y)
    area = {"id": 7, "name": "Ocean", "bbox": [w + 0.1, s + 0.1, e - 0.1, n - 0.1], "geometry": None,
            "status": "installed", "updated_at": "t1", "phases_done": [], "owned": None}
    rows = [area]
    monkeypatch.setattr(region_registry, "list_active", lambda: list(rows))
    for name, (version, _) in map_builds.AREA_INDEXES.items():
        marker = map_builds._index_marker(name, 7)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(str(version))
    monkeypatch.setattr(map_packs, "_search_sizes", {})
    _seed(db)
    return {"area": area, "bbox": [w + 0.2, s + 0.2, e - 0.2, n - 0.2]}


def _search_layer(m):
    return next(c for c in m["cells"] if c["cell"] == f"8/{X}/{Y}")["layers"].get("search")


class TestTheManifest:
    def test_search_packs_are_offered_only_to_a_phone_that_asks(self, ocean):
        """A phone from before them keeps every pack a manifest names; it
        would fetch one it cannot read, fail to verify it, and fetch it again
        on every start."""
        plain = map_packs.manifest(ocean["bbox"])
        assert _search_layer(plain) is None and "search" not in plain["shared"]
        asked = map_packs.manifest(ocean["bbox"], search=True)
        assert _search_layer(asked)["bytes"] > 0 and "search" in asked["shared"]
        assert asked["pending"] is False

    def test_a_phone_is_offered_packs_only_in_the_format_it_reads(self, client, user, ocean, monkeypatch):
        """A pack laid out as the phone does not read would be misread:
        found nothing, or found the wrong thing. One that reads another
        format is offered none, and searches through the server."""
        monkeypatch.setattr(map_packs, "prebuild", lambda doc: None)

        def offered(search):
            r = client.get("/maps/packs/manifest", params={
                "bbox": ",".join(map(str, ocean["bbox"])), "search": search, "prebuild": "false"})
            assert r.status_code == 200
            return _search_layer(r.json()) is not None

        assert offered(search_packs.FORMAT)
        assert not offered(search_packs.FORMAT + 1)
        assert not offered(0)

    def test_a_cell_still_being_indexed_offers_no_search_pack_and_says_so(self, ocean):
        """A pack built now would hold part of what it will; kept by the
        phone as if whole, the rest would never come."""
        map_builds._index_marker("ranges", 7).unlink()
        m = map_packs.manifest(ocean["bbox"], search=True)
        assert _search_layer(m) is None and m["pending"] is True

    def test_its_version_moves_when_an_index_is_rebuilt(self, ocean):
        """A backfill rewrites an area's index without touching the area."""
        before = map_packs.cell_version("search", X, Y, [ocean["area"]])
        marker = map_builds._index_marker("addresses", 7)
        stat = marker.stat()
        import os
        os.utime(marker, (stat.st_atime, stat.st_mtime + 60))
        assert map_packs.cell_version("search", X, Y, [ocean["area"]]) != before

    def test_the_pack_offered_is_the_cells_rows_as_sqlite(self, ocean):
        entry = _search_layer(map_packs.manifest(ocean["bbox"], search=True))
        path = map_packs.pack_file(f"8/{X}/{Y}/search", entry["version"])
        assert path.suffix == ".sqlite" and path.read_bytes()[:16] == b"SQLite format 3\x00"
        assert {r[0] for r in _rows(path, "SELECT id FROM corners")} == {101, 102}

    def test_an_estimate_is_near_enough_to_budget_with(self, ocean):
        """The phone refuses an area that would not fit by the manifest's
        sizes, before a pack is built."""
        entry = _search_layer(map_packs.manifest(ocean["bbox"], search=True))
        built = map_packs.pack_file(f"8/{X}/{Y}/search", entry["version"]).stat().st_size
        assert 0.5 < entry["bytes"] / built < 2

    def test_a_cell_off_the_installed_ground_offers_no_search_pack(self, ocean):
        x, y = X + 2, Y
        w, s, e, n = map_packs.cell_bounds(x, y)
        m = map_packs.manifest([w + 0.1, s + 0.1, e - 0.1, n - 0.1], search=True)
        assert "search" not in next(c for c in m["cells"] if c["cell"] == f"8/{x}/{y}")["layers"]
