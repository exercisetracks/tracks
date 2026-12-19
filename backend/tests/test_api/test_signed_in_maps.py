# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Everything the map fetches needs a sign-in, the tiles included.

The tiles, the style, the glyphs and the icon sheet were public, because
MapLibre fetched them without credentials. Which areas a server has tiles for
is roughly where its people live, and anyone who could reach the server could
read that from a crawl of low-zoom tiles. Both clients now send their token with
every map request; Caddy asks /auth/check before it serves a tile, and the
backend's own map routes check it themselves.
"""
import pytest

from app.auth import decode_token
from app.config import settings

PASSWORD = "testpass123"


@pytest.fixture
def token(client, user):
    resp = client.post("/auth/setup", json={
        "username": "admin", "name": "Admin", "password": PASSWORD,
        "enable_garmin_sync": False})
    assert resp.status_code == 200, resp.text
    return resp.json()["access_token"]


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


class TestTheCheckCaddyAsks:
    def test_a_signed_in_request_is_let_through(self, client, token):
        resp = client.get("/auth/check", headers=_bearer(token))
        assert resp.status_code == 204
        assert resp.content == b""

    def test_a_request_without_a_token_is_refused(self, client, token):
        assert client.get("/auth/check").status_code == 401

    def test_a_token_that_is_not_ours_is_refused(self, client, token):
        assert client.get("/auth/check", headers=_bearer("not.a.token")).status_code == 401

    def test_a_signed_out_token_is_refused(self, client, token):
        """Tiles stop where the API stops: a token kept after signing out (a
        stolen copy, a phone that was handed on) must not keep drawing the map."""
        client.post("/auth/logout", headers=_bearer(token))
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 401

    def test_before_setup_the_map_still_loads(self, client, user):
        """Open mode is open everywhere until an admin has a password
        (require_auth); the tiles must not be the one thing that refuses."""
        assert client.get("/auth/check").status_code == 204


class TestTheCheckRemembers:
    """A token the full check accepted is answered from memory for its next
    tiles (app/tile_check.py): the full check put a thread-pool hop and three
    database round trips in front of every tile, and the map felt slow. These
    are what the memory must never get wrong."""

    @pytest.fixture(autouse=True)
    def fresh(self, monkeypatch):
        from app import tile_check
        tile_check._forget_all()
        monkeypatch.setattr(tile_check, "_epoch", None)
        monkeypatch.setattr(tile_check, "_epoch_read_at", float("-inf"))
        return tile_check

    def test_a_token_checked_once_is_answered_without_the_database(self, client, token, monkeypatch):
        from app.api import auth as auth_api
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 204

        def no_database(*a, **k):
            raise AssertionError("the full check ran again")
        monkeypatch.setattr(auth_api, "require_auth", no_database)
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 204

    def test_a_remembered_token_is_refused_once_signed_out(self, client, token):
        """Signing out must stop the tiles as it stops the API, remembered or not."""
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 204
        client.post("/auth/logout", headers=_bearer(token))
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 401

    def test_a_remembered_token_is_refused_after_a_password_change(self, client, token):
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 204
        resp = client.post("/users/me/password", headers=_bearer(token),
                           json={"current_password": PASSWORD, "new_password": "another-pass-456"})
        assert resp.status_code == 200, resp.text
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 401

    def test_a_sign_out_on_another_worker_is_seen_within_a_second(self, client, token, db, fresh, fake_redis):
        """Another worker's sign-out reaches this one only through Redis: a
        revocation this process never saw, and the counter moved."""
        from sqlalchemy import text
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 204
        sid = decode_token(token)["sid"]
        db.execute(text("INSERT INTO revoked_sessions (sid, expires_at) VALUES (:s, now() + interval '1 day')"),
                   {"s": sid})
        fake_redis.incr(fresh._EPOCH_KEY)
        fresh._epoch_read_at = float("-inf")   # the second has passed
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 401

    def test_nothing_is_remembered_while_redis_is_unreachable(self, client, token, monkeypatch, fresh):
        """Unable to hear of revocations, a worker must not trust its memory."""
        import redis
        from app.api import auth as auth_api
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 204

        class Down:
            def get(self, *a):
                raise redis.ConnectionError("down")
        monkeypatch.setattr(fresh, "get_redis", lambda: Down())
        fresh._epoch_read_at = float("-inf")
        ran = []
        real = auth_api.require_auth
        monkeypatch.setattr(auth_api, "require_auth", lambda *a: ran.append(1) or real(*a))
        assert client.get("/auth/check", headers=_bearer(token)).status_code == 204
        assert ran, "the full check ran"


class TestWhatTheBackendServes:
    @pytest.fixture(autouse=True)
    def assets(self, tmp_path, monkeypatch):
        """A style, a glyph range and an icon sheet on disk, so a refusal is
        the sign-in and never a missing file."""
        from app.services.sprite_builder import SHEET_FILES
        (tmp_path / "fonts" / "Noto Sans Regular").mkdir(parents=True)
        (tmp_path / "fonts" / "Noto Sans Regular" / "0-255.pbf").write_bytes(b"glyphs")
        (tmp_path / "sprite").mkdir()
        for n in SHEET_FILES:
            (tmp_path / "sprite" / n).write_bytes(b"{}" if n.endswith(".json") else b"\x89PNG")
        monkeypatch.setattr(settings, "map_data_dir", str(tmp_path))

    PATHS = ["/maps/style.json", "/fonts/Noto Sans Regular/0-255.pbf",
             "/sprite/version", "/sprite/usgs.json", "/sprite/usgs@2x.png",
             "/tiles/version"]

    @pytest.mark.parametrize("path", PATHS)
    def test_nothing_is_served_without_a_sign_in(self, client, token, path):
        assert client.get(path).status_code == 401

    @pytest.mark.parametrize("path", PATHS)
    def test_everything_is_served_with_one(self, client, token, path):
        assert client.get(path, headers=_bearer(token)).status_code == 200

    @pytest.mark.parametrize("path", PATHS[:5])
    def test_no_shared_cache_may_keep_a_copy(self, client, token, path):
        """`public` lets a cache in front of Tracks (a corporate proxy, a CDN
        someone put there) keep a response fetched with a token and hand it to
        requests without one."""
        cache = client.get(path, headers=_bearer(token)).headers.get("cache-control", "")
        assert "public" not in cache, cache


class TestTheLog:
    @staticmethod
    def _record(path, status):
        import logging
        return logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                                 ("172.18.0.2:39760", "GET", path, "1.1", status), None)

    def test_a_passed_check_is_left_out(self):
        """One per tile, dozens a screen: logged, they bury every other line."""
        from app.main import _QuietTileChecks
        quiet = _QuietTileChecks()
        assert not quiet.filter(self._record("/auth/check", 204))
        assert not quiet.filter(self._record("/auth/check?v=1a2b", 204))

    def test_a_refusal_and_everything_else_are_kept(self):
        from app.main import _QuietTileChecks
        quiet = _QuietTileChecks()
        assert quiet.filter(self._record("/auth/check", 401))
        assert quiet.filter(self._record("/auth/checkpoint", 204))
        assert quiet.filter(self._record("/activities", 200))
