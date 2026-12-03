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
   estimate between its neighbours (`addresses.py`).
3. **A street corner** ("Maple and Cedar") → where the two meet (`streets.py`).
4. **"… near <place>"** → the place moves the anchor; the rest goes on.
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

## Speed

| What | How it stays fast |
|---|---|
| Name | Full-text GIN index only; corrections from the word list, not the names |
| Category | `idx_poi_search_kind_lower`, `idx_poi_search_kind_detail_lower` (expression indexes, in `app.main`) |
| Town of each result | `idx_poi_search_towns`, a GiST index of the towns alone |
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
