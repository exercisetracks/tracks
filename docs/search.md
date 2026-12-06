<!--
SPDX-FileCopyrightText: 2026 Hawk Fugagli
SPDX-License-Identifier: AGPL-3.0-or-later
-->
# Search

How the search box answers, what each step costs, and how to measure a
change to it. The goal is a map app's search: what people type is rarely the
name exactly, and the place should still be first. Everything is answered
from the downloaded areas; no query leaves the server.

## The order of questions

`GET /maps/poi/search` (`backend/app/routes/poi/endpoints.py`) tries each
shape of question in turn, cheapest and most specific first, and falls
through when one finds nothing:

1. **Coordinates** → a pin.
2. **An address** ("123 Maple St, Fairview") → the mapped house, else a
   point placed between its neighbours or along its block, else the street
   itself (`addresses.py`).
3. **A street corner** ("Maple and Cedar") → where the two meet (`streets.py`).
4. **"… in <place>"**, "… near <place>" → the rest is searched there, and
   only there (`places.py`, below).
5. **A category** ("cafe", "gas station") → the nearest of those kinds
   (`categories.py`), or all in view for the map's pins.
6. **A name** → `name_search.py`.

Each answer names the town it is in (`context.py`): "Cafe · Fairview, ZZ"
under the name. Without it, a list of namesakes is identical lines.

## Names

Three steps (the module docstring has the reasons):

1. **Correct each word** against `search_words`, the words of every place
   and street name (about 170 thousand, rebuilt by `services/search_words.py`
   when `poi_search` or the street tables change). A word in few names is
   probably misspelt: the commoner words one letter from it (two, for long
   words) stand in. The last word may be half typed, so it is looked up and
   corrected as the start of a word. Words that are spelt right cost one
   lookup; only a suspect word costs the hundreds of probes a correction takes.
2. **Search the names' full-text index** for every word as typed, corrected,
   abbreviated ("mt" → mount) or accented ("pinon" → piñon).
3. **Rank the candidates in Python**, word by word: as typed beats corrected,
   whole beats begun, the name exactly beats a longer one. Importance (the
   zoom a place first shows at) and nearness to the view weigh in after.

When nothing has every word and the query has three or more, it is tried
needing all but one.

What it replaced: a trigram comparison of the whole query against every
name. It took a third of a second, and still missed a typo in a name of two
words or more, because one wrong letter moved the whole name's similarity
less than an unrelated name sharing the other word did.

## Addresses

The street words must match exactly first. When they place no number, the
last word is read as a street name still being typed ("123 map" → Maple),
and a word no street has as a slip for one a street does ("mpale" →
Maple), both from the street words in `search_words`. Trailing words
without a comma are taken as the town only when they are the town of the
houses found ("123 Maple St Ashby"); otherwise "123 North Ma" would be
North in a town called Ma. Several rows with one number, street and town
within 150 m are one address: blocks of flats are mapped as a point per
entrance.

A directional matches either spelling: "1234 N Juniper St" finds North
Juniper Street, which is how the map almost always spells it. The stored
words keep the map's spelling and the query's directional stands for both
(`streets.word_options`), so no index has to be rebuilt; the phone writes
both sides one way, as it loads its houses and corners and as it stores its
blocks, whose words it works out again when the tables below change. North and South
never meet. When nothing is found, a directional the map left off is
dropped, but only for a street of exactly the other words: "N Park Blvd"
may be Park Boulevard, never South Park Boulevard or Old Park Road. A
directional alone is not a street.

The Census Bureau writes words as the Postal Service abbreviates them
("Juniper Holw", "Co Rd 30", "Mt Vernon Ave"), and each is matched in
either spelling, as a directional is. The street types, directionals and
abbreviations are tables in `spec/street_words.yaml`, generated for the
server and for the phone, so that both read a name the same way.

### Where a number is placed

Each reading of the query is answered from three sources at once:

