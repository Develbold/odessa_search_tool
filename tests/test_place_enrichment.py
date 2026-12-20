"""Contract tests for the curated place-enrichment dataset (M006 SC1).

`odessa_tool/data/place_enrichment.json` is the static mapping from a
canonical `place_groups` spelling to the place's current name, coordinates,
Wikipedia reference and place type, with a per-row provenance record. The
suite pins the three dataset contracts the milestone's edge rulings name:

* E1 -- unconfirmed fields are OMITTED, never null/empty placeholders, and
  every row carries a provenance record in the dataset format;
* E2 -- canonical spellings compare under the pinned key form -- NFC
  normalization, casefold and whitespace collapse, pinned by `place_key` in
  this file;
* E3 -- one row per canonical spelling group, keyed by the group's
  first-listed spelling verbatim, so no variant gets its own duplicate row.

The dataset is data only: the tests read it and `name_variants.json` from
disk and never touch the network.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / "odessa_tool" / "data"
ENRICHMENT_PATH = DATA_DIR / "place_enrichment.json"
VARIANTS_PATH = DATA_DIR / "name_variants.json"

#: The Gramps ``PlaceType`` names this dataset may assert.
PLACE_TYPES = frozenset(
    {"Building", "City", "County", "Country", "Department", "District", "Farm",
     "Hamlet", "Locality", "Municipality", "Neighborhood", "Number", "Province",
     "Region", "State", "Street", "Town", "Unknown", "Village"}
)

#: ``"<source record>; accessed YYYY-MM-DD"`` -- the per-row provenance shape.
PROVENANCE_RE = re.compile(r"^\S.*; accessed \d{4}-\d{2}-\d{2}$", re.DOTALL)

COORD_RE = re.compile(r"^-?\d+(?:\.\d{1,8})?$")

OPTIONAL_FIELDS = ("current_name", "lat", "long", "wikipedia", "place_type")


def place_key(name: str) -> str:
    """NFC normalization, casefold and whitespace collapse (E2)."""
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def load_dataset() -> dict:
    with ENRICHMENT_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def load_groups() -> list[list[str]]:
    with VARIANTS_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)["place_groups"]


def rows() -> list[dict]:
    return load_dataset()["places"]


def test_dataset_is_one_row_per_place_group() -> None:
    """Exactly one row per group, keyed by the first-listed spelling verbatim."""
    groups = load_groups()
    dataset = rows()
    assert len(dataset) == len(groups) == 359
    by_key: dict[str, dict] = {}
    for row in dataset:
        key = place_key(row["canonical"])
        assert key not in by_key, f"duplicate canonical row: {row['canonical']!r}"
        by_key[key] = row
    for group in groups:
        canonical = group[0]
        key = place_key(canonical)
        assert key in by_key, f"no row for group canonical {canonical!r}"
        assert by_key[key]["canonical"] == canonical, (
            f"row key must be the group's first spelling verbatim: {canonical!r}"
        )


def test_every_group_resolves_to_at_most_one_row() -> None:
    """E3: variant spellings of one group never get duplicate rows."""
    groups = load_groups()
    dataset = rows()
    by_key = {place_key(row["canonical"]): row for row in dataset}
    for group in groups:
        matches = [
            row for row in dataset
            if place_key(row["canonical"]) in {place_key(spelling) for spelling in group}
        ]
        assert len(matches) == 1, (
            f"group {group[0]!r} must resolve to exactly one row, got {len(matches)}"
        )
        for spelling in group[1:]:
            row = by_key.get(place_key(spelling))
            assert row is None or row is matches[0], (
                f"variant spelling {spelling!r} must not resolve to a separate row"
            )


def test_canonical_form_is_nfc_casefold_whitespace() -> None:
    """E2: the dataset keys and the group keys compare under the pinned form."""
    groups = load_groups()
    dataset = rows()
    keys = [place_key(row["canonical"]) for row in dataset]
    assert len(keys) == len(set(keys))
    assert all(unicodedata.normalize("NFC", row["canonical"]) == row["canonical"] for row in dataset)
    for group in groups:
        assert place_key(group[0]) in set(keys)
    # The pinned form collapses only NFC/case/whitespace differences.
    sample = "  Neu   Arcis "
    assert place_key(sample) == place_key("neu arcis")
    assert place_key("Café") != place_key("Cafe")


def test_optional_fields_are_omitted_not_placeholders() -> None:
    """E1: absent data is an absent key; present data is a real value."""
    for row in rows():
        assert row.get("canonical"), row
        assert set(row) <= {"canonical", "provenance", *OPTIONAL_FIELDS}, row
        for field in OPTIONAL_FIELDS:
            assert field not in row or (isinstance(row[field], str) and row[field].strip()), (
                f"{row['canonical']!r} has an empty or null {field!r} placeholder"
            )


def test_provenance_format_is_per_row_source_record() -> None:
    """E1: every row names its source record and the access date."""
    for row in rows():
        provenance = row.get("provenance")
        assert isinstance(provenance, str) and provenance.strip(), row["canonical"]
        assert PROVENANCE_RE.match(provenance), (
            f"{row['canonical']!r} provenance must be '<source record>; accessed YYYY-MM-DD'"
        )
        assert any(token in provenance for token in
                   ("Wikidata", "Wikipedia", "village_names_review", "no unambiguous match"))


def test_confirmed_fields_carry_plausible_values() -> None:
    """Coordinates are paired in-range decimal strings, references are
    ``https://`` Wikipedia URLs, and place types are known Gramps names."""
    for row in rows():
        if "lat" in row:
            assert COORD_RE.match(row["lat"]), row
            assert -90 <= float(row["lat"]) <= 90, row
        if "long" in row:
            assert COORD_RE.match(row["long"]), row
            assert -180 <= float(row["long"]) <= 180, row
        assert ("lat" in row) == ("long" in row), row
        if "wikipedia" in row:
            assert row["wikipedia"].startswith("https://"), row
            assert "wikipedia.org/" in row["wikipedia"], row
        if "place_type" in row:
            assert row["place_type"] in PLACE_TYPES, row


