# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The famous long trails: who they are, and where their official segments begin.

This is the one list of curated trails. The tile build fetches each from OSM by
`regex` within `bbox` and merges what matched into one trail; its id, colour
and badge letters are baked into every tile feature, so the web map and the
phone draw a trail from what its tiles say rather than guessing from its name
(the web used to match names by substring, and "nct" found "Junction").

`id` is permanent: it names the trail's detail file, its logo
(trail_logo_defaults/<id>.png) and its route id in the tiles. Renaming one
orphans all three.

Segments
--------
A trail with `stops` is cut at them (trail_segments), so its sections are the
ones hikers plan by rather than however OSM's mappers split it. Each stop is
where a segment begins; the last is where the trail ends. Positions are public
landmarks on the trail (passes, trailheads, towns it walks through), taken
from GNIS or from the ends of OSM's own segment relations, then checked by
cutting the fetched trail and comparing each segment with its official
length: the build logs any that comes out under 3/4 or over 4/3 of it. A
stop with no position is a segment known by name but not mapped in OSM —
listed, not drawn.

Where a trail has no published segments with fixed ends (the CDT, the AT), its
stops are the towns and passes hikers resupply at, grouped by state, which is
how guidebooks divide them.

Trails without stops keep OSM's relations as sections, put in trail order.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.services.trail_segments import Stop

MI = 1.609344


@dataclass(frozen=True)
class Alt:
    """A named alternate: the unused mapped piece that passes `lat, lng`."""
    title: str
    lat: float
    lng: float


@dataclass(frozen=True)
class Trail:
    id: str
    name: str
    regex: str
    bbox: tuple[float, float, float, float]   # W, S, E, N
    abbr: str = ""
    color: str = ""
    unit: str = "Section"
    stops: tuple[Stop, ...] = ()
    # Relations whose name matches `main` are the official route; others
    # fetched with it (alternates, old routes) cost more to walk, so the cut
    # follows the official line where both go.
    main: str | None = None
    # Relations to leave out altogether: superseded routes, not alternates.
    exclude: str | None = None
    # Taken off the front of an alternate's relation name ("CDT jrbSC
    # Alternate to Silver City" → "Alternate to Silver City").
    alt_strip: str | None = None
    alternates: tuple[Alt, ...] = ()


def _s(ref, place, lat=None, lng=None, title=None, mi=None, group=None, via=()):
    return Stop(ref=ref, place=place, lat=lat, lng=lng, title=title,
                km=round(mi * MI, 1) if mi else None, group=group, via=tuple(via))


# ── Colorado Trail: the Colorado Trail Foundation's 28 segments ──────────────
# Seg. 9–15 ends from OSM's own segment relations; passes from GNIS; the rest
# spread between those by the official mileages (CTF databook).
_CT = (
    _s("1", "Waterton Canyon Trailhead", 39.4913, -105.0951, mi=16.8),
    _s("2", "South Platte River Trailhead", 39.3974, -105.1700, mi=11.5),
    _s("3", "Little Scraggy Trailhead", 39.3425, -105.2651, mi=12.2),
    _s("4", "Rolling Creek Trailhead", 39.3365, -105.4044, mi=16.1),
    _s("5", "Long Gulch", 39.3473, -105.6173, mi=14.6),
    _s("6", "Kenosha Pass", 39.4128, -105.7573, mi=32.9),
    _s("7", "Gold Hill Trailhead", 39.5398, -106.0592, mi=12.8),
    _s("8", "Copper Mountain", 39.4975, -106.1487, mi=25.4),
    _s("9", "Tennessee Pass", 39.3626, -106.3113, mi=13.6),
    _s("10", "Hagerman Pass Road", 39.2696, -106.4330, mi=13.5),
    _s("11", "Halfmoon Creek", 39.1513, -106.4190, mi=21.6),
    _s("12", "Clear Creek Road", 39.0217, -106.2829, mi=18.4),
    _s("13", "North Cottonwood Creek Road", 38.8657, -106.2410, mi=22.5),
    _s("14", "Chalk Creek Trailhead", 38.7168, -106.1999, mi=20.4),
    _s("15", "US-50", 38.5437, -106.2428, mi=14.4),
    _s("16", "Marshall Pass", 38.3914, -106.2470, mi=14.5),
    _s("17", "Sargents Mesa", 38.2918, -106.3780, mi=20.6),
    _s("18", "Colorado Highway 114", 38.2229, -106.5914, mi=13.6),
    _s("19", "Saguache Park Road", 38.1316, -106.6970, mi=13.7),
    _s("20", "Eddiesville Trailhead", 38.0230, -106.8369, mi=12.1),
    _s("21", "San Luis Pass", 37.9714, -106.9730, mi=15.1),
    _s("22", "Spring Creek Pass", 37.9404, -107.1595, mi=17.2),
    _s("23", "Carson Saddle", 37.8697, -107.3413, mi=22.6),
    _s("24", "Stony Pass Road", 37.7939, -107.5469, mi=20.7),
    _s("25", "Molas Pass", 37.7392, -107.6972, mi=20.4),
    _s("26", "Bolam Pass Road", 37.7105, -107.9068, mi=10.9),
    _s("27", "Hotel Draw Road", 37.6454, -107.9607, mi=20.6),
    _s("28", "Kennebec Trailhead", 37.4485, -108.0001, mi=21.9),
    _s(None, "Junction Creek Trailhead", 37.3327, -107.9052),
)

