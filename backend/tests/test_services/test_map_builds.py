# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The map build queue: one writer, resumable phases, honest failures.

The registry is a stand-in holding rows in memory; the phases' heavy work
(downloads, tippecanoe, contour tracing) is replaced by recorders, since what
these pin is the queue's decisions — what runs, in what order, what is skipped
on a resume, and what a removal hands to the areas that remain.
"""

import time
from pathlib import Path

import pytest
from shapely.geometry import box, shape

from app.config import settings
from app.services import download_cancel, map_builds, map_store, region_registry, tile_archives


class Rows:
    def __init__(self):
        self.rows = {}
        self.calls = []

    def add(self, rid, status, bbox, **kw):
        self.rows[rid] = {"id": rid, "name": f"Area {rid}", "bbox": list(bbox), "geometry": None,
                          "status": status, "progress": 0.0, "detail": None, "error": None,
                          "stale": False, "phases_done": [], "owned": None, **kw}
        return self.rows[rid]


@pytest.fixture
def reg(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))
    rows = Rows()
    live = lambda: [r for r in rows.rows.values() if r["status"] != "deleted"]  # noqa: E731

    def update(rid, status, **kw):
        r = rows.rows.get(rid)
        if r is None or r["status"] == "deleted":
            return
        r["status"] = status
        for k in ("error", "detail", "progress", "size_bytes"):
            if kw.get(k) is not None:
                r[k] = kw[k]

    def add_phase(rid, phase):
        if phase not in rows.rows[rid]["phases_done"]:
            rows.rows[rid]["phases_done"].append(phase)

    def record_attempt(rid):
        rows.rows[rid]["phases_done"].append("attempt")
        return rows.rows[rid]["phases_done"].count("attempt")

    monkeypatch.setattr(region_registry, "list_active", live)
    monkeypatch.setattr(region_registry, "get", lambda rid: rows.rows.get(rid))
    monkeypatch.setattr(region_registry, "update_status", update)
    monkeypatch.setattr(region_registry, "add_phase_done", add_phase)
    monkeypatch.setattr(region_registry, "record_attempt", record_attempt)
    monkeypatch.setattr(region_registry, "reset_phases", lambda rid: rows.rows[rid].update(phases_done=[]))
    monkeypatch.setattr(region_registry, "set_owned", lambda rid, g: rows.rows[rid].update(owned=g))
    monkeypatch.setattr(region_registry, "heartbeat", lambda rid: None)
    monkeypatch.setattr(region_registry, "mark_deleted", lambda rid: rows.rows[rid].update(status="deleted"))
    monkeypatch.setattr(map_store, "write_reload_trigger", lambda: None)
    monkeypatch.setattr(map_builds, "preflight_disk", lambda bbox: None)
    monkeypatch.setattr(map_builds, "PARALLEL", False)
    return rows


@pytest.fixture
def phases(monkeypatch, reg):
    """Every phase's work replaced by a recorder that writes its output file."""
    ran = []

    def extract(bbox, out, progress=None, cancel=None, terrain_only=False):
        ran.append("extract terrain" if terrain_only else "extract")
        out.mkdir(parents=True, exist_ok=True)
        if not terrain_only:
            (out / "source.pmtiles").write_bytes(b"s")
        (out / "dem.pmtiles").write_bytes(b"d")

    def overlay(owned, out, progress=None, cancel=None):
        ran.append(("overlay", owned.bounds))
        out.write_bytes(b"o")
        map_store.parcels_path(out).write_text("")
        return True

    from app.routes.regions import thematic
    from app.services import region_downloader
    monkeypatch.setattr(region_downloader, "extract_layers", extract)
    monkeypatch.setattr(thematic, "build_overlay_part", overlay)
    monkeypatch.setattr(map_store, "publish", lambda name, part, **k: ran.append(("publish", name)))
    monkeypatch.setattr(map_store, "rebuild_overlay", lambda **k: ran.append("rebuild_overlay"))
    monkeypatch.setattr(map_store, "drop_area", lambda name, area, rem: ran.append(("drop", name)))
    monkeypatch.setattr(map_builds, "_build_contours", lambda *a: ran.append("contours"))
    from app.services import poi_indexer
    monkeypatch.setattr(poi_indexer, "index_area", lambda bbox, cancel=None: 0)
    from app.services import street_junctions
    monkeypatch.setattr(street_junctions, "build_for_area", lambda bbox, cancel=None: 3)
    from app.services import street_addresses
    monkeypatch.setattr(street_addresses, "build_for_area", lambda bbox, cancel=None: 4)
    from app.services import address_ranges
    monkeypatch.setattr(address_ranges, "build_for_area", lambda bbox, cancel=None: 5)
    monkeypatch.setattr(map_builds, "_index_failed", {})
    return ran


