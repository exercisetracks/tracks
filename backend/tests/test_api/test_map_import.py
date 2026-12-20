# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""POST /maps/import: a whole GPX file into tracks, places and a collection.

What becomes what is gpx_import's (tested against the shared fixtures); these
are about the rows: that they are made, filed and refused as the plan says.
"""

GPX = (
    '<?xml version="1.0"?><gpx xmlns="http://www.topografix.com/GPX/1/1">'
    "<metadata><name>Atoll days</name></metadata>"
    '<wpt lat="10.1" lon="-150.1"><name>Tank</name><desc>Full in spring</desc><sym>Drinking Water</sym></wpt>'
    '<wpt lat="10.2" lon="-150.2"><name>Left</name><type>Left</type></wpt>'
    "<trk><name>Reef walk</name><type>walking</type><desc>Low tide only</desc><trkseg>"
    '<trkpt lat="10" lon="-150"><ele>2</ele></trkpt><trkpt lat="10.01" lon="-150.01"><ele>4</ele></trkpt>'
    "</trkseg></trk></gpx>"
)


def _import(client, name, data):
    return client.post("/maps/import", files={"file": (name, data, "application/gpx+xml")})


def test_a_file_of_a_track_and_places_arrives_as_one_collection(client, user):
    """The track and its stops come in together, filed under the file's name,
    with what the file said about each kept as notes — and the turn cue left
    out rather than pinned."""
    resp = _import(client, "atoll.gpx", GPX)
    assert resp.status_code == 201, resp.text
    out = resp.json()
    assert out["collection"]["name"] == "Atoll days"
    assert [t["name"] for t in out["tracks"]] == ["Reef walk"]
    assert [p["name"] for p in out["places"]] == ["Tank"]
    assert out["places"][0]["icon"] == "drinking_water"
    assert out["places"][0]["notes"] == "Full in spring"
    folder = out["collection"]["id"]
    track = client.get(f"/maps/courses/{out['tracks'][0]['id']}").json()
    assert track["folder_id"] == folder and track["notes"] == "Low tide only" and track["sport"] == "hiking"
    assert track["distance_m"] > 0
    assert client.get("/maps/waypoints").json()[0]["folder_id"] == folder


def test_a_single_track_is_not_filed_in_a_collection_of_one(client, user):
    gpx = GPX.replace('<wpt lat="10.1" lon="-150.1"><name>Tank</name><desc>Full in spring</desc><sym>Drinking Water</sym></wpt>', "")
    out = _import(client, "reef.gpx", gpx).json()
    assert out["collection"] is None
    assert client.get("/maps/folders").json() == []


def test_a_file_that_is_not_gpx_is_refused_and_makes_nothing(client, user):
    """Refused whole: half a file's worth of rows would be harder to undo."""
    resp = _import(client, "x.gpx", "<kml/>")
    assert resp.status_code == 400
    assert client.get("/maps/courses").json() == []
    assert _import(client, "x.txt", GPX).status_code == 400


def test_the_one_track_import_older_phones_call_still_works(client, user):
    """/maps/courses/import is what a phone from before this asks for; it
    gets the file's first track, now read by the same reader."""
    resp = client.post("/maps/courses/import", files={"file": ("atoll.gpx", GPX, "application/gpx+xml")})
    assert resp.status_code == 201, resp.text
    assert resp.json()["name"] == "Reef walk"
