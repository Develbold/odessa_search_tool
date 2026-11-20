"""Measure the non-Bessarabian extraction gap from the stored corpus, name-free.

The live crawl already pays for every category the ODESSA search form offers,
but only the Bessarabian Collection's Koblenz family-group sheets and the
columnar register families have parsers.  This script answers, offline and
read-only, a narrower question than "what should the next parser be": for the
one review export and the one warm response cache on this machine, how many
*blood-relative person-document records* exist in the non-Bessarabian
documents, how many of those are already covered by a derived fact or
relationship, and why do the register families refuse the rest?

Definitions (all fixed so two runs on one corpus print identical numbers):

* **Strict blood relative** -- a person whose row in the export's sibling
  ``<base>_kinship.csv`` carries a non-empty ``degree`` and a
  ``kinship_type`` other than ``self``.  That is tighter than the GEDCOM
  ``blood-relatives`` export scope: the origin and affinal spouses are
  excluded, matching the survey's "blood relative" reading and the milestone
  arithmetic (origin + affinal + strict = the kinship census classes).
* **Record** -- a ``(person, document_url)`` pair where the person's name is
  present in the **full stored document text** (the survey's name-only
  matcher, ``scripts/survey_non_bessarabian.matches_known_person`` -- never
  the 1,500-char ``SearchHit.snippet``), plus one pair per strict blood
  relative's ``sources`` URL that has no stored text.  The second kind keeps
  a source the graph recorded but the export cannot replay visible as an
  uncovered record instead of silently dropping it.
* **Covered** -- two modes, identical record set, different provenance:

  - *winner* (the default) -- the pair's document URL appears as a person
    fact's ``document_url`` or as a relationship's ``evidence.document_url``.
    A covered record is evidence the current engine already turned that
    document into a *derived* fact (the value that won the merge) or an edge
    for that person.  This is the standing baseline.
  - *statement* (``--statement-mode``) -- the pair's document URL appears as
    any of the person's ``statements[].document_url`` (schema 2, D193: every
    document the engine recorded a claim for, winners and losers alike), plus
    the same relationship ``evidence.document_url`` (relationships carry no
    statements).  This is parser reach: how many records the engine actually
    parsed for that person, whether or not the value survived the merge.
    Statement coverage is a superset of winner coverage, so the gap between
    the two is exactly the losing claims' documents -- the F2 shape (winner
    counts 12 of 81 blood pairs while the run parsed ~66 for the right
    person, D195).

  The default stays winner-based so the standing M053 baseline and the F2
  ``covered 8 -> 12`` records remain comparable; a ``--compare`` across the
  two modes is refused (the record carries a top-level ``mode`` for that).
* **Bessarabian** -- a document URL that the cache maps only under the
  ``Bessarabian Collection`` category is excluded; it is the population the
  parsers already cover.  A URL mapped under at least one other category is
  included under the first such category (sorted), so a document found by
  several searches is counted once.
* **Format** -- content-sniffed with the existing register helpers
  (``registers._find_marr_header`` / ``_find_header`` / ``_find_reg_p_header``
  and ``registers.is_columnar_register``) plus the GEDLIST legend signature
  (``* = Born`` / ``+ = Died``), the EWZ film/frame/birth header signature and
  the CEM cemetery-token signature (two of cemetery/burial/grave/interment/
  lot/section/plot/row plus a name label).  Unrecognized columnar layouts are
  the named fallback ``OTHERH``; documents with no readable text are
  ``UNKNOWN``.  ``odessa_tool.non_bessarabian``
  (S02) holds the production registry, but this audit deliberately keeps its
  own sniffing layer: the documented baseline was measured with it, and the
  registry's fail-closed refusals bucket some documents differently, so
  swapping it would move the benchmark rather than measure it.  Adopting the
  registry is a baseline-breaking change, not a refactor -- it must be
  recorded as a new baseline, not slipped in.

INV-05 is binding on the output.  The report body carries only counts,
category names, format names and public document URLs (and, with ``--json``,
only those in machine-readable form): never a person name, never row text,
and never an input path (an export filename can carry a person's name).
Names are read only to run the matcher and to read the kinship CSV's
id/degree/type columns.  The one place a path appears is the stderr
diagnostic for an unreadable input, which must name the file so the operator
can find it.

This script reads the review index, its documents store and the response
cache; it writes nothing -- no graph, no cache entry, no export file, no
network request.  A missing corpus exits 0 with an explicit message rather
than printing a fabricated baseline.

Usage::

    python scripts/non_bessarabian_coverage.py
    python scripts/non_bessarabian_coverage.py \\
        --index odessa_results/<base>_review.json \\
        --kinship-csv odessa_results/<base>_kinship.csv \\
        --cache-dir .odessa_cache
    python scripts/non_bessarabian_coverage.py --json \\
        > baseline.json                 # save a baseline
    python scripts/non_bessarabian_coverage.py --statement-mode --json \\
        > statement_baseline.json       # same corpus, parser-reach coverage
    python scripts/non_bessarabian_coverage.py --compare baseline.json

The report body is the standing benchmark: it is byte-identical for two runs
on one unchanged corpus (sorted categories, formats and URLs; no timestamp,
no date, no path).  ``--compare`` loads an earlier ``--json`` record and
prints, after the report, the delta for records/covered/uncovered, for the
per-category covered/uncovered split, for each register refusal code, and for
the missing source URLs (added/removed).  With ``--json`` the same delta is
attached under the additive ``baseline_delta`` key, so the record's
top-level ``schema_version`` stays the stable contract for baseline readers.

Exit codes: 0 = report printed (including an absent corpus, which prints an
explicit message); 2 = the index, kinship CSV, cache or ``--compare``
baseline exists but cannot be read/used (a broken input, never a
plausible-looking measurement or a silently ignored baseline).  An error is
one stderr line starting with :data:`SUMMARY_PREFIX`; it names the offending
file (an operator-facing diagnostic -- the report body never carries a path).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as the sibling scripts).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# The survey's name-only matcher is the one this audit must reuse: INV-02
# forbids a second, drifting definition of "references this person".
from scripts.survey_non_bessarabian import matches_known_person  # noqa: E402

SUMMARY_PREFIX = "non_bessarabian_coverage:"

#: The JSON record's schema.  S04's ``--compare`` reads this number; bump it
#: only for a breaking key/shape change.
SCHEMA_VERSION = 1

#: The review export this project's measurement notes use.  The default
#: mirrors ``scripts/audit_review_verdicts.py`` -- override with ``--index``.
DEFAULT_REVIEW = Path("odessa_results/MusterWoltdamm_Lydia_review.json")

EXIT_OK = 0
EXIT_INPUT_ERROR = 2

#: The category whose documents the existing parsers already cover.
BESSARABIAN_CATEGORY = "Bessarabian Collection"

#: Format names.  The fixed order is the output order (UNKNOWN last), so the
#: per-format table is deterministic.  These are the S01 local names; S02's
#: registry adopts the same vocabulary.
FORMAT_REG_FM = "REG-FM"
FORMAT_MARR = "MARR"
FORMAT_REG_P = "REG-P"
FORMAT_GEDLIST = "GEDLIST"
FORMAT_EWZ = "EWZ"
FORMAT_CEM = "CEM"
FORMAT_OTHERH = "OTHERH"
FORMAT_PROSE = "PROSE"
FORMAT_UNKNOWN = "UNKNOWN"
FORMAT_ORDER = (
    FORMAT_REG_FM,
    FORMAT_MARR,
    FORMAT_REG_P,
    FORMAT_GEDLIST,
    FORMAT_EWZ,
    FORMAT_CEM,
    FORMAT_OTHERH,
    FORMAT_PROSE,
    FORMAT_UNKNOWN,
)

#: The bucket for a document the cache does not map to any category at all.
#: Kept visible rather than guessed or dropped.
CATEGORY_UNMAPPED = "unmapped"

#: Refusal vocabulary this script adds on top of ``registers.REFUSAL_*``.
#: A register document either parses or refuses with a real reason code; the
#: two local codes name the parse/refuse outcome for the non-REG-FM families
#: (whose own refusal helpers do not exist).
REFUSAL_PARSED_OK = "parsed-ok"
REFUSAL_NO_ROWS = "no-rows"

#: The ``--json`` keys a ``--compare`` baseline must carry.  Validated before
#: any measurement runs, so a truncated or foreign record fails closed.
BASELINE_KEYS = ("schema_version", "totals", "refusals", "missing_source_urls")

#: The delta's own key names, in output order.
DELTA_TOTAL_KEYS = ("records", "covered", "uncovered")
DELTA_CATEGORY_KEYS = ("records", "covered", "uncovered")

#: The GEDLIST legend line every document in that family carries.  Detection
#: is the presence of both halves in the document head.
_GEDLIST_LEGEND = ("* = Born", "+ = Died")

#: How far into the document the GEDLIST legend is looked for.
_GEDLIST_LEGEND_SCAN_LINES = 20

#: The CEM cemetery-listing signature: at least two of these words must appear
#: in the columnar header, mirroring ``odessa_tool/non_bessarabian.py``'s
#: ``_CEM_TOKEN_RE``.  A cemetery header names plot columns, not a birth year.
_CEM_TOKEN_RE = re.compile(
    r"\b(?:cemetery|burial|grave|interment|lot|section|plot|row)\b",
    re.IGNORECASE,
)

#: The name-column labels any person table must carry (MARR/REG-FM/EWZ/CEM all
#: share them); a cemetery header with plot tokens but no name column has no
#: person to attribute and is not a CEM document.
_NAME_LABEL_TOKENS = ("last", "first", "name", "surname", "given")


class CorpusAbsent(Exception):
    """The inputs needed for a measurement are not present.  ``main`` turns
    this into exit 0 with an explicit message -- never a fabricated report."""


class BaselineUnreadable(Exception):
    """A ``--compare`` baseline exists but is not a usable coverage record.

    ``main`` turns this into exit 2 with one stderr line naming the file: a
    baseline that cannot be read must never be treated as an empty one (that
    would print a fabricated delta).
    """


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


def sibling_kinship_csv(index_path: Path | str) -> Path:
    """``<base>_review.json`` -> ``<base>_kinship.csv`` in the same directory.

    The crawl writes both files in one run (``crawl.py`` writes
    ``<base>_kinship.csv``; the review export writes
    ``<base>_review.json``), so the sibling name is the default the plan
    names.  A file that does not follow the ``_review.json`` convention falls
    back to ``<stem>_kinship.csv``.
    """
    index_path = Path(index_path)
    name = index_path.name
    if name.endswith("_review.json"):
        base = name[: -len("_review.json")]
    else:
        base = index_path.stem
    return index_path.with_name(f"{base}_kinship.csv")


def load_blood_relative_ids(csv_path: Path | str) -> tuple[set[str], int]:
    """Parse the kinship CSV and return ``(strict blood relative ids, rows)``.

    Only the ``id``, ``degree`` and ``kinship_type`` columns are read; the
    CSV's name columns exist for the operator and are never touched here.
    ``rows`` is the CSV's data-row count, reported for a consistency check
    against the export's person count.
    """
    ids: set[str] = set()
    rows = 0
    with Path(csv_path).open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not {"id", "degree", "kinship_type"} <= set(
            reader.fieldnames
        ):
            raise ValueError(
                f"{csv_path}: not a kinship CSV (expected id/degree/kinship_type columns)"
            )
        for row in reader:
            rows += 1
            person_id = (row.get("id") or "").strip()
            degree = (row.get("degree") or "").strip()
            term = (row.get("kinship_type") or "").strip()
            if person_id and degree and term and term != "self":
                ids.add(person_id)
    return ids, rows


def load_category_map(cache_dir: Path | str) -> dict[str, frozenset[str]]:
    """Map every document URL a cached search response references to the
    categories that returned it.

    The cache entry's ``request.search_category`` is the category the search
    was submitted under (``site.run_search`` records it), and
    ``parsing.parse_results`` is the real selector/URL-absolutization path --
    reusing both is what keeps this audit's scoping consistent with the crawl
    and with ``scripts/survey_non_bessarabian.py`` (MEM432).

    Categories are read for *every* response, Bessarabian included: a document
    found only under the Bessarabian Collection must be recognized and
    excluded, and that needs its Bessarabian mapping, not just the
    non-Bessarabian ones.  Corrupt entries (``None``) are skipped.
    """
    from odessa_tool.cache_store import iter_entries
    from odessa_tool.parsing import parse_results

    mapping: dict[str, set[str]] = defaultdict(set)
    for _path, entry in iter_entries(cache_dir):
        request = (entry or {}).get("request") or {}
        category = request.get("search_category") or ""
        if not category:
            continue  # a form-discovery GET / fetched document: not a search
        for hit in parse_results(
            entry.get("text") or "", search_name="", category_display="", source_url=""
        ):
            if hit.document_url:
                mapping[hit.document_url].add(category)
    return {url: frozenset(categories) for url, categories in mapping.items()}


def classify_category(url: str, mapping: dict[str, frozenset[str]]) -> str | None:
    """The URL's reporting category, ``None`` when it is Bessarabian-only.

    A URL returned under any non-Bessarabian category is reported under the
    first such category in sorted order (deterministic; a document found by
    several searches is still one document).  A URL the cache never maps is
    ``"unmapped"``; one mapped only under the Bessarabian Collection is
    excluded (``None``) -- that is the population the parsers already cover.
    """
    categories = mapping.get(url)
    if not categories:
        return CATEGORY_UNMAPPED
    non_bessarabian = sorted(c for c in categories if c != BESSARABIAN_CATEGORY)
    if non_bessarabian:
        return non_bessarabian[0]
    return None


# ---------------------------------------------------------------------------
# Format sniffing (S02's registry replaces this local layer)
# ---------------------------------------------------------------------------


def _gedlist_legend_index(text: str) -> int | None:
    """The index of the GEDLIST legend line, ``None`` if it is absent."""
    for i, line in enumerate(text.splitlines()[:_GEDLIST_LEGEND_SCAN_LINES]):
        if all(signature in line for signature in _GEDLIST_LEGEND):
            return i
    return None


def _columnar_header_line(text: str) -> tuple[int | None, str | None]:
    """The first columnar header line, mirroring ``registers.is_columnar_register``.

    ``is_columnar_register`` answers the boolean; this finds the line so the
    row counter can start after it.  The scan is kept identical in intent
    (column 0, at least three runs of two-or-more spaces, one of the survey's
    header keywords, family-sheet label lines skipped) and reads the same
    module constants, so the two cannot disagree.
    """
    from odessa_tool.registers import (
        _CLASS_SCAN_LINES,
        _COLUMNAR_HEADER_KEYWORDS,
        _SHEET_LABEL_LINE_RE,
    )

    for i, line in enumerate(text.splitlines()[:_CLASS_SCAN_LINES]):
        if not line or line[0].isspace():
            continue
        if _SHEET_LABEL_LINE_RE.match(line):
            continue
        if len(re.findall(r" {2,}", line)) < 3:
            continue
        low = line.lower()
        if any(keyword in low for keyword in _COLUMNAR_HEADER_KEYWORDS):
            return i, line
    return None, None


def detect_document_format(text: str | None) -> str:
    """Name the document's layout from its content, fail-closed.

    Order matters and follows ``docs/vital_record_formats.md``: the GEDLIST
    legend is unmistakable, then the three register families are told apart
    by their own header roles, then any other columnar table is ``OTHERH``.
    Anything without a columnar header is ``PROSE``; a document with no text
    at all is ``UNKNOWN`` -- never guessed into a family it cannot prove.
    """
    if not text or not text.strip():
        return FORMAT_UNKNOWN

    head = "\n".join(text.splitlines()[:_GEDLIST_LEGEND_SCAN_LINES])
    if all(signature in head for signature in _GEDLIST_LEGEND):
        return FORMAT_GEDLIST

    from odessa_tool import registers

    if not registers.is_columnar_register(text):
        return FORMAT_PROSE

    if registers._find_marr_header(text)[1] is not None:
        return FORMAT_MARR
    if registers._find_header(text)[1] is not None:
        return FORMAT_REG_FM
    if registers._find_reg_p_header(text)[1] is not None:
        return FORMAT_REG_P

    _index, header = _columnar_header_line(text)
    low = (header or "").lower()
    if "film" in low and "frame" in low and ("birth" in low or "born" in low):
        return FORMAT_EWZ
    if len(set(_CEM_TOKEN_RE.findall(low))) >= 2 and any(
        token in low for token in _NAME_LABEL_TOKENS
    ):
        return FORMAT_CEM
    return FORMAT_OTHERH


def _header_index(text: str, fmt: str) -> int | None:
    """The index of the table header for a format, ``None`` if not found."""
    from odessa_tool import registers

    if fmt == FORMAT_REG_FM:
        return registers._find_header(text)[0]
    if fmt == FORMAT_MARR:
        return registers._find_marr_header(text)[0]
    if fmt == FORMAT_REG_P:
        return registers._find_reg_p_header(text)[0]
    if fmt == FORMAT_GEDLIST:
        return _gedlist_legend_index(text)
    if fmt in (FORMAT_EWZ, FORMAT_CEM, FORMAT_OTHERH):
        return _columnar_header_line(text)[0]
    return None


def document_row_count(text: str | None, fmt: str) -> int | None:
    """The document's data-row count, or ``None`` when the layout has none.

    "Rows" means the same thing the format survey meant: every non-blank
    line after the header that looks like a record row
    (``registers._data_rows`` -- ``Surname, Given`` at column 0).  It is an
    upper bound, not a record count: trailing prose and continuation lines
    can match.  ``PROSE`` and ``UNKNOWN`` have no measurable rows, which the
    report renders as ``-`` rather than a fabricated 0.
    """
    if fmt not in (
        FORMAT_REG_FM,
        FORMAT_MARR,
        FORMAT_REG_P,
        FORMAT_GEDLIST,
        FORMAT_EWZ,
        FORMAT_CEM,
        FORMAT_OTHERH,
    ):
        return None
    if not text:
        return None
    index = _header_index(text, fmt)
    if index is None:
        return None
    from odessa_tool.registers import _data_rows

    return len(_data_rows(text.splitlines()[index + 1:]))


def document_refusal(text: str | None, fmt: str) -> str | None:
    """The document's register refusal code, or ``None`` for non-registers.

    REG-FM uses the real ``registers._refusal_reason`` vocabulary (the same
    codes ``scripts/survey_register_refusals.py`` prints); MARR and REG-P have
    no refusal helper of their own, so their outcome is the two local codes
    ``parsed-ok`` / ``no-rows``.  Reading the real parse result (rather than
    re-deriving the rules) keeps the audit measuring the engine.
    """
    if not text:
        return None
    from odessa_tool import registers

    if fmt == FORMAT_REG_FM:
        return registers._refusal_reason(text) or REFUSAL_PARSED_OK
    if fmt == FORMAT_MARR:
        return REFUSAL_PARSED_OK if registers._parse_marr_rows(text) else REFUSAL_NO_ROWS
    if fmt == FORMAT_REG_P:
        return REFUSAL_PARSED_OK if registers._parse_reg_p_rows(text) else REFUSAL_NO_ROWS
    return None


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------


def build_covered_pairs(export) -> set[tuple[str, str]]:
    """Every ``(person_id, document_url)`` pair the export already covers.

    Coverage is provenance, not a second name match: a person fact's
    ``document_url`` or a relationship's ``evidence.document_url`` says the
    engine derived something for that person from that exact document.  A
    relationship covers both endpoints (the evidence is the same document for
    both).  Marriage facts are not folded in here: the plan's contract names
    person facts and relationship evidence, and a marriage row is a separate
    index item, so widening the definition would silently move the baseline.
    """
    covered: set[tuple[str, str]] = set()
    for person_id, person in export.people_by_id.items():
        for fact in person.get("facts") or []:
            url = fact.get("document_url")
            if url:
                covered.add((person_id, url))
    for rel in export.index.get("relationships") or []:
        url = (rel.get("evidence") or {}).get("document_url")
        if not url:
            continue
        for endpoint in (rel.get("person_a"), rel.get("person_b")):
            if endpoint:
                covered.add((endpoint, url))
    return covered


def build_covered_pairs_statement_mode(export) -> set[tuple[str, str]]:
    """Every ``(person_id, document_url)`` pair the export parsed a claim for.

    Sibling of :func:`build_covered_pairs` for ``--statement-mode``: coverage
    here is parser reach, so it reads the schema-2 per-person ``statements``
    list -- a document that supplied a *losing* claim still proves the engine
    parsed it for that person, and the derived-winner ``facts`` list cannot
    see it.  Relationships carry no statements, so the evidence loop is the
    same one winner mode uses and covers both endpoints.

    A schema-1 export (or a hand-built one) simply has no ``statements`` key:
    the person then contributes nothing beyond relationship evidence, which is
    the honest reading of "no statement provenance recorded".
    """
    covered: set[tuple[str, str]] = set()
    for person_id, person in export.people_by_id.items():
        for statement in person.get("statements") or []:
            if not isinstance(statement, dict):
                continue
            url = statement.get("document_url")
            if url:
                covered.add((person_id, url))
    for rel in export.index.get("relationships") or []:
        url = (rel.get("evidence") or {}).get("document_url")
        if not url:
            continue
        for endpoint in (rel.get("person_a"), rel.get("person_b")):
            if endpoint:
                covered.add((endpoint, url))
    return covered


def _empty_group() -> dict:
    return {
        "documents": 0,
        "documents_with_text": 0,
        "rows": None,
        "rows_measured": 0,
        "records": 0,
        "covered": 0,
        "uncovered": 0,
        "refusals": Counter(),
    }


def _add_document(group: dict, text: str | None, rows: int | None,
                  refusal: str | None) -> None:
    group["documents"] += 1
    if text is not None:
        group["documents_with_text"] += 1
        if rows is not None:
            group["rows"] = (group["rows"] or 0) + rows
            group["rows_measured"] += 1
        if refusal is not None:
            group["refusals"][refusal] += 1


def _finish_group(group: dict) -> dict:
    group["refusals"] = {code: group["refusals"][code] for code in sorted(group["refusals"])}
    return group


def build_report(
    index_path: Path | str,
    kinship_csv: Path | str | None = None,
    cache_dir: Path | str | None = None,
    statement_mode: bool = False,
) -> dict:
    """Measure the corpus and return the name-free report dict.

    Raises :class:`CorpusAbsent` when the index, kinship CSV or response cache
    is not present (``main`` prints an explicit message and exits 0); raises
    ``OSError``/``ValueError`` for a present-but-unreadable input (exit 2).

    ``statement_mode`` swaps only the coverage provenance
    (:func:`build_covered_pairs_statement_mode` instead of
    :func:`build_covered_pairs`); the record set, every aggregation and every
    other key are identical, so the two modes report the same denominator and
    a comparable ``covered``.  The chosen mode is stamped into the record as
    ``mode`` because a saved baseline is only comparable within one mode.

    Reads every input read-only.  The report carries no paths, names or row
    text -- only counts, category/format names and public URLs.
    """
    from odessa_tool.review_harness import load_review_export

    index_path = Path(index_path)
    if not index_path.exists():
        raise CorpusAbsent(
            "review export not found; no corpus, nothing measured "
            "(pass --index from the crawl's --output-dir)"
        )
    kinship_path = Path(kinship_csv) if kinship_csv is not None else sibling_kinship_csv(index_path)
    if not kinship_path.exists():
        raise CorpusAbsent(
            "kinship classification not found; pass --kinship-csv from the same crawl run"
        )
    cache_path = Path(cache_dir) if cache_dir is not None else None
    if cache_path is None or not cache_path.is_dir():
        raise CorpusAbsent(
            "response cache not found; it is required to scope the non-Bessarabian corpus"
        )

    export = load_review_export(index_path)
    blood_ids, kinship_rows = load_blood_relative_ids(kinship_path)
    known_ids = {pid for pid in blood_ids if pid in export.people_by_id}
    if blood_ids and not known_ids:
        raise ValueError(
            "the kinship CSV and the review export share no person ids "
            "(stale classification?); regenerate both from the same crawl run"
        )

    mapping = load_category_map(cache_path)
    variant_table = export.variant_table

    per_category: dict[str, dict] = defaultdict(_empty_group)
    per_format: dict[str, dict] = defaultdict(_empty_group)
    documents: dict[str, dict] = {}
    excluded_bessarabian = 0
    unmapped = 0
    index_urls: set[str] = set()

    # Readable documents first: every non-Bessarabian stored document is part
    # of the measured corpus whether or not a blood relative's name appears in
    # it (that is how "documents" and "rows" differ from "records").
    for entry in export.index.get("documents") or []:
        url = entry.get("url")
        if not url or url in documents:
            continue
        index_urls.add(url)
        category = classify_category(url, mapping)
        if category is None:
            excluded_bessarabian += 1
            continue
        text = export.documents.text(url)
        fmt = detect_document_format(text)
        rows = document_row_count(text, fmt)
        refusal = document_refusal(text, fmt)
        if category == CATEGORY_UNMAPPED:
            unmapped += 1
        documents[url] = {
            "category": category,
            "format": fmt,
            "text": text,
            "rows": rows,
            "refusal": refusal,
        }
        _add_document(per_category[category], text, rows, refusal)
        _add_document(per_format[fmt], text, rows, refusal)

    # Blood-relative name matches against the FULL stored text.
    records: set[tuple[str, str]] = set()
    for person_id in known_ids:
        person = export.people_by_id[person_id]
        given = person.get("primary_given") or ""
        surname = person.get("primary_surname") or ""
        for url, doc in documents.items():
            text = doc["text"]
            if text is None:
                continue
            if matches_known_person(text, given, surname, variant_table):
                records.add((person_id, url))

    # Source URLs the graph recorded for a strict blood relative but the export
    # cannot replay: a record whose document has no stored text.  This is the
    # one shape that makes the record total differ from the stored-document
    # subtotal; keeping it visible is why the baseline's 551 != 550.
    source_records: set[tuple[str, str]] = set()
    missing_source_urls: set[str] = set()
    not_in_index_urls: set[str] = set()
    for person_id in known_ids:
        person = export.people_by_id[person_id]
        for url in person.get("sources") or []:
            if not url:
                continue
            if url in documents and documents[url]["text"] is not None:
                continue  # a stored document: already name-matched or not
            category = classify_category(url, mapping)
            if category is None:
                continue  # Bessarabian-only source: outside this audit
            source_records.add((person_id, url))
            missing_source_urls.add(url)
            if url not in index_urls:
                not_in_index_urls.add(url)
            if url not in documents:
                if category == CATEGORY_UNMAPPED:
                    unmapped += 1
                documents[url] = {
                    "category": category,
                    "format": FORMAT_UNKNOWN,
                    "text": None,
                    "rows": None,
                    "refusal": None,
                }
                _add_document(per_category[category], None, None, None)
                _add_document(per_format[FORMAT_UNKNOWN], None, None, None)

    all_records = records | source_records
    covered_pairs = (
        build_covered_pairs_statement_mode(export)
        if statement_mode
        else build_covered_pairs(export)
    )
    covered = all_records & covered_pairs
    uncovered = all_records - covered_pairs
    stored_pairs = {(pid, url) for pid, url in all_records if documents.get(url, {}).get("text") is not None}
    uncovered_with_stored = uncovered & stored_pairs
    uncovered_without_stored = uncovered - stored_pairs

    for pid, url in all_records:
        category = documents[url]["category"]
        fmt = documents[url]["format"]
        per_category[category]["records"] += 1
        per_format[fmt]["records"] += 1
    for pid, url in covered:
        category = documents[url]["category"]
        fmt = documents[url]["format"]
        per_category[category]["covered"] += 1
        per_format[fmt]["covered"] += 1
    for pid, url in uncovered:
        category = documents[url]["category"]
        fmt = documents[url]["format"]
        per_category[category]["uncovered"] += 1
        per_format[fmt]["uncovered"] += 1

    refusal_totals: Counter[str] = Counter()
    for doc in documents.values():
        if doc["refusal"] is not None:
            refusal_totals[doc["refusal"]] += 1

    report = {
        "schema_version": SCHEMA_VERSION,
        "mode": "statement" if statement_mode else "winner",
        "corpus": {
            "cache_available": True,
            "documents_stored": sum(
                1 for doc in documents.values() if doc["text"] is not None
            ),
            "documents_without_text": sum(
                1 for doc in documents.values() if doc["text"] is None
            ),
            "documents_excluded_bessarabian": excluded_bessarabian,
            "documents_unmapped_category": unmapped,
            "kinship_rows": kinship_rows,
            "blood_relatives": len(blood_ids),
            "blood_relatives_missing_from_export": len(blood_ids) - len(known_ids),
        },
        "totals": {
            "records": len(all_records),
            "name_matches": len(records),
            "source_records_without_text": len(source_records),
            "covered": len(covered),
            "uncovered": len(uncovered),
            "uncovered_with_stored_document": len(uncovered_with_stored),
            "uncovered_without_stored_document": len(uncovered_without_stored),
            "records_without_stored_document": len(all_records - stored_pairs),
        },
        "per_category": {
            category: _finish_group(dict(per_category[category]))
            for category in sorted(per_category)
        },
        "per_format": {
            fmt: _finish_group(dict(per_format[fmt]))
            for fmt in FORMAT_ORDER
            if fmt in per_format
        },
        "refusals": {code: refusal_totals[code] for code in sorted(refusal_totals)},
        "missing_source_urls": sorted(missing_source_urls),
        "source_urls_not_in_index": sorted(not_in_index_urls),
    }
    return report


# ---------------------------------------------------------------------------
# Baseline comparison
# ---------------------------------------------------------------------------


def _is_count(value) -> bool:
    """A non-negative int, and explicitly not a bool (``True`` is an int)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def load_baseline(path: Path | str, expected_mode: str = "winner") -> dict:
    """Read and validate one ``--json`` baseline record.

    Raises :class:`BaselineUnreadable` (exit 2, one line naming the file) for
    a missing/unreadable file, corrupt JSON, a non-object, a record without
    the comparison keys, a foreign ``schema_version``, a record from the other
    coverage mode, or a counter that is not a non-negative int.  Validation
    happens before the corpus is measured so a broken baseline never yields a
    plausible-looking delta.

    ``mode`` is additive, so a baseline written before statement mode carries
    none and reads as ``"winner"`` -- the mode it was measured in.  Comparing
    a statement-mode run against a winner-mode baseline (or vice versa) would
    print a real-looking coverage jump that is pure definition change, so it
    fails closed instead.
    """
    path = Path(path)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BaselineUnreadable(
            f"{path}: baseline cannot be read ({exc.strerror or exc})"
        ) from exc
    try:
        record = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BaselineUnreadable(f"{path}: corrupt baseline JSON ({exc})") from exc
    if not isinstance(record, dict):
        raise BaselineUnreadable(f"{path}: baseline is not a JSON object")
    missing = [key for key in BASELINE_KEYS if key not in record]
    if missing:
        raise BaselineUnreadable(
            f"{path}: baseline is not a coverage record (missing {', '.join(missing)})"
        )
    if record["schema_version"] != SCHEMA_VERSION:
        raise BaselineUnreadable(
            f"{path}: baseline schema_version {record['schema_version']!r} "
            f"cannot be compared with schema {SCHEMA_VERSION} "
            "(regenerate the baseline with this script)"
        )
    mode = record.get("mode", "winner")
    if not isinstance(mode, str) or mode not in ("winner", "statement"):
        raise BaselineUnreadable(
            f"{path}: baseline mode {mode!r} is not a coverage mode "
            "(expected 'winner' or 'statement')"
        )
    if mode != expected_mode:
        raise BaselineUnreadable(
            f"{path}: baseline mode {mode!r} cannot be compared with a "
            f"{expected_mode!r}-mode run (save the baseline in the same mode)"
        )
    if not isinstance(record["totals"], dict):
        raise BaselineUnreadable(f"{path}: baseline totals is not a JSON object")
    for key, value in record["totals"].items():
        if not _is_count(value):
            raise BaselineUnreadable(
                f"{path}: baseline totals[{key!r}] is not a non-negative integer"
            )
    if not isinstance(record["refusals"], dict):
        raise BaselineUnreadable(f"{path}: baseline refusals is not a JSON object")
    for code, value in record["refusals"].items():
        if not _is_count(value):
            raise BaselineUnreadable(
                f"{path}: baseline refusals[{code!r}] is not a non-negative integer"
            )
    urls = record["missing_source_urls"]
    if not isinstance(urls, list) or not all(isinstance(url, str) for url in urls):
        raise BaselineUnreadable(
            f"{path}: baseline missing_source_urls is not a list of URL strings"
        )
    per_category = record.get("per_category", {})
    if not isinstance(per_category, dict):
        raise BaselineUnreadable(f"{path}: baseline per_category is not a JSON object")
    for category, group in per_category.items():
        if not isinstance(group, dict):
            raise BaselineUnreadable(
                f"{path}: baseline per_category[{category!r}] is not a JSON object"
            )
        for key in DELTA_CATEGORY_KEYS:
            if key in group and not _is_count(group[key]):
                raise BaselineUnreadable(
                    f"{path}: baseline per_category[{category!r}][{key!r}] "
                    "is not a non-negative integer"
                )
    return record