# ── Pacific Crest Trail: the Halfmile / Wilderness Press letters ─────────────
# Each boundary is where OSM's "PCT - <State> Section <X>" relations meet.
# California R ends at I-5 in Oregon, which is why Oregon starts at B.
_PCT_CA = [
    ("A", "Campo", 32.5897, -116.4670), ("B", "Warner Springs", 33.2735, -116.6449),
    ("C", "San Gorgonio Pass", 33.9248, -116.6947), ("D", "Cajon Pass", 34.3060, -117.4662),
    ("E", "Agua Dulce", 34.4963, -118.3262), ("F", "Tehachapi Pass", 35.0999, -118.2928),
    ("G", "Walker Pass", 35.6630, -118.0269), ("H", "Crabtree Meadow", 36.5589, -118.3618),
    ("I", "Tuolumne Meadows", 37.8770, -119.3531), ("J", "Sonora Pass", 38.3280, -119.6372),
    ("K", "Echo Lake", 38.8347, -120.0442), ("L", "Donner Pass", 39.3167, -120.3262),
    ("M", "Sierra City", 39.5765, -120.6127), ("N", "Belden", 40.0070, -121.2494),
    ("O", "Burney Falls", 41.0108, -121.6531), ("P", "Castle Crags", 41.1625, -122.2977),
    ("Q", "Etna Summit", 41.3957, -122.9956), ("R", "Seiad Valley", 41.8444, -123.2100),
]
_PCT_OR = [
    ("B", "Interstate 5", 42.0664, -122.6029), ("C", "Fish Lake", 42.3958, -122.2915),
    ("D", "Crater Lake", 43.0890, -122.0918), ("E", "Willamette Pass", 43.5972, -122.0337),
    ("F", "McKenzie Pass", 44.2599, -121.8052), ("G", "Barlow Pass", 45.2844, -121.6815),
]
_PCT_WA = [
    ("H", "Cascade Locks", 45.6617, -121.8974), ("I", "White Pass", 46.6437, -121.3793),
    ("J", "Snoqualmie Pass", 47.4271, -121.4153), ("K", "Stevens Pass", 47.7461, -121.0886),
    ("L", "Rainy Pass", 48.5148, -120.7339),
]
_PCT = tuple(
    [_s(r, p, la, lo, group="California") for r, p, la, lo in _PCT_CA]
    + [_s(r, p, la, lo, group="Oregon") for r, p, la, lo in _PCT_OR]
    + [_s(r, p, la, lo, group="Washington") for r, p, la, lo in _PCT_WA]
    + [_s(None, "Manning Park", 49.0632, -120.7875)]
)

# ── Continental Divide Trail: town to town, by state ─────────────────────────
# The CDTC publishes no fixed segments; these are the resupply towns and the
# passes the trail crosses to reach them. Passes and towns from GNIS; where a
# town is off the trail (Rangeley, Monida), the nearest point of the line.
_CDT = (
    _s(None, "Crazy Cook Monument", 31.3333, -108.5302, group="New Mexico"),
    _s(None, "Lordsburg", 32.3504, -108.7087, group="New Mexico"),
    _s(None, "Silver City", 32.7701, -108.2803, group="New Mexico"),
    _s(None, "Pie Town", 34.2984, -108.1348, group="New Mexico"),
    _s(None, "Grants", 35.1473, -107.8514, group="New Mexico"),
    _s(None, "Cuba", 36.0222, -106.9584, group="New Mexico"),
    _s(None, "Ghost Ranch", 36.3306, -106.4728, group="New Mexico"),
    _s(None, "Cumbres Pass", 37.0206, -106.4500, group="Colorado"),
    _s(None, "Wolf Creek Pass", 37.4825, -106.7989, group="Colorado"),
    _s(None, "Spring Creek Pass", 37.9408, -107.1592, group="Colorado"),
    _s(None, "Monarch Pass", 38.4967, -106.3256, group="Colorado"),
    _s(None, "Twin Lakes", 39.0817, -106.3806, group="Colorado"),
    _s(None, "Tennessee Pass", 39.3621, -106.3109, group="Colorado"),
    _s(None, "Georgia Pass", 39.4583, -105.9167, group="Colorado"),
    _s(None, "Berthoud Pass", 39.7983, -105.7778, group="Colorado"),
    _s(None, "Grand Lake", 40.2522, -105.8231, group="Colorado"),
    _s(None, "Rabbit Ears Pass", 40.3847, -106.6117, group="Colorado"),
    _s(None, "Battle Pass", 41.1555, -106.9826, group="Wyoming"),
    _s(None, "Rawlins", 41.7911, -107.2387, group="Wyoming"),
    _s(None, "South Pass City", 42.4683, -108.7998, group="Wyoming"),
    _s(None, "Big Sandy Trailhead", 42.6893, -109.2637, group="Wyoming"),
    _s(None, "Togwotee Pass", 43.7499, -110.0799, group="Wyoming"),
    _s(None, "Old Faithful", 44.4605, -110.8283, group="Wyoming"),
    _s(None, "Idaho state line", 44.4083, -111.0493, group="Idaho & Montana"),
    _s(None, "Monida Pass", 44.5442, -112.2946, group="Idaho & Montana"),
    _s(None, "Bannock Pass", 44.8142, -113.2722, group="Idaho & Montana"),
    _s(None, "Chief Joseph Pass", 45.6846, -113.9331, group="Idaho & Montana"),
    _s(None, "Pipestone Pass", 45.8566, -112.4395, group="Idaho & Montana"),
    _s(None, "MacDonald Pass", 46.5613, -112.3086, group="Idaho & Montana"),
    _s(None, "Rogers Pass", 47.0763, -112.3706, group="Idaho & Montana"),
    _s(None, "Benchmark", 47.4860, -112.8820, group="Idaho & Montana"),
    _s(None, "Marias Pass", 48.3166, -113.3548, group="Idaho & Montana"),
    _s(None, "Waterton Lake", 48.9987, -113.9061),
)

# ── Appalachian Trail: by state, between its best-known towns and gaps ───────
_AT = (
    _s(None, "Springer Mountain", 34.6266, -84.1935, group="Georgia"),
    _s(None, "Dicks Creek Gap", 34.9123, -83.6187, group="North Carolina & Tennessee"),
    _s(None, "Fontana Dam", 35.4513, -83.8115, group="North Carolina & Tennessee"),
    _s(None, "Davenport Gap", 35.7709, -83.1113, group="North Carolina & Tennessee"),
    _s(None, "Hot Springs", 35.8923, -82.8290, group="North Carolina & Tennessee"),
    _s(None, "Damascus", 36.6337, -81.7837, group="Virginia"),
    _s(None, "Pearisburg", 37.3265, -80.7351, group="Virginia"),
    _s(None, "Daleville", 37.4099, -79.9125, group="Virginia"),
    _s(None, "Rockfish Gap", 38.0315, -78.8578, group="Virginia"),
    _s(None, "Harpers Ferry", 39.3254, -77.7389, group="West Virginia & Maryland"),
    _s(None, "Pen Mar", 39.7193, -77.5076, group="Pennsylvania"),
    _s(None, "Duncannon", 40.3981, -77.0230, group="Pennsylvania"),
    _s(None, "Delaware Water Gap", 40.9793, -75.1430, group="New Jersey & New York"),
    _s(None, "Bear Mountain", 41.3120, -74.0072, group="New Jersey & New York"),
    _s(None, "Kent", 41.7248, -73.4771, group="Connecticut & Massachusetts"),
    _s(None, "Dalton", 42.4737, -73.1662, group="Massachusetts & Vermont"),
    _s(None, "Hanover", 43.7023, -72.2895, group="New Hampshire"),
    _s(None, "Glencliff", 43.9828, -71.8934, group="New Hampshire"),
    _s(None, "Gorham", 44.3878, -71.1731, group="New Hampshire & Maine"),
    _s(None, "Rangeley", 44.8859, -70.5430, group="Maine"),
    _s(None, "Monson", 45.2870, -69.5012, group="Maine"),
    _s(None, "Katahdin", 45.9043, -68.9214),
)