- **A mapped house**: OpenStreetMap's, where it stands.
- **Between its neighbours**: the mapped houses either side of the number
  on that street, with the point placed between them by number.
- **Along its block**: the Census Bureau's address ranges (TIGER/Line
  ADDRFEAT) give every block of every US street its first and last number
  on either side. The number is placed along the block whose range holds
  it, as far along as it is into the range, on the side its parity says.
  This fills the gap OpenStreetMap leaves in the US, where most houses
  have no number mapped. A US area fetches the files of the counties it
  touches, and only those, when it is built (`services/tiger.py`); one
  installed before this got them once through the area indexes' backfill.
  Nothing refreshes them but rebuilding the area. A range is what the
  numbering allows, not a house that exists, so the point is an estimate,
  shown as one: "≈ 150 Juniper Ln".

One answer is kept per stretch of a street, the best in this order: the
mapped house, an estimate between its neighbours, the block. The
neighbours come before the block however far apart they are, up to the
3 km an estimate allows, because they landed nearer the house when it was
measured ([Placing a number](#placing-a-number)): they stand on the
street as built, and a range is the numbers a block could have. A stretch
is one street within 2 km, however its name is spelt ("Alder Ct" is Alder
Court), in one town when both answers name theirs. Mapped houses are never merged this way (only entrances within
150 m are, above): two houses of one number on a long street are two
places to choose between. Of the answers kept, those in the town or
postcode named come first, then the nearest the map, so a number placed
near the map comes before a house mapped in another state.

Each is held to what the query said: not on the street of that name in
another named town, and not on a street of another type (Park Lane for
Park Blvd). A block is held to a postcode named, too, by the ZIP code of
its side. A mapped house with that number is shown either way, because
the town in a postal address and the one on the map differ, and people
misremember a street's type.

When nothing places the number (it is past every house mapped and every
block's range, or the street has none), the answer is the street itself:
where it runs nearest the map, or nearest the town named, from its houses,
its blocks and the corners it makes. It is labelled as the street, with
the number not found on it ("Maple Street", and under it "Street · 9000
not found"), so nobody takes the point for the house. Only a street of
exactly the words asked for is offered, so an address-shaped name ("5
Points") is not taken for the street that merely contains them (Five
Points Road), and the ordinary search answers it. The same street is
offered once per stretch, so Main Street in two towns is two answers and
a long street is one. A town named after a comma that the gazetteer knows
keeps the street to that town's reach, doubled, because a postal town's
addresses run on past the place itself.

The phone answers the same offline (`OfflineAddresses`), from the search
packs that come down with each area it saves: one read-only SQLite file
per map cell, built by the server (`services/search_packs.py`), holding
the cell's places, corners, houses and blocks, with each street's words
already worked out. The phone builds nothing; it reads the packs side by
side and works out only the words of what was typed (`OfflineSearch`).
The phone carries no towns or postcodes, so it offers a street by nearness
alone, and does not hold a block to the town or postcode named.

## Somewhere else: "cafes in LA"

The words after "in", "near" or "at" are read as a town or a state, from the
gazetteer's towns: GNIS's (every US town, with its state) and Natural
Earth's cities (no state, but ranked by size). In order:

1. A nickname, the whole of the place: "la", "nyc", "sf", "dc", "philly"…
   Read before state codes, so "LA" is Los Angeles; Louisiana is
   "louisiana", or a town and then "LA".
2. A trailing state, as a code or a name, with or without a comma and
   "USA": "Los Angeles, CA", "portland maine". A state alone is the extent
   of its towns.
3. The town's name exactly; "st"/"saint", "mt"/"mount", "ft"/"fort" alike.
   Of namesakes, the one near the view (within 100 km, or the view) is
   meant; otherwise the biggest: "portland" from far away is the city.
4. The town misspelt or half typed, then any place by name ("near mt hood").

A town reaches as far as it is big, from its Natural Earth entry: 40 km for
the largest cities, 10 km for a town with none. Results are ranked near the
place and kept to it, so a town without cafes answers none, and the
response's `place` says where was searched. A query that only names a
place with "in" in it ("Hole in the Wall") is that place. Without the "in",
"cafes fairview" is read the same way when the last words are a town
named exactly and no place's name says the query word for word ("Cafe
Ashby" is still Cafe Ashby).

The phone and the web send the view on screen as `bbox`; the car, with only
a GPS fix, a box a degree wide around it.

## Speed

| What | How it stays fast |
|---|---|
| Name | Full-text GIN index only; corrections from the word list, not the names |
| Category | `idx_poi_search_kind_lower`, `idx_poi_search_kind_detail_lower` (expression indexes, in `app.main`) |
| Town of each result | `idx_poi_search_towns`, a GiST index of the towns alone |
| A town by name, a state's towns | `idx_poi_search_town_key`, `idx_poi_search_town_state` (partial, towns only) |
| Word list | Rebuilt whole in about 7 s, in the map build loop, only when its sources were written |

## Measuring a change

A benchmark samples places and houses inside the installed areas and
searches for them the way people type: the name, lower case, the first 60%,
one slip (a letter dropped or two swapped), and addresses whole, with a town,
without the street type, half typed. The view is placed 5–30 km away. It
prints only aggregates, never a name.

Sampling has to be seeded, or two runs compare different places:
`SELECT setseed(…)` with `synchronize_seqscans` off and no parallel workers.
To compare against the previous code, load its module from a file outside the
source tree and run both on the same sample.

On one install (60 of each, the same sample before and after, December 2026):

| Case | Top-1 before | Top-1 after | Median before | Median after |
|---|---|---|---|---|
| Name | 85% | 85% | 337 ms | 14 ms |
| Name, first 60% | 47% | 47% | 334 ms | 17 ms |
| Name, one slip | 16% | 82% | 305 ms | 27 ms |
| Address with town | 98% | 100% | 386 ms | 12 ms |
| Address, street half typed | 72% | 93% | 5 ms | 8 ms |
| Category | 91% | 91% | 208 ms | 10 ms |

The first 60% of a name is often a whole name itself (a lake called what a
lake trail begins with), so its top-1 is bounded by the question, not the
search; top-5 is the fairer number there (70% → 72%).

Placing numbers along blocks, merged with the houses and estimates
(December 2026; 200 mapped houses, the view 5–30 km away): top-1 for the
whole address 98% → 96%, without the street type 99% → 94%, half typed
96% → 91%, and unchanged with a town or in lower case. Top-5 is unchanged,
and the medians went from 1–3 ms to 3–6 ms. The houses no longer first are
behind a house or an estimate with that number nearer the map, mostly on
another street of that name ("123 Maple" is Maple Avenue as well as Maple
Street). The benchmark counts the mapped house as the one meant wherever
the map is; nearer first is the choice this makes.

### Placing a number

Mapped houses are the truth to measure an estimate against: each house in
the sample is placed again as if nobody had mapped it, between its
neighbours (its own number left out) and along the nearest block of its
street whose range holds the number, which flatters the block. On one
install (3,000 houses, December 2026), metres from the house, medians:

| Neighbours apart | Houses | Between neighbours | Along the block | Block nearer |
|---|---|---|---|---|
| up to 100 m | 1,290 | 8 | 42 | 9% |
| 100–250 m | 285 | 33 | 64 | 19% |
| 250–500 m | 103 | 63 | 88 | 23% |
| 500 m–1 km | 66 | 55 | 69 | 29% |
| 1–3 km | 33 | 55 | 73 | 36% |
| one neighbour, within 10 numbers | 108 | 43 | 41 | 49% |

Along its block alone, a number lands a median 48 m from the house, nine
in ten within 141 m. In the United States, the block of three in four
mapped houses holds their number. Of the rest, a quarter are past every
range of their street, and most are on a street the Census Bureau names
otherwise: a directional left off, which the last reading finds, or other
words.
