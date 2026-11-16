"""Content-sniffed registry for the non-Bessarabian document formats.

``docs/vital_record_formats.md`` measured the corpus: roughly four of every
five documents the crawl pays a rate-limited request for are read and
discarded.  The documents that are *parsed* today are the Koblenz family
group sheets (``extraction.py``) and the three Bessarabian register families
(``registers.py``).  Everything else -- EWZ resettlement indexes, GEDLIST
sigil lists, cemetery listings, spouse columns, the ``oo`` village family
lists, and a long tail of one-off headers -- is fetched, read, and dropped.

This module is the shared seam for changing that without changing today's
output:

* :class:`DocumentFormat` names the layout family; :func:`detect_document_format`
  classifies a document **from its own content only**, never from its URL.
* :class:`ParsedRecord` / :class:`ParsedDocument` are the format-neutral row
  model a future parser fills in.  A field left as ``None`` means "the parser
  did not read it", never "the source was blank" -- absence is honest.
* :func:`parse_document` dispatches through :data:`_PARSERS`.  The table is
  intentionally empty in this slice: the parser layers land in later slices,
  so today every recognised format refuses with a named code and no facts are
  emitted.
* :func:`non_bessarabian_candidates` is the one call ``extract_relatives``
  makes.  With no parser registered it returns an empty
  :class:`NonBessarabianResult`, which is what keeps a default crawl
  byte-identical.
* :func:`parse_document_cached` is the parse path the seam uses.  Parsed
  records are memoised in a bounded in-process LRU and, when a cache
  directory is configured, in one JSON file per document under
  ``<cache_dir>/parsed_documents/``.  The key is
  ``(document_url, parser_version, sha256(document_text))`` and the entry
  stores provenance plus records -- never the source text, which the
  response cache already owns.

Fail-closed is the whole design.  Detection refuses (``UNKNOWN`` plus a
specific reason code) rather than guessing when:

* the document is empty (``empty-document``);
* one header line names two different layout families (``ambiguous-header``);
* two header lines disagree, or one layout appears more than once -- a
  section compilation whose sections share geometry but not semantics
  (``conflicting-headers``);
* a header names one member of a known role pair without the other, or names
  a role family with no name column (``missing-roles``).

A document with text but no recognisable table is ``PROSE``; a table whose
header matches no known signature is ``OTHERH``.  Neither is a refusal: they
are the survey's own buckets, and no parser claims them.

The URL is carried through ``ParsedDocument`` for logging and cache identity
only.  It never selects a format -- the survey measured URL dispatch to be
unreliable everywhere except two near-pure directories, and a wrong guess
would silently run the wrong parser.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re

from collections import OrderedDict
from dataclasses import dataclass, field, fields
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable, Sequence

logger = logging.getLogger("odessa")

#: Parser-version stamp for the records this module produces.  Bump it when a
#: registered parser changes what a record means (field mapping, row
#: selection, kind derivation) -- the parsed-document cache keys on it, so a
#: bump invalidates every entry without touching the response cache.
PARSER_VERSION = "1"

#: How far into a document the column header is looked for.
_HEADER_SCAN_LINES = 60

#: How far into a document the GEDLIST legend is looked for.
_GEDLIST_SCAN_LINES = 20

#: The GEDLIST legend line every document in that family carries.  Detection
#: requires both halves on one line.
_GEDLIST_LEGEND = ("* = Born", "+ = Died")

#: A columnar header starts at column 0 with at least this many runs of two
#: or more spaces (the survey's own sniffer: four or more columns).
_MIN_COLUMN_GAPS = 3

#: At least this many non-blank lines must follow a candidate header before
#: the line is trusted as a table header rather than a prose line that
#: happens to be wide.
_MIN_TABLE_ROWS = 2

#: How many ``oo`` rows make a document a Sterbhagen village family list.
_Sterbhagen_MIN_ROWS = 3

#: Column-label tokens that name the record's person.  A known role family
#: without one of these cannot be parsed (which column is the person?), so it
#: is refused as ``missing-roles`` rather than silently classified.
_NAME_LABEL_TOKENS = ("last", "first", "name", "surname", "given")

#: CEM is a cemetery/burial listing: at least two of these words must appear
#: in the header.  One alone ("Lot", "Section") is common in unrelated
#: tables, so the threshold is deliberately two.
_CEM_TOKEN_RE = re.compile(
    r"\b(?:cemetery|burial|grave|interment|lot|section|plot|row)\b",
    re.IGNORECASE,
)
_Sterbhagen_ROW_RE = re.compile(r"\S,\s.*\boo\b\s.*?,\s")
_YEAR_RE = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")


class DocumentFormat(str, Enum):
    """A document's layout family, as content-sniffed from the document."""

    REG_FM = "REG-FM"
    MARR = "MARR"
    REG_P = "REG-P"
    EWZ = "EWZ"
    GEDLIST = "GEDLIST"
    CEM = "CEM"
    SPOUSE = "SPOUSE"
    Sterbhagen = "Sterbhagen"
    OTHERH = "OTHERH"
    PROSE = "PROSE"
    UNKNOWN = "UNKNOWN"


