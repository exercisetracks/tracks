# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Public-lands packs: a whole region's public land, fetched ready-made.

An area's build draws public land only inside the area, from the extract it
downloads. A pack covers a whole region (an ISO country code), from the
authoritative sources, built once by the maintainer and published as a
release asset (docs/public-lands-plan.md). This module fetches the packs this
server needs, checks them, keeps them in <map data>/publiclands/, and makes
`master_publiclands.pmtiles` from them: one of the merged tile's archives
(map_store.MERGED_ARCHIVES), and what the phone's packs are cut from.

**The index** is `PUBLICLANDS_INDEX_URL` (config), JSON:
`{schema: 1, packs: [{region, name, url, size, sha256, built, bbox}]}`. The
default address is a placeholder until the maintainer publishes the first
pack. Until then it answers 404, which the status endpoint reports and
nothing else does: no toast, and the map draws public lands from each area's
own data, as it always has. A pack is wanted when its bbox meets an area's.
`bbox` is [west, south, east, north], with west > east for one that crosses
180°.

**Security.** A pack is data this server fetches and then serves to every
browser and phone. Its download is therefore held to checks the planet
download is not:
- *https, from GitHub's release hosts only* (ALLOWED_HOSTS). That covers the
  index, every pack and every redirect: a redirect anywhere else is refused,
  not followed. The setting can point at another release, but never at
  another host, so a mistyped or planted value cannot make this server fetch
  from (or probe) anything else. TLS is verified, as httpx does by default.
- *A size cap.* The index declares each pack's size, which must be at most
  4 GiB. A different Content-Length is refused. The download stops the moment
  it passes the declared size, so a host that streams forever fills nothing.
  The index itself is capped at 1 MiB.
- *sha256*, computed while streaming and compared with the index's before
  anything is installed. The index comes from the same release as the packs,
  so this catches a corrupted, truncated or swapped transfer, not a
  compromised release. Against that, the guards are TLS to GitHub and the
  file checks below, which hold whatever the bytes are.
- *The file itself*: PMTiles v3, gzipped vector tiles, every section inside
  the file, and metadata `tracks_publiclands` with schema 1 naming the region
  the index said. Metadata is decompressed with a cap, so a gzip bomb cannot
  exhaust memory.
- *An atomic install.* A pack downloads beside the old one, as
  <region>.downloading.pmtiles, and is renamed over it only once every check
  has passed. The master is replaced the same way. A failure at any step
  leaves the previous pack and master serving. Half-written files are removed
  at the start of each run.
- *Region codes are two lowercase letters*, checked before one becomes a file
  name. An index or a pack's metadata therefore cannot name a path.

**Local import.** Packs an admin drops in <map data>/publiclands/import/ go
through the same checks except two. There is no sha256 to compare against,
and no size cap: the admin chose the file. A file that fails a check stays
where it is, never deleted, and the failure is reported. This is the route
for an offline server, and for a pack built by hand
(backend/scripts/build_publiclands_pack.py).

**The index is the source of truth while it is on.** It can offer a region
with a different sha256 from the installed pack, an imported one included.
That offer replaces the installed pack. To keep a pack of your own, set
PUBLICLANDS_INDEX_URL to empty.

**Packs are never removed automatically.** A pack belongs to a region, not an
area: when an area is removed, another area there, or the next one, still
draws from the pack. Removing one is an admin's DELETE (remove_pack). That
also marks the region, so automatic checks do not fetch it again. An
explicit refresh, or an import of that region, clears the mark.

**When it runs:**
- at start, when maps are on (main._recover_map_data);
- after the set of areas changes (map_store._areas_changed). This runs on
  its own thread, never under the map writer's lock;
- when an admin asks (POST /api/maps/publiclands/refresh).

There is no daily check, because this server has no scheduler: the Celery
worker runs no beat, and every other periodic need is met on demand. A newly
published pack therefore arrives at the next start, area change or refresh.
One check runs at a time across every worker, under a file lock in
publiclands/. Within a process, requests that arrive during a check fold
into one more check.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import gzip
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import threading
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path

import httpx
from pmtiles.tile import (
    Compression, MagicNumberNotFound, SpecVersionUnsupported, TileType,
    deserialize_header, serialize_header,
)

from app.config import settings
from app.services import map_hosts, map_store
from app.services.global_download_tracker import global_download_tracker
from app.version import SERVER_VERSION

logger = logging.getLogger(__name__)

MASTER = map_store.MASTER_PUBLICLANDS
TRACKER_ID = "publiclands"
TRACKER_LABEL = "Public lands"
#: The pack's metadata key, and the index and metadata schema this reads.
META_KEY = "tracks_publiclands"
SCHEMA = 1

