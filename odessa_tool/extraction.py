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

Record context (D074): a record's labeled rows also state birth data for
names OTHER than the row being emitted -- a children row names the right
man's birth while the sheet where he is only a name-only husband row
states none. The record-context builder (``_record_context_birth_data``)
collects those statements per family-sheet block, and emission attaches
them to every data-less mention as identity-resolution-only context
fields (``context_birth_year``/``context_birth_place`` on the fact
dataclasses). Those fields are NEVER merged into person attributes,
never cited as evidence, never exported -- crawl.py reads them only at
identity-resolution choke points, and a mention's own row data always
wins. Ambiguity residual (conservative by design): when the record
states zero or two-plus distinct canonical birth-data values for a name,
the context fields stay None and the mention keeps pre-S01 default
routing; a mention's own block's rows for its canonical name are
same-sheet collisions (provably different people, the
``_collision_suffix_for`` premise) and never feed or receive context;
partially-named rows (one name cell usable) never take context.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Literal, cast

if TYPE_CHECKING:  # the runtime import is lazy, inside extract_relatives
    from .non_bessarabian import NonBessarabianResult

# The identity machinery's own year-extraction comparison (graph.py) -- the
# record-context value collapse compares stated years through it, so no new
# year comparison vocabulary is introduced (D074). graph.py does not import
# this module, so a module-scope import is cycle-free.
from .graph import (
    _canonical_identity_suffix,
    _death_precedes_birth,
    _describe_conflict,
    _extract_year,
)
from .models import DeathContext, RelationCandidate, RelationType, split_person_name
from .months import MONTH_NAME_RE
from .normalization import (
    PLACEHOLDER_NAME_TOKENS,
    VariantTable,
    _default_variant_table,
    is_placeholder_name_cell,
    normalize_name,
    normalize_place,
    person_identity_key,
)
from .parsing import split_paragraphs
from .war_death import parse_plain_death, parse_war_death, war_reference

_log = logging.getLogger(__name__)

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
# ``death_context`` participates so a war-death reading carries the same
# per-field provenance as the dated vital facts (M045/S01); its evidence
# text is the verbatim remark that parsed, not the whole row (see the
# special case in ``_PersonRow`` emission below).
_FACT_EVIDENCE_FIELDS = (
    "birth_year", "birth_place", "death_year", "death_place", "sex", "death_context",
    "emigration_destination", "emigration_year",
)
# What a remarks cell opens with: "d." died, "m." married, "b." born,
# "geb."/"verh." maiden/married name. Used to tell a remarks column that
# has slid left apart from a genuine birth date/place cell.
_REMARK_PREFIX_RE = re.compile(r"(?i)^(?:d|m|b|geb|verh|gest)\.\s")

# A birth cell that is really a free-text death remark: the row's date/place
# columns are blank and the remarks text slides into the slot _split_fields
# leaves (the same shift the _REMARK_PREFIX_RE guard covers for "d. 1899").
# Bare verbs and the dagger are recognised, with or without a dated tail
# ("died", "died as child", "died 1890", "vermisst", "†").  Anchored, so a
# real place such as "Diedenhofen" cannot match.  The remark itself is routed
# to ``_parse_remarks``; it must never become birth_place.
_PLAIN_DEATH_CELL_RE = re.compile(
    r"^(?:(?:died|gest\.?|gestorben|verstorben|vermisst|missing|killed|"
    r"gefallen)\b|\u2020)",
    re.IGNORECASE,
)

# A children-row migration remark (M062/S01): the whole cell reads
# "to Canada" / "nach Caucasus" -- it says where the person went, not where
# they were born, so it must not become a birth_place. Anchored on the WHOLE
# cell (and later on a whole remarks field), never a substring: a real place
# such as "Tarutino, Caucasus" or an ordinary prose remark merely containing
# the word "to" keeps its current reading. The destination is the rest of
# the cell as the document wrote it, so "to South America" stays one value.
_EMIGRATION_REMARK_RE = re.compile(r"(?i)^(?:to|nach)\s+(?P<destination>\S.*)$")


def _emigration_destination(text: str) -> str | None:
    """Return the destination of a migration remark, or None.

    ``_EMIGRATION_REMARK_RE`` alone also matches prose that happens to open
    with the marker word -- "to be confirmed", "nach dem Krieg verzogen".
    These records name destinations as proper nouns ("to Canada", "nach
    Caucasus", "to South America"), so the destination's first character
    must be uppercase. A lowercase continuation is prose, and the cell keeps
    the reading it had before emigration facts existed (a birth_place or an
    ignored remarks field) rather than gaining a fabricated destination.
    """
    match = _EMIGRATION_REMARK_RE.match(text.strip())
    if not match:
        return None
    destination = match.group("destination").strip()
    if not destination or not destination[0].isupper():
        return None
    return destination


# A dated emigration fragment inside a remarks column: "<year> to
# <destination>" (e.g. "m. Karl Dornfeld, 1910 to Halliday, South Dakota").
# The year is 3-4 digits and the destination opens with an uppercase letter
# (the same proper-noun guard the whole-cell "to Canada" reading uses), so
# a prose "to be confirmed" or "godmother to the Siedhorst child" never
# reads as a migration.  A destination may be a multi-word place ("South
# Dakota") and may itself be comma-qualified ("Halliday, South Dakota");
# the fragment is anchored at a comma (the comma-separated remarks the parser
# joins) or the start of the remarks, so a bare year elsewhere does not match.
_EMIGRATION_YEAR_RE = re.compile(
    r"(?i)(?:^|,\s*)(?P<year>\d{3,4})\s+to\s+"
    r"(?P<destination>[A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*)*"
    r"(?:\s*,\s*[A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*)*)*)"
)


def _emigration_destination_with_year(
    text: str,
) -> tuple[str, str] | None:
    """Return the ``(destination, year)`` of a dated emigration fragment
    embedded in a remarks string, or None.

    A children row can state the migration year and destination inside the
    remarks column, after a marriage remark: "m. Karl Dornfeld, 1910 to
    Halliday, South Dakota".  The year is the fragment's own "<year>"
    literal (never normalized), and the destination is the full
    (possibly multi-word, possibly comma-qualified) place.  The whole-cell
    "to Canada" shape has no year and is handled separately by
    ``_emigration_destination``; this helper is only for the dated form.
    """
    match = _EMIGRATION_YEAR_RE.search(text)
    if not match:
        return None
    destination = match.group("destination").strip()
    if not destination:
        return None
    return destination, match.group("year")


_MONTH_RE = MONTH_NAME_RE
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


# EXTR-01's sibling shape (docs/open_tasks.md sections 11 and 53): a
# family-sheet row written with a single space between the given-name
# column and the birth column lets ``_split_fields`` glue the person's
# birth date and place onto the name cell itself, so "<Given> <date>
# <place>" arrives as the given cell and the row's own birth fields stay
# empty. Left alone the fused string is a name no shape gate accepts (it
# carries digits), so the person fact is dropped while the parent-edge
# path mints a Person whose name contains the date.
#
# The peel is deliberately narrow: the name part must be a plausible name
# cell (name-shaped words, or a lone _NOT_A_NAME placeholder for a
# partially-named row), the date must state a 4-digit year (a truncated
# 3-digit year is refused -- the same conservative reading registers.py
# applies to its own truncated-year residue), and a trailing place must
# open like a proper noun. Anything else (a trailing "d. 1930" remark, a
# lone token, a name with digits) is left exactly as parsed.
_NAME_CELL_BIRTH_RE = re.compile(
    rf"^(?P<name>.+?)[^\S\n]+"
    rf"(?P<date>(?:\d{{1,2}}[^\S\n]+)?(?:{_MONTH_RE}\.?[^\S\n]+)?\d{{4}}\b)"
    rf"(?:[^\S\n]+(?P<place>.+))?$",
    re.IGNORECASE,
)
_NAME_CELL_PLACE_RE = re.compile(r"^(?:in\s+)?[A-ZÀ-Ý]")


def _usable_name_cell(text: str) -> bool:
    """True when ``text`` is a name cell the name-cell peel can hand back.

    Either a lone ``_NOT_A_NAME`` placeholder (a partially-named row whose
    fused name cell also states the birth data) or a name-shaped string
    (``_looks_like_name``) all of whose words open capitalized -- a
    trailing lowercase token is a remark fragment ("d.", "m."), never part
    of a name in this corpus, so it must not be peeled off as one.
    """
    if _is_placeholder(text):
        return True
    if not _looks_like_name(text):
        return False
    return all(word[:1].isupper() for word in text.split())


def _peel_name_cell_birth(cell: str | None) -> tuple[str, str, str | None] | None:
    """Split a fused ``<name> <date> <place>`` name cell.

    Returns ``(name, date, place)`` when the cell states a real birth date
    after a plausible name, else None; ``place`` is None when the cell
    states only the date. A pure, read-only transform of one already-split
    field: no I/O and no cross-row state, so a malformed cell simply returns
    None and the row keeps exactly the reading it had before.
    """
    if not cell:
        return None
    match = _NAME_CELL_BIRTH_RE.match(cell.strip())
    if not match:
        return None
    name = match.group("name").strip()
    date = match.group("date").strip()
    place = (match.group("place") or "").strip() or None
    if not _usable_name_cell(name):
        return None
    if place is not None and not _NAME_CELL_PLACE_RE.match(place):
        return None
    return name, date, place


def _record_dated_death(
    facts: dict[str, str | DeathContext],
    part: str,
    date_text: str,
    place_text: str | None,
) -> None:
    """Record a dated death's year and its place -- or, when the "place"
    is a war reference ("d. 1917 in WWI", "died 1943 in World War II"),
    a war death context instead of a fabricated place.

    A war name after "in" is a context, never a place: the tail is
    routed to a war reading rather than a fabricated death place.  The
    verbatim remark is kept as ``death_context_remark`` so the emitted
    PersonFact cites the exact text the parser matched.  The war context carries the stated year (the
    same ``DeathContext.year`` ``parse_war_death`` would read for
    "d. in WW 1917"), while the year also stays a dated ``death_year`` -- a
    dated death outranks the approximate war-period reading and is never
    re-read as a date-less "died" identity signal."""
    facts["death_year"] = date_text.strip()
    if not place_text:
        return
    war = war_reference(place_text)
    if war is not None:
        facts["death_context"] = DeathContext(
            war=war, kind="died", year=date_text.strip(),
        )
        facts["death_context_remark"] = part
    else:
        facts["death_place"] = place_text.strip()


def _parse_remarks(remarks: str) -> dict[str, str | DeathContext]:
    """Pull death and marriage date/place -- and a war-death reading --
    out of a row's free-text remarks column, e.g. "m. 27 Jan 1902 in
    Arzis, d. 13 Jun 1929 in Friedenstal", "d. 1927", "d. Jul 1929 in
    Friedenstal" (no day), or "d. in WW" / "vermisst im 1. Weltkrieg"
    (M045).  A remark like "m. Gottlieb Rehberg" (a child's spouse's
    name, not a date) is left alone -- only text that looks like a date
    (starts with a digit, or a month abbreviation) after "m."/"d." is
    treated as one.  War-death remarks are tried per comma-separated
    part *before* the dated path, because "d. in WW" starts with the
    same "d." prefix but its tail is not a date; the recognized part is
    kept verbatim under "death_context_remark" so the emitted
    PersonFact can cite exactly the text the parser matched."""
    looks_like_date = re.compile(rf"^(?:\d|{_MONTH_RE}\b)", re.IGNORECASE)
    facts: dict[str, str | DeathContext] = {}
    # A death verb AFTER a marriage remark belongs to the spouse summary
    # ("m. <name>, died"): it is that spouse's death, not this row's, and
    # must not become this person's death context.
    seen_marriage = False
    for part in re.split(r",\s*", remarks):
        part = part.strip()
        if re.match(r"(?i)^(?:m|verh)\.\s", part):
            seen_marriage = True
        context = parse_war_death(part)
        if context is not None:
            facts["death_context"] = context
            facts["death_context_remark"] = part
            continue
        # A bare death verb with a dated tail ("died 1890", "gest. 12 Mar
        # 1890") is a dated death, not a context: parse the tail with the
        # same date/place split the "d." path uses.
        bare = re.match(
            r"(?i)^(?:died|gest\.?|gestorben|verstorben|vermisst|missing|"
            r"killed|gefallen|\u2020)\s*(.+)$",
            part,
        )
        if bare and looks_like_date.match(bare.group(1).strip()):
            if not seen_marriage:
                dm = _DATE_WITH_PLACE_RE.match(bare.group(1).strip())
                if dm:
                    _record_dated_death(
                        facts, part, dm.group("date"), dm.group("place"),
                    )
            continue
        # A war-less, date-less death remark ("died", "died as child",
        # "vermisst") is a death context; it must never reach the birth
        # columns (the Sara-shape parser defect).
        plain = parse_plain_death(part) if not seen_marriage else None
        if plain is not None:
            facts["death_context"] = plain
            facts["death_context_remark"] = part
            continue
        m = re.match(r"(?i)^d\.\s*(.+)$", part)
        if m and looks_like_date.match(m.group(1).strip()):
            dm = _DATE_WITH_PLACE_RE.match(m.group(1).strip())
            if dm:
                _record_dated_death(
                    facts, part, dm.group("date"), dm.group("place"),
                )
            continue
        m = re.match(r"(?i)^m\.\s*(.+)$", part)
        if m and looks_like_date.match(m.group(1).strip()):
            dm = _DATE_WITH_PLACE_RE.match(m.group(1).strip())
            if dm:
                facts["marriage_year"] = dm.group("date").strip()
                if dm.group("place"):
                    facts["marriage_place"] = dm.group("place").strip()
    return facts


def _split_couple_summary_death(
    remarks: str,
) -> tuple[str | None, str | None, str | None, DeathContext | None] | None:
    """Detect a *couple-summary* death remark: ``m. <spouse name>, d. <date>``.

    A family-group-sheet child row sometimes summarizes the child's
    marriage and the *spouse's* death in one remarks cell, e.g.
    ``m. Johann Morgenbach, d. Dec 1929``: the child married Johann
    Morgenbach and Johann Morgenbach is the person who died in Dec 1929.
    Read literally, the trailing ``d.`` clause looks like the child's own
    death (M047/S02 root cause), so this helper carves the couple-summary
    shape out before any field lands on the child's row.

    Returns ``(spouse_name, death_year, death_place, death_context)``
    only when a non-date ``m.`` clause is *immediately* followed by a
    dated ``d.`` clause; otherwise ``None``. When the dated tail names a
    war instead of a place (``d. 1917 in WWI``), ``death_place`` is
    ``None`` and ``death_context`` carries the war reading, so the
    resolved spouse exports ``DATE`` + ``CAUS`` rather than a fabricated
    ``2 PLAC WWI``. The date/name distinction is the same one
    ``_parse_remarks`` makes: the ``m.`` tail is a spouse name only when
    it does not look like a date (a ``m. 1 May 1925`` marriage-date
    remark must never be read as a spouse name, and a bare ``d. <date>``
    with no preceding ``m. <name>`` is the child's own death, untouched).
    """
    looks_like_date = re.compile(rf"^(?:\d|{_MONTH_RE}\b)", re.IGNORECASE)
    parts = [part.strip() for part in re.split(r",\s*", remarks)]
    for index, part in enumerate(parts):
        marriage = re.match(r"(?i)^m\.\s*(.+)$", part)
        if not marriage:
            continue
        spouse_name = marriage.group(1).strip()
        if not spouse_name or looks_like_date.match(spouse_name):
            continue
        if index + 1 >= len(parts):
            continue
        death = re.match(r"(?i)^d\.\s*(.+)$", parts[index + 1])
        if not death:
            continue
        death_tail = death.group(1).strip()
        if not looks_like_date.match(death_tail):
            continue
        parsed = _DATE_WITH_PLACE_RE.match(death_tail)
        if not parsed:
            continue
        death_date = parsed.group("date").strip()
        place_text = (parsed.group("place") or "").strip() or None
        war = war_reference(place_text) if place_text else None
        if war is not None:
            return (
                spouse_name,
                death_date,
                None,
                DeathContext(war=war, kind="died", year=death_date),
            )
        return (spouse_name, death_date, place_text, None)
    return None


# A marriage remark's name tail: ``m. <Given> <Surname>``, ``m. <Given>
# (<AltGiven>)<Surname>`` or ``m. <Given> (<MaidenSurname>)``. The
# parenthetical is an explicit ALTERNATE-NAME statement the record makes --
# an alternate given name when a surname follows it, the surname itself when
# nothing does -- so reading it is reading the source, never a similarity
# guess (INV-02). ``_SPOUSE_REMARK_PAREN_RE`` splits it; the plain form is
# left to ``split_full_name``.
_SPOUSE_REMARK_PAREN_RE = re.compile(
    r"^(?P<given>[^()]+?)\s*\((?P<hint>[^()]+)\)\s*(?P<tail>.+)?$"
)
_SPOUSE_REMARK_TRAILING_NOISE = " .,;:?"


def _marriage_remark_name(remarks: str) -> str | None:
    """The person a children row's ``m. <name>`` remark names, or None.

    A children row in a family-group sheet states the child's own marriage
    as a free-text remark. Two shapes share the prefix and must not be
    confused with a date: ``m. 27 Jan 1902`` is a marriage date (handled by
    ``_parse_remarks``) while ``m. Lena (Helene)Unrath`` names the spouse.
    Only the latter is returned here.

    The couple-summary shape (``m. <name>, d. <date>``) keeps its own
    reader (``_split_couple_summary_death``) because it also carries the
    spouse's death; this helper is the name-only route, so a child row's
    spouse mention survives even when it states no date and no death --
    the mention section 80's doubled marriage edge is minted from."""
    looks_like_date = re.compile(rf"^(?:\d|{_MONTH_RE}\b)", re.IGNORECASE)
    for part in re.split(r",\s*", remarks):
        marriage = re.match(r"(?i)^m\.\s*(.+)$", part.strip())
        if not marriage:
            continue
        name = marriage.group(1).strip()
        if not name or looks_like_date.match(name):
            continue
        return name
    return None


def _spouse_remark_spellings(
    raw: str,
) -> tuple[tuple[str, str], tuple[tuple[str, str], ...]] | None:
    """The name spellings one ``m. <name>`` remark states.

    Returns ``((primary_given, primary_surname), all_spellings)`` or None
    when the text names nobody. The record itself writes the alternates:

    * ``Lena (Helene)Unrath`` -> ``Lena Unrath`` and ``Helene Unrath``
      (an alternate GIVEN name -- the parenthetical sits before the
      surname, with or without a space);
    * ``Elfriede (Quellenfeld)`` -> ``Elfriede Quellenfeld`` (the
      parenthetical is the surname: the maiden-name form);
    * ``Johann Morgenbach`` -> ``Johann Morgenbach``.

    Every spelling is one the source states, so the caller may reconcile
    any of them against an already-recorded identity. Nothing here compares
    spellings to each other (INV-02): each is keyed on its own through the
    curated variant table."""
    text = raw.strip().strip(_SPOUSE_REMARK_TRAILING_NOISE)
    if not text:
        return None
    match = _SPOUSE_REMARK_PAREN_RE.match(text)
    if match:
        given = match.group("given").strip()
        hint = match.group("hint").strip()
        tail = (match.group("tail") or "").strip()
        if tail:
            # ``<Given> (<AltGiven>)<Surname>``: the parenthetical is an
            # alternate given name the record states for the same person.
            spellings = [(given, tail), (hint, tail)]
        else:
            # ``<Given> (<Surname>)``: the parenthetical IS the surname.
            spellings = [(given, hint)]
    else:
        given, surname = split_full_name(text)
        if not given or not surname:
            return None
        spellings = [(given, surname)]

    deduped: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for spelling_given, spelling_surname in spellings:
        spelling_given = spelling_given.strip(_SPOUSE_REMARK_TRAILING_NOISE).strip()
        spelling_surname = spelling_surname.strip(_SPOUSE_REMARK_TRAILING_NOISE).strip()
        if not spelling_given or not spelling_surname:
            continue
        key = (normalize_name(spelling_given), normalize_name(spelling_surname))
        if key in seen:
            continue
        seen.add(key)
        deduped.append((spelling_given, spelling_surname))
    if not deduped:
        return None
    return deduped[0], tuple(deduped)