# Refusal reason codes.  A detection refusal and a parse refusal share one
# vocabulary so a DEBUG line from either layer names the same condition.
REFUSAL_EMPTY_DOCUMENT = "empty-document"
REFUSAL_AMBIGUOUS_HEADER = "ambiguous-header"
REFUSAL_CONFLICTING_HEADERS = "conflicting-headers"
REFUSAL_MISSING_ROLES = "missing-roles"
REFUSAL_NO_PARSER = "no-parser-registered"
REFUSAL_PARSER_ERROR = "parser-error"

#: Refusals that describe the *registry's* state rather than the document.
#: They are never cached: registering a parser later in the same process (or
#: fixing a broken one) must take effect on the next call, and the cache key
#: deliberately does not include the registry.
_UNCACHEABLE_REFUSALS = frozenset({REFUSAL_NO_PARSER, REFUSAL_PARSER_ERROR})


@dataclass(frozen=True)
class ParsedRecord:
    """One record row as a parser read it.

    Only fields the parser actually read are set; every other field stays
    ``None``.  ``raw_line`` is the source row the record came from, so a fact
    built from it can cite a verbatim evidence snippet.  ``role`` says what
    the row is about (``"person"`` unless a format needs otherwise), and
    ``kind`` names the record's event class (``"birth"``, ``"death"``,
    ``"marriage"``, ``"burial"``, ...) when the document states one.
    """

    row_index: int
    raw_line: str
    role: str = "person"
    kind: str | None = None
    name: str | None = None
    sex: str | None = None
    birth_date: str | None = None
    birth_place: str | None = None
    death_date: str | None = None
    death_place: str | None = None
    father: str | None = None
    mother: str | None = None
    spouse: str | None = None
    child: str | None = None
    #: The record's own event date/place when the record is about an event
    #: rather than a person (a marriage, a burial).  Kept separate from the
    #: birth/death fields so a parser cannot pass a marriage date off as a
    #: birth date.
    event_date: str | None = None
    event_place: str | None = None


@dataclass(frozen=True)
class ParsedDocument:
    """A document's parsed records plus the provenance the cache keys on."""

    format: DocumentFormat
    parser_version: str
    records: tuple[ParsedRecord, ...] = ()
    refusal_reason: str | None = None
    header_line_index: int | None = None
    document_url: str = ""


@dataclass(frozen=True)
class FormatDetection:
    """``detect_document_format_details``' answer: the format, where its
    header sits, and -- when the answer is ``UNKNOWN`` -- the named reason."""

    format: DocumentFormat
    header_line_index: int | None = None
    reason: str | None = None


# A parser reads a document's text and returns its records.  It may assume the
# format was already content-sniffed; it must not re-dispatch on the URL.
Parser = Callable[[str], Iterable[ParsedRecord]]

#: Format -> parser.  Empty in this slice: the parser layers land later, and
#: an unknown format is never dispatched anywhere.
_PARSERS: dict[DocumentFormat, Parser] = {}


def register_parser(format: DocumentFormat, parser: Parser) -> None:
    """Register ``parser`` for ``format`` (replacing any previous entry).

    ``UNKNOWN`` is not a format a parser can claim -- it is the absence of a
    classification -- so registering one is a programming error, not a
    runtime condition.
    """
    if format is DocumentFormat.UNKNOWN:
        raise ValueError("a parser cannot claim DocumentFormat.UNKNOWN")
    if not callable(parser):
        raise TypeError("parser must be callable")
    _PARSERS[format] = parser


def unregister_parser(format: DocumentFormat) -> None:
    """Remove a registered parser; a no-op when none is registered."""
    _PARSERS.pop(format, None)


def registered_formats() -> tuple[DocumentFormat, ...]:
    """The formats that currently have a parser, in declaration order."""
    return tuple(f for f in DocumentFormat if f in _PARSERS)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def _is_columnar_line(line: str) -> bool:
    """Does this line have the shape of a fixed-width table header?

    Mirrors ``registers.is_columnar_register``'s geometry (column 0, at least
    three runs of two-or-more spaces) but does not require one of that
    function's Bessarabian-register keywords: CEM and SPOUSE headers need not
    contain one, and their own signatures are the evidence.
    """
    from .registers import _SHEET_LABEL_LINE_RE  # local: keeps import light

    if not line or line[0].isspace():
        return False
    if _SHEET_LABEL_LINE_RE.match(line):
        return False
    return len(re.findall(r" {2,}", line)) >= _MIN_COLUMN_GAPS


