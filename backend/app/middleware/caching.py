# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Cache-Control header middleware for static map assets.

go-pmtiles serve does not set Cache-Control headers. This middleware
injects appropriate caching headers for response types from the Python
backend (fonts). Sprites set their own: see app.routes.sprite.

Plain ASGI rather than Starlette's BaseHTTPMiddleware: that one runs every
request through an extra task and stream pair, and every request pays for it,
the sign-in check Caddy asks before each map tile (dozens a screen) above all.
This only touches the headers of the two kinds of response it names.
"""

from starlette.datastructures import MutableHeaders

# Private: glyphs are fetched with a sign-in (main.py), and a shared cache
# must not answer requests that carry none.
_FONTS = "private, max-age=31536000, immutable"
# Map-icon POIs for a bbox+zoom. The exact same URL recurs constantly (button
# zoom round-trips, zoom-out-and-back), and the data only changes on a region
# download — a short private cache turns those repeats into browser-cache hits
# instead of Postgres queries.
_POI_FEATURES = "private, max-age=60"


class CacheControlMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if path.startswith("/fonts/"):
            value = _FONTS
        elif path.startswith("/maps/poi/features"):
            value = _POI_FEATURES
        else:
            return await self.app(scope, receive, send)

        async def send_with_header(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = value
            await send(message)

        await self.app(scope, receive, send_with_header)
