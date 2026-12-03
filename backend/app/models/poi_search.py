# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
from sqlalchemy import Column, Integer, BigInteger, String, Float, DateTime, Text, Index
from sqlalchemy.sql import func

from app.database import Base


class PoiSearch(Base):
    __tablename__ = "poi_search"

    id          = Column(BigInteger, primary_key=True, autoincrement=True)
    osm_id      = Column(BigInteger, nullable=True)
    gnis_id     = Column(BigInteger, nullable=True)
    name        = Column(Text, nullable=False)
    kind        = Column(String, nullable=True)
    kind_detail = Column(String, nullable=True)
    lat         = Column(Float, nullable=False)
    lng         = Column(Float, nullable=False)
    ele_ft      = Column(Float, nullable=True)
    state       = Column(String(2), nullable=True)
    county      = Column(String(100), nullable=True)
    source      = Column(String, nullable=True)
    min_zoom    = Column(Integer, default=15)
    created_at  = Column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("idx_poi_search_source", "source"),
    )
    # Two indexes used to be declared here and are deliberately gone:
    #
    #   idx_poi_search_kind      never scanned once in the lifetime of the
    #                            database, and unscannable in principle — `kind`
    #                            only ever appears in NOT IN filters.
    #   idx_poi_search_lat_lng   superseded by idx_poi_search_geo, the GiST
    #                            index over point(lng, lat) that bbox queries
    #                            actually use. A b-tree cannot answer a
    #                            containment test at all.
    #
    # They are dropped by app.main._create_postgres_indexes, which is also
    # where idx_poi_search_geo is created — GiST over an expression is not
    # expressible as a declarative Index. Left declared here as well, every
    # autogenerate would propose recreating them and every startup would drop
    # them again.


class SearchWord(Base):
    """Every word in a place's or a street's name, for correcting a search.

    A typed word is checked against this list rather than against the names
    themselves: "starbcks" is one letter from a word here, and finding that
    word in 160 thousand is a few milliseconds, where comparing the whole
    query to 1.4 million names by trigram took a third of a second and still
    missed a typo in any name of two words or more. The corrected words then
    go to the names' full-text index, which is fast.

    `folded` is the word without accents ("pinon" for "piñon"), which is what
    a query is matched on, since nobody types the accent. Rebuilt whole by
    app.services.search_words when the places or streets change.
    """
    __tablename__ = "search_words"

    word    = Column(Text, primary_key=True)
    folded  = Column(Text, nullable=False)
    # How many place names, and how many streets, carry the word: among
    # corrections equally close, the common word is the likelier meant.
    places  = Column(Integer, nullable=False, default=0)
    streets = Column(Integer, nullable=False, default=0)

    __table_args__ = (
        Index("idx_search_words_folded_trgm", "folded", postgresql_using="gin",
              postgresql_ops={"folded": "gin_trgm_ops"}),
        # Completing a half-typed word is a prefix match on `folded`.
        Index("idx_search_words_folded_prefix", "folded", postgresql_ops={"folded": "text_pattern_ops"}),
    )