def _columnar_header_lines(lines: Sequence[str]) -> list[tuple[int, str]]:
    """Every column-0 table-header-shaped line in the scan window that has at
    least ``_MIN_TABLE_ROWS`` non-blank lines after it."""
    found: list[tuple[int, str]] = []
    for i, line in enumerate(lines[:_HEADER_SCAN_LINES]):
        if not _is_columnar_line(line):
            continue
        if sum(1 for nxt in lines[i + 1:] if nxt.strip()) < _MIN_TABLE_ROWS:
            continue
        found.append((i, line))
    return found


def _header_signature(
    low: str,
) -> tuple[set[DocumentFormat], bool, bool]:
    """Classify one header line's own column labels.

    Returns ``(complete_formats, ambiguous, missing_roles)``:

    * ``complete_formats`` -- families this single line fully identifies;
    * ``ambiguous`` -- the line identifies more than one family, so its
      columns cannot be one table's (refuse; do not pick one);
    * ``missing_roles`` -- the line names one member of a known role pair (or
      a role family with no name column) without completing it.  A header
      that merely looks like an unrecognised table is not in this set: that
      is ``OTHERH``'s business.
    """
    has_name = any(token in low for token in _NAME_LABEL_TOKENS)
    groom = "groom" in low
    bride = "bride" in low
    father = "father" in low
    mother = "mother" in low
    parents = bool(re.search(r"\bparents?\b", low))
    spouse = bool(re.search(r"\bspouse\b", low))
    film = "film" in low
    frame = "frame" in low
    birth = "birth" in low or "born" in low
    cem_tokens = set(_CEM_TOKEN_RE.findall(low))

    complete: set[DocumentFormat] = set()
    if groom and bride and has_name:
        complete.add(DocumentFormat.MARR)
    if father and mother and has_name:
        complete.add(DocumentFormat.REG_FM)
    if parents and not (father and mother) and has_name:
        complete.add(DocumentFormat.REG_P)
    if film and frame and birth and has_name:
        complete.add(DocumentFormat.EWZ)
    if spouse and has_name:
        complete.add(DocumentFormat.SPOUSE)
    if len(cem_tokens) >= 2 and has_name:
        complete.add(DocumentFormat.CEM)

    ambiguous = len(complete) > 1
    missing = False
    if not complete:
        if groom or bride:
            missing = True
        elif father or mother:
            missing = not parents
        elif parents:
            missing = True  # a "Parents" column with no name column
        elif film or frame:
            missing = True  # an EWZ header missing part of its signature
        elif spouse:
            missing = True  # a spouse column with no name column
    return complete, ambiguous, missing


def detect_document_format_details(text: str | None) -> FormatDetection:
    """Classify a document from its content, fail-closed, with the reason."""
    if not text or not text.strip():
        return FormatDetection(
            DocumentFormat.UNKNOWN, None, REFUSAL_EMPTY_DOCUMENT
        )

    lines = text.splitlines()

    legend_index: int | None = None
    for i, line in enumerate(lines[:_GEDLIST_SCAN_LINES]):
        if all(signature in line for signature in _GEDLIST_LEGEND):
            legend_index = i
            break

    rens_rows = [
        i
        for i, line in enumerate(lines[:_HEADER_SCAN_LINES])
        if _Sterbhagen_ROW_RE.search(line)
    ]

    columnar = _columnar_header_lines(lines)

    matches: dict[DocumentFormat, list[int]] = {}
    ambiguous_index: int | None = None
    missing_index: int | None = None

    for i, line in columnar:
        complete, ambiguous, missing = _header_signature(line.lower())
        if ambiguous and ambiguous_index is None:
            ambiguous_index = i
        for fmt in complete:
            matches.setdefault(fmt, []).append(i)
        if missing and not complete and missing_index is None:
            missing_index = i

    if legend_index is not None:
        matches.setdefault(DocumentFormat.GEDLIST, []).append(legend_index)
    if len(rens_rows) >= _Sterbhagen_MIN_ROWS:
        matches.setdefault(DocumentFormat.Sterbhagen, []).append(rens_rows[0])

    if ambiguous_index is not None:
        return FormatDetection(
            DocumentFormat.UNKNOWN, ambiguous_index, REFUSAL_AMBIGUOUS_HEADER
        )

    if len(matches) > 1:
        first = min(index for indexes in matches.values() for index in indexes)
        return FormatDetection(
            DocumentFormat.UNKNOWN, first, REFUSAL_CONFLICTING_HEADERS
        )

    if matches:
        (fmt, indexes), = matches.items()
        first = indexes[0]
        # A sigil list and a village list are row signatures, not headers;
        # every table family is one table per document.  A second header for
        # the same family is a multi-section compilation whose sections share
        # geometry but not semantics -- refuse rather than parse the second
        # section as the first.
        if fmt not in (DocumentFormat.GEDLIST, DocumentFormat.Sterbhagen) and len(indexes) > 1:
            return FormatDetection(
                DocumentFormat.UNKNOWN, first, REFUSAL_CONFLICTING_HEADERS
            )
        return FormatDetection(fmt, first)

    if missing_index is not None:
        return FormatDetection(
            DocumentFormat.UNKNOWN, missing_index, REFUSAL_MISSING_ROLES
        )

    # A table with a header no signature claims is the survey's OTHERH bucket;
    # more than one such header is a compilation, refused above by the shape
    # rule below.
    if len(columnar) > 1:
        return FormatDetection(
            DocumentFormat.UNKNOWN, columnar[0][0], REFUSAL_CONFLICTING_HEADERS
        )
    if columnar:
        return FormatDetection(DocumentFormat.OTHERH, columnar[0][0])

    return FormatDetection(DocumentFormat.PROSE, None)