@dataclass(frozen=True)
class _PersonRow:
    """One parsed row of a family-group sheet.

    Frozen (D-08, mirroring the discipline of ``registers._Row``): the
    shared per-document parse (``_parsed_family_sheets`` below) hands the
    exact same row objects to every subject who reads this document -- not
    a copy per caller. Nothing may write to a row once the parse has built
    it; ``frozen=True`` turns a future write into a loud
    ``FrozenInstanceError`` at the point it happens, instead of one
    subject's reading silently leaking into another's. Sex is passed at
    construction (from the labelled column, D-16) rather than written on
    afterward -- exactly the same hazard that made ``registers._Row``
    frozen.
    """

    given: str | None = None
    surname: str | None = None
    birth_year: str | None = None
    birth_place: str | None = None
    death_year: str | None = None
    death_place: str | None = None
    sex: str | None = None
    marriage_year: str | None = None
    marriage_place: str | None = None
    # A structured war-death reading of this row's remarks (M045): set
    # only when a remark states the person died/was killed/went missing
    # in a world war.  ``death_context_remark`` is the verbatim remark
    # substring the parser matched, carried separately so per-field
    # evidence cites it rather than the whole row line.
    death_context: DeathContext | None = None
    death_context_remark: str | None = None
    # This row's own source line in the document (R015): the matched-row
    # evidence a PersonFact built from it cites. Set by
    # _parse_family_group_sheet_block, which passes the line each row is
    # parsed from; every labeled row and children-continuation line is
    # one source line in this format.
    raw: str | None = None
    # A couple-summary remark on a CHILD row (M047/S02): the row says
    # "m. <spouse name>, d. <date>", i.e. the child married this person
    # and *that person* died on the stated date. The death is carried
    # here instead of on the child's own death fields (which
    # ``_row_from_fields`` leaves empty); emission resolves the name
    # against the sheet's spouse rows before attributing it (T02).
    spouse_remark_name: str | None = None
    spouse_death_year: str | None = None
    spouse_death_place: str | None = None
    # A structured war-death reading of a couple-summary death (PR#52
    # review): when the spouse's death remark tail names a war instead of
    # a place ("m. <name>, d. 1917 in WWI"), ``spouse_death_place`` is
    # None and this carries the DeathContext so the resolved spouse emits
    # DATE + CAUS rather than a fabricated 2 PLAC WWI.
    spouse_death_context: DeathContext | None = None
    # A CHILD row's NAME-ONLY marriage remark (M070/S04): the row says
    # "m. <name>" and the tail names a person rather than a date -- the
    # child married this person. Unlike ``spouse_remark_name`` this carries
    # no death; it exists so a remark-only mention is reconciled against an
    # already-recorded spouse before any node is minted (section 80).
    marriage_remark_name: str | None = None
    # A children-row emigration remark (M062/S01): the cell said "to
    # Canada" / "nach Caucasus", so this row states where the person went
    # instead of a birthplace. ``birth_place`` stays None for such a row and
    # the verbatim source line (``raw``) is the claim's evidence.
    emigration_destination: str | None = None
    # The year of a DATED emigration fragment ("m. <name>, 1910 to
    # <destination>"): the fragment's own "<year>" literal, carried beside
    # ``emigration_destination``. None for the whole-cell "to Canada" shape,
    # which states no year.
    emigration_year: str | None = None
    # True when the emigration remark occupied the birth-cell position, so
    # recording it suppressed a would-be birthplace; False (the default)
    # when the destination was a dated fragment in the remarks column and
    # the row's birth data, if any, is real. Feeds the M062/S01 DEBUG count
    # so it can tell the two apart.
    emigration_suppressed_birth_place: bool = False
    # True when a remark-shaped name cell ("d. in Krasna") was blanked by
    # the name-cell guard in ``_row_from_fields`` -- the row kept its other
    # fields but neither name cell is a person name. Feeds the M077/S01
    # DEBUG count (name-free: count only, no name or place).
    name_cell_blanked: bool = False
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
    f: list[str], has_surname_column: bool, raw: str | None = None, sex: str | None = None,
) -> _PersonRow | None:
    """Build a _PersonRow from a table row already split into 2+-space
    fields: [surname, given, date/place, ...remarks] for labeled rows,
    or [given, date/place, ...remarks] for a children-list row (no
    surname column -- inherited from the family's surname). ``raw`` is
    the row's own source line, carried through as matched-row evidence
    (R015) -- copied out of the document text, never shared with the
    caller's structures. ``sex`` comes from the labelled row name (D-16:
    "husband:"/"father:" says M, "wife:"/"mother:" says F, children rows
    say nothing) and is passed AT CONSTRUCTION -- a shared row is frozen
    (D-08), so every parsed field is computed first and the row is
    constructed exactly once."""
    if has_surname_column:
        if len(f) < 2:
            return None
        surname, given, rest = f[0], f[1], f[2:]
    else:
        if not f:
            return None
        surname, given, rest = None, f[0], f[1:]

    # A remark that slid into the name cell ("d. in Krasna") is not a name:
    # blank it so the row can never emit a person named by a death/marriage
    # remark. The guard is case-insensitive on the leading verb (d./m./b./
    # geb./verh./gest.) and needs the period+space, so a genuine given name
    # is never caught. Blanking only the name cell leaves the row's own
    # birth/death/remark fields untouched.
    name_cell_blanked = False
    if given and _REMARK_PREFIX_RE.match(given.strip()):
        given = None
        name_cell_blanked = True
    if surname and _REMARK_PREFIX_RE.match(surname.strip()):
        surname = None
        name_cell_blanked = True

    # EXTR-01's sibling shape: the name cell itself can state the person's
    # birth date and place ("<Given> <date> <place>"), fused there by a
    # single-space column gutter. Peel it before anything reads the name, so
    # the emitted name is a name and the stated birth data becomes the row's
    # own birth fields -- cited by this row's source line like every other
    # field (R015), never invented.
    peeled_year: str | None = None
    peeled_place: str | None = None
    peeled_birth = _peel_name_cell_birth(given)
    if peeled_birth is not None:
        given, peeled_year, peeled_place = peeled_birth

    # The birth date/place column is often empty. _split_fields splits on
    # runs of 2+ spaces rather than reading fixed column positions, so a
    # blank birth cell leaves no placeholder behind -- the remarks column
    # simply slides left into the slot the birth cell would have held.
    # Taken positionally that puts "d. 1897 in Leipzig" where a birthplace
    # belongs and loses the death entirely. A remarks cell is recognisable
    # from its leading marker, so when the first field carries one, treat
    # the whole run as remarks and leave the birth fields empty.
    birth_year: str | None = None
    birth_place: str | None = None
    emigration_destination: str | None = None
    emigration_suppressed_birth_place: bool = False
    emigration_year: str | None = None
    if rest and (
        _REMARK_PREFIX_RE.match(rest[0])
        or _PLAIN_DEATH_CELL_RE.match(rest[0].strip())
    ):
        # The birth cell is empty and the remarks text slid into it (a
        # dated remark under _REMARK_PREFIX_RE, or a plain death remark).
        # Treat the whole run as remarks; never read the verb as a place.
        remarks = list(rest)
    elif rest:
        # A migration remark in the birth cell (M062/S01): the cell states
        # where this person went, so it is not a birthplace at all. Keep the
        # destination and leave both birth fields empty rather than folding
        # "to Canada" into birth_place.
        emigration_destination = _emigration_destination(rest[0])
        if emigration_destination is not None:
            emigration_suppressed_birth_place = True
            remarks = rest[1:]
        else:
            birth_year, birth_place = _split_date_place(rest[0])
            remarks = rest[1:]
            # A remarks cell set off by a single space rather than a column
            # gutter never splits into its own field -- it stays glued to the
            # birth cell, where _split_date_place reads it as the place. Move
            # it only when it actually parses as a dated remark: "b. Warsaw"
            # (German "bei Warsaw") and "M. Neustadt" are abbreviated place
            # names, not remarks, and have to stay where they are.
            if birth_place and _parse_remarks(birth_place):
                remarks = [birth_place, *remarks]
                birth_place = None
    else:
        remarks = list(rest)
    # A migration remark can also occupy a remarks slot after a genuine birth
    # cell ("1855 Tarutino   to Canada"). The same whole-field anchor applies:
    # only a field that IS the migration remark is consumed, and the birth data
    # the row states alongside it stays exactly as parsed.
    if emigration_destination is None:
        for _index, _field_text in enumerate(remarks):
            destination = _emigration_destination(_field_text)
            if destination is not None:
                emigration_destination = destination
                del remarks[_index]
                break
    # Adopt the name cell's peeled birth data only for a component the
    # row's own birth column does not state: the labelled column wins, and
    # the peel fills only what the fused cell stated while the columns left
    # the slot empty. Both readings cite the same source line, so no new
    # evidence claim is introduced (R015).
    if birth_year is None:
        birth_year = peeled_year
    if birth_place is None:
        birth_place = peeled_place

    death_year: str | None = None
    death_place: str | None = None
    marriage_year: str | None = None
    marriage_place: str | None = None
    death_context: DeathContext | None = None
    death_context_remark: str | None = None
    spouse_remark_name: str | None = None
    spouse_death_year: str | None = None
    spouse_death_place: str | None = None
    spouse_death_context: DeathContext | None = None
    marriage_remark_name: str | None = None
    if remarks:
        joined_remarks = ", ".join(remarks)
        # A dated emigration fragment in the remarks column: the row states
        # the migration year and destination after a marriage/death remark,
        # "m. Karl Dornfeld, 1910 to Halliday, South Dakota". The fragment is
        # a proper-noun destination and the birth data already parsed is
        # real, so it never suppresses a birthplace (the flag stays False).
        if emigration_destination is None:
            dated = _emigration_destination_with_year(joined_remarks)
            if dated is not None:
                emigration_destination, emigration_year = dated
        facts = _parse_remarks(joined_remarks)
        death_year = facts.get("death_year")  # type: ignore[assignment]
        death_place = facts.get("death_place")  # type: ignore[assignment]
        marriage_year = facts.get("marriage_year")  # type: ignore[assignment]
        marriage_place = facts.get("marriage_place")  # type: ignore[assignment]
        death_context = facts.get("death_context")  # type: ignore[assignment]
        death_context_remark = facts.get("death_context_remark")  # type: ignore[assignment]
        # A children row (no surname column) that summarizes the child's
        # marriage and the spouse's death: "m. <name>, d. <date>" states
        # the SPOUSE's death, so it must not land on the child's own death
        # fields. The couple-summary death is carried on the row instead
        # for the emission step to attribute to the resolved spouse
        # (M047/S02). Husband/wife rows keep today's parsing untouched.
        if not has_surname_column:
            couple_death = _split_couple_summary_death(joined_remarks)
            if couple_death is not None:
                spouse_remark_name, spouse_death_year, spouse_death_place, spouse_death_context = couple_death
                death_year = None
                death_place = None
                death_context = None
                death_context_remark = None
            # The same children row can state the marriage WITHOUT stating
            # the spouse's death ("m. Lena (Helene)Unrath"): the mention-only
            # shape section 80's doubled marriage edge was minted from. The
            # name is kept on the row so emission can reconcile it against
            # the sheet's own spouse row instead of dropping it (M070/S04).
            marriage_remark_name = _marriage_remark_name(joined_remarks)
    return _PersonRow(
        given=given, surname=surname,
        birth_year=birth_year, birth_place=birth_place,
        death_year=death_year, death_place=death_place,
        sex=sex,
        marriage_year=marriage_year, marriage_place=marriage_place,
        death_context=death_context, death_context_remark=death_context_remark,
        raw=raw,
        spouse_remark_name=spouse_remark_name,
        spouse_death_year=spouse_death_year,
        spouse_death_place=spouse_death_place,
        spouse_death_context=spouse_death_context,
        marriage_remark_name=marriage_remark_name,
        emigration_destination=emigration_destination,
        emigration_suppressed_birth_place=emigration_suppressed_birth_place,
        emigration_year=emigration_year,
        name_cell_blanked=name_cell_blanked,
    )


@dataclass
class _Couple:
    """One family unit on a family-group sheet — one husband row, zero or more
    wife rows, children rows, and the grandparent pairs reconciled by surname."""
    husband: _PersonRow | None = None
    # Ordinal-2+ husbands on the same couple (remarriage: "husband 2:" etc.).
    extra_husbands: list[_PersonRow] = field(default_factory=list)
    wives: list[_PersonRow] = field(default_factory=list)
    children: list[_PersonRow] = field(default_factory=list)
    husband_father: _PersonRow | None = None
    husband_mother: _PersonRow | None = None
    wife_father: _PersonRow | None = None
    wife_mother: _PersonRow | None = None
    # Grandparent pairs where surname reconciliation couldn't determine which
    # spouse side they belong to — persons emitted but edges withheld (INV-03).
    unreconcilable_pairs: list[tuple[_PersonRow | None, _PersonRow | None]] = field(default_factory=list)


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
    # Per-couple grouping built by _parse_family_group_sheet_block — replaces
    # the old positional parent_pairs slotting for multi-family sheets.
    couples: list[_Couple] = field(default_factory=list)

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


@lru_cache(maxsize=1024)
def _parsed_family_sheets(
    document_text: str,
    document_url: str = "",
    cache_dir: Path | str | None = None,
) -> tuple[tuple[tuple[str, ...], _FamilySheet | None], ...]:
    """One shared per-document parse of every family-group-sheet block:
    a tuple of per-block entries ``(block_lines, sheet)`` in block order,
    where ``block_lines`` is the block's lines as a tuple and ``sheet`` is
    the parsed ``_FamilySheet`` (None for a block that parses to no
    family). The single subject-independent parse half that INV-01's
    subject-relative emission consumes: both ``_record_context_birth_data``
    and ``_family_sheet_candidates`` iterate THIS structure -- memoized as
    the sibling of ``_segment_family_group_sheets`` -- so a block is
    parsed once per document, not once per subject who reads it (the
    measured 61% warm-run share: on T01's probe, 220,000 block parses /
    15.18s cum for a 10-subject sweep, each subject re-parsing every block
    despite the parse being entirely subject-independent).

    Keyed on the document text itself, never the document URL (D-01): the
    same URL can carry a snippet at one point in a crawl and the full
    document at another (``crawl.py:123``, whenever the per-person
    ``max_docs_per_person`` cap stopped the fetch), so a URL key would
    risk serving a snippet-derived parse to a later subject holding the
    full text, or the reverse -- wrong output, not a cache miss. Keying on
    the text makes that case a harmless miss instead, by construction.

    The large keys are cheap because ``crawl.document_texts`` hands back
    the identical string object on every re-read, so Python's per-object
    cached ``str`` hash means a 3.2MB key is hashed once, not once per
    subject (D-02) -- the same reasoning as the sibling parse memos
    (``registers._parse_rows``, ``_segment_family_group_sheets``).

    Bounded at ``maxsize=1024`` (D-06): the identical rationale and bound
    as the sibling parse memos -- the measured 465-document cached corpus
    saturated them at ``currsize=465`` with zero eviction, so 1024 is
    roughly double that with headroom, and 1024 keys of parsed sheets fit
    the same comfortable RSS headroom the T-01-19 run measured with the
    earlier memos unbounded.

    Read-only-by-convention sharing, structurally guaranteed: every sheet,
    couple and row object in the returned entries is handed to every
    subject who reads the document -- not a copy per caller. The rows are
    FROZEN (``_PersonRow``, D-08: a future write is a loud
    ``FrozenInstanceError``, the same guarantee ``registers._Row`` carries
    for the register parse); ``_Couple``/``_FamilySheet`` and their list
    fields stay ordinary dataclasses -- their lists are the parse's own
    append surface, and post-parse they are read-only by convention, the
    same convention ``_record_context_birth_data``'s returned dicts already
    document. Tests that change parsing between runs must clear this memo
    like the other parse memos (tests/conftest.py's autouse fixture, D-07;
    MEM134).

    Cross-run persistence (M090/S03): when ``cache_dir`` (the response-cache
    root) is given, this per-document parse is loaded from
    ``<cache_dir>/extraction_cache/<identity>__family_sheets.json`` -- keyed
    on ``(document_url, EXTRACTION_CACHE_VERSION, sha256(document_text))`` --
    and, on a miss, written there after the parse. ``cache_dir`` defaults to
    None and None means no disk entry is read or written. The extra
    arguments join this memo's key, so repeat subjects in one process still
    hit the in-process memo; the disk counters measure cross-run activity.

    On a disk hit the per-document DEBUG counts emitted by the compute path
    below (emigration remarks, blanked parent cells, remark-blanked name
    cells) are NOT re-emitted: the parse they count was skipped. That is a
    warm-run-only observability gap, never a correctness change -- they are
    counts only, carry no names or places, and the artifact itself is
    byte-identical to the one a cold run computed.

    The round trip preserves the shared-row object graph above: the
    artifact serializer (``_family_sheet_graph_to_dict``) writes each
    distinct row once into a row pool and references it by index, so a
    warm hit hands back the same one-object-per-source-row sharing the
    cold parse built. Emission keys row dedupe on ``id()``, so duplicating
    rows on the way through disk would silently drop parent-child edges.
    """
    identity_key = ""
    sha = ""
    if cache_dir is not None:
        sha = _content_sha256(document_text)
        identity_key = _extraction_cache_identity_key(document_url, sha)
        cached = _read_extraction_entry(
            cache_dir,
            identity_key,
            "family_sheets",
            expected_url=document_url,
            expected_sha=sha,
            deserialize=_parsed_family_sheets_from_dict,
        )
        if cached is not None:
            return cast(
                "tuple[tuple[tuple[str, ...], _FamilySheet | None], ...]",
                cached,
            )
    parsed = tuple(
        (tuple(block_lines), _parse_family_group_sheet_block(block_lines))
        for block_lines in _segment_family_group_sheets(document_text)
    )
    # M062/S01 observability: one DEBUG count per document (this parse is
    # memoized on the document text, so the line is emitted once per distinct
    # document, not once per subject who reads it). Counts only -- no names,
    # no place strings (INV-05 review discipline). ``recognised`` counts every
    # emigration destination found; ``suppressed_birth_place`` counts only the
    # subset whose remark occupied the birth-cell position (so recording it
    # cleared a would-be birthplace). A dated fragment in the remarks column
    # counts as recognised but never as suppressed: the birth data alongside
    # it is real.
    recognised = 0
    suppressed_birth_place = 0
    for _block_lines, sheet in parsed:
        if sheet is None:
            continue
        for row in (
            *sheet.husbands, *sheet.wives, *sheet.children,
            *sheet.extra_grandparents,
            sheet.husband_father, sheet.husband_mother,
            sheet.wife_father, sheet.wife_mother,
        ):
            if row is None or not row.emigration_destination:
                continue
            recognised += 1
            if row.emigration_suppressed_birth_place:
                suppressed_birth_place += 1
    if recognised:
        _log.debug(
            "Emigration remarks: recognised=%d suppressed_birth_place=%d",
            recognised, suppressed_birth_place,
        )
    # M075/S03 observability: one DEBUG count per document of the
    # ``father:``/``mother:`` parent-cell rows that state a usable given name
    # beside a blanked (placeholder) surname -- the shape whose readable name
    # is the row's own given plus its name-free anchor. Count only: no name,
    # no place (INV-05 review discipline). The zero stays quiet.
    blanked_parent_cells = sum(
        1
        for _block_lines, sheet in parsed
        if sheet is not None
        for row in (
            sheet.husband_father, sheet.husband_mother,
            sheet.wife_father, sheet.wife_mother,
            *sheet.extra_grandparents,
        )
        if (
            row is not None
            and row.given
            and row.surname
            and not _is_placeholder(row.given)
            and _is_placeholder(row.surname)
        )
    )
    if blanked_parent_cells:
        _log.debug(
            "[parent-cell] placeholder_surname=%d", blanked_parent_cells,
        )
    # M077/S01 observability: one DEBUG count per document of the rows whose
    # name cell was blanked by the remark-prefix guard -- a remark/place
    # fragment ("d. in Krasna") that must never be minted as a person name.
    # Count only: no name, no place (INV-05 review discipline). The zero stays
    # quiet.
    remark_blanked_name_cells = sum(
        1
        for _block_lines, sheet in parsed
        if sheet is not None
        for row in (
            *sheet.husbands, *sheet.wives, *sheet.children,
            *sheet.extra_grandparents,
            sheet.husband_father, sheet.husband_mother,
            sheet.wife_father, sheet.wife_mother,
        )
        if row is not None and row.name_cell_blanked
    )
    if remark_blanked_name_cells:
        _log.debug(
            "[name-cell] remark_blanked=%d", remark_blanked_name_cells,
        )
    if cache_dir is not None:
        _write_extraction_entry(
            cache_dir,
            identity_key,
            "family_sheets",
            _parsed_family_sheets_to_dict(parsed),
            document_url=document_url,
            source_sha256=sha,
        )
    return parsed


