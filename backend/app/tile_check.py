# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The sign-in check Caddy asks before every map tile, made cheap.

Caddy asks `/auth/check` before each tile (caddy/Caddyfile, `signed-in`), and
the map asks for dozens of tiles at a time. Done as `require_auth` alone, each
check was a hop into the thread pool and three database round trips (the
pool's pre-ping, the user, the revoked sessions), and measured a tile at
6-12 ms through Caddy against 0.7 ms from the tile server alone, worse while
the backend was busy with anything else: the map drew as fast as ever, and its
tiles arrived slowly. So a token the full check has accepted is remembered,
and its next tiles are answered here, in the event loop, with no database.

**Security.** What is remembered is only "this token passed `require_auth`",
and only while nothing that could revoke a token has happened since:

- Remembered for at most `REMEMBER_S`, and never past the token's own expiry.
- Anything that revokes a token (a sign-out's revoked session, a password
  change's `tokens_valid_after`, a deleted account) is seen at the database
  (`_note_revocations`, a session event, so no call site can forget it). Once
  it commits, this process forgets everything at once, and every other worker
  within `EPOCH_EVERY_S`, through a counter in Redis that each reads at most
  that often. A signed-out token can draw tiles for about a second more from
  another worker; the API itself refuses it at once, as before.
- Redis unreachable means nothing is remembered: every check is the full one.
- Before setup nothing is remembered either: `require_auth` is open then, and
  nothing about a token is learnt.

Tokens are kept as their SHA-256, in memory only, and the table is bounded.
"""

from __future__ import annotations

import hashlib
import threading
import time

import redis
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.services.redis_client import get_redis

REMEMBER_S = 30.0
EPOCH_EVERY_S = 1.0
MAX_REMEMBERED = 4096
_EPOCH_KEY = "tracks:auth_revocations"

_lock = threading.Lock()
_remembered: dict[str, float] = {}   # sha256(token) -> monotonic deadline
# Bumped whenever the table is emptied, so an answer worked out before a
# revocation is not stored after it (remember()).
_generation = 0
_epoch: bytes | None = None
_epoch_read_at = float("-inf")


def _key(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _forget_all() -> None:
    global _generation
    with _lock:
        _remembered.clear()
        _generation += 1


def generation() -> int:
    return _generation


def _epoch_current() -> bool:
    """Whether the remembered answers can be trusted: the shared revocation
    counter was read within EPOCH_EVERY_S, and the table emptied if it moved."""
    global _epoch, _epoch_read_at
    now = time.monotonic()
    if now - _epoch_read_at < EPOCH_EVERY_S:
        return True
    try:
        epoch = get_redis().get(_EPOCH_KEY)
    except redis.RedisError:
        _forget_all()
        _epoch_read_at = float("-inf")
        return False
    if epoch != _epoch:
        _forget_all()
        _epoch = epoch
    _epoch_read_at = now
    return True


def accepted(token: str) -> bool:
    """Whether the full check accepted `token` recently enough to answer now."""
    if not _epoch_current():
        return False
    key = _key(token)
    deadline = _remembered.get(key)
    if deadline is None:
        return False
    if time.monotonic() >= deadline:
        _remembered.pop(key, None)
        return False
    return True


def remember(token: str, expires_at: float | None, since_generation: int) -> None:
    """Remember that the full check accepted `token`. `expires_at` is its
    `exp` (epoch seconds); `since_generation` what generation() was before the
    check began, so an answer from before a revocation is dropped."""
    now = time.monotonic()
    deadline = now + REMEMBER_S
    if expires_at is not None:
        deadline = min(deadline, now + (expires_at - time.time()))
    if deadline <= now:
        return
    with _lock:
        if _generation != since_generation:
            return
        if len(_remembered) >= MAX_REMEMBERED:
            _remembered.clear()
        _remembered[_key(token)] = deadline


def note_revocation() -> None:
    """Forget here at once, and tell the other workers through Redis."""
    _forget_all()
    try:
        get_redis().incr(_EPOCH_KEY)
    except redis.RedisError:
        # The others then keep what they remember for up to REMEMBER_S; they
        # stop remembering at all while they cannot read the counter either.
        pass


# What revokes a token, as require_auth sees it: a revoked session id, a
# password change's cutoff, the account gone. Noted at flush, acted on at
# commit, so a rolled-back change revokes nothing and a check in between cannot
# remember the state from before it (the database still answers "live" until
# the commit).
_FLAG = "tracks_tokens_revoked"


@event.listens_for(Session, "after_flush")
def _note_revocations(session, _ctx) -> None:
    from app.models.activity import User
    from app.models.refresh_tokens import RevokedSession
    from sqlalchemy import inspect

    if (any(isinstance(o, RevokedSession) for o in session.new)
            or any(isinstance(o, User) for o in session.deleted)
            or any(isinstance(o, (User, RevokedSession)) and _changed(o, inspect)
                   for o in session.dirty)):
        session.info[_FLAG] = True


def _changed(obj, inspect) -> bool:
    attrs = inspect(obj).attrs
    names = ("tokens_valid_after",) if hasattr(obj, "tokens_valid_after") else ("expires_at",)
    return any(attrs[n].history.has_changes() for n in names if n in attrs)


@event.listens_for(Session, "after_commit")
def _revoke_after_commit(session) -> None:
    if session.info.pop(_FLAG, False):
        note_revocation()


@event.listens_for(Session, "after_soft_rollback")
def _forget_flag(session, _previous) -> None:
    session.info.pop(_FLAG, None)
