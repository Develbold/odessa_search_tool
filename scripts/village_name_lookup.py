"""Search the reviewed multilingual village-name table and select the German name.

Companion to ``docs/village_names_review.md`` (the 2026-12-08 research table
over all 359/373 approved place groups) and PR #27's era-rename work: an
operator types a village in ANY documented language/era form -- German,
imperial/Soviet Russian, interwar Romanian, modern Ukrainian, Polish, Cyrillic
or Latin -- and this helper prints every matching row **with the German name
first**.

Matching is exact-string only (INV-02 discipline: a lookup, never a similarity
match): a query matches a row when the casefolded query equals the casefolded
form of the row's canonical, one of its documented German spellings, or any
name candidate extracted from its language cells (parenthetical Latin glosses,
slash-separated renames, and common noise prefixes such as ``ex-``/``later``/
``aka`` are each a candidate; narrative phrases inside cells like ``name kept
in RO-era use`` are simply never queried). Latin diacritics fold like the
repo's ``normalize_name`` does for Latin spellings (``Fère`` matches
``Fere``); non-Latin scripts are compared on their casefolded Unicode form --
notice ``normalize_name`` itself strips non-Latin scripts entirely, so it
cannot be used for the multilingual columns. Curated place-group spellings
that the doc's display columns do not repeat (``Altposttal``, ...) fall back
to ``canonical_place`` and resolve to their row by canonical.

The German name is the stored/exported naming (first spelling = displayed
canonical); a ``--preferred-village-name-language`` flag is the §103 backlog
item and does not exist yet.

Usage:
    python scripts/village_name_lookup.py <name> [<name> ...]
    python scripts/village_name_lookup.py --json <name>   # machine-readable
Exit code 1 when any queried name matched nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path

DOC_PATH = Path(__file__).resolve().parent.parent / "docs" / "village_names_review.md"

#: Leading noise prefixes a name candidate may carry inside a cell; stripping
#: them is a length-neutral exact-string operation, not fuzzy matching.
_NOISE_PREFIXES = ("ex-", "ex ", "aka ", "later ", "now ", "today ", "the ", "from ")

_COLUMNS = ("canonical", "german", "ru", "ro", "uk", "pl", "class", "conf", "notes")


def _strip_diacritics(value: str) -> str:
    """Latin-style diacritic folding, the same intent as normalize_name's
    treatment of Latin spellings ("Müller" -> "muller"); non-Latin scripts
    survive the casefold key and lose nothing here."""
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _keys(value: str) -> tuple[str, ...]:
    """The exact-string keys one form matches on: casefolded Unicode, and the
    diacritic-folded Latin projection."""
    collapsed = " ".join(value.split()).casefold()
    folded = " ".join(_strip_diacritics(value).split()).casefold()
    keys = [k for k in (collapsed, folded) if k]
    # normalize_name-style treatment for pure-Latin forms: punctuation is
    # dropped there, so "Alt Arcis" and "Alt-Arcis" name the same spelling.
    plain = collapsed.replace("-", " ").replace(".", " ").replace("'", " ")
    plain = " ".join(plain.split())
    if plain and plain not in keys:
        keys.append(plain)
    return tuple(keys)


def _candidates(cell: str) -> list[str]:
    """Every exact-match candidate a language cell carries: the whole cell and
    the segments its parentheses, semicolons, slashes and colons break into,
    with leading noise prefixes stripped."""
    segments = [cell]
    for sep in ("(", ")", ";", "/", ":"):
        segments = [part for seg in segments for part in seg.split(sep)]
    out: list[str] = []
    for seg in segments:
        token = seg.strip(" \t,.")
        if not token:
            continue
        out.append(token)
        lowered = token.casefold()
        for prefix in _NOISE_PREFIXES:
            if lowered.startswith(prefix) and len(token) > len(prefix):
                out.append(token[len(prefix):].strip())
    return out


def _row_keys(row: dict[str, str]) -> set[str]:
    """The key set one table row matches on."""
    forms: list[str] = [row["canonical"]]
    forms.extend(row["german"].split(" / "))
    forms.extend(_candidates(row["ru"]))
    forms.extend(_candidates(row["ro"]))
    forms.extend(_candidates(row["uk"]))
    forms.extend(_candidates(row["pl"]))
    keys: set[str] = set()
    for form in forms:
        keys.update(_keys(form))
    return keys


def _table_rows(path: Path = DOC_PATH) -> list[dict[str, str]]:
    """Every data row of the review doc's table, as plain column strings."""
    rows: list[dict[str, str]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line.startswith("|") or line.startswith("| Canonical"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) != 9 or set(cells[0]) <= {"-", " "}:  # header separator
            continue
        rows.append(dict(zip(_COLUMNS, cells)))
    return rows


@lru_cache(maxsize=1)
def load_rows(path: Path = DOC_PATH) -> tuple[dict[str, str], ...]:
    """The parsed table (cached per process); one dict per row."""
    return tuple(_table_rows(path))


def lookup(name: str, path: Path = DOC_PATH) -> tuple[dict[str, str], ...]:
    """Every row the name matches, German-first by construction. Exact-string
    only: no row is returned on a near-miss."""
    query_keys = set(_keys(name))
    rows = load_rows(path)
    direct = tuple(row for row in rows if query_keys & _row_keys(row))
    # Curated-group spellings the doc's display columns do not repeat fall
    # back to the place-group canonical (e.g. "Altposttal" -> "Alt Posttal");
    # the canonical's own row is appended when the direct hit came from a
    # pre-merge spelling row, so the surviving group's row always shows.
    # The repo root joins sys.path first: running this file as a script puts
    # scripts/ on sys.path, not the checkout root odessa_tool lives in.
    repo_root = str(Path(__file__).resolve().parent.parent)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    from odessa_tool.normalization import canonical_place

    canonical = canonical_place(name)
    extra: tuple[dict[str, str], ...] = ()
    if canonical and canonical != " ".join(name.split()):
        canon_keys = set(_keys(canonical))
        canon_rows = tuple(row for row in rows if canon_keys & _row_keys(row))
        extra = tuple(row for row in canon_rows if row not in direct)
    return direct + extra


def _render(row: dict[str, str]) -> str:
    """One match block, German name first."""
    lines = [
        f"German: {row['canonical']}",
        f"  German spellings (records): {row['german']}",
        f"  ru: {row['ru']}",
        f"  ro: {row['ro']}",
        f"  uk: {row['uk']}",
        f"  pl: {row['pl']}",
        f"  class: {row['class']}  confidence: {row['conf']}",
        f"  notes: {row['notes']}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="village_name_lookup",
        description="Search docs/village_names_review.md; print matching rows with the German name first.",
    )
    parser.add_argument("names", nargs="+", help="a village name in any documented language/era form")
    parser.add_argument("--json", action="store_true", help="machine-readable output (one JSON array per query)")
    args = parser.parse_args(argv)

    any_miss = False
    for name in args.names:
        matches = lookup(name)
        if args.json:
            print(json.dumps(matches, ensure_ascii=False))
        else:
            print(f"query: {name}")
            if not matches:
                print("  no row matches (exact-string lookup; no fuzzy matching)")
            for row in matches:
                print(_render(row))
        if not matches:
            any_miss = True
    return 1 if any_miss else 0


if __name__ == "__main__":
    sys.exit(main())