def _parse_family_group_sheet_block(lines: list[str]) -> _FamilySheet | None:
    sheet = _FamilySheet()
    current_couple: _Couple | None = None
    cur_father: _PersonRow | None = None
    cur_mother: _PersonRow | None = None

    def _assign_pair(father_row: _PersonRow | None, mother_row: _PersonRow | None) -> None:
        """Reconcile a father:/mother: pair to the husband's or wife's side of
        current_couple by the father row's surname (INV-02: exact match only,
        no edit distance). Falls back to arrival-order tiebreak when surname
        evidence is absent or ambiguous.

        A placeholder cell states no name (D-14, ``_is_placeholder``): a
        blanked father surname (``father:    ___    Johann``) is the same
        absent evidence as an empty cell and never a spelling to compare,
        and a blanked mother surname keeps the row's usable given name --
        the mother the source states -- while emission resolves her through
        the row's own name-free anchor instead of a fabricated ``Surname``.
        That is what keeps a placeholder-bearing mother row from taking the
        parent slot the father row's stated name belongs in."""
        if current_couple is None or (father_row is None and mother_row is None):
            return
        f_has_surname = bool(
            father_row
            and father_row.surname
            and not _is_placeholder(father_row.surname)
        )
        f_surname = (
            normalize_name(father_row.surname) if f_has_surname else None
        )
        h_surname = normalize_name(current_couple.husband.surname) if current_couple.husband and current_couple.husband.surname else None
        w_surname = normalize_name(current_couple.wives[0].surname) if current_couple.wives and current_couple.wives[0].surname else None
        matches_h = bool(f_surname and h_surname and f_surname == h_surname)
        matches_w = bool(f_surname and w_surname and f_surname == w_surname)
        if f_surname and not matches_h and not matches_w:
            # Surname matches neither spouse — unreconcilable (INV-03: edge withheld, person kept).
            current_couple.unreconcilable_pairs.append((father_row, mother_row))
            return
        # Order tiebreak when surname evidence is absent or agrees with both spouses.
        if matches_h and not matches_w:
            preferred = "husband"
        elif matches_w and not matches_h:
            preferred = "wife"
        else:
            preferred = "husband" if current_couple.husband_father is None else "wife"
        if preferred == "husband":
            if current_couple.husband_father is None:
                current_couple.husband_father, current_couple.husband_mother = father_row, mother_row
            elif current_couple.wife_father is None:
                current_couple.wife_father, current_couple.wife_mother = father_row, mother_row
            else:
                current_couple.unreconcilable_pairs.append((father_row, mother_row))
        else:
            if current_couple.wife_father is None:
                current_couple.wife_father, current_couple.wife_mother = father_row, mother_row
            elif current_couple.husband_father is None:
                current_couple.husband_father, current_couple.husband_mother = father_row, mother_row
            else:
                current_couple.unreconcilable_pairs.append((father_row, mother_row))

    def _flush_pair() -> None:
        nonlocal cur_father, cur_mother
        if cur_father is not None or cur_mother is not None:
            _assign_pair(cur_father, cur_mother)
        cur_father = cur_mother = None

    for line in lines:
        m = _FAMILY_SHEET_LABEL_RE.match(line)
        if not m:
            # a children-continuation line: given name (+ dates), no label
            if _CHILD_CONTINUATION_RE.match(line):
                child = _row_from_fields(_split_fields(line), has_surname_column=False, raw=line)
                if child and child.given and child.given[:1].isupper():
                    sheet.children.append(child)
                    if current_couple is not None:
                        current_couple.children.append(child)
            continue

        label = m.group(1).lower()
        ordinal_str = m.group(2)
        ordinal = int(ordinal_str) if ordinal_str else 1
        f = _split_fields(m.group(3))

        if label == "husband":
            row = _row_from_fields(f, has_surname_column=True, raw=line, sex="M")
            if row:
                sheet.husbands.append(row)
                if ordinal == 1:
                    # Each ordinal-1 husband opens a new couple; flush any
                    # pending grandparent pair from the previous couple first.
                    _flush_pair()
                    current_couple = _Couple(husband=row)
                    sheet.couples.append(current_couple)
                elif current_couple is not None:
                    # Ordinal-2+ husband: remarriage on the same couple (e.g.
                    # "husband 2:" after "husband 1:").
                    current_couple.extra_husbands.append(row)
        elif label == "wife":
            row = _row_from_fields(f, has_surname_column=True, raw=line, sex="F")
            if row:
                sheet.wives.append(row)
                if current_couple is not None:
                    current_couple.wives.append(row)
        elif label == "children":
            child = _row_from_fields(f, has_surname_column=False, raw=line)
            if child and child.given and child.given[:1].isupper():
                sheet.children.append(child)
                if current_couple is not None:
                    current_couple.children.append(child)
        elif label == "father":
            if ordinal > 1:
                # Ordinal >1: emit as person (done in _family_sheet_candidates),
                # but don't open a new parent_pairs entry (ambiguous which spouse side).
                row = _row_from_fields(f, has_surname_column=True, raw=line, sex="M")
                if row:
                    sheet.extra_grandparents.append(row)
            else:
                if cur_father is not None or cur_mother is not None:
                    _flush_pair()
                cur_father = _row_from_fields(f, has_surname_column=True, raw=line, sex="M")
        elif label == "mother":
            if ordinal > 1:
                # Ordinal >1: emit as person but don't assign to parent_pairs.
                row = _row_from_fields(f, has_surname_column=True, raw=line, sex="F")
                if row:
                    sheet.extra_grandparents.append(row)
            else:
                cur_mother = _row_from_fields(f, has_surname_column=True, raw=line, sex="F")
                _flush_pair()

    _flush_pair()

    # Populate backward-compat grandparent fields from the first couple so
    # existing callers that read sheet.husband_father etc. keep working.
    if sheet.couples:
        c0 = sheet.couples[0]
        sheet.husband_father = c0.husband_father
        sheet.husband_mother = c0.husband_mother
        sheet.wife_father = c0.wife_father
        sheet.wife_mother = c0.wife_mother

    if sheet.husband.given is None and sheet.wife.given is None:
        return None
    return sheet


def _context_key(given: str | None, surname: str | None) -> tuple[str, str] | None:
    """The record-context map's canonical name key, shared by the builder
    and every emission-side lookup so the two can never drift.

    The same normalization vocabulary the identity machinery keys on
    (extraction's ``normalize_name``; the graph adds variant resolution on
    top in ``person_identity_key``, which needs a table this module does
    not hold -- a variant table name stated differently across rows keys
    differently here, a conservative miss, never a wrong feed). Children
    rows carry no surname of their own, so callers pass the row's family
    surname for them, exactly as ``_collision_suffix_for`` keys them.
    Rows whose given cell is unusable (missing or a placeholder) key to
    None: they name nothing the graph can match a canonical identity
    on. The surname part is never gated -- an unusable surname cell keys
    under its literal cell text both here and at lookup, so it can only
    ever meet rows of the same broken shape (honest and inert)."""
    if not given or _is_placeholder(given):
        return None
    return (normalize_name(given), normalize_name(surname or ""))


def _collapse_record_birth_values(
    values: list[tuple[str, str]],
) -> tuple[str | None, str | None] | None:
    """Collapse a record's stated (birth_year, birth_place) values for one
    canonical name into exactly one canonical value, or None.

    "Distinct" is judged by the machinery's own comparisons (D074): a
    year through ``_extract_year``, a place through ``normalize_place``
    -- no new comparison vocabulary, no edit distance (INV-02). A stated
    component another statement omits is missing detail, not a
    disagreement (the same disposition ``_describe_conflict`` makes for
    "1902" vs "20 Oct 1902"), so one year stated on two rows, one of
    which also names the place, collapses to that one value; two
    different years, or two different places, do not collapse -- they
    are the conservative ambiguous case and collapse to None, which
    leaves every mention's routing exactly as pre-S01 (the ambiguity
    residual documented in the module docstring).

    Returns (stated_year, stated_place) -- the RAW stated strings for the
    single distinct value, either possibly None when the record states
    only the other component -- or None when the values do not collapse.
    """
    if not values:
        return None
    year_ints = {_extract_year(y) for (y, _p) in values if y}
    year_ints.discard(None)
    if len(year_ints) > 1:
        return None
    places = {normalize_place(p) for (_y, p) in values if p}
    if len(places) > 1:
        return None
    year_int = next(iter(year_ints), None)
    stated_year = next(
        (y for (y, _p) in values if y and _extract_year(y) == year_int), None,
    )
    stated_place = next(
        (p for (_y, p) in values if p and normalize_place(p) == next(iter(places), None)), None,
    )
    if stated_year is None and stated_place is None:
        return None
    return (stated_year, stated_place)


@lru_cache(maxsize=1024)
def _record_context_birth_data(
    document_text: str,
    document_url: str = "",
    cache_dir: Path | str | None = None,
) -> tuple[tuple[dict[tuple[str, str], list[tuple[str, str]]], ...], dict[tuple[str, str], list[tuple[str, str]]]]:
    """Per-document record-context birth data map (D074).

    Re-uses the shared per-document parse (``_parsed_family_sheets``, the
    memoized sibling of ``_segment_family_group_sheets`` that also feeds
    ``_family_sheet_candidates``) over the WHOLE document -- every block,
    every couple. INV-01 gates only candidate emission (which family a
    subject-relative emission may attach), never parsing, so the same
    parse (now the ONE shared parse per document) already holds every row
    this map needs; nothing new is parsed here.

    This builder and the emission path enumerate the ONE shared
    per-document structure, so block indices align by construction -- the
    exclude-own-block rule in ``_record_context_for_mention`` cannot
    drift.

    Returns (block_maps, document_map): ``block_maps[i]`` maps canonical
    ``(given, surname)`` keys to the (birth_year, birth_place) pairs
    stated by block i's labeled rows -- husbands, wives and grandparents
    keyed by each row's own surname cell, children keyed by their
    couple's family surname (the sheet fallback for children attached to
    no couple), exactly the vocabulary ``_collision_suffix_for`` keys
    collision rows with; ``document_map`` aggregates all blocks. Rows
    stating no birth data contribute nothing. The returned structures
    are memoized and shared across subjects -- read-only by convention,
    same as the parse memos this module already publishes.

    Memoized on the document text itself, keyed at the same maxsize as
    ``_segment_family_group_sheets`` (D-05/D-06: subject-independent,
    one canonical per-document parse shape; the emission side consumes
    it once per subject-relative sheet). Tests that change parsing
    between runs must clear it like the other parse memos (MEM134).

    ``document_url``/``cache_dir`` are threaded to ``_parsed_family_sheets``
    (defaulting to no persistence), which owns the cross-run disk cache; the
    map itself is derived from that memoized parse and is never persisted on
    its own.
    """
    block_maps: list[dict[tuple[str, str], list[tuple[str, str]]]] = []
    for _block_lines, sheet in _parsed_family_sheets(
        document_text, *_extraction_memo_extra_args(document_url, cache_dir)
    ):
        per_block: dict[tuple[str, str], list[tuple[str, str]]] = {}
        if sheet is not None:
            sheet_fallback = sheet.husband.surname or sheet.wife.surname
            fed: set[int] = set()

            def _feed(row: _PersonRow, surname_for_key: str | None) -> None:
                if row is None or id(row) in fed:
                    return
                if row.birth_year is None and row.birth_place is None:
                    return
                key = _context_key(row.given, surname_for_key)
                if key is None:
                    return
                fed.add(id(row))
                per_block.setdefault(key, []).append((row.birth_year, row.birth_place))

            for couple in sheet.couples:
                family_surname = (
                    (couple.husband.surname if couple.husband else None)
                    or (couple.wives[0].surname if couple.wives else None)
                    or sheet_fallback
                )
                if couple.husband:
                    _feed(couple.husband, couple.husband.surname)
                for row in couple.extra_husbands:
                    _feed(row, row.surname)
                for row in couple.wives:
                    _feed(row, row.surname)
                for row in couple.children:
                    _feed(row, family_surname)
                for gp in (couple.husband_father, couple.husband_mother,
                           couple.wife_father, couple.wife_mother):
                    _feed(gp, gp.surname if gp else None)
                for father_row, mother_row in couple.unreconcilable_pairs:
                    if father_row:
                        _feed(father_row, father_row.surname)
                    if mother_row:
                        _feed(mother_row, mother_row.surname)
            # Children attached to no couple (a children: label the parser
            # saw before any husband row): keyed by the sheet fallback, the
            # same shape the emission side uses for them.
            for row in sheet.children:
                _feed(row, sheet_fallback)
            for row in sheet.extra_grandparents:
                _feed(row, row.surname)
        block_maps.append(per_block)

    document_map: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for per_block in block_maps:
        for key, values in per_block.items():
            document_map.setdefault(key, []).extend(values)

    # T03: register rows join the document-level map with the same
    # canonical keys, so a register document's data-less mention (a
    # death-kind row, or an undated one) can resolve against the birth
    # data the same record states for its name. Deferred import:
    # registers.py imports this module's fact types inside
    # register_candidates -- a module-scope import would be circular.
    # _parse_rows is text-memoized exactly like this builder, so a
    # register document pays one extra hit, and death-kind rows -- whose
    # when-blob T03 routes into the death fields -- carry no birth data
    # and are skipped by the guard below naturally. A family-sheet
    # document (no Father+Mother header line) reaches _parse_rows' own
    # no-header exit and costs nothing but one memo hit.
    from .registers import _parse_rows as _register_parse_rows
    for row in _register_parse_rows(document_text):
        if row.birth_year is None and row.birth_place is None:
            continue
        key = _context_key(row.given, row.surname)
        if key is None:
            continue
        document_map.setdefault(key, []).append((row.birth_year, row.birth_place))
    return tuple(block_maps), document_map


def _record_context_for_mention(
    block_maps: tuple[dict[tuple[str, str], list[tuple[str, str]]], ...],
    exclude_block: int,
    key: tuple[str, str] | None,
) -> tuple[str | None, str | None]:
    """Record-context birth data for one mention's canonical key.

    Values come from every block EXCEPT the mention's own -- rows in the
    mention's own block that share its canonical name are same-sheet
    collisions (the ``_collision_suffix_for`` premise: provably different
    people), so they neither feed nor receive context -- then collapsed
    by ``_collapse_record_birth_values`` (None unless exactly one
    distinct canonical value remains)."""
    if key is None:
        return (None, None)
    values = [
        (y, p)
        for i, block_map in enumerate(block_maps)
        if i != exclude_block
        for (y, p) in block_map.get(key, ())
    ]
    return _collapse_record_birth_values(values) or (None, None)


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
    named after a parent or grandparent) -- or when this child has a
    same-named sibling among the selected couple's own children (an
    infant and a later child of the same name, M050/S02). In both cases
    it is the row's own birth year, or (for the sibling shape) its own
    death year when no birth data is stated. It's folded into the identity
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
    # Provenance of ``identity_suffix`` when a non-extraction producer set
    # it: "parent-pair" for a register row keyed on its resolved parent
    # couple (a stable identity signal, not a birth-data disambiguator).
    # None for every family-sheet suffix (birth/death data) and for facts
    # that carry no suffix. The crawl's agreeing-default rejoin (M069/S01)
    # must never drop a parent-pair suffix: two same-named people with the
    # same vitals but different parents are exactly the D214 split.
    identity_source: str | None = None
    # Set only for partially-named rows (exactly one of given/surname is
    # usable). Crawl.py uses these directly instead of re-splitting raw_name,
    # preserving the empty part rather than discarding the person entirely.
    explicit_parts: tuple[str, str] | None = None
    # A name-independent source anchor for a partially-named mention
    # (docs/open_tasks.md section 12's reopening condition): the family
    # sheet block and row ordinal the mention was parsed from, never the
    # name text. ``get_or_create_person`` folds it into its own index so
    # the same source row resolves to the same (always non-name-matchable)
    # Person no matter how many facts that row emits, while two different
    # placeholder rows stay two nodes. None for every fully-named mention.
    identity_anchor: str | None = None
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
    # D074 record-context birth data, identity-resolution ONLY: stated
    # birth data for this canonical name found in this record's OTHER
    # family-sheet blocks, attached when this row states no birth data of
    # its own. Never merged into person attributes, never cited as
    # evidence, never exported -- crawl.py reads these only when routing
    # the mention's identity (own data always wins). None when the record
    # states nothing, two-plus distinct values, or the row is
    # partially named.
    context_birth_year: str | None = None
    context_birth_place: str | None = None
    # M060/S02 provenance guard: True for a fact built from a row's OWN
    # name cell -- the row says this person IS the row's subject -- and
    # False for a fact built from a PARENT cell (the register's
    # Father/Mother column fact, whose ``raw_name`` is the parent named by
    # that cell while the row's leading name cell names somebody else).
    # crawl.py reads this before merging: when it is True and the evidence
    # row's leading ``Surname, Given`` cell parses, the fact's canonical
    # identity must match that cell's, or the fact's vital fields are
    # withheld with an INV-03 note instead of merged onto a person the
    # source row does not name. A parent-cell fact is deliberately False:
    # its evidence row is the child's, so a mismatch there is the correct
    # shape, not a defect. Default True because every construction site but
    # the register parent-cell one builds from the row's own mention.
    row_name_is_fact_subject: bool = True
    # A structured war-death reading of this row's remarks (M045). None
    # for a plain or undated death, so existing output is unchanged. The
    # matched verbatim remark is cited through ``evidence["death_context"]``
    # and is never folded into ``death_year``: a missing-in-action remark
    # is a disappearance, not a dated death.
    death_context: DeathContext | None = None
    # A children-row emigration remark (M062/S01): "to Canada" /
    # "nach Caucasus" states where this person went, not where they were
    # born. The destination is carried here (never as ``birth_place``) and
    # the verbatim row is cited through
    # ``evidence["emigration_destination"]``.
    emigration_destination: str | None = None
    # The year of a DATED emigration fragment ("m. <name>, 1910 to
    # <destination>"): the fragment's own year literal, cited through
    # ``evidence["emigration_year"]``. None for the whole-cell "to Canada"
    # shape, which states no year.
    emigration_year: str | None = None
    # M094/S01 T01: the deceased's stated ORIGIN ("Poland") from a
    # death-kind register's "Birthplace"/"Born" column. It is deliberately
    # NOT ``birth_place`` -- a death row states no birth data of its own
    # (T03 record-kind honesty) -- and is cited through
    # ``evidence["birth_place"]`` because the same row states it. Crawl-side
    # death attribution reads it as positive corroboration. None for every
    # fact built without an origin column, so existing construction sites
    # are unchanged.
    origin_birth_place: str | None = None
    # True when this fact is a BARE dated death row -- a name plus a death,
    # no family anchor: the columnar death register's row, or a GEDLIST
    # ``+`` death line. That is the only shape the crawl's death-row
    # attribution guard exists for (M094/S01 T02): a bare row cannot choose
    # between two same-named identities by name. A family-sheet death
    # remark on the person's own restated row is NOT bare -- the sheet
    # anchors the person -- so it stays False and the guard never fires for
    # it (M094 review required change 3). False by default; set only by the
    # register and GEDLIST producers.
    bare_death_row: bool = False


@dataclass
class FamilySheetResult:
    candidates: list[RelationCandidate] = field(default_factory=list)
    person_facts: list[PersonFact] = field(default_factory=list)
    marriages: list["MarriageFact"] = field(default_factory=list)
    parent_child_facts: list["ParentChildFact"] = field(default_factory=list)
    sibling_facts: list["SiblingFact"] = field(default_factory=list)
    # Raw (given, derived family surname) pairs for every surname-less
    # child row of the subject's own couple (M085/S01 FR-02). Children
    # rows carry no surname column, so their own name is the given plus
    # the family's surname; this is the pair the crawl enqueues as a
    # terminal search subject. Emitted raw -- the crawl canonically
    # dedupes via ``person_identity_key`` -- and withheld entirely when
    # either part is missing/placeholder (D-14, INV-03: never guess a
    # name).
    child_terminal_subjects: list[tuple[str, str]] = field(default_factory=list)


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
    # D074 record-context birth data, identity-resolution ONLY, per side:
    # stated birth data for that side's canonical name found in this
    # record's OTHER family-sheet blocks, attached when the side's own row
    # states no birth data. Never merged into person attributes, never
    # exported -- crawl.py reads these only when routing the side's
    # identity (own data always wins).
    spouse_a_context_birth_year: str | None = None
    spouse_a_context_birth_place: str | None = None
    spouse_b_context_birth_year: str | None = None
    spouse_b_context_birth_place: str | None = None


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
    # Provenance of ``child_identity_suffix`` (same contract as
    # ``PersonFact.identity_source``): "parent-pair" for a register row
    # keyed on its resolved parent couple, None for a family-sheet
    # birth-data suffix. The M069/S01 agreeing-default rejoin skips the
    # parent-pair case so it can never fold the D214 split.
    child_identity_source: str | None = None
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
    # Each side's OWN raw line where the record has one: the
    # husband:/wife:/children:/father:/mother: row the builder read that
    # side's birth data from. The crawl cites it for the side's birth data
    # (R015: the row that states the fact), because the fact's
    # evidence_snippet is the whole family-sheet block, whose first line
    # is another person's row. Empty for a record whose snippet is already
    # the row -- a register row or a non-Bessarabian record line -- which
    # the crawl then cites.
    parent_evidence_text: str = ""
    child_evidence_text: str = ""
    child_birth_year: str | None = None
    child_birth_place: str | None = None
    # D074 record-context birth data, identity-resolution ONLY, per side:
    # stated birth data for that side's canonical name found in this
    # record's OTHER family-sheet blocks, attached when the side's own row
    # states no birth data. Never merged into person attributes, never
    # exported -- crawl.py reads these only when routing the side's
    # identity (own data always wins).
    parent_context_birth_year: str | None = None
    parent_context_birth_place: str | None = None
    child_context_birth_year: str | None = None
    child_context_birth_place: str | None = None
    # M042/S04 parent pair: the OTHER parent the same record states for
    # this child (the husband row for a wife's fact, the wife row for a
    # husband's fact, the other grandparent for a grandparent's fact, the
    # other register column for a register fact). Carried per fact so the
    # crawl can treat the record's own parent PAIR as an identity signal
    # without re-deriving block geometry -- None when the record names
    # only one parent, which is never a pair (absence of evidence).
    co_parent_name: str | None = None
    co_parent_birth_year: str | None = None
    co_parent_birth_place: str | None = None
    co_parent_context_birth_year: str | None = None
    co_parent_context_birth_place: str | None = None
    # R089 (M042/S06): the parent side of this fact is named ONLY by a
    # parent cell -- a family-sheet ``father:``/``mother:`` grandparent row
    # or a register Father/Mother column -- never by a ``husband:``/
    # ``wife:``/``children:`` row. Such a person may be discoverable only
    # through this row, so the crawl grants them its bounded parent-cell
    # hop allowance. False for an ordinary family-sheet child fact, whose
    # parents are the sheet's own husband:/wife: rows (already reachable
    # through the sheet's relatives).
    parent_cell_only: bool = False
    # The labelled sex of the PARENT side when the source states one
    # (M050/S04 T04): "M" from a register Father column or a family-sheet
    # ``husband:``/``father:`` row, "F" from a Mother column or a
    # ``wife:``/``mother:`` row. Never guessed from the name text (D-14);
    # None when the source names the parent without a labelled column. It
    # lets the crawl tell a father cell from a mother cell, which is what
    # makes couple-first mother resolution possible.
    parent_sex: str | None = None
    # Where this parent cell came from (M050/S04 T04): "register" for a
    # register Father/Mother column, "family_sheet" for a sheet's own
    # husband/wife rows, "grandparent" for a sheet's ``father:``/
    # ``mother:`` rows. The crawl's couple-first mother-cell rule is scoped
    # to "register": a register states a child's two cells independently
    # and the cells vary from row to row, while a family sheet's
    # husband/wife pair is the record's own explicit couple and a
    # grandparent's parentage is stated directly. None for every other
    # source, which keeps the pre-existing resolution untouched.
    parent_cell_origin: str | None = None
    # Explicit (given, surname) parts for a PARTIALLY-named side (exactly
    # one part usable), mirroring ``PersonFact.explicit_parts``: the crawl
    # uses these instead of re-splitting the display name, preserving the
    # empty part. None when the side is fully named, in which case the
    # display name's split is authoritative.
    parent_explicit_parts: tuple[str, str] | None = None
    child_explicit_parts: tuple[str, str] | None = None
    # The name-independent source anchors for those partially-named sides
    # (see ``PersonFact.identity_anchor``). A partially-named side is only
    # allowed to source an edge when its anchor is present: the anchor is
    # what ties the edge endpoint to that row's own PersonFact node instead
    # of minting a fresh placeholder node, and what keeps two placeholder
    # siblings apart. None for a fully-named side.
    parent_identity_anchor: str | None = None
    child_identity_anchor: str | None = None