def _count_delta(before, after) -> dict:
    """One ``{before, after, delta}`` row.  Absent/None counts read as 0."""
    before_count = int(before or 0)
    after_count = int(after or 0)
    return {
        "before": before_count,
        "after": after_count,
        "delta": after_count - before_count,
    }


def compute_delta(baseline: dict, current: dict) -> dict:
    """The name-free delta between a saved baseline and ``current``.

    Covers the plan's contract -- records/covered/uncovered, every register
    refusal code present in either record, and the missing source URLs
    (added/removed/unchanged) -- plus the per-category covered/uncovered
    split, which is what makes a category-level regression visible.  Every
    mapping is sorted, so two runs on one pair of records print identically.
    """
    baseline_totals = baseline["totals"]
    current_totals = current["totals"]
    baseline_categories = baseline.get("per_category") or {}
    current_categories = current["per_category"]
    categories = sorted(set(baseline_categories) | set(current_categories))
    baseline_urls = set(baseline["missing_source_urls"])
    current_urls = set(current["missing_source_urls"])
    return {
        "baseline_schema_version": baseline["schema_version"],
        "totals": {
            key: _count_delta(baseline_totals.get(key), current_totals.get(key))
            for key in DELTA_TOTAL_KEYS
        },
        "per_category": {
            category: {
                key: _count_delta(
                    (baseline_categories.get(category) or {}).get(key),
                    (current_categories.get(category) or {}).get(key),
                )
                for key in DELTA_CATEGORY_KEYS
            }
            for category in categories
        },
        "refusals": {
            code: _count_delta(
                baseline["refusals"].get(code), current["refusals"].get(code)
            )
            for code in sorted(set(baseline["refusals"]) | set(current["refusals"]))
        },
        "missing_source_urls": {
            "added": sorted(current_urls - baseline_urls),
            "removed": sorted(baseline_urls - current_urls),
            "unchanged": sorted(baseline_urls & current_urls),
        },
    }


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _rows_cell(group: dict) -> str:
    if not group["rows_measured"]:
        return "-"
    return f"{group['rows']} ({group['rows_measured']}/{group['documents']} docs)"


