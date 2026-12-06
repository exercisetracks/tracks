# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Street junctions — the corners you can ask for by name.

"Maple and Cedar" is a question a gazetteer of points cannot answer: a street
is a line, a corner is where two of them cross, and `poi_search` holds one
representative point per street, usually somewhere near its middle.

What makes this cheap is a property of how OSM is built rather than any
geometry: where two roads meet, they *share a node*. So a junction is not
something to compute by intersecting lines — it is a node that appears in two
differently-named ways, and finding one is an array lookup.

Only nodes carrying at least two distinct street names are stored. The
overwhelming majority of nodes in a road network are just shape points on a
single way, and keeping them would multiply this table by a hundred for no
question anybody asks.
"""

from sqlalchemy import BigInteger, Column, Float, Index, Integer, String
from sqlalchemy.dialects.postgresql import ARRAY

from app.database import Base


class StreetJunction(Base):
    __tablename__ = "street_junctions"

    # The OSM node id, kept as the primary key so a re-import of the same
    # region updates rows in place instead of duplicating every corner.
    id = Column(BigInteger, primary_key=True, autoincrement=False)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)

    # Display names, as OSM spells them: ["Maple Street", "North Broadway"].
    names = Column(ARRAY(String), nullable=False)

    # The same names reduced to searchable words — lower-cased, with the street
    # type dropped, so "Maple Street" is found by "maple" and "Maple St" alike.
    # Directionals are kept, because "North Broadway" and "South Broadway" are
    # genuinely different streets; a query for plain "broadway" still matches
    # either, since containment only asks for the words it was given.
    tokens = Column(ARRAY(String), nullable=False)

    __table_args__ = (
        # The lookup is "which junction has both of these words", which is an
        # array containment test — GIN is the index for it.
        Index("idx_street_junctions_tokens", "tokens", postgresql_using="gin"),
    )


class StreetAddress(Base):
    """A house number on a street, for "123 Maple Street".

    One row per mapped address in a downloaded area — a house's node or its
    building's outline — read from the addresses file kept beside each
    extract (app.services.street_addresses). Numbers nobody mapped are
    estimated at search time between their neighbours on the same street,
    so they are never stored.
    """
    __tablename__ = "street_addresses"

    # The OSM element, as id × 2 + (0 for a node, 1 for a way): nodes and ways
    # number independently, and a rebuild must update a row, not add a second.
    id = Column(BigInteger, primary_key=True, autoincrement=False)
    # As tagged: "123", "123A", "12-14".
    number = Column(String, nullable=False)
    # Its leading whole number (123 for "123A"), what an estimate between
    # neighbours is worked from; null when the tag starts with no digits.
    number_value = Column(Integer, nullable=True)
    # addr:street, or addr:place where a rural address names no street.
    street = Column(String, nullable=False)
    # The street reduced as street corners are (routes/poi/streets.street_tokens),
    # so "Maple St" and "Maple Street" find the same houses.
    tokens = Column(ARRAY(String), nullable=False)
    city = Column(String, nullable=True)
    postcode = Column(String, nullable=True)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)

    __table_args__ = (
        Index("idx_street_addresses_tokens", "tokens", postgresql_using="gin"),
    )


class AddressRange(Base):
    """A block of a US street and the house numbers along either side of it.

    From the Census Bureau's address ranges, for the counties a downloaded
    area touches (app.services.address_ranges). Where no house is mapped near
    a number, search places it along the block whose range holds it.
    """
    __tablename__ = "address_ranges"

    # No identity outside this table. The Census Bureau's own edge id repeats:
    # a block's alternate names, and the several ranges one side may carry,
    # are records of their own. An area's rows are replaced whole on a
    # rebuild, never updated in place.
    id = Column(BigInteger, primary_key=True)
    # As the Census Bureau writes it: "Co Rd 1 S", "Keenland Cmn".
    street = Column(String, nullable=False)
    # street_tokens of it: ["co", "1", "s"]. The abbreviations are matched to
    # what people type at search time (streets.word_options), so these stay
    # the name's own words.
    tokens = Column(ARRAY(String), nullable=False)
    # Each side's numbers. `from` is the number at the line's first point and
    # `to` the one at its last; either may be the larger. Null for a side
    # with no numbers.
    left_from = Column(Integer, nullable=True)
    left_to = Column(Integer, nullable=True)
    right_from = Column(Integer, nullable=True)
    right_to = Column(Integer, nullable=True)
    # O (odd), E (even) or B (both), as the Census Bureau records it; null
    # where it records none.
    left_parity = Column(String(1), nullable=True)
    right_parity = Column(String(1), nullable=True)
    left_zip = Column(String, nullable=True)
    right_zip = Column(String, nullable=True)
    # The block's line, as an encoded polyline at five decimal places.
    line = Column(String, nullable=False)
    # The point halfway along the line: which area the row belongs to.
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)

    __table_args__ = (
        Index("idx_address_ranges_tokens", "tokens", postgresql_using="gin"),
    )