@dataclass
class SiblingFact:
    """A sibling pair pulled directly from a family group sheet,
    independent of which family member the crawl subject happened to
    match. Emitted as a clique over the sheet's children, so a single
    visit links every child to every other child -- the crawl must be
    able to record the full sibling clique even when it only ever
    searches the parent (a child's full name almost never appears as a
    contiguous phrase in the source, so searching a child by name returns
    no hits and would never reach this sheet).

    Mirrors ParentChildFact: each side carries its own birth data and a
    same-sheet collision suffix, so the crawl can resolve both sides
    independently without relying on whichever identity is the default
    under a shared name.
    """

    sibling_a_name: str
    sibling_b_name: str
    document_url: str
    evidence_snippet: str
    sibling_a_identity_suffix: str | None = None
    sibling_b_identity_suffix: str | None = None
    # A parser-added provenance annotation that is NOT part of the source
    # text (same contract as ParentChildFact.evidence_note).
    evidence_note: str = ""
    sibling_a_birth_year: str | None = None
    sibling_a_birth_place: str | None = None
    sibling_b_birth_year: str | None = None
    sibling_b_birth_place: str | None = None
    # Each sibling's OWN raw line, cited for that sibling's birth data the
    # way a parent-child fact cites each side's row (see
    # ``ParentChildFact.parent_evidence_text``).
    sibling_a_evidence_text: str = ""
    sibling_b_evidence_text: str = ""
    # D074 record-context birth data, identity-resolution ONLY, per side
    # (same contract as ParentChildFact's context fields).
    sibling_a_context_birth_year: str | None = None
    sibling_a_context_birth_place: str | None = None
    sibling_b_context_birth_year: str | None = None
    sibling_b_context_birth_place: str | None = None


def _resolve_spouse_death_overrides(
    sheet: _FamilySheet,
) -> dict[_PersonRow, tuple[str | None, str | None, DeathContext | None, _PersonRow]]:
    """Resolve child-row couple-summary remarks to the spouse rows they name.

    M047/S02: a child row's ``m. <spouse name>, d. <date>`` remark names the
    *spouse's* death (T01 carries it on the row as
    ``spouse_remark_name``/``spouse_death_year``/``spouse_death_place``).
    This resolves that name -- variant-aware and deterministic (INV-02: the
    curated variant table, never edit distance) -- against the sheet's own
    husband/wife rows, so the emission step can attribute the death to the
    right Person instead of leaving it unattributed or putting it back on
    the child.

    Returns a map ``spouse_row -> (death_year, death_place, death_context,
    child_row)``.
    Only an *unambiguous* resolution is recorded: exactly one husband/wife
    row on this sheet must share the remark name's identity key. Zero
    matches (a spouse named nowhere on the sheet) or two-plus (two rows
    that cannot be told apart on name alone) withhold the death entirely
    (INV-03: the check rejects the edge/value, never the person). Two child
    rows naming the same spouse with *conflicting* deaths are equally
    ambiguous and withhold it.

    ``sheet.husbands`` already contains every ordinal-2+ husband (the
    ``extra_husbands`` entries are appended to it during the parse); the
    couple lists are merged in anyway, identity-deduped, so the candidate
    set can never depend on which list a future parser variant fills.
    """
    candidate_rows: list[_PersonRow] = []
    seen_row_ids: set[int] = set()
    for row in (
        *sheet.husbands,
        *(h for couple in sheet.couples for h in couple.extra_husbands),
        *sheet.wives,
    ):
        if id(row) in seen_row_ids:
            continue
        seen_row_ids.add(id(row))
        # A row usable as a name-matching target needs both a usable given
        # name and surname (full_name() applies the placeholder rules).
        if row.full_name() is None:
            continue
        candidate_rows.append(row)

    variant_table = _default_variant_table()
    overrides: dict[_PersonRow, tuple[str | None, str | None, DeathContext | None, _PersonRow]] = {}
    for child in sheet.children:
        if not child.spouse_remark_name:
            continue
        given, surname = split_full_name(child.spouse_remark_name)
        if not given or not surname:
            continue
        remark_key = person_identity_key(given, surname, variant_table)
        matches = [
            row
            for row in candidate_rows
            if person_identity_key(row.given or "", row.surname or "", variant_table) == remark_key
        ]
        if len(matches) != 1:
            continue
        target = matches[0]
        death = (
            child.spouse_death_year,
            child.spouse_death_place,
            child.spouse_death_context,
            child,
        )
        existing = overrides.get(target)
        if existing is None:
            overrides[target] = death
        elif existing[:3] != death[:3]:
            # Two child rows name the same spouse with different deaths --
            # no deterministic winner, so withhold (INV-03).
            del overrides[target]
    return overrides


def _first_stated_surname(*surnames: str | None) -> str | None:
    """First surname cell that actually states a name (D-14, INV-03).

    A placeholder cell (``___``, ``_NOT_A_NAME``) is a truthy string but
    states no name, so a bare ``or`` chain would let it shadow the other
    spouse's real surname -- the "missing-husband" family sheet (a
    placeholder husband row beside a named wife) would then withhold every
    surname-less child instead of recovering the family name the wife's row
    states. Order is caller-supplied (husband first, then wife), so the
    historical preference is preserved whenever the husband does state a
    surname.
    """
    for surname in surnames:
        if surname and not _is_placeholder(surname):
            return surname
    return None