def _refusals_cell(group: dict) -> str:
    if not group["refusals"]:
        return "-"
    return ",".join(f"{code}:{count}" for code, count in group["refusals"].items())


def render_text(report: dict) -> str:
    """Render the report as one deterministic, name-free text table."""
    corpus = report["corpus"]
    totals = report["totals"]
    lines: list[str] = [
        f"Non-Bessarabian coverage audit (name-free; schema {report['schema_version']}; "
        f"{report.get('mode', 'winner')} mode)",
        "",
        "Corpus",
        f"  stored documents: {corpus['documents_stored']}",
        f"  documents referenced without stored text: {corpus['documents_without_text']}",
        f"  documents excluded as Bessarabian: {corpus['documents_excluded_bessarabian']}",
        f"  documents with no cache category: {corpus['documents_unmapped_category']}",
        f"  blood relatives (strict, from kinship CSV): {corpus['blood_relatives']}"
        + (
            f" ({corpus['blood_relatives_missing_from_export']} absent from the export)"
            if corpus["blood_relatives_missing_from_export"]
            else ""
        ),
        "",
        "Totals",
        f"  blood-relative person-document records: {totals['records']}",
        f"    full-text name matches: {totals['name_matches']}",
        f"    source-declared without stored text: {totals['source_records_without_text']}",
        f"  covered: {totals['covered']}",
        f"  uncovered: {totals['uncovered']}",
        f"    uncovered with a stored document: {totals['uncovered_with_stored_document']}",
        f"    uncovered without stored text: {totals['uncovered_without_stored_document']}",
        "",
        "Per category",
    ]
    for category, group in report["per_category"].items():
        lines.append(
            f"  {category}: documents={group['documents']} "
            f"rows={_rows_cell(group)} records={group['records']} "
            f"covered={group['covered']} uncovered={group['uncovered']} "
            f"refusals={_refusals_cell(group)}"
        )
    if not report["per_category"]:
        lines.append("  (none)")

    lines.extend(["", "Per format"])
    for fmt, group in report["per_format"].items():
        lines.append(
            f"  {fmt}: documents={group['documents']} rows={_rows_cell(group)} "
            f"records={group['records']} covered={group['covered']} "
            f"uncovered={group['uncovered']} refusals={_refusals_cell(group)}"
        )
    if not report["per_format"]:
        lines.append("  (none)")

    lines.extend(["", "Register refusal reasons"])
    if report["refusals"]:
        for code, count in report["refusals"].items():
            lines.append(f"  {code}: {count}")
    else:
        lines.append("  (none)")

    lines.extend(["", "Source URLs without stored text (absent from the export document store)"])
    if report["missing_source_urls"]:
        for url in report["missing_source_urls"]:
            lines.append(f"  {url}")
    else:
        lines.append("  (none)")

    return "\n".join(lines)