# ── Great Divide Trail: the GDTA's sections A–G ──────────────────────────────
# Boundaries where OSM's coded section relations change letter (ew…=A,
# es…=B, en…=C, ek…=D, ei…=E, ef…=F, ec…=G). OSM's line stops short of Kakwa
# Lake, so G ends where the mapping does. Lengths are the GDTA's for A–E;
# F and G have none here, being uncertain where OSM's F ends.
_GDT = (
    _s("A", "Waterton", 48.9987, -113.9061, mi=94),
    _s("B", "Coleman", 49.6366, -114.5224, mi=120),
    _s("C", "Kananaskis Lakes", 50.6171, -115.1126, mi=136),
    _s("D", "Field", 51.3972, -116.4870, mi=66),
    _s("E", "Saskatchewan Crossing", 51.9686, -116.7161, mi=117),
    _s("F", "Jasper", 52.8714, -118.0797),
    _s("G", "Mount Robson", 53.2091, -119.1192),
    _s(None, "Kakwa Lake", 53.8463, -120.4190),
)

# ── Hayduke Trail: its 14 sections (hayduketrail.org) ────────────────────────
# OSM maps 9 to 13 (its "#12" runs from Horseshoe Mesa to Hack Canyon) and a
# piece of 14 in Zion; the rest are listed unmapped.
_HAYDUKE = (
    _s("1", "Arches National Park", mi=39.7),
    _s("2", "Hurrah Pass", mi=47.1),
    _s("3", "Big Spring Trailhead", mi=67.9),
    _s("4", "Hite", mi=35.8),
    _s("5", "Poison Spring Canyon", mi=48.9),
    _s("6", "Burr Trail", mi=72.5),
    _s("7", "Hole-in-the-Rock Road", mi=80.8),
    _s("8", "Round Valley Draw", mi=49.0),
    _s("9", "Willis Creek", 37.5108, -112.2082, mi=66.3),
    _s("10", "Stateline Trailhead", 37.0012, -112.0351, mi=60.9),
    _s("11", "Nankoweap Trailhead", 36.3104, -111.9633, mi=47.1),
    _s("12", "Horseshoe Mesa", 36.0227, -111.9669, mi=34.9),
    _s("13", "North Rim", 36.2170, -112.0570, mi=87.2),
    _s("14", "Hack Canyon", 36.6188, -112.8433, mi=69.9),
    _s(None, "Weeping Wall", 37.2709, -112.9385),
)


# ── Arizona Trail: the Arizona Trail Association's 43 passages ──────────────
# OSM maps the whole trail as one relation. Boundaries are GNIS places on the
# line where there is one (Parker Canyon Lake, Canelo Pass, Kelvin, Sunflower,
# Pine, Schultz Pass, the North Kaibab trailhead, Jacob Lake) and spread by
# the passages' mileages (HikeArizona's) between them. Passage 33, the
# Flagstaff Urban Route, bypasses 32 and is listed as an alternate; it is
# the shorter way from Fisher Point to Schultz Pass, so 32 is routed by a
# point on the Elden loop, and given no length (sources disagree on where it
# starts).
_AZT = (
    _s("1", "U.S.–Mexico border", 31.3336, -110.2827, title="Huachuca Mountains", mi=20.6),
    _s("2", "Parker Canyon Lake", 31.4188, -110.4524, title="Canelo Hills East", mi=13.8),
    _s("3", "Canelo Pass", 31.5061, -110.5528, title="Canelo Hills West", mi=19.3),
    _s("4", "Patagonia", 31.6003, -110.7352, title="Casa Blanca Canyons", mi=22.3),
    _s("5", "Gardner Canyon", 31.7331, -110.7347, title="Santa Rita Mountains", mi=13.9),
    _s("6", "Oak Tree Canyon", 31.8106, -110.7253, title="Las Colinas", mi=13.1),
    _s("7", "Twin Tanks", 31.9089, -110.6722, title="Las Cienegas", mi=12.5),
    _s("8", "Marsh Station Road", 32.011, -110.6463, title="Rincon Valley", mi=14.7),
    _s("9", "Hope Camp", 32.1338, -110.6495, title="Rincon Mountains", mi=22.1),
    _s("10", "Italian Trap", 32.303, -110.569, title="Redington Pass", mi=15.4),
    _s("11", "Gordon Hirabayashi", 32.346, -110.743, title="Santa Catalina Mountains", mi=18.5),
    _s("12", "Marshall Gulch", 32.4462, -110.7608, title="Red Ridge", mi=15.5),
    _s("13", "American Flag", 32.5796, -110.725, title="Oracle", mi=8.6),
    _s("14", "Tiger Mine", 32.6458, -110.7352, title="Black Hills", mi=27.6),
    _s("15", "Freeman Road", 32.8669, -110.8744, title="Tortilla Mountains", mi=28.6),
    _s("16", "Kelvin", 33.1055, -110.9753, title="Gila River Canyons", mi=24.7),
    _s("17", "Tonto National Forest boundary", 33.175, -111.1356, title="Alamo Canyon", mi=11.4),
    _s("18", "Picketpost", 33.2619, -111.174, title="Reavis Canyon", mi=18.2),
    _s("19", "Rogers Trough", 33.4134, -111.1628, title="Superstition Wilderness", mi=29.6),
    _s("20", "Vineyard Trailhead", 33.6723, -111.152, title="Four Peaks", mi=19.4),
    _s("21", "Lone Pine Saddle", 33.7126, -111.3345, title="Pine Mountain", mi=19.4),
    _s("22", "Sunflower", 33.8633, -111.4673, title="Saddle Mountain", mi=16.6),
    _s("23", "Mount Peeley", 33.9907, -111.4847, title="Mazatzal Divide", mi=26.0),
    _s("24", "Red Hills", 34.1725, -111.5088, title="Red Hills", mi=10.9),
    _s("25", "East Verde River", 34.2234, -111.5185, title="Whiterock Mesa", mi=20.6),
    _s("26", "Pine", 34.371, -111.4529, title="Highline", mi=22.3),
    _s("27", "FR 300", 34.428, -111.2796, title="Blue Ridge", mi=15.4),
    _s("28", "Highway 87", 34.5591, -111.228, title="Happy Jack", mi=31.0),
    _s("29", "Gooseberry Springs", 34.7621, -111.4075, title="Mormon Lake", mi=14.8),
    _s("30", "Mayflower Spring", 34.9029, -111.4794, title="Anderson Mesa", mi=17.8),
    _s("31", "Marshall Lake", 35.0524, -111.4455, title="Walnut Canyon", mi=17.7),
    _s("32", "Fisher Point", 35.1509, -111.6000, title="Elden Mountain", via=[(35.2030, -111.4886)]),
    _s("34", "Schultz Pass", 35.2867, -111.633, title="San Francisco Peaks", mi=35.6),
    _s("35", "Cedar Ranch", 35.5826, -111.8035, title="Babbitt Ranch", mi=25.6),
    _s("36", "Moqui Stage Station", 35.813, -111.8696, title="Coconino Rim", mi=18.7),
    _s("37", "Grandview Point", 35.9552, -111.9832, title="Grand Canyon – South Rim", mi=23.1),
    _s("38", "South Kaibab Trailhead", 36.0628, -112.0893, title="Grand Canyon – Inner Gorge", mi=20.5),
    _s("39", "North Kaibab Trailhead", 36.2171, -112.0569, title="Grand Canyon – North Rim", mi=12.4),
    _s("40", "Grand Canyon NP boundary", 36.3371, -112.094, title="Kaibab Plateau South", mi=20.8),
    _s("41", "Telephone Hill", 36.5452, -112.1714, title="Kaibab Plateau Central", mi=16.6),
    _s("42", "Jacob Lake", 36.716, -112.1892, title="Kaibab Plateau North", mi=16.6),
    _s("43", "Winter Road", 36.9101, -112.1159, title="Buckskin Mountain", mi=10.5),
    _s(None, "Utah state line", 37.0012, -112.0351),
)

