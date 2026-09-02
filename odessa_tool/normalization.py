"""Name normalization and identity resolution.

Deliberately simple: exact match after normalization, plus an explicit,
user-maintained variant table (odessa_tool/data/name_variants.json). No
fuzzy/edit-distance matching -- that would risk silently merging two
different people who happen to have similar names, which is worse for a
genealogy tool than under-merging (which just means duplicate nodes a
human reviewer can merge by hand in Gramps).
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

_DEFAULT_VARIANTS_PATH = resources.files("odessa_tool") / "data" / "name_variants.json"


def normalize_name(raw: str) -> str:
    """Lowercase, strip diacritics and punctuation, collapse whitespace."""
    if not raw:
        return ""
    decomposed = unicodedata.normalize("NFKD", raw)
    without_marks = "".join(c for c in decomposed if not unicodedata.combining(c))
    lowered = without_marks.lower()
    cleaned = re.sub(r"[^a-z0-9\s]", "", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def _flatten_groups(groups: list[list[str]]) -> dict[str, str]:
    flat: dict[str, str] = {}
    for group in groups:
        if not group:
            continue
        canonical = normalize_name(group[0])
        for spelling in group:
            flat[normalize_name(spelling)] = canonical
    return flat


@dataclass
class VariantTable:
    surname_map: dict[str, str]
    given_name_map: dict[str, str]

    def resolve_surname(self, normalized: str) -> str:
        return self.surname_map.get(normalized, normalized)

    def resolve_given(self, normalized: str) -> str:
        return self.given_name_map.get(normalized, normalized)


def load_variant_table(path: Path | None = None) -> VariantTable:
    source_path = path or _DEFAULT_VARIANTS_PATH
    with open(source_path, encoding="utf-8") as f:
        data = json.load(f)
    return VariantTable(
        surname_map=_flatten_groups(data.get("surname_groups", [])),
        given_name_map=_flatten_groups(data.get("given_name_groups", [])),
    )


@dataclass(frozen=True)
class PersonKey:
    given: str
    surname: str


def person_identity_key(given: str, surname: str, variant_table: VariantTable) -> PersonKey:
    """Normalize + resolve through the variant table to a dedup key.

    Two names collapse to the same key only if they're identical after
    normalization, or explicitly linked via the variant table -- never by
    fuzzy similarity.
    """
    norm_given = variant_table.resolve_given(normalize_name(given))
    norm_surname = variant_table.resolve_surname(normalize_name(surname))
    return PersonKey(given=norm_given, surname=norm_surname)
