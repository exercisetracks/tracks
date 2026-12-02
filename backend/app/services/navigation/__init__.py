# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Navigation: directions between stops, for each mode, with expected times.

The plan of record is docs/navigation-plan.md. `steps` turns BRouter's answer
into the directions document both the server and the phone produce;
`directions` asks the server's BRouter for one.
"""
