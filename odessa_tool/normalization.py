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
from functools import lru_cache
from importlib import resources
from pathlib import Path

_DEFAULT_VARIANTS_PATH = resources.files("odessa_tool") / "data" / "name_variants.json"


@lru_cache(maxsize=100_000)
def normalize_name(raw: str) -> str:
    """Lowercase, strip diacritics and punctuation, collapse whitespace.

    Memoized (D-12): profiling a warm re-run showed 201,271 calls costing
    5.24s cumulative on one document, an 85% hit rate, and this exact
    `maxsize=100_000` bound taking the largest cached document (3.2MB)
    from 683ms to 341ms per subject (docs/open_tasks.md section 6) --
    names repeat constantly, so this memoizes almost perfectly. The keys
    are not only short names: `_context_windows` normalizes whole register
    rows and paragraphs too (D-13), so this cache's memory is part of what
    the phase's peak-RSS measurement covers, and the bound is revisited
    from that figure if it proves expensive."""
    if not raw:
        return ""
    decomposed = unicodedata.normalize("NFKD", raw)
    without_marks = "".join(c for c in decomposed if not unicodedata.combining(c))
    lowered = without_marks.lower()
    cleaned = re.sub(r"[^a-z0-9\s]", "", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_display_casing(raw: str) -> str:
    """Fix a name written in ALL CAPS (a common ODESSA source-text
    convention for emphasis, e.g. a surname given as "GROSSMANN") into
    ordinary title case ("Woltstiftmann") for display/export.

    Deliberately narrow: only a word that is *entirely* uppercase (and
    more than one letter, so a bare initial like "J" is left alone) gets
    re-cased. A word that's already mixed-case is left untouched, so
    this never mangles a name with a real internal capital or a
    lowercase particle ("von", "de") -- it only undoes the specific
    all-caps artifact, it isn't general-purpose title-casing.
    """
    if not raw:
        return raw

    def fix_word(word: str) -> str:
        if len(word) > 1 and word.isalpha() and word == word.upper():
            return word.capitalize()
        return word

    def fix_token(token: str) -> str:
        return "-".join(fix_word(part) for part in token.split("-"))

    return " ".join(fix_token(token) for token in raw.split())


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
    place_map: dict[str, str]

    def resolve_surname(self, normalized: str) -> str:
        return self.surname_map.get(normalized, normalized)

    def resolve_given(self, normalized: str) -> str:
        return self.given_name_map.get(normalized, normalized)

    def resolve_place(self, normalized: str) -> str:
        return self.place_map.get(normalized, normalized)


def load_variant_table(path: Path | None = None) -> VariantTable:
    source_path = path or _DEFAULT_VARIANTS_PATH
    with open(source_path, encoding="utf-8") as f:
        data = json.load(f)
    return VariantTable(
        surname_map=_flatten_groups(data.get("surname_groups", [])),
        given_name_map=_flatten_groups(data.get("given_name_groups", [])),
        place_map=_flatten_groups(data.get("place_groups", [])),
    )


@lru_cache(maxsize=1)
def _default_variant_table() -> VariantTable:
    return load_variant_table()


def normalize_place(raw: str) -> str:
    """Normalize a place name and resolve it through the curated
    place-spelling groups, so two house styles for one village compare
    equal.

    Takes no table argument, unlike person_identity_key: the two source
    families spell places differently as a matter of editorial
    convention, not per-family, so there is nothing a caller could
    usefully vary. Only the shipped table is consulted -- and, like the
    name groups, it is a hand-reviewed list, never a similarity measure,
    because Alt Arcis and Neu Arcis are two villages one character
    apart."""
    return _default_variant_table().resolve_place(normalize_name(raw))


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
