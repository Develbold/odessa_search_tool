"""Curated place-enrichment lookup (M006 SC1 dataset).

``odessa_tool/data/place_enrichment.json`` maps each canonical
``place_groups`` spelling to the place's current name, coordinates, Wikipedia
reference and place type (when a confident answer exists).  This module is
the one production consumer: it loads the dataset into a lookup keyed by the
pinned ``place_key`` form (NFC normalization, casefold and whitespace
collapse -- the E2 contract ``tests/test_place_enrichment.py`` pins), so the
GEDCOM writer can enrich a ``PLAC`` value with ``MAP/LATI/LONG`` and a
current-name note.

The dataset is data only: nothing here touches the network, and a place with
no confident answer (a canonical-only row, or a spelling not in the dataset)
yields ``None`` -- honest absence, never a fabricated coordinate or a
duplicated name.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

_ENRICHMENT_PATH = resources.files("odessa_tool") / "data" / "place_enrichment.json"


def place_key(name: str) -> str:
    """NFC normalization, casefold and whitespace collapse (E2).

    The same pinned form ``tests/test_place_enrichment.py`` uses to prove
    every ``place_groups`` spelling resolves to at most one dataset row, so
    a stored place (already the group's first spelling verbatim) and any
    variant spelling of the same group all look up the same enrichment.
    """
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def _format_coordinate(value: str, positive: str, negative: str) -> str:
    """Prefix a decimal coordinate with its cardinal direction.

    GEDCOM 5.5.1 ``LATI``/``LONG`` are decimal degrees prefixed with one of
    the four cardinal letters (N/S/E/W); the dataset stores signed decimals
    with no prefix.  String-based so the dataset's exact digits survive
    without a float round-trip.
    """
    value = value.strip()
    if value.startswith("-"):
        return f"{negative}{value[1:]}"
    if value.startswith("+"):
        return f"{positive}{value[1:]}"
    return f"{positive}{value}"


@dataclass(frozen=True)
class PlaceEnrichment:
    """The enrichment fields a PLAC value may carry."""

    current_name: str | None = None
    lat: str | None = None
    long: str | None = None

    def latitude(self) -> str | None:
        if self.lat is None:
            return None
        return _format_coordinate(self.lat, "N", "S")

    def longitude(self) -> str | None:
        if self.long is None:
            return None
        return _format_coordinate(self.long, "E", "W")


@lru_cache(maxsize=1)
def _load_enrichment() -> dict[str, dict]:
    with _ENRICHMENT_PATH.open(encoding="utf-8") as fh:
        data = json.load(fh)
    return {place_key(row["canonical"]): row for row in data["places"]}


def enrichment_for(place: str) -> PlaceEnrichment | None:
    """Return the enrichment for a canonical place spelling, or ``None``.

    A place that names no confident enrichment (current name or coordinates)
    yields ``None`` so the GEDCOM writer adds nothing rather than a bare
    ``MAP`` or an empty note.
    """
    if not place:
        return None
    row = _load_enrichment().get(place_key(place))
    if row is None:
        return None
    current_name = row.get("current_name")
    lat = row.get("lat")
    long = row.get("long")
    if not (current_name or lat or long):
        return None
    return PlaceEnrichment(current_name=current_name, lat=lat, long=long)
