# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The famous long trails, one file per region. Start with README.md here.

`REGIONS` is the order the regions are read in. It matters: a route is drawn
as the first trail whose pattern takes its name, so a new region goes at the
end, and trail_registry joins them in this order into the one `TRAILS`.
"""

from app.services.long_trails import africa, asia, europe, north_america, oceania, south_america

REGIONS = (north_america, europe, asia, oceania, south_america, africa)
