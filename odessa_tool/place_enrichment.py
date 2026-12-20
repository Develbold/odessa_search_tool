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
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from importlib import resources

_ENRICHMENT_PATH = resources.files("odessa_tool") / "data" / "place_enrichment.json"

# GEDCOM 5.5.1 declares ``LATI``/``LONG`` as ``{Size=5:8}``: the emitted
# value (cardinal + degrees + decimal) must stay within 8 characters, so the
# dataset's full-precision strings ("N46.07722222", 12 chars) are rounded
# to 4 places ("N46.0772") -- ~11 m, far finer than a village lookup needs.
_COORDINATE_PLACES = 4


def place_key(name: str) -> str:
    """NFC normalization, casefold and whitespace collapse (E2).

    The same pinned form ``tests/test_place_enrichment.py`` uses to prove
    every ``place_groups`` spelling resolves to at most one dataset row, so
    a stored place (already the group's first spelling verbatim) and any
    variant spelling of the same group all look up the same enrichment.
    """
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def _round_coordinate(value: str) -> str:
    """Round a sign-less decimal string to at most ``_COORDINATE_PLACES``.

    Values already within the cap pass through unchanged (no zero padding,
    so ``"46.5"`` stays ``"46.5"``, never ``"46.5000"``).  ``Decimal``
    quantizes exactly -- no float round-trip.
    """
    value = value.strip()
    if "." not in value:
        return value
    _, frac_part = value.split(".", 1)
    if len(frac_part) <= _COORDINATE_PLACES:
        return value
    quant = Decimal("0." + "0" * (_COORDINATE_PLACES - 1) + "1")
    return str(Decimal(value).quantize(quant, rounding=ROUND_HALF_UP))


def _format_coordinate(value: str, positive: str, negative: str) -> str:
    """Prefix a rounded decimal coordinate with its cardinal direction.

    GEDCOM 5.5.1 ``LATI``/``LONG`` are decimal degrees prefixed with one of
    the four cardinal letters (N/S/E/W); the dataset stores signed decimals
    with no prefix.  The decimal part is rounded to
    ``_COORDINATE_PLACES`` so the emitted value conforms to the standard's
    ``{Size=5:8}`` element size.
    """
    value = value.strip()
    is_negative = value.startswith("-")
    if value.startswith("-") or value.startswith("+"):
        value = value[1:]
    cardinal = negative if is_negative else positive
    return f"{cardinal}{_round_coordinate(value)}"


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


def _optional_str(value: object, field: str) -> str | None:
    """A curated-dataset field must be a string or absent -- anything else
    is a malformed dataset row and fails here as a checkable ``ValueError``
    rather than an ``AttributeError`` deep inside the GEDCOM writer."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"place_enrichment.json {field} is not a string: {value!r}")
    return value


@lru_cache(maxsize=1)
def _load_enrichment() -> dict[str, PlaceEnrichment]:
    with _ENRICHMENT_PATH.open(encoding="utf-8") as fh:
        data = json.load(fh)
    rows: dict[str, PlaceEnrichment] = {}
    for row in data["places"]:
        canonical = _optional_str(row.get("canonical"), "canonical")
        if not canonical:
            raise ValueError("place_enrichment.json row has no canonical")
        rows[place_key(canonical)] = PlaceEnrichment(
            current_name=_optional_str(row.get("current_name"), "current_name"),
            lat=_optional_str(row.get("lat"), "lat"),
            long=_optional_str(row.get("long"), "long"),
        )
    return rows


def enrichment_for(place: str) -> PlaceEnrichment | None:
    """Return the enrichment for a canonical place spelling, or ``None``.

    A place that names no confident enrichment (current name or coordinates)
    yields ``None`` so the GEDCOM writer adds nothing rather than a bare
    ``MAP`` or an empty note.
    """
    if not place:
        return None
    enrichment = _load_enrichment().get(place_key(place))
    if enrichment is None:
        return None
    if not (enrichment.current_name or enrichment.lat or enrichment.long):
        return None
    return enrichment