class TestOrder:
    def test_removals_come_first_then_abandoned_builds_then_the_queue(self, reg):
        """Removals free disk; a build a dead worker left behind was asked for
        before anything still queued."""
        reg.add(1, "queued", (0, 0, 1, 1))
        reg.add(2, "trails", (0, 0, 1, 1))
        reg.add(3, "deleting", (0, 0, 1, 1))
        assert map_builds.next_job()["id"] == 3
        reg.rows[3]["status"] = "deleted"
        assert map_builds.next_job()["id"] == 2
        reg.rows[2]["status"] = "installed"
        assert map_builds.next_job()["id"] == 1


class TestBuild:
    def test_a_build_runs_every_phase_and_installs(self, reg, phases):
        job = reg.add(1, "queued", (-121, 44, -120, 45))
        # Contours are traced from master_dem, which the (stand-in) DEM
        # publish would have written.
        map_store.master_path(map_store.MASTER_DEM).write_bytes(b"dem")
        map_builds.build(job)
        assert reg.rows[1]["status"] == "installed"
        assert phases == [
            "extract", ("overlay", (-121.0, 44.0, -120.0, 45.0)),
            ("publish", "master_dem"), "contours", ("publish", "master_basemap_detail"),
            "rebuild_overlay",
        ]
        assert (map_store.area_dir(1) / "overlay.pmtiles").exists()
        assert (map_store.area_dir(1) / "parcels.ndjson").exists(), "its public land, for the master"
        assert not map_store.work_dir(1).exists(), "the scratch goes once it is published"

    def test_the_progress_bar_only_moves_forward(self, reg, phases, monkeypatch):
        """One percentage for the whole build: each step owns a slice, so the
        bar no longer resets to 0 at every step or sits at 50% while merging."""
        seen = []
        original = region_registry.update_status

        def record(rid, status, **kw):
            if kw.get("progress") is not None and status != "installed":
                seen.append(kw["progress"])
            original(rid, status, **kw)
        monkeypatch.setattr(region_registry, "update_status", record)
        map_store.master_path(map_store.MASTER_DEM).write_bytes(b"dem")
        map_builds.build(reg.add(1, "queued", (-121, 44, -120, 45)))
        assert seen == sorted(seen), seen
        assert seen[0] < 5 and seen[-1] >= 92

    def test_a_resumed_build_starts_after_its_last_finished_phase(self, reg, phases):
        """A restart used to start the whole build again, re-downloading
        gigabytes that were already on disk (audit F16)."""
        job = reg.add(1, "trails", (-121, 44, -120, 45), phases_done=["attempt", "extract", "overlay"])
        work = map_store.work_dir(1)
        work.mkdir(parents=True)
        for f in ("source.pmtiles", "dem.pmtiles", "overlay.pmtiles"):
            (work / f).write_bytes(b"x")
        map_builds.build(job)
        assert "extract" not in phases
        assert not any(isinstance(p, tuple) and p[0] == "overlay" for p in phases)
        assert reg.rows[1]["status"] == "installed"

    def test_a_build_that_keeps_dying_stops_trying(self, reg, phases):
        """One that kills its process every time (out of memory) must not loop
        on every restart forever."""
        job = reg.add(1, "downloading", (0, 0, 1, 1), phases_done=["attempt"] * map_builds.MAX_ATTEMPTS)
        map_builds.build(job)
        assert reg.rows[1]["status"] == "error"
        assert phases == []

    def test_a_failed_phase_is_named_and_nothing_is_installed(self, reg, phases, monkeypatch):
        """An area that lost its trails used to finish as installed with no
        trails on it (audit F20)."""
        from app.routes.regions import thematic

        def broken(*a, **k):
            raise RuntimeError("tippecanoe exited 1")
        monkeypatch.setattr(thematic, "build_overlay_part", broken)
        job = reg.add(1, "queued", (0, 0, 1, 1))
        map_builds.build(job)
        assert reg.rows[1]["status"] == "error"
        assert reg.rows[1]["error"].startswith("Building trails failed")
        assert "extract" in reg.rows[1]["phases_done"], "the download is kept for the retry"

    def test_a_cancelled_build_removes_what_it_published(self, reg, phases, monkeypatch):
        job = reg.add(1, "queued", (-121, 44, -120, 45))

        def cancel_during(name, part, **k):
            phases.append(("publish", name))
            map_store.master_path(name).write_bytes(b"published")
            reg.rows[1]["status"] = "cancelling"
        monkeypatch.setattr(map_store, "publish", cancel_during)
        monkeypatch.setattr(download_cancel.CancelToken, "raise_if_cancelled",
                            lambda self: (_ for _ in ()).throw(download_cancel.DownloadCancelled())
                            if reg.rows[1]["status"] == "cancelling" else None)
        map_builds.build(job)
        assert reg.rows[1]["status"] == "deleted"
        assert ("drop", "master_dem") in phases