def _family_sheet_candidates(
    document_text: str,
    subject_given: str,
    subject_surname: str,
    document_url: str,
    *,
    cache_dir: Path | str | None = None,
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

    ``cache_dir`` (keyword-only, defaulting to None) is the response-cache
    root, threaded to both subject-independent memos this function reads
    (``_record_context_birth_data`` and ``_parsed_family_sheets``) so their
    cross-run disk cache is used. Nothing subject-relative is persisted:
    this function's own selection and emission stay per-subject.
    """
    result = FamilySheetResult()
    memo_args = _extraction_memo_extra_args(document_url, cache_dir)
    context_blocks, _record_context_document_map = _record_context_birth_data(
        document_text, *memo_args
    )
    # ONE shared per-document parse (T02, M011/S02): the subject-
    # independent block segmentation + parse runs once per document in
    # ``_parsed_family_sheets`` -- this per-subject loop only SELECTS among
    # the shared sheets. Every subject-relative line below is that
    # selection and stays exactly as INV-01 demands; the block index is
    # the shared structure's order, so the exclude-own-block rule in the
    # record-context lookups cannot drift from the context builder's
    # indices (they enumerate the same tuple).
    parsed_sheets = _parsed_family_sheets(document_text, *memo_args)
    # The document's own stated couples, indexed once (M070/S04): a children
    # row's ``m. <name>`` remark names the child's spouse, and when THIS
    # document also carries that person's own ``husband:``/``wife:`` row the
    # remark is reconciled onto it -- the remark is then emitted with the
    # row's spelling and birth data instead of as a dataless second spelling
    # (section 80's doubled marriage edge). Same document-wide row pool the
    # M047/S02 death-override resolver reads; no new comparison vocabulary.
    document_spouse_rows: list[_PersonRow] = []
    _indexed_row_ids: set[int] = set()
    for _parsed_block_lines, _parsed_sheet in parsed_sheets:
        if _parsed_sheet is None:
            continue
        for _candidate_row in (
            *_parsed_sheet.husbands,
            *(_extra for _couple in _parsed_sheet.couples for _extra in _couple.extra_husbands),
            *_parsed_sheet.wives,
        ):
            if id(_candidate_row) in _indexed_row_ids:
                continue
            _indexed_row_ids.add(id(_candidate_row))
            if _candidate_row.full_name() is None:
                continue
            document_spouse_rows.append(_candidate_row)

    def _document_spouse_row_for(
        spellings: tuple[tuple[str, str], ...], variant_table: VariantTable,
    ) -> _PersonRow | None:
        """The ONE row of this document a remark's spellings name, or None.

        Every stated spelling is keyed on its own (``person_identity_key``,
        curated variant table -- never similarity, INV-02). Exactly one row
        must match: zero means the document never names this person (the
        remark stays a bare spelling) and two-plus means the document itself
        cannot place her, so neither is bound."""
        wanted = {
            person_identity_key(given, surname, variant_table)
            for given, surname in spellings
        }
        matches = [
            row for row in document_spouse_rows
            if person_identity_key(
                row.given or "", row.surname or "", variant_table,
            ) in wanted
        ]
        if len(matches) != 1:
            return None
        return matches[0]

    for block_index, (block_lines, sheet) in enumerate(parsed_sheets):
        if sheet is None:
            continue
        snippet = "\n".join(block_lines)
        # Children's rows carry no surname column of their own (inherited
        # from the family) -- fall back to the wife's surname when the
        # husband's row is absent/unknown (e.g. a widow or single-mother
        # family sheet), rather than only ever falling back to the
        # husband's.
        family_surname = _first_stated_surname(
            sheet.husband.surname, sheet.wife.surname,
        )

        # Name-independent source anchors for partially-named rows (the
        # reopening condition recorded in docs/open_tasks.md section 12).
        # The anchor is the family-sheet block's document order plus the
        # row's ordinal within that block's parsed sheet -- never the name
        # text -- so every fact one source row emits resolves to the same
        # Person, every subject who re-reads the document agrees, and two
        # distinct placeholder rows keep two identities.
        #
        # The block's own content hash scopes the position because the same
        # URL can be read first as a snippet and later as the full document
        # (D-01), and a block's index is then not comparable between the
        # two texts. Equal block text at the same position hashes equal (so
        # a repeated read of the same row still resolves to one Person);
        # drifted text hashes differently, which mints the conservative
        # duplicate instead of cross-linking two different placeholder
        # rows. The hash is in-process only -- an anchor never leaves the
        # graph -- so no output depends on a process-randomized value.
        _block_scope = format(hash(block_lines) & 0xFFFFFFFF, "x")
        _row_ordinals: dict[int, int] = {}

        def _index_anchor_row(row: _PersonRow | None) -> None:
            if row is None or id(row) in _row_ordinals:
                return
            _row_ordinals[id(row)] = len(_row_ordinals)

        for _anchor_couple in sheet.couples:
            _index_anchor_row(_anchor_couple.husband)
            for _anchor_row in (*_anchor_couple.wives, *_anchor_couple.extra_husbands):
                _index_anchor_row(_anchor_row)
            for _anchor_father, _anchor_mother in _anchor_couple.unreconcilable_pairs:
                _index_anchor_row(_anchor_father)
                _index_anchor_row(_anchor_mother)
        for _anchor_row in (
            *sheet.husbands, *sheet.wives, *sheet.children,
            *sheet.extra_grandparents,
            sheet.husband_father, sheet.husband_mother,
            sheet.wife_father, sheet.wife_mother,
        ):
            _index_anchor_row(_anchor_row)

        def _row_anchor(row: _PersonRow) -> str | None:
            """The name-independent source anchor for one parsed row, or
            None for a row this block's ordinal map does not hold. The
            format is opaque to every consumer: it is only ever compared
            for equality inside the graph's anchor index, never parsed,
            displayed or exported."""
            ordinal = _row_ordinals.get(id(row))
            if ordinal is None:
                return None
            return f"{document_url}#family-sheet:{_block_scope}:{block_index}:{ordinal}"

        def _row_parts(
            row: _PersonRow | None, fallback_surname: str | None = None,
        ) -> tuple[str | None, tuple[str, str] | None, str | None]:
            """(display name, explicit parts, anchor) for one row.

            A row with a composed ``full_name`` returns that name and no
            parts/anchor -- the historic parent-child/grandparent path,
            which (unlike the ``fact()`` PersonFact gate) never applied the
            ``_looks_like_name`` shape test, so byte-identical behaviour is
            preserved for every row it accepted. A partially-named row
            (exactly one usable cell) returns the usable part as its
            display name plus the explicit (given, surname) parts and the
            name-independent row anchor that lets the crawl link the edge
            onto the row's own Person. Anything else (neither part usable)
            returns (None, None, None) and emits nothing.
            """
            name = row.full_name(fallback_surname) if row is not None else None
            if name:
                return name, None, None
            parts = row.partial_person(fallback_surname) if row is not None else None
            if parts is None:
                return None, None, None
            return (parts[0] or parts[1]), parts, _row_anchor(row)

        def _collision_suffix_for(row: _PersonRow) -> str | None:
            """If this row's (given, family_surname) exactly matches the
            husband's, wife's, or a grandparent's within this same sheet
            -- very common in this corpus, where a child is named after a
            parent or grandparent -- return the row's own birth year so
            the caller can keep this person distinct from that other one,
            instead of merging parent and child into a single Person.

            M050/S02: the SAME couple can also state two children with the
            same given name -- most often an infant who died young and a
            later child named after them, but also a second marriage's
            child on a multi-couple sheet. Neither row collides with a
            parent, so both used to get None and merge into one Person,
            quietly discarding the later child's own birth/death data.
            The identity index holds exactly one DEFAULT (unsuffixed) slot
            per name, so the first-listed same-named child keeps it and
            every later one is disambiguated by its own stated vital data:
            its birth year, else its death year (the infant's only stated
            date), canonicalised through ``_canonical_identity_suffix`` so
            the suffix is exactly the index key the graph computes and the
            raw date shape ("12 May 1888") never mints its own identity.
            A row stating neither date still gets None, so a pair with no
            distinguishing data merges exactly as before (nothing to split
            on; INV-02: no heuristic split). Only rows that really are
            children of ``_sc_children`` enter this branch, so a husband
            who happens to share a child's given name keeps the old
            parent-collision behaviour untouched.

            ``_sc_children`` is bound by the emission branch before any
            call: every caller below sits inside the
            ``is_husband``/``is_wife``/``is_child``/``is_grandparent``
            branch that assigns it from the selected subject couple."""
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
            row_given = normalize_name(row.given)
            row_position = next(
                (i for i, child_row in enumerate(_sc_children) if child_row is row),
                None,
            )
            if row_position is not None and any(
                earlier.given and normalize_name(earlier.given) == row_given
                for earlier in _sc_children[:row_position]
            ):
                return _canonical_identity_suffix(row.birth_year or row.death_year)
            return None

        # M047/S02: a child row's ``m. <spouse>, d. <date>`` remark names
        # the SPOUSE's death, not the child's. This map resolves such a
        # remark to the one husband/wife row it names and is populated
        # below (once the subject's couple rows are selected). ``fact``
        # reads it, and ``fact`` is the single emission point for every
        # row in all four branches, so the override cannot drift between
        # them. Keyed on the frozen row object itself.
        spouse_death_overrides: dict[
            _PersonRow, tuple[str | None, str | None, DeathContext | None, _PersonRow]
        ] = {}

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
            # A war-death reading cites the verbatim remark the parser
            # matched, not the whole row (M045): the remark is a
            # substring of the row's source line, so it stays a plain
            # substring citation like every other field's evidence.
            if row.death_context is not None:
                row_evidence["death_context"] = row.death_context_remark or row.raw or ""
            # M047/S02: a spouse row named by a child row's couple-summary
            # remark takes that death when it states none of its own; a
            # row that states its own death keeps it (per field). The
            # citation is the CHILD's row -- the line that actually states
            # the death -- not the spouse row that merely receives it.
            death_year = row.death_year
            death_place = row.death_place
            death_context = row.death_context
            spouse_death = spouse_death_overrides.get(row)
            if spouse_death is not None:
                override_year, override_place, override_context, override_row = spouse_death
                if death_year is None and override_year is not None:
                    death_year = override_year
                    row_evidence["death_year"] = override_row.raw or ""
                if death_place is None and override_place is not None:
                    death_place = override_place
                    row_evidence["death_place"] = override_row.raw or ""
                if death_context is None and override_context is not None:
                    death_context = override_context
                    row_evidence["death_context"] = override_row.raw or ""
            # D074 record-context: fed only when this row states no birth
            # data of its own (own data always wins), keyed from the row's
            # own name cells -- its surname cell, or the family surname for
            # a data-less-surname children row -- exactly the key the
            # context builder used for it.
            context_birth_year, context_birth_place = (None, None)
            name, parts, anchor = _row_parts(row, fallback_surname)
            # The PersonFact path keeps its historic ``_looks_like_name``
            # shape gate: a composed name that is not name-shaped (e.g. the
            # EXTR-01 digit-merged row) emits no PersonFact here, while the
            # relationship path above still reads it exactly as before.
            if name is not None and parts is None and _looks_like_name(name):
                if row.birth_year is None and row.birth_place is None:
                    context_birth_year, context_birth_place = _record_context_for_mention(
                        context_blocks, block_index, _context_key(row.given, row.surname or fallback_surname),
                    )
                result.person_facts.append(
                    PersonFact(
                        name, row.birth_year, row.birth_place, death_year, death_place, row.sex,
                        identity_suffix, is_subject,
                        document_url=document_url, evidence=row_evidence,
                        context_birth_year=context_birth_year, context_birth_place=context_birth_place,
                        death_context=death_context,
                        emigration_destination=row.emigration_destination,
                        emigration_year=row.emigration_year,
                    )
                )
                return
            # Partially-named row: exactly one cell is usable. Its
            # name-independent row anchor rides along so the same row's
            # ParentChildFact (if any) resolves onto this very Person.
            if parts is not None:
                given_part, surname_part = parts
                # Use the usable part as raw_name for display/logging.
                raw = given_part or surname_part
                # A remark-shaped partial name is not a person (defense in
                # depth: the name-cell guard above usually blanks it first).
                if not _looks_like_name(raw):
                    return
                result.person_facts.append(
                    PersonFact(
                        raw_name=raw,
                        birth_year=row.birth_year,
                        birth_place=row.birth_place,
                        death_year=death_year,
                        death_place=death_place,
                        sex=row.sex,
                        identity_suffix=identity_suffix,
                        is_subject=is_subject,
                        explicit_parts=(given_part, surname_part),
                        identity_anchor=anchor,
                        document_url=document_url,
                        evidence=row_evidence,
                        death_context=death_context,
                        emigration_destination=row.emigration_destination,
                        emigration_year=row.emigration_year,
                    )
                )

        def add(
            raw_name: str | None, role: str, relation_type: RelationType, pattern_name: str,
            birth_year: str | None = None, birth_place: str | None = None,
            alternate_names: tuple[str, ...] = (),
            reconciliation_only: bool = False,
            birth_row: _PersonRow | None = None,
        ) -> None:
            if not raw_name or not _looks_like_name(raw_name):
                return
            # D074 record-context: only when this side states no birth data
            # of its own (family-sheet spouse candidates that carry the
            # row's own dates skip the lookup entirely). Prose-pattern
            # candidates never reach add(); their context stays None.
            context_birth_year, context_birth_place = (None, None)
            if birth_year is None and birth_place is None:
                add_given, add_surname = split_full_name(raw_name)
                context_birth_year, context_birth_place = _record_context_for_mention(
                    context_blocks, block_index, _context_key(add_given, add_surname),
                )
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
                    birth_evidence_text=(birth_row.raw or "") if birth_row is not None else "",
                    context_birth_year=context_birth_year,
                    context_birth_place=context_birth_place,
                    alternate_names=alternate_names,
                    reconciliation_only=reconciliation_only,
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
        # After T02: scan all couples' grandparent rows, not only couple 0's.
        is_grandparent = any(
            gp is not None and _matches_subject(gp.given, gp.surname, subject_given, subject_surname)
            for c in sheet.couples
            for gp in (c.husband_father, c.husband_mother, c.wife_father, c.wife_mother)
        )

        # Find which couple the subject belongs to (for couple-scoped emission).
        subject_couple: _Couple | None = None
        if is_husband:
            for _c in sheet.couples:
                if _c.husband and _matches_subject(_c.husband.given, _c.husband.surname, subject_given, subject_surname):
                    subject_couple = _c
                    break
        elif is_wife:
            for _c in sheet.couples:
                if any(_matches_subject(w.given, w.surname, subject_given, subject_surname) for w in _c.wives):
                    subject_couple = _c
                    break
        elif is_child:
            for _c in sheet.couples:
                _c_sur = _first_stated_surname(
                    _c.husband.surname if _c.husband else None,
                    _c.wives[0].surname if _c.wives else None,
                )
                if _c_sur and normalize_name(_c_sur) == normalize_name(subject_surname):
                    if any(normalize_name(ch.given or "") == normalize_name(subject_given) for ch in _c.children):
                        subject_couple = _c
                        break
        elif is_grandparent:
            for _c in sheet.couples:
                if any(
                    gp is not None and _matches_subject(gp.given, gp.surname, subject_given, subject_surname)
                    for gp in (_c.husband_father, _c.husband_mother, _c.wife_father, _c.wife_mother)
                ):
                    subject_couple = _c
                    break

        # Resolve family_surname to the subject's couple so children rows (which
        # carry no surname column) inherit the right family name and
        # _collision_suffix_for detects collisions within the right scope.
        if subject_couple:
            family_surname = _first_stated_surname(
                subject_couple.husband.surname if subject_couple.husband else None,
                subject_couple.wives[0].surname if subject_couple.wives else None,
            ) or family_surname

        if is_husband or is_wife or is_child or is_grandparent:
            # Couple-scoped helpers — default to sheet-level fields for sheets
            # that pre-date couple grouping (e.g. wife-only sheets with no husband row).
            _sc_husband: _PersonRow | None = (
                subject_couple.husband if subject_couple else (sheet.husbands[0] if sheet.husbands else None)
            )
            _sc_wives: list[_PersonRow] = subject_couple.wives if subject_couple else sheet.wives
            _sc_children: list[_PersonRow] = subject_couple.children if subject_couple else sheet.children
            _sc_hf: _PersonRow | None = subject_couple.husband_father if subject_couple else sheet.husband_father
            _sc_hm: _PersonRow | None = subject_couple.husband_mother if subject_couple else sheet.husband_mother
            _sc_wf: _PersonRow | None = subject_couple.wife_father if subject_couple else sheet.wife_father
            _sc_wm: _PersonRow | None = subject_couple.wife_mother if subject_couple else sheet.wife_mother
            _sc_wife: _PersonRow | None = _sc_wives[0] if _sc_wives else None

            # M085/S01 FR-02: each surname-less child of this sheet's own
            # (subject-relative) couple is a terminal search subject of
            # their own. Children rows are parsed with
            # ``has_surname_column=False``, so their own surname is always
            # None and the family surname is the derived one. The
            # ``full_name`` guard withholds a pair whose given name or
            # derived surname is missing/placeholder (D-14, INV-03).
            for _terminal_child in _sc_children:
                if _terminal_child.full_name(family_surname) is None:
                    continue
                result.child_terminal_subjects.append(
                    (_terminal_child.given, family_surname)
                )

            # M047/S02: resolve every child row's couple-summary death
            # remark on this sheet against its husband/wife rows before
            # any emission below -- exactly one match attributes the death
            # to that row, zero or two-plus withholds it (INV-03: never
            # fabricate a target off an ambiguous name).
            spouse_death_overrides.update(_resolve_spouse_death_overrides(sheet))

            # R008, INV-03: detect ambiguous remarriage sides.
            # _multi_w: couple has multiple wives (husband remarried).
            # _multi_h: couple has extra_husbands (wife remarried, ordinal-2+).
            _multi_w = len(_sc_wives) > 1
            _multi_h = len(subject_couple.extra_husbands) > 0 if subject_couple else len(sheet.husbands) > 1
            if _multi_h and _multi_w:
                _child_parents: tuple[_PersonRow, ...] = ()
            elif _multi_w:
                _child_parents = (_sc_husband,) if _sc_husband else ()
            elif _multi_h:
                _child_parents = tuple(_sc_wives)
            else:
                _child_parents = tuple(p for p in ([_sc_husband] if _sc_husband else []) + list(_sc_wives) if p)

            for child in _sc_children:
                child_name, child_parts, child_anchor = _row_parts(child, family_surname)
                if child_name is None:
                    continue
                # INV-02: a partially-named child may source the edge only
                # through its name-independent row anchor. Without one the
                # edge is withheld (the person is still emitted by fact()),
                # never anchored on a guessed name part.
                if child_parts is not None and child_anchor is None:
                    continue
                child_suffix = _collision_suffix_for(child)
                # D074 record-context per side: each side's row that states
                # no birth data takes the record's stated data for its name
                # (own block's rows for the same canonical name excluded --
                # same-sheet collisions).
                child_ctx_year, child_ctx_place = (None, None)
                if child.birth_year is None and child.birth_place is None:
                    child_ctx_year, child_ctx_place = _record_context_for_mention(
                        context_blocks, block_index, _context_key(child.given, family_surname),
                    )
                for parent_row in _child_parents:
                    parent_name, parent_parts, parent_anchor = _row_parts(parent_row)
                    if parent_name is not None:
                        # Same anchor rule for the parent side: a
                        # partially-named parent needs the row anchor, or
                        # the edge is withheld rather than guessed.
                        if parent_parts is not None and parent_anchor is None:
                            continue
                        parent_ctx_year, parent_ctx_place = (None, None)
                        if parent_row.birth_year is None and parent_row.birth_place is None:
                            parent_ctx_year, parent_ctx_place = _record_context_for_mention(
                                context_blocks, block_index, _context_key(parent_row.given, parent_row.surname),
                            )
                        # M042/S04: the record's own parent PAIR -- the other
                        # parent row in this child's _child_parents tuple.
                        co_parent_row = next(
                            (p for p in _child_parents if p is not parent_row), None,
                        )
                        co_parent_name = co_parent_row.full_name() if co_parent_row else None
                        co_ctx_year, co_ctx_place = (None, None)
                        if (
                            co_parent_row is not None
                            and co_parent_row.birth_year is None
                            and co_parent_row.birth_place is None
                        ):
                            co_ctx_year, co_ctx_place = _record_context_for_mention(
                                context_blocks, block_index,
                                _context_key(co_parent_row.given, co_parent_row.surname),
                            )
                        result.parent_child_facts.append(
                            ParentChildFact(
                                parent_name, child_name, document_url, snippet, child_suffix,
                                parent_birth_year=parent_row.birth_year, parent_birth_place=parent_row.birth_place,
                                parent_evidence_text=parent_row.raw or "",
                                child_evidence_text=child.raw or "",
                                child_birth_year=child.birth_year, child_birth_place=child.birth_place,
                                parent_context_birth_year=parent_ctx_year, parent_context_birth_place=parent_ctx_place,
                                child_context_birth_year=child_ctx_year, child_context_birth_place=child_ctx_place,
                                co_parent_name=co_parent_name,
                                co_parent_birth_year=(
                                    co_parent_row.birth_year if co_parent_row is not None else None
                                ),
                                co_parent_birth_place=(
                                    co_parent_row.birth_place if co_parent_row is not None else None
                                ),
                                co_parent_context_birth_year=co_ctx_year,
                                co_parent_context_birth_place=co_ctx_place,
                                # M050/S04 T04: the labelled sex of the
                                # parent row (husband -> M, wife -> F) and
                                # the origin tag that keeps the crawl's
                                # register-only mother-cell rule off this
                                # record's own explicit couple.
                                parent_sex=parent_row.sex,
                                parent_cell_origin="family_sheet",
                                parent_explicit_parts=parent_parts,
                                child_explicit_parts=child_parts,
                                parent_identity_anchor=parent_anchor,
                                child_identity_anchor=child_anchor,
                            )
                        )

            # Sibling clique (M029): every unordered pair of named children
            # in this sheet becomes one SiblingFact, independent of the
            # subject. A child's full name almost never appears as a
            # contiguous phrase in the source (the child row carries only
            # the given name), so searching a child by name usually returns
            # no hits and the subject-is-sibling path alone leaves the
            # sibling edges as a star around whichever child happened to be
            # found -- the parent's visit must connect the children to each
            # other here instead. Per-side data mirrors the parent_child_facts
            # loop: own row birth data, else the record-context data for that
            # canonical name (identity routing only), and a same-sheet
            # collision suffix.
            _named_children: list[tuple[_PersonRow, str, str | None, str | None, str | None]] = []
            for _child in _sc_children:
                _child_name = _child.full_name(family_surname)
                if not _child_name:
                    continue
                _child_ctx_year, _child_ctx_place = (None, None)
                if _child.birth_year is None and _child.birth_place is None:
                    _child_ctx_year, _child_ctx_place = _record_context_for_mention(
                        context_blocks, block_index, _context_key(_child.given, family_surname),
                    )
                _named_children.append(
                    (_child, _child_name, _collision_suffix_for(_child), _child_ctx_year, _child_ctx_place)
                )
            for _i in range(len(_named_children)):
                for _j in range(_i + 1, len(_named_children)):
                    _row_a, _name_a, _suffix_a, _ctx_y_a, _ctx_p_a = _named_children[_i]
                    _row_b, _name_b, _suffix_b, _ctx_y_b, _ctx_p_b = _named_children[_j]
                    result.sibling_facts.append(
                        SiblingFact(
                            _name_a, _name_b, document_url, snippet,
                            sibling_a_identity_suffix=_suffix_a,
                            sibling_b_identity_suffix=_suffix_b,
                            sibling_a_birth_year=_row_a.birth_year, sibling_a_birth_place=_row_a.birth_place,
                            sibling_b_birth_year=_row_b.birth_year, sibling_b_birth_place=_row_b.birth_place,
                            sibling_a_evidence_text=_row_a.raw or "",
                            sibling_b_evidence_text=_row_b.raw or "",
                            sibling_a_context_birth_year=_ctx_y_a, sibling_a_context_birth_place=_ctx_p_a,
                            sibling_b_context_birth_year=_ctx_y_b, sibling_b_context_birth_place=_ctx_p_b,
                        )
                    )

            # Grandparent-to-spouse parent_child_facts: scoped to the subject's
            # couple so a multi-family sheet only links each grandparent pair to
            # the spouse whose family name was reconciled to them, not positionally
            # to the first husband/wife on the sheet.
            def _grandparent_ctx(row) -> tuple[str | None, str | None]:
                """The record-context birth data for a grandparent row that
                states none of its own (same D074 rule as every other side)."""
                if row is None or row.birth_year is not None or row.birth_place is not None:
                    return (None, None)
                return _record_context_for_mention(
                    context_blocks, block_index, _context_key(row.given, row.surname),
                )

            def _append_grandparent_fact(grandparent, co_grandparent, child_row) -> None:
                """One grandparent->child fact, carrying the record's own
                parent PAIR (the other grandparent on this side)."""
                grandparent_name, grandparent_parts, grandparent_anchor = _row_parts(grandparent)
                child_name, child_parts, child_anchor = _row_parts(child_row)
                if grandparent_name is None or child_name is None:
                    return
                # INV-02: a partially-named side sources the edge only via
                # its own name-independent row anchor.
                if grandparent_parts is not None and grandparent_anchor is None:
                    return
                if child_parts is not None and child_anchor is None:
                    return
                gp_ctx_year, gp_ctx_place = _grandparent_ctx(grandparent)
                co_ctx_year, co_ctx_place = _grandparent_ctx(co_grandparent)
                child_ctx_year, child_ctx_place = (None, None)
                if child_row.birth_year is None and child_row.birth_place is None:
                    child_ctx_year, child_ctx_place = _record_context_for_mention(
                        context_blocks, block_index, _context_key(child_row.given, child_row.surname),
                    )
                result.parent_child_facts.append(
                    ParentChildFact(
                        grandparent_name, child_name, document_url, snippet,
                        parent_birth_year=grandparent.birth_year, parent_birth_place=grandparent.birth_place,
                        parent_evidence_text=grandparent.raw or "",
                        child_evidence_text=child_row.raw or "",
                        child_birth_year=child_row.birth_year, child_birth_place=child_row.birth_place,
                        parent_context_birth_year=gp_ctx_year, parent_context_birth_place=gp_ctx_place,
                        child_context_birth_year=child_ctx_year, child_context_birth_place=child_ctx_place,
                        co_parent_name=(co_grandparent.full_name() if co_grandparent else None),
                        co_parent_birth_year=(
                            co_grandparent.birth_year if co_grandparent is not None else None
                        ),
                        co_parent_birth_place=(
                            co_grandparent.birth_place if co_grandparent is not None else None
                        ),
                        co_parent_context_birth_year=co_ctx_year,
                        co_parent_context_birth_place=co_ctx_place,
                        # R089: the grandparent is named only by a
                        # father:/mother: row -- the parent-cell class.
                        parent_cell_only=True,
                        # M050/S04 T04: the labelled sex of the father:/
                        # mother: row, and the origin tag that keeps the
                        # register-only mother-cell rule off a sheet's own
                        # direct grandparent statement.
                        parent_sex=grandparent.sex,
                        parent_cell_origin="grandparent",
                        parent_explicit_parts=grandparent_parts,
                        child_explicit_parts=child_parts,
                        parent_identity_anchor=grandparent_anchor,
                        child_identity_anchor=child_anchor,
                    )
                )

            if _sc_husband is not None:
                for grandparent, co_grandparent in ((_sc_hf, _sc_hm), (_sc_hm, _sc_hf)):
                    _append_grandparent_fact(grandparent, co_grandparent, _sc_husband)
            if _sc_wife is not None:
                for grandparent, co_grandparent in ((_sc_wf, _sc_wm), (_sc_wm, _sc_wf)):
                    _append_grandparent_fact(grandparent, co_grandparent, _sc_wife)
            # Log unreconcilable grandparent pairs once per sheet (INV-03: persons
            # kept, parent edges withheld — mirroring the non-name-father-cell
            # precedent in registers.py).
            if subject_couple:
                for _ur_f, _ur_m in subject_couple.unreconcilable_pairs:
                    _log.info(
                        "unreconcilable-grandparent-pair: %s — father=%s mother=%s",
                        document_url,
                        _ur_f.full_name() if _ur_f else None,
                        _ur_m.full_name() if _ur_m else None,
                    )

            # MarriageFact for the subject's couple's husband/wife pair(s).
            # Include extra_husbands (ordinal-2+) so a two-husband+one-wife
            # sheet emits one MarriageFact per husband.
            _all_h_rows: list[_PersonRow] = (
                ([_sc_husband] if _sc_husband else [])
                + (subject_couple.extra_husbands if subject_couple else [])
            )
            for _h_row in _all_h_rows:
                _h_name = _h_row.full_name()
                if not _h_name:
                    continue
                # D074 record-context for the husband side: name-only husband
                # rows (the measured wrong-join shape) take the record's
                # stated birth data for their canonical name.
                _h_ctx_year, _h_ctx_place = (None, None)
                if _h_row.birth_year is None and _h_row.birth_place is None:
                    _h_ctx_year, _h_ctx_place = _record_context_for_mention(
                        context_blocks, block_index, _context_key(_h_row.given, _h_row.surname),
                    )
                for w_row in _sc_wives:
                    w_name = w_row.full_name()
                    if not w_name:
                        continue
                    m_year = w_row.marriage_year or _h_row.marriage_year
                    m_place = w_row.marriage_place or _h_row.marriage_place
                    if m_year or m_place:
                        # D074 record-context for the wife side (often the
                        # side that states only the marriage remark).
                        _w_ctx_year, _w_ctx_place = (None, None)
                        if w_row.birth_year is None and w_row.birth_place is None:
                            _w_ctx_year, _w_ctx_place = _record_context_for_mention(
                                context_blocks, block_index, _context_key(w_row.given, w_row.surname),
                            )
                        result.marriages.append(MarriageFact(
                            _h_name, w_name, m_year, m_place, document_url,
                            spouse_a_birth_year=_h_row.birth_year, spouse_a_birth_place=_h_row.birth_place,
                            spouse_b_birth_year=w_row.birth_year, spouse_b_birth_place=w_row.birth_place,
                            spouse_a_context_birth_year=_h_ctx_year, spouse_a_context_birth_place=_h_ctx_place,
                            spouse_b_context_birth_year=_w_ctx_year, spouse_b_context_birth_place=_w_ctx_place,
                            evidence_snippet=snippet,
                        ))

            if is_husband:
                # Emit the matched husband row as subject.
                subject_h = next(
                    h for h in sheet.husbands
                    if _matches_subject(h.given, h.surname, subject_given, subject_surname)
                )
                fact(subject_h, is_subject=True)
                # Other husbands: remarriage predecessors/successors on this sheet —
                # emit with identity_suffix to prevent merging same-named husbands from
                # different couples (e.g. two Johann Mueller rows with different birth years).
                for h_row in sheet.husbands:
                    if h_row is not subject_h:
                        fact(h_row, identity_suffix=_collision_suffix_for(h_row))
                # Emit only the subject's couple's wives as spouse candidates (INV-01).
                _emit_wives = subject_couple.wives if subject_couple else sheet.wives
                for w_row in _emit_wives:
                    if w_row.given:
                        fact(w_row)
                        add(
                            w_row.full_name(), "subject-is-spouse", "spouse", "family_sheet_spouse",
                            birth_year=w_row.birth_year, birth_place=w_row.birth_place,
                            birth_row=w_row,
                        )
                # Wives from other couples: emit as named persons only (no spouse edge).
                if subject_couple:
                    for w_row in sheet.wives:
                        if w_row not in _emit_wives and w_row.given:
                            fact(w_row)
                for child in _sc_children:
                    fact(child, family_surname, _collision_suffix_for(child))
                if _sc_hf:
                    fact(_sc_hf)
                if _sc_hm:
                    fact(_sc_hm)
                if subject_couple:
                    for ur_f, ur_m in subject_couple.unreconcilable_pairs:
                        if ur_f:
                            fact(ur_f)
                        if ur_m:
                            fact(ur_m)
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
                # Emit only the subject's couple's husband as spouse candidate (INV-01).
                _emit_husband = subject_couple.husband if subject_couple else None
                if _emit_husband and _emit_husband.given:
                    fact(_emit_husband)
                    add(
                        _emit_husband.full_name(), "subject-is-spouse", "spouse", "family_sheet_spouse",
                        birth_year=_emit_husband.birth_year, birth_place=_emit_husband.birth_place,
                        birth_row=_emit_husband,
                    )
                # Husbands from other couples: emit as named persons only (no spouse edge).
                if subject_couple:
                    for h_row in sheet.husbands:
                        if h_row is not _emit_husband and h_row.given:
                            fact(h_row)
                else:
                    for h_row in sheet.husbands:
                        if h_row.given:
                            fact(h_row)
                            add(
                                h_row.full_name(), "subject-is-spouse", "spouse", "family_sheet_spouse",
                                birth_year=h_row.birth_year, birth_place=h_row.birth_place,
                                birth_row=h_row,
                            )
                for child in _sc_children:
                    fact(child, family_surname, _collision_suffix_for(child))
                if _sc_wf:
                    fact(_sc_wf)
                if _sc_wm:
                    fact(_sc_wm)
                if subject_couple:
                    for ur_f, ur_m in subject_couple.unreconcilable_pairs:
                        if ur_f:
                            fact(ur_f)
                        if ur_m:
                            fact(ur_m)
                for gp in sheet.extra_grandparents:
                    fact(gp)

            elif is_child:
                subject_row = next(
                    c for c in _sc_children if normalize_name(c.given or "") == normalize_name(subject_given)
                )
                fact(subject_row, family_surname, _collision_suffix_for(subject_row), is_subject=True)
                if _sc_husband and _sc_husband.given:
                    fact(_sc_husband)
                for w_row in _sc_wives:
                    if w_row.given:
                        fact(w_row)
                for sibling in _sc_children:
                    if normalize_name(sibling.given or "") == normalize_name(subject_given):
                        continue
                    fact(sibling, family_surname, _collision_suffix_for(sibling))
                # M070/S04 (section 80): the subject's own row can state the
                # marriage as a name-only remark ("m. Lena (Helene)Unrath")
                # whose spelling differs from the spouse's own ``wife:``/
                # ``husband:`` row in another document. Emit it as a
                # RECONCILIATION-ONLY spouse candidate: when this document
                # also carries that spouse's own row, the remark takes that
                # row's spelling and stated birth data (the sheet's own
                # spouse row is the authority), and crawl reopens the
                # already-recorded spouse instead of minting a second node.
                # Without a recorded spouse the mention is dropped -- a bare
                # spelling never mints a person (INV-02: two real people are
                # never fused by a name that carries no data).
                if subject_row.marriage_remark_name:
                    _remark = _spouse_remark_spellings(subject_row.marriage_remark_name)
                    if _remark is not None:
                        (_primary_given, _primary_surname), _all_spellings = _remark
                        _sheet_spouse_row = _document_spouse_row_for(
                            _all_spellings, _default_variant_table(),
                        )
                        add(
                            f"{_primary_given} {_primary_surname}",
                            "subject-is-spouse", "spouse",
                            "family_sheet_spouse_remark",
                            birth_year=(
                                _sheet_spouse_row.birth_year
                                if _sheet_spouse_row is not None else None
                            ),
                            birth_place=(
                                _sheet_spouse_row.birth_place
                                if _sheet_spouse_row is not None else None
                            ),
                            birth_row=_sheet_spouse_row,
                            alternate_names=tuple(
                                f"{given} {surname}"
                                for given, surname in _all_spellings[1:]
                            ),
                            reconciliation_only=True,
                        )
                        _log.debug(
                            "[spouse-remark] action=emit source=%s "
                            "spellings=%d sheet_row=%s",
                            document_url,
                            len(_all_spellings),
                            "yes" if _sheet_spouse_row is not None else "no",
                        )
                for gp in sheet.extra_grandparents:
                    fact(gp)

            elif is_grandparent:
                # Mirrors the is_husband/is_wife branches: emit the matched
                # grandparent's own fact plus their spouse (the other
                # father:/mother: row on the same side) as a spouse candidate.
                # The grandparent row's own "m." remark IS parsed (M091): a
                # "father: Quellenfeld Georg ... m. 7 Jan 1910" row states the
                # grandparent couple's marriage date, so emit a MarriageFact
                # for the pair exactly like the husband/wife rows do.
                if subject_couple:
                    _gp_pairs = [
                        (subject_couple.husband_father, subject_couple.husband_mother),
                        (subject_couple.wife_father, subject_couple.wife_mother),
                    ]
                else:
                    _gp_pairs = [
                        (sheet.husband_father, sheet.husband_mother),
                        (sheet.wife_father, sheet.wife_mother),
                    ]
                for father_row, mother_row in _gp_pairs:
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
                                birth_row=spouse,
                            )
                            # MarriageFact for the grandparent couple: the row's
                            # own "m." remark (M091). Same shape as the
                            # husband/wife emission, keyed off the matched
                            # grandparent's own marriage remark.
                            m_year = matched.marriage_year or spouse.marriage_year
                            m_place = matched.marriage_place or spouse.marriage_place
                            if m_year or m_place:
                                result.marriages.append(MarriageFact(
                                    matched.full_name(), spouse.full_name(),
                                    m_year, m_place, document_url,
                                    spouse_a_birth_year=matched.birth_year,
                                    spouse_a_birth_place=matched.birth_place,
                                    spouse_b_birth_year=spouse.birth_year,
                                    spouse_b_birth_place=spouse.birth_place,
                                    evidence_snippet=snippet,
                                ))
                        # The subject couple's husband's, wife's, and children's own
                        # birth/death facts aren't reachable any other way when this
                        # sheet is only relevant via its grandparent row.
                        if _sc_husband and _sc_husband.given:
                            fact(_sc_husband)
                        for w_row in _sc_wives:
                            if w_row.given:
                                fact(w_row)
                        for child in _sc_children:
                            fact(child, family_surname, _collision_suffix_for(child))
                        for gp in sheet.extra_grandparents:
                            fact(gp)
                        break

    return result


_LIST_SPLIT_RE = re.compile(r"\s*(?:,|;|\band\b|\bund\b|&)\s*")

# D053: the prose narrative spouse patterns. On a columnar vital-register
# document (registers.is_columnar_register, the survey's un-parsed families
# plus the parsed REG-FM class) these patterns' windows are table rows, and
# a "wife of" captured from a row's remarks column names a relation to
# whichever same-named person matched the window's name column -- the
# measured Class-4 defect (a male-male spouse edge minted between a minted
# father-name identity and an export person). Spouse edges are the scope
# because they are the measured defect class AND the only relation type
# with no date-based sanity backstop (parent-child and sibling prose
# matches keep their existing gap checks). The structured label patterns
# (label_spouse, de_label_*) are deliberately not prose and are not gated.
_PROSE_SPOUSE_PATTERNS = frozenset({
    "en_wife_of", "en_husband_of", "en_married", "de_ehefrau", "de_ehemann",
})

#: How far back a prose couple phrase may look for the subject's own name
#: before the phrase (the naming window). Two to three sentences of a typed
#: family book; beyond that the phrase's grammatical subject is unprovable.
_PROSE_SPOUSE_ANCHOR_CHARS = 240

#: Trailing connector words stripped before reading the phrase's pre-verb
#: slot ("Fred married Eva" vs "; and (he) married Eva" vs "who married").
#: Pronouns stay in the set so "He married" strips to an empty slot, which
#: the anchor rule below reads as a pronoun-led phrase.
_PREVERB_CONNECTORS = frozenset({
    "and", "or", "he", "she", "er", "sie", "diese", "then", "later",
    "who", "der", "die", "das", "welcher", "welche",
})

_PROVERB_TAIL_CHARS = 40

#: A sentence boundary: sentence-ending punctuation, whitespace (newline
#: included), and the next character starting a quotation, bracket, or
#: capital. "b. 16 Dec" leaves the boundary unset because the next
#: character is a digit.
_SENTENCE_BOUNDARY_RE = re.compile(r"[.!?…][ \t\n]+(?=[\"'A-ZÄÖÜ(])")


def _preverb_tokens(raw_tail: str) -> tuple[str, ...]:
    """The words before a phrase with trailing connectors stripped, in the
    text's own casing for the capitalization check."""
    tokens = re.findall(r"[A-Za-zÄÖÜäöü'-]+", raw_tail.rstrip())
    while tokens and re.sub(r"'", "", tokens[-1]).lower() in _PREVERB_CONNECTORS:
        tokens.pop()
    return tokens


def _prose_spouse_anchored(
    window: str, phrase_start: int, subject_given: str, subject_surname: str,
) -> bool:
    """Whether a prose couple phrase may pair the subject with its matched
    name -- the EXTR-02 follow-up guard, three rules:

    1. The phrase's pre-verb slot naming someone else is dispositive:
       "Fred married Eva ..." states Fred's couple, whatever the paragraph
       mentions elsewhere. Only on a plain-sentence slot; a remarks COLUMN
       whose slot is table residue (dates, register numbers, column gaps)
       has no grammatical slot and falls to the anchor rules.
    2. The subject named anywhere in the phrase's own sentence (never
       crossing a sentence boundary): the anchor.
    3. A pronoun-led phrase ("He married ...", the slot strips to nothing)
       whose IMMEDIATELY PRECEDING sentence names the subject: the running
       subject of a short narrative is exactly what the pronoun refers to.

    Anything else withholds: prose whose subject the sentence never states
    is unprovable (D053's honest-absence discipline).
    """
    zone = window[max(0, phrase_start - _PROSE_SPOUSE_ANCHOR_CHARS):phrase_start]
    if not zone:
        return False
    tail = window[max(0, phrase_start - _PROVERB_TAIL_CHARS):phrase_start]
    # rule 1 -- only on a plain-sentence slot
    if not re.search(r"\d|\s{2,}|/", tail):
        preverb = _preverb_tokens(tail)
        if preverb and re.match(r"^[A-ZÄÖÜ]", preverb[-1]):
            folded = ul_zone_text(preverb[-1]).strip("'")
            if all(ul_zone_text(t) != folded
                   for t in (subject_given, subject_surname) if t):
                return False
    boundaries = list(_SENTENCE_BOUNDARY_RE.finditer(zone))
    same_sentence_zone = zone[boundaries[-1].end():] if boundaries else zone
    subject_keys = [
        ul_zone_text(t).strip("'") for t in (subject_given, subject_surname)
        if t
    ]
    folded_zone = ul_zone_text(same_sentence_zone)
    for key in subject_keys:
        if re.search(
            r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", folded_zone
        ):
            return True
    # rule 3 -- pronoun-led phrase: the slot strips clean, so the phrase's
    # sentence names nobody; the immediately preceding sentence carries the
    # referent.
    if not boundaries:
        return False
    stripped = _preverb_tokens(same_sentence_zone)
    if stripped:
        return False
    prev_zone = zone[boundaries[-2].end():boundaries[-1].start()] \
        if len(boundaries) >= 2 else zone[:boundaries[-1].start()]
    folded_prev = ul_zone_text(prev_zone)
    for key in subject_keys:
        if re.search(
            r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", folded_prev
        ):
            return True
    return False


def ul_zone_text(zone: str) -> str:
    """The anchor zone lowercased with umlauts folded, the same folding
    normalize_name applies for German spellings."""
    return (zone.lower()
            .replace("ä", "a").replace("ö", "o").replace("ü", "u")
            .replace("ß", "ss"))

_MAX_NAME_WORDS = 5
_MAX_NAME_LEN = 60
#: The placeholder vocabulary, owned by ``normalization`` so the register
#: parser refuses the identical set (see ``is_placeholder_name_cell``). Kept
#: under this name because the module's comments and tests refer to it.
_NOT_A_NAME = PLACEHOLDER_NAME_TOKENS
# A BLANK name cell: the transcriber left a run of fill characters where a
# name belonged. A Koblenz family sheet writes the unknown part of a name
# exactly this way -- ``mother:    ___             Elisabeth`` -- with the
# usable given name in the next column and the surname slot blanked out.
# The run is a blank, never a name: read as a surname it normalizes to the
# empty string (so the name is non-matchable) while still counting as a
# *stated* surname everywhere a whole cell is compared, which is how the
# placeholder became an exported ``Elisabeth /___/`` and how several rows
# that state no name at all each minted their own node (docs/open_tasks.md
# section 86 item 2 -- the patriarch's father exported as the mother's
# placeholder because the placeholder's own node took the parent slot).
# Two or more fill characters, so a lone hyphen inside text is unaffected:
# a cell is compared whole, so this never inspects part of a name.
_BLANK_NAME_CELL_RE = re.compile(r"^(?:_{2,}|[-\u2013\u2014]{2,})$")


def _is_placeholder(cell: str) -> bool:
    """True when a name cell holds no name: a ``_NOT_A_NAME`` placeholder
    (checked case-insensitively after stripping) or a blank fill run such as
    ``___`` / ``____`` (D-14: a cell shape, never a guess about the name).

    Delegates to ``normalization.is_placeholder_name_cell`` so the register
    parser applies the identical rule to its parent columns."""
    return is_placeholder_name_cell(cell)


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
    if _is_placeholder(raw):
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


def _looks_like_fixed_width_row(raw: str) -> bool:
    """The label capture is a whole fixed-width table row, not a name list.

    ``_looks_like_name`` already rejects a table row on its own: two or more
    consecutive spaces, or a digit, are the column tells. A list-shaped
    label must not be comma-split BEFORE that guard runs. A Koblenz
    family-sheet ``children:`` row puts a comma between a child's marriage
    note and a place ("m. Karl Dornfeld, 1910 to Halliday, South Dakota");
    splitting first handed the standalone fragment "South Dakota" to the
    name guard, which cannot tell a capitalised, digit-free place from a
    person -- the reported fabricated person in the GEDCOM.
    """
    return "  " in raw or any(ch.isdigit() for ch in raw)


def split_full_name(raw: str) -> tuple[str, str]:
    """Heuristically split 'Given [Middle] Surname' or 'Surname, Given'
    into (given, surname). Assumes Western given-then-surname ordering
    when no comma is present; wrong for patronymics/compound surnames,
    which is a documented limitation, not a bug. A None or blank raw
    (a family-sheet row can carry an absent spouse cell) is unsplittable
    and yields ("", ""), the marker callers already skip on.

    Delegates to :func:`models.split_person_name` so the extractor and the
    graph mint a name from the same split (M005/T001).
    """
    return split_person_name(raw)


@dataclass
class ExtractionResult:
    relatives: list[RelationCandidate] = field(default_factory=list)
    self_surname_aliases: list[str] = field(default_factory=list)
    person_facts: list[PersonFact] = field(default_factory=list)
    marriages: list[MarriageFact] = field(default_factory=list)
    parent_child_facts: list[ParentChildFact] = field(default_factory=list)
    sibling_facts: list[SiblingFact] = field(default_factory=list)
    # M085/S01 FR-02: surname-less family-sheet children as their own
    # (given, derived family surname) terminal search subjects. Filled
    # from the family-sheet seam only; a name-mentions-only snippet
    # clears it (a snippet cannot reliably derive a surname).
    child_terminal_subjects: list[tuple[str, str]] = field(default_factory=list)


@lru_cache(maxsize=1024)
def _scan_blocks(
    document_text: str,
    document_url: str = "",
    cache_dir: Path | str | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """One shared per-document scan pass behind ``_context_windows``: four
    index-aligned tuples -- ``(paragraphs_raw, paragraphs_normalized,
    lines_stripped, lines_normalized)`` -- holding the document's
    paragraph and non-empty-line blocks and each block's
    ``normalize_name`` form. The blocks and their normalized forms are
    entirely subject-independent (INV-01 gates only which of them the
    subject's mention matches -- the substring membership test in
    ``_context_windows`` -- never the scan itself), so the per-subject
    re-scan that used to run there (one ``split_paragraphs`` plus one
    whole-document ``splitlines`` of a multi-megabyte string, and a
    ``normalize_name`` call per block per subject -- the M011 vision's
    named 293k-``mentions_subject`` hotspot) reads THIS structure
    instead: one scan per document, served to every subject.

    ``paragraphs_raw`` is ``parsing.split_paragraphs``'s output (each
    paragraph already stripped by that function); ``lines_stripped`` is
    the exact expression ``_context_windows`` built per subject before
    this memo existed, ``[line.strip() for line in
    document_text.splitlines() if line.strip()]``, frozen as a tuple;
    each normalized entry is ``normalize_name`` of the aligned raw entry
    -- index alignment is the whole contract. The membership predicate
    reads the normalized entries; every window is assembled from the raw
    entries, so the produced strings stay byte-identical to the
    per-subject shape (normalized text is never emitted).

    Keyed on the document text itself, never the document URL (D-01):
    the same URL can carry a snippet at one point in a crawl and the
    full document at another (``crawl.py:123``, whenever the per-person
    ``max_docs_per_person`` cap stopped the fetch), so a URL key would
    risk serving a snippet's scan blocks to a later subject holding the
    full text, or the reverse -- wrong windows, not a cache miss.

    The large keys are cheap for the same reason the sibling parse memos
    cite (D-02): ``crawl.document_texts`` hands back the identical
    string object on every re-read, so Python's per-object cached
    ``str`` hash means a multi-megabyte key is hashed once, not once per
    subject.

    Bounded at ``maxsize=1024`` (D-06): the identical rationale and bound
    as the sibling parse memos -- the measured 465-document cached
    corpus saturated them at ``currsize=465`` with zero eviction, so
    1024 is roughly double that with headroom. The subject-independence
    is the same D-05 argument ``_segment_family_group_sheets`` states:
    only the candidate-emission step that consumes the structure depends
    on the subject.

    Cross-run persistence (M090/S03): when ``cache_dir`` (the response-cache
    root) is given, the four tuples are read from
    ``<cache_dir>/extraction_cache/<identity>__scan_blocks.json`` -- keyed on
    ``(document_url, EXTRACTION_CACHE_VERSION, sha256(document_text))`` --
    and, on a miss, written there once the scan is recomputed. ``cache_dir``
    defaults to None, and None means no disk entry is read or written (the
    ``--no-cache`` path stays byte-identical to the pre-persistence memo).
    The extra arguments are part of this memo's key, so repeat subjects in
    one process still hit the in-process memo; the disk counters measure
    cross-run activity only.

    Memory reasoning for the retained tuples: the normalized entries are
    references to strings already resident in ``normalize_name``'s own
    memo (that memo's value for the raw entry's key is exactly this
    string, so the builder's tuple holds a second reference to it, not a
    second copy -- the normalization text lives once, in the normalize
    memo, and gets evicted only when this tuple lets it go too). The raw
    entries are exactly the strings the pre-memo per-subject path built
    and dropped after every subject: N per-subject transient copies
    become one per-document retained copy, bounded by this memo's own
    maxsize exactly like the parse memos. The tuples are immutable and
    nothing shared is mutable; no freeze equivalent is needed beyond the
    strings' own immutability. Tests that change parsing between runs
    must clear this memo like the other parse memos (tests/conftest.py's
    autouse fixture, D-07; MEM134).
    """
    identity_key = ""
    sha = ""
    if cache_dir is not None:
        sha = _content_sha256(document_text)
        identity_key = _extraction_cache_identity_key(document_url, sha)
        cached = _read_extraction_entry(
            cache_dir,
            identity_key,
            "scan_blocks",
            expected_url=document_url,
            expected_sha=sha,
            deserialize=_scan_blocks_from_dict,
        )
        if cached is not None:
            return cast(
                "tuple[tuple[str, ...], tuple[str, ...], "
                "tuple[str, ...], tuple[str, ...]]",
                cached,
            )
    paragraphs = tuple(split_paragraphs(document_text))
    lines = tuple(line.strip() for line in document_text.splitlines() if line.strip())
    blocks = (
        paragraphs,
        tuple(normalize_name(p) for p in paragraphs),
        lines,
        tuple(normalize_name(line) for line in lines),
    )
    if cache_dir is not None:
        _write_extraction_entry(
            cache_dir,
            identity_key,
            "scan_blocks",
            _scan_blocks_to_dict(blocks),
            document_url=document_url,
            source_sha256=sha,
        )
    return blocks


# ---------------------------------------------------------------------------
# Persistent extraction cache (M090/S03)
# ---------------------------------------------------------------------------
#
# The two subject-independent extraction artifacts -- the per-document scan
# blocks (``_scan_blocks``) and the parsed family-group sheets
# (``_parsed_family_sheets``) -- are per-process ``@lru_cache`` memos, so a
# fresh process recomputes them from the cached response text on every run.
# This section persists them across runs beside ``non_bessarabian``'s
# ``parsed_documents`` cache, keyed on
# ``(document_url, EXTRACTION_CACHE_VERSION, sha256(document_text))``.
#
# Everything here was built additive and unwired in T01; T02 wires the
# read/write side into the two memo functions. The serialization surface
# stays isolated so it can be unit-tested without a consumer.

#: Subdirectory of the response-cache root holding extraction artifacts. It
#: is a sibling of ``non_bessarabian.PARSED_CACHE_DIRNAME``
#: (``parsed_documents``), never a replacement for it: this cache only ever
#: reads and writes ``<cache_dir>/extraction_cache/<identity>__<artifact>.json``.
EXTRACTION_CACHE_DIRNAME = "extraction_cache"

#: On-disk entry schema. A different value is a corrupt/foreign entry, not a
#: migration: the cache is a pure optimisation and is rebuilt from source.
#: Bumped to 2 when the family-sheets payload became identity-preserving (a
#: shared row pool) during M090/S03/T02; an old entry is a corrupt miss that
#: the recompute heals in place.
EXTRACTION_CACHE_SCHEMA = 2

#: Semantic invalidation key for the persisted artifacts. Bump it whenever
#: family-sheet parsing, scan-block normalization, or the serialization
#: semantics below change what the artifacts contain -- a bump makes every
#: prior entry a miss by construction, with no invalidation pass needed.
#: Deliberately NOT ``non_bessarabian.PARSER_VERSION``: that scopes
#: document-FORMAT classification (a different concern), and importing it
#: here would create an import cycle (``non_bessarabian`` imports this
#: module).
EXTRACTION_CACHE_VERSION = "1"

#: Process-lifetime counters for the DISK layer only. The in-process
#: ``@lru_cache`` layer is a separate concern, measured by the existing
#: collapse-factor probes, so these never double-count it.
_EXTRACTION_CACHE_STATS = {"hit": 0, "miss": 0, "corrupt": 0}


def extraction_cache_stats() -> dict[str, int]:
    """A copy of the disk-layer counters, for tests and diagnostics."""
    return dict(_EXTRACTION_CACHE_STATS)


def reset_extraction_cache_stats() -> None:
    """Zero the disk-layer counters (they are process-lifetime)."""
    for name in _EXTRACTION_CACHE_STATS:
        _EXTRACTION_CACHE_STATS[name] = 0


def _content_sha256(text: str | None) -> str:
    """The sha256 of the document's utf-8 bytes, as the cache key sees them."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _extraction_cache_identity_key(document_url: str, source_sha256: str) -> str:
    """The on-disk filename stem: sha256 of the canonical identity tuple.

    Any of the three identity components changing yields a different key, so
    a version bump, an edited document or a different URL is simply not found
    -- invalidation needs no bookkeeping.
    """
    payload = json.dumps(
        {
            "document_url": document_url or "",
            "extraction_cache_version": EXTRACTION_CACHE_VERSION,
            "source_sha256": source_sha256,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _extraction_cache_entry_path(
    base: Path | str, identity_key: str, artifact_name: str
) -> Path:
    """One artifact's on-disk path under ``base`` (the response-cache root)."""
    return (
        Path(base)
        / EXTRACTION_CACHE_DIRNAME
        / f"{identity_key}__{artifact_name}.json"
    )


def _extraction_memo_extra_args(
    document_url: str, cache_dir: Path | str | None
) -> tuple:
    """The extra key arguments the two artifact memos take, normalised.

    Without a ``cache_dir`` no disk entry is read or written, so the URL
    cannot affect the artifact and is not part of the memo key: the key
    shape stays the pre-persistence ``(document_text,)`` one, exactly what
    D-01's text-not-URL guarantee already demanded. With a cache dir the URL
    is part of the on-disk identity, so it must join the memo key too.
    """
    if cache_dir is None:
        return ()
    return (document_url, cache_dir)


# -- strict serializers -----------------------------------------------------
#
# The same rejection discipline as ``non_bessarabian._record_from_dict``:
# unknown keys, wrong types and malformed containers all raise ``ValueError``
# rather than being silently dropped or coerced. A cache entry this layer
# refuses is a miss, never a half-record in the export.

_DEATH_CONTEXT_FIELDS = ("war", "kind", "year")

#: The ``_PersonRow`` fields whose value is ``str | None``. The set is
#: explicit rather than derived from ``dataclasses.fields`` so a newly added
#: field cannot slip through unserialized: the serialization tests assert
#: this table covers the dataclass exactly.
_PERSON_ROW_STR_FIELDS = (
    "given",
    "surname",
    "birth_year",
    "birth_place",
    "death_year",
    "death_place",
    "sex",
    "marriage_year",
    "marriage_place",
    "death_context_remark",
    "raw",
    "spouse_remark_name",
    "spouse_death_year",
    "spouse_death_place",
    "marriage_remark_name",
    "emigration_destination",
    "emigration_year",
)

#: The ``_PersonRow`` fields whose value is a plain ``bool``.
_PERSON_ROW_BOOL_FIELDS = (
    "emigration_suppressed_birth_place",
    "name_cell_blanked",
)

#: The ``_PersonRow`` fields whose value is ``DeathContext | None``. Like
#: the str/bool tables, explicit so a newly added DeathContext-typed field
#: cannot slip through unserialized.
_PERSON_ROW_DEATH_CONTEXT_FIELDS = ("death_context", "spouse_death_context")

_PERSON_ROW_FIELDS = (
    _PERSON_ROW_STR_FIELDS + _PERSON_ROW_DEATH_CONTEXT_FIELDS + _PERSON_ROW_BOOL_FIELDS
)

_COUPLE_FIELDS = (
    "husband",
    "extra_husbands",
    "wives",
    "children",
    "husband_father",
    "husband_mother",
    "wife_father",
    "wife_mother",
    "unreconcilable_pairs",
)

_FAMILY_SHEET_FIELDS = (
    "husbands",
    "wives",
    "children",
    "husband_father",
    "husband_mother",
    "wife_father",
    "wife_mother",
    "extra_grandparents",
    "couples",
)

_SCAN_BLOCK_FIELDS = (
    "paragraphs_raw",
    "paragraphs_normalized",
    "lines_stripped",
    "lines_normalized",
)


def _require_cache_object(data: object, *, what: str) -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"{what} is not an object")
    return data


def _reject_unknown_cache_fields(
    data: dict, allowed: tuple[str, ...], *, what: str
) -> None:
    """Reject keys the writer did not produce (a rename would drop data)."""
    unknown = set(data) - set(allowed)
    if unknown:
        raise ValueError(f"{what} has unknown fields: {sorted(unknown)}")


def _optional_cache_str(value: object, *, what: str) -> str | None:
    if value is not None and not isinstance(value, str):
        raise ValueError(f"{what} is not a string")
    return value


def _required_cache_bool(value: object, *, what: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{what} is not a boolean")
    return value


def _death_context_to_dict(context: DeathContext) -> dict:
    return {
        "war": context.war,
        "kind": context.kind,
        "year": context.year,
    }


def _death_context_from_dict(data: object) -> DeathContext:
    payload = _require_cache_object(data, what="death_context")
    _reject_unknown_cache_fields(
        payload, _DEATH_CONTEXT_FIELDS, what="death_context"
    )
    war = payload.get("war")
    if not isinstance(war, str):
        raise ValueError("death_context war is not a string")
    kind = payload.get("kind")
    if not isinstance(kind, str):
        raise ValueError("death_context kind is not a string")
    year = _optional_cache_str(payload.get("year"), what="death_context year")
    return DeathContext(war=war, kind=kind, year=year)


def _person_row_to_dict(row: _PersonRow) -> dict:
    payload: dict[str, object] = {
        name: getattr(row, name) for name in _PERSON_ROW_STR_FIELDS
    }
    for name in _PERSON_ROW_DEATH_CONTEXT_FIELDS:
        context = getattr(row, name)
        payload[name] = (
            None if context is None else _death_context_to_dict(context)
        )
    for name in _PERSON_ROW_BOOL_FIELDS:
        payload[name] = getattr(row, name)
    return payload


def _person_row_from_dict(data: object) -> _PersonRow:
    payload = _require_cache_object(data, what="person row")
    _reject_unknown_cache_fields(payload, _PERSON_ROW_FIELDS, what="person row")
    values: dict[str, object] = {
        name: _optional_cache_str(payload.get(name), what=f"person row {name}")
        for name in _PERSON_ROW_STR_FIELDS
    }
    for name in _PERSON_ROW_DEATH_CONTEXT_FIELDS:
        raw_context = payload.get(name)
        values[name] = (
            None if raw_context is None else _death_context_from_dict(raw_context)
        )
    for name in _PERSON_ROW_BOOL_FIELDS:
        values[name] = _required_cache_bool(
            payload.get(name, False), what=f"person row {name}"
        )
    return _PersonRow(**values)


def _optional_person_row_to_dict(row: _PersonRow | None) -> dict | None:
    return None if row is None else _person_row_to_dict(row)


def _optional_person_row_from_dict(data: object) -> _PersonRow | None:
    return None if data is None else _person_row_from_dict(data)


def _person_row_list_to_dict(rows: list[_PersonRow]) -> list[dict]:
    return [_person_row_to_dict(row) for row in rows]


def _person_row_list_from_dict(data: object, *, what: str) -> list[_PersonRow]:
    if not isinstance(data, list):
        raise ValueError(f"{what} is not a list")
    return [_person_row_from_dict(row) for row in data]


def _couple_to_dict(couple: _Couple) -> dict:
    """The couple's fields with every row written inline.

    This is the per-dataclass serialization contract (field coverage is
    pinned by ``tests/test_extraction_cache_serialization.py``). The
    artifact written by ``_parsed_family_sheets`` uses the
    identity-preserving ``_family_sheet_graph_to_dict`` instead, because an
    inline couple duplicates rows the sheet-level lists also carry.
    """
    return {
        "husband": _optional_person_row_to_dict(couple.husband),
        "extra_husbands": _person_row_list_to_dict(couple.extra_husbands),
        "wives": _person_row_list_to_dict(couple.wives),
        "children": _person_row_list_to_dict(couple.children),
        "husband_father": _optional_person_row_to_dict(couple.husband_father),
        "husband_mother": _optional_person_row_to_dict(couple.husband_mother),
        "wife_father": _optional_person_row_to_dict(couple.wife_father),
        "wife_mother": _optional_person_row_to_dict(couple.wife_mother),
        "unreconcilable_pairs": [
            [_optional_person_row_to_dict(father), _optional_person_row_to_dict(mother)]
            for father, mother in couple.unreconcilable_pairs
        ],
    }


def _couple_from_dict(data: object) -> _Couple:
    payload = _require_cache_object(data, what="couple")
    _reject_unknown_cache_fields(payload, _COUPLE_FIELDS, what="couple")
    pairs_payload = payload.get("unreconcilable_pairs")
    if not isinstance(pairs_payload, list):
        raise ValueError("couple unreconcilable_pairs is not a list")
    pairs: list[tuple[_PersonRow | None, _PersonRow | None]] = []
    for entry in pairs_payload:
        if not isinstance(entry, list):
            raise ValueError("couple unreconcilable_pairs entry is not a list")
        if len(entry) != 2:
            raise ValueError(
                "couple unreconcilable_pairs entry is not a [father, mother] pair"
            )
        pairs.append(
            (
                _optional_person_row_from_dict(entry[0]),
                _optional_person_row_from_dict(entry[1]),
            )
        )
    return _Couple(
        husband=_optional_person_row_from_dict(payload.get("husband")),
        extra_husbands=_person_row_list_from_dict(
            payload.get("extra_husbands"), what="couple extra_husbands"
        ),
        wives=_person_row_list_from_dict(
            payload.get("wives"), what="couple wives"
        ),
        children=_person_row_list_from_dict(
            payload.get("children"), what="couple children"
        ),
        husband_father=_optional_person_row_from_dict(
            payload.get("husband_father")
        ),
        husband_mother=_optional_person_row_from_dict(
            payload.get("husband_mother")
        ),
        wife_father=_optional_person_row_from_dict(payload.get("wife_father")),
        wife_mother=_optional_person_row_from_dict(payload.get("wife_mother")),
        unreconcilable_pairs=pairs,
    )


def _family_sheet_to_dict(sheet: _FamilySheet) -> dict:
    return {
        "husbands": _person_row_list_to_dict(sheet.husbands),
        "wives": _person_row_list_to_dict(sheet.wives),
        "children": _person_row_list_to_dict(sheet.children),
        "husband_father": _optional_person_row_to_dict(sheet.husband_father),
        "husband_mother": _optional_person_row_to_dict(sheet.husband_mother),
        "wife_father": _optional_person_row_to_dict(sheet.wife_father),
        "wife_mother": _optional_person_row_to_dict(sheet.wife_mother),
        "extra_grandparents": _person_row_list_to_dict(sheet.extra_grandparents),
        "couples": [_couple_to_dict(couple) for couple in sheet.couples],
    }


def _family_sheet_from_dict(data: object) -> _FamilySheet:
    payload = _require_cache_object(data, what="family sheet")
    _reject_unknown_cache_fields(
        payload, _FAMILY_SHEET_FIELDS, what="family sheet"
    )
    couples_payload = payload.get("couples")
    if not isinstance(couples_payload, list):
        raise ValueError("family sheet couples is not a list")
    return _FamilySheet(
        husbands=_person_row_list_from_dict(
            payload.get("husbands"), what="family sheet husbands"
        ),
        wives=_person_row_list_from_dict(
            payload.get("wives"), what="family sheet wives"
        ),
        children=_person_row_list_from_dict(
            payload.get("children"), what="family sheet children"
        ),
        husband_father=_optional_person_row_from_dict(
            payload.get("husband_father")
        ),
        husband_mother=_optional_person_row_from_dict(
            payload.get("husband_mother")
        ),
        wife_father=_optional_person_row_from_dict(payload.get("wife_father")),
        wife_mother=_optional_person_row_from_dict(payload.get("wife_mother")),
        extra_grandparents=_person_row_list_from_dict(
            payload.get("extra_grandparents"),
            what="family sheet extra_grandparents",
        ),
        couples=[_couple_from_dict(couple) for couple in couples_payload],
    )


#: Keys of the identity-preserving family-sheet payload used by the
#: artifact-level ``_parsed_family_sheets`` serializer: the sheet's own
#: fields plus the shared row pool every field references by index.
_SHEET_GRAPH_FIELDS = ("rows", *_FAMILY_SHEET_FIELDS)


def _family_sheet_graph_to_dict(sheet: _FamilySheet) -> dict:
    """The sheet as an identity-preserving payload: one shared row pool.

    The dataclass-level ``_family_sheet_to_dict`` writes every row inline,
    so ``sheet.husbands[0]`` and ``couple.husband`` come back from disk as
    two equal but DISTINCT objects. That is wrong for this artifact: the
    parser's output graph deliberately shares row objects (one ``_PersonRow``
    per source row, referenced from both ``sheet.children`` and
    ``couple.children``), and the emission path relies on it -- the
    ``id()``-keyed dedupe sets in ``_record_context_birth_data`` and
    ``_family_sheet_candidates``, and the parent-child anchor's row
    identity. Rebuilding the graph with duplicated rows silently changed
    which parent-child edges the crawl emits (measured: a partially-named
    parent stopped linking both placeholder children).

    Instead, each distinct row object is written ONCE into ``rows`` and
    every field holds indices into that pool, so deserialization restores
    the same sharing. The row payloads themselves reuse the strict
    ``_person_row_to_dict``.
    """
    rows: list[dict] = []
    indices: dict[int, int] = {}

    def _ref(row: _PersonRow | None) -> int | None:
        if row is None:
            return None
        key = id(row)
        index = indices.get(key)
        if index is None:
            index = len(rows)
            indices[key] = index
            rows.append(_person_row_to_dict(row))
        return index

    def _refs(values: list[_PersonRow]) -> list[int]:
        return [_ref(value) for value in values]  # type: ignore[misc]

    couples = [
        {
            "husband": _ref(couple.husband),
            "extra_husbands": _refs(couple.extra_husbands),
            "wives": _refs(couple.wives),
            "children": _refs(couple.children),
            "husband_father": _ref(couple.husband_father),
            "husband_mother": _ref(couple.husband_mother),
            "wife_father": _ref(couple.wife_father),
            "wife_mother": _ref(couple.wife_mother),
            "unreconcilable_pairs": [
                [_ref(father), _ref(mother)]
                for father, mother in couple.unreconcilable_pairs
            ],
        }
        for couple in sheet.couples
    ]
    payload: dict[str, object] = {
        "husbands": _refs(sheet.husbands),
        "wives": _refs(sheet.wives),
        "children": _refs(sheet.children),
        "husband_father": _ref(sheet.husband_father),
        "husband_mother": _ref(sheet.husband_mother),
        "wife_father": _ref(sheet.wife_father),
        "wife_mother": _ref(sheet.wife_mother),
        "extra_grandparents": _refs(sheet.extra_grandparents),
        "couples": couples,
    }
    payload["rows"] = rows
    return payload


def _family_sheet_graph_from_dict(data: object) -> _FamilySheet:
    """Rebuild a sheet from ``_family_sheet_graph_to_dict``'s payload,
    sharing one object per row index (the same strictness as the inline
    serializers: unknown keys, wrong types and out-of-range indices all
    raise ``ValueError``)."""
    payload = _require_cache_object(data, what="family sheet")
    _reject_unknown_cache_fields(payload, _SHEET_GRAPH_FIELDS, what="family sheet")
    rows_payload = payload.get("rows")
    if not isinstance(rows_payload, list):
        raise ValueError("family sheet rows is not a list")
    rows = [_person_row_from_dict(row) for row in rows_payload]

    def _index(value: object, *, what: str) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{what} is not a row index")
        if not 0 <= value < len(rows):
            raise ValueError(f"{what} row index out of range")
        return value

    def _optional_row(value: object, *, what: str) -> _PersonRow | None:
        if value is None:
            return None
        return rows[_index(value, what=what)]

    def _row_list(value: object, *, what: str) -> list[_PersonRow]:
        if not isinstance(value, list):
            raise ValueError(f"{what} is not a list")
        result: list[_PersonRow] = []
        for entry in value:
            if entry is None:
                raise ValueError(f"{what} contains a null row")
            result.append(rows[_index(entry, what=what)])
        return result

    couples_payload = payload.get("couples")
    if not isinstance(couples_payload, list):
        raise ValueError("family sheet couples is not a list")
    couples: list[_Couple] = []
    for couple_payload in couples_payload:
        couple_payload = _require_cache_object(couple_payload, what="couple")
        _reject_unknown_cache_fields(couple_payload, _COUPLE_FIELDS, what="couple")
        pairs_payload = couple_payload.get("unreconcilable_pairs")
        if not isinstance(pairs_payload, list):
            raise ValueError("couple unreconcilable_pairs is not a list")
        pairs: list[tuple[_PersonRow | None, _PersonRow | None]] = []
        for entry in pairs_payload:
            if not isinstance(entry, list):
                raise ValueError("couple unreconcilable_pairs entry is not a list")
            if len(entry) != 2:
                raise ValueError(
                    "couple unreconcilable_pairs entry is not a [father, mother] pair"
                )
            pairs.append(
                (
                    _optional_row(entry[0], what="couple unreconcilable pair father"),
                    _optional_row(entry[1], what="couple unreconcilable pair mother"),
                )
            )
        couples.append(
            _Couple(
                husband=_optional_row(couple_payload.get("husband"), what="couple husband"),
                extra_husbands=_row_list(
                    couple_payload.get("extra_husbands"), what="couple extra_husbands"
                ),
                wives=_row_list(couple_payload.get("wives"), what="couple wives"),
                children=_row_list(
                    couple_payload.get("children"), what="couple children"
                ),
                husband_father=_optional_row(
                    couple_payload.get("husband_father"), what="couple husband_father"
                ),
                husband_mother=_optional_row(
                    couple_payload.get("husband_mother"), what="couple husband_mother"
                ),
                wife_father=_optional_row(
                    couple_payload.get("wife_father"), what="couple wife_father"
                ),
                wife_mother=_optional_row(
                    couple_payload.get("wife_mother"), what="couple wife_mother"
                ),
                unreconcilable_pairs=pairs,
            )
        )
    return _FamilySheet(
        husbands=_row_list(payload.get("husbands"), what="family sheet husbands"),
        wives=_row_list(payload.get("wives"), what="family sheet wives"),
        children=_row_list(payload.get("children"), what="family sheet children"),
        husband_father=_optional_row(
            payload.get("husband_father"), what="family sheet husband_father"
        ),
        husband_mother=_optional_row(
            payload.get("husband_mother"), what="family sheet husband_mother"
        ),
        wife_father=_optional_row(
            payload.get("wife_father"), what="family sheet wife_father"
        ),
        wife_mother=_optional_row(
            payload.get("wife_mother"), what="family sheet wife_mother"
        ),
        extra_grandparents=_row_list(
            payload.get("extra_grandparents"), what="family sheet extra_grandparents"
        ),
        couples=couples,
    )


def _scan_blocks_to_dict(
    blocks: tuple[
        tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]
    ],
) -> dict:
    """The four index-aligned scan-block tuples as JSON-ready lists."""
    return {
        name: list(values) for name, values in zip(_SCAN_BLOCK_FIELDS, blocks)
    }


def _scan_blocks_from_dict(
    data: object,
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    payload = _require_cache_object(data, what="scan_blocks")
    _reject_unknown_cache_fields(payload, _SCAN_BLOCK_FIELDS, what="scan_blocks")
    blocks: list[tuple[str, ...]] = []
    for name in _SCAN_BLOCK_FIELDS:
        values = payload.get(name)
        if not isinstance(values, list):
            raise ValueError(f"scan_blocks {name} is not a list")
        for value in values:
            if not isinstance(value, str):
                raise ValueError(f"scan_blocks {name} contains a non-string")
        blocks.append(tuple(values))
    return (blocks[0], blocks[1], blocks[2], blocks[3])


def _parsed_family_sheets_to_dict(
    parsed: tuple[tuple[tuple[str, ...], _FamilySheet | None], ...],
) -> list:
    """The per-block ``[block_lines, sheet|None]`` entries, in block order.

    Sheets go through the identity-preserving graph serializer, so the
    parse's one-object-per-source-row sharing survives a disk round trip.
    """
    return [
        [
            list(block_lines),
            None if sheet is None else _family_sheet_graph_to_dict(sheet),
        ]
        for block_lines, sheet in parsed
    ]


def _parsed_family_sheets_from_dict(
    data: object,
) -> tuple[tuple[tuple[str, ...], _FamilySheet | None], ...]:
    if not isinstance(data, list):
        raise ValueError("parsed_family_sheets is not a list")
    entries: list[tuple[tuple[str, ...], _FamilySheet | None]] = []
    for entry in data:
        if not isinstance(entry, list):
            raise ValueError("parsed_family_sheets entry is not a list")
        if len(entry) != 2:
            raise ValueError(
                "parsed_family_sheets entry is not a [block_lines, sheet] pair"
            )
        block_lines, sheet_payload = entry
        if not isinstance(block_lines, list):
            raise ValueError("parsed_family_sheets entry lines is not a list")
        for line in block_lines:
            if not isinstance(line, str):
                raise ValueError(
                    "parsed_family_sheets entry lines contains a non-string"
                )
        sheet = (
            None
            if sheet_payload is None
            else _family_sheet_graph_from_dict(sheet_payload)
        )
        entries.append((tuple(block_lines), sheet))
    return tuple(entries)


# -- disk layer -------------------------------------------------------------


def _ensure_extraction_cache_directory(path: Path) -> None:
    """Create ``path``, healing a broken symlink (mirrors ``cache_store``)."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except FileExistsError:
        if path.is_symlink():
            path.unlink()
            path.mkdir(parents=True, exist_ok=True)
        else:
            raise


def _read_extraction_entry(
    base: Path | str,
    identity_key: str,
    artifact_name: str,
    *,
    expected_url: str,
    expected_sha: str,
    deserialize: Callable[[object], object] | None = None,
) -> object | None:
    """One persisted artifact payload, or ``None`` for a miss.

    A missing file is an ordinary miss. Anything unreadable, unparseable or
    not matching the requested identity (schema, content hash, URL, artifact
    name) is reported once (path + reason only, never document content),
    counted under ``corrupt`` and treated exactly like a miss -- a bad entry
    can never crash a crawl or inject a half-artifact into the export.

    Returns the raw JSON payload under ``artifact_name``. When
    ``deserialize`` is given the payload must survive that strict
    ``_*_from_dict`` serializer first, and the DESERIALIZED artifact is
    returned: a payload the serializer refuses is counted under ``corrupt``
    and returned as ``None``, so ``hit`` always means "a usable artifact was
    loaded" rather than "the file parsed as JSON"."""
    path = _extraction_cache_entry_path(base, identity_key, artifact_name)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        _EXTRACTION_CACHE_STATS["miss"] += 1
        return None
    except OSError as exc:
        _EXTRACTION_CACHE_STATS["corrupt"] += 1
        _log.warning(
            "extraction cache unreadable (ignored): path=%s error=%s",
            path,
            type(exc).__name__,
        )
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("cache entry is not an object")
        unknown = set(data) - {
            "schema",
            "source_sha256",
            "document_url",
            artifact_name,
        }
        if unknown:
            raise ValueError(f"cache entry has unknown fields: {sorted(unknown)}")
        if data.get("schema") != EXTRACTION_CACHE_SCHEMA:
            raise ValueError("cache entry schema mismatch")
        if data.get("source_sha256") != expected_sha:
            raise ValueError("cache entry content hash mismatch")
        if (data.get("document_url") or "") != (expected_url or ""):
            raise ValueError("cache entry url mismatch")
        if artifact_name not in data:
            raise ValueError(f"cache entry has no {artifact_name} payload")
    except ValueError as exc:
        _EXTRACTION_CACHE_STATS["corrupt"] += 1
        _log.warning(
            "extraction cache corrupt (ignored): path=%s reason=%s", path, exc
        )
        return None
    payload = data[artifact_name]
    if deserialize is not None:
        try:
            artifact = deserialize(payload)
        except (TypeError, ValueError) as exc:
            _EXTRACTION_CACHE_STATS["corrupt"] += 1
            _log.warning(
                "extraction cache corrupt artifact (ignored): path=%s reason=%s",
                path,
                exc,
            )
            return None
        _EXTRACTION_CACHE_STATS["hit"] += 1
        return artifact
    _EXTRACTION_CACHE_STATS["hit"] += 1
    return payload


def _write_extraction_entry(
    base: Path | str,
    identity_key: str,
    artifact_name: str,
    payload: object,
    *,
    document_url: str,
    source_sha256: str,
) -> None:
    """Atomically replace one artifact entry; a failure is a warning, never
    an error. The entry carries its own provenance so a file copied into
    another key's slot is still refused on read."""
    path = _extraction_cache_entry_path(base, identity_key, artifact_name)
    try:
        _ensure_extraction_cache_directory(path.parent)
        entry = {
            "schema": EXTRACTION_CACHE_SCHEMA,
            "source_sha256": source_sha256,
            "document_url": document_url or "",
            artifact_name: payload,
        }
        serialized = json.dumps(entry, sort_keys=True, ensure_ascii=False)
        tmp_path = path.with_name(path.name + ".tmp")
        tmp_path.write_text(serialized, encoding="utf-8")
        os.replace(tmp_path, path)
    except (OSError, TypeError, ValueError) as exc:
        _log.warning(
            "extraction cache write failed (ignored): path=%s error=%s",
            path,
            type(exc).__name__,
        )


def _context_windows(
    document_text: str,
    subject_given: str,
    subject_surname: str,
    *,
    document_url: str = "",
    cache_dir: Path | str | None = None,
) -> list[str]:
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

    The blocks and their normalized forms come from the shared
    per-document scan (``_scan_blocks``, the sibling of the parse memos
    above): this function's own work per subject is only the membership
    tests over the pre-normalized blocks plus the window assembly from
    the shared raw strings -- no per-subject split_paragraphs,
    whole-document splitlines, or per-block normalize calls remain here.
    ``document_url``/``cache_dir`` are threaded straight to ``_scan_blocks``
    (keyword-only, defaulting to no persistence), which is where the
    cross-run disk cache lives.
    """
    _MAX_PARAGRAPH_LINES = 20
    norm_given = normalize_name(subject_given)
    norm_surname = normalize_name(subject_surname)

    def mentions_subject(norm_block: str) -> bool:
        # The block's normalized form is already in hand from the shared
        # scan (this predicate used to normalize per block per subject).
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

    paragraphs, paragraphs_norm, lines, lines_norm = _scan_blocks(
        document_text, *_extraction_memo_extra_args(document_url, cache_dir)
    )
    if len(paragraphs) > 1:
        matched = [
            p
            for p, norm_p in zip(paragraphs, paragraphs_norm)
            if mentions_subject(norm_p) and p.count("\n") < _MAX_PARAGRAPH_LINES
        ]
        if matched:
            return matched

    if not lines:
        return [document_text] if document_text.strip() else []

    hit_indices = [i for i, norm_line in enumerate(lines_norm) if mentions_subject(norm_line)]
    if not hit_indices:
        return []

    windows: list[str] = []
    for i in hit_indices:
        start, end = max(0, i - 1), min(len(lines), i + 4)
        windows.append("\n".join(lines[start:end]))
    return windows


def _record_names_same_name_parent_child_edge(
    existing: PersonFact, pf: PersonFact, pcfs: list[ParentChildFact],
) -> bool:
    """T02 (D074's structural proof applies at the cross-row merge too):
    do the record's own parent_child_facts state a DIRECT parent->child
    edge between these two same-named rows, with the child side of that
    edge carrying no birth data of its own?

    The cross-row merge below keys facts on (name, identity_suffix), so a
    data-less children row whose name matches the husband's row shares
    its key and its death fields would ride into the husband's fact.
    Sometimes that is right (the same person named from two angles); when
    the record itself also asserts a parent-child fact naming BOTH rows,
    the two mentions name two different people -- a person cannot be
    their own parent, and neither the collision suffix (a data-less row
    states no birth year to suffix with) nor record-context birth data
    (same-sheet same-name rows are excluded from feeding each other) can
    keep them apart. Keeping the two facts separate lets the crawl's
    degenerate same-name parent-child split (T02) route the data-less
    mention to its own identity while the data-stating row keeps its own
    fields. Name equality plus the record's stated edge is the whole
    signal: no data predicates, no chronology, no new comparison
    vocabulary (INV-02).

    Conservative guards: exactly one of the two rows must be year-less
    (the child side) and the other must state a birth year (the parent
    side) -- when neither row states a year, the record cannot attribute
    the merged fields to either same-named row, and the historical merged
    shape is kept (see the ambiguity residuals documented for T04). A
    place is NOT disambiguating here: the measured family-sheet shape
    states the village on every children row, so a same-named child row
    that states "Lichtental" but no birth year is still the year-less side
    of the record's own parent->child statement -- requiring its place to
    be absent let the parent's birth year and death fields ride into the
    child's fact (M080/S03). The pcf's own child side must state no birth
    year too: a pcf whose child row states a year refers to a
    collision-suffixed third row (e.g. the three-Jakobs page's b.-1937
    child), not to either of the rows being merged -- so every documented
    merge that pins the record-stated man's identity keeps working.

    Order-independent: extraction emits the husband row before the
    children rows in the measured shape, but subject-relative emission
    (INV-01) can hand the year-less row first on another visit. Either
    assignment of existing/pf to parent/child is accepted; the pcf still
    has to name the parent row on its parent side and the year-less row
    on its child side."""
    existing_key = normalize_name(existing.raw_name)
    pf_key = normalize_name(pf.raw_name)
    if not existing_key or not pf_key:
        return False
    existing_has_year = existing.birth_year is not None
    pf_has_year = pf.birth_year is not None
    if pf.birth_year is None and existing_has_year:
        child_key, parent_key = pf_key, existing_key
    elif existing.birth_year is None and pf_has_year:
        child_key, parent_key = existing_key, pf_key
    else:
        return False
    for pcf in pcfs:
        if (
            normalize_name(pcf.parent_name) == parent_key
            and normalize_name(pcf.child_name) == child_key
            and pcf.child_birth_year is None
            and pcf.child_identity_suffix is None
        ):
            return True
    return False


def _fold_non_bessarabian_facts(
    result: ExtractionResult,
    candidates: "NonBessarabianResult",
) -> None:
    """Append this document's non-Bessarabian facts that are not already held.

    The projection (`non_bessarabian.non_bessarabian_candidates`) dedups
    within its own records; this guard is about the document's *other*
    seams.  A parser row may describe a person the family-sheet or register
    path already emitted, and the same fact then must not enter the result
    twice -- crawl.py would record the marriage/edge once (it keys those on
    identity) but the duplicate fact's evidence row would still be noise.

    Each key is the fact's own natural key, built from the same fields the
    sheet/register folds carry: a person by name, identity suffix and its
    stated vital data; a parent-child pair by its two names plus the child's
    own birth data; and a marriage by the *unordered* spouse pair plus
    year/place/document (crawl.py keys marriages on a frozenset pair, so
    spouse order cannot produce two facts).  Only an identical repeat is
    dropped: two different statements about the same person stay separate
    facts for crawl.py's own conflict/merge handling instead of being
    silently folded here (INV-02 -- no guessing, and no lossy merge).  The
    existing lists are never rewritten, only appended to, so with no parser
    registered -- the state of this slice -- the call is a no-op and the
    output is byte-identical.
    """
    seen_people = {
        (
            normalize_name(fact.raw_name),
            fact.identity_suffix,
            fact.birth_year,
            fact.birth_place,
            fact.death_year,
            fact.death_place,
            fact.document_url,
        )
        for fact in result.person_facts
    }
    for fact in candidates.person_facts:
        key = (
            normalize_name(fact.raw_name),
            fact.identity_suffix,
            fact.birth_year,
            fact.birth_place,
            fact.death_year,
            fact.death_place,
            fact.document_url,
        )
        if key in seen_people:
            continue
        seen_people.add(key)
        result.person_facts.append(fact)

    seen_parent_child = {
        (
            normalize_name(fact.parent_name),
            normalize_name(fact.child_name),
            fact.child_identity_suffix,
            fact.child_birth_year,
            fact.child_birth_place,
            fact.document_url,
        )
        for fact in result.parent_child_facts
    }
    for fact in candidates.parent_child_facts:
        key = (
            normalize_name(fact.parent_name),
            normalize_name(fact.child_name),
            fact.child_identity_suffix,
            fact.child_birth_year,
            fact.child_birth_place,
            fact.document_url,
        )
        if key in seen_parent_child:
            continue
        seen_parent_child.add(key)
        result.parent_child_facts.append(fact)

    seen_marriages = {
        (
            frozenset(
                (normalize_name(fact.spouse_a), normalize_name(fact.spouse_b))
            ),
            fact.marriage_year,
            fact.marriage_place,
            fact.document_url,
        )
        for fact in result.marriages
    }
    for fact in candidates.marriages:
        key = (
            frozenset(
                (normalize_name(fact.spouse_a), normalize_name(fact.spouse_b))
            ),
            fact.marriage_year,
            fact.marriage_place,
            fact.document_url,
        )
        if key in seen_marriages:
            continue
        seen_marriages.add(key)
        result.marriages.append(fact)


@lru_cache(maxsize=1024)
def _is_psl_prose_layout(document_text: str) -> bool:
    """D053/M078/S01: is this document the line-anchored PROSE layout?

    ``parsers_prose_spouse_land.detect_psl_layout`` classifies the registry's
    PROSE bucket into a readable narrative-row layout only when at least
    ``_MIN_PROSE_ROWS`` lines open with their own ``Surname, Given`` anchor;
    that is exactly the shape where a row's "husband of X" / "married X"
    belongs to the row's anchor, never to the crawl subject.

    Memoized on the document text (D-01/D-02, same as ``is_columnar_register``
    and ``_scan_blocks``): the caller is per-(subject, document) and the crawl
    hands back the identical string object on every re-read of a document, so
    the large key is hashed once; bounded at the same 1024.  The import is
    lazy because ``parsers_prose_spouse_land`` reads ``extraction.PATTERNS``
    at module scope -- a top-level import here would be circular.
    """
    from .parsers_prose_spouse_land import PSLFormat, detect_psl_layout

    return detect_psl_layout(document_text).format is PSLFormat.PROSE


def extract_relatives(
    document_text: str,
    subject_given: str,
    subject_surname: str,
    document_url: str,
    *,
    subject_birth_year: str | None = None,
    subject_birth_place: str | None = None,
    cache_dir: Path | str | None = None,
    name_mentions_only: bool = False,
) -> ExtractionResult:
    """Find relative mentions and self-name-alias mentions near the
    subject's own name within ``document_text``.

    ``subject_birth_year``/``subject_birth_place`` are the subject's
    already-resolved birth data, threaded from ``crawl.process_search_hit``
    (M037/S01) and forwarded to ``registers.register_candidates`` so the
    register sibling derivation can scope itself to the subject's own
    rows. Both default to None, keeping every existing call site's
    behaviour unchanged.

    ``cache_dir`` is the response-cache root, forwarded to the
    non-Bessarabian seam so its parsed-document cache can memoise a parse
    across the subjects who read the same document, and to the two
    subject-independent extraction memos (``_scan_blocks``,
    ``_parsed_family_sheets``) so their artifacts persist across runs.
    ``None`` -- every direct caller, and a crawl with the cache disabled --
    means no entry is read or written by either layer.  The seam's
    registered parsers are the only source of non-Bessarabian facts here,
    and the candidates-only formats (SPOUSE, RENZ) contribute no fact at
    all, so this call cannot add a graph edge the family-sheet or register
    path did not already produce.

    ``name_mentions_only`` (M078/S02) is the search-snippet guard: when the
    crawl processed only a search-result snippet for this document, the
    text carries no columnar header and no PROSE shape, so both the D053
    columnar gate and the S01 PROSE gate classify it as ordinary narrative
    and silently pass. Relationship extraction on an out-of-context snippet
    is unreliable by construction -- the window cannot show that the phrase
    belongs to the subject rather than to whichever row the snippet cut
    off -- so with this flag the four relationship collections (relatives,
    marriages, parent_child_facts, sibling_facts) are dropped before they
    leave this function, while the name mentions (``person_facts`` and
    ``self_surname_aliases``, which mint person nodes and attributes but no
    edge) are kept. Every downstream loop in ``crawl.process_search_hit``
    reads one of those four lists, so clearing them here is the single
    boundary that makes an edge from a snippet impossible. Default False
    keeps every non-snippet caller byte-identical.
    """
    result = ExtractionResult()
    if not document_text:
        return result

    # D053: prose narrative spouse patterns must not bind on a columnar
    # vital-register document. Resolved once per call, before the pattern
    # loop -- the gate is a document-shape property, not a window property.
    from .registers import is_columnar_register  # circular at module scope
    register_class_document = is_columnar_register(document_text)
    # D053 (M078/S01): the withhold extends to a PROSE-layout list document.
    # PROSE rows each open with their OWN anchor person, so a "husband of X"
    # / "married X" phrase in the row is a statement about that anchor, not
    # about the crawl subject -- the subject merely shares the window.  The
    # measured defect class: cemetery/obituary rows minting spouse edges for
    # a wife named in another row's anchor.
    prose_layout_document = _is_psl_prose_layout(document_text)
    prose_spouse_withheld_document = register_class_document or prose_layout_document
    withheld_spouse_candidates = 0

    windows = _context_windows(
        document_text,
        subject_given,
        subject_surname,
        document_url=document_url,
        cache_dir=cache_dir,
    )
    seen: set[tuple[str, str, str | None, str | None, str]] = set()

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

                if pattern.is_list and not _looks_like_fixed_width_row(raw):
                    names = _split_name_list(raw)
                else:
                    names = [raw]
                for one_name in names:
                    if not _looks_like_name(one_name):
                        continue
                    if prose_spouse_withheld_document and pattern.name in _PROSE_SPOUSE_PATTERNS:
                        # D053: withheld before emission -- the candidate
                        # never enters the list, so no person is minted
                        # from it and no spouse edge can arise.
                        withheld_spouse_candidates += 1
                        continue
                    if pattern.name in _PROSE_SPOUSE_PATTERNS \
                            and not _prose_spouse_anchored(
                                window, match.start(),
                                subject_given, subject_surname,
                            ):
                        # EXTR-02 follow-up (the measured F24/F37 defect): a
                        # prose couple phrase pairs the subject with the
                        # matched name only when the sentence's own text
                        # binds them -- the subject named in the phrase's
                        # sentence, a pronoun-led phrase whose referent the
                        # immediately preceding sentence names, and no
                        # someone else's name in the pre-verb slot. Prose
                        # whose subject the sentence never states is
                        # unprovable (D053's honest-absence rule); the
                        # block's incidental mention of the subject
                        # elsewhere is not an anchor.
                        withheld_spouse_candidates += 1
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
                            evidence_snippet=window,
                            document_url=document_url,
                        )
                    )

    if withheld_spouse_candidates:
        _log.info(
            "prose-spouse gate: withheld %d candidate(s) "
            "(D053; columnar register class: %s, prose layout: %s): %s",
            withheld_spouse_candidates, register_class_document,
            prose_layout_document, document_url,
        )

    sheet_result = _family_sheet_candidates(
        document_text,
        subject_given,
        subject_surname,
        document_url,
        cache_dir=cache_dir,
    )
    for candidate in sheet_result.candidates:
        # The dedup key carries the candidate's own birth data (only ever
        # set on a family-sheet spouse/sibling row) so two same-named
        # siblings/spouses from one sheet -- which identity resolution
        # splits by birth data -- are not collapsed into a single
        # candidate here. Prose/register candidates never carry birth
        # data, so their keys are unchanged.
        dedup_key = (
            candidate.pattern_name,
            normalize_name(candidate.raw_name),
            candidate.birth_year,
            candidate.birth_place,
            document_url,
        )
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
    unmerged_facts: list[PersonFact] = []
    for pf in sheet_result.person_facts:
        key = (normalize_name(pf.raw_name), pf.identity_suffix)
        existing = facts_by_key.get(key)
        if existing is not None and _record_names_same_name_parent_child_edge(
            existing, pf, sheet_result.parent_child_facts,
        ):
            # T02: the record's own parent-child fact names these two
            # same-named rows as a direct parent->child pair -- keep them
            # as separate facts so the crawl's degenerate same-name split
            # can route the data-less mention to its own identity (the
            # merged shape here is exactly the infant-death-row poison).
            unmerged_facts.append(pf)
            continue
        if existing is not None and pf.identity_suffix is None:
            # M032: same-name split. Two same-named facts are two different
            # people, not the same person named from two angles, when either
            # (a) their own birth data conflicts beyond the machinery's
            # threshold (the Friedrich-no-children defect: father b. 1894 vs
            # infant b. 1914, a 20y gap), or (b) a death-before-birth
            # impossibility holds (docs §37 Case 2: an infant d. 1890
            # cannot be an adult b. 1907, even when the 13y birth gap sits
            # inside the threshold). The merge below is first-wins on birth
            # and lets the later fact's death ride along -- fusing either
            # case would poison the earlier identity with the later fact's
            # death. Keep the later fact distinct under a canonical suffix
            # from its own birth/death data so crawl.py routes it to its own
            # identity (INV-02: the split is driven by stated vital data,
            # not a heuristic).
            birth_conflict = (
                _describe_conflict("birth_year", existing.birth_year, pf.birth_year)
                or _describe_conflict("birth_place", existing.birth_place, pf.birth_place)
            )
            death_before_birth = (
                _death_precedes_birth(pf.death_year, existing.birth_year)
                or _death_precedes_birth(existing.death_year, pf.birth_year)
            )
            if birth_conflict is not None or death_before_birth:
                split_suffix = _canonical_identity_suffix(
                    pf.birth_year or pf.birth_place or pf.death_year or pf.death_place
                )
                if split_suffix is not None:
                    pf.identity_suffix = split_suffix
                    unmerged_facts.append(pf)
                    continue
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
            merged_birth_year = existing.birth_year or pf.birth_year
            merged_birth_place = existing.birth_place or pf.birth_place
            # D074: context is identity-routing fuel for a data-less
            # mention; once the merged fact carries own birth data from
            # any row it merged, the context is dropped -- a fact with
            # stated birth data never carries context, and crawl.py's
            # own-data-wins check has nothing to fall back to.
            merged_ctx_year = (
                existing.context_birth_year
                if existing.context_birth_year is not None else pf.context_birth_year
            ) if merged_birth_year is None and merged_birth_place is None else None
            merged_ctx_place = (
                existing.context_birth_place
                if existing.context_birth_place is not None else pf.context_birth_place
            ) if merged_birth_year is None and merged_birth_place is None else None
            facts_by_key[key] = PersonFact(
                raw_name=existing.raw_name,
                birth_year=merged_birth_year,
                birth_place=merged_birth_place,
                death_year=existing.death_year or pf.death_year,
                death_place=existing.death_place or pf.death_place,
                sex=existing.sex or pf.sex,
                identity_suffix=existing.identity_suffix or pf.identity_suffix,
                is_subject=existing.is_subject or pf.is_subject,
                document_url=existing.document_url or pf.document_url,
                evidence=merged_evidence,
                context_birth_year=merged_ctx_year,
                context_birth_place=merged_ctx_place,
                death_context=existing.death_context or pf.death_context,
                emigration_destination=(
                    existing.emigration_destination or pf.emigration_destination
                ),
                emigration_year=(
                    existing.emigration_year or pf.emigration_year
                ),
            )
    result.person_facts.extend(facts_by_key.values())
    result.person_facts.extend(unmerged_facts)

    result.marriages.extend(sheet_result.marriages)
    result.parent_child_facts.extend(sheet_result.parent_child_facts)
    # M085/S01 FR-02: the sheet seam's surname-less child (given, derived
    # surname) pairs join the result here. Raw pairs only -- the crawl
    # canonicalises and dedupes them.
    result.child_terminal_subjects.extend(sheet_result.child_terminal_subjects)
    # M029/T03: fold sibling facts with a dedup guard. A multi-block
    # document can emit the same child pair from two family-sheet blocks
    # (e.g. the same couple transcribed twice in one compilation), and a
    # duplicate sibling edge is noise, not signal -- the clique is a set
    # of unordered pairs, so the second (a, b, url) is dropped. The key
    # carries each side's own birth data and identity suffix, exactly
    # like the candidate dedup above, so two same-named siblings split
    # apart by birth data (INV-02) are NOT collapsed -- only the truly
    # identical pair from a re-transcribed block is. sibling_a/b are
    # emitted in a deterministic order, so the unordered pair needs no
    # sorting here.
    seen_sibling_pairs: set[tuple] = set()
    for sf in sheet_result.sibling_facts:
        key = (
            normalize_name(sf.sibling_a_name),
            sf.sibling_a_birth_year,
            sf.sibling_a_birth_place,
            sf.sibling_a_identity_suffix,
            normalize_name(sf.sibling_b_name),
            sf.sibling_b_birth_year,
            sf.sibling_b_birth_place,
            sf.sibling_b_identity_suffix,
            sf.document_url,
        )
        if key in seen_sibling_pairs:
            continue
        seen_sibling_pairs.add(key)
        result.sibling_facts.append(sf)

    # Columnar vital registers -- birth/death/baptism lists with their own
    # Father and Mother columns. A different shape entirely from the
    # family sheets above (fixed-width columns rather than labelled rows),
    # and the bulk of what the crawl fetches, so it is parsed separately
    # and folded in here. Imported at call time because registers.py needs
    # the fact types declared above.
    from .registers import register_candidates

    register_result = register_candidates(
        document_text, subject_given, subject_surname, document_url,
        subject_birth_year=subject_birth_year,
        subject_birth_place=subject_birth_place,
    )
    result.person_facts.extend(register_result.person_facts)
    result.parent_child_facts.extend(register_result.parent_child_facts)
    # MARR (T02): the register's MarriageFacts (a marriage register's
    # groom/bride pairs) join the family-sheet marriages, so crawl.py's
    # marriage loop records them through the same sanity/structural gates.
    result.marriages.extend(register_result.marriages)
    # R083: the register's sibling/spouse RelationCandidates (emitted from
    # shared Father/Mother cells) join the prose/sheet candidates, so
    # crawl.py's relatives loop stores those edges through the same
    # sanity/structural gates. Deduplicated against the same ``seen`` set
    # the sheet candidates use, so a register candidate that collides with a
    # prose/sheet one for the same (pattern, name, url) is not double-stored.
    for candidate in register_result.candidates:
        # The dedup key carries the candidate's own birth data -- mirrors
        # the sheet-candidate fold directly above (which carries birth
        # data after M026) -- so two same-named register siblings, which
        # identity resolution splits by birth data, are not collapsed into
        # a single candidate here.
        dedup_key = (
            candidate.pattern_name,
            normalize_name(candidate.raw_name),
            candidate.birth_year,
            candidate.birth_place,
            document_url,
        )
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        result.relatives.append(candidate)

    # M053/S02: non-Bessarabian formats. The registry content-sniffs the
    # document and, once a parser for its format is registered, projects
    # subject-relative facts through this seam. Called *after*
    # register_candidates so the shape-specific parsers keep first claim on
    # the documents they own (a register's columns are read by its own
    # parser, never re-read as a generic table). With no parser registered --
    # this slice -- the call returns an empty result and nothing below
    # changes. Imported at call time: non_bessarabian imports this module
    # lazily for the fact types and split_full_name, so a module-scope import
    # would be circular. One DEBUG line per recognised document (format, row
    # count, cache hit/miss, parser version, refusal reason, URL) is emitted
    # by the seam itself; names are never logged.
    from .non_bessarabian import non_bessarabian_candidates

    non_bess_result = non_bessarabian_candidates(
        document_text, subject_given, subject_surname, document_url,
        subject_birth_year=subject_birth_year,
        subject_birth_place=subject_birth_place,
        cache_dir=cache_dir,
    )
    _fold_non_bessarabian_facts(result, non_bess_result)

    # M078/S02 (T01): the search-snippet guard. Applied last, after every
    # parser seam has contributed, so no relationship collection can escape
    # the withhold regardless of which format the snippet happens to look
    # like. Name mentions survive: person_facts (a mentioned person's own
    # stated vitals) and self_surname_aliases never become an edge. The
    # DEBUG line is name-free (counts + URL), matching the D053 gate's
    # convention, and fires once per skipped snippet so an operator can
    # confirm the gate ran even when the snippet held no relationship row.
    if name_mentions_only:
        withheld = (
            len(result.relatives)
            + len(result.marriages)
            + len(result.parent_child_facts)
            + len(result.sibling_facts)
        )
        result.relatives.clear()
        result.marriages.clear()
        result.parent_child_facts.clear()
        result.sibling_facts.clear()
        # M085/S01: derived child search subjects are routing metadata, not
        # a relationship row -- cleared with the collections above, but not
        # added to the withheld relationship-row count.
        result.child_terminal_subjects.clear()
        _log.debug(
            "snippet relationship gate: name mentions only, withheld %d "
            "relationship row(s) (shape=snippet, person facts kept): %s",
            withheld, document_url,
        )

    return result
