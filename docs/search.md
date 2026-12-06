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
2. **An address** ("123 Maple St, Fairview") → the mapped house, else an
   estimate between its neighbours, else the street itself (`addresses.py`).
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

The street words must match exactly first. When they find no house, the last
word is read as a street name still being typed ("123 map" → Maple), and a
word no street has as a slip for one a street does ("mpale" → Maple), both
from the street words in `search_words`. Trailing words without a comma are
taken as the town only when they are the town of the houses found ("123
Maple St Ashby"); otherwise "123 North Ma" would be North in a town called
Ma. Several rows with one number, street
and town within 150 m are one address: blocks of flats are mapped as a point
per entrance.

A directional matches either spelling: "1234 N Juniper St" finds North
Juniper Street, which is how the map almost always spells it. The stored
words keep the map's spelling and the query's directional stands for both
(`streets.word_options`), so no index has to be rebuilt; the phone, which
works out its words as it loads, writes both sides one way. North and South
never meet. When nothing is found, a directional the map left off is
dropped, but only for a street of exactly the other words: "N Park Blvd"
may be Park Boulevard, never South Park Boulevard or Old Park Road. A
directional alone is not a street.

An estimate is held to what the query said: not on the street of that name
in another named town, and not on a street of another type (Park Lane for
Park Blvd). A mapped house with that number is shown either way, because
the town in a postal address and the one on the map differ, and people
misremember a street's type.

Only houses someone mapped in OpenStreetMap can be found or estimated
from, and in much of the US most houses are not mapped. When no house on
the street can be placed — the number is past every one mapped, or the
street has none — the answer is the street itself: where it runs nearest
the map, or nearest the town named, from the houses on it and the corners
it makes. It is labelled as the street, with the number not found on it
("Maple Street", and under it "Street · 9000 not found"), so nobody takes
the point for the house. Only a street of exactly the words asked for is offered, so an
address-shaped name ("5 Points") is not taken for the street that merely
contains them (Five Points Road), and the ordinary search answers it.
The same street is offered once per stretch (2 km apart), so Main Street
in two towns is two answers and a long street is one. A town named after
a comma that the gazetteer knows keeps the street to that town's reach,
doubled, because a postal town's addresses run on past the place itself.
The phone answers the same offline from the houses and corners it
downloaded (`OfflineAddresses.street`), but carries no towns, so it goes
by nearness alone.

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
