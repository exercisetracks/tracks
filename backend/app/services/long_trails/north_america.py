# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The famous long trails of North America.

To add one: put a `Trail(...)` line at the end of `TRAILS` below, then follow
README.md beside this file (look up its OSM ids, run the tests). Every field
is explained in model.py. A trail that crosses regions goes in the one where
it starts.
"""

from __future__ import annotations

from app.services.long_trails.model import Alt, Trail, stop

# Roughly where this region's trails lie: (west, south, east, north). Only a
# check (the tests): a trail's box outside it was almost always written
# latitude first, or with a western longitude missing its minus sign.
BOUNDS = (-170.0, 5.0, -50.0, 84.0)


# ── Official segments ────────────────────────────────────────────────────────
# The few trails cut at published segments; see "Segments" in model.py.

# ── Colorado Trail: the Colorado Trail Foundation's 28 segments ──────────────
# Seg. 9–15 ends from OSM's own segment relations; passes from GNIS; the rest
# spread between those by the official mileages (CTF databook).
_CT = (
    stop("1", "Waterton Canyon Trailhead", 39.4913, -105.0951, mi=16.8),
    stop("2", "South Platte River Trailhead", 39.3974, -105.1700, mi=11.5),
    stop("3", "Little Scraggy Trailhead", 39.3425, -105.2651, mi=12.2),
    stop("4", "Rolling Creek Trailhead", 39.3365, -105.4044, mi=16.1),
    stop("5", "Long Gulch", 39.3473, -105.6173, mi=14.6),
    stop("6", "Kenosha Pass", 39.4128, -105.7573, mi=32.9),
    stop("7", "Gold Hill Trailhead", 39.5398, -106.0592, mi=12.8),
    stop("8", "Copper Mountain", 39.4975, -106.1487, mi=25.4),
    stop("9", "Tennessee Pass", 39.3626, -106.3113, mi=13.6),
    stop("10", "Hagerman Pass Road", 39.2696, -106.4330, mi=13.5),
    stop("11", "Halfmoon Creek", 39.1513, -106.4190, mi=21.6),
    stop("12", "Clear Creek Road", 39.0217, -106.2829, mi=18.4),
    stop("13", "North Cottonwood Creek Road", 38.8657, -106.2410, mi=22.5),
    stop("14", "Chalk Creek Trailhead", 38.7168, -106.1999, mi=20.4),
    stop("15", "US-50", 38.5437, -106.2428, mi=14.4),
    stop("16", "Marshall Pass", 38.3914, -106.2470, mi=14.5),
    stop("17", "Sargents Mesa", 38.2918, -106.3780, mi=20.6),
    stop("18", "Colorado Highway 114", 38.2229, -106.5914, mi=13.6),
    stop("19", "Saguache Park Road", 38.1316, -106.6970, mi=13.7),
    stop("20", "Eddiesville Trailhead", 38.0230, -106.8369, mi=12.1),
    stop("21", "San Luis Pass", 37.9714, -106.9730, mi=15.1),
    stop("22", "Spring Creek Pass", 37.9404, -107.1595, mi=17.2),
    stop("23", "Carson Saddle", 37.8697, -107.3413, mi=22.6),
    stop("24", "Stony Pass Road", 37.7939, -107.5469, mi=20.7),
    stop("25", "Molas Pass", 37.7392, -107.6972, mi=20.4),
    stop("26", "Bolam Pass Road", 37.7105, -107.9068, mi=10.9),
    stop("27", "Hotel Draw Road", 37.6454, -107.9607, mi=20.6),
    stop("28", "Kennebec Trailhead", 37.4485, -108.0001, mi=21.9),
    stop(None, "Junction Creek Trailhead", 37.3327, -107.9052),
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
    [stop(r, p, la, lo, group="California") for r, p, la, lo in _PCT_CA]
    + [stop(r, p, la, lo, group="Oregon") for r, p, la, lo in _PCT_OR]
    + [stop(r, p, la, lo, group="Washington") for r, p, la, lo in _PCT_WA]
    + [stop(None, "Manning Park", 49.0632, -120.7875)]
)

# ── Continental Divide Trail: town to town, by state ─────────────────────────
# The CDTC publishes no fixed segments; these are the resupply towns and the
# passes the trail crosses to reach them. Passes and towns from GNIS; where a
# town is off the trail (Rangeley, Monida), the nearest point of the line.
_CDT = (
    stop(None, "Crazy Cook Monument", 31.3333, -108.5302, group="New Mexico"),
    stop(None, "Lordsburg", 32.3504, -108.7087, group="New Mexico"),
    stop(None, "Silver City", 32.7701, -108.2803, group="New Mexico"),
    stop(None, "Pie Town", 34.2984, -108.1348, group="New Mexico"),
    stop(None, "Grants", 35.1473, -107.8514, group="New Mexico"),
    stop(None, "Cuba", 36.0222, -106.9584, group="New Mexico"),
    stop(None, "Ghost Ranch", 36.3306, -106.4728, group="New Mexico"),
    stop(None, "Cumbres Pass", 37.0206, -106.4500, group="Colorado"),
    stop(None, "Wolf Creek Pass", 37.4825, -106.7989, group="Colorado"),
    stop(None, "Spring Creek Pass", 37.9408, -107.1592, group="Colorado"),
    stop(None, "Monarch Pass", 38.4967, -106.3256, group="Colorado"),
    stop(None, "Twin Lakes", 39.0817, -106.3806, group="Colorado"),
    stop(None, "Tennessee Pass", 39.3621, -106.3109, group="Colorado"),
    stop(None, "Georgia Pass", 39.4583, -105.9167, group="Colorado"),
    stop(None, "Berthoud Pass", 39.7983, -105.7778, group="Colorado"),
    stop(None, "Grand Lake", 40.2522, -105.8231, group="Colorado"),
    stop(None, "Rabbit Ears Pass", 40.3847, -106.6117, group="Colorado"),
    stop(None, "Battle Pass", 41.1555, -106.9826, group="Wyoming"),
    stop(None, "Rawlins", 41.7911, -107.2387, group="Wyoming"),
    stop(None, "South Pass City", 42.4683, -108.7998, group="Wyoming"),
    stop(None, "Big Sandy Trailhead", 42.6893, -109.2637, group="Wyoming"),
    stop(None, "Togwotee Pass", 43.7499, -110.0799, group="Wyoming"),
    stop(None, "Old Faithful", 44.4605, -110.8283, group="Wyoming"),
    stop(None, "Idaho state line", 44.4083, -111.0493, group="Idaho & Montana"),
    stop(None, "Monida Pass", 44.5442, -112.2946, group="Idaho & Montana"),
    stop(None, "Bannock Pass", 44.8142, -113.2722, group="Idaho & Montana"),
    stop(None, "Chief Joseph Pass", 45.6846, -113.9331, group="Idaho & Montana"),
    stop(None, "Pipestone Pass", 45.8566, -112.4395, group="Idaho & Montana"),
    stop(None, "MacDonald Pass", 46.5613, -112.3086, group="Idaho & Montana"),
    stop(None, "Rogers Pass", 47.0763, -112.3706, group="Idaho & Montana"),
    stop(None, "Benchmark", 47.4860, -112.8820, group="Idaho & Montana"),
    stop(None, "Marias Pass", 48.3166, -113.3548, group="Idaho & Montana"),
    stop(None, "Waterton Lake", 48.9987, -113.9061),
)

# ── Appalachian Trail: by state, between its best-known towns and gaps ───────
_AT = (
    stop(None, "Springer Mountain", 34.6266, -84.1935, group="Georgia"),
    stop(None, "Dicks Creek Gap", 34.9123, -83.6187, group="North Carolina & Tennessee"),
    stop(None, "Fontana Dam", 35.4513, -83.8115, group="North Carolina & Tennessee"),
    stop(None, "Davenport Gap", 35.7709, -83.1113, group="North Carolina & Tennessee"),
    stop(None, "Hot Springs", 35.8923, -82.8290, group="North Carolina & Tennessee"),
    stop(None, "Damascus", 36.6337, -81.7837, group="Virginia"),
    stop(None, "Pearisburg", 37.3265, -80.7351, group="Virginia"),
    stop(None, "Daleville", 37.4099, -79.9125, group="Virginia"),
    stop(None, "Rockfish Gap", 38.0315, -78.8578, group="Virginia"),
    stop(None, "Harpers Ferry", 39.3254, -77.7389, group="West Virginia & Maryland"),
    stop(None, "Pen Mar", 39.7193, -77.5076, group="Pennsylvania"),
    stop(None, "Duncannon", 40.3981, -77.0230, group="Pennsylvania"),
    stop(None, "Delaware Water Gap", 40.9793, -75.1430, group="New Jersey & New York"),
    stop(None, "Bear Mountain", 41.3120, -74.0072, group="New Jersey & New York"),
    stop(None, "Kent", 41.7248, -73.4771, group="Connecticut & Massachusetts"),
    stop(None, "Dalton", 42.4737, -73.1662, group="Massachusetts & Vermont"),
    stop(None, "Hanover", 43.7023, -72.2895, group="New Hampshire"),
    stop(None, "Glencliff", 43.9828, -71.8934, group="New Hampshire"),
    stop(None, "Gorham", 44.3878, -71.1731, group="New Hampshire & Maine"),
    stop(None, "Rangeley", 44.8859, -70.5430, group="Maine"),
    stop(None, "Monson", 45.2870, -69.5012, group="Maine"),
    stop(None, "Katahdin", 45.9043, -68.9214),
)

# ── Great Divide Trail: the GDTA's sections A–G ──────────────────────────────
# Boundaries where OSM's coded section relations change letter (ew…=A,
# es…=B, en…=C, ek…=D, ei…=E, ef…=F, ec…=G). OSM's line stops short of Kakwa
# Lake, so G ends where the mapping does. Lengths are the GDTA's for A–E;
# F and G have none here, being uncertain where OSM's F ends.
_GDT = (
    stop("A", "Waterton", 48.9987, -113.9061, mi=94),
    stop("B", "Coleman", 49.6366, -114.5224, mi=120),
    stop("C", "Kananaskis Lakes", 50.6171, -115.1126, mi=136),
    stop("D", "Field", 51.3972, -116.4870, mi=66),
    stop("E", "Saskatchewan Crossing", 51.9686, -116.7161, mi=117),
    stop("F", "Jasper", 52.8714, -118.0797),
    stop("G", "Mount Robson", 53.2091, -119.1192),
    stop(None, "Kakwa Lake", 53.8463, -120.4190),
)

# ── Hayduke Trail: its 14 sections (hayduketrail.org) ────────────────────────
# OSM maps 9 to 13 (its "#12" runs from Horseshoe Mesa to Hack Canyon) and a
# piece of 14 in Zion; the rest are listed unmapped.
_HAYDUKE = (
    stop("1", "Arches National Park", mi=39.7),
    stop("2", "Hurrah Pass", mi=47.1),
    stop("3", "Big Spring Trailhead", mi=67.9),
    stop("4", "Hite", mi=35.8),
    stop("5", "Poison Spring Canyon", mi=48.9),
    stop("6", "Burr Trail", mi=72.5),
    stop("7", "Hole-in-the-Rock Road", mi=80.8),
    stop("8", "Round Valley Draw", mi=49.0),
    stop("9", "Willis Creek", 37.5108, -112.2082, mi=66.3),
    stop("10", "Stateline Trailhead", 37.0012, -112.0351, mi=60.9),
    stop("11", "Nankoweap Trailhead", 36.3104, -111.9633, mi=47.1),
    stop("12", "Horseshoe Mesa", 36.0227, -111.9669, mi=34.9),
    stop("13", "North Rim", 36.2170, -112.0570, mi=87.2),
    stop("14", "Hack Canyon", 36.6188, -112.8433, mi=69.9),
    stop(None, "Weeping Wall", 37.2709, -112.9385),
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
    stop("1", "U.S.–Mexico border", 31.3336, -110.2827, title="Huachuca Mountains", mi=20.6),
    stop("2", "Parker Canyon Lake", 31.4188, -110.4524, title="Canelo Hills East", mi=13.8),
    stop("3", "Canelo Pass", 31.5061, -110.5528, title="Canelo Hills West", mi=19.3),
    stop("4", "Patagonia", 31.6003, -110.7352, title="Casa Blanca Canyons", mi=22.3),
    stop("5", "Gardner Canyon", 31.7331, -110.7347, title="Santa Rita Mountains", mi=13.9),
    stop("6", "Oak Tree Canyon", 31.8106, -110.7253, title="Las Colinas", mi=13.1),
    stop("7", "Twin Tanks", 31.9089, -110.6722, title="Las Cienegas", mi=12.5),
    stop("8", "Marsh Station Road", 32.011, -110.6463, title="Rincon Valley", mi=14.7),
    stop("9", "Hope Camp", 32.1338, -110.6495, title="Rincon Mountains", mi=22.1),
    stop("10", "Italian Trap", 32.303, -110.569, title="Redington Pass", mi=15.4),
    stop("11", "Gordon Hirabayashi", 32.346, -110.743, title="Santa Catalina Mountains", mi=18.5),
    stop("12", "Marshall Gulch", 32.4462, -110.7608, title="Red Ridge", mi=15.5),
    stop("13", "American Flag", 32.5796, -110.725, title="Oracle", mi=8.6),
    stop("14", "Tiger Mine", 32.6458, -110.7352, title="Black Hills", mi=27.6),
    stop("15", "Freeman Road", 32.8669, -110.8744, title="Tortilla Mountains", mi=28.6),
    stop("16", "Kelvin", 33.1055, -110.9753, title="Gila River Canyons", mi=24.7),
    stop("17", "Tonto National Forest boundary", 33.175, -111.1356, title="Alamo Canyon", mi=11.4),
    stop("18", "Picketpost", 33.2619, -111.174, title="Reavis Canyon", mi=18.2),
    stop("19", "Rogers Trough", 33.4134, -111.1628, title="Superstition Wilderness", mi=29.6),
    stop("20", "Vineyard Trailhead", 33.6723, -111.152, title="Four Peaks", mi=19.4),
    stop("21", "Lone Pine Saddle", 33.7126, -111.3345, title="Pine Mountain", mi=19.4),
    stop("22", "Sunflower", 33.8633, -111.4673, title="Saddle Mountain", mi=16.6),
    stop("23", "Mount Peeley", 33.9907, -111.4847, title="Mazatzal Divide", mi=26.0),
    stop("24", "Red Hills", 34.1725, -111.5088, title="Red Hills", mi=10.9),
    stop("25", "East Verde River", 34.2234, -111.5185, title="Whiterock Mesa", mi=20.6),
    stop("26", "Pine", 34.371, -111.4529, title="Highline", mi=22.3),
    stop("27", "FR 300", 34.428, -111.2796, title="Blue Ridge", mi=15.4),
    stop("28", "Highway 87", 34.5591, -111.228, title="Happy Jack", mi=31.0),
    stop("29", "Gooseberry Springs", 34.7621, -111.4075, title="Mormon Lake", mi=14.8),
    stop("30", "Mayflower Spring", 34.9029, -111.4794, title="Anderson Mesa", mi=17.8),
    stop("31", "Marshall Lake", 35.0524, -111.4455, title="Walnut Canyon", mi=17.7),
    stop("32", "Fisher Point", 35.1509, -111.6000, title="Elden Mountain", via=[(35.2030, -111.4886)]),
    stop("34", "Schultz Pass", 35.2867, -111.633, title="San Francisco Peaks", mi=35.6),
    stop("35", "Cedar Ranch", 35.5826, -111.8035, title="Babbitt Ranch", mi=25.6),
    stop("36", "Moqui Stage Station", 35.813, -111.8696, title="Coconino Rim", mi=18.7),
    stop("37", "Grandview Point", 35.9552, -111.9832, title="Grand Canyon – South Rim", mi=23.1),
    stop("38", "South Kaibab Trailhead", 36.0628, -112.0893, title="Grand Canyon – Inner Gorge", mi=20.5),
    stop("39", "North Kaibab Trailhead", 36.2171, -112.0569, title="Grand Canyon – North Rim", mi=12.4),
    stop("40", "Grand Canyon NP boundary", 36.3371, -112.094, title="Kaibab Plateau South", mi=20.8),
    stop("41", "Telephone Hill", 36.5452, -112.1714, title="Kaibab Plateau Central", mi=16.6),
    stop("42", "Jacob Lake", 36.716, -112.1892, title="Kaibab Plateau North", mi=16.6),
    stop("43", "Winter Road", 36.9101, -112.1159, title="Buckskin Mountain", mi=10.5),
    stop(None, "Utah state line", 37.0012, -112.0351),
)

TRAILS: tuple[Trail, ...] = (
    Trail("pct", "Pacific Crest Trail", r"^(Pacific Crest Trail|PCT - )", (-125.0, 32.0, -116.0, 49.5),
          "PCT", "#1f7a4d", stops=_PCT, main=r"Section [A-R]$"),
    Trail("cdt", "Continental Divide Trail", r"^Continental Divide|^CDT ", (-114.5, 31.2, -104.0, 49.2),
          "CDT", "#2563a8", unit="", stops=_CDT, main=r"^CDT - .* Section$",
          exclude=r"(?i)old route(?! now)|misc|xxx", alt_strip=r"^CDT [a-z-]{2,4}[A-Z]{0,2}\b\s*-?\s*|\s*\bCDT\b|^Continental Divide National Scenic Trail - ",
          alternates=(Alt("Gila River", 33.1964, -108.2075),)),
    Trail("at", "Appalachian Trail", r"^Appalachian Trail", (-84.5, 33.5, -67.8, 46.1),
          "AT", "#2f5d34", unit="", stops=_AT, main=r"^Appalachian Trail$",
          alternates=(Alt("Approach Trail from Amicalola Falls", 34.5576, -84.2491),)),
    Trail("azt", "Arizona Trail", r"^Arizona( National Scenic)? Trail", (-113.5, 31.2, -110.1, 37.2),
          "AZT", "#b05423", unit="Passage", stops=_AZT,
          alternates=(Alt("Passage 33 · Flagstaff Urban Route", 35.2420, -111.6289),)),
    Trail("ct", "Colorado Trail", r"^Colorado Trail|^Collegiate (East|West)", (-108.5, 37.2, -104.8, 39.7),
          "CT", "#0b7a33", unit="Segment", stops=_CT, main=r"^Colorado Trail"),
    Trail("gdt", "Great Divide Trail", r"^Great Divide Trail|^GDT ", (-122.0, 48.8, -113.8, 54.6),
          "GDT", "#3a6ea5", stops=_GDT),
    Trail("hayduke", "Hayduke Trail", r"^Hayduke Trail", (-114.5, 35.8, -108.8, 39.0),
          "HDT", "#a0522d", stops=_HAYDUKE),
    Trail("nct", "North Country Trail", r"^North Country", (-104.5, 38.5, -72.7, 49.4), "NCT", "#3a5fa0"),
    Trail("ft", "Florida Trail", r"^Florida( National Scenic)? Trail", (-87.5, 24.5, -80.0, 31.1), "FT", "#1f8a5c"),
    Trail("pnt", "Pacific Northwest Trail", r"^Pacific Northwest", (-124.9, 47.6, -104.0, 49.4), "PNT", "#1f6f8a"),
    Trail("adt", "American Discovery Trail", r"American Discovery Trail|^ADT[ -]", (-123.5, 36.5, -74.9, 42.6),
          "ADT", "#9c3f7a"),
    Trail("iat", "Ice Age Trail", r"^Ice Age", (-92.9, 42.4, -87.0, 45.9), "IAT", "#7a4fa0"),
    Trail("pht", "Potomac Heritage Trail", r"^Potomac Heritage", (-80.5, 38.0, -76.5, 41.0), "PHT", "#8a6d1f"),
    Trail("jmt", "John Muir Trail", r"^John Muir Trail", (-119.7, 36.4, -118.1, 38.0), "JMT", "#2f6f8a"),
    Trail("lt", "Long Trail", r"^Long Trail", (-73.5, 42.6, -72.3, 45.2), "LT", "#2f7a3f"),
    Trail("sht", "Superior Hiking Trail", r"^Superior Hiking Trail", (-92.5, 46.5, -89.4, 48.1), "SHT", "#1f6f6a"),
    Trail("net", "New England Trail", r"^New England( National Scenic)? Trail", (-73.1, 41.0, -72.1, 42.9),
          "NET", "#5c7a2f"),
    # Ozark Trail (MO) and Ozark Highlands Trail (AR) are different trails:
    # the regexes are precise so they don't merge into one disconnected blob.
    Trail("ot", "Ozark Trail", r"^Ozark Trail", (-92.0, 36.5, -90.0, 38.7), "OT"),
    Trail("oht", "Ozark Highlands Trail", r"^Ozark Highlands Trail", (-94.3, 35.3, -92.2, 36.4), "OHT"),
    Trail("bmt", "Benton MacKaye Trail", r"^Benton MacKaye Trail", (-84.8, 34.5, -83.0, 36.1), "BMT"),
    Trail("mst", "Mountains-to-Sea Trail", r"^Mountains[- ]to[- ]Sea Trail", (-84.0, 34.2, -75.3, 36.6), "MST"),
    Trail("stt", "Sheltowee Trace", r"^Sheltowee Trace", (-84.8, 36.5, -83.0, 38.6), "STT"),
    Trail("trt", "Tahoe Rim Trail", r"^Tahoe Rim Trail", (-120.4, 38.6, -119.7, 39.5), "TRT"),
    Trail("oct", "Oregon Coast Trail", r"^Oregon Coast Trail", (-124.7, 41.8, -123.6, 46.4), "OCT"),
    Trail("hst", "High Sierra Trail", r"^High Sierra Trail", (-118.9, 36.4, -118.2, 36.7), "HST"),
    Trail("sct", "Sunshine Coast Trail", r"Sunshine Coast Trail", (-125.0, 49.5, -124.0, 50.2), "SCT", "#5499c7"),
    Trail("wct", "West Coast Trail", r"West Coast Trail", (-125.7, 48.4, -124.3, 49.0), "WCT", "#1a5276"),
    Trail("ccr", "Camino de Costa Rica", r"Camino de Costa Rica|Camino Costa Rica", (-86.0, 8.0, -82.5, 11.2),
          "CCR", "#1f8a5c"),
    # Trails added in December 2026, each checked to be mapped in OSM under
    # the name its regex takes. Names that repeat elsewhere (Foothills,
    # Long Path, Highline) are told apart by box (route_registry.trail_for).
    Trail("pinhoti", "Pinhoti Trail", r"^Pinhoti Trail", (-86.5, 32.5, -84.2, 35.0), "PHT", "#2e7d32"),
    Trail("foothills", "Foothills Trail", r"^Foothills Trail", (-83.5, 34.7, -82.5, 35.3), "FHT", "#d68910"),
    Trail("bartram", "Bartram Trail", r"^Bartram Trail", (-83.9, 34.6, -83.0, 35.5), "BAR", "#7d6608"),
    Trail("allegheny", "Allegheny Trail", r"^Allegheny Trail", (-81.0, 37.3, -79.3, 39.8), "ALT", "#1e6b30"),
    Trail("idaho-centennial", "Idaho Centennial Trail", r"^Idaho Centenn?ial", (-117.3, 42.0, -114.0, 49.0),
          "ICT", "#2874a6"),
    Trail("get", "Grand Enchantment Trail", r"^Grand Enchantment", (-112.2, 32.0, -106.1, 35.4), "GET", "#a04000"),
    Trail("lonestar", "Lone Star Hiking Trail", r"^Lone Star Hiking", (-96.0, 30.0, -94.8, 30.9), "LSHT", "#558b2f"),
    Trail("ouachita", "Ouachita Trail", r"^Ouachita (National Recreation )?Trail", (-95.0, 34.4, -92.3, 35.0),
          "OUT", "#6e2c00"),
    Trail("wonderland", "Wonderland Trail", r"^Wonderland Trail", (-122.1, 46.6, -121.5, 47.1), "WT", "#5d6d7e"),
    Trail("uinta-highline", "Uinta Highline Trail", r"^Uinta Highline", (-111.0, 40.5, -109.3, 41.0), "UHT",
          "#7b241c"),
    Trail("natchez", "Natchez Trace Trail", r"^Natchez Trace (National Scenic )?Trail", (-91.5, 31.4, -86.7, 36.2),
          "NTT", "#6c3483"),
    Trail("buckeye", "Buckeye Trail", r"^Buckeye Trail", (-84.9, 38.4, -80.5, 42.0), "BT", "#1f618d"),
    Trail("flt", "Finger Lakes Trail", r"^Finger Lakes Trail", (-79.8, 41.8, -74.3, 43.0), "FLT", "#1a5276"),
    Trail("npt", "Northville-Placid Trail", r"^Northville.Placid", (-74.8, 43.1, -73.8, 44.4), "NPT", "#145a32"),
    Trail("cohos", "Cohos Trail", r"^Cohos Trail", (-71.6, 44.0, -71.0, 45.4), "COH", "#6e3b1e"),
    Trail("brt", "Border Route Trail", r"^Border Route Trail", (-91.0, 47.8, -89.8, 48.3), "BRT", "#2e86c1"),
    Trail("kek", "Kekekabic Trail", r"^Kekekabic", (-91.9, 47.9, -90.8, 48.1), "KEK", "#117864"),
    Trail("lhht", "Laurel Highlands Hiking Trail", r"^Laurel Highlands", (-79.6, 39.7, -78.8, 40.6), "LHT",
          "#196f3d"),
    Trail("tuscarora", "Tuscarora Trail", r"^Tuscarora Trail", (-78.8, 38.6, -76.9, 40.5), "TUS", "#1f618d"),
    Trail("longpath", "Long Path", r"^Long Path", (-74.6, 40.7, -73.8, 42.8), "LP", "#1e7a5a"),
    Trail("ridge", "Bay Area Ridge Trail", r"^Bay Area Ridge", (-123.0, 36.9, -121.4, 38.8), "BART", "#1b4f72"),
    Trail("knob", "Knobstone Trail", r"^Knobstone", (-86.3, 38.3, -85.7, 38.9), "KT", "#6e2c00"),
    Trail("massanutten", "Massanutten Trail", r"^Massanutten Trail", (-78.8, 38.5, -78.2, 39.1), "MT", "#4a235a"),
    Trail("lost-coast", "Lost Coast Trail", r"^Lost Coast", (-124.5, 39.7, -123.7, 40.5), "LCT", "#2e4053"),
    Trail("tct", "Trans-Catalina Trail", r"^Trans.Catalina", (-118.65, 33.28, -118.3, 33.5), "TCT", "#2471a3"),
    Trail("odt", "Oregon Desert Trail", r"^Oregon Desert Trail", (-121.5, 41.9, -116.9, 44.5), "ODT", "#b9770e"),
    Trail("bruce", "Bruce Trail", r"^Bruce Trail", (-81.8, 42.8, -78.9, 45.4), "BRU", "#1e6b3a"),
    Trail("rideau", "Rideau Trail", r"^Rideau Trail", (-76.8, 44.1, -75.6, 45.5), "RT", "#e2552b"),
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
    Trail("ganaraska", "Ganaraska Trail", r"^Ganaraska", (-80.5, 43.8, -78.1, 45.2), "GAN"),
    # Regional trails that a sweep of the US for long routes used to add on
    # its own, folded in when the sweep was dropped (December 2026): named
    # hiking trails of 100 km or more as OSM maps them, or famous ones still
    # being mapped (California Coastal, Palmetto). Left out: stages and
    # connectors of other trails, the Trans Canada Trail's fragments, a race
    # course and a horse trail. Generic names are held to their box.
    Trail("avon", "Avon Trail", r"^Avon Trail", (-81.4, 43.0, -80.3, 43.8), "AVT"),
    Trail("backbone", "Backbone Trail", r"^Backbone Trail", (-119.2, 33.9, -118.4, 34.3), "BBT"),
    Trail("baker", "Baker Trail", r"^Baker Trail", (-79.9, 40.5, -79.0, 41.6), "BKT"),
    Trail("bay-circuit", "Bay Circuit Trail", r"^Bay Circuit", (-71.7, 41.8, -70.5, 43.0), "BCT"),
    Trail("big-seki", "Big SEKI Loop", r"^Big SEKI", (-118.9, 36.3, -118.2, 37.2), "SEKI"),
    Trail("bigfoot", "Bigfoot Trail", r"^Bigfoot Trail", (-124.4, 39.8, -122.6, 42.2), "BFT"),
    Trail("black-canyon", "Black Canyon Trail", r"^Black Canyon (National Recreation )?Trail",
          (-112.4, 33.6, -111.9, 34.7), "BLK"),
    Trail("boundary-pasayten", "Boundary Trail", r"^Boundary Trail", (-121.0, 48.7, -119.7, 49.1), "BT"),
    Trail("cct", "California Coastal Trail", r"^California Coastal Trail", (-124.5, 32.5, -117.1, 42.1), "CCT"),
    Trail("cmt", "California Mission Trail", r"^California Mission Trail", (-122.8, 32.5, -117.0, 38.4), "CMT"),
    Trail("centennial-sd", "Centennial Trail", r"^Centennial Trail", (-103.8, 43.4, -103.2, 44.7), "CNT"),
    Trail("coast-to-crest", "Coast to Crest Trail", r"^Coast to Crest", (-117.5, 32.8, -116.4, 33.3), "C2C"),
    Trail("cfrt", "Colorado Front Range Trail", r"^Colorado Front Range Trail", (-105.5, 37.0, -104.3, 41.0),
          "CFRT"),
    Trail("condor", "Condor Trail", r"^Condor Trail", (-122.0, 34.3, -118.8, 36.5), "CDR"),
    Trail("conestoga", "Conestoga Trail", r"^Conestoga Trail", (-76.6, 39.6, -76.0, 40.4), "CNS"),
    Trail("cumberland", "Cumberland Trail", r"^Cumberland Trail", (-85.7, 34.9, -83.4, 36.8), "CUT"),
    Trail("dl", "D&L Trail", r"^D&L Trail|^Delaware (&|and) Lehigh Trail", (-75.8, 39.9, -74.6, 41.3), "D&L"),
    Trail("denver-orbital", "Denver Orbital Trail", r"^Denver Orbital", (-105.5, 39.3, -104.5, 40.2), "DOT"),
    Trail("donut-hole", "Donut Hole Trail", r"^Donut Hole", (-78.3, 41.0, -77.3, 41.7), "DHT"),
    Trail("camino-real", "El Camino Real de Tierra Adentro", r"^El Camino Real de Tierra Adentro",
          (-107.5, 31.7, -105.6, 36.3), "ECR"),
    Trail("flint-hills", "Flint Hills Trail", r"^Flint Hills (Nature )?Trail", (-97.2, 38.4, -95.0, 39.2), "FLH"),
    Trail("fremont-nrt", "Fremont National Recreation Trail", r"^Fremont (NRT|National Recreation Trail)",
          (-121.6, 42.1, -119.9, 43.3), "FNT"),
    Trail("grand-valley", "Grand Valley Trail", r"^Grand Valley Trail", (-80.7, 42.9, -79.8, 44.1), "GVT"),
    Trail("gap", "Great Allegheny Passage", r"^Great Allegheny Passage", (-80.2, 39.5, -78.6, 40.6), "GAP"),
    Trail("great-eastern", "Great Eastern Trail", r"^Great Eastern Trail", (-88.5, 30.5, -74.5, 42.5), "GRE"),
    Trail("great-western", "Great Western Trail", r"^Great Western Trail", (-114.5, 31.3, -108.5, 49.0), "GWT"),
    Trail("hoosier-heritage", "Hoosier Heritage Trail", r"^Hoosier Heritage", (-86.8, 38.2, -85.6, 39.5), "HHT"),
    Trail("horse-shoe", "Horse-Shoe Trail", r"^Horse.?Shoe Trail", (-77.0, 39.9, -75.3, 40.6), "HSH"),
    Trail("kelsey", "Kelsey Trail", r"^Kelsey (National Recreation )?Trail", (-123.9, 41.4, -122.9, 41.9), "KT"),
    Trail("maah-daah-hey", "Maah Daah Hey Trail", r"^Maah Daah Hey", (-103.9, 46.4, -103.0, 47.8), "MDH"),
    Trail("maricopa", "Maricopa Trail", r"^Maricopa Trail", (-112.9, 33.0, -111.4, 34.1), "MCT"),
    Trail("mason-dixon", "Mason-Dixon Trail", r"^Mason.Dixon Trail", (-77.4, 39.4, -75.4, 40.3), "MDT"),
    Trail("mm", "Metacomet-Monadnock Trail", r"^Metacomet.{0,3}Monadnock", (-72.9, 41.9, -71.9, 43.0), "M-M"),
    # Two trails: Pennsylvania's Mid State Trail and Massachusetts' Midstate.
    Trail("mid-state-pa", "Mid State Trail", r"^Mid.State Trail", (-78.8, 39.5, -76.9, 42.2), "MID"),
    Trail("midstate-ma", "Midstate Trail", r"^Midstate Trail", (-72.2, 41.8, -71.6, 42.9), "MS"),
    Trail("nicolet", "Nicolet State Trail", r"^Nicolet State Trail", (-88.9, 44.7, -88.1, 46.2), "NIC"),
    Trail("north-south-ri", "North South Trail", r"^North.South Trail", (-72.0, 41.2, -71.5, 42.2), "NST"),
    Trail("netx", "Northeast Texas Trail", r"^Northeast Texas Trail", (-96.6, 33.0, -94.2, 33.8), "NETT"),
    Trail("oak-ridges", "Oak Ridges Trail", r"^Oak Ridges Trail", (-80.1, 43.8, -77.7, 44.3), "ORT"),
    Trail("ocean-to-lake", "Ocean to Lake Trail", r"^Ocean to Lake", (-80.8, 26.7, -80.0, 27.2), "OTL"),
    Trail("old-spanish", "Old Spanish Trail", r"^Old Spanish (National Historic )?Trail",
          (-118.5, 34.0, -105.7, 38.9), "OST"),
    Trail("olympic-discovery", "Olympic Discovery Trail", r"^Olympic Discovery", (-124.9, 47.7, -122.6, 48.3),
          "OLY"),
    Trail("palmetto", "Palmetto Trail", r"^Palmetto Trail", (-83.4, 32.0, -78.5, 35.3), "PAL"),
    Trail("paumanok", "Paumanok Path", r"^Paumanok Path", (-73.2, 40.7, -71.7, 41.2), "PP"),
    Trail("pine-mountain-ky", "Pine Mountain Trail", r"^Pine Mountain Trail", (-83.6, 36.6, -82.1, 37.5), "PMT"),
    Trail("quehanna", "Quehanna Trail", r"^Quehanna Trail", (-78.7, 41.0, -77.9, 41.4), "QT"),
    Trail("rainbow-co", "Rainbow Trail", r"^Rainbow Trail", (-106.4, 37.9, -105.4, 38.7), "RBT"),
    Trail("schuylkill", "Schuylkill River Trail", r"^Schuylkill River Trail", (-76.4, 39.8, -75.0, 40.9), "SRT"),
    Trail("sentier-national", "Sentier national", r"^Sentier national", (-75.5, 45.8, -69.5, 48.3), "SN"),
    Trail("nepisiguit", "Nepisiguit Mi'gmaq Trail", r"Nepisiguit Mi.gmaq", (-67.0, 47.2, -65.4, 47.8), "NMT"),
    Trail("shawangunk", "Shawangunk Ridge Trail", r"^Shawangunk Ridge Trail", (-74.9, 41.2, -73.9, 42.0), "SHR"),
    Trail("sky-islands", "Sky Islands Traverse", r"^Sky Islands Traverse", (-111.2, 31.2, -108.9, 33.2), "SIT"),
    Trail("skyline-nm", "Skyline Trail", r"^Skyline Trail", (-106.0, 35.4, -105.3, 36.2), "SKY"),
    Trail("standing-stone", "Standing Stone Trail", r"^Standing Stone Trail", (-78.2, 39.8, -77.5, 40.9), "SST"),
    Trail("thames-valley", "Thames Valley Trail", r"^Thames Valley Trail", (-81.7, 42.6, -80.9, 43.5), "TVT"),
    Trail("solomons", "Theodore Solomons Trail", r"^Theodore Solomons", (-119.8, 36.1, -118.0, 38.0), "SOL"),
    Trail("tonto", "Tonto Trail", r"^Tonto Trail", (-112.7, 35.9, -111.7, 36.4), "TON"),
    Trail("vit", "Vancouver Island Trail", r"^Vancouver Island Trail", (-128.7, 48.2, -123.1, 51.1), "VIT"),
    Trail("william-o-douglas", "William O. Douglas Trail", r"^William O.? Douglas", (-121.8, 46.4, -120.3, 47.1),
          "WOD"),
    Trail("wyoming-range", "Wyoming Range Trail", r"^Wyoming Range (National Recreation )?Trail",
          (-110.9, 42.3, -110.3, 43.5), "WRT"),
)
