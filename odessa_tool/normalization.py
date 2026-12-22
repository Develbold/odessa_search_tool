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
import os
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path

_DEFAULT_VARIANTS_PATH = resources.files("odessa_tool") / "data" / "name_variants.json"

#: The optional, gitignored local variant-table override. The operator's real
#: family surname spellings (which INV-05 forbids from tracked history) are
#: merged onto the shipped table at load time from this file.
_LOCAL_VARIANTS_FILENAME = ".odessa_variants.local.json"
#: Env var naming an explicit local override path; takes precedence over the
#: repo-root convention when both are present.
_LOCAL_VARIANTS_ENV = "ODESSA_VARIANTS_OVERRIDE"


def _discover_local_variants_path() -> Path | None:
    """The local variant-override file to merge, or ``None`` when absent.

    Resolution order: the ``ODESSA_VARIANTS_OVERRIDE`` env var (an explicit
    path), else the first ``.odessa_variants.local.json`` found walking up
    from the current directory (the repo-root convention shared with
    ``personal_data_watchlist.txt``). A configured path that does not exist
    is treated as absent -- never an error -- so a checkout without a local
    file behaves exactly like a stock install.
    """
    env = os.environ.get(_LOCAL_VARIANTS_ENV)
    if env:
        candidate = Path(env).expanduser()
        return candidate if candidate.is_file() else None
    for base in (Path.cwd(), *Path.cwd().parents):
        candidate = base / _LOCAL_VARIANTS_FILENAME
        if candidate.is_file():
            return candidate
    return None


#: Tokens a transcriber writes where a name belonged, meaning "this cell is
#: unknown", not "the person is called this". Compared case-insensitively
#: against the whole stripped cell, never against part of a name.
PLACEHOLDER_NAME_TOKENS = frozenset({"no entry", "unknown", "n/a", "none", "?"})

#: A BLANK name cell: a run of fill characters where a name belonged (two or
#: more, so a lone hyphen inside text is unaffected). A Koblenz family sheet
#: blanks the unknown part of a name this way (``mother:    ___   Elisabeth``).
#: Read as a surname the run normalizes to "" yet still counts as a stated
#: surname, which is how ``Elisabeth /___/`` was exported (docs/open_tasks.md
#: section 86 item 2).
_BLANK_NAME_CELL_RE = re.compile(r"^(?:_{2,}|[-\u2013\u2014]{2,})$")


def is_placeholder_name_cell(cell: str | None) -> bool:
    """True when a name cell holds no name.

    Either a :data:`PLACEHOLDER_NAME_TOKENS` token or a blank fill run --
    a judgement about the cell's *shape*, never a guess about the name
    (INV-02: no similarity matching of any kind happens here).

    This lives in ``normalization`` rather than in either parser because
    both the family-sheet parser (``extraction``) and the register parser
    (``registers``) must refuse the identical vocabulary, and they import
    each other only at function scope. Keeping one definition here is what
    stops them drifting.
    """
    if cell is None:
        return False
    cell = cell.strip()
    if not cell:
        return False
    if cell.lower() in PLACEHOLDER_NAME_TOKENS:
        return True
    return bool(_BLANK_NAME_CELL_RE.match(cell))


@lru_cache(maxsize=1)
def _strip_combining_table() -> dict[int, None]:
    """Deletion table mapping every code point with a non-zero Unicode
    combining class to ``None``, so ``str.translate`` strips exactly the
    marks the previous per-character genexpr dropped. Built once lazily
    (922 marks in this Python's Unicode DB); a pure function of the fixed
    Unicode database, so it is a constant and is deliberately not wired
    into tests/conftest.py's clear_memos (a constant cannot leak stale
    state across tests)."""
    return {cp: None for cp in range(0x110000) if unicodedata.combining(chr(cp))}