class TestOverlayUpgrade:
    def test_an_area_built_by_an_older_overlay_builder_rebuilds_only_its_overlay(self, reg, phases):
        """A fix to the overlay (public land past the box) reaches areas already
        installed without downloading their maps again."""
        reg.add(1, "installed", (-121, 44, -120, 45), owned=map_store.geojson(box(-121, 44, -120.5, 45)))
        handed = map_store.area_dir(1)
        handed.mkdir(parents=True)
        (handed / "overlay-from-9.pmtiles").write_bytes(b"o")
        (handed / "parcels-from-9.ndjson").write_text("")
        map_builds.upgrade_overlays()
        assert reg.rows[1]["status"] == "queued"
        map_builds.build(reg.rows[1])
        assert reg.rows[1]["status"] == "installed"
        assert phases == [("overlay", (-121.0, 44.0, -120.5, 45.0)), "rebuild_overlay"], \
            "only the overlay, over the ground it already owned"
        assert (map_store.area_dir(1) / "overlay.version").read_text() == str(map_builds.OVERLAY_VERSION)
        assert (map_store.area_dir(1) / "parcels.ndjson").exists()
        assert not list(handed.glob("*-from-9.*")), \
            "the new part covers the ground handed over; its parcels would be drawn on regardless"
        map_builds.upgrade_overlays()
        assert reg.rows[1]["status"] == "installed", "once is enough"


