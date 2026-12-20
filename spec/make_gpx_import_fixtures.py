# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Record what the server makes of GPX files, for the phone's GpxImport.

Each case is a synthetic document built here — invented names, points in open
ocean — stored beside the plan the server's importer (app/services/gpx_import)
makes of it, or `"error": true` where it refuses the file. The phone's
GpxImportFixtureTest reads the same file and must make the same plan, so the
two importers cannot drift.

The cases are what files in the wild do: Garmin's colour names and turn
cues, OsmAnd's hex colours and prefixed icons, gpx_style's colour (what Tracks
writes), GPX 1.0's root-level name and <url>, namespace prefixes and none, a
file with a route and a track of the same way, HTML descriptions, CDATA,
Latin-1, unreadable coordinates, and the files that are refused. Printed to
stdout, so the fixture is not written by the container's root:

    docker exec backend python /spec/make_gpx_import_fixtures.py > spec/fixtures/gpx_import.json
"""

import base64
import json
import sys

sys.path.insert(0, "/app")

from app.services import gpx_import  # noqa: E402

NS11 = 'xmlns="http://www.topografix.com/GPX/1/1"'
NS10 = 'xmlns="http://www.topografix.com/GPX/1/0"'
GPXX = 'xmlns:gpxx="http://www.garmin.com/xmlschemas/GpxExtensions/v3"'
OSMAND = 'xmlns:osmand="https://osmand.net"'
STYLE = 'xmlns:gpx_style="http://www.topografix.com/GPX/gpx_style/0/2"'


def gpx(body: str, ns: str = NS11, extra: str = "") -> str:
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<gpx version="1.1" creator="tracks-fixture" {ns} {extra}>{body}</gpx>')


def pts(n: int, tag="trkpt", lat0=10.0, lon0=-150.0, ele0=None) -> str:
    out = []
    for i in range(n):
        ele = f"<ele>{ele0 + i * 3.5}</ele>" if ele0 is not None else ""
        out.append(f'<{tag} lat="{lat0 + i * 0.001:.6f}" lon="{lon0 + i * 0.0012:.6f}">{ele}</{tag}>')
    return "".join(out)


CASES = [
    ("garmin_course_with_cues", "Ridge loop.gpx", gpx(
        "<metadata><name>Ridge loop export</name></metadata>"
        "<wpt lat=\"10.002\" lon=\"-149.998\"><name>Left</name><desc>Turn left onto the fire road</desc>"
        "<sym>Left</sym><type>Left</type></wpt>"
        "<wpt lat=\"10.004\" lon=\"-149.996\"><ele>812.5</ele><name>Tank</name><cmt>Usually full</cmt>"
        "<desc>Water tank by the gate</desc><sym>Drinking Water</sym>"
        "<link href=\"https://example.org/tank\"><text>Photos</text></link></wpt>"
        "<trk><name>Ridge loop</name><desc>&lt;p&gt;Fast&lt;/p&gt;&lt;p&gt;Rocky after the saddle&lt;br/&gt;Bring lights&lt;/p&gt;</desc>"
        "<type>cycling</type><extensions><gpxx:TrackExtension><gpxx:DisplayColor>DarkBlue</gpxx:DisplayColor>"
        "</gpxx:TrackExtension></extensions>"
        f"<trkseg>{pts(4, ele0=800)}</trkseg><trkseg>{pts(3, lat0=10.01, ele0=815)}</trkseg></trk>",
        extra=GPXX)),
    ("two_tracks_and_places_file_a_collection", "weekend.gpx", gpx(
        "<metadata><name>Island weekend</name><desc>Two days out</desc></metadata>"
        f"<trk><type>Hike</type><trkseg>{pts(5, ele0=10)}</trkseg></trk>"
        f"<trk><type>trail_running</type><extensions><osmand:color>#FF00AA33</osmand:color></extensions>"
        f"<trkseg>{pts(5, lat0=10.2)}</trkseg></trk>"
        "<wpt lat=\"10.1\" lon=\"-150.1\"><name>Loo</name><extensions><osmand:icon>amenity_toilets</osmand:icon>"
        "<osmand:color>#a71de1</osmand:color></extensions></wpt>"
        "<wpt lat=\"10.11\" lon=\"-150.11\"><sym>Campground</sym></wpt>"
        "<wpt lat=\"10.12\" lon=\"-150.12\"><name>Lookout</name><sym>tourism_viewpoint</sym></wpt>",
        extra=OSMAND)),
    ("routes_when_there_is_no_track", "plan.gpx", gpx(
        f"<rte><name>Planned way</name><cmt>Draft</cmt>{pts(6, tag='rtept')}</rte>"
        f"<trk><name>Stray</name><trkseg>{pts(1)}</trkseg></trk>")),
    ("a_track_and_a_route_of_one_way_is_the_track", "both.gpx", gpx(
        f"<rte><name>Way (route)</name>{pts(4, tag='rtept')}</rte>"
        f"<trk><name>Way</name><trkseg>{pts(8, ele0=50)}</trkseg></trk>")),
    ("waypoints_only_are_places_whatever_their_names", "marks.gpx", gpx(
        "<name>Marks</name>"
        "<wpt lat=\"11\" lon=\"-140\"><name>Left</name><sym>Left</sym></wpt>"
        "<wpt lat=\"11.1\" lon=\"-140.1\"><name>High point</name><sym>Summit</sym>"
        "<url>https://example.org/high</url><urlname>Trip report</urlname></wpt>"
        "<wpt lat=\"11.2\" lon=\"-140.2\"><name>Blue flag</name><sym>Flag, Blue</sym></wpt>"
        "<wpt lat=\"11.3\" lon=\"-140.3\"><name>Hot pool</name><sym>Hot Spring</sym></wpt>",
        ns=NS10)),
    ("a_lone_point_is_a_place_named_for_its_track", "spot.gpx", gpx(
        f"<trk><name>Meeting point</name><desc>North end</desc><trkseg>{pts(1, ele0=3)}</trkseg></trk>")),
    ("a_lone_unnamed_waypoint_takes_the_file_name", "C:\\Users\\someone\\Downloads\\Cove.GPX", gpx(
        "<wpt lat=\"12\" lon=\"-141\"/>")),
    ("what_tracks_exports_comes_back", "Loop.gpx", gpx(
        "<trk><name>Loop</name><desc>Ford is deep</desc><type>running</type>"
        "<extensions><gpx_style:line><gpx_style:color>2563EB</gpx_style:color></gpx_style:line></extensions>"
        f"<trkseg>{pts(3, ele0=1.5)}</trkseg></trk>", extra=STYLE)),
    ("an_exported_place_comes_back", "Spring.gpx", gpx(
        "<wpt lat=\"10.5\" lon=\"-150.5\"><ele>99.5</ele><name>Spring</name><desc>Dry by August</desc>"
        "<sym>drinking_water</sym><extensions><osmand:color>#0f172a</osmand:color></extensions></wpt>",
        extra=OSMAND)),
    ("prefixed_and_unnamespaced", "p.gpx",
     '<?xml version="1.0"?><g:gpx xmlns:g="http://www.topografix.com/GPX/1/1"><g:trk><g:name>Prefixed</g:name>'
     '<g:trkseg><g:trkpt lat="10" lon="-150"/><g:trkpt lat="10.01" lon="-150.01"/></g:trkseg></g:trk></g:gpx>'),
    ("no_namespace_at_all", "n.gpx", gpx(f"<trk><trkseg>{pts(2)}</trkseg></trk>", ns="")),
    ("unreadable_points_are_skipped", "bad.gpx", gpx(
        "<trk><name>Patchy</name><trkseg>"
        '<trkpt lat="north" lon="-150"/><trkpt lat="95" lon="-150"/><trkpt lat="10" lon="-150"><ele>abc</ele></trkpt>'
        '<trkpt lat="10.001" lon="-150.001"><ele>1e2</ele></trkpt><trkpt lat="1_0" lon="-150"/>'
        '<trkpt lat="10.002" lon="-150.002"><ele> 12.5 </ele></trkpt><trkpt lat="NaN" lon="-150"/>'
        "</trkseg></trk>")),
    ("an_unnamed_lone_track_takes_the_file_description", "Coast.gpx", gpx(
        f"<metadata><desc>Along the cliffs</desc></metadata><trk><trkseg>{pts(3)}</trkseg></trk>")),
    ("cdata_entities_and_line_breaks", "c.gpx", gpx(
        "<wpt lat=\"10\" lon=\"-150\"><name>  Rock &amp; Roll  </name>"
        "<desc><![CDATA[Line one<br>Line two\r\n\r\n\r\n\r\nLine &three;]]></desc><cmt>Rock &amp; Roll</cmt></wpt>"
        "<wpt lat=\"10.1\" lon=\"-150.1\"><name>Quote &#x27;n&#39; dash &#8212;</name></wpt>")),
    ("transparent_falls_through_to_a_hex_colour", "t.gpx", gpx(
        "<trk><extensions><gpxx:TrackExtension><gpxx:DisplayColor>Transparent</gpxx:DisplayColor></gpxx:TrackExtension>"
        f"<osmand:color>#123ABC</osmand:color></extensions><trkseg>{pts(2)}</trkseg></trk>", extra=f"{GPXX} {OSMAND}")),
    ("a_doctype_is_refused", "d.gpx",
     '<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY a "aaaa">]><gpx><wpt lat="1" lon="1"><name>&a;</name></wpt></gpx>'),
    ("not_gpx_is_refused", "k.gpx", '<?xml version="1.0"?><kml><Placemark/></kml>'),
    ("broken_xml_is_refused", "b.gpx", gpx(f"<trk><trkseg>{pts(2)}</trk>")),
    ("an_empty_gpx_is_refused", "e.gpx", gpx("<metadata><name>Nothing</name></metadata>")),
]

# Latin-1 bytes, as some older exporters still write: stored as base64.
LATIN1 = ('<?xml version="1.0" encoding="ISO-8859-1"?><gpx version="1.1" creator="x">'
          '<wpt lat="10" lon="-150"><name>Caf\u00e9 \u00e0 la plage</name></wpt></gpx>').encode("latin-1")
UTF16_LE = b"\xff\xfe" + gpx('<wpt lat="10" lon="-150"><name>Fj\u00e4ll hut</name></wpt>').encode("utf-16-le")
UTF16_DOCTYPE = b"\xfe\xff" + ('<?xml version="1.0"?><!DOCTYPE gpx [<!ENTITY a "aaaa">]>'
                                '<gpx><wpt lat="1" lon="1"><name>&a;</name></wpt></gpx>').encode("utf-16-be")
CP1252 = ('<?xml version="1.0" encoding="windows-1252"?><gpx version="1.1" creator="x">'
          '<wpt lat="10" lon="-150"><name>\u201cQuoted\u201d \u2013 cove</name></wpt></gpx>').encode("cp1252")
UTF8_BOM = b"\xef\xbb\xbf" + gpx('<wpt lat="10" lon="-150"><name>\u00d8stre bod \U0001F3D5</name></wpt>').encode()


def main() -> None:
    out = []
    entries = [(n, f, t.encode("utf-8")) for n, f, t in CASES]
    entries += [("latin_1_is_read_as_declared", "l.gpx", LATIN1), ("a_utf_8_byte_order_mark", "u.gpx", UTF8_BOM),
                ("utf_16_with_its_mark_is_read", "w.gpx", UTF16_LE),
                ("a_doctype_in_utf_16_is_refused", "x.gpx", UTF16_DOCTYPE),
                ("windows_1252_keeps_its_quotes", "q.gpx", CP1252)]
    for name, filename, data in entries:
        case = {"name": name, "filename": filename}
        try:
            text = data.decode("utf-8")
            if text.startswith("\ufeff"):
                raise UnicodeDecodeError("utf-8", data, 0, 3, "bom")
            case["gpx"] = text
        except UnicodeDecodeError:
            case["gpx_b64"] = base64.b64encode(data).decode()
        try:
            case["plan"] = gpx_import.plan(gpx_import.read(data), filename)
        except gpx_import.GpxError:
            case["error"] = True
        out.append(case)
    json.dump({"cases": out}, sys.stdout, indent=1, ensure_ascii=False)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
