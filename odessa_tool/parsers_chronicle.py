"""The CHRONICLE narrative index layout (M082/S01).

``docs/vital_record_formats.md`` measures the village-chronicle compilations:
narrative documents whose rows state a person in **given-first** order
followed by their ``born`` event, e.g.::

    Testdorf village chronicle, 1880-1920

    Anna Mustermann, born 12 Oct 1888 in Testdorf, son of Johann Mustermann
    and Maria Weber
    Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler and Anna
    Kessler

The row anchor is distinct from the PROSE layout's ``Surname, Given`` comma
form (:mod:`odessa_tool.parsers_prose_spouse_land`): a chronicle row prints
``Given Surname`` with **no comma** between the name tokens, then ``, born``.
Because the anchor shape is disjoint, a PROSE obituary row never matches the
chronicle grammar and stays PROSE.  Names are compared verbatim only -- the
``_NAME_TOKEN`` shape is reused from ``parsers_prose_spouse_land`` and nothing
here fuzzy-matches two spellings (INV-02).

This module ships **detection only**.  Its answers are content-only (the URL
never selects a layout) and it never imports ``DocumentFormat`` from
``non_bessarabian`` -- that would be a circular import at wiring time, so the
module names its own candidate ``format`` string, mirroring
:data:`odessa_tool.parsers_war.WAR_FORMAT`.

Wiring (S03 owns it)
--------------------
Nothing here is wired into the crawl by this module.  The pieces, in order:

1. **Detection claims a chronicle document ahead of the generic PROSE
   fallback.**  ``non_bessarabian._detect_with_satellite_parsers`` must consult
   :func:`detect_chronicle_layout` before its final ``return core``, so a
   document whose core classification would be ``PROSE``/``OTHERH``/``UNKNOWN``
   is claimed as ``CHRONICLE`` while a definitive register family is never
   re-bucketed (R118).
2. **Register the parser.**  ``non_bessarabian.register_parser`` gets a
   format-dispatching adapter that turns :func:`detect_chronicle_layout`'s
   refusals into ``ParsingRefusal(reason)`` rows.  Until that happens a
   detected-but-unparsed CHRONICLE document resolves to
   ``no-parser-registered`` -- the designed intermediate state (MEM1209).
3. **Bump ``non_bessarabian.PARSER_VERSION``.**  The parsed-document cache
   keys on that value, so the bump is what lets the new detection ever see a
   document cached under an earlier classification.

Fail-closed refusals (document-deterministic, therefore cacheable):

* ``chronicle-layout-unreadable`` -- not enough given-first ``born`` rows to
  trust the grammar (the all-or-nothing floor the other parsers set);
* ``chronicle-layout-ambiguous`` -- the document also carries a recognized
  columnar table header, a mixed narrative+table compilation whose section
  boundaries this module cannot establish.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: The candidate ``format`` string.  Mirrors ``WAR_FORMAT``: the module names
#: its own bucket value rather than importing the enum from
#: ``non_bessarabian`` (which imports this module at wiring time).
CHRONICLE_FORMAT = "CHRONICLE"

#: The document does not state enough given-first ``born`` rows to be read.
REFUSAL_CHRONICLE_LAYOUT = "chronicle-layout-unreadable"
#: The document mixes chronicle rows with a columnar table header.
REFUSAL_CHRONICLE_AMBIGUOUS = "chronicle-layout-ambiguous"

#: The fewest chronicle rows a document must state before the grammar is
#: trusted.  Mirrors ``parsers_prose_spouse_land._MIN_PROSE_ROWS``: the floor
#: is what makes the shape evidence of a grammar rather than coincidence.
_MIN_CHRONICLE_ROWS = 3

#: A name token: capitalized start, no whitespace.  Identical in intent to
#: ``parsers_prose_spouse_land._NAME_TOKEN`` -- names are validated verbatim,
#: never fuzzy-matched (INV-02).
_NAME_TOKEN = r"[A-ZÀ-Ý][\wÀ-ÿ'’.\-]+"

#: The chronicle row anchor: a **given-first** full name (two or three
#: capitalized tokens with **no comma between them**), then ``, born``
#: (case-insensitive).  This is disjoint from PROSE's ``Surname, Given``
#: comma anchor, so a PROSE obituary row never matches.
_CHRONICLE_ROW_RE = re.compile(
    rf"^(?P<name>{_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{1,2}})\s*,\s*(?i:born)\b"
)


@dataclass(frozen=True)
class ChronicleDetection:
    """A content-sniffed answer: the format, where its first row sits, why not."""

    format: str | None
    header_line_index: int | None = None
    reason: str | None = None


def detect_chronicle_layout(text: str | None) -> ChronicleDetection:
    """Classify a document as the CHRONICLE narrative index, or refuse by name.

    Content only: the URL never selects a layout.

    * no text -> ``empty-document`` (the name WAR/PSL reuse);
    * fewer than :data:`_MIN_CHRONICLE_ROWS` given-first ``born`` rows ->
      ``chronicle-layout-unreadable``;
    * enough rows **and** a recognized columnar table header elsewhere in the
      front matter -> ``chronicle-layout-ambiguous``: a mixed
      narrative+table compilation whose section boundaries cannot be
      established;
    * otherwise -> ``format="CHRONICLE"`` with ``header_line_index`` pointing
      at the first matching row (the title line is skipped, since the scan
      reports the first *row*, not the first non-blank line).
    """
    if not text or not text.strip():
        return ChronicleDetection(format=None, reason="empty-document")

    from .non_bessarabian import _HEADER_SCAN_LINES, _is_columnar_line

    lines = text.splitlines()
    row_indexes = [
        index for index, line in enumerate(lines) if _CHRONICLE_ROW_RE.match(line)
    ]
    if len(row_indexes) < _MIN_CHRONICLE_ROWS:
        return ChronicleDetection(format=None, reason=REFUSAL_CHRONICLE_LAYOUT)

    # A mixed compilation prints a fixed-width table header too; the row kind
    # (narrative sentence vs. table cell) would be a guess, so refuse by name.
    for line in lines[:_HEADER_SCAN_LINES]:
        if _is_columnar_line(line):
            return ChronicleDetection(
                format=None, reason=REFUSAL_CHRONICLE_AMBIGUOUS
            )

    return ChronicleDetection(
        format=CHRONICLE_FORMAT, header_line_index=row_indexes[0]
    )


def is_chronicle_document(text: str | None) -> bool:
    """Does this document belong to the CHRONICLE layout read here?

    Mirrors ``is_war_document`` / ``is_psl_document``.
    """
    return detect_chronicle_layout(text).format is not None