class TestOwnership:
    def test_an_area_owns_only_ground_no_installed_area_covers(self, reg):
        """Two copies of a trail in the overlap would be drawn twice: the
        master concatenates the parts."""
        reg.add(1, "installed", (-121, 44, -120, 45))
        owned = map_builds._ground_to_own(2, [-120.5, 44, -119, 45])
        assert owned.bounds == (-120.0, 44.0, -119.0, 45.0)

    def test_an_area_inside_another_owns_nothing(self, reg):
        reg.add(1, "installed", (-121, 44, -120, 45))
        assert map_builds._ground_to_own(2, [-120.8, 44.2, -120.2, 44.8]) is None

    def test_removing_an_area_hands_its_overlap_to_the_oldest_neighbour(self, reg, phases, monkeypatch):
        """The neighbour was cut around this area's ground; without the
        handover, the overlap would lose its trails though it is still covered."""
        reg.add(2, "installed", (-121, 44, -120, 45),
                owned=map_store.geojson(box(-121, 44, -120, 45)))
        reg.add(3, "installed", (-120.5, 44, -119, 45),
                owned=map_store.geojson(box(-120, 44, -119, 45)))
        old = reg.add(1, "deleting", (-120.8, 44, -119.5, 45),
                      owned=map_store.geojson(box(-120.8, 44, -119.5, 45)))
        d = map_store.area_dir(1)
        d.mkdir(parents=True)
        (d / "overlay.pmtiles").write_bytes(b"o")
        map_builds.teardown(old)
        assert reg.rows[1]["status"] == "deleted"
        handed = [p for p in phases if isinstance(p, tuple) and p[0] == "overlay"]
        assert len(handed) == 1
        assert (map_store.area_dir(2) / "overlay-from-1.pmtiles").exists(), "the oldest heir"
        assert (map_store.area_dir(2) / "parcels-from-1.ndjson").exists(), \
            "the public land of the ground handed over goes with it"
        assert shape(reg.rows[2]["owned"]).covers(box(-120.8, 44, -120, 45))
        assert not map_store.area_dir(1).exists()


    def test_removing_an_area_drops_its_address_ranges(self, reg, phases, monkeypatch):
        """Ranges are kept per area like houses and corners. Left behind, a
        removed area's blocks would still answer searches there."""
        from app.services import address_ranges
        dropped = []
        monkeypatch.setattr(address_ranges, "drop_ranges",
                            lambda area, remaining: dropped.append(area.bounds) or 0)
        old = reg.add(1, "deleting", (-120.8, 44, -119.5, 45),
                      owned=map_store.geojson(box(-120.8, 44, -119.5, 45)))
        map_builds.teardown(old)
        assert reg.rows[1]["status"] == "deleted"
        assert dropped == [(-120.8, 44, -119.5, 45)]


class TestCancelSignal:
    def test_a_cancel_is_read_from_the_areas_status(self, reg):
        """Every worker sees the database; the old marker file could outlive
        its download and kill the next one."""
        reg.add(1, "trails", (0, 0, 1, 1))
        assert not download_cancel.is_cancel_requested(1)
        reg.rows[1]["status"] = "cancelling"
        assert download_cancel.is_cancel_requested(1)
        assert download_cancel.is_cancel_requested(99), "a vanished area stops its build"


def test_a_builds_progress_does_not_undo_a_cancel(db):
    """A build reports progress many times a second while it downloads, and
    each report wrote its phase back over "cancelling". The cancel watcher
    reads that column, so it never saw the request: a deleted area went on
    downloading 6.5 GB, and was built again after a restart."""
    rid = region_registry.create("Area", [0, 0, 1, 1])["id"]
    region_registry.update_status(rid, "trails", progress=30.0, detail="Downloading…")
    region_registry.update_status(rid, "cancelling", progress=0.0, detail="Cancelling…")
    region_registry.update_status(rid, "trails", progress=31.0, detail="Downloading…")
    assert region_registry.get(rid)["status"] == "cancelling"
    assert download_cancel.is_cancel_requested(rid)
    # The teardown's own steps, and its failure, still land.
    region_registry.update_status(rid, "error", error="Removing this area failed")
    assert region_registry.get(rid)["status"] == "error"


def test_a_tool_killed_by_a_cancel_ends_in_removal_not_an_error(reg, phases, monkeypatch):
    """A cancel kills the build's running tool, which can surface as that
    tool's failure rather than DownloadCancelled. Recorded as an error, the
    area was left half-built with nothing to remove it."""
    from app.routes.regions import thematic
    job = reg.add(1, "queued", (0, 0, 1, 1))

    def killed(*a, **k):
        reg.rows[1]["status"] = "cancelling"
        raise RuntimeError("tippecanoe exited -9")
    monkeypatch.setattr(thematic, "build_overlay_part", killed)
    map_builds.build(job)
    assert reg.rows[1]["status"] == "deleted"


