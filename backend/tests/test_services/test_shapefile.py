# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The shapefile reader the Census Bureau's address ranges are read with.

The files are written from the format's specification (tests/shapefiles.py),
with invented streets in open ocean.
"""
import pytest

from app.services import shapefile
from tests.shapefiles import dbf_bytes, shp_bytes, write_zip, zip_members

FIELDS = [("FULLNAME", 40), ("LFROMHN", 12)]
JUNIPER = [[(-150.0, 40.0), (-150.001, 40.0)]]
ALDER = [[(-150.2, 40.1), (-150.2, 40.2), (-150.3, 40.2)]]


def test_each_record_comes_with_its_own_attributes_and_line(tmp_path):
    """The two files are read in step: the nth line is the nth row's."""
    path = write_zip(tmp_path / "a.zip", FIELDS, [
        ({"FULLNAME": "Juniper Ln", "LFROMHN": "100"}, JUNIPER),
        ({"FULLNAME": "Alder Ct", "LFROMHN": "7"}, ALDER),
    ])
    rows = list(shapefile.read(path))
    assert [attrs for attrs, _ in rows] == [{"FULLNAME": "Juniper Ln", "LFROMHN": "100"},
                                           {"FULLNAME": "Alder Ct", "LFROMHN": "7"}]
    assert rows[0][1].parts == JUNIPER and rows[1][1].parts == ALDER
    assert rows[1][1].kind == 3
    assert rows[1][1].box == (-150.3, 40.1, -150.2, 40.2)


def test_only_the_fields_asked_for_are_read_and_a_missing_one_is_blank(tmp_path):
    path = write_zip(tmp_path / "a.zip", FIELDS, [({"FULLNAME": "Juniper Ln", "LFROMHN": "100"}, JUNIPER)])
    [(attrs, _)] = shapefile.read(path, fields=("LFROMHN", "ZIPL"))
    assert attrs == {"LFROMHN": "100", "ZIPL": ""}


def test_a_line_in_several_parts_keeps_them_apart(tmp_path):
    path = write_zip(tmp_path / "a.zip", FIELDS, [({"FULLNAME": "Juniper Ln"}, JUNIPER + ALDER)])
    [(_, shape)] = shapefile.read(path)
    assert shape.parts == JUNIPER + ALDER


def test_without_points_only_each_box_is_read(tmp_path):
    """All a county list needs, from a file of outlines."""
    path = write_zip(tmp_path / "a.zip", FIELDS, [({"FULLNAME": "Fairview"}, ALDER)], kind=5)
    [(_, shape)] = shapefile.read(path, points=False)
    assert shape.kind == 5 and shape.parts is None
    assert shape.box == (-150.3, 40.1, -150.2, 40.2)


def test_a_record_with_no_shape_has_none(tmp_path):
    path = write_zip(tmp_path / "a.zip", FIELDS, [({"FULLNAME": "Juniper Ln"}, None),
                                                  ({"FULLNAME": "Alder Ct"}, ALDER)])
    rows = list(shapefile.read(path))
    assert rows[0][1].kind == 0 and rows[0][1].parts is None
    assert rows[1][1].parts == ALDER


def test_a_deleted_record_is_skipped_and_the_next_keeps_its_own_line(tmp_path):
    """A deleted row's shape is still in the .shp. Skipping the row but not
    its shape would hand every later row the line before its own."""
    path = write_zip(tmp_path / "a.zip", FIELDS, [({"FULLNAME": "Juniper Ln"}, JUNIPER),
                                                  ({"FULLNAME": "Alder Ct"}, ALDER)], deleted={0})
    assert [(a["FULLNAME"], s.parts) for a, s in shapefile.read(path)] == [("Alder Ct", ALDER)]


@pytest.mark.parametrize("encoding, cpg", [("utf-8", "UTF-8"), ("latin-1", "ISO-8859-1")])
def test_names_are_read_in_the_encoding_the_file_names(tmp_path, encoding, cpg):
    path = write_zip(tmp_path / "a.zip", FIELDS, [({"FULLNAME": "Piñon Way"}, JUNIPER)],
                     encoding=encoding, cpg=cpg)
    [(attrs, _)] = shapefile.read(path)
    assert attrs["FULLNAME"] == "Piñon Way"


def test_a_file_cut_short_is_an_error_not_a_short_read(tmp_path):
    """A download that stopped part way must not be stored as a county with
    fewer streets."""
    shp = shp_bytes([JUNIPER, ALDER])
    dbf = dbf_bytes(FIELDS, [{"FULLNAME": "Juniper Ln"}, {"FULLNAME": "Alder Ct"}])
    path = zip_members(tmp_path / "a.zip", {"a.shp": shp[:-20], "a.dbf": dbf})
    with pytest.raises(shapefile.ShapefileError):
        list(shapefile.read(path))


def test_counts_that_run_past_their_record_are_refused(tmp_path):
    """A corrupt count must not read past the record, or ask for a hundred
    million points' worth of memory."""
    shp = bytearray(shp_bytes([JUNIPER]))
    # The record's point count: after the 100-byte header, the 8-byte record
    # header, and the shape type, box and part count (4 + 32 + 4 bytes).
    shp[100 + 8 + 40:100 + 8 + 44] = (100_000_000).to_bytes(4, "little")
    path = zip_members(tmp_path / "a.zip", {"a.shp": bytes(shp),
                                            "a.dbf": dbf_bytes(FIELDS, [{"FULLNAME": "Juniper Ln"}])})
    with pytest.raises(shapefile.ShapefileError, match="run past"):
        list(shapefile.read(path))


def test_a_zip_without_one_shapefile_is_refused(tmp_path):
    path = zip_members(tmp_path / "a.zip", {"readme.txt": b"nothing here"})
    with pytest.raises(shapefile.ShapefileError, match="one .shp"):
        list(shapefile.read(path))


def test_a_file_that_is_not_a_shapefile_is_refused(tmp_path):
    path = zip_members(tmp_path / "a.zip", {"a.shp": b"\0" * 100,
                                            "a.dbf": dbf_bytes(FIELDS, [])})
    with pytest.raises(shapefile.ShapefileError, match="file code"):
        list(shapefile.read(path))