def _signed(count: int) -> str:
    """``+3``/``-2``/``0`` -- an explicit sign makes a delta readable at a
    glance and keeps the 0 case distinct from a missing row."""
    return f"+{count}" if count > 0 else str(count)


def _delta_row(label: str, row: dict) -> str:
    return f"    {label}: {row['before']} -> {row['after']} ({_signed(row['delta'])})"


def render_delta(delta: dict) -> str:
    """Render a :func:`compute_delta` result as one deterministic block.

    Name-free like the report: counts, category names, refusal codes and
    public URLs only.  The baseline's path is deliberately absent -- an export
    filename can carry a person's name (INV-05), so the delta never echoes
    where it was read from.
    """
    lines: list[str] = ["", "Delta vs baseline"]

    lines.append("  Totals")
    for key in DELTA_TOTAL_KEYS:
        lines.append(_delta_row(key, delta["totals"][key]))

    lines.extend(["", "  Per category (changed rows only)"])
    changed = [
        category
        for category, group in delta["per_category"].items()
        if any(group[key]["delta"] for key in DELTA_CATEGORY_KEYS)
    ]
    if changed:
        for category in changed:
            group = delta["per_category"][category]
            parts = ", ".join(
                f"{key} {_signed(group[key]['delta'])}"
                for key in DELTA_CATEGORY_KEYS
                if group[key]["delta"]
            )
            lines.append(f"    {category}: {parts}")
    else:
        lines.append("    (no change)")

    lines.extend(["", "  Register refusal reasons"])
    if delta["refusals"]:
        for code, row in delta["refusals"].items():
            lines.append(_delta_row(code, row))
    else:
        lines.append("    (none)")

    lines.extend(["", "  Source URLs without stored text"])
    missing = delta["missing_source_urls"]
    for key in ("added", "removed"):
        urls = missing[key]
        lines.append(f"    {key}: {len(urls)}")
        for url in urls:
            lines.append(f"      {url}")
    lines.append(f"    unchanged: {len(missing['unchanged'])}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only, name-free coverage audit of the non-Bessarabian stored "
            "corpus -- the standing M053 baseline and delta tool. Prints counts, "
            "category/format names and public URLs only: never a person name or "
            "row text (INV-05)."
        )
    )
    parser.add_argument(
        "--index",
        default=str(DEFAULT_REVIEW),
        help=f"review export index JSON (default: {DEFAULT_REVIEW})",
    )
    parser.add_argument(
        "--kinship-csv",
        default=None,
        help=(
            "kinship CSV from the same crawl run (default: the review index's "
            "sibling <base>_kinship.csv)"
        ),
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="response cache directory (default: $ODESSA_CACHE_DIR or .odessa_cache)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help=(
            "emit the name-free record as JSON instead of the text table; with "
            "--compare the delta is attached under 'baseline_delta'"
        ),
    )
    parser.add_argument(
        "--compare",
        default=None,
        metavar="PATH",
        help=(
            "compare against a previously saved '--json' baseline and print the "
            "delta (records/covered/uncovered, per category, refusal codes, "
            "missing source URLs); the baseline path is never echoed in the body"
        ),
    )
    parser.add_argument(
        "--statement-mode",
        action="store_true",
        dest="statement_mode",
        help=(
            "recompute 'covered' from each person's statements (parser reach: "
            "every document the engine recorded a claim for, losing claims "
            "included) instead of the derived-winner facts; the default "
            "winner mode stays the standing baseline, and --compare refuses a "
            "cross-mode baseline"
        ),
    )
    return parser.parse_args(argv)