@pytest.mark.real_transaction
def test_only_one_process_builds_at_a_time(monkeypatch):
    """Two uvicorn workers each run a builder; the advisory lock lets exactly
    one work the queue, so masters are never rewritten under each other (F12)."""
    from sqlalchemy import text

    from app.database import engine
    monkeypatch.setattr(map_builds, "migrate_legacy_parts", lambda: None)
    monkeypatch.setattr(map_builds, "recover_missing_masters", lambda: None)
    monkeypatch.setattr(map_builds, "sweep_orphan_pois", lambda: None)
    monkeypatch.setattr(map_builds, "next_job", lambda: None)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as other:
        other.execute(text("SELECT pg_advisory_lock(:k)"), {"k": map_builds.LOCK_KEY})
        try:
            assert map_builds.drain() is False
        finally:
            other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": map_builds.LOCK_KEY})
    assert map_builds.drain() is True


class TestCorners:
    def test_a_built_area_has_its_corners_marked_done(self, reg, phases):
        job = reg.add(1, "queued", (-121, 44, -120, 45))
        map_builds.build(job)
        assert (map_store.area_dir(1) / "corners.version").read_text() == str(map_builds.AREA_INDEXES["corners"][0])

    def test_corners_that_cannot_be_had_do_not_fail_the_area(self, reg, phases, monkeypatch):
        """Corner search sits on top of the map; losing it to a network blip
        must not cost someone the map they asked for."""
        from app.services import street_junctions

        def broken(bbox, cancel=None):
            raise RuntimeError("no network")
        monkeypatch.setattr(street_junctions, "build_for_area", broken)
        job = reg.add(1, "queued", (-121, 44, -120, 45))
        map_builds.build(job)
        assert reg.rows[1]["status"] == "installed"
        assert not (map_store.area_dir(1) / "corners.version").exists(), "left for the backfill"

    def test_a_built_area_has_its_address_ranges_marked_done(self, reg, phases):
        job = reg.add(1, "queued", (-121, 44, -120, 45))
        map_builds.build(job)
        assert (map_store.area_dir(1) / "ranges.version").read_text() == str(map_builds.AREA_INDEXES["ranges"][0])

    def test_installed_areas_get_their_corners_one_a_pass(self, reg, phases, monkeypatch):
        """Areas installed before corners were per area have none; one a pass,
        so a new download never waits behind every area's backfill."""
        from app.services import street_junctions
        built = []
        monkeypatch.setattr(street_junctions, "build_for_area",
                            lambda bbox, cancel=None: built.append(tuple(bbox)) or 3)
        monkeypatch.setattr(map_builds, "AREA_INDEXES", {"corners": map_builds.AREA_INDEXES["corners"]})
        reg.add(1, "installed", (-121, 44, -120, 45))
        reg.add(2, "installed", (-119, 44, -118, 45))
        map_builds.backfill_area_indexes()
        assert built == [(-121, 44, -120, 45)]
        map_builds.backfill_area_indexes()
        assert built == [(-121, 44, -120, 45), (-119, 44, -118, 45)]

    def test_a_built_area_has_its_places_indexed_and_marked_done(self, reg, phases, monkeypatch):
        """The area's cafes, parks and fuel are indexed from the master after
        its detail is published: the area keeps no tiles of its own to read
        them from later."""
        from app.services import poi_indexer
        boxes = []
        monkeypatch.setattr(poi_indexer, "index_area",
                            lambda bbox, cancel=None: boxes.append(tuple(bbox)) or 5)
        job = reg.add(1, "queued", (-121, 44, -120, 45))
        map_builds.build(job)
        assert boxes == [(-121, 44, -120, 45)]
        assert (map_store.area_dir(1) / "places.version").read_text() == str(map_builds.AREA_INDEXES["places"][0])

    def test_an_area_installed_without_its_places_gets_them_from_the_backfill(self, reg, phases, monkeypatch):
        """Every area installed while a restart emptied the places has none
        and no marker; the backfill indexes them without a re-download."""
        from app.services import poi_indexer
        boxes = []
        monkeypatch.setattr(poi_indexer, "index_area",
                            lambda bbox, cancel=None: boxes.append(tuple(bbox)) or 5)
        reg.add(1, "installed", (-121, 44, -120, 45))
        map_store.area_dir(1).mkdir(parents=True, exist_ok=True)
        (map_store.area_dir(1) / "corners.version").write_text(str(map_builds.AREA_INDEXES["corners"][0]))
        map_builds.backfill_area_indexes()
        assert boxes == [(-121, 44, -120, 45)]
        map_builds.backfill_area_indexes()
        assert boxes == [(-121, 44, -120, 45)], "done once"

    def test_every_areas_places_come_before_any_extract_is_fetched(self, reg, phases, monkeypatch):
        """Places need only the master; corners and addresses may download a
        whole extract again. Search should get its cafes back first."""
        from app.services import poi_indexer, street_junctions
        order = []
        monkeypatch.setattr(poi_indexer, "index_area", lambda bbox, cancel=None: order.append(("places", bbox[0])) or 1)
        monkeypatch.setattr(street_junctions, "build_for_area", lambda bbox, cancel=None: order.append(("corners", bbox[0])) or 1)
        reg.add(1, "installed", (-121, 44, -120, 45))
        reg.add(2, "installed", (-119, 44, -118, 45))
        for _ in range(4):
            map_builds.backfill_area_indexes()
        assert order == [("places", -121), ("places", -119), ("corners", -121), ("corners", -119)]

    def test_an_area_whose_corners_failed_is_not_retried_every_poll(self, reg, phases, monkeypatch):
        """The queue polls every few seconds; a missing extract re-fetched on
        each would never let the server rest."""
        from app.services import street_junctions
        tries = []
        monkeypatch.setattr(street_junctions, "build_for_area", lambda bbox, cancel=None: tries.append(1))
        reg.add(1, "installed", (-121, 44, -120, 45))
        map_builds.backfill_area_indexes()
        map_builds.backfill_area_indexes()
        assert len(tries) == 1

    def test_a_failed_index_is_tried_again_later_and_less_often_each_time(self, reg, phases, monkeypatch):
        """Left until a restart, a fetch that failed once (census.gov down
        for an afternoon) kept the area "still indexing" to every phone for
        as long as the server ran, and each phone fetched the area's places
        again on every launch."""
        from app.services import address_ranges
        tries = []
        monkeypatch.setattr(address_ranges, "build_for_area", lambda bbox, cancel=None: tries.append(1))
        reg.add(1, "installed", (-121, 44, -120, 45))
        for _ in map_builds.AREA_INDEXES:      # one index a pass; the ranges come last
            map_builds.backfill_area_indexes()
        key = ("ranges", 1)
        retry_at, wait = map_builds._index_failed[key]
        assert len(tries) == 1 and wait == map_builds._RETRY_FIRST_S
        assert retry_at > time.time() + wait - 60

        map_builds.backfill_area_indexes()
        assert len(tries) == 1, "not before its time"
        map_builds._index_failed[key] = (0, wait)
        map_builds.backfill_area_indexes()
        assert len(tries) == 2 and map_builds._index_failed[key][1] == 2 * wait
        map_builds._index_failed[key] = (0, map_builds._RETRY_MOST_S)
        map_builds.backfill_area_indexes()
        assert map_builds._index_failed[key][1] == map_builds._RETRY_MOST_S, "a day at most"

        monkeypatch.setattr(address_ranges, "build_for_area", lambda bbox, cancel=None: 5)
        map_builds._index_failed[key] = (0, wait)
        map_builds.backfill_area_indexes()
        assert key not in map_builds._index_failed
        assert (map_store.area_dir(1) / "ranges.version").exists()