#: Where packs and their index may come from: GitHub, which serves a release
#: asset by redirecting to one of the other two. This is the security
#: allowlist (see the module docstring). map_hosts.PUBLICLANDS_HOSTS names the
#: same hosts for a DNS filter's allow list, and a test keeps the two equal.
ALLOWED_HOSTS = frozenset({
    "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
})
MAX_PACK_BYTES = 4 << 30
MAX_INDEX_BYTES = 1 << 20
#: Decompressed metadata: tippecanoe's runs to tens of KB (layer and attribute
#: statistics), so this is generous, and still bounded.
MAX_METADATA_BYTES = 16 << 20
_MAX_REDIRECTS = 5
#: Free space to leave on the map volume after a pack lands.
_DISK_MARGIN = 512 << 20
_INDEX_TIMEOUT = httpx.Timeout(30.0)
#: The read timeout is per read, not for the whole download, which can take
#: as long as it takes.
_PACK_TIMEOUT = httpx.Timeout(60.0, connect=30.0)
_JOIN_SECONDS = 4 * 3600
_HEADERS = {
    "User-Agent": f"Tracks/{SERVER_VERSION} (public-lands packs)",
    # Bytes as stored. The sha256 is of those, and a compressed answer would
    # be decompressed outside the size cap.
    "Accept-Encoding": "identity",
}

_REGION = re.compile(r"[a-z]{2}")
_SHA256 = re.compile(r"[0-9a-f]{64}")

#: The HTTP transport, for tests to answer for (httpx.MockTransport); None is
#: the network.
_transport: httpx.BaseTransport | None = None


class PublicLandsError(Exception):
    """A pack or the index could not be had. The message is for the admin."""


class Refused(PublicLandsError):
    """It was fetched or found, and failed a check."""


class Unreachable(PublicLandsError):
    """The network or the host did not give it."""


class Busy(PublicLandsError):
    """Another check holds the packs."""


class NotInstalled(PublicLandsError):
    """No pack is installed for that region."""


# ── Paths ────────────────────────────────────────────────────────────────────

def packs_dir() -> Path:
    return map_store.data_dir() / "publiclands"


def import_dir() -> Path:
    return packs_dir() / "import"


def pack_path(region: str) -> Path:
    return packs_dir() / f"{region}.pmtiles"


def record_path(region: str) -> Path:
    return packs_dir() / f"{region}.json"


def _partial_path(region: str) -> Path:
    return packs_dir() / f"{region}.downloading.pmtiles"


def _state_path() -> Path:
    return packs_dir() / "state.json"


def master_path() -> Path:
    return map_store.master_path(MASTER)


def _master_temp(kind: str) -> Path:
    # Beside the master, so the rename over it is atomic. The .pmtiles suffix
    # is for tile-join, which picks its output format by extension.
    return map_store.data_dir() / f".{MASTER}.{kind}.pmtiles"


# ── Fetching ─────────────────────────────────────────────────────────────────

def _check_url(url: str) -> str:
    """`url`, if it may be fetched: https, to an allowed host, on 443, with no
    credentials in it. Anything else is Refused (see the module docstring)."""
    try:
        u = httpx.URL(url)
    except Exception as e:
        raise Refused(f"{url[:200]!r} is not a URL") from e
    if u.scheme != "https":
        raise Refused(f"{url[:200]} is not an https address")
    if u.host not in ALLOWED_HOSTS:
        raise Refused(f"{u.host or url[:200]} is not one of GitHub's release hosts")
    if u.port not in (None, 443) or u.userinfo:
        raise Refused(f"{url[:200]} is not a plain https address")
    return str(u)


@contextlib.contextmanager
def _get(url: str, timeout: httpx.Timeout):
    """A streaming 200 response for `url`, its redirects followed by hand so
    that each hop is checked before it is requested (httpx's own following
    would request first)."""
    with httpx.Client(transport=_transport, timeout=timeout, headers=_HEADERS,
                      follow_redirects=False) as client:
        for _ in range(_MAX_REDIRECTS + 1):
            url = _check_url(url)
            with client.stream("GET", url) as resp:
                if resp.is_redirect:
                    location = resp.headers.get("location")
                    if not location:
                        raise Unreachable(f"{resp.url.host} redirected nowhere")
                    url = str(resp.url.join(location))
                    continue
                if resp.status_code != 200:
                    raise Unreachable(f"{resp.url.host} answered HTTP {resp.status_code}")
                encoding = resp.headers.get("content-encoding", "identity").strip().lower()
                if encoding not in ("", "identity"):
                    raise Refused(f"{resp.url.host} sent it {encoding}-encoded")
                yield resp
                return
        raise Unreachable("too many redirects")


