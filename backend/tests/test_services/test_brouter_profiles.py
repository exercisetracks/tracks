# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Every navigation mode has a profile the server and the phone both have.

Reads the real profile directory (the brouter image's, mounted from
brouter/profiles/ in the development stack), so a mode added without its file,
or a file left out of what phones are sent, fails here rather than as a mode
that cannot route.
"""
import pytest

from app.services import brouter_downloader

BUNDLED = brouter_downloader.TRACKS_PROFILES_DIR

pytestmark = pytest.mark.skipif(not BUNDLED.is_dir(), reason="no BRouter profile directory here")


def test_every_mode_routes_with_a_profile_phones_are_sent():
    for mode, name in brouter_downloader.NAVIGATION_PROFILES.items():
        assert name in brouter_downloader.OFFLINE_PROFILES, mode


def test_every_profile_of_tracks_own_is_in_the_image():
    for name in brouter_downloader.NAVIGATION_PROFILES.values():
        if name.startswith("tracks-"):
            assert (BUNDLED / name).is_file(), name


def test_each_profile_of_tracks_own_says_what_it_changed():
    """They are the release's profiles with edits; the header names the base
    and the edited lines are marked, so the next BRouter upgrade can redo them."""
    for name in brouter_downloader.NAVIGATION_PROFILES.values():
        if not name.startswith("tracks-"):
            continue
        text = (BUNDLED / name).read_text()
        assert "BRouter 1.7.10" in text.splitlines()[0], name
        assert text.count("Tracks:") >= 2, name