@pytest.mark.parametrize("code", [0, 1])
def test_an_area_built_in_a_child_has_its_places_drawn_by_the_parent(reg, monkeypatch, code):
    """The child indexes the area's places but cannot rebuild the places
    archive (a thread there dies with it), so the parent asks once it is
    done; even after a failure, which may have come after the indexing."""
    from app.services import poi_tiles
    asked = []
    monkeypatch.setattr(map_builds, "PARALLEL", True)
    monkeypatch.setattr(map_builds, "_in_child", lambda fn, *a: code)
    monkeypatch.setattr(poi_tiles, "request_rebuild", lambda *a, **kw: asked.append(1))
    reg.add(1, "queued", (-141, 0, -140, 1))
    map_builds.run(reg.rows[1])
    assert asked == [1]


class TestLostMasters:
    """What a pass of the queue does about a master archive gone from disk
    (a volume restored without it, a file removed by hand) while the areas
    built into it are still installed."""

    @pytest.fixture(autouse=True)
    def installed(self, reg, phases, monkeypatch):
        monkeypatch.setattr(map_store, "ensure_publiclands", lambda: None)
        monkeypatch.setattr(map_builds, "_remerge_failed", None)
        monkeypatch.setattr(settings, "dem_source_url", "https://dem.example/planet.pmtiles")
        reg.add(1, "installed", (-141, 0, -140, 1))
        map_store.area_dir(1).mkdir(parents=True, exist_ok=True)
        (map_store.area_dir(1) / "overlay.pmtiles").write_bytes(b"o")
        for name in (map_store.MASTER_BASEMAP, map_store.MASTER_OVERLAY,
                     map_store.MASTER_DEM, map_store.MASTER_CONTOURS):
            map_store.master_path(name).write_bytes(b"m")

    def test_lost_trails_are_merged_again_from_the_areas_own_parts(self, reg, phases):
        """Nothing noticed a missing trails archive: every area stayed
        installed with no trails or public lands on the map."""
        map_store.master_path(map_store.MASTER_OVERLAY).unlink()
        map_builds.recover_missing_masters()
        assert phases == ["rebuild_overlay"]
        assert reg.rows[1]["status"] == "installed", "nothing downloaded again"

    def test_a_merge_that_failed_is_not_tried_again_every_pass(self, reg, phases, monkeypatch):
        """The queue passes every few seconds; a merge that cannot succeed
        must not run on each of them."""
        def fail(**k):
            phases.append("rebuild_overlay")
            raise RuntimeError("disk full")
        monkeypatch.setattr(map_store, "rebuild_overlay", fail)
        map_store.master_path(map_store.MASTER_OVERLAY).unlink()
        map_builds.recover_missing_masters()
        map_builds.recover_missing_masters()
        assert phases == ["rebuild_overlay"]

    def test_lost_terrain_is_fetched_again_alone(self, reg, phases):
        """Terrain is kept nowhere else, so it is downloaded again, but only
        it: the map detail, the larger download by far, is still in place,
        and so are the trails and the contours."""
        map_store.master_path(map_store.MASTER_DEM).unlink()
        map_builds.recover_missing_masters()
        assert reg.rows[1]["status"] == "queued"
        map_builds.run(reg.rows[1])
        assert reg.rows[1]["status"] == "installed"
        assert phases == ["extract terrain", ("publish", "master_dem")]

    def test_lost_terrain_and_contours_are_both_made_again(self, reg, phases):
        map_store.master_path(map_store.MASTER_DEM).unlink()
        map_store.master_path(map_store.MASTER_CONTOURS).unlink()
        map_builds.recover_missing_masters()
        map_store.master_path(map_store.MASTER_DEM).write_bytes(b"m")  # the stand-in publish's
        map_builds.run(reg.rows[1])
        assert phases == ["extract terrain", ("publish", "master_dem"), "contours"]

    def test_an_install_with_every_master_in_place_is_left_alone(self, reg, phases):
        map_builds.recover_missing_masters()
        assert phases == []
        assert reg.rows[1]["status"] == "installed"

    def _traced_from(self, monkeypatch, first_zoom):
        """Contours whose archive starts at `first_zoom`; returns the zooms
        each trace was asked for."""
        from app.services import contour_generator
        monkeypatch.setattr(map_builds, "_low_contours_tried", False)
        monkeypatch.setattr(tile_archives, "header", lambda path: {"min_zoom": first_zoom})
        traced = []

        def build(dem, out, min_zoom=None, max_zoom=None, **k):
            traced.append((min_zoom, max_zoom))
            Path(out).write_bytes(b"c")
        monkeypatch.setattr(contour_generator, "build_contours_pmtiles", build)
        return traced

    def test_contours_traced_from_z9_gain_the_z8_level_alone(self, reg, phases, monkeypatch):
        """Contours start at z8 now; an install traced before had no z8
        tiles, and its map stayed bare there until something retraced it all,
        which takes hours on a large server. Only the missing zoom is traced,
        and merged in."""
        traced = self._traced_from(monkeypatch, 9)
        map_builds.recover_missing_masters()
        assert traced == [(8, 8)]
        assert phases == [("publish", map_store.MASTER_CONTOURS)]
        assert not map_store.master_path("contours-low").exists(), "the part is not left behind"

    def test_the_missing_contour_zooms_are_tried_once_a_process(self, reg, phases, monkeypatch):
        """The queue passes every few seconds; terrain with nothing at z8
        would be read through on each of them."""
        traced = self._traced_from(monkeypatch, 9)
        map_builds.recover_missing_masters()
        map_builds.recover_missing_masters()
        assert len(traced) == 1

    def test_the_missing_contour_zooms_show_in_the_progress_pill(self, reg, phases, monkeypatch, tmp_path):
        """The trace runs with no area downloading, so nothing showed while a
        large server traced for minutes and the map looked finished."""
        from app.services import contour_generator
        from app.services import global_download_tracker as tracker_mod
        monkeypatch.setattr(tracker_mod, "_STATE_FILE", tmp_path / "state.json")
        self._traced_from(monkeypatch, 9)
        seen = []

        def build(dem, out, progress_cb=None, **k):
            progress_cb(1, 4)
            seen.append(tracker_mod.global_download_tracker.get_state("contours"))
            Path(out).write_bytes(b"c")
        monkeypatch.setattr(contour_generator, "build_contours_pmtiles", build)
        map_builds.recover_missing_masters()
        assert seen[0]["status"] == "downloading" and seen[0]["progress"] == 25.0
        assert tracker_mod.global_download_tracker.get_state("contours")["status"] == "complete"

    def test_contours_from_z8_are_left_alone(self, reg, phases, monkeypatch):
        traced = self._traced_from(monkeypatch, 8)
        map_builds.recover_missing_masters()
        assert traced == [] and phases == []