def detect_document_format(text: str | None) -> DocumentFormat:
    """The document's layout family from content alone (URL-independent).

    Returns :class:`DocumentFormat`; use
    :func:`detect_document_format_details` when the refusal reason and header
    position are needed (the parse path does).
    """
    return detect_document_format_details(text).format


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def parse_document(
    text: str | None,
    url: str = "",
    parser_version: str = PARSER_VERSION,
) -> ParsedDocument:
    """Detect and parse a document into format-neutral records.

    ``url`` is provenance only -- it never influences detection.  Every
    failure path returns an empty record set with a named refusal:

    * ``UNKNOWN`` carries the detection refusal (empty document, ambiguous or
      conflicting header, missing roles);
    * a recognised format with no registered parser is
      ``no-parser-registered`` -- the state of every format in this slice;
    * a parser that raises, or returns something other than
      :class:`ParsedRecord`, is ``parser-error`` and contributes no records.
      A half-emitted record set is never trusted.
    """
    detection = detect_document_format_details(text)
    fmt = detection.format
    if fmt is DocumentFormat.UNKNOWN:
        return ParsedDocument(
            format=fmt,
            parser_version=parser_version,
            records=(),
            refusal_reason=detection.reason,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    parser = _PARSERS.get(fmt)
    if parser is None:
        return ParsedDocument(
            format=fmt,
            parser_version=parser_version,
            records=(),
            refusal_reason=REFUSAL_NO_PARSER,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    try:
        produced = tuple(parser(text or ""))
    except Exception as exc:  # fail closed: a broken parser is a refusal
        logger.warning(
            "non-bessarabian parser failed: format=%s url=%s error=%s",
            fmt.value,
            url,
            type(exc).__name__,
        )
        return ParsedDocument(
            format=fmt,
            parser_version=parser_version,
            records=(),
            refusal_reason=REFUSAL_PARSER_ERROR,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    if not all(isinstance(record, ParsedRecord) for record in produced):
        logger.warning(
            "non-bessarabian parser contract violation: format=%s url=%s",
            fmt.value,
            url,
        )
        return ParsedDocument(
            format=fmt,
            parser_version=parser_version,
            records=(),
            refusal_reason=REFUSAL_PARSER_ERROR,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    return ParsedDocument(
        format=fmt,
        parser_version=parser_version,
        records=produced,
        refusal_reason=None,
        header_line_index=detection.header_line_index,
        document_url=url,
    )


# ---------------------------------------------------------------------------
# Parsed-document cache
# ---------------------------------------------------------------------------

#: Subdirectory of the response-cache root that holds parsed documents.  It is
#: a sibling of the response entries, never a replacement for them: this cache
#: only ever reads and writes ``<cache_dir>/parsed_documents/<key>.json``.
PARSED_CACHE_DIRNAME = "parsed_documents"

#: On-disk entry schema.  A different value is a corrupt/foreign entry, not a
#: migration: the cache is a pure optimisation and is rebuilt from source.
PARSED_CACHE_SCHEMA = 1

#: How many parsed documents the in-process LRU keeps.  A parsed entry is the
#: records only (not the source text), so this bounds memoised row data, and
#: the number of distinct documents an unbatched crawl can reach is already
#: bounded by the request budget (INV-04).
_MEMORY_CACHE_MAX_ENTRIES = 64

#: ``(document_url, parser_version, sha256(document_text))`` -> parsed result.
_MEMORY_CACHE: "OrderedDict[tuple[str, str, str], ParsedDocument]" = OrderedDict()

#: Process-lifetime counters.  Read them with :func:`parsed_cache_stats`.
_CACHE_STATS = {"hit": 0, "miss": 0, "corrupt": 0}


def document_content_hash(text: str | None) -> str:
    """The sha256 of the document bytes, as the cache identity sees them."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _cache_identity_key(
    document_url: str, parser_version: str, source_sha256: str
) -> str:
    """The on-disk filename stem: sha256 of the canonical identity tuple."""
    payload = json.dumps(
        {
            "document_url": document_url or "",
            "parser_version": parser_version,
            "source_sha256": source_sha256,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parsed_cache_key(
    document_url: str, parser_version: str, document_text: str | None
) -> str:
    """The deterministic cache key for one (url, parser version, content).

    Any of the three changing yields a different key, so the previous entry
    is simply not found -- invalidation needs no bookkeeping.
    """
    return _cache_identity_key(
        document_url, parser_version, document_content_hash(document_text)
    )


def _cache_dir_root(cache_dir: Path | str | None) -> Path | None:
    return None if cache_dir is None else Path(cache_dir)


def _cache_entry_path(base: Path, key: str) -> Path:
    return base / PARSED_CACHE_DIRNAME / f"{key}.json"


def _ensure_directory(path: Path) -> None:
    """Create ``path``, healing a broken symlink (mirrors ``cache_store``)."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except FileExistsError:
        if path.is_symlink():
            path.unlink()
            path.mkdir(parents=True, exist_ok=True)
        else:
            raise


_RECORD_FIELDS = {f.name for f in fields(ParsedRecord)}


def _record_to_dict(record: ParsedRecord) -> dict:
    return {f.name: getattr(record, f.name) for f in fields(ParsedRecord)}


def _record_from_dict(data: object) -> ParsedRecord:
    """Rebuild one record, rejecting any payload the writer did not produce.

    Unknown keys are rejected rather than ignored: a field the writer did not
    know (or a rename mid-flight) would otherwise be silently dropped and the
    fact it carried lost.
    """
    if not isinstance(data, dict):
        raise ValueError("record entry is not an object")
    unknown = set(data) - _RECORD_FIELDS
    if unknown:
        raise ValueError(f"record entry has unknown fields: {sorted(unknown)}")
    row_index = data.get("row_index")
    if not isinstance(row_index, int) or isinstance(row_index, bool):
        raise ValueError("record row_index is not an integer")
    raw_line = data.get("raw_line")
    if not isinstance(raw_line, str):
        raise ValueError("record raw_line is not a string")
    values = {}
    for name in _RECORD_FIELDS - {"row_index", "raw_line"}:
        value = data.get(name)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"record field {name} is not a string")
        values[name] = value
    values.setdefault("role", None)
    if values["role"] is None:
        values["role"] = "person"
    return ParsedRecord(row_index=row_index, raw_line=raw_line, **values)


def _document_to_dict(parsed: ParsedDocument, source_sha256: str) -> dict:
    """The serialisable entry: provenance plus records, never the source."""
    return {
        "schema": PARSED_CACHE_SCHEMA,
        "format": parsed.format.value,
        "parser_version": parsed.parser_version,
        "source_sha256": source_sha256,
        "document_url": parsed.document_url,
        "refusal_reason": parsed.refusal_reason,
        "header_line_index": parsed.header_line_index,
        "records": [_record_to_dict(record) for record in parsed.records],
    }


def _document_from_dict(
    data: object,
    *,
    expected_url: str,
    expected_version: str,
    expected_sha256: str,
) -> ParsedDocument:
    """Rebuild a cached document, or raise ``ValueError`` if it is not ours.

    The identity checks are redundant with the filename's own hash (the key
    already includes all three), which is the point: a file copied, renamed or
    hand-edited into another key's slot must not be trusted.
    """
    if not isinstance(data, dict):
        raise ValueError("cache entry is not an object")
    if data.get("schema") != PARSED_CACHE_SCHEMA:
        raise ValueError("cache entry schema mismatch")
    if data.get("source_sha256") != expected_sha256:
        raise ValueError("cache entry content hash mismatch")
    if data.get("parser_version") != expected_version:
        raise ValueError("cache entry parser version mismatch")
    if (data.get("document_url") or "") != (expected_url or ""):
        raise ValueError("cache entry url mismatch")
    try:
        fmt = DocumentFormat(data.get("format"))
    except ValueError:
        raise ValueError("cache entry format is not a known DocumentFormat")
    refusal_reason = data.get("refusal_reason")
    if refusal_reason is not None and not isinstance(refusal_reason, str):
        raise ValueError("cache entry refusal reason is not a string")
    header_line_index = data.get("header_line_index")
    if header_line_index is not None and (
        not isinstance(header_line_index, int) or isinstance(header_line_index, bool)
    ):
        raise ValueError("cache entry header index is not an integer")
    records = data.get("records")
    if not isinstance(records, list):
        raise ValueError("cache entry records is not a list")
    return ParsedDocument(
        format=fmt,
        parser_version=expected_version,
        records=tuple(_record_from_dict(record) for record in records),
        refusal_reason=refusal_reason,
        header_line_index=header_line_index,
        document_url=expected_url,
    )


def _memory_get(
    key: tuple[str, str, str],
) -> ParsedDocument | None:
    entry = _MEMORY_CACHE.get(key)
    if entry is not None:
        _MEMORY_CACHE.move_to_end(key)
    return entry


def _memory_put(key: tuple[str, str, str], parsed: ParsedDocument) -> None:
    _MEMORY_CACHE[key] = parsed
    _MEMORY_CACHE.move_to_end(key)
    while len(_MEMORY_CACHE) > _MEMORY_CACHE_MAX_ENTRIES:
        _MEMORY_CACHE.popitem(last=False)


def _read_disk_entry(
    base: Path,
    key: str,
    *,
    expected_url: str,
    expected_version: str,
    expected_sha256: str,
) -> ParsedDocument | None:
    """One entry from disk, or ``None`` for a miss.

    A missing file is an ordinary miss.  Anything unreadable or unparseable is
    reported once (no names, path + reason only), counted under ``corrupt``
    and treated exactly like a miss -- a bad file can never crash a crawl or
    inject a half-record into the export.
    """
    path = _cache_entry_path(base, key)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        _CACHE_STATS["corrupt"] += 1
        logger.warning(
            "parsed-document cache unreadable (ignored): path=%s error=%s",
            path,
            type(exc).__name__,
        )
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        return _document_from_dict(
            data,
            expected_url=expected_url,
            expected_version=expected_version,
            expected_sha256=expected_sha256,
        )
    except ValueError as exc:
        _CACHE_STATS["corrupt"] += 1
        logger.warning(
            "parsed-document cache corrupt (ignored): path=%s reason=%s", path, exc
        )
        return None


def _write_disk_entry(
    base: Path, key: str, parsed: ParsedDocument, source_sha256: str
) -> None:
    """Atomically replace one entry; a failure is a warning, never an error."""
    path = _cache_entry_path(base, key)
    try:
        _ensure_directory(path.parent)
        payload = json.dumps(
            _document_to_dict(parsed, source_sha256),
            sort_keys=True,
            ensure_ascii=False,
        )
        tmp_path = path.with_name(path.name + ".tmp")
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, path)
    except OSError as exc:
        logger.warning(
            "parsed-document cache write failed (ignored): path=%s error=%s",
            path,
            type(exc).__name__,
        )


def parse_document_cached(
    text: str | None,
    url: str = "",
    *,
    parser_version: str = PARSER_VERSION,
    cache_dir: Path | str | None = None,
) -> tuple[ParsedDocument, bool]:
    """Parse a document, reusing a cached parse when the identity matches.

    Returns ``(parsed_document, cache_hit)``.  The identity is
    ``(document_url, parser_version, sha256(document_text))``; a parser-version
    bump, a changed document or a different URL is a different key and so a
    miss, with no invalidation pass needed.

    ``cache_dir`` is the response-cache root (the parsed entries live in its
    ``parsed_documents`` subdirectory).  ``None`` disables the cache entirely
    -- the ``--no-cache`` path -- so no memory entry is read or written and no
    file appears under a cache directory.

    Registry-dependent refusals (``no-parser-registered``, ``parser-error``)
    are never cached: they describe the process, not the document, so a parser
    registered or fixed later must take effect on the next call.
    """
    base = _cache_dir_root(cache_dir)
    source_sha256 = document_content_hash(text)
    key = (url or "", parser_version, source_sha256)

    if base is not None:
        cached = _memory_get(key)
        if cached is not None:
            _CACHE_STATS["hit"] += 1
            return cached, True

        cached = _read_disk_entry(
            base,
            _cache_identity_key(url, parser_version, source_sha256),
            expected_url=url,
            expected_version=parser_version,
            expected_sha256=source_sha256,
        )
        if cached is not None:
            _CACHE_STATS["hit"] += 1
            _memory_put(key, cached)
            return cached, True

    _CACHE_STATS["miss"] += 1
    parsed = parse_document(text, url, parser_version)

    if base is not None and parsed.refusal_reason not in _UNCACHEABLE_REFUSALS:
        _memory_put(key, parsed)
        _write_disk_entry(
            base,
            _cache_identity_key(url, parser_version, source_sha256),
            parsed,
            source_sha256,
        )

    return parsed, False


def clear_parsed_document_cache() -> None:
    """Drop every in-process entry (the on-disk entries are untouched)."""
    _MEMORY_CACHE.clear()


def reset_parsed_cache_stats() -> None:
    """Zero the hit/miss/corrupt counters (they are process-lifetime)."""
    for name in _CACHE_STATS:
        _CACHE_STATS[name] = 0


def parsed_cache_stats() -> dict[str, int]:
    """Cache counters plus the live LRU size, for tests and diagnostics."""
    return {
        **_CACHE_STATS,
        "memory_entries": len(_MEMORY_CACHE),
        "memory_max_entries": _MEMORY_CACHE_MAX_ENTRIES,
    }


# ---------------------------------------------------------------------------
# Candidate projection (the extraction seam)
# ---------------------------------------------------------------------------


@dataclass
class NonBessarabianResult:
    """Facts for the crawl subject from a non-Bessarabian document.

    The three lists hold the same fact types ``extraction.FamilySheetResult``
    carries, in the same order the register path produces them, so the caller
    folds them with no type-specific handling.  ``format``/``refusal_reason``
    are the per-document observability record; ``cache_hit`` is set by the
    parsed-document cache when one is enabled.
    """

    person_facts: list = field(default_factory=list)
    parent_child_facts: list = field(default_factory=list)
    marriages: list = field(default_factory=list)
    format: DocumentFormat = DocumentFormat.UNKNOWN
    refusal_reason: str | None = None
    cache_hit: bool = False


_variant_table_cache = None


def _variants():
    """The spelling-variant table, read once per process (mirrors
    ``registers._variants``; INV-02 matching never uses edit distance)."""
    global _variant_table_cache
    if _variant_table_cache is None:
        from .normalization import load_variant_table

        _variant_table_cache = load_variant_table()
    return _variant_table_cache


def _identity(given: str, surname: str):
    from .normalization import person_identity_key

    return person_identity_key(given, surname, _variants())


def _year_of(date: str | None) -> str | None:
    """The four-digit year a stated date carries, or None."""
    if not date:
        return None
    match = _YEAR_RE.search(date)
    return match.group(1) if match else None


def _split_full_name(raw: str | None) -> tuple[str, str]:
    """Split a record name into (given, surname) via extraction's helper.

    Imported lazily: ``extraction`` imports this module inside
    ``extract_relatives``, so a module-scope import would be circular.
    """
    if not raw:
        return "", ""
    from .extraction import split_full_name

    return split_full_name(raw)


def _project_records(
    parsed: ParsedDocument,
    subject_given: str,
    subject_surname: str,
    result: NonBessarabianResult,
) -> None:
    """Project a parsed document's records into subject-relative facts.

    INV-01: only records that name the crawl subject emit anything.  A
    register states one event per row and a list states one person per row,
    so the subject's own row is the only evidence this document has about
    them; replaying every other row as if it were the subject would attribute
    strangers' dates to the subject.

    Dedup keys are the fact's own natural key, so a parser that repeats a row
    (or a cache replay) cannot double-emit.  No surname is inferred here: a
    parent cell is passed through exactly as the parser read it, and a
    format that needs an implied surname must resolve it in its own parser.
    """
    from .extraction import MarriageFact, ParentChildFact, PersonFact

    url = parsed.document_url
    want = _identity(subject_given, subject_surname)

    seen_person: set[tuple] = set()
    seen_parent_child: set[tuple] = set()
    seen_marriage: set[tuple] = set()

    for record in parsed.records:
        given, surname = _split_full_name(record.name)
        subject_is_subject = bool(record.name) and _identity(given, surname) == want

        if subject_is_subject:
            birth_year = _year_of(record.birth_date)
            death_year = _year_of(record.death_date)
            fact_key = (
                record.name,
                birth_year,
                record.birth_place,
                death_year,
                record.death_place,
            )
            if fact_key not in seen_person:
                seen_person.add(fact_key)
                evidence = {
                    name: record.raw_line
                    for name, value in (
                        ("birth_year", birth_year),
                        ("birth_place", record.birth_place),
                        ("death_year", death_year),
                        ("death_place", record.death_place),
                        ("sex", record.sex),
                    )
                    if value
                }
                result.person_facts.append(
                    PersonFact(
                        record.name,
                        birth_year,
                        record.birth_place,
                        death_year,
                        record.death_place,
                        record.sex,
                        None,
                        True,
                        document_url=url,
                        evidence=evidence,
                    )
                )

            child_birth_year = _year_of(record.birth_date)
            for parent_name, parent_sex, other_parent in (
                (record.father, "M", record.mother),
                (record.mother, "F", record.father),
            ):
                if not parent_name:
                    continue
                pc_key = (parent_name, record.name, child_birth_year)
                if pc_key in seen_parent_child:
                    continue
                seen_parent_child.add(pc_key)
                result.parent_child_facts.append(
                    ParentChildFact(
                        parent_name,
                        record.name,
                        url,
                        record.raw_line[:400],
                        child_birth_year=child_birth_year,
                        child_birth_place=record.birth_place,
                        co_parent_name=other_parent or None,
                        # The parent side is named by a parent cell, so it
                        # earns the crawl's bounded parent-cell hop.  The
                        # origin stays None: whether this family's cells
                        # behave like a Bessarabian register's independent
                        # father/mother columns is a per-parser question, not
                        # this generic projection's to assume.
                        parent_cell_only=True,
                        parent_sex=parent_sex,
                    )
                )

        # A parent-child record whose child column is the subject (the parent
        # row is this document's record about the subject's parent).
        if record.child:
            child_given, child_surname = _split_full_name(record.child)
            if record.name and _identity(child_given, child_surname) == want:
                pc_key = (record.name, record.child, _year_of(record.birth_date))
                if pc_key not in seen_parent_child:
                    seen_parent_child.add(pc_key)
                    result.parent_child_facts.append(
                        ParentChildFact(
                            record.name,
                            record.child,
                            url,
                            record.raw_line[:400],
                            child_birth_year=_year_of(record.birth_date),
                            child_birth_place=record.birth_place,
                            parent_cell_only=True,
                        )
                    )

        # A marriage record states two full names.  The subject may be either
        # side; the pair is emitted subject-first so the two orderings of the
        # same row cannot produce two facts.
        if record.spouse:
            spouse_given, spouse_surname = _split_full_name(record.spouse)
            if subject_is_subject:
                spouse_a, spouse_b = record.name, record.spouse
            elif _identity(spouse_given, spouse_surname) == want:
                spouse_a, spouse_b = record.spouse, record.name
            else:
                spouse_a = spouse_b = None
            if spouse_a and spouse_b:
                couple = tuple(sorted((spouse_a, spouse_b)))
                year = _year_of(record.event_date)
                marriage_key = (*couple, year, record.event_place)
                if marriage_key not in seen_marriage:
                    seen_marriage.add(marriage_key)
                    result.marriages.append(
                        MarriageFact(
                            spouse_a=spouse_a,
                            spouse_b=spouse_b,
                            marriage_year=year,
                            marriage_place=record.event_place,
                            document_url=url,
                            evidence_snippet=record.raw_line[:400],
                        )
                    )


def non_bessarabian_candidates(
    document_text: str,
    subject_given: str,
    subject_surname: str,
    document_url: str,
    *,
    subject_birth_year: str | None = None,
    subject_birth_place: str | None = None,
    cache_dir: Path | str | None = None,
    parser_version: str = PARSER_VERSION,
) -> NonBessarabianResult:
    """Facts about the crawl subject from a non-Bessarabian document.

    Returns an empty result today: no parser is registered, so
    ``parse_document`` refuses each recognised format with
    ``no-parser-registered`` and the extraction call site is a no-op.  A
    later slice registers a parser and this function starts producing facts
    through the same subject-relative projection, with no change at the call
    site.

    ``subject_birth_year``/``subject_birth_place`` are accepted for parity
    with ``registers.register_candidates``; a format whose rows can resolve a
    same-named subject by birth data Siedkamp read them, and no format in this
    slice does.  ``cache_dir`` is the response-cache root: parsed documents are
    memoised in-process and, when it is not ``None``, persisted under
    ``<cache_dir>/parsed_documents/``; ``None`` disables the cache entirely.
    """
    parsed, cache_hit = parse_document_cached(
        document_text,
        document_url,
        parser_version=parser_version,
        cache_dir=cache_dir,
    )
    result = NonBessarabianResult(
        format=parsed.format,
        refusal_reason=parsed.refusal_reason,
        cache_hit=cache_hit,
    )

    if parsed.format is not DocumentFormat.UNKNOWN:
        # One line per recognised document: format, row count, cache outcome,
        # parser version and refusal reason.  The URL is provenance (the
        # survey's rule); names are never logged.
        logger.debug(
            "non-bessarabian document: format=%s rows=%d cache=%s "
            "parser_version=%s refusal=%s url=%s",
            parsed.format.value,
            len(parsed.records),
            "hit" if result.cache_hit else "miss",
            parsed.parser_version,
            parsed.refusal_reason or "none",
            document_url,
        )

    if not parsed.records:
        return result

    _project_records(parsed, subject_given, subject_surname, result)
    return result