def test_unconfirmed_rows_exist_and_keep_their_provenance() -> None:
    """E1's held-out case: a group with no confident answer keeps a bare row."""
    bare = [row for row in rows() if set(row) == {"canonical", "provenance"}]
    assert bare, "the dataset must keep rows for groups with no confident answer"
    assert all("no unambiguous match" in row["provenance"] for row in bare)


def test_enriched_rows_carry_the_resolved_fields() -> None:
    """The dataset actually carries sourced enrichment, not only bare rows."""
    enriched = [row for row in rows() if row.get("current_name")]
    assert len(enriched) >= 100
    assert all("Wikidata" in row["provenance"] for row in enriched)


# ---------------------------------------------------------------------------
# Lookup module (odessa_tool.place_enrichment) -- the GEDCOM writer's consumer
# ---------------------------------------------------------------------------

def test_lookup_resolves_a_canonical_spelling_to_coordinates_and_current_name() -> None:
    from odessa_tool.place_enrichment import enrichment_for

    row = enrichment_for("Neu Arcis")
    assert row is not None
    assert row.current_name == "Vyshniaky"
    assert row.latitude() == "N46.0772"
    assert row.longitude() == "E29.5006"


def test_lookup_resolves_a_variant_spelling_to_the_same_row() -> None:
    from odessa_tool.place_enrichment import enrichment_for

    # The E2 key form collapses case and whitespace differences (not
    # spelling differences -- those are resolved to the canonical spelling
    # by ``canonical_place``, the group's first-listed spelling, in the
    # merge paths; ``normalize_place`` only yields the comparison form,
    # never the exported spelling).
    canonical = enrichment_for("Neu Arcis")
    assert enrichment_for("neu arcis") == canonical
    assert enrichment_for("  Neu   Arcis  ") == canonical


def test_lookup_returns_none_for_unresolved_or_unenriched_places() -> None:
    from odessa_tool.place_enrichment import enrichment_for

    # Not in the dataset.
    assert enrichment_for("Not A Place") is None
    # An empty place is honest absence, never a lookup error.
    assert enrichment_for("") is None


def test_coordinates_are_cardinal_prefixed_decimal() -> None:
    from odessa_tool.place_enrichment import PlaceEnrichment

    row = PlaceEnrichment(lat="-46.5", long="+29.5")
    assert row.latitude() == "S46.5"
    assert row.longitude() == "E29.5"
    # A coordinate-less row reports None rather than a fabricated MAP pair.
    assert PlaceEnrichment(current_name="Only A Name").latitude() is None
    assert PlaceEnrichment(current_name="Only A Name").longitude() is None