def fetch_index(url: str) -> list[dict]:
    """The packs the index at `url` offers (parse_index)."""
    blocked = map_hosts.blocked_hosts(list(map_hosts.PUBLICLANDS_HOSTS))
    if blocked:
        raise map_hosts.MapHostsBlocked(blocked, list(map_hosts.PUBLICLANDS_HOSTS),
                                        what="the public-lands packs")
    body = bytearray()
    try:
        with _get(url, _INDEX_TIMEOUT) as resp:
            for chunk in resp.iter_raw():
                body += chunk
                if len(body) > MAX_INDEX_BYTES:
                    raise Refused("the index is larger than 1 MiB")
    except httpx.HTTPError as e:
        raise Unreachable(f"the index could not be fetched: {e}") from e
    try:
        doc = json.loads(bytes(body))
    except (ValueError, UnicodeDecodeError) as e:
        raise Refused("the index is not JSON") from e
    return parse_index(doc)


def parse_index(doc) -> list[dict]:
    """The usable entries of an index document. An entry that fails a check
    is skipped (and logged) rather than failing the rest: one bad line in the
    index should not stop every other region's pack."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or type(doc.get("schema")) is not int \
            or not isinstance(doc.get("packs"), list):
        raise Refused(f"the index is not one this server reads (schema {SCHEMA})")
    out, seen = [], set()
    for raw in doc["packs"]:
        try:
            entry = _parse_entry(raw)
        except Refused as e:
            logger.warning("Public-lands index: skipping an entry: %s", e)
            continue
        if entry["region"] in seen:
            logger.warning("Public-lands index: skipping a second entry for %s", entry["region"])
            continue
        seen.add(entry["region"])
        out.append(entry)
    return out


def _parse_entry(raw) -> dict:
    if not isinstance(raw, dict):
        raise Refused("an entry is not an object")
    region = raw.get("region")
    if not isinstance(region, str) or not _REGION.fullmatch(region):
        raise Refused(f"region {str(region)[:20]!r} is not a lowercase two-letter code")
    url = raw.get("url")
    if not isinstance(url, str):
        raise Refused(f"{region}: no url")
    url = _check_url(url)
    size = raw.get("size")
    if type(size) is not int or not 0 < size <= MAX_PACK_BYTES:
        raise Refused(f"{region}: size must be a whole number of bytes, at most 4 GiB")
    sha = raw.get("sha256")
    if not isinstance(sha, str) or not _SHA256.fullmatch(sha.lower()):
        raise Refused(f"{region}: sha256 is not a hex digest")
    name = raw.get("name")
    built = raw.get("built")
    return {
        "region": region,
        "name": name[:200] if isinstance(name, str) and name else region.upper(),
        "url": url,
        "size": size,
        "sha256": sha.lower(),
        "built": built[:64] if isinstance(built, str) else None,
        "bbox": _parse_bbox(region, raw.get("bbox")),
    }


def _parse_bbox(region: str, b) -> list[float]:
    if not isinstance(b, list) or len(b) != 4 or not all(
            type(v) in (int, float) and math.isfinite(v) for v in b):
        raise Refused(f"{region}: bbox must be [west, south, east, north]")
    w, s, e, n = (float(v) for v in b)
    if not (-180 <= w <= 180 and -180 <= e <= 180 and -90 <= s < n <= 90) or w == e:
        raise Refused(f"{region}: bbox is out of range")
    return [w, s, e, n]


def _lon_spans(w: float, e: float) -> list[tuple[float, float]]:
    # west > east is a box across 180°: two spans, one each side of it.
    return [(w, e)] if w <= e else [(w, 180.0), (-180.0, e)]


def _intersects(a, b) -> bool:
    if a[1] > b[3] or b[1] > a[3]:
        return False
    return any(x0 <= y1 and y0 <= x1
               for x0, x1 in _lon_spans(a[0], a[2]) for y0, y1 in _lon_spans(b[0], b[2]))


def _area_boxes() -> list[list[float]]:
    """Every area's bbox, but those being removed."""
    from app.services import region_registry
    out = []
    for a in region_registry.list_active():
        b = a.get("bbox")
        if a.get("status") in ("deleting", "cancelling") or not isinstance(b, (list, tuple)) or len(b) != 4:
            continue
        out.append([float(v) for v in b])
    return out


def _wanted(entry: dict, areas: list[list[float]]) -> bool:
    return any(_intersects(entry["bbox"], a) for a in areas)


