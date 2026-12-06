# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The Census Bureau's address ranges for the counties a map area touches.

TIGER/Line's address-range files (ADDRFEAT) give, for each block of each
street in the United States, the house numbers along either side of it:
"801 to 827 on the left, 800 to 826 on the right". The Census Bureau keeps
them from the address lists it counts the country by. They fill the gap
OpenStreetMap leaves in the US, where most houses have no number mapped.
Without them, a number with no mapped house near it can only be found as
its street (app.routes.poi.addresses). A range says where a block's numbers
run, not where each house stands, so a number placed from one is an
estimate along the block (app.services.address_ranges).

Fetched only while a map area is built, never otherwise:
- only for an area in the United States, recognised from a few coarse boxes
  before anything is asked of census.gov. A server whose areas are all
  elsewhere never contacts it; one just over the border (southern Canada,
  northern Mexico, the Bahamas) may read the county list once and find no
  county it touches.
- only the counties the area touches, one file each from www2.census.gov:
  about half a megabyte for a typical county, 24 MB for the largest, 180 MB
  for all of Texas.
An area installed before this existed gets its ranges once, through the area
indexes' backfill (map_builds.AREA_INDEXES). Nothing refreshes on a schedule:
an area rebuilt later fetches the year current then.

Which counties an area touches comes from the Census Bureau's cartographic
county outlines (GENZ, cb_<year>_us_county_500k, 12 MB). They are read once
a year and kept only as each county's box (counties.json, about 200 KB).
Both are taken from the same year, the newest that has both, because county
codes do change: Connecticut's eight counties became nine planning regions
in 2022, and a code from one year asked of another finds nothing. The
outlines come out after the ranges, so this trails the newest ranges by up
to a year. Ranges change little in a year.

A county's file is kept only until its area's ranges are stored, so a build
that fails part way resumes without fetching it again. Then it is deleted:
the ranges live in the database, and a county's file for a given year never
changes. Another area over the same county fetches it again.

Every request goes to census.gov over HTTPS. A redirect is followed only
within census.gov, and only over HTTPS, so nothing else is ever fetched.
Codes read from the county list are checked to be five digits before they
go into a URL. What census.gov learns is which counties a server holds maps
of, as Geofabrik learns its regions from the extracts it serves; nothing
about any account goes with the request.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.config import settings
from app.services import shapefile
from app.services.download_cancel import DownloadCancelled
from app.services.map_hosts import CENSUS_HOST

log = logging.getLogger(__name__)

_ROOT = f"https://{CENSUS_HOST}/geo/tiger"
USER_AGENT = "Tracks/1.0 (self-hosted fitness app; address search)"

# Every part of the United States TIGER/Line covers, as coarse boxes (west,
# south, east, north) with room to spare: the lower 48, Alaska either side of
# the antimeridian, Hawaii with its northwestern islands, Puerto Rico and the
# Virgin Islands, Guam and the Northern Marianas, and American Samoa. These
# are only a first cut, to keep the rest of the world from asking census.gov
# anything. An area inside one still fetches only the counties whose own
# boxes it touches.
_US_BOXES = (
    (-125.0, 24.3, -66.8, 49.5),
    (-180.0, 51.0, -129.9, 71.6),
    (172.3, 51.0, 180.0, 53.1),
    (-178.5, 18.8, -154.7, 28.5),
    (-68.0, 17.6, -64.5, 18.6),
    (144.5, 13.2, 146.1, 20.6),
    (-171.1, -14.6, -168.1, -11.0),
)

# How far past its outline's box a county counts as touched, in degrees
# (about a kilometre). The outlines are generalised for drawing (1:500,000),
# which moves an edge by tens of metres.
_PAD = 0.01

# How long a year found is trusted before census.gov is asked again. A new
# year appears once a year, and asking costs a request or two a year tried.
_VINTAGE_MAX_AGE_S = 30 * 86400
# How many years back to look. Published years stay published, so the newest
# pair is always among the last few.
_VINTAGE_YEARS = 4

_GEOID = re.compile(r"\d{5}")
_TIMEOUT = httpx.Timeout(60.0, connect=15.0)
_TRIES = 3
# The largest county's file is 24 MB and the outlines 12 MB; a response past
# this is not one of them.
_MAX_BYTES = 256 << 20


class Refused(RuntimeError):
    """An answer this does not take: a redirect off census.gov, or a file
    larger than any it could be. Not tried again."""


def touches_the_us(bbox) -> bool:
    """Whether the box (west, south, east, north) reaches any part of the
    United States TIGER/Line covers. Coarse: see _US_BOXES."""
    w, s, e, n = bbox
    return any(bw <= e and be >= w and bs <= n and bn >= s for bw, bs, be, bn in _US_BOXES)


def _folder() -> Path:
    return Path(settings.map_data_dir) / "tiger"


def _outlines_url(year: int) -> str:
    return f"{_ROOT}/GENZ{year}/shp/cb_{year}_us_county_500k.zip"


def _ranges_index_url(year: int) -> str:
    return f"{_ROOT}/TIGER{year}/ADDRFEAT/"


def _ranges_url(year: int, geoid: str) -> str:
    return f"{_ROOT}/TIGER{year}/ADDRFEAT/tl_{year}_{geoid}_addrfeat.zip"


def _on_site(request: httpx.Request) -> None:
    url = request.url
    if url.scheme != "https" or not (url.host == "census.gov" or url.host.endswith(".census.gov")):
        raise Refused(f"census.gov redirected to {url.scheme}://{url.host}; not followed")


def _client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    # The hook sees every request, redirects included, before it is sent.
    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=_TIMEOUT,
                        follow_redirects=True, max_redirects=5,
                        event_hooks={"request": [_on_site]}, transport=transport)