def _one_line(exc: BaseException) -> str:
    """Collapse an exception message to a single line -- an error diagnostic
    must be one line, so a stray newline from a nested loader cannot split it."""
    return " ".join(str(exc).split())


def main(argv: list[str] | None = None) -> int:
    """Run the audit and print the report; returns the process exit code."""
    args = _parse_args(argv)
    mode = "statement" if args.statement_mode else "winner"
    baseline = None
    if args.compare:
        try:
            baseline = load_baseline(args.compare, expected_mode=mode)
        except BaselineUnreadable as exc:
            print(f"{SUMMARY_PREFIX} cannot read baseline: {_one_line(exc)}", file=sys.stderr)
            return EXIT_INPUT_ERROR
    cache_dir = Path(args.cache_dir) if args.cache_dir else Path(
        os.environ.get("ODESSA_CACHE_DIR", ".odessa_cache")
    )
    try:
        report = build_report(
            args.index,
            kinship_csv=args.kinship_csv,
            cache_dir=cache_dir,
            statement_mode=args.statement_mode,
        )
    except CorpusAbsent as exc:
        print(f"{SUMMARY_PREFIX} {_one_line(exc)}")
        return EXIT_OK
    except (OSError, ValueError) as exc:
        print(
            f"{SUMMARY_PREFIX} cannot read review inputs: {_one_line(exc)}",
            file=sys.stderr,
        )
        return EXIT_INPUT_ERROR

    delta = compute_delta(baseline, report) if baseline is not None else None

    if args.as_json:
        record = dict(report)
        if delta is not None:
            record["baseline_delta"] = delta
        print(json.dumps(record, indent=2, sort_keys=True))
    else:
        print(render_text(report))
        if delta is not None:
            print(render_delta(delta))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
