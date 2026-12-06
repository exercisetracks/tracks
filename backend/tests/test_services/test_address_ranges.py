# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""House-number ranges per downloaded US area, from the Census Bureau's
county files: read, replaced inside the area's box, dropped with it.

County files are written here (tests/shapefiles.py) with invented streets in
open ocean, and nothing is fetched from census.gov.
"""
import pytest
from shapely.geometry import box

from app.models.streets import AddressRange
from app.services import address_ranges, shapefile, tiger
from tests.shapefiles import write_zip

BOX = (-150.5, 39.5, -149.5, 40.5)
FIELDS = [("FULLNAME", 100), ("LFROMHN", 12), ("LTOHN", 12), ("RFROMHN", 12), ("RTOHN", 12),
          ("ZIPL", 5), ("ZIPR", 5), ("PARITYL", 1), ("PARITYR", 1)]
# A block running east along latitude 40, about 85 m long.
LINE = [(-150.0, 40.0), (-150.001, 40.0)]


def _block(name, line=LINE, left=None, right=None, zipcode="00000"):
    """A range record: `left` and `right` as (from, to, parity)."""
    attrs = {"FULLNAME": name}
    for side, numbers in (("L", left), ("R", right)):
        if numbers:
            attrs[f"{side}FROMHN"], attrs[f"{side}TOHN"], attrs[f"PARITY{side}"] = map(str, numbers)
            attrs[f"ZIP{side}"] = zipcode
    return attrs, [line]


def _county(path, *blocks):
    return write_zip(path, FIELDS, list(blocks))


def _rows(db):
    return sorted((r.street, r.left_from, r.left_to, r.right_from, r.right_to)
                  for r in db.query(AddressRange).all())


def test_each_block_is_stored_with_the_numbers_on_either_side(db, tmp_path):
    county = _county(tmp_path / "c.zip", _block("Juniper Ln", left=(801, 827, "O"), right=(800, 826, "E")))
    assert address_ranges.build_ranges([county], BOX) == 1
    row = db.query(AddressRange).one()
    assert (row.street, row.tokens) == ("Juniper Ln", ["juniper"])
    assert (row.left_from, row.left_to, row.left_parity, row.left_zip) == (801, 827, "O", "00000")
    assert (row.right_from, row.right_to, row.right_parity) == (800, 826, "E")
    assert address_ranges.decode_line(row.line) == LINE
    assert (round(row.lat, 6), round(row.lng, 6)) == (40.0, -150.0005), "halfway along the block"


def test_numbers_falling_along_the_line_keep_their_order(db, tmp_path):
    """418 down to 406: the first number is the one at the line's first
    point, whichever is larger, or every house on the block lands mirrored."""
    county = _county(tmp_path / "c.zip", _block("Juniper Ln", left=(418, 406, "E")))
    address_ranges.build_ranges([county], BOX)
    assert _rows(db) == [("Juniper Ln", 418, 406, None, None)]


def test_a_side_whose_numbers_are_not_plain_digits_is_left_out_and_the_other_kept(db, tmp_path):
    county = _county(tmp_path / "c.zip",
                     _block("Juniper Ln", left=("LO98", "LO00", "E"), right=(101, 199, "O")),
                     _block("Alder Ct", left=("RD100", "RD198", "E")))
    address_ranges.build_ranges([county], BOX)
    assert _rows(db) == [("Juniper Ln", None, None, 101, 199)]


def test_only_blocks_whose_middle_is_inside_the_area_are_kept(db, tmp_path):
    county = _county(tmp_path / "c.zip",
                     _block("Juniper Ln", left=(1, 99, "O")),
                     _block("Alder Ct", line=[(-149.7, 40.0), (-149.5, 40.0)], left=(1, 99, "O")),
                     _block("Maple St", line=[(-149.55, 40.0), (-149.3, 40.0)], left=(1, 99, "O")))
    address_ranges.build_ranges([county], BOX)
    assert [r[0] for r in _rows(db)] == ["Alder Ct", "Juniper Ln"]


def test_a_block_on_a_county_line_is_stored_once(db, tmp_path):
    """Both counties' files carry a block they share. Stored twice, it
    would be offered twice for one house."""
    shared = _block("Juniper Ln", left=(1, 99, "O"), right=(2, 98, "E"))
    first = _county(tmp_path / "a.zip", shared, _block("Alder Ct", left=(1, 9, "O")))
    second = _county(tmp_path / "b.zip", shared)
    assert address_ranges.build_ranges([first, second], BOX) == 2


def test_a_blocks_other_names_are_kept_each_finding_it(db, tmp_path):
    county = _county(tmp_path / "c.zip", _block("Co Rd 30", left=(3800, 3874, "E")),
                     _block("Juniper Hill Rd", left=(3800, 3874, "E")))
    address_ranges.build_ranges([county], BOX)
    assert {tuple(r.tokens) for r in db.query(AddressRange)} == {("co", "30"), ("juniper", "hill")}


def test_a_rebuild_replaces_the_ranges_in_the_box_and_leaves_the_rest(db, tmp_path):
    db.add(AddressRange(street="Gone Rd", tokens=["gone"], left_from=1, left_to=9,
                        line=address_ranges.encode_line(LINE), lat=40.2, lng=-150.2))
    db.add(AddressRange(street="Far Rd", tokens=["far"], left_from=1, left_to=9,
                        line=address_ranges.encode_line(LINE), lat=10.0, lng=10.0))
    db.flush()
    county = _county(tmp_path / "c.zip", _block("Juniper Ln", left=(1, 99, "O")))
    address_ranges.build_ranges([county], BOX)
    address_ranges.build_ranges([county], BOX)
    assert [r[0] for r in _rows(db)] == ["Far Rd", "Juniper Ln"]


def test_removing_an_area_keeps_the_ranges_another_area_covers(db):
    for name, lng in (("Juniper Ln", -150.0), ("Alder Ct", -149.6)):
        db.add(AddressRange(street=name, tokens=[name.split()[0].lower()], left_from=1, left_to=9,
                            line=address_ranges.encode_line(LINE), lat=40.0, lng=lng))
    db.flush()
    gone = address_ranges.drop_ranges(box(*BOX), box(-149.7, 39.5, -149.5, 40.5))
    assert gone == 1
    assert [r[0] for r in _rows(db)] == ["Alder Ct"]


def test_an_area_outside_the_united_states_fetches_nothing(monkeypatch):
    """0, so the area is marked done, and census.gov is never asked."""
    monkeypatch.setattr(tiger, "county_files", lambda *a, **k: pytest.fail("asked census.gov"))
    assert address_ranges.build_for_area(BOX) == 0


def test_county_files_are_deleted_once_their_ranges_are_stored(db, tmp_path, monkeypatch):
    """The ranges live in the database; a state's files would otherwise sit
    on disk for good."""
    county = _county(tmp_path / "c.zip", _block("Juniper Ln", left=(1, 99, "O")))
    monkeypatch.setattr(tiger, "touches_the_us", lambda bbox: True)
    monkeypatch.setattr(tiger, "county_files", lambda bbox, cancel=None: [county])
    assert address_ranges.build_for_area(BOX) == 1
    assert not county.exists()


def test_an_area_whose_county_files_could_not_be_had_is_tried_again_later(monkeypatch):
    """None, not 0, so the area is tried again rather than marked done."""
    monkeypatch.setattr(tiger, "touches_the_us", lambda bbox: True)
    monkeypatch.setattr(tiger, "county_files", lambda bbox, cancel=None: None)
    assert address_ranges.build_for_area(BOX) is None


def test_a_damaged_county_file_is_fetched_again_on_the_next_try(db, tmp_path, monkeypatch):
    damaged = tmp_path / "c.zip"
    damaged.write_bytes(b"PK\x05\x06" + b"\0" * 18)    # an empty zip: no shapefile in it
    monkeypatch.setattr(tiger, "touches_the_us", lambda bbox: True)
    monkeypatch.setattr(tiger, "county_files", lambda bbox, cancel=None: [damaged])
    with pytest.raises(shapefile.ShapefileError):
        address_ranges.build_for_area(BOX)
    assert not damaged.exists()


def test_a_line_survives_its_encoding_to_a_metre():
    line = [(-150.123456, 40.654321), (-150.12, 40.65), (-149.999994, 40.000006)]
    back = address_ranges.decode_line(address_ranges.encode_line(line))
    assert all(abs(a - c) <= 0.000005 and abs(b - d) <= 0.000005 for (a, b), (c, d) in zip(line, back))
    assert len(back) == 3


def test_the_encoding_is_googles_polyline_format():
    """The phone decodes these with its own code: both must be the format,
    not merely agree with themselves. A zero is "?" in it, and each point
    is its latitude, then its longitude, as a change from the last point."""
    assert address_ranges.encode_line([(0.0, 0.0)]) == "??"
    assert address_ranges.encode_line([(0.0, 0.0), (0.00001, 0.0)]) == "???A"
    assert address_ranges.encode_line([(0.0, 0.0), (0.0, -0.00001)]) == "??@?"


def test_a_string_that_is_not_a_line_is_refused():
    with pytest.raises(ValueError):
        address_ranges.decode_line("_")
    with pytest.raises(ValueError):
        address_ranges.decode_line("? ")


def test_a_point_is_placed_by_length_along_a_bent_line():
    # Two legs along latitude 40, the second three times the first.
    line = [(-150.0, 40.0), (-150.001, 40.0), (-150.004, 40.0)]
    lng, lat = address_ranges.along(line, 0.25)
    assert (round(lng, 6), lat) == (-150.001, 40.0)
    assert address_ranges.along(line, 0) == (-150.0, 40.0)
    assert tuple(round(c, 6) for c in address_ranges.along(line, 1)) == (-150.004, 40.0)