def _exists(url: str) -> bool | None:
    """Whether census.gov has `url`; None when it could not be asked."""
    try:
        with _client() as client:
            status = client.head(url).status_code
    except Exception as exc:
        log.warning("TIGER: asking for %s failed: %s", url, exc)
        return None
    if status == 200:
        return True
    if status == 404:
        return False
    log.warning("TIGER: census.gov answered %s for %s", status, url)
    return None


def _download(url: str, dest: Path, cancel=None) -> bool:
    """Fetch `url` to `dest`. False when census.gov has no such file; raises
    when it could not be fetched."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last = None
    for attempt in range(_TRIES):
        try:
            with _client() as client, client.stream("GET", url) as r:
                if r.status_code == 404:
                    return False
                r.raise_for_status()
                size = 0
                with open(part, "wb") as fh:
                    for chunk in r.iter_bytes(1 << 20):
                        if cancel is not None and cancel.cancelled():
                            raise DownloadCancelled()
                        size += len(chunk)
                        if size > _MAX_BYTES:
                            raise Refused(f"{url} is larger than any file it could be")
                        fh.write(chunk)
            part.replace(dest)
            return True
        except (DownloadCancelled, Refused):
            part.unlink(missing_ok=True)
            raise
        except Exception as exc:
            last = exc
            log.warning("TIGER: fetching %s failed (try %d): %s", url, attempt + 1, exc)
    part.unlink(missing_ok=True)
    raise RuntimeError(f"could not fetch {url}: {last}")


def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(value))
    os.replace(tmp, path)


def vintage() -> int | None:
    """The year whose county outlines and address ranges are used: the newest
    census.gov has both of. None when it could not be asked and no year was
    found before."""
    path = _folder() / "vintage.json"
    cached = _read_json(path)
    known = cached.get("year") if isinstance(cached, dict) and isinstance(cached.get("year"), int) else None
    now = time.time()
    if known is not None and 0 <= now - cached.get("checked", 0) < _VINTAGE_MAX_AGE_S:
        return known
    newest = datetime.now(timezone.utc).year
    for year in range(newest, newest - _VINTAGE_YEARS, -1):
        found = (_exists(_outlines_url(year)), _exists(_ranges_index_url(year)))
        if None in found:
            return known        # census.gov did not answer: keep what was found before
        if all(found):
            break
    else:
        log.warning("TIGER: census.gov has no county outlines and address ranges of one year since %d",
                    newest - _VINTAGE_YEARS + 1)
        return known
    _write_json(path, {"year": year, "checked": now})
    if year != known:
        _prune(year)
    return year


def _prune(year: int) -> None:
    """Remove what was kept for other years: a county list read for one year
    names that year's counties."""
    for child in _folder().iterdir():
        if child.is_dir() and child.name.isdigit() and child.name != str(year):
            shutil.rmtree(child, ignore_errors=True)


def counties(year: int, cancel=None) -> list[list] | None:
    """Every county of `year` as [code, west, south, east, north]; None when
    the outlines could not be fetched or read."""
    path = _folder() / str(year) / "counties.json"
    rows = _read_json(path)
    if isinstance(rows, list) and rows:
        return rows
    outlines = path.with_name("outlines.zip")
    try:
        if not outlines.exists() and not _download(_outlines_url(year), outlines, cancel):
            log.warning("TIGER: census.gov has no county outlines for %d", year)
            return None
        rows = [[attrs["GEOID"], *shape.box]
                for attrs, shape in shapefile.read(outlines, fields=("GEOID",), points=False)
                if _GEOID.fullmatch(attrs["GEOID"]) and shape.box is not None]
    except DownloadCancelled:
        raise
    except Exception:
        log.exception("TIGER: the county outlines for %d could not be read", year)
        outlines.unlink(missing_ok=True)    # fetched again on the next try
        return None
    if not rows:
        log.warning("TIGER: the county outlines for %d list no county", year)
        return None
    _write_json(path, rows)
    outlines.unlink(missing_ok=True)
    return rows


def counties_touching(bbox, year: int, cancel=None) -> list[str] | None:
    """The codes of the counties whose boxes `bbox` reaches; None when the
    county list could not be had."""
    rows = counties(year, cancel)
    if rows is None:
        return None
    w, s, e, n = bbox
    return sorted(code for code, cw, cs, ce, cn in rows
                  if cw - _PAD <= e and ce + _PAD >= w and cs - _PAD <= n and cn + _PAD >= s)


def county_files(bbox, cancel=None) -> list[Path] | None:
    """The address-range file of every county `bbox` touches, fetched as
    needed. A county the Census Bureau publishes none for is left out. None
    when any could not be had, so the build is tried again later rather
    than stored short of a county."""
    year = vintage()
    if year is None:
        return None
    codes = counties_touching(bbox, year, cancel)
    if codes is None:
        return None
    folder = _folder() / str(year) / "addrfeat"
    files = []
    for code in codes:
        dest = folder / f"tl_{year}_{code}_addrfeat.zip"
        if not dest.exists():
            try:
                if not _download(_ranges_url(year, code), dest, cancel):
                    log.info("TIGER: no address ranges published for county %s", code)
                    continue
            except DownloadCancelled:
                raise
            except Exception as exc:
                log.warning("TIGER: county %s could not be fetched: %s", code, exc)
                return None
        files.append(dest)
    log.info("TIGER: %d county files for %s", len(files), list(bbox))
    return files


def discard(files) -> None:
    """Delete county files whose ranges are stored (see the module's docs)."""
    for f in files:
        Path(f).unlink(missing_ok=True)