@lru_cache(maxsize=2_000_000)
def normalize_name(raw: str) -> str:
    """Lowercase, strip diacritics and punctuation, collapse whitespace.

    Memoized (D-12): profiling a warm re-run showed 201,271 calls costing
    5.24s cumulative on one document and an 85% hit rate -- names repeat
    constantly, so this memoizes almost perfectly. The keys are not only
    short names: `_context_windows` normalizes whole register rows and
    paragraphs too, so this cache's memory is part of what the phase's
    peak-RSS measurement covers.

    D-13 re-check: over a real 465-document cached corpus this memo
    reached `currsize=1,680,830` unbounded, at roughly 329 bytes/entry
    (measured from the peak-RSS delta between the parse memos' unbounded
    run and this cache's unbounded run). `maxsize=2_000_000` is that
    figure plus ~19% headroom, rounded -- the original `100_000` bound
    saturated at only a 38.7% hit rate on the same corpus, well short of
    the 96.7% the unbounded run reached, because entries repeat across
    the whole crawl and the smaller bound evicted before reuse happened.
    LRU is a stack algorithm, so a larger bound can never yield a lower
    hit rate than a smaller one on the same access sequence -- the only
    cost is memory, and the measured peak RSS at the unbounded size
    (~1.04GB) is what this bound is paying for.

    Two cost-only changes (M090/S02, output byte-identical): an ASCII
    fast-path skips NFKD + combining-strip entirely, because NFKD is the
    identity on ASCII and no ASCII code point has a non-zero combining
    class -- the per-character genexpr was the profile's ~42% hot loop.
    The non-ASCII path uses ``str.translate`` with
    :func:`_strip_combining_table`, a single C-level call replacing that
    genexpr. The table is a constant (a pure function of the fixed Unicode
    database), not a per-input memo, so it is deliberately absent from
    ``tests/conftest.py``'s clear_memos -- there is no stale state to leak."""
    if not raw:
        return ""
    if raw.isascii():
        # ASCII fast path: NFKD is the identity on ASCII and no ASCII code
        # point has a non-zero combining class, so the normalize + combining
        # strip pass is pure overhead here (the ~42% hot loop of the M090
        # profile). Skip both and go straight to lowercasing.
        lowered = raw.lower()
    else:
        decomposed = unicodedata.normalize("NFKD", raw)
        lowered = decomposed.translate(_strip_combining_table()).lower()
    cleaned = re.sub(r"[^a-z0-9\s]", "", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def normalize_display_casing(raw: str) -> str:
    """Fix a name written in ALL CAPS (a common ODESSA source-text
    convention for emphasis, e.g. a surname given as "GROSSMANN") into
    ordinary title case ("Grossmann") for display/export.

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


def _flatten_place_display(groups: list[list[str]]) -> dict[str, str]:
    """normalized spelling -> the FIRST-listed (canonical) spelling verbatim.

    Distinct from :func:`_flatten_groups` (which stores the normalized
    canonical for comparison): this keeps ``group[0]`` byte-for-byte as the
    naming form, so a place is stored and exported under the first spelling
    the curated list declares canonical. Only places get this treatment;
    person names never do.
    """
    flat: dict[str, str] = {}
    for group in groups:
        if not group:
            continue
        canonical = group[0]
        for spelling in group:
            flat[normalize_name(spelling)] = canonical
    return flat


@dataclass
class VariantTable:
    surname_map: dict[str, str]
    given_name_map: dict[str, str]
    place_map: dict[str, str]
    place_display_map: dict[str, str] = field(default_factory=dict)

    def resolve_surname(self, normalized: str) -> str:
        return self.surname_map.get(normalized, normalized)

    def resolve_given(self, normalized: str) -> str:
        return self.given_name_map.get(normalized, normalized)

    def resolve_place(self, normalized: str) -> str:
        return self.place_map.get(normalized, normalized)


def load_variant_table(
    path: Path | None = None,
    local_path: Path | None = None,
) -> VariantTable:
    """Load the shipped variant table, merged with an optional local override.

    ``path`` names the shipped table (defaults to the packaged JSON).
    ``local_path`` names a gitignored operator file whose ``surname_groups``,
    ``given_name_groups`` and ``place_groups`` are appended to the shipped
    groups -- so a personal surname spelling (which INV-05 forbids from
    tracked history) can still be merged at load time. When ``local_path`` is
    ``None`` the file is discovered via :func:`_discover_local_variants_path`;
    pass an explicit path (or a ``Path`` to a non-existent file is treated as
    absent) to bypass discovery. A local group redefining a shipped spelling
    wins, because its entries are flattened after the shipped entries.
    """
    source_path = path or _DEFAULT_VARIANTS_PATH
    with open(source_path, encoding="utf-8") as f:
        data = json.load(f)
    if local_path is None:
        local_path = _discover_local_variants_path()
    if local_path is not None and Path(local_path).is_file():
        with open(local_path, encoding="utf-8") as f:
            extra = json.load(f)
        for key in ("surname_groups", "given_name_groups", "place_groups"):
            data.setdefault(key, [])
            data[key] = data[key] + extra.get(key, [])
    return VariantTable(
        surname_map=_flatten_groups(data.get("surname_groups", [])),
        given_name_map=_flatten_groups(data.get("given_name_groups", [])),
        place_map=_flatten_groups(data.get("place_groups", [])),
        place_display_map=_flatten_place_display(data.get("place_groups", [])),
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


def canonical_place(raw: str) -> str:
    """The place's canonical NAMING: the first-listed spelling from the
    curated place groups, verbatim; a place no group lists is returned
    exactly as given (casing and punctuation preserved).

    This is the form a place is STORED and exported under -- for locations
    only, never for person names. Person names keep their source spelling
    and are normalized only for identity comparison (INV-02)."""
    if not raw:
        return raw
    normalized = normalize_name(raw)
    return _default_variant_table().place_display_map.get(normalized, raw)


@dataclass(frozen=True)
class PersonKey:
    given: str
    surname: str

    @property
    def is_matchable(self) -> bool:
        """D-08: a key missing either part cannot be used for identity
        matching — two rows that share only a surname (or only a given name)
        must not collapse into one Person node."""
        return bool(self.given) and bool(self.surname)


def person_identity_key(given: str, surname: str, variant_table: VariantTable) -> PersonKey:
    """Normalize + resolve through the variant table to a dedup key.

    Two names collapse to the same key only if they're identical after
    normalization, or explicitly linked via the variant table -- never by
    fuzzy similarity.
    """
    norm_given = variant_table.resolve_given(normalize_name(given))
    norm_surname = variant_table.resolve_surname(normalize_name(surname))
    return PersonKey(given=norm_given, surname=norm_surname)
