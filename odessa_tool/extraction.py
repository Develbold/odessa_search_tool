"""Heuristic extraction of relatives from free-text ODESSA documents.

There is no structured API, so this module looks for relationship-
indicating phrases in English and German prose, plus higher-confidence
structured "family group sheet" style labels (``FATHER:``, ``Vater:``,
etc.). This is inherently noisy: expect false positives in multi-family
compilation documents (cemetery/village/church records) where several
unrelated families share a page, especially with common given names
reused across generations in one village. Every candidate carries a
confidence score and the exact evidence text so it can be reviewed by a
human in Gramps rather than trusted blindly.

To bound false attribution, patterns are only run in a text window around
places the subject's own name actually appears, not over an entire
document.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal

from .models import RelationCandidate, RelationType
from .normalization import normalize_name
from .parsing import split_paragraphs

PatternKind = Literal["relative", "self_alias"]

# Parts of one name are joined by horizontal whitespace only: [^\S\n] is
# "whitespace but not a newline". \s+ here would let a name run off the
# end of its line and take the first word of the next one -- harmless in
# prose, but most of this site is columnar index and cemetery lists where
# the next line is a different person's record, so "... son of Jakob" at
# the end of a Rehberg row followed by "ADLER, Boris" produced a
# "Jakob Adler" who does not exist, and hung a real parent-child edge
# off him.
_NAME_GROUP = r"([A-ZÀ-Ý][\wÀ-ÿ'.-]+(?:[^\S\n]+[A-ZÀ-Ý][\wÀ-ÿ'.-]+){0,3})"


@dataclass(frozen=True)
class RelationPattern:
    name: str
    regex: re.Pattern
    kind: PatternKind
    role: str
    confidence: float
    language: str
    relation_type: RelationType | None = None
    is_list: bool = False


PATTERNS: list[RelationPattern] = [
    # -- English narrative --------------------------------------------------
    # Note: only the keyword phrase is wrapped in an inline (?i:...) case-
    # insensitive group -- the whole pattern must NOT be compiled with
    # re.IGNORECASE, or _NAME_GROUP's capitalized-start requirement would
    # be defeated and it would swallow trailing lowercase words too.
    RelationPattern(
        "en_son_of", re.compile(rf"\b(?i:son of)\s+{_NAME_GROUP}"),
        "relative", "subject-is-child", 0.70, "en", "parent-child",
    ),
    RelationPattern(
        "en_daughter_of", re.compile(rf"\b(?i:daughter of)\s+{_NAME_GROUP}"),
        "relative", "subject-is-child", 0.70, "en", "parent-child",
    ),
    RelationPattern(
        "en_wife_of", re.compile(rf"\b(?i:wife of)\s+{_NAME_GROUP}"),
        "relative", "subject-is-spouse", 0.70, "en", "spouse",
    ),
    RelationPattern(
        "en_husband_of", re.compile(rf"\b(?i:husband of)\s+{_NAME_GROUP}"),
        "relative", "subject-is-spouse", 0.70, "en", "spouse",
    ),
    RelationPattern(
        "en_married", re.compile(rf"\b(?i:married)\s+(?:(?i:to)\s+)?{_NAME_GROUP}"),
        "relative", "subject-is-spouse", 0.60, "en", "spouse",
    ),
    RelationPattern(
        "en_brother_of", re.compile(rf"\b(?i:brother of)\s+{_NAME_GROUP}"),
        "relative", "subject-is-sibling", 0.65, "en", "sibling",
    ),
    RelationPattern(
        "en_sister_of", re.compile(rf"\b(?i:sister of)\s+{_NAME_GROUP}"),
        "relative", "subject-is-sibling", 0.65, "en", "sibling",
    ),
    # -- German narrative -----------------------------------------------------
    RelationPattern(
        "de_sohn_des", re.compile(rf"\bSohn (?:des|von)\s+{_NAME_GROUP}"),
        "relative", "subject-is-child", 0.70, "de", "parent-child",
    ),
    RelationPattern(
        "de_tochter_der", re.compile(rf"\bTochter (?:des|der|von)\s+{_NAME_GROUP}"),
        "relative", "subject-is-child", 0.70, "de", "parent-child",
    ),
    RelationPattern(
        "de_ehefrau", re.compile(rf"\bEhefrau (?:des|von)\s+{_NAME_GROUP}"),
        "relative", "subject-is-spouse", 0.70, "de", "spouse",
    ),
    RelationPattern(
        "de_ehemann", re.compile(rf"\bEhemann (?:der|von)\s+{_NAME_GROUP}"),
        "relative", "subject-is-spouse", 0.70, "de", "spouse",
    ),
    RelationPattern(
        "de_bruder_von", re.compile(rf"\bBruder (?:des|von)\s+{_NAME_GROUP}"),
        "relative", "subject-is-sibling", 0.65, "de", "sibling",
    ),
    RelationPattern(
        "de_schwester_von", re.compile(rf"\bSchwester (?:der|von)\s+{_NAME_GROUP}"),
        "relative", "subject-is-sibling", 0.65, "de", "sibling",
    ),
    # -- Maiden/married name markers (about the subject, not a relative) -----
    RelationPattern(
        "de_geb", re.compile(r"\bgeb\.\s+([A-ZÀ-Ý][\wÀ-ÿß'.-]+)"),
        "self_alias", "subject-birth-surname", 0.60, "de",
    ),
    RelationPattern(
        "de_verh", re.compile(r"\bverh\.\s+([A-ZÀ-Ý][\wÀ-ÿß'.-]+)"),
        "self_alias", "subject-married-surname", 0.55, "de",
    ),
    # -- Structured family-group-sheet labels (highest confidence) -----------
    RelationPattern(
        "label_father", re.compile(r"(?im)^\s*FATHER\s*:\s*(.+)$"),
        "relative", "father-is-object", 0.90, "en", "parent-child",
    ),
    RelationPattern(
        "label_mother", re.compile(r"(?im)^\s*MOTHER\s*:\s*(.+)$"),
        "relative", "mother-is-object", 0.90, "en", "parent-child",
    ),
    RelationPattern(
        "label_spouse", re.compile(r"(?im)^\s*(?:SPOUSE|WIFE|HUSBAND)\s*:\s*(.+)$"),
        "relative", "subject-is-spouse", 0.90, "en", "spouse",
    ),
    RelationPattern(
        "label_children", re.compile(r"(?im)^\s*CHILDREN\s*:\s*(.+)$"),
        "relative", "subject-is-parent-list", 0.85, "en", "parent-child", is_list=True,
    ),
    RelationPattern(
        "de_label_vater", re.compile(r"(?im)^\s*Vater\s*:\s*(.+)$"),
        "relative", "father-is-object", 0.90, "de", "parent-child",
    ),
    RelationPattern(
        "de_label_mutter", re.compile(r"(?im)^\s*Mutter\s*:\s*(.+)$"),
        "relative", "mother-is-object", 0.90, "de", "parent-child",
    ),
    RelationPattern(
        "de_label_kinder", re.compile(r"(?im)^\s*Kinder\s*:\s*(.+)$"),
        "relative", "subject-is-parent-list", 0.85, "de", "parent-child", is_list=True,
    ),
]

_FAMILY_SHEET_LABEL_RE = re.compile(r"(?i)^\s*(husband|wife|father|mother|children)\s*(\d+)?\s*:\s*(.*)$")
_CHILD_CONTINUATION_RE = re.compile(r"^\s{4,}([A-ZÀ-Ý][\wÀ-ÿ'.-]*)(?:\s|$)")
_FIELD_SPLIT_RE = re.compile(r"\s{2,}")
# The PersonFact fields that can carry per-field matched-row evidence
# (R015) and per-field winner provenance (R016). Marriage fields are
# deliberately absent: MarriageFact carries its own document_url already.
_FACT_EVIDENCE_FIELDS = ("birth_year", "birth_place", "death_year", "death_place", "sex")
# What a remarks cell opens with: "d." died, "m." married, "b." born,
# "geb."/"verh." maiden/married name. Used to tell a remarks column that
# has slid left apart from a genuine birth date/place cell.
_REMARK_PREFIX_RE = re.compile(r"(?i)^(?:d|m|b|geb|verh|gest)\.\s")

_MONTH_RE = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*"
_DATE_SPAN_RE = re.compile(rf"^(?:\d{{1,2}}\s+)?(?:{_MONTH_RE}\.?\s+)?\d{{3,4}}\b", re.IGNORECASE)
_DATE_WITH_PLACE_RE = re.compile(
    rf"^(?P<date>(?:\d{{1,2}}\s+)?(?:{_MONTH_RE}\.?\s+)?\d{{3,4}})\s*(?:in\s+(?P<place>.+))?$",
    re.IGNORECASE,
)


def _split_fields(rest: str) -> list[str]:
    return [f for f in _FIELD_SPLIT_RE.split(rest.strip()) if f]


def _split_date_place(field: str) -> tuple[str | None, str | None]:
    """Split a combined "date place" table cell (e.g. "23 Jun 1879 Neu
    Arzis", "1855 Tarutino", "28 Jun 1878") into (date, place), either of
    which may be absent."""
    field = field.strip()
    m = _DATE_SPAN_RE.match(field)
    if not m:
        return None, (field or None)
    date_text = m.group(0).strip()
    place_text = field[m.end():].strip() or None
    return date_text, place_text


def _parse_remarks(remarks: str) -> dict[str, str]:
    """Pull death and marriage date/place out of a row's free-text
    remarks column, e.g. "m. 27 Jan 1902 in Arzis, d. 13 Jun 1929 in
    Sterbweideenstal" or "d. 1927" or "d. Jul 1929 in Sterbweideenstal" (no day).
    A remark like "m. Gottlieb Rehberg" (a child's spouse's name, not
    a date) is left alone -- only text that looks like a date (starts
    with a digit, or a month abbreviation) after "m."/"d." is treated
    as one."""
    looks_like_date = re.compile(rf"^(?:\d|{_MONTH_RE}\b)", re.IGNORECASE)
    facts: dict[str, str] = {}
    for part in re.split(r",\s*", remarks):
        part = part.strip()
        m = re.match(r"(?i)^d\.\s*(.+)$", part)
        if m and looks_like_date.match(m.group(1).strip()):
            dm = _DATE_WITH_PLACE_RE.match(m.group(1).strip())
            if dm:
                facts["death_year"] = dm.group("date").strip()
                if dm.group("place"):
                    facts["death_place"] = dm.group("place").strip()
            continue
        m = re.match(r"(?i)^m\.\s*(.+)$", part)
        if m and looks_like_date.match(m.group(1).strip()):
            dm = _DATE_WITH_PLACE_RE.match(m.group(1).strip())
            if dm:
                facts["marriage_year"] = dm.group("date").strip()
                if dm.group("place"):
                    facts["marriage_place"] = dm.group("place").strip()
    return facts


@dataclass
class _PersonRow:
    given: str | None = None
    surname: str | None = None
    birth_year: str | None = None
    birth_place: str | None = None
    death_year: str | None = None
    death_place: str | None = None
    sex: str | None = None
    marriage_year: str | None = None
    marriage_place: str | None = None
    # This row's own source line in the document (R015): the matched-row
    # evidence a PersonFact built from it cites. Set by
    # _parse_family_group_sheet_block, which passes the line each row is
    # parsed from; every labeled row and children-continuation line is
    # one source line in this format.
    raw: str | None = None

    def full_name(self, fallback_surname: str | None = None) -> str | None:
        given = self.given
        surname = self.surname or fallback_surname
        if not given or not surname:
            return None
        # A placeholder in either cell means the row has no fully-usable
        # name; returning None prevents this row from sourcing any
        # ParentChildFact, grandparent link, or MarriageFact.
        if _is_placeholder(given) or _is_placeholder(surname):
            return None
        return f"{given} {surname}"

    def partial_person(self, fallback_surname: str | None = None) -> tuple[str, str] | None:
        """Return (given, surname) when exactly one part is usable.

        A cell is unusable when it is None or a _NOT_A_NAME placeholder
        (checked case-insensitively after stripping). Returns None when
        both parts are usable (full_name handles that) or neither is usable.
        """
        given = self.given
        surname = self.surname or fallback_surname
        given_usable = bool(given) and not _is_placeholder(given)
        surname_usable = bool(surname) and not _is_placeholder(surname)
        if given_usable and surname_usable:
            return None  # full_name covers this
        if given_usable and not surname_usable:
            return (given, "")
        if surname_usable and not given_usable:
            return ("", surname)
        return None  # neither usable -- drop entirely


def _row_from_fields(
    f: list[str], has_surname_column: bool, raw: str | None = None,
) -> _PersonRow | None:
    """Build a _PersonRow from a table row already split into 2+-space
    fields: [surname, given, date/place, ...remarks] for labeled rows,
    or [given, date/place, ...remarks] for a children-list row (no
    surname column -- inherited from the family's surname). ``raw`` is
    the row's own source line, carried through as matched-row evidence
    (R015) -- copied out of the document text, never shared with the
    caller's structures."""
    if has_surname_column:
        if len(f) < 2:
            return None
        row = _PersonRow(surname=f[0], given=f[1], raw=raw)
        rest = f[2:]
    else:
        if not f:
            return None
        row = _PersonRow(given=f[0], raw=raw)
        rest = f[1:]

    # The birth date/place column is often empty. _split_fields splits on
    # runs of 2+ spaces rather than reading fixed column positions, so a
    # blank birth cell leaves no placeholder behind -- the remarks column
    # simply slides left into the slot the birth cell would have held.
    # Taken positionally that puts "d. 1897 in Leipzig" where a birthplace
    # belongs and loses the death entirely. A remarks cell is recognisable
    # from its leading marker, so when the first field carries one, treat
    # the whole run as remarks and leave the birth fields empty.
    if rest and not _REMARK_PREFIX_RE.match(rest[0]):
        row.birth_year, row.birth_place = _split_date_place(rest[0])
        remarks = rest[1:]
        # A remarks cell set off by a single space rather than a column
        # gutter never splits into its own field -- it stays glued to the
        # birth cell, where _split_date_place reads it as the place. Move
        # it only when it actually parses as a dated remark: "b. Warsaw"
        # (German "bei Warsaw") and "M. Neustadt" are abbreviated place
        # names, not remarks, and have to stay where they are.
        if row.birth_place and _parse_remarks(row.birth_place):
            remarks = [row.birth_place, *remarks]
            row.birth_place = None
    else:
        remarks = rest
    if remarks:
        facts = _parse_remarks(", ".join(remarks))
        row.death_year = facts.get("death_year")
        row.death_place = facts.get("death_place")
        row.marriage_year = facts.get("marriage_year")
        row.marriage_place = facts.get("marriage_place")
    return row


@dataclass
class _FamilySheet:
    husbands: list[_PersonRow] = field(default_factory=list)
    wives: list[_PersonRow] = field(default_factory=list)
    children: list[_PersonRow] = field(default_factory=list)
    husband_father: _PersonRow | None = None
    husband_mother: _PersonRow | None = None
    wife_father: _PersonRow | None = None
    wife_mother: _PersonRow | None = None
    # Ordinal >1 father:/mother: rows: emitted as named persons but not
    # assigned to any parent_pair (ambiguous which spouse side they belong to).
    extra_grandparents: list[_PersonRow] = field(default_factory=list)

    @property
    def husband(self) -> _PersonRow:
        return self.husbands[0] if self.husbands else _PersonRow()

    @property
    def wife(self) -> _PersonRow:
        return self.wives[0] if self.wives else _PersonRow()


@lru_cache(maxsize=1024)
def _segment_family_group_sheets(document_text: str) -> list[list[str]]:
    """Split a document into contiguous line-runs that look like an
    ODESSA "Koblenz extraction" family-group table (``husband:``/
    ``wife:``/``children:``/``father:``/``mother:`` row labels, one
    person per row, columns separated by runs of 2+ spaces). A run ends
    at the first line that neither matches a label nor continues a
    children list.

    Memoized (D-05): this split is subject-independent -- only the
    candidate-emission step in ``_family_sheet_candidates`` below
    depends on the subject -- so it is computed once per document text
    rather than once per subject who reads it, the sibling of
    ``registers._parse_rows``. Keyed on the document text itself, not
    the document URL, for the same reason spelled out on that function's
    docstring (D-01): the same URL can carry a snippet at one point in a
    crawl and the full document at another, and a URL-keyed memo would
    risk serving the wrong one to the wrong subject.

    Needs no frozen-dataclass equivalent to ``registers._Row`` (D-08):
    it returns ``list[list[str]]`` of plain strings, and
    ``_parse_family_group_sheet_block`` only reads those lines to build
    fresh ``_PersonRow`` objects -- nothing shared across subjects here
    is mutable the way a ``_Row`` would have been.

    Bounded at ``maxsize=1024`` (D-06): a real 465-document cached corpus
    saturated this memo at ``currsize=465`` with zero eviction -- the
    identical hit/miss shape as ``registers._parse_rows``, so it takes the
    same number -- and 1024 is roughly double that with headroom for a
    corpus that grows. Peak RSS with both parse memos unbounded measured
    comfortable (~512MB) on that same run, so nothing forced a tighter,
    RSS-constrained bound. A bound tighter than the distinct-document
    count would thrash instead of degrading gracefully -- reuse is spread
    across the whole crawl, and evicting the most-read document mid-crawl
    gives back most of the win (T-01-19).
    """
    blocks: list[list[str]] = []
    current: list[str] = []
    in_children = False
    for raw_line in document_text.splitlines():
        line = raw_line.rstrip("\n")
        label_match = _FAMILY_SHEET_LABEL_RE.match(line)
        if label_match:
            current.append(line)
            in_children = label_match.group(1).lower() == "children"
            continue
        if in_children and _CHILD_CONTINUATION_RE.match(line):
            current.append(line)
            continue
        if current:
            blocks.append(current)
            current = []
        in_children = False
    if current:
        blocks.append(current)
    return blocks


def _parse_family_group_sheet_block(lines: list[str]) -> _FamilySheet | None:
    sheet = _FamilySheet()
    cur_father: _PersonRow | None = None
    cur_mother: _PersonRow | None = None
    # parent_pairs[0] = husband's parents, parent_pairs[1] = wife's parents.
    # Ordinal >1 father/mother rows are emitted as named persons but do NOT
    # open a new pair entry -- we can't know which spouse side they belong to
    # (INV-03: reject the edge, keep the person).
    parent_pairs: list[tuple[_PersonRow | None, _PersonRow | None]] = []

    for line in lines:
        m = _FAMILY_SHEET_LABEL_RE.match(line)
        if not m:
            # a children-continuation line: given name (+ dates), no label
            if _CHILD_CONTINUATION_RE.match(line):
                child = _row_from_fields(_split_fields(line), has_surname_column=False, raw=line)
                if child and child.given and child.given[:1].isupper():
                    sheet.children.append(child)
            continue

        label = m.group(1).lower()
        ordinal_str = m.group(2)
        ordinal = int(ordinal_str) if ordinal_str else 1
        f = _split_fields(m.group(3))

        if label == "husband":
            row = _row_from_fields(f, has_surname_column=True, raw=line)
            if row:
                row.sex = "M"
                sheet.husbands.append(row)
        elif label == "wife":
            row = _row_from_fields(f, has_surname_column=True, raw=line)
            if row:
                row.sex = "F"
                sheet.wives.append(row)
        elif label == "children":
            child = _row_from_fields(f, has_surname_column=False, raw=line)
            if child and child.given and child.given[:1].isupper():
                sheet.children.append(child)
        elif label == "father":
            if ordinal > 1:
                # Ordinal >1: emit as person (done in _family_sheet_candidates),
                # but don't open a new parent_pairs entry (ambiguous which spouse side).
                row = _row_from_fields(f, has_surname_column=True, raw=line)
                if row:
                    row.sex = "M"
                    sheet.extra_grandparents.append(row)
            else:
                if cur_father is not None or cur_mother is not None:
                    parent_pairs.append((cur_father, cur_mother))
                    cur_father = cur_mother = None
                cur_father = _row_from_fields(f, has_surname_column=True, raw=line)
                if cur_father:
                    cur_father.sex = "M"
        elif label == "mother":
            if ordinal > 1:
                # Ordinal >1: emit as person but don't assign to parent_pairs.
                row = _row_from_fields(f, has_surname_column=True, raw=line)
                if row:
                    row.sex = "F"
                    sheet.extra_grandparents.append(row)
            else:
                cur_mother = _row_from_fields(f, has_surname_column=True, raw=line)
                if cur_mother:
                    cur_mother.sex = "F"
                parent_pairs.append((cur_father, cur_mother))
                cur_father = cur_mother = None

    if cur_father is not None or cur_mother is not None:
        parent_pairs.append((cur_father, cur_mother))

    if sheet.husband.given is None and sheet.wife.given is None:
        return None

    if len(parent_pairs) >= 1:
        sheet.husband_father, sheet.husband_mother = parent_pairs[0]
    if len(parent_pairs) >= 2:
        sheet.wife_father, sheet.wife_mother = parent_pairs[1]
    return sheet


def _matches_subject(given: str | None, surname: str | None, subject_given: str, subject_surname: str) -> bool:
    if not given or not surname:
        return False
    return (
        normalize_name(given) == normalize_name(subject_given)
        and normalize_name(surname) == normalize_name(subject_surname)
    )


@dataclass
class PersonFact:
    """A birth/death fact about a named person, pulled from a family
    group sheet row. Kept separate from RelationCandidate because it
    describes the person themselves, not a relationship.

    ``identity_suffix``: set only when this row's (given, surname)
    exactly matches the husband's, wife's, or a grandparent's within
    this same sheet -- a very common pattern in this corpus (a child
    named after a parent or grandparent). It's folded into the identity
    key at ``PersonGraph.get_or_create_person`` so the two don't
    collapse into one Person node, without ever appearing in the
    displayed/exported name itself.

    ``is_subject``: set only on the fact built from the row that this
    sheet itself identified as the crawl subject (the husband/wife/child
    row matching subject_given/subject_surname), so the crawl loop can
    check this document's own account of the subject's birth data
    against whatever's already recorded for the subject it resolved from
    the BFS queue -- see the check in crawl.py right after
    ``extract_relatives`` is called."""

    raw_name: str
    birth_year: str | None = None
    birth_place: str | None = None
    death_year: str | None = None
    death_place: str | None = None
    sex: str | None = None
    identity_suffix: str | None = None
    is_subject: bool = False
    # Set only for partially-named rows (exactly one of given/surname is
    # usable). Crawl.py uses these directly instead of re-splitting raw_name,
    # preserving the empty part rather than discarding the person entirely.
    explicit_parts: tuple[str, str] | None = None
    # Where this fact came from and the matched source text that states
    # it, per supplied field (R015): the document URL, plus the row's own
    # source line keyed by field name (birth_year, birth_place,
    # death_year, death_place, sex). Empty by default for facts built
    # without provenance -- absence is honest, never fabricated.
    document_url: str = ""
    evidence: dict[str, str] = field(default_factory=dict)
    # Parser-added provenance annotations keyed like ``evidence`` (e.g.
    # a surname-inference marker for the sex column): display-only
    # context. Every snippet value in ``evidence`` itself stays a plain
    # substring of the document text the fact was derived from.
    evidence_notes: dict[str, str] = field(default_factory=dict)


@dataclass
class FamilySheetResult:
    candidates: list[RelationCandidate] = field(default_factory=list)
    person_facts: list[PersonFact] = field(default_factory=list)
    marriages: list["MarriageFact"] = field(default_factory=list)
    parent_child_facts: list["ParentChildFact"] = field(default_factory=list)


@dataclass
class MarriageFact:
    spouse_a: str
    spouse_b: str
    marriage_year: str | None
    marriage_place: str | None
    document_url: str
    # Each spouse's own birth data, for the same reason ParentChildFact
    # below carries it: the crawl can then resolve each side to the
    # person this sheet is actually about, instead of to whichever
    # identity happens to be the default one under that name once two
    # same-named people have been split apart.
    spouse_a_birth_year: str | None = None
    spouse_a_birth_place: str | None = None
    spouse_b_birth_year: str | None = None
    spouse_b_birth_place: str | None = None
    # The block snippet this marriage was parsed from (D030: a marriage is
    # a pair of rows -- year from one, place possibly from the other -- so
    # the block, not either row alone, is the honest granularity of the
    # text that states it). Empty when the layer that built this fact had
    # no text to attribute -- an honest gap, never a guessed row.
    evidence_snippet: str = ""


@dataclass
class ParentChildFact:
    """A parent-child pair pulled directly from a family group sheet,
    independent of which family member the crawl subject happened to
    match. Unlike RelationCandidate (which only links the crawl subject
    to one named relative), this lets both parents get linked to every
    child from a single sheet, without requiring the crawl to
    separately visit each parent as its own subject on the same
    document."""

    parent_name: str
    child_name: str
    document_url: str
    evidence_snippet: str
    child_identity_suffix: str | None = None
    # A parser-added provenance annotation (e.g. a surname-inference
    # marker) that is NOT part of the source text: evidence_snippet
    # stays a plain substring of the document text, the note is exported
    # and displayed next to it but never matched against the store.
    evidence_note: str = ""
    # Each side's own birth data, so the crawl can independently check
    # each of parent_name/child_name for a conflict against whatever's
    # already recorded under that name -- self-contained per fact,
    # rather than relying on some other fact processed earlier/later in
    # the same document to have resolved (and correctly remembered) it.
    parent_birth_year: str | None = None
    parent_birth_place: str | None = None
    child_birth_year: str | None = None
    child_birth_place: str | None = None


def _family_sheet_candidates(
    document_text: str, subject_given: str, subject_surname: str, document_url: str
) -> FamilySheetResult:
    """Extract relatives (plus their birth/death facts and marriage
    date/place) from ODESSA's tabular "Koblenz extraction" family-group-
    sheet format (see ``_segment_family_group_sheets``).

    Unlike the regex PATTERNS above, this format packs husband, wife,
    children, and both spouses' parents into one fixed-width table with
    no per-person prose sentence to anchor a phrase pattern on -- it has
    to be parsed as a table. Only emits data when the search subject is
    actually the husband, wife, or one of the children in the parsed
    sheet, mirroring the same "stay near confirmed subject mentions" rule
    the window-based patterns follow -- this also keeps birth/death facts
    from an unrelated same-named family elsewhere in a compilation
    document from being attributed to the wrong person.
    """
    result = FamilySheetResult()
    for block_lines in _segment_family_group_sheets(document_text):
        sheet = _parse_family_group_sheet_block(block_lines)
        if sheet is None:
            continue
        snippet = "\n".join(block_lines)[:400]
        # Children's rows carry no surname column of their own (inherited
        # from the family) -- fall back to the wife's surname when the
        # husband's row is absent/unknown (e.g. a widow or single-mother
        # family sheet), rather than only ever falling back to the
        # husband's.
        family_surname = sheet.husband.surname or sheet.wife.surname

        def _collision_suffix_for(row: _PersonRow) -> str | None:
            """If this row's (given, family_surname) exactly matches the
            husband's, wife's, or a grandparent's within this same sheet
            -- very common in this corpus, where a child is named after a
            parent or grandparent -- return the row's own birth year so
            the caller can keep this person distinct from that other one,
            instead of merging parent and child into a single Person."""
            if not row.given:
                return None
            row_key = (normalize_name(row.given), normalize_name(family_surname or ""))
            candidates = [
                *sheet.husbands, *sheet.wives,
                sheet.husband_father, sheet.husband_mother,
                sheet.wife_father, sheet.wife_mother,
                *sheet.extra_grandparents,
            ]
            for other in candidates:
                if other is None or not other.given or not other.surname:
                    continue
                if (normalize_name(other.given), normalize_name(other.surname)) == row_key:
                    return row.birth_year
            return None

        def fact(
            row: _PersonRow, fallback_surname: str | None = None, identity_suffix: str | None = None,
            is_subject: bool = False,
        ) -> None:
            # Matched-row evidence (R015): each supplied field cites this
            # row's own source line, so two fields parsed from the same
            # row always cite the same text and a field the row does not
            # state cites nothing.
            row_evidence = {
                field_name: row.raw or ""
                for field_name in _FACT_EVIDENCE_FIELDS
                if getattr(row, field_name)
            }
            name = row.full_name(fallback_surname)
            if name and _looks_like_name(name):
                result.person_facts.append(
                    PersonFact(
                        name, row.birth_year, row.birth_place, row.death_year, row.death_place, row.sex,
                        identity_suffix, is_subject,
                        document_url=document_url, evidence=row_evidence,
                    )
                )
                return
            # Partially-named row: exactly one cell is usable.
            parts = row.partial_person(fallback_surname)
            if parts is not None:
                given_part, surname_part = parts
                # Use the usable part as raw_name for display/logging.
                raw = given_part or surname_part
                result.person_facts.append(
                    PersonFact(
                        raw_name=raw,
                        birth_year=row.birth_year,
                        birth_place=row.birth_place,
                        death_year=row.death_year,
                        death_place=row.death_place,
                        sex=row.sex,
                        identity_suffix=identity_suffix,
                        is_subject=is_subject,
                        explicit_parts=(given_part, surname_part),
                        document_url=document_url,
                        evidence=row_evidence,
                    )
                )

        def add(
            raw_name: str | None, role: str, relation_type: RelationType, pattern_name: str,
            birth_year: str | None = None, birth_place: str | None = None,
        ) -> None:
            if not raw_name or not _looks_like_name(raw_name):
                return
            result.candidates.append(
                RelationCandidate(
                    raw_name=raw_name,
                    relation_type=relation_type,
                    role=role,
                    confidence=0.85,
                    pattern_name=pattern_name,
                    evidence_snippet=snippet,
                    document_url=document_url,
                    birth_year=birth_year,
                    birth_place=birth_place,
                )
            )

        is_husband = any(
            _matches_subject(h.given, h.surname, subject_given, subject_surname)
            for h in sheet.husbands
        )
        is_wife = any(
            _matches_subject(w.given, w.surname, subject_given, subject_surname)
            for w in sheet.wives
        )
        is_child = any(
            normalize_name(c.given or "") == normalize_name(subject_given) for c in sheet.children
        ) and family_surname and normalize_name(family_surname) == normalize_name(subject_surname)
        # A subject who appears only as a grandparent (father:/mother: row
        # on the husband's or wife's side) still makes this sheet "about"
        # them -- without this, a sheet where the search subject is named
        # only as e.g. the husband's mother is treated as irrelevant and
        # skipped entirely, silently dropping her own fact plus her son's
        # whole family (spouse, children, the other grandparents) even
        # though the document names her with matching birth data.
        is_grandparent = any(
            gp is not None and _matches_subject(gp.given, gp.surname, subject_given, subject_surname)
            for gp in (sheet.husband_father, sheet.husband_mother, sheet.wife_father, sheet.wife_mother)
        )

        if is_husband or is_wife or is_child or is_grandparent:
            # Both parents get linked to every child directly (not just
            # the parent who happens to match the crawl subject) -- this
            # doesn't depend on the crawl ever separately visiting the
            # other parent as their own subject on this same document.
            #
            # R008, INV-03: the sheet does not say which marriage a child
            # belongs to. Attaching every child to all wives on a remarriage
            # sheet would invent a parent-child edge that no reviewer can
            # detect as wrong from the export. A missing edge is honest and
            # human-mergeable in Gramps; a wrong one is not. Rule:
            #   - multiple wives  → attach children to the husband (unambiguous) only.
            #   - multiple husbands → attach to the wife only.
            #   - both sides numbered → no parent edge for children at all.
            #   - single husband + single wife → both edges, unchanged behaviour.
            # Children still appear as PersonFacts in every case (INV-03:
            # withholding an edge must never withhold the person).
            _multi_h = len(sheet.husbands) > 1
            _multi_w = len(sheet.wives) > 1
            if _multi_h and _multi_w:
                _child_parents: tuple[_PersonRow, ...] = ()
            elif _multi_w:
                _child_parents = (sheet.husband,)
            elif _multi_h:
                _child_parents = (sheet.wife,)
            else:
                _child_parents = (sheet.husband, sheet.wife)

            for child in sheet.children:
                child_name = child.full_name(family_surname)
                if not child_name:
                    continue
                child_suffix = _collision_suffix_for(child)
                for parent_row in _child_parents:
                    parent_name = parent_row.full_name()
                    if parent_name:
                        result.parent_child_facts.append(
                            ParentChildFact(
                                parent_name, child_name, document_url, snippet, child_suffix,
                                parent_birth_year=parent_row.birth_year, parent_birth_place=parent_row.birth_place,
                                child_birth_year=child.birth_year, child_birth_place=child.birth_place,
                            )
                        )

            # Same fix, one generation up: the husband's and wife's own
            # parents are both parsed off this sheet regardless of which
            # spouse the subject matches, so link them here too -- not
            # just the grandparent pair on the subject's own side.
            husband_name = sheet.husband.full_name()
            if husband_name:
                for grandparent in (sheet.husband_father, sheet.husband_mother):
                    grandparent_name = grandparent.full_name() if grandparent else None
                    if grandparent_name:
                        result.parent_child_facts.append(
                            ParentChildFact(
                                grandparent_name, husband_name, document_url, snippet,
                                parent_birth_year=grandparent.birth_year, parent_birth_place=grandparent.birth_place,
                                child_birth_year=sheet.husband.birth_year, child_birth_place=sheet.husband.birth_place,
                            )
                        )
            wife_name = sheet.wife.full_name()
            if wife_name:
                for grandparent in (sheet.wife_father, sheet.wife_mother):
                    grandparent_name = grandparent.full_name() if grandparent else None
                    if grandparent_name:
                        result.parent_child_facts.append(
                            ParentChildFact(
                                grandparent_name, wife_name, document_url, snippet,
                                parent_birth_year=grandparent.birth_year, parent_birth_place=grandparent.birth_place,
                                child_birth_year=sheet.wife.birth_year, child_birth_place=sheet.wife.birth_place,
                            )
                        )

            # One MarriageFact per (husband, wife) pair the sheet asserts.
            # Marriage year/place comes from the wife row's own remark,
            # falling back to the husband row's when the wife states none.
            for h_row in sheet.husbands:
                h_name = h_row.full_name()
                if not h_name:
                    continue
                for w_row in sheet.wives:
                    w_name = w_row.full_name()
                    if not w_name:
                        continue
                    m_year = w_row.marriage_year or h_row.marriage_year
                    m_place = w_row.marriage_place or h_row.marriage_place
                    if m_year or m_place:
                        result.marriages.append(MarriageFact(
                            h_name, w_name, m_year, m_place, document_url,
                            spouse_a_birth_year=h_row.birth_year, spouse_a_birth_place=h_row.birth_place,
                            spouse_b_birth_year=w_row.birth_year, spouse_b_birth_place=w_row.birth_place,
                            evidence_snippet=snippet,
                        ))

        if is_husband:
            # Emit the matched husband row as subject.
            subject_h = next(
                h for h in sheet.husbands
                if _matches_subject(h.given, h.surname, subject_given, subject_surname)
            )
            fact(subject_h, is_subject=True)
            # Emit every other husband row as a named person (they are this
            # person's remarriage predecessors/successors on the same sheet).
            for h_row in sheet.husbands:
                if h_row is not subject_h:
                    fact(h_row)
            # Emit all wives as named persons and spouse candidates.
            for w_row in sheet.wives:
                if w_row.given:
                    fact(w_row)
                    add(
                        w_row.full_name(), "subject-is-spouse", "spouse", "family_sheet_spouse",
                        birth_year=w_row.birth_year, birth_place=w_row.birth_place,
                    )
            for child in sheet.children:
                fact(child, family_surname, _collision_suffix_for(child))
            if sheet.husband_father:
                fact(sheet.husband_father)
            if sheet.husband_mother:
                fact(sheet.husband_mother)
            for gp in sheet.extra_grandparents:
                fact(gp)

        elif is_wife:
            # Emit the matched wife row as subject.
            subject_w = next(
                w for w in sheet.wives
                if _matches_subject(w.given, w.surname, subject_given, subject_surname)
            )
            fact(subject_w, is_subject=True)
            # Emit every other wife row as a named person.
            for w_row in sheet.wives:
                if w_row is not subject_w:
                    fact(w_row)
            # Emit all husbands as named persons and spouse candidates.
            for h_row in sheet.husbands:
                if h_row.given:
                    fact(h_row)
                    add(
                        h_row.full_name(), "subject-is-spouse", "spouse", "family_sheet_spouse",
                        birth_year=h_row.birth_year, birth_place=h_row.birth_place,
                    )
            for child in sheet.children:
                fact(child, family_surname, _collision_suffix_for(child))
            if sheet.wife_father:
                fact(sheet.wife_father)
            if sheet.wife_mother:
                fact(sheet.wife_mother)
            for gp in sheet.extra_grandparents:
                fact(gp)

        elif is_child:
            subject_row = next(
                c for c in sheet.children if normalize_name(c.given or "") == normalize_name(subject_given)
            )
            fact(subject_row, family_surname, _collision_suffix_for(subject_row), is_subject=True)
            for h_row in sheet.husbands:
                if h_row.given:
                    fact(h_row)
            for w_row in sheet.wives:
                if w_row.given:
                    fact(w_row)
            for sibling in sheet.children:
                if normalize_name(sibling.given or "") == normalize_name(subject_given):
                    continue
                fact(sibling, family_surname, _collision_suffix_for(sibling))
                name = sibling.full_name(family_surname)
                if name:
                    add(name, "subject-is-sibling", "sibling", "family_sheet_sibling")
            for gp in sheet.extra_grandparents:
                fact(gp)

        elif is_grandparent:
            # Mirrors the is_husband/is_wife branches: emit the matched
            # grandparent's own fact plus their spouse (the other
            # father:/mother: row on the same side) as a spouse candidate.
            # No marriage_year/place is available for a grandparent couple
            # in this format (only the husband/wife row's own "m." remark
            # is parsed), so no MarriageFact here.
            for father_row, mother_row in (
                (sheet.husband_father, sheet.husband_mother),
                (sheet.wife_father, sheet.wife_mother),
            ):
                matched, spouse = None, None
                if father_row is not None and _matches_subject(
                    father_row.given, father_row.surname, subject_given, subject_surname
                ):
                    matched, spouse = father_row, mother_row
                elif mother_row is not None and _matches_subject(
                    mother_row.given, mother_row.surname, subject_given, subject_surname
                ):
                    matched, spouse = mother_row, father_row
                if matched is not None:
                    fact(matched, is_subject=True)
                    if spouse is not None and spouse.given:
                        fact(spouse)
                        add(
                            spouse.full_name(), "subject-is-spouse", "spouse", "family_sheet_grandparent_spouse",
                            birth_year=spouse.birth_year, birth_place=spouse.birth_place,
                        )
                    # The husband's, wife's, and children's own birth/death
                    # facts (e.g. a child who died in infancy) aren't
                    # reachable any other way when this sheet is only
                    # relevant via its grandparent row: the parent_child_facts
                    # emitted above (for all four match types) carry only
                    # birth data, and this document may never be
                    # independently reached via its own husband/wife/child as
                    # the crawl subject.
                    for h_row in sheet.husbands:
                        if h_row.given:
                            fact(h_row)
                    for w_row in sheet.wives:
                        if w_row.given:
                            fact(w_row)
                    for child in sheet.children:
                        fact(child, family_surname, _collision_suffix_for(child))
                    for gp in sheet.extra_grandparents:
                        fact(gp)
                    break

    return result


_LIST_SPLIT_RE = re.compile(r"\s*(?:,|;|\band\b|\bund\b|&)\s*")

_MAX_NAME_WORDS = 5
_MAX_NAME_LEN = 60
_NOT_A_NAME = {"no entry", "unknown", "n/a", "none", "?"}


def _is_placeholder(cell: str) -> bool:
    """True when a name cell holds a _NOT_A_NAME placeholder, checked
    case-insensitively after stripping."""
    return cell.strip().lower() in _NOT_A_NAME


def _looks_like_name(raw: str) -> bool:
    """Reject captures that aren't plausibly just a person's name.

    Structured labels like ``FATHER:``/``CHILDREN:`` are high-confidence
    when the source is a clean one-name-per-line sheet, but some ODESSA
    categories (e.g. Koblenz-extraction family tables) reuse the same
    words ("husband:", "wife:", "children:") as row labels in a
    fixed-width table, where everything after the label is a whole data
    row (dates, places, remarks) rather than a name. Multiple consecutive
    spaces are a reliable tell for leftover table columns; digits are a
    tell for a date/film-number having been swept in. Rejecting these
    trades recall on that table format for not queuing up garbage
    "people" built from misparsed rows.

    A child-list row like "Anna Maria ... m. Georg Kuenzler, d. in
    Wittenberg" has its OWN internal comma separating that one child's
    marriage note from their death note, not a boundary between two
    different children -- naive comma-splitting turns "d. in Wittenberg"
    into a fake second "child". Requiring a capital first letter (real
    names in this corpus are always capitalized) rejects that whole
    class of abbreviation/remarks fragments cheaply, without needing to
    actually parse the row's sub-fields.
    """
    raw = raw.strip()
    if not raw or len(raw) > _MAX_NAME_LEN:
        return False
    if raw.lower() in _NOT_A_NAME:
        return False
    if not raw[0].isupper():
        return False
    if re.search(r"\d", raw):
        return False
    if "  " in raw:
        return False
    words = raw.split()
    return 1 <= len(words) <= _MAX_NAME_WORDS


def _split_name_list(raw: str) -> list[str]:
    parts = [p.strip(" .") for p in _LIST_SPLIT_RE.split(raw)]
    return [p for p in parts if p]


def split_full_name(raw: str) -> tuple[str, str]:
    """Heuristically split 'Given [Middle] Surname' or 'Surname, Given'
    into (given, surname). Assumes Western given-then-surname ordering
    when no comma is present; wrong for patronymics/compound surnames,
    which is a documented limitation, not a bug."""
    raw = raw.strip().rstrip(".")
    if "," in raw:
        surname, _, given = raw.partition(",")
        return given.strip(), surname.strip()
    words = raw.split()
    if len(words) == 1:
        return "", words[0]
    return " ".join(words[:-1]), words[-1]


@dataclass
class ExtractionResult:
    relatives: list[RelationCandidate] = field(default_factory=list)
    self_surname_aliases: list[str] = field(default_factory=list)
    person_facts: list[PersonFact] = field(default_factory=list)
    marriages: list[MarriageFact] = field(default_factory=list)
    parent_child_facts: list[ParentChildFact] = field(default_factory=list)


def _context_windows(document_text: str, subject_given: str, subject_surname: str) -> list[str]:
    """Text windows that mention the subject's given name or surname, for
    pattern matching to run near rather than blindly over a whole
    document.

    Paragraphs (blank-line separated) are each already a coherent record,
    so a matching paragraph is used on its own, with no neighbors pulled
    in -- UNLESS the paragraph is implausibly large to be a single record
    (a multi-thousand-line ODESSA extraction table sometimes has only one
    or two incidental blank lines in the entire file, e.g. separating a
    header from the data, which would otherwise make "the rest of the
    file" look like one giant paragraph and turn a single incidental
    mention anywhere in it into a window spanning the whole document).
    Oversized matches are discarded in favor of falling through to the
    tight per-line windowing below, which stays small regardless of the
    overall document's size.
    """
    _MAX_PARAGRAPH_LINES = 20
    norm_given = normalize_name(subject_given)
    norm_surname = normalize_name(subject_surname)

    def mentions_subject(block: str) -> bool:
        norm_block = normalize_name(block)
        # When both a given name and surname are known, require BOTH to
        # appear (not just one). Matching on a bare surname or given name
        # alone is fine for a short, already-scoped block, but real
        # ODESSA files are often one huge flat table of many families --
        # a common given name ("Karl") or surname ("Stumpp") can occur
        # dozens of times unrelated to the actual person being searched
        # for, each one spawning a false context window otherwise.
        if norm_given and norm_surname:
            return norm_given in norm_block and norm_surname in norm_block
        return (bool(norm_surname) and norm_surname in norm_block) or (
            bool(norm_given) and norm_given in norm_block
        )

    paragraphs = split_paragraphs(document_text)
    if len(paragraphs) > 1:
        matched = [
            p
            for p in paragraphs
            if mentions_subject(p) and p.count("\n") < _MAX_PARAGRAPH_LINES
        ]
        if matched:
            return matched

    lines = [line.strip() for line in document_text.splitlines() if line.strip()]
    if not lines:
        return [document_text] if document_text.strip() else []

    hit_indices = [i for i, line in enumerate(lines) if mentions_subject(line)]
    if not hit_indices:
        return []

    windows: list[str] = []
    for i in hit_indices:
        start, end = max(0, i - 1), min(len(lines), i + 4)
        windows.append("\n".join(lines[start:end]))
    return windows


def extract_relatives(
    document_text: str,
    subject_given: str,
    subject_surname: str,
    document_url: str,
) -> ExtractionResult:
    """Find relative mentions and self-name-alias mentions near the
    subject's own name within ``document_text``."""
    result = ExtractionResult()
    if not document_text:
        return result

    windows = _context_windows(document_text, subject_given, subject_surname)
    seen: set[tuple[str, str, str]] = set()

    for window in windows:
        for pattern in PATTERNS:
            for match in pattern.regex.finditer(window):
                raw = match.group(1).strip(" .")
                if not raw:
                    continue

                if pattern.kind == "self_alias":
                    if _looks_like_name(raw) and raw not in result.self_surname_aliases:
                        result.self_surname_aliases.append(raw)
                    continue

                names = _split_name_list(raw) if pattern.is_list else [raw]
                for one_name in names:
                    if not _looks_like_name(one_name):
                        continue
                    dedup_key = (pattern.name, normalize_name(one_name), document_url)
                    if dedup_key in seen:
                        continue
                    seen.add(dedup_key)
                    result.relatives.append(
                        RelationCandidate(
                            raw_name=one_name,
                            relation_type=pattern.relation_type,  # type: ignore[arg-type]
                            role=pattern.role,
                            confidence=pattern.confidence,
                            pattern_name=pattern.name,
                            evidence_snippet=window[:400],
                            document_url=document_url,
                        )
                    )

    sheet_result = _family_sheet_candidates(document_text, subject_given, subject_surname, document_url)
    for candidate in sheet_result.candidates:
        dedup_key = (candidate.pattern_name, normalize_name(candidate.raw_name), document_url)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        result.relatives.append(candidate)

    # Merge (not just dedup) same-named facts: a real document can name
    # the same person more than once from different angles -- e.g. once
    # as a bare child in their own parents' sheet (no sex on a children
    # row) and again as "husband:"/"wife:" in their own marriage record
    # elsewhere in the same document (which does carry sex). Keeping only
    # the first-seen occurrence silently threw away whichever fields
    # only the later occurrence had.
    # Keyed on (name, identity_suffix) so a same-sheet collision (e.g. a
    # child named after their own father) -- which produces two facts
    # with the same name but different identity_suffix -- doesn't get
    # merged right back into one fact here.
    facts_by_key: dict[tuple[str, str | None], PersonFact] = {}
    for pf in sheet_result.person_facts:
        key = (normalize_name(pf.raw_name), pf.identity_suffix)
        existing = facts_by_key.get(key)
        if existing is None:
            facts_by_key[key] = pf
        else:
            # Same-document merge across the rows that named this person
            # (R015): per-field evidence first-wins, so a fact merged from
            # two rows never attributes one row's text to the other row's
            # fields -- a field only the later row supplied cites that
            # later row, never the earlier one.
            merged_evidence = {
                f: existing.evidence.get(f) or pf.evidence.get(f)
                for f in _FACT_EVIDENCE_FIELDS
                if existing.evidence.get(f) or pf.evidence.get(f)
            }
            facts_by_key[key] = PersonFact(
                raw_name=existing.raw_name,
                birth_year=existing.birth_year or pf.birth_year,
                birth_place=existing.birth_place or pf.birth_place,
                death_year=existing.death_year or pf.death_year,
                death_place=existing.death_place or pf.death_place,
                sex=existing.sex or pf.sex,
                identity_suffix=existing.identity_suffix or pf.identity_suffix,
                is_subject=existing.is_subject or pf.is_subject,
                document_url=existing.document_url or pf.document_url,
                evidence=merged_evidence,
            )
    result.person_facts.extend(facts_by_key.values())

    result.marriages.extend(sheet_result.marriages)
    result.parent_child_facts.extend(sheet_result.parent_child_facts)

    # Columnar vital registers -- birth/death/baptism lists with their own
    # Father and Mother columns. A different shape entirely from the
    # family sheets above (fixed-width columns rather than labelled rows),
    # and the bulk of what the crawl fetches, so it is parsed separately
    # and folded in here. Imported at call time because registers.py needs
    # the fact types declared above.
    from .registers import register_candidates

    register_result = register_candidates(document_text, subject_given, subject_surname, document_url)
    result.person_facts.extend(register_result.person_facts)
    result.parent_child_facts.extend(register_result.parent_child_facts)

    return result