# ── Checking a pack ──────────────────────────────────────────────────────────

def _read_header_and_metadata(path: Path) -> tuple[dict, dict]:
    """A PMTiles archive's header and metadata, checked as far as reading
    them needs: magic, version, every section inside the file, and metadata
    within MAX_METADATA_BYTES. Refused otherwise."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            raw = f.read(127)
            # Checked here rather than left to deserialize_header, which
            # decodes the magic as UTF-8 and would raise on arbitrary bytes.
            if len(raw) < 127 or raw[:7] != b"PMTiles":
                raise Refused("it is not a PMTiles archive")
            if raw[7] != 3:
                raise Refused("it is not a version 3 PMTiles archive")
            try:
                h = deserialize_header(raw)
            except (ValueError, MagicNumberNotFound, SpecVersionUnsupported) as e:
                raise Refused("its PMTiles header is not valid") from e
            for part in ("root", "metadata", "leaf_directory", "tile_data"):
                if h[f"{part}_offset"] + h[f"{part}_length"] > size:
                    raise Refused("it is incomplete (still being copied?)")
            if h["metadata_length"] > MAX_METADATA_BYTES:
                raise Refused("its metadata is too large")
            f.seek(h["metadata_offset"])
            blob = f.read(h["metadata_length"])
    except OSError as e:
        raise Refused(f"it could not be read ({e.strerror or e})") from e
    return h, _metadata_json(blob, h["internal_compression"])


def _metadata_json(blob: bytes, compression) -> dict:
    if compression == Compression.GZIP:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            data = d.decompress(blob, MAX_METADATA_BYTES)
        except zlib.error as e:
            raise Refused("its metadata is not valid gzip") from e
        if d.unconsumed_tail:
            raise Refused("its metadata is too large")
    elif compression == Compression.NONE:
        data = blob
    else:
        # The tile server reads gzip and uncompressed directories only.
        raise Refused(f"its directories are compressed with {compression.name}, which is not read here")
    try:
        meta = json.loads(data)
    except (ValueError, UnicodeDecodeError) as e:
        raise Refused("its metadata is not JSON") from e
    if not isinstance(meta, dict):
        raise Refused("its metadata is not a JSON object")
    return meta


def _tag(meta: dict) -> dict | None:
    """The `tracks_publiclands` entry of a metadata, an object or a JSON
    string holding one: tippecanoe's tools keep only string-valued keys, so a
    pack built through them carries it as a string."""
    tag = meta.get(META_KEY)
    if isinstance(tag, str):
        try:
            tag = json.loads(tag)
        except ValueError:
            return None
    if not isinstance(tag, dict) or type(tag.get("schema")) is not int or tag["schema"] != SCHEMA:
        return None
    return tag


def check_pack(path: Path, region: str | None = None) -> dict:
    """Check that `path` is a public-lands pack, for `region` when given.
    Returns {region, name, built}; Refused says why not.

    Gzipped vector tiles only: every master here is, the phone's packs are cut
    from this one with its header, and a mix of compressions under one header
    would break them."""
    h, meta = _read_header_and_metadata(path)
    if h["tile_type"] != TileType.MVT:
        raise Refused("its tiles are not vector tiles")
    if h["tile_compression"] != Compression.GZIP:
        raise Refused("its tiles are not gzipped")
    tag = _tag(meta)
    if tag is None:
        raise Refused(f"it is not a public-lands pack (no {META_KEY} schema {SCHEMA} in its metadata)")
    got = tag.get("region")
    if not isinstance(got, str) or not _REGION.fullmatch(got):
        raise Refused("its metadata names no region")
    if region is not None and got != region:
        raise Refused(f"it is the pack for {got}, not {region}")
    name, built = tag.get("name"), tag.get("built")
    return {"region": got,
            "name": name[:200] if isinstance(name, str) and name else got.upper(),
            "built": built[:64] if isinstance(built, str) else None}


# ── Downloading and installing ───────────────────────────────────────────────

def _check_disk(size: int) -> None:
    free = shutil.disk_usage(packs_dir()).free
    if free < size + _DISK_MARGIN:
        raise Refused(f"not enough disk space: it needs {_human(size + _DISK_MARGIN)}, "
                      f"{_human(free)} is free")


def _download(entry: dict, progress) -> tuple[Path, dict]:
    """Fetch one index entry into its .downloading file and check it.
    Returns (that file, what check_pack found). Nothing is left behind on any
    failure."""
    region, size = entry["region"], entry["size"]
    partial = _partial_path(region)
    _check_disk(size)
    digest = hashlib.sha256()
    got = 0
    try:
        with _get(entry["url"], _PACK_TIMEOUT) as resp:
            declared = resp.headers.get("content-length")
            if declared is not None and declared.strip() != str(size):
                raise Refused(f"the server offered {declared} bytes; the index says {size}")
            with open(partial, "wb") as out:
                for chunk in resp.iter_raw(1 << 20):
                    got += len(chunk)
                    if got > size:
                        raise Refused(f"it ran past the {size} bytes the index declares")
                    digest.update(chunk)
                    out.write(chunk)
                    progress(got, size)
                if got != size:
                    raise Refused(f"it stopped at {got} of {size} bytes")
                out.flush()
                os.fsync(out.fileno())
        if digest.hexdigest() != entry["sha256"]:
            raise Refused("its sha256 does not match the index")
        return partial, check_pack(partial, region)
    except httpx.HTTPError as e:
        partial.unlink(missing_ok=True)
        raise Unreachable(f"the download failed: {e}") from e
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def _install(partial: Path, region: str, record: dict) -> None:
    """Rename a checked pack over the old one, then record it.

    The record after the rename, never before: a crash between the two
    leaves the old record beside the new pack, which the size check in
    _installed() then disowns (the pack is fetched again), where the other
    order would vouch for a pack that never arrived."""
    os.replace(partial, pack_path(region))
    _write_json(record_path(region), record)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _import_local(errors: list[str], removed: set[str]) -> list[str]:
    """Install the packs dropped into import/ (see the module docstring).
    Returns the regions installed; failures are added to `errors`."""
    try:
        files = sorted(p for p in import_dir().iterdir()
                       if p.name.endswith(".pmtiles") and not p.name.startswith("."))
    except FileNotFoundError:
        return []
    done = []
    for src in files:
        try:
            # A link could point anywhere on the server, and renaming it in
            # would serve whatever it points at.
            if src.is_symlink() or not src.is_file():
                raise Refused("it is not a regular file")
            meta = check_pack(src)
            region = meta["region"]
            size = src.stat().st_size
            record = {"sha256": _sha256_file(src), "built": meta["built"], "size": size,
                      "name": meta["name"], "source": "import", "installed_at": _now()}
            _place(src, region, size)
            _write_json(record_path(region), record)
        except (Refused, OSError) as e:
            errors.append(f"import/{src.name}: {e}")
            logger.warning("Public-lands import of %s refused: %s", src.name, e)
            continue
        removed.discard(region)
        done.append(region)
        logger.info("Public-lands pack for %s imported from %s", region, src.name)
    return done


def _place(src: Path, region: str, size: int) -> None:
    """Move an imported file over the region's pack, atomically: renamed when
    import/ is on the same filesystem (it is, unless mounted apart), else
    copied beside the pack first."""
    dest = pack_path(region)
    try:
        os.replace(src, dest)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        _check_disk(size)
        partial = _partial_path(region)
        try:
            shutil.copyfile(src, partial)
            with open(partial, "rb") as f:
                os.fsync(f.fileno())
            os.replace(partial, dest)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
        src.unlink()
    # The tile server reads it, and is not always the user this runs as. A
    # file copied in by root can be 0600; if it is not ours to chmod, the
    # entrypoint's chown at the next start fixes it.
    with contextlib.suppress(OSError):
        os.chmod(dest, 0o644)


def _installed() -> dict[str, dict]:
    """{region: what is known of its pack}. The record counts only when its
    size matches the file's. Without a usable record the sha256 is unknown,
    so an index that offers the region fetches it again."""
    out = {}
    try:
        paths = sorted(packs_dir().glob("*.pmtiles"))
    except OSError:
        return out
    for p in paths:
        region = p.name[:-len(".pmtiles")]
        if not _REGION.fullmatch(region) or p.is_symlink() or not p.is_file():
            continue
        size = p.stat().st_size
        rec = _read_json(record_path(region))
        if not isinstance(rec, dict) or rec.get("size") != size:
            rec = {}
        out[region] = {"region": region, "name": rec.get("name") or region.upper(),
                       "size": size, "sha256": rec.get("sha256"), "built": rec.get("built"),
                       "source": rec.get("source"), "installed_at": rec.get("installed_at")}
    return out


# ── The master ───────────────────────────────────────────────────────────────

def _identity(path: Path) -> str:
    st = path.stat()
    return f"{st.st_size}:{st.st_mtime_ns}"


def _rebuild_master() -> bool:
    """Make the master hold exactly the installed packs. True when it changed.

    One pack is the master itself, hard-linked (copied where links are not
    supported); several are tile-joined, which unions their features tile by
    tile where regions meet. A tile-id merge would keep one pack's tile there
    and drop the other's. Either way the new master is made under a temp name
    and renamed over the old one."""
    packs = sorted(_installed())
    master = master_path()
    if not packs:
        if master.exists():
            master.unlink()
            return True
        return False
    if len(packs) == 1:
        src = pack_path(packs[0])
        if master.is_file():
            # A copy keeps the pack's mtime (copy2), so a copied master is
            # recognised too and not copied again on every check.
            same = os.path.samefile(src, master) or (
                os.stat(src).st_size == os.stat(master).st_size
                and os.stat(src).st_mtime_ns == os.stat(master).st_mtime_ns)
            if same:
                return False
        tmp = _master_temp("linking")
        tmp.unlink(missing_ok=True)
        try:
            os.link(src, tmp)
        except OSError:
            shutil.copy2(src, tmp)
        try:
            os.replace(tmp, master)
        finally:
            # Renaming one link of an inode over another link of the same
            # inode is a no-op in POSIX, which would leave the temp behind.
            tmp.unlink(missing_ok=True)
        return True
    sources = {r: _identity(pack_path(r)) for r in packs}
    if _master_tag().get("sources") == sources:
        return False
    _join(packs, master, sources)
    return True


def _master_tag() -> dict:
    try:
        return _tag(_read_header_and_metadata(master_path())[1]) or {}
    except Refused:
        return {}


def _join(regions: list[str], master: Path, sources: dict) -> None:
    joined, out = _master_temp("joining"), _master_temp("writing")
    for p in (joined, out):
        p.unlink(missing_ok=True)
    try:
        cmd = ["tile-join", "-q", "-o", str(joined), "--force", "--no-tile-size-limit",
               *(str(pack_path(r)) for r in regions)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=_JOIN_SECONDS)
        if r.returncode != 0:
            raise PublicLandsError(f"tile-join failed (exit {r.returncode}): "
                                   f"{((r.stderr or '') + (r.stdout or '')).strip()[-400:]}")
        # tile-join keeps only string-valued metadata, so the joined archive
        # has lost every pack's tag; the master's own says which regions it
        # holds (master_regions) and from which files (sources, so an
        # unchanged set is not joined again).
        _with_metadata(joined, out, {META_KEY: {"schema": SCHEMA, "regions": regions,
                                                "sources": sources}})
        os.replace(out, master)
    finally:
        for p in (joined, out):
            p.unlink(missing_ok=True)


def _with_metadata(src: Path, out: Path, extra: dict) -> None:
    """Write `src` to `out` with `extra` added to its metadata.

    The directories and tile data are copied as they are. Only the metadata
    changes length, and the offsets after it move with it: leaf directory
    entries count from the leaf section and tile entries from the tile
    section, so neither needs rewriting. The root stays at 127, inside the
    first 16 KiB as the format requires."""
    h, meta = _read_header_and_metadata(src)
    meta.update(extra)
    blob = json.dumps(meta, separators=(",", ":")).encode()
    if h["internal_compression"] == Compression.GZIP:
        blob = gzip.compress(blob, mtime=0)
    new = dict(h)
    new["root_offset"] = 127
    new["metadata_offset"] = 127 + h["root_length"]
    new["metadata_length"] = len(blob)
    new["leaf_directory_offset"] = new["metadata_offset"] + len(blob)
    new["tile_data_offset"] = new["leaf_directory_offset"] + h["leaf_directory_length"]
    with open(src, "rb") as f, open(out, "wb") as o:
        o.write(serialize_header(new))
        f.seek(h["root_offset"])
        o.write(_read_exactly(f, h["root_length"]))
        o.write(blob)
        f.seek(h["leaf_directory_offset"])
        o.write(_read_exactly(f, h["leaf_directory_length"]))
        f.seek(h["tile_data_offset"])
        left = h["tile_data_length"]
        while left:
            chunk = _read_exactly(f, min(left, 1 << 20))
            o.write(chunk)
            left -= len(chunk)
        o.flush()
        os.fsync(o.fileno())


def _read_exactly(f, n: int) -> bytes:
    data = f.read(n)
    if len(data) != n:
        raise PublicLandsError("the archive ended early")
    return data


def master_regions() -> list[str]:
    """The regions the master holds, read from the master itself, so the list
    names only what is served. [] when there is none or it cannot be read.
    Never raises: map_store.tile_versions calls this, and a raise there
    would remove the manifest."""
    try:
        tag = _master_tag()
        regions = tag.get("regions") if "regions" in tag else [tag.get("region")]
        if not isinstance(regions, list):
            return []
        return sorted({r for r in regions if isinstance(r, str) and _REGION.fullmatch(r)})
    except Exception:
        logger.exception("Could not read the public-lands master's regions")
        return []


# ── State ────────────────────────────────────────────────────────────────────

def _read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _write_json(path: Path, obj) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _read_state() -> dict:
    state = _read_json(_state_path())
    return state if isinstance(state, dict) else {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _human(n: int) -> str:
    return f"{n / (1 << 30):.1f} GB" if n >= 1 << 30 else f"{max(1, round(n / (1 << 20)))} MB"


def _clean_partials() -> None:
    """Remove what a run killed part-way left. Only ever called under the
    lock, so no live run is writing any of it."""
    d = packs_dir()
    for pattern in ("*.downloading.pmtiles", "*.json.tmp"):
        for p in d.glob(pattern):
            p.unlink(missing_ok=True)
    for kind in ("linking", "joining", "writing"):
        _master_temp(kind).unlink(missing_ok=True)


@contextlib.contextmanager
def _exclusive(blocking: bool = True):
    """The packs' lock, across every worker: a flock on publiclands/.lock,
    released by the kernel if the holder dies."""
    d = packs_dir()
    d.mkdir(parents=True, exist_ok=True)
    with open(d / ".lock", "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except BlockingIOError as e:
            raise Busy("A public-lands check is running; try again when it has finished") from e
        yield


# ── Runs ─────────────────────────────────────────────────────────────────────

def ensure_publiclands(*, explicit: bool = False) -> dict:
    """One check: import what was dropped in, fetch the index, download the
    packs the areas want that are missing or out of date, and rebuild the
    master. Returns the state it recorded. Blocks while another check runs.

    `explicit` is an admin's refresh: the index is fetched even with no
    areas (so its offers can be seen), and the regions an admin removed are
    fetched again."""
    with _exclusive(blocking=True):
        import_dir().mkdir(parents=True, exist_ok=True)
        _clean_partials()
        state = _read_state()
        removed = set() if explicit else set(state.get("removed") or [])
        errors: list[str] = []
        _import_local(errors, removed)

        url = settings.publiclands_index_url.strip()
        areas = _area_boxes()
        offered = state.get("offered") if url else []
        index_error = state.get("index_error") if url else None
        checked_at = state.get("checked_at")
        if url and (explicit or areas):
            checked_at = _now()
            try:
                offered, index_error = fetch_index(url), None
            except map_hosts.MapHostsBlocked as e:
                # A filter blocking GitHub is the admin's to fix, so it is
                # shown where downloads are (the toast).
                offered, index_error = [], str(e)
                errors.append(str(e))
            except PublicLandsError as e:
                # Not a toast: an index that is not there yet (the default
                # address, before the first pack is published) or a network
                # down for the moment costs nothing but the packs, and the map
                # draws public lands from the areas meanwhile.
                offered, index_error = [], str(e)
                logger.info("Public-lands index not read: %s", e)

        installed = _installed()
        todo = [e for e in offered or []
                if e["region"] not in removed and _wanted(e, areas)
                and installed.get(e["region"], {}).get("sha256") != e["sha256"]]
        if todo:
            _download_all(todo, errors)

        try:
            changed = _rebuild_master()
        except Exception as e:
            logger.exception("Could not build the public-lands master")
            errors.append(f"the public-lands master could not be built: {e}")
            changed = False
        if changed:
            # Still under the lock, so the versions and the reload describe
            # this master and not one a later check is writing.
            map_store.write_reload_trigger()

        state = {"checked_at": checked_at, "ran_at": _now(), "index_error": index_error,
                 "offered": offered or [], "removed": sorted(removed), "errors": errors}
        _write_json(_state_path(), state)
        _settle_tracker(errors)
        return state


def _download_all(todo: list[dict], errors: list[str]) -> None:
    total = sum(e["size"] for e in todo)
    global_download_tracker.register(TRACKER_ID, TRACKER_LABEL, _human(total))
    global_download_tracker.start(TRACKER_ID)
    base = 0
    last = 0.0
    for entry in todo:
        def progress(got: int, size: int) -> None:
            nonlocal last
            now = time.monotonic()
            # The tracker is a file every worker reads; once a second is
            # plenty for a toast polled every four.
            if now - last >= 1.0 or got == size:
                last = now
                global_download_tracker.set_progress(
                    TRACKER_ID, 100.0 * (base + got) / total,
                    f"{entry['name']}: {_human(got)} of {_human(size)}")
        try:
            partial, meta = _download(entry, progress)
            _install(partial, entry["region"], {
                "sha256": entry["sha256"], "built": entry["built"] or meta["built"],
                "size": entry["size"], "name": entry["name"], "source": "index",
                "installed_at": _now()})
            logger.info("Public-lands pack for %s installed (%s)", entry["region"], _human(entry["size"]))
        except PublicLandsError as e:
            errors.append(f"{entry['name']}: {e}")
            logger.warning("Public-lands pack for %s not installed: %s", entry["region"], e)
        base += entry["size"]


def _settle_tracker(errors: list[str]) -> None:
    """Leave the toast saying how this check ended. A check that went well
    clears an error or a "downloading" a killed run left behind: this one
    holds the lock, so no other run is downloading."""
    if errors:
        global_download_tracker.register(TRACKER_ID, TRACKER_LABEL, "")
        global_download_tracker.fail(TRACKER_ID, "; ".join(errors)[:500])
        return
    st = global_download_tracker.get_state(TRACKER_ID)
    if st and st.get("status") in ("downloading", "error"):
        global_download_tracker.complete(TRACKER_ID)


_run_lock = threading.Lock()
_running = False
#: What the next run is asked to be, while one runs: None for no next run,
#: else whether it is explicit (an explicit request is never folded away).
_pending: bool | None = None


def request_refresh(*, explicit: bool = False) -> None:
    """Ask for a check on a thread of its own, and return at once. A request
    made while one runs in this process folds into one more run after it.
    An automatic one (not `explicit`) runs only while maps are on."""
    global _running, _pending
    with _run_lock:
        if _running:
            _pending = bool(_pending) or explicit
            return
        _running = True
    try:
        threading.Thread(target=_drain, args=(explicit,), daemon=True, name="publiclands").start()
    except BaseException:
        with _run_lock:
            _running = False
        raise


def _drain(explicit: bool) -> None:
    global _running, _pending
    while True:
        try:
            if explicit or _maps_enabled():
                ensure_publiclands(explicit=explicit)
        except Exception:
            logger.exception("Public-lands check failed")
        with _run_lock:
            if _pending is None:
                _running = False
                return
            explicit, _pending = _pending, None


def _maps_enabled() -> bool:
    # Nothing downloads until an admin turns maps on; an area kept from
    # before maps were turned off must not start a download by changing.
    from app.database import SessionLocal
    from app.models.user_settings import UserSettings
    db = SessionLocal()
    try:
        us = db.query(UserSettings).first()
        return bool(us and us.map_enabled)
    finally:
        db.close()


def remove_pack(region: str) -> dict:
    """Remove a region's pack and rebuild the master without it. The region
    is marked removed first, so a crash part-way leaves it gone rather than
    fetched again. With several packs left, this waits for their join.
    Raises NotInstalled, or Busy while a check runs."""
    if not isinstance(region, str) or not _REGION.fullmatch(region):
        raise NotInstalled(f"No public-lands pack is installed for {str(region)[:20]!r}")
    with _exclusive(blocking=False):
        path = pack_path(region)
        if not path.is_file():
            raise NotInstalled(f"No public-lands pack is installed for {region}")
        state = _read_state()
        state["removed"] = sorted(set(state.get("removed") or []) | {region})
        _write_json(_state_path(), state)
        path.unlink()
        record_path(region).unlink(missing_ok=True)
        if _rebuild_master():
            map_store.write_reload_trigger()
        logger.info("Public-lands pack for %s removed", region)
    return {"removed": region, "regions": master_regions()}


def status() -> dict:
    """What the admin endpoint shows: the installed packs, what the index
    offered at its last check (and which of those the areas want), the
    regions the master holds, and the download, if one runs."""
    state = _read_state()
    installed = _installed()
    url = settings.publiclands_index_url.strip()
    try:
        areas = _area_boxes()
    except Exception:
        logger.exception("Could not list the map areas")
        areas = []
    offered = []
    for e in (state.get("offered") or []) if url else []:
        if not isinstance(e, dict) or not isinstance(e.get("region"), str):
            continue
        have = installed.get(e["region"])
        offered.append({
            **{k: e.get(k) for k in ("region", "name", "size", "built", "sha256", "bbox")},
            "wanted": isinstance(e.get("bbox"), list) and _wanted(e, areas),
            "installed": have is not None,
            "current": bool(have) and have.get("sha256") == e.get("sha256"),
        })
    return {
        "index_url": url or None,
        "checked_at": state.get("checked_at"),
        "index_error": state.get("index_error") if url else None,
        "installed": list(installed.values()),
        "offered": offered,
        "regions": master_regions(),
        "removed": state.get("removed") or [],
        "errors": state.get("errors") or [],
        "download": global_download_tracker.get_state(TRACKER_ID),
    }