class TestIndexesFollowTheDatabase:
    @pytest.fixture(autouse=True)
    def area(self, reg, monkeypatch):
        monkeypatch.setattr(map_builds, "_database_checked", False)
        reg.add(1, "installed", (-141, 0, -140, 1))
        map_store.area_dir(1).mkdir(parents=True, exist_ok=True)
        for name in map_builds.AREA_INDEXES:
            map_builds._index_marker(name, 1).write_text(str(map_builds.AREA_INDEXES[name][0]))

    def _start(self, monkeypatch, identity):
        monkeypatch.setattr(map_builds, "_database_checked", False)
        monkeypatch.setattr(map_builds, "_database_identity", lambda conn: identity)
        map_builds._markers_follow_database(None)

    def test_a_database_made_again_has_every_area_indexed_again(self, monkeypatch):
        """The markers sit on disk with the maps, the rows in Postgres: a
        database lost and made again under the same map files kept every
        marker, and search found nothing in any area."""
        self._start(monkeypatch, "c/1")
        self._start(monkeypatch, "c/2")
        assert not any(map_builds._index_current(n, 1) for n in map_builds.AREA_INDEXES)

    def test_the_same_database_keeps_its_markers(self, monkeypatch):
        self._start(monkeypatch, "c/1")
        self._start(monkeypatch, "c/1")
        assert all(map_builds._index_current(n, 1) for n in map_builds.AREA_INDEXES)

    def test_an_install_from_before_the_stamp_is_not_indexed_again(self, monkeypatch):
        """Its first start after the update adopts the database it finds,
        rather than re-indexing every area on every server at once."""
        self._start(monkeypatch, "c/1")
        assert all(map_builds._index_current(n, 1) for n in map_builds.AREA_INDEXES)
        assert (map_store.data_dir() / map_builds.INDEX_DATABASE).read_text() == "c/1"


def test_the_database_identity_is_read_from_postgres(db):
    """The real query, so a Postgres that refused it would show up here."""
    ident = map_builds._database_identity(db.connection())
    cluster, oid = ident.split("/")
    assert oid.isdigit() and cluster != ""