TRAILS: tuple[Trail, ...] = (
    # ── North America ──
    Trail("pct", "Pacific Crest Trail", r"^(Pacific Crest Trail|PCT - )", (-125.0, 32.0, -116.0, 49.5),
          "PCT", "#1f7a4d", stops=_PCT, main=r"Section [A-R]$"),
    Trail("cdt", "Continental Divide Trail", r"^Continental Divide|^CDT ", (-114.5, 31.3, -104.0, 49.2),
          "CDT", "#2563a8", unit="", stops=_CDT, main=r"^CDT - .* Section$",
          exclude=r"(?i)old route(?! now)|misc|xxx", alt_strip=r"^CDT [a-z-]{2,4}[A-Z]{0,2}\b\s*-?\s*|\s*\bCDT\b|^Continental Divide National Scenic Trail - ",
          alternates=(Alt("Gila River", 33.1964, -108.2075),)),
    Trail("at", "Appalachian Trail", r"^Appalachian Trail", (-84.5, 33.5, -67.8, 46.0),
          "AT", "#2f5d34", unit="", stops=_AT, main=r"^Appalachian Trail$",
          alternates=(Alt("Approach Trail from Amicalola Falls", 34.5576, -84.2491),)),
    Trail("azt", "Arizona Trail", r"^Arizona( National Scenic)? Trail", (-113.5, 31.3, -111.0, 37.2),
          "AZT", "#b05423", unit="Passage", stops=_AZT,
          alternates=(Alt("Passage 33 · Flagstaff Urban Route", 35.2420, -111.6289),)),
    Trail("ct", "Colorado Trail", r"^Colorado Trail|^Collegiate (East|West)", (-108.5, 37.2, -104.8, 39.7),
          "CT", "#0b7a33", unit="Segment", stops=_CT, main=r"^Colorado Trail"),
    Trail("gdt", "Great Divide Trail", r"^Great Divide Trail|^GDT ", (-122.0, 48.9, -114.0, 54.6),
          "GDT", "#3a6ea5", stops=_GDT),
    Trail("hayduke", "Hayduke Trail", r"^Hayduke Trail", (-114.5, 35.8, -108.8, 39.0),
          "HDT", "#a0522d", stops=_HAYDUKE),
    Trail("nct", "North Country Trail", r"^North Country", (-104.5, 39.0, -73.0, 49.4), "NCT", "#3a5fa0"),
    Trail("ft", "Florida Trail", r"^Florida( National Scenic)? Trail", (-87.5, 24.5, -80.0, 31.0), "FT", "#1f8a5c"),
    Trail("pnt", "Pacific Northwest Trail", r"^Pacific Northwest", (-124.9, 47.8, -104.0, 49.4), "PNT", "#1f6f8a"),
    Trail("adt", "American Discovery Trail", r"American Discovery Trail|^ADT[ -]", (-123.5, 36.5, -75.0, 42.0),
          "ADT", "#9c3f7a"),
    Trail("iat", "Ice Age Trail", r"^Ice Age", (-92.9, 42.4, -87.0, 45.9), "IAT", "#7a4fa0"),
    Trail("pht", "Potomac Heritage Trail", r"^Potomac Heritage", (-80.5, 38.0, -76.5, 41.0), "PHT", "#8a6d1f"),
    Trail("jmt", "John Muir Trail", r"^John Muir Trail", (-119.6, 36.5, -118.2, 37.9), "JMT", "#2f6f8a"),
    Trail("lt", "Long Trail", r"^Long Trail", (-73.5, 42.7, -72.4, 45.1), "LT", "#2f7a3f"),
    Trail("sht", "Superior Hiking Trail", r"^Superior Hiking Trail", (-92.1, 46.6, -89.4, 48.1), "SHT", "#1f6f6a"),
    Trail("net", "New England Trail", r"^New England( National Scenic)? Trail", (-73.1, 41.0, -72.3, 42.8),
          "NET", "#5c7a2f"),
    # Ozark Trail (MO) and Ozark Highlands Trail (AR) are different trails:
    # the regexes are precise so they don't merge into one disconnected blob.
    Trail("ot", "Ozark Trail", r"^Ozark Trail", (-92.0, 36.5, -90.0, 38.7), "OT"),
    Trail("oht", "Ozark Highlands Trail", r"^Ozark Highlands Trail", (-94.1, 35.3, -92.4, 36.3), "OHT"),
    Trail("bmt", "Benton MacKaye Trail", r"^Benton MacKaye Trail", (-84.8, 34.5, -83.5, 36.1), "BMT"),
    Trail("mst", "Mountains-to-Sea Trail", r"^Mountains[- ]to[- ]Sea Trail", (-84.0, 34.9, -75.4, 36.6), "MST"),
    Trail("stt", "Sheltowee Trace", r"^Sheltowee Trace", (-84.6, 36.5, -83.0, 38.6), "STT"),
    Trail("trt", "Tahoe Rim Trail", r"^Tahoe Rim Trail", (-120.3, 38.7, -119.8, 39.4), "TRT"),
    Trail("oct", "Oregon Coast Trail", r"^Oregon Coast Trail", (-124.6, 41.9, -123.6, 46.3), "OCT"),
    Trail("hst", "High Sierra Trail", r"^High Sierra Trail", (-118.9, 36.4, -118.2, 36.7), "HST"),
    Trail("sct", "Sunshine Coast Trail", r"Sunshine Coast Trail", (-124.9, 49.5, -124.3, 50.2), "SCT", "#5499c7"),
    Trail("wct", "West Coast Trail", r"West Coast Trail", (-125.7, 48.5, -124.6, 49.0), "WCT", "#1a5276"),
    Trail("ccr", "Camino de Costa Rica", r"Camino de Costa Rica|Camino Costa Rica", (-86.0, 8.0, -82.5, 11.2),
          "CCR", "#1f8a5c"),
    # Trails added in December 2026, each checked to be mapped in OSM under
    # the name its regex takes. Names that repeat elsewhere (Foothills,
    # Long Path, Highline) are told apart by box (route_registry.trail_for).
    Trail("pinhoti", "Pinhoti Trail", r"^Pinhoti Trail", (-86.5, 32.5, -84.2, 35.0), "PHT", "#2e7d32"),
    Trail("foothills", "Foothills Trail", r"^Foothills Trail", (-83.5, 34.8, -82.5, 35.3), "FHT", "#d68910"),
    Trail("bartram", "Bartram Trail", r"^Bartram Trail", (-83.9, 34.6, -83.2, 35.5), "BAR", "#7d6608"),
    Trail("allegheny", "Allegheny Trail", r"^Allegheny Trail", (-81.0, 37.3, -79.3, 39.8), "ALT", "#1e6b30"),
    Trail("idaho-centennial", "Idaho Centennial Trail", r"^Idaho Centennial", (-117.3, 42.0, -114.0, 49.0),
          "ICT", "#2874a6"),
    Trail("get", "Grand Enchantment Trail", r"^Grand Enchantment", (-112.2, 32.0, -106.5, 35.2), "GET", "#a04000"),
    Trail("lonestar", "Lone Star Hiking Trail", r"^Lone Star Hiking", (-96.0, 30.0, -94.8, 30.9), "LSHT", "#558b2f"),
    Trail("ouachita", "Ouachita Trail", r"^Ouachita (National Recreation )?Trail", (-95.0, 34.4, -92.3, 35.0),
          "OUT", "#6e2c00"),
    Trail("wonderland", "Wonderland Trail", r"^Wonderland Trail", (-122.0, 46.7, -121.5, 47.0), "WT", "#5d6d7e"),
    Trail("uinta-highline", "Uinta Highline Trail", r"^Uinta Highline", (-111.0, 40.5, -109.5, 40.9), "UHT",
          "#7b241c"),
    Trail("natchez", "Natchez Trace Trail", r"^Natchez Trace (National Scenic )?Trail", (-91.5, 31.4, -86.7, 36.2),
          "NTT", "#6c3483"),
    Trail("buckeye", "Buckeye Trail", r"^Buckeye Trail", (-84.9, 38.4, -80.5, 42.0), "BT", "#1f618d"),
    Trail("flt", "Finger Lakes Trail", r"^Finger Lakes Trail", (-79.8, 41.9, -74.3, 43.0), "FLT", "#1a5276"),
    Trail("npt", "Northville-Placid Trail", r"^Northville.Placid", (-74.5, 43.2, -73.9, 44.3), "NPT", "#145a32"),
    Trail("cohos", "Cohos Trail", r"^Cohos Trail", (-71.6, 44.0, -71.0, 45.4), "COH", "#6e3b1e"),
    Trail("brt", "Border Route Trail", r"^Border Route Trail", (-91.0, 47.9, -89.9, 48.3), "BRT", "#2e86c1"),
    Trail("kek", "Kekekabic Trail", r"^Kekekabic", (-91.9, 47.9, -90.8, 48.1), "KEK", "#117864"),
    Trail("lhht", "Laurel Highlands Hiking Trail", r"^Laurel Highlands", (-79.6, 39.8, -78.8, 40.5), "LHT",
          "#196f3d"),
    Trail("tuscarora", "Tuscarora Trail", r"^Tuscarora Trail", (-78.7, 38.6, -77.0, 40.3), "TUS", "#1f618d"),
    Trail("longpath", "Long Path", r"^Long Path", (-74.6, 40.7, -73.8, 42.8), "LP", "#1e7a5a"),
    Trail("ridge", "Bay Area Ridge Trail", r"^Bay Area Ridge", (-123.0, 37.0, -121.5, 38.5), "BART", "#1b4f72"),
    Trail("knob", "Knobstone Trail", r"^Knobstone", (-86.3, 38.3, -85.8, 38.8), "KT", "#6e2c00"),
    Trail("massanutten", "Massanutten Trail", r"^Massanutten Trail", (-78.8, 38.6, -78.3, 39.0), "MT", "#4a235a"),
    Trail("lost-coast", "Lost Coast Trail", r"^Lost Coast", (-124.4, 39.8, -123.8, 40.5), "LCT", "#2e4053"),
    Trail("tct", "Trans-Catalina Trail", r"^Trans.Catalina", (-118.65, 33.28, -118.3, 33.5), "TCT", "#2471a3"),
    Trail("odt", "Oregon Desert Trail", r"^Oregon Desert Trail", (-121.5, 41.9, -116.9, 44.5), "ODT", "#b9770e"),
    Trail("bruce", "Bruce Trail", r"^Bruce Trail", (-81.8, 42.8, -79.0, 45.3), "BRU", "#1e6b3a"),
    Trail("rideau", "Rideau Trail", r"^Rideau Trail", (-76.6, 44.2, -75.6, 45.5), "RT", "#e2552b"),
    Trail("ect", "East Coast Trail", r"^East Coast Trail", (-53.2, 46.6, -52.6, 47.9), "ECT", "#1a5276"),
    Trail("fundy", "Fundy Footpath", r"^Fundy Footpath", (-65.6, 45.3, -65.1, 45.6), "FF", "#117a65"),
    Trail("iat-sia", "International Appalachian Trail",
          r"^International Appalachian|^Sentier international des Appalaches", (-70.0, 44.5, -60.0, 51.7),
          "IAT", "#2e4053"),
    Trail("jdf", "Juan de Fuca Marine Trail", r"^Juan de Fuca", (-124.6, 48.3, -123.9, 48.6), "JDF", "#21618c"),
    Trail("chilkoot", "Chilkoot Trail", r"^Chilkoot", (-135.5, 59.4, -134.8, 59.9), "CHK", "#784212"),
    Trail("voyageur", "Voyageur Trail", r"^Voyageur Trail", (-90.0, 46.0, -79.0, 49.0), "VT", "#b03a2e"),
    Trail("la-cloche", "La Cloche Silhouette Trail", r"^La Cloche", (-81.7, 46.0, -81.3, 46.2), "LCS",
          "#5b2c6f"),
    Trail("ganaraska", "Ganaraska Trail", r"^Ganaraska", (-80.5, 43.9, -78.2, 45.2), "GAN"),
    # ── Europe ──
    Trail("tmb", "Tour du Mont Blanc", r"Tour du Mont.?Blanc", (6.5, 45.6, 7.3, 46.1), "TMB", "#c0392b"),
    Trail("gr20", "GR20", r"GR ?20([^0-9]|$)", (8.4, 41.3, 9.6, 42.8), "GR20", "#6c3483"),
    Trail("gr10", "GR10", r"GR ?10([^0-9]|$)", (-2.0, 42.3, 3.3, 43.5), "GR10", "#1f8a8a"),
    Trail("gr11", "Senda Pirenaica (GR11)", r"GR ?11([^0-9]|$)|Senda Pirenaica", (-2.0, 42.2, 3.4, 43.0), "GR11", "#b9770e"),
    Trail("haute", "Haute Route", r"Haute Route", (6.8, 45.7, 8.2, 46.4), "HR", "#922b21"),
    Trail("camino", "Camino de Santiago", r"Camino de Santiago|Camino Franc|Way of Saint James|Jakobsweg",
          (-9.3, 41.8, -1.0, 43.9), "CAM", "#d4ac0d"),
    Trail("whw", "West Highland Way", r"West Highland Way", (-5.2, 55.8, -4.3, 56.9), "WHW", "#196f3d"),
    Trail("pw", "Pennine Way", r"Pennine Way", (-2.7, 53.3, -1.9, 55.7), "PW", "#7d6608"),
    Trail("swcp", "South West Coast Path", r"South West Coast Path", (-6.5, 50.0, -2.4, 51.4), "SWCP", "#1a5276"),
    Trail("kungs", "Kungsleden", r"Kungsleden", (12.0, 65.5, 21.0, 69.2), "KL", "#5499c7"),
    Trail("laug", "Laugavegur", r"Laugavegur", (-19.6, 63.6, -18.6, 64.4), "LV", "#a93226"),
    Trail("av1", "Alta Via 1", r"Alta Via 1([^0-9]|$)", (11.6, 46.1, 12.6, 46.8), "AV1", "#6e2c00"),
    Trail("gr5", "GR5 (Grande Traversée des Alpes)", r"GR ?5([^0-9]|$)|Grande Travers.e des Alpes",
          (5.8, 43.6, 7.6, 46.5), "GR5", "#2e86c1"),
    Trail("cwt", "Cape Wrath Trail", r"Cape Wrath Trail", (-5.6, 56.7, -4.6, 58.7), "CWT", "#515a5a"),
    Trail("c2cuk", "Coast to Coast", r"Coast to Coast", (-3.6, 54.2, -0.5, 54.8), "C2C", "#196f3d"),
    Trail("norte", "Camino del Norte", r"Camino del Norte", (-9.3, 43.0, -1.7, 43.6), "NOR", "#d4ac0d"),
    Trail("vicentina", "Rota Vicentina", r"Rota Vicentina|Fishermen's Trail", (-9.0, 37.0, -8.5, 38.1), "RV", "#ca6f1e"),
    Trail("rennsteig", "Rennsteig", r"^Rennsteig", (10.0, 50.2, 11.7, 51.0), "RS"),
    Trail("malerweg", "Malerweg", r"^Malerweg", (13.8, 50.8, 14.4, 51.0), "MW"),
    Trail("rheinsteig", "Rheinsteig", r"^Rheinsteig", (7.0, 49.9, 8.3, 50.8), "RHS"),
    Trail("goldsteig", "Goldsteig", r"^Goldsteig", (11.8, 48.5, 13.9, 50.0), "GS"),
    Trail("eifelsteig", "Eifelsteig", r"^Eifelsteig", (6.0, 49.7, 7.0, 50.8), "ES"),
    Trail("westweg", "Westweg", r"^Westweg", (7.5, 47.5, 8.7, 48.95), "WW"),
    Trail("offa", "Offa's Dyke Path", r"^Offa.s Dyke", (-3.4, 51.5, -2.6, 53.4), "ODP"),
    Trail("hadrian", "Hadrian's Wall Path", r"^Hadrian.s Wall", (-3.3, 54.8, -1.5, 55.1), "HWP"),
    Trail("cotswold", "Cotswold Way", r"^Cotswold Way", (-2.5, 51.3, -1.7, 52.1), "CW"),
    Trail("sdw", "South Downs Way", r"^South Downs Way", (-1.4, 50.7, 0.3, 51.1), "SDW"),
    Trail("thames", "Thames Path", r"^Thames Path", (-2.1, 51.4, 0.1, 51.8), "TP"),
    Trail("pcp", "Pembrokeshire Coast Path", r"^Pembrokeshire Coast", (-5.4, 51.6, -4.6, 52.2), "PCP"),
    Trail("wcp", "Wales Coast Path", r"^Wales Coast Path", (-5.4, 51.3, -2.6, 53.5), "WCP"),
    Trail("suw", "Southern Upland Way", r"^Southern Upland Way", (-5.2, 54.8, -2.0, 55.9), "SUW"),
    Trail("speyside", "Speyside Way", r"^Speyside Way", (-4.0, 57.0, -2.9, 57.7), "SW"),
    Trail("ggw", "Great Glen Way", r"^Great Glen Way", (-5.2, 56.7, -4.1, 57.6), "GGW"),
    Trail("wicklow", "Wicklow Way", r"^Wicklow Way", (-6.7, 52.6, -6.1, 53.3), "WKW"),
    Trail("hrp", "Haute Randonnée Pyrénéenne", r"^Haute Randonn.e Pyr|^HRP( |$)", (-1.8, 42.3, 3.3, 43.4), "HRP"),
    Trail("gr54", "Tour de l'Oisans (GR54)", r"^GR ?54( |$)|Tour de l.Oisans", (5.9, 44.6, 6.6, 45.1), "GR54"),
    Trail("gr70", "Chemin de Stevenson (GR70)", r"^GR ?70( |$)|Chemin de Stevenson", (2.8, 43.9, 4.1, 45.1), "GR70"),
    Trail("gr221", "Ruta de Pedra en Sec (GR221)", r"^GR ?221|Ruta de Pedra en Sec", (2.3, 39.5, 3.2, 39.95), "GR221"),
    Trail("francigena", "Via Francigena", r"^Via Francigena", (1.5, 41.8, 12.6, 51.3), "VF"),
    Trail("portugues", "Camino Portugués", r"^Camino Portugu|^Caminho Portugu", (-9.3, 38.6, -8.2, 42.9), "CP"),
    Trail("algarviana", "Via Algarviana", r"^Via Algarviana", (-9.0, 37.0, -7.4, 37.5), "VA"),
    Trail("tst", "Trans Swiss Trail", r"^Trans Swiss Trail", (5.9, 45.8, 9.0, 47.5), "TST"),
    Trail("adlerweg", "Adlerweg", r"^Adlerweg|Eagle Walk", (10.1, 46.8, 12.9, 47.7), "AW"),
    Trail("lechweg", "Lechweg", r"^Lechweg", (10.0, 47.1, 10.8, 47.6), "LW"),
    Trail("padjelanta", "Padjelantaleden", r"^Padjelantaleden", (16.0, 66.9, 18.5, 67.9), "PL"),
    Trail("nordkalott", "Nordkalottleden", r"^Nordkalottleden|^Nordkalottruta|Arctic Trail", (16.0, 66.9, 22.0, 69.4), "NKL"),
    Trail("bergslagsleden", "Bergslagsleden", r"^Bergslagsleden", (14.0, 58.8, 15.6, 60.3), "BL"),
    Trail("skaneleden", "Skåneleden", r"^Skåneleden", (12.4, 55.3, 14.6, 56.5), "SL"),
    Trail("hoga-kusten", "Höga Kustenleden", r"^Höga Kusten", (17.8, 62.6, 19.0, 63.4), "HKL"),
    Trail("carian", "Carian Trail", r"^Carian Trail|Karia Yolu", (27.3, 36.6, 28.4, 37.3), "KY"),
    Trail("transcaucasian", "Transcaucasian Trail", r"^Transcaucasian", (39.0, 38.8, 49.0, 43.6), "TCT"),
    # ── Asia / Middle East ──
    Trail("int", "Israel National Trail", r"Israel National Trail|Israel Trail", (34.0, 29.4, 35.9, 33.4),
          "INT", "#2471a3"),
    Trail("lycian", "Lycian Way", r"Lycian Way|Likya Yolu", (28.8, 36.0, 30.6, 37.1), "LYC", "#ca6f1e"),
    Trail("jordan", "Jordan Trail", r"Jordan Trail", (34.9, 29.1, 36.4, 32.9), "JT", "#935116"),
    Trail("annap", "Annapurna Circuit", r"Annapurna Circuit", (83.4, 28.2, 84.6, 29.0), "AC", "#1f618d"),
    Trail("ebc", "Everest Base Camp", r"Everest Base Camp|Khumbu", (86.4, 27.5, 87.1, 28.3), "EBC", "#515a5a"),
    Trail("kumano", "Kumano Kodo", r"Kumano Kodo", (135.3, 33.6, 136.3, 34.3), "KK", "#a93226"),
    Trail("manaslu", "Manaslu Circuit", r"Manaslu", (84.4, 28.3, 85.2, 28.8), "MAN", "#6e2c00"),
    Trail("markha", "Markha Valley", r"Markha", (77.3, 33.6, 77.8, 34.1), "MKV", "#935116"),
    Trail("nakasendo", "Nakasendo", r"^Nakasend|^中山道", (135.7, 35.0, 139.7, 36.5), "NKS"),
    Trail("shikoku", "Shikoku Pilgrimage", r"Shikoku|四国遍路|へんろ道", (132.4, 32.7, 134.8, 34.5), "88"),
    Trail("jeju", "Jeju Olle Trail", r"^(Jeju )?Olle|^Ollegil|올레", (126.1, 33.1, 127.0, 33.6), "OL"),
    Trail("snowman", "Snowman Trek", r"^Snowman", (89.4, 27.7, 90.6, 28.3), "SMT"),
    Trail("langtang", "Langtang Valley Trek", r"^Langtang", (85.2, 28.0, 85.8, 28.4), "LT"),
    Trail("ght", "Great Himalaya Trail", r"^Great Himalaya", (80.0, 26.5, 88.3, 30.5), "GHT"),
    Trail("masar", "Masar Ibrahim al-Khalil", r"^Masar Ibrahim|Abraham Path", (34.8, 31.2, 35.6, 32.6), "MI"),
    # ── Oceania ──
    Trail("te", "Te Araroa", r"Te Araroa", (166.0, -47.5, 179.5, -34.0), "TA", "#117a65"),
    Trail("milford", "Milford Track", r"Milford Track", (167.5, -45.1, 168.3, -44.4), "MIL", "#1abc9c"),
    Trail("routeburn", "Routeburn Track", r"Routeburn", (167.9, -45.1, 168.4, -44.5), "RBN", "#16a085"),
    Trail("overland", "Overland Track", r"Overland Track", (145.6, -42.3, 146.4, -41.4), "OLT", "#2980b9"),
    Trail("larapinta", "Larapinta Trail", r"Larapinta", (132.4, -24.2, 134.2, -22.8), "LAR", "#ca5010"),
    Trail("bibb", "Bibbulmun Track", r"Bibbulmun", (115.4, -35.3, 116.7, -31.6), "BIB", "#196f3d"),
    Trail("aawt", "Australian Alps Walking Track", r"Australian Alps Walking", (146.0, -37.6, 148.9, -35.4),
          "AAWT", "#6c3483"),
    Trail("kepler", "Kepler Track", r"Kepler Track", (167.4, -45.6, 167.9, -45.2), "KEP", "#117a65"),
    Trail("abel", "Abel Tasman Coast Track", r"Abel Tasman", (172.8, -41.1, 173.2, -40.7), "ATC", "#16a085"),
    Trail("tongariro", "Tongariro Northern Circuit", r"Tongariro Northern Circuit|Tongariro Alpine Crossing",
          (175.4, -39.35, 175.85, -38.95), "TNC", "#ca5010"),
    Trail("heaphy", "Heaphy Track", r"Heaphy", (172.0, -41.3, 172.7, -40.8), "HEA", "#1e8449"),
    Trail("rakiura", "Rakiura Track", r"Rakiura", (167.8, -47.05, 168.35, -46.6), "RAK", "#6c3483"),
    Trail("paparoa", "Paparoa Track", r"Paparoa", (171.2, -42.3, 171.8, -41.9), "PAP", "#b9770e"),
    Trail("waikare", "Lake Waikaremoana Track", r"Waikaremoana", (176.9, -38.95, 177.35, -38.55), "WAI", "#1f618d"),
    Trail("threecapes", "Three Capes Track", r"Three Capes", (147.8, -43.35, 148.05, -42.95), "3CT", "#922b21"),
    Trail("c2cau", "Cape to Cape Track", r"Cape to Cape", (114.9, -34.4, 115.2, -33.5), "C2C", "#2980b9"),
    Trail("heysen", "Heysen Trail", r"Heysen", (138.4, -35.7, 139.2, -32.7), "HEY", "#8a6d1f"),
    Trail("gow", "Great Ocean Walk", r"Great Ocean Walk", (143.0, -38.9, 143.6, -38.6), "GOW", "#1abc9c"),
    Trail("hume-hovell", "Hume and Hovell Walking Track", r"^Hume (and|&) Hovell", (146.9, -36.1, 149.2, -34.6), "HH"),
    Trail("gnw", "Great North Walk", r"^Great North Walk", (150.9, -33.9, 151.8, -32.8), "GNW"),
    Trail("six-foot", "Six Foot Track", r"^Six Foot Track", (150.0, -33.9, 150.4, -33.6), "6FT"),
    Trail("thorsborne", "Thorsborne Trail", r"^Thorsborne", (146.0, -18.5, 146.4, -18.1), "TT"),
    Trail("gsww", "Great South West Walk", r"^Great South West Walk", (141.0, -38.5, 141.7, -37.9), "GSWW"),
    Trail("qct", "Queen Charlotte Track", r"^Queen Charlotte Track$", (173.8, -41.3, 174.4, -40.9), "QCT"),
    Trail("old-ghost", "Old Ghost Road", r"^Old Ghost Road", (171.9, -41.9, 172.4, -41.5), "OGR"),
    Trail("hollyford", "Hollyford Track", r"^Hollyford", (168.0, -44.8, 168.4, -44.3), "HFT"),
    Trail("rees-dart", "Rees-Dart Track", r"^Rees.Dart", (168.2, -44.8, 168.6, -44.4), "RDT"),
    Trail("hump-ridge", "Hump Ridge Track", r"^Hump Ridge", (167.3, -46.3, 167.6, -46.0), "HRT"),
    # ── South America ──
    Trail("inca", "Inca Trail", r"Inca Trail|Camino Inca", (-72.7, -13.5, -71.9, -12.9), "INCA", "#b7950b"),
    Trail("tdp", "Torres del Paine Circuit", r"Torres del Paine|Paine Circuit", (-73.3, -51.5, -72.6, -50.7),
          "TDP", "#1f618d"),
    Trail("huay", "Huayhuash Circuit", r"Huayhuash", (-77.1, -10.5, -76.6, -9.9), "HUA", "#117864"),
    Trail("perdida", "Ciudad Perdida", r"Ciudad Perdida|Lost City|Teyuna", (-74.2, 10.9, -73.8, 11.3), "CP", "#117864"),
    Trail("choque", "Choquequirao", r"Choquequirao", (-73.1, -13.5, -72.5, -13.1), "CHQ", "#b7950b"),
    Trail("gpt", "Greater Patagonian Trail", r"^Greater Patagonian", (-75.0, -55.0, -68.0, -33.0), "GPT"),
    Trail("ausangate", "Ausangate Circuit", r"^Ausangate", (-71.4, -13.9, -71.1, -13.7), "AUS"),
    # ── Africa ──
    Trail("otter", "Otter Trail", r"Otter Trail", (23.3, -34.2, 24.3, -33.8), "OT", "#1e8449"),
    Trail("drak", "Drakensberg Traverse", r"Drakensberg", (28.7, -30.4, 29.8, -28.5), "DRK", "#7e5109"),
    Trail("frc", "Fish River Canyon", r"Fish River Canyon", (17.4, -28.1, 18.0, -27.4), "FRC", "#a04000"),
    Trail("toubkal", "Toubkal Circuit", r"Toubkal", (-8.2, 30.9, -7.6, 31.3), "TBK", "#a04000"),
    Trail("simien", "Simien Traverse", r"Simien|Semien", (37.8, 12.9, 38.5, 13.4), "SIM", "#7d6608"),
    Trail("amatola", "Amatola Trail", r"^Amatola|^Amathole", (26.8, -32.8, 27.5, -32.5), "AMT"),
    Trail("tsitsikamma", "Tsitsikamma Trail", r"^Tsitsikamma", (23.4, -34.1, 24.2, -33.8), "TSI"),
)
