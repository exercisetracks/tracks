# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The famous long trails of Europe.

To add one: put a `Trail(...)` line at the end of `TRAILS` below, then follow
README.md beside this file (look up its OSM ids, run the tests). Every field
is explained in model.py. A trail that crosses regions goes in the one where
it starts.
"""

from __future__ import annotations

from app.services.long_trails.model import Trail

# Roughly where this region's trails lie: (west, south, east, north). Only a
# check (the tests): a trail's box outside it was almost always written
# latitude first, or with a western longitude missing its minus sign.
BOUNDS = (-32.0, 34.0, 60.0, 82.0)


TRAILS: tuple[Trail, ...] = (
    Trail("tmb", "Tour du Mont Blanc", r"Tour du Mont.?Blanc", (6.5, 45.5, 7.3, 46.2), "TMB", "#c0392b"),
    Trail("gr20", "GR20", r"GR ?20([^0-9]|$)", (8.4, 41.3, 9.6, 42.8), "GR20", "#6c3483"),
    Trail("gr10", "GR10", r"GR ?10([^0-9]|$)", (-2.0, 42.3, 3.3, 43.5), "GR10", "#1f8a8a"),
    Trail("gr11", "Senda Pirenaica (GR11)", r"GR ?11([^0-9]|$)|Senda Pirenaica", (-2.0, 42.1, 3.5, 43.3), "GR11", "#b9770e"),
    Trail("haute", "Haute Route", r"Haute Route", (6.8, 45.7, 8.2, 46.4), "HR", "#922b21"),
    Trail("camino", "Camino de Santiago", r"Camino de Santiago|Camino Franc|Way of Saint James|Jakobsweg",
          (-9.3, 38.2, -0.3, 43.9), "CAM", "#d4ac0d"),
    Trail("whw", "West Highland Way", r"West Highland Way", (-5.3, 55.8, -4.2, 57.0), "WHW", "#196f3d"),
    Trail("pw", "Pennine Way", r"Pennine Way", (-2.7, 53.2, -1.7, 55.7), "PW", "#7d6608"),
    Trail("swcp", "South West Coast Path", r"South West Coast Path", (-6.5, 49.8, -2.1, 51.4), "SWCP", "#1a5276"),
    Trail("kungs", "Kungsleden", r"Kungsleden", (12.0, 65.5, 21.0, 69.2), "KL", "#5499c7"),
    Trail("laug", "Laugavegur", r"Laugavegur", (-19.7, 63.5, -18.6, 64.4), "LV", "#a93226"),
    Trail("av1", "Alta Via 1", r"Alta Via 1([^0-9]|$)", (11.6, 46.1, 12.6, 46.8), "AV1", "#6e2c00"),
    Trail("gr5", "GR5 (Grande Traversée des Alpes)", r"GR ?5([^0-9]|$)|Grande Travers.e des Alpes",
          (5.8, 43.6, 7.6, 46.5), "GR5", "#2e86c1"),
    Trail("cwt", "Cape Wrath Trail", r"Cape Wrath Trail", (-5.7, 56.6, -4.6, 58.8), "CWT", "#515a5a"),
    Trail("c2cuk", "Coast to Coast", r"Coast to Coast", (-3.8, 54.2, -0.4, 54.8), "C2C", "#196f3d"),
    Trail("norte", "Camino del Norte", r"Camino del Norte", (-9.3, 43.0, -1.3, 43.7), "NOR", "#d4ac0d"),
    Trail("vicentina", "Rota Vicentina", r"Rota Vicentina|Fishermen's Trail", (-9.1, 36.9, -8.3, 38.2), "RV", "#ca6f1e"),
    Trail("rennsteig", "Rennsteig", r"^Rennsteig", (10.0, 50.2, 11.7, 51.0), "RS"),
    Trail("malerweg", "Malerweg", r"^Malerweg", (13.8, 50.8, 14.4, 51.0), "MW"),
    Trail("rheinsteig", "Rheinsteig", r"^Rheinsteig", (7.0, 49.9, 8.3, 50.8), "RHS"),
    Trail("goldsteig", "Goldsteig", r"^Goldsteig", (11.8, 48.5, 13.9, 50.0), "GS"),
    Trail("eifelsteig", "Eifelsteig", r"^Eifelsteig", (6.0, 49.7, 7.0, 50.8), "ES"),
    Trail("westweg", "Westweg", r"^Westweg", (7.5, 47.5, 8.7, 48.95), "WW"),
    Trail("offa", "Offa's Dyke Path", r"^Offa.s Dyke", (-3.4, 51.5, -2.6, 53.4), "ODP"),
    Trail("hadrian", "Hadrian's Wall Path", r"^Hadrian.s Wall", (-3.3, 54.8, -1.5, 55.1), "HWP"),
    Trail("cotswold", "Cotswold Way", r"^Cotswold Way", (-2.5, 51.3, -1.7, 52.1), "CW"),
    Trail("sdw", "South Downs Way", r"^South Downs Way", (-1.4, 50.7, 0.3, 51.1), "SDW"),
    Trail("thames", "Thames Path", r"^Thames Path", (-2.1, 51.4, 0.1, 51.8), "TP"),
    Trail("pcp", "Pembrokeshire Coast Path", r"^Pembrokeshire Coast", (-5.4, 51.6, -4.6, 52.2), "PCP"),
    Trail("wcp", "Wales Coast Path", r"^Wales Coast Path", (-5.4, 51.3, -2.6, 53.5), "WCP"),
    Trail("suw", "Southern Upland Way", r"^Southern Upland Way", (-5.2, 54.8, -2.0, 55.9), "SUW"),
    Trail("speyside", "Speyside Way", r"^Speyside Way", (-4.0, 57.0, -2.9, 57.7), "SW"),
    Trail("ggw", "Great Glen Way", r"^Great Glen Way", (-5.2, 56.7, -4.1, 57.6), "GGW"),
    Trail("wicklow", "Wicklow Way", r"^Wicklow Way", (-6.7, 52.6, -6.1, 53.3), "WKW"),
    Trail("hrp", "Haute Randonnée Pyrénéenne", r"^Haute Randonn.e Pyr|^HRP( |$)", (-1.8, 42.3, 3.3, 43.4), "HRP"),
    Trail("gr54", "Tour de l'Oisans (GR54)", r"^GR ?54( |$)|Tour de l.Oisans", (5.9, 44.6, 6.6, 45.1), "GR54"),
    Trail("gr70", "Chemin de Stevenson (GR70)", r"^GR ?70( |$)|Chemin de Stevenson", (2.8, 43.9, 4.1, 45.1), "GR70"),
    Trail("gr221", "Ruta de Pedra en Sec (GR221)", r"^GR ?221|Ruta de Pedra en Sec", (2.3, 39.5, 3.2, 39.95), "GR221"),
    Trail("francigena", "Via Francigena", r"^Via Francigena", (1.5, 41.8, 12.6, 51.3), "VF"),
    Trail("portugues", "Camino Portugués", r"^Camino Portugu|^Caminho Portugu", (-9.3, 38.6, -8.2, 42.9), "CP"),
    Trail("algarviana", "Via Algarviana", r"^Via Algarviana", (-9.0, 37.0, -7.4, 37.5), "VA"),
    Trail("tst", "Trans Swiss Trail", r"^Trans Swiss Trail", (5.9, 45.8, 9.0, 47.5), "TST"),
    Trail("adlerweg", "Adlerweg", r"^Adlerweg|Eagle Walk", (10.1, 46.8, 12.9, 47.7), "AW"),
    Trail("lechweg", "Lechweg", r"^Lechweg", (10.0, 47.1, 10.8, 47.6), "LW"),
    Trail("padjelanta", "Padjelantaleden", r"^Padjelantaleden", (16.0, 66.9, 18.5, 67.9), "PL"),
    Trail("nordkalott", "Nordkalottleden", r"^Nordkalottleden|^Nordkalottruta|Arctic Trail", (16.0, 66.9, 22.0, 69.4), "NKL"),
    Trail("bergslagsleden", "Bergslagsleden", r"^Bergslagsleden", (14.0, 58.8, 15.6, 60.3), "BL"),
    Trail("skaneleden", "Skåneleden", r"^Skåneleden", (12.4, 55.3, 14.6, 56.5), "SL"),
    Trail("hoga-kusten", "Höga Kustenleden", r"^Höga Kusten", (17.8, 62.6, 19.0, 63.4), "HKL"),
    Trail("carian", "Carian Trail", r"^Carian Trail|Karia Yolu", (27.3, 36.6, 28.4, 37.3), "KY"),
    Trail("transcaucasian", "Transcaucasian Trail", r"^Transcaucasian", (39.0, 38.8, 49.0, 43.6), "TCT"),
)
