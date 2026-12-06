# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""A running server publishes no API documentation.

/docs, /redoc and /openapi.json listed every route and its parameters to anyone
who could reach the server, signed in or not. A crawler that finds an install
reads its docs page where it would never go looking for the source, so they are
off (main.py), and the schema is built in-process for the tools that need it.
"""
import pytest


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_no_documentation_is_served(client, user, path):
    assert client.get(path).status_code == 404


def test_the_schema_is_still_built_for_the_contract_snapshot():
    """spec/openapi.json, which the phone's contract tests read, is refreshed
    from app.openapi() (spec/README.md); it must not depend on the route."""
    from app.main import app
    paths = app.openapi()["paths"]
    assert "/auth/login" in paths
    assert "/auth/check" in paths
