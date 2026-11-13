"""Extraction from ODESSA's columnar vital registers (birth, death and
baptism lists with separate Father and Mother columns).

These are the other half of the corpus. The Koblenz family-group sheets
that ``extraction.py`` parses hold 99.8% of what the crawl can currently
use, but they are only about a fifth of the documents it fetches; the
rest are fixed-width register tables like this one::

    Last, First                   Date   Year Place         Father          Mother
    Kessler, Magdalene            18 Jan 1906 Neu Arcis     Sterbweiderich       Mueller, Christiana

Three things make these harder than they look, and each is handled
below rather than hoped away:

* They are **fixed-width**, so a cell whose content fills its column is
  separated from the next by a single space. ``_split_fields``' runs of
  2+ spaces gives a different field count for rows of identical layout
  and happily produces a person called "Neu Arcis Sterbweiderich".
* The father cell names a **given name only** -- the surname is implied
  by the family -- so using it at all means inferring a surname, which
  nothing else in this project does.
* A register states ONE event class per document -- but the when-blob is
  slot-agnostic fixed text. Without the record kind (T03), a death
  register's dates masquerade as birth data and poison the same-named
  adult's real later events through the chronology gate. The kind is
  derived from the document's own leading lines (stated on the first
  line for 45 of the 49 REG-FM documents, per the survey),
  cross-checked against the header's column vocabulary, and
  undecidable / disagreeing / multi-section documents are refused
  outright.
* A village register is exactly where two different people share a name,
  a birth year and a birth place, which is precisely the case the
  graph's identity guards cannot separate.
"""

from __future__ import annotations

import logging
import re

from dataclasses import dataclass
from functools import lru_cache

logger = logging.getLogger("odessa")

# Refusal reason codes -- the same vocabulary scripts/survey_register_refusals.py
# (T03) prints, so a DEBUG refusal line in a crawl log and a survey histogram
# row name the same thing. _refusal_reason distinguishes every code the survey
# does; _parse_rows itself still returns a bare [] (its memoized return type
# is part of its contract), so the diagnosis lives in the helper -- itself
# memoized on the document text like _parse_rows, so a refused register is
# refusal-scanned once per document text per run, not once per subject who
# visits it.
REFUSAL_NO_HEADER = "no-header"
REFUSAL_TOO_FEW_HEADER_TOKENS = "too-few-header-tokens"
REFUSAL_TOO_FEW_DATA_ROWS = "too-few-data-rows"
REFUSAL_STRADDLES_CUT = "label-straddles-cut"
REFUSAL_COMBINED_FATHER_MOTHER = "combined-father-mother-column"
REFUSAL_ROLES_INCOMPLETE = "roles-incomplete"
REFUSAL_NON_NAME_FATHER = "non-name-father-cell"
# M037/S01 (T02): a Father/Mother cell states no birth data, so when one name
# resolves to two or more distinct same-named identities its parent-cell
# appearances cannot be attributed to any one of them. The spouse derivation
# is withheld for that name rather than linking the subject to the other
# person's spouse (INV-02: a withheld edge, never a wrong one).
REFUSAL_AMBIGUOUS_SAME_NAME_SPOUSE = "ambiguous-same-name-spouse"
# M042/S03 (A1): a name that covers rows from more than one parent pair --
# with no birth data, or with data that cannot narrow the rows to one pair --
# cannot attribute ANY of those pairs. The pre-S03 derivation unioned them and
# linked the subject to every family's co-children (the cross-family sibling
# edge); refusing to guess keeps the edge withheld instead (INV-02),
# following the M037 spouse precedent above.
REFUSAL_AMBIGUOUS_SAME_NAME_SIBLING = "ambiguous-same-name-sibling"
# M050/S03 (T02): the stronger half of sibling-source selection. A source
# row donates its whole parent pair to the derivation, so it must positively
# agree with the subject's birth data -- not merely fail to contradict it.
# When every same-name row is separated from the subject by its own birth
# data, no row is the subject's own and no parent pair can be attributed:
# the derivation is withheld and this code says why (INV-02).
REFUSAL_NO_SIBLING_SOURCE = "no-positive-sibling-source"
# T03 (record-kind honesty -- the survey's never-landed step 3): the three
# ways a document can fail to establish its event class honestly. The kind
# derivation runs inside _parse_rows at the same point of the same checks
# _refusal_reason applies, in the same order, so a parse that stops and a
# refusal logged from register_candidates' empty path always name the same
# class. Memoizing the text->reason verdict changes only how often those
# checks run, never what they derive.
REFUSAL_KIND_UNDECIDABLE = "kind-undecidable"
REFUSAL_KIND_DISAGREES = "kind-disagrees"
REFUSAL_MULTI_SECTION = "multi-section"

# The record-kind vocabulary (T03). English kind words are word-bounded
# (\bborn\b, so a surname that merely ends in -born cannot fake a kind);
# the German event words are compound stems matched as plain substrings,
# because German compounds carry no word boundary at the stem
# ("Geburtsregister", "Todesfall", "Sterbefall", "gestorben"). Bare "tod"
# is deliberately absent: it is a common surname (Todt). Baptism is the
# birth-event class (the survey's own disposition: a baptism row records
# the birth event).
_KIND_BIRTH = "birth"
_KIND_BAPTISM = "baptism"
_KIND_DEATH = "death"
_KIND_BIRTH_RE = re.compile(r"\bbirths?\b|\bborn\b|geburt|geboren", re.IGNORECASE)
_KIND_BAPTISM_RE = re.compile(r"\bbaptisms?\b|\bchristenings?\b|tauf", re.IGNORECASE)
_KIND_DEATH_RE = re.compile(r"\bdeaths?\b|\bdied\b|todes|sterbe|gestorben", re.IGNORECASE)

from .normalization import (
    PersonKey,
    load_variant_table,
    normalize_name,
    normalize_place,
    person_identity_key,
)
from .models import RelationCandidate

# A register header names its columns. Both a Father and a Mother column
# are required: the single-"Parents" and combined "Father/Mother" layouts
# are different formats and are not parsed here.
_HEADER_SCAN_LINES = 60
_MIN_DATA_ROWS = 5
# How far a header token may be nudged to reach a real column boundary.
# Wider than a couple of characters and the "nearest" boundary stops
# being evidence of anything.
_MAX_SNAP = 6

_NAME_ROW_RE = re.compile(r"^\S[^,]{0,40},\s")
_YEAR_RE = re.compile(r"\b(1[6-9]\d\d)\b")
_DAY_MONTH_RE = re.compile(
    r"\b\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\b", re.IGNORECASE
)
# A month with no day ("Nov 1883"): the when-blob's date carries the month,
# but the month is not part of the place. _DAY_MONTH_RE cannot strip this
# because it requires a leading day number. The alternatives spell the
# month names out rather than accepting any `[a-z]*` suffix: a bare
# abbreviation prefix would also consume place names that merely begin
# with one ("Marburg", "Janow"), which must survive in the place.
_MONTH_RE = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?"
    r"|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b",
    re.IGNORECASE,
)


def _date_and_place(blob: str) -> tuple[str | None, str | None]:
    """Split a register row's joined when-blob into (date, place).

    The date keeps whatever precision the row states: day+month+year
    ("23 Jun 1926"), month+year ("Nov 1883"), or a bare year. The place is
    the blob minus every date token -- including a month-only token, which
    is otherwise left behind in the place (the bug this guards). Shared by
    the REG-FM, MARR and REG-P row parsers so the three cannot drift apart.
    """
    year = _YEAR_RE.search(blob)
    day_month = _DAY_MONTH_RE.search(blob)
    month = _MONTH_RE.search(blob)
    if day_month and year:
        date = f"{day_month.group()} {year.group(1)}"
    elif month and year:
        date = f"{month.group()} {year.group(1)}"
    elif year:
        date = year.group(1)
    else:
        date = None
    place = _YEAR_RE.sub("", blob)
    place = _DAY_MONTH_RE.sub("", place)
    place = _MONTH_RE.sub("", place)
    place = re.sub(r"\s+", " ", place).strip() or None
    return date, place


def _find_header(text: str) -> tuple[int, str] | tuple[None, None]:
    for i, line in enumerate(text.splitlines()[:_HEADER_SCAN_LINES]):
        low = line.lower()
        if "father" in low and "mother" in low:
            return i, line
    return None, None


def _kinds_in_line(line: str) -> frozenset[str]:
    """Which event kinds a line names (T03's vocabulary above)."""
    kinds: set[str] = set()
    if _KIND_BIRTH_RE.search(line):
        kinds.add(_KIND_BIRTH)
    if _KIND_BAPTISM_RE.search(line):
        kinds.add(_KIND_BAPTISM)
    if _KIND_DEATH_RE.search(line):
        kinds.add(_KIND_DEATH)
    return frozenset(kinds)


def _derive_record_kind(text: str, index: int, header: str) -> tuple[str | None, str | None]:
    """The document's record kind, derived conservatively (T03 -- the survey's
    never-landed step 3: kind from the document's own leading lines,
    cross-checked, bail out honestly).

    Returns (kind, refusal_reason): the kind -- "baptism" folds onto the
    birth-event class at the row-routing step while the vocabulary keeps
    them distinct, so a disagreeing label is still caught -- or (None,
    reason) when the document must be refused. The rules, in order, all
    conservative:

    * kind-undecidable: no kind vocabulary in the lines before the header
      (the survey's three "Film NN - a Koblenz Extraction" documents), or
      the record names more than one event class ("Births and Deaths ...").
    * kind-disagrees: the header's own column vocabulary names the opposite
      event class (a "Date of Death" column on a first line claiming
      births) -- the record contradicts itself, so its leading-line kind
      cannot be trusted either.
    * multi-section: more than one Father+Mother header line -- a section
      compilation (the survey's snebgb-d births+deaths shape) whose
      sections share one column geometry but not one row semantics; parsed
      as one table, the second section's dates ride whichever slot the
      first section established. One geometry, two semantics: refuse
      rather than guess.

    The callers (_parse_rows and _refusal_reason) run this at the same
    point of the same surrounding checks, so a parse refusal and its
    logged reason name the same class.
    """
    kinds: set[str] = set()
    for line in text.splitlines()[:index]:
        kinds |= _kinds_in_line(line)
    if len(kinds) != 1:
        return None, REFUSAL_KIND_UNDECIDABLE
    kind = next(iter(kinds))
    for _start, label in _header_tokens(header):
        low = label.lower()
        # A "Birth Place"/"Birthplace" column on a death register names the
        # deceased's origin -- a when-column for this record kind (see
        # _is_when_label), not an event-kind word. Reading its "birth" as a
        # contradictory event class refused the whole Bessarabian Village
        # Death Records 187x document and dropped its 1876 death evidence.
        if kind == _KIND_DEATH and ("birth" in low or "born" in low) and "place" in low:
            continue
        label_kinds = _kinds_in_line(label)
        if any((k == _KIND_DEATH) != (kind == _KIND_DEATH) for k in label_kinds):
            return None, REFUSAL_KIND_DISAGREES
    father_mother_lines = sum(
        1 for line in text.splitlines()[index:]
        if "father" in line.lower() and "mother" in line.lower()
    )
    if father_mother_lines > 1:
        return None, REFUSAL_MULTI_SECTION
    return kind, None


def _header_tokens(header: str) -> list[tuple[int, str]]:
    """(start column, label) per header token. Labels may contain single
    spaces ("Last, First", "Year Place"), so tokens are separated by runs
    of 2+ spaces, exactly as the columns themselves are."""
    return [(m.start(), m.group().strip()) for m in re.finditer(r"\S+(?: \S+)*", header)]


def _data_rows(lines: list[str]) -> list[str]:
    return [l for l in lines if l.strip() and _NAME_ROW_RE.match(l)]


def _boundaries(rows: list[str]) -> set[int]:
    """Columns no data row writes across -- the cuts that are certainly
    safe. Derived from the data rather than the header because numeric
    columns are right-aligned, so a header token's own start is often a
    character or two off where its data actually begins."""
    width = max((len(r) for r in rows), default=0) + 1
    safe = {0}
    for p in range(1, width):
        if all(p - 1 >= len(r) or r[p - 1] == " " for r in rows):
            safe.add(p)
    return safe


def _column_cuts(header: str, lines: list[str]) -> tuple[list[int], list[str]] | None:
    """Column cut positions and their labels, or None if this document's
    columns cannot be established with confidence.

    Neither signal works alone: header offsets miss right-aligned
    numerics, and data-derived gutters split "Neu Arcis" in two because
    every row happens to have a space in the same place. Snapping the
    former onto the latter survives both.

    The result is then checked against the header it came from -- every
    label must still sit inside the slice its own start produced. A label
    straddling a cut means the columns found are not the columns the file
    has, and the document is refused rather than parsed into misaligned
    people.

    One straddle is recoverable: a multi-word label whose words sit over two
    real data columns ("Year Place" over a Year|Place gutter, as in the
    Bessarabian Village Death Records 187x header). That label is split at
    the cut into two labels when both halves are recognized, and the
    document is parsed instead of refused; every other straddle still
    refuses.
    """
    tokens = _header_tokens(header)
    if len(tokens) < 4:
        return None
    rows = _data_rows(lines)
    if len(rows) < _MIN_DATA_ROWS:
        return None

    safe = _boundaries(rows)
    cuts = sorted({
        (nearest if abs(nearest - start) <= _MAX_SNAP else start)
        for start, _ in tokens
        for nearest in [min(safe, key=lambda b: (abs(b - start), b))]
    })

    # label-straddles-cut: when a column label (e.g. "Father Given") extends
    # visually past the next column's data boundary, this check returns None.
    # Parsed: roles-incomplete (column-0 fallback in _roles handles "Entry" etc.)
    # Still refused: genuine label-straddles-cut where the next header token's
    # start position falls inside the preceding label's text, making column
    # assignment unreliable.
    #
    # One straddle is NOT a refusal: a multi-word label whose words sit over
    # two real data columns. The header's single-space word gap need not line
    # up with the fixed-width data gutter, so "Year Place" can span the
    # Year|Place cut (the Bessarabian Village Death Records 187x header). When
    # a safe data boundary falls between the words, split the label there into
    # two labels -- but only when both halves are labels this parser knows,
    # and only by also cutting at the label's own start so each half owns its
    # data band. Anything else remains the refusal it was.
    parts: list[tuple[int, str]] = []
    extra_cuts: set[int] = set()
    for start, label in tokens:
        following = min([c for c in cuts if c > start], default=len(header) + 1)
        if start + len(label) <= following:
            parts.append((start, label))
            continue
        split = _split_straddling_label(header, start, label, safe)
        if split is None:
            return None
        boundary, left, right = split
        # Only the boundary that already produced the refusal (`following`, a
        # real cut) may be used: otherwise the extra band would need a cut the
        # label list cannot align with. This is the conservative choice -- a
        # split that would land anywhere else stays the refusal it was.
        if boundary != following:
            return None
        parts.append((start, left))
        parts.append((boundary, right))
        if start not in cuts:
            extra_cuts.add(start)

    cuts = sorted(set(cuts) | extra_cuts)
    if len(cuts) != len(parts):
        # Two header tokens snapped to one cut (or a split could not open a
        # distinct band): labels and bands would misalign, so refuse rather
        # than parse a row into the wrong columns.
        return None
    labels = [label for _, label in parts]

    # Re-check every (possibly split) label against the FINAL cut set: a label
    # may still not write across the next band's start.
    for start, label in parts:
        following = min([c for c in cuts if c > start], default=len(header) + 1)
        if start + len(label) > following:
            return None
    return cuts, labels


def _label_is_recognized(label: str) -> bool:
    """Is this header label one the register parsers know how to map?

    Used to gate a straddling-label split: splitting "Year Place" into Year
    and Place is safe only because both halves name a role or a when-column;
    splitting "Father Given" into Father and Given is not evidence of two
    columns (Given maps to nothing). Deliberately kind-independent -- the
    split happens before the record kind is applied to the labels.
    """
    low = label.lower().strip()
    if not low:
        return False
    if any(w in low for w in ("father", "mother", "groom", "bride")):
        return True
    if "last" in low or "name" in low:
        return True
    if re.search(r"\bparents?\b", low):
        return True
    return _is_when_label(low, None)


def _split_straddling_label(
    header: str, start: int, label: str, safe: set[int],
) -> tuple[int, str, str] | None:
    """Split a multi-word header label at a safe data boundary inside it.

    Returns (boundary, left_label, right_label) when the label straddles a
    genuine data gutter exactly between two recognized labels; None
    otherwise, which keeps the document on the existing refusal path.
    """
    if " " not in label:
        return None
    end = start + len(label)
    for boundary in sorted(b for b in safe if start < b < end):
        left = header[start:boundary].strip()
        right = header[boundary:end].strip()
        if left and right and _label_is_recognized(left) and _label_is_recognized(right):
            return boundary, left, right
    return None


def _is_when_label(low: str, kind: str | None) -> bool:
    """Whether a column label names the event's date or place.

    "date"/"year"/"place"/"village" mark the event's when. But a label
    naming the *person's* birth ("Birthplace", "Birth Place", "Born")
    is not the event place in a death register -- there it is the
    deceased's origin, and folding it into the death-place blob produced
    doubled strings like "Neu Arcis 29 Neu Arcis" (the "29" is the
    register page, fused onto "Birthplace" by _header_tokens' single-space
    token boundary). In a birth/baptism register those labels describe the
    event itself and are kept.
    """
    if kind == _KIND_DEATH and ("birth" in low or "born" in low):
        return False
    return any(w in low for w in ("date", "year", "place", "village"))


def _roles(labels: list[str], kind: str | None = None) -> dict[str, object] | None:
    """Map column labels onto the roles this parser needs. A combined
    "Father/Mother" column is a different layout and is refused."""
    roles: dict[str, object] = {}
    when: list[int] = []
    for i, label in enumerate(labels):
        low = label.lower()
        if "father" in low and "mother" in low:
            return None
        if "last" in low or "name" in low:
            roles.setdefault("name", i)
        elif "father" in low:
            roles.setdefault("father", i)
        elif "mother" in low:
            roles.setdefault("mother", i)
        elif _is_when_label(low, kind):
            when.append(i)
    roles["when"] = when
    # Fallback: if no name column found and column 0 wasn't assigned to another
    # role, treat it as the name column. Handles labels like "Entry", "Person",
    # "Persons" that name the register entry without using "last" or "name".
    # Parsed classes: roles-incomplete is now handled by this fallback.
    # Still refused: documents where no Father+Mother pair can be found.
    if "name" not in roles and 0 not in (roles.get("father"), roles.get("mother")) \
            and 0 not in when:
        roles["name"] = 0
    if {"name", "father", "mother"} <= roles.keys():
        return roles
    return None


def _father_cell_is_name(cell: str) -> bool:
    """R010's name-shape check for a register Father cell.

    A cell is not a name when it contains a digit (a bare 4-digit birth
    year, or a transcription artefact such as "1848?" -- either way the
    cell cannot name a person) or when it is a single word carrying a dot
    ("Kbl.", "N.R." -- a place or comment abbreviation, and the dot is how
    the registers mark one). Everything else is treated as name-shaped:
    whether a two-word cell names a father is decided separately by the
    surname rule in ``_Row.father_name``, which is an ambiguity refusal,
    not a non-name one. The all-caps shape the survey script also flags
    was deliberately NOT rejected here: all-caps given names ("FRIEDRICH")
    really occur in the Father column, and rejecting them would withhold
    genuine parents -- the survey may over-classify, the parser may not.
    """
    cell = cell.strip()
    if not cell:
        return False
    if re.search(r"\d", cell):
        return False
    words = cell.split()
    return not (len(words) == 1 and "." in words[0])


def _cut(row: str, cuts: list[int]) -> list[str]:
    return [row[c:(cuts[i + 1] if i + 1 < len(cuts) else len(row))].strip()
            for i, c in enumerate(cuts)]


@dataclass(frozen=True)
class _Row:
    """One parsed register line.

    Frozen (D-08) because a memoized ``_parse_rows`` (below) hands the
    exact same ``_Row`` objects to every subject who reads this document
    -- not a copy per caller. Nothing writes to a row today, but Phase
    3's EXTR-02 (setting sex from a register's own Father/Mother columns)
    is precisely the kind of edit that would otherwise let one subject's
    reading silently leak into another's. ``frozen=True`` turns that
    future write into a loud ``FrozenInstanceError`` at the point it
    happens, instead of a data-corruption bug discovered much later.

    Two alternatives were rejected. Copying the row list on every call
    keeps writes safe but gives back a large share of the memo's win on
    exactly the documents that matter most -- the ones read by many
    subjects. Relying on a comment instead of a language-level guarantee
    was rejected because unwritten invariants are the reason Phase 2
    (the subject-relative extraction guard) exists in the first place.
    """

    surname: str
    given: str
    birth_year: str | None
    birth_place: str | None
    father: str
    mother: str
    raw: str
    # T03 record-kind honesty: a death-kind row's when-blob lands HERE --
    # its dates are death data and never birth data (the birth fields stay
    # None) -- so a death row cannot feed the birth-data identity matching,
    # the record-context map, or a PersonFact's birth fields with the
    # register's event dates. Birth- and baptism-kind rows leave both
    # fields None (byte-identical to the pre-T03 rows).
    death_year: str | None = None
    death_place: str | None = None

    def father_name(self) -> str | None:
        """The father's full name, or None when the row cannot say it.

        The cell holds a given name and leaves the surname to the family
        -- these registers are patrilineal, and the child's surname is
        the father's. Two words are genuinely ambiguous: "Jakob Adam"
        under a child surnamed Adam is Given + Surname, while "Johann
        Georg" is two given names. Measured over the cached corpus only
        25.3% of two-word cells repeat the child's surname, so the second
        word is usually a second given name -- but "usually" is not good
        enough to name a person, so a two-word cell is used only when it
        states the family surname itself, and otherwise nothing is
        emitted.

        R010: cells that fail the name-shape check (``_father_cell_is_name``
        -- a digit-bearing transcription artefact or a dotted place
        abbreviation is not a name) return None so no fabricated PersonFact
        is emitted. INV-03 still holds: the child's own PersonFact is
        emitted by the caller regardless. A two-word cell that merely fails
        the surname rule is name-shaped but ambiguous -- withheld, but NOT
        counted by the caller as a non-name cell.
        """
        words = self.father.split()
        if not words or not _father_cell_is_name(self.father):
            return None
        if len(words) == 1:
            return f"{words[0]} {self.surname}"
        if len(words) == 2 and normalize_name(words[1]) == normalize_name(self.surname):
            return self.father
        return None

    def mother_name(self) -> str | None:
        """The mother cell states her maiden surname outright
        ("Mueller, Christiana"), so nothing has to be inferred."""
        m = re.match(r"^([^,]+),\s*(.+)$", self.mother.strip())
        if not m:
            return None
        return f"{m.group(2).strip()} {m.group(1).strip()}"


@lru_cache(maxsize=1024)
def _parse_rows(text: str) -> list[_Row]:
    """Parse a register document's fixed-width rows -- the subject-
    independent half of register extraction, computed once per document
    text instead of once per subject who reads it. A depth-5 profiled
    crawl did 701 (subject, document) extractions over only 238 distinct
    documents, parsing 538MB of text out of ~100MB of actually distinct
    text (docs/open_tasks.md section 7); only the candidate-emission step
    in ``register_candidates`` below actually depends on the subject.

    Keyed on the document text itself, not the document URL (D-01):
    ``crawl.py:123`` calls ``extract_relatives(text, given, surname,
    hit.document_url)`` with ``text = hit.snippet`` whenever the
    per-person ``max_docs_per_person`` cap stopped the fetch, so the same
    URL can carry a ~1500-char snippet at one point in the crawl and the
    full document at another. A URL-keyed memo would serve a
    snippet-derived parse to a later subject holding the full text, or
    the reverse -- wrong output, not a cache miss. Keying on the text
    makes that case a harmless miss instead, by construction.

    The large keys are cheap because ``crawl.document_texts`` hands back
    the identical string object on every re-read, so Python's per-object
    cached ``str`` hash means a 3.2MB key is hashed once, not once per
    subject (D-02) -- the crawl-level ``misses == 1`` assertion in
    tests/test_memoization.py is what catches a future refactor that
    copies the text and loses that.

    Bounded at ``maxsize=1024`` (D-06): a real 465-document cached corpus
    saturated this memo at ``currsize=465`` with zero eviction, so 1024 is
    roughly double that with headroom for a corpus that grows. Peak RSS
    with both parse memos unbounded measured comfortable (~512MB) on that
    same run, so nothing forced a tighter, RSS-constrained bound -- the
    live entry count is what the number is set from. A bound tighter than
    the distinct-document count would thrash instead of degrading
    gracefully -- reuse is spread across the whole crawl, and evicting the
    most-read document mid-crawl gives back most of the win (T-01-19).
    """
    index, header = _find_header(text)
    if header is None:
        return []
    # The early-exit sequence below mirrors _refusal_reason's checks one
    # for one, in order, so a parse that stops and the reason logged about
    # the same document always name the same class. The token- and row-
    # count checks duplicate their _column_cuts guards for that parity (both
    # refuse empty anyway); the record-kind gate is genuinely new -- a
    # document cannot honestly be parsed into people until its event class
    # is established (T03).
    if len(_header_tokens(header)) < 4:
        return []
    kind, kind_reason = _derive_record_kind(text, index, header)
    if kind is None:
        # _refusal_reason (below) applies these same checks in the same
        # order and names the exact class on the empty path -- memoized
        # on the document text, so a re-visited refusal re-logs the same
        # verdict without re-deriving it.
        return []
    lines = text.splitlines()[index + 1:]
    if len(_data_rows(lines)) < _MIN_DATA_ROWS:
        return []
    established = _column_cuts(header, lines)
    if established is None:
        return []
    cuts, labels = established
    roles = _roles(labels, kind)
    if roles is None:
        return []

    # T03 row routing: death-kind rows carry their when-blob as DEATH data
    # (the row describes a death, not a birth -- the register's parent/
    # child columns describe the deceased's parentage, not a birth event).
    # Birth- and baptism-kind rows keep today's routing byte for byte.
    death_rows = kind == _KIND_DEATH

    rows: list[_Row] = []
    for raw in _data_rows(lines):
        fields = _cut(raw, cuts)
        if max(int(roles["father"]), int(roles["mother"])) >= len(fields):
            continue
        name = re.match(r"^([^,]+),\s*(.+)$", fields[int(roles["name"])])
        if not name:
            continue
        blob = " ".join(fields[i] for i in roles["when"] if i < len(fields))  # type: ignore[union-attr]
        date, place = _date_and_place(blob)
        rows.append(_Row(
            surname=name.group(1).strip(), given=name.group(2).strip(),
            birth_year=None if death_rows else date,
            birth_place=None if death_rows else place,
            father=fields[int(roles["father"])], mother=fields[int(roles["mother"])],
            raw=raw.rstrip(),
            death_year=date if death_rows else None,
            death_place=place if death_rows else None,
        ))
    # The kind decision is a per-DOCUMENT fact; logging it here (inside the
    # text-memoized body) gives exactly-one line per document at zero
    # per-(subject, document)-visit cost, and a crawl log shows which slot
    # class the parser routed each register document's dates into.
    if rows:
        logger.debug("register kind: %s (%d rows): %s", kind, len(rows), text.splitlines()[0][:80])
    return rows


# --- MARR: the marriage register (docs/vital_record_formats.md section 2) ---
#
# A marriage register states one event per row: a groom and a bride, each a
# full "Surname, Given" name, plus a marriage date and place. Unlike REG-FM's
# father column there is no surname to infer -- both name columns name their
# person outright -- so this is the cleanest family in the corpus (the
# survey's own words: of 27,407 rows, 27,385 groom and 27,251 bride fields
# parse as "Surname, Given"). It yields spouse edges only: no parents, no
# birth data.
#
# Detection follows docs/vital_record_formats.md section 4 step 2, extended
# one family: a header line whose tokens contain both a Groom and a Bride
# column is MARR (a Father+Mother header is REG-FM, handled above; the two
# never overlap because no register names all four roles). The date/year/
# place columns rejoin into one when-blob exactly as REG-FM's do -- the
# "Date" and "Year" columns hold one day+month+year between them and must
# be re-parsed as one date, the same reason ``_parse_rows`` joins its
# when-blob rather than reading each column positionally.


def _find_marr_header(text: str) -> tuple[int, str] | tuple[None, None]:
    """The MARR header line: the first line in the header scan window
    naming both a Groom and a Bride column. Mirrors ``_find_header`` (which
    keys on Father+Mother) so the two families are detected independently."""
    for i, line in enumerate(text.splitlines()[:_HEADER_SCAN_LINES]):
        low = line.lower()
        if "groom" in low and "bride" in low:
            return i, line
    return None, None


def _marr_roles(labels: list[str]) -> dict[str, object] | None:
    """Map MARR column labels onto groom/bride/date roles. Both name
    columns state a full "Surname, Given" name, so -- unlike REG-FM's
    father cell -- nothing is inferred. The date/year/place columns join
    into one when-blob, exactly as REG-FM's do."""
    roles: dict[str, object] = {}
    when: list[int] = []
    for i, label in enumerate(labels):
        low = label.lower()
        if "groom" in low:
            roles.setdefault("groom", i)
        elif "bride" in low:
            roles.setdefault("bride", i)
        elif any(w in low for w in ("date", "year", "place")):
            when.append(i)
    roles["when"] = when
    if {"groom", "bride"} <= roles.keys():
        return roles
    return None


# A MARR name cell is "Surname, Given". The groom column is cleanly cut (the
# Date header token starts with a 2+-space gap), but the bride column is NOT:
# the header's trailing provenance columns are single-space separated
# ("Bride Last, First Film/It Pg Reg Remakrs" is ONE header token), so a
# cut at the bride column's start leaves the film/page/register/remarks text
# glued onto the bride's name. The survey's own finding ("Surname, Given"
# parses on 99.9% of both name columns) says the given name is a single
# token -- so the name is the surname up to the first comma plus the single
# given-name token that follows it, and anything after that (the digit-led
# film number, page, register, remarks) is provenance, not part of the name.
# Reading only that much is the conservative choice: a multi-word given name
# is the 0.1% shape this deliberately does not guess at.
_MARR_NAME_RE = re.compile(r"^([^,]+),\s*(\S+)")


def _marr_name(cell: str) -> str | None:
    """The full "Given Surname" name from a MARR name cell, or None when
    the cell does not state a "Surname, Given" name. Stops at the first
    whitespace after the given name so a bride cell's trailing provenance
    (film/page/register/remarks) is never folded into the name."""
    m = _MARR_NAME_RE.match(cell.strip())
    if not m:
        return None
    return f"{m.group(2).strip()} {m.group(1).strip()}"


@dataclass(frozen=True)
class _MarriageRow:
    """One parsed MARR register line: a marriage between a groom and a
    bride, each a full "Given Surname" name stated outright, plus the
    marriage date and place. Frozen (D-08) for the same reason as
    ``_Row``: the memoized ``_parse_marr_rows`` hands the same row object
    to every subject who reads this document, so a future write must be a
    loud ``FrozenInstanceError`` rather than one subject's reading leaking
    into another's."""

    groom: str
    bride: str
    marriage_year: str | None
    marriage_place: str | None
    raw: str


@lru_cache(maxsize=1024)
def _parse_marr_rows(text: str) -> list[_MarriageRow]:
    """Parse a MARR marriage register's rows into (groom, bride, date,
    place) -- the subject-independent half of marriage-register
    extraction, the sibling of ``_parse_rows`` computed once per document
    text instead of once per subject who reads it. A non-MARR document
    (no Groom+Bride header) returns [] -- a REG-FM register, a family
    sheet, or prose all reach ``_find_marr_header``'s empty path for free.

    Keyed on the document text itself, not the URL, bounded at 1024, for
    the identical D-01/D-02/D-06 reasons as ``_parse_rows``. Column
    geometry is derived once with the same hybrid (header token offsets
    snapped to data gutters) as the REG-FM parse; a document whose columns
    cannot be established with confidence is refused rather than parsed
    into misaligned couples.
    """
    index, header = _find_marr_header(text)
    if header is None:
        return []
    if len(_header_tokens(header)) < 4:
        return []
    lines = text.splitlines()[index + 1:]
    if len(_data_rows(lines)) < _MIN_DATA_ROWS:
        return []
    established = _column_cuts(header, lines)
    if established is None:
        return []
    cuts, labels = established
    roles = _marr_roles(labels)
    if roles is None:
        return []

    rows: list[_MarriageRow] = []
    for raw in _data_rows(lines):
        fields = _cut(raw, cuts)
        if max(int(roles["groom"]), int(roles["bride"])) >= len(fields):
            continue
        groom = _marr_name(fields[int(roles["groom"])])
        bride = _marr_name(fields[int(roles["bride"])])
        if not groom or not bride:
            continue
        blob = " ".join(fields[i] for i in roles["when"] if i < len(fields))  # type: ignore[union-attr]
        date, place = _date_and_place(blob)
        rows.append(_MarriageRow(
            groom=groom,
            bride=bride,
            marriage_year=date,
            marriage_place=place,
            raw=raw.rstrip(),
        ))
    return rows


# --- REG-P: the register with a single "Parents" column -------------------
#
# A REG-P register states one event per row too, but instead of REG-FM's
# separate Father and Mother columns it packs both parents into ONE
# free-text "Parents" cell -- in at least eight incompatible encodings
# (docs/vital_record_formats.md section 2): "Johann Ablass" (two bare
# words), "Sterbweiderich A./Rosina Sauer" (father / mother-maidenname),
# "Abel, Christian, Klein, Chris" (comma form), blank, one bare word,
# three/four-plus bare words, and a rare "h:/w:" prefix that names a
# spouse, not a parent.
#
# Only the two encodings whose father/mother split is unambiguous are
# parsed (``_parse_reg_p_parents`` below); every other shape yields no
# parents, so nothing is fabricated (survey section 5d, failing closed).
# The father is a given name whose surname is implied by the patrilineal
# family -- the same inference REG-FM's father column makes, and the same
# conservative single-word rule gates it in the emission step. The mother
# states her maiden surname outright, so nothing is inferred for her.


def _find_reg_p_header(text: str) -> tuple[int, str] | tuple[None, None]:
    """The REG-P header line: the first line in the header scan window
    naming a single "Parents" column and no separate Father+Mother pair.
    Mirrors ``_find_header`` (Father+Mother) and ``_find_marr_header``
    (Groom+Bride) so the three register families are detected
    independently; a Father+Mother header is REG-FM and is skipped here,
    so the two never overlap (no register names all three role sets)."""
    for i, line in enumerate(text.splitlines()[:_HEADER_SCAN_LINES]):
        low = line.lower()
        if "father" in low and "mother" in low:
            continue  # REG-FM, not REG-P
        if re.search(r"\bparents?\b", low):
            return i, line
    return None, None


def _reg_p_roles(labels: list[str]) -> dict[str, object] | None:
    """Map REG-P column labels onto name/parents/when roles. Unlike REG-FM
    there is a single "Parents" column rather than separate Father and
    Mother columns; the date/year/place columns join into one when-blob
    exactly as the other register families' do. The column-0 name fallback
    mirrors ``_roles`` so a register whose name label is not "last"/"name"
    (e.g. "Entry") still yields its name column."""
    roles: dict[str, object] = {}
    when: list[int] = []
    for i, label in enumerate(labels):
        low = label.lower()
        if "last" in low or "name" in low:
            roles.setdefault("name", i)
        elif re.search(r"\bparents?\b", low):
            roles.setdefault("parents", i)
        elif any(w in low for w in ("date", "year", "place", "village")):
            when.append(i)
    roles["when"] = when
    if "name" not in roles and 0 not in (roles.get("parents"),) and 0 not in when:
        roles["name"] = 0
    if {"name", "parents"} <= roles.keys():
        return roles
    return None


def _parse_reg_p_parents(cell: str) -> tuple[str, str]:
    """Split a REG-P free-text Parents cell into (father, mother),
    conservatively.

    The single Parents column packs father and mother into one cell with no
    fixed separator and at least eight incompatible encodings (survey,
    docs/vital_record_formats.md section 2). Only the two whose split is
    unambiguous are parsed; every other shape yields ("", "") so no
    fabricated parent is emitted (failing closed, 5d):

    * Slash form "Sterbweiderich/Eva Meyer": father = the left side (a given
      name whose surname is implied by the patrilineal family), mother =
      the right side (given name + stated maiden surname, given/surname
      ordering). Split on the single "/"; a multi-slash or empty side is
      refused.

    * Comma form "Abel, Christian, Klein, Chris": four comma-separated
      fields -- father "Surname, Given", mother "Surname, Given"
      (surname/given ordering). The mother's maiden surname is stated
      outright and is recovered ("Chris Klein"); the father is withheld:
      his surname is stated rather than implied, and it differs from the
      child's in exactly the remarriage/illegitimacy cases the
      implied-surname rule exists to avoid guessing at (INV-02, survey
      section 5a).

    One bare word, two/three/four-plus bare words, and the "h:/w:" spouse
    prefix are ambiguous or name a spouse rather than a parent, and yield
    ("", "").
    """
    cell = cell.strip()
    if not cell:
        return "", ""
    if "/" in cell:
        if cell.count("/") != 1:
            return "", ""
        father, mother = (p.strip() for p in cell.split("/", 1))
        if not father or not mother:
            return "", ""
        return father, mother
    parts = [p.strip() for p in cell.split(",")]
    if len(parts) == 4 and all(parts):
        # father "Surname, Given" (withheld), mother "Surname, Given".
        msurname, mgiven = parts[2], parts[3]
        return "", f"{mgiven} {msurname}"
    return "", ""


@dataclass(frozen=True)
class _RegPRow:
    """One parsed REG-P register line: a name, a when-blob (birth for
    birth-/baptism-kind rows, death for death-kind rows), and the father
    and mother recovered from the single free-text Parents cell. Frozen
    (D-08) for the same reason as ``_Row`` and ``_MarriageRow``: the
    memoized ``_parse_reg_p_rows`` hands the same row object to every
    subject who reads this document, so a future write must be a loud
    ``FrozenInstanceError`` rather than one subject's reading leaking into
    another's.

    ``father`` is the given-name-only cell whose surname is implied by the
    family ("" when the cell cannot name a father), ``mother`` the full
    "Given Surname" maiden name ("" when the cell cannot name a mother)."""

    surname: str
    given: str
    birth_year: str | None
    birth_place: str | None
    father: str
    mother: str
    raw: str
    death_year: str | None = None
    death_place: str | None = None

    def father_name(self) -> str | None:
        """The father's full name, or None when the row cannot say it.

        The father cell is a given name only -- the surname is implied by
        the patrilineal family, exactly as REG-FM's father column. A
        single word names a father under the child's own surname
        (inferred); two words ("Sterbweiderich A." -- two given names, or a
        given name plus an initial) are genuinely ambiguous and emit
        nothing (INV-02). Unlike REG-FM's ``_Row.father_name`` there is no
        "second word states the family surname" case here: in the REG-P
        slash form the father's surname never appears on his own side, so
        any multi-word father cell is withheld rather than guessed at.
        """
        words = self.father.split()
        if len(words) == 1:
            return f"{words[0]} {self.surname}"
        return None

    def mother_name(self) -> str | None:
        """The mother's full name: her stated maiden surname, already
        recovered in "Given Surname" order at parse time. Nothing is
        inferred -- the Parents cell states her surname outright."""
        return self.mother or None


@lru_cache(maxsize=1024)
def _parse_reg_p_rows(text: str) -> list[_RegPRow]:
    """Parse a REG-P register's rows into (name, when, father, mother) --
    the subject-independent half of REG-P extraction, the sibling of
    ``_parse_rows`` and ``_parse_marr_rows`` computed once per document
    text instead of once per subject who reads it. A non-REG-P document
    (no single-Parents header) returns [] -- a REG-FM register, a family
    sheet, or prose all reach ``_find_reg_p_header``'s empty path for free.

    Keyed on the document text itself, not the URL, bounded at 1024, for
    the identical D-01/D-02/D-06 reasons as ``_parse_rows``. Column
    geometry is derived once with the same hybrid (header token offsets
    snapped to data gutters); the record kind is derived conservatively the
    same way as REG-FM's (kind from the document's own leading lines,
    cross-checked against the header) and a REG-P document with more than
    one Parents header line -- a section compilation -- is refused rather
    than parsed into rows whose dates ride whichever section was first.
    """
    index, header = _find_reg_p_header(text)
    if header is None:
        return []
    if len(_header_tokens(header)) < 4:
        return []
    kind, kind_reason = _derive_record_kind(text, index, header)
    if kind is None:
        # kind-undecidable / kind-disagrees -- the same refusal REG-FM
        # applies; the record kind must be established before a row's
        # when-blob can be routed to birth or death data.
        return []
    lines = text.splitlines()[index + 1:]
    # REG-P multi-section guard, keyed on the format's own "Parents"
    # column instead of a Father+Mother pair (which _derive_record_kind
    # keys on and never sees in a REG-P header).
    if any(re.search(r"\bparents?\b", l.lower()) for l in lines):
        return []
    if len(_data_rows(lines)) < _MIN_DATA_ROWS:
        return []
    established = _column_cuts(header, lines)
    if established is None:
        return []
    cuts, labels = established
    roles = _reg_p_roles(labels)
    if roles is None:
        return []

    death_rows = kind == _KIND_DEATH

    rows: list[_RegPRow] = []
    for raw in _data_rows(lines):
        fields = _cut(raw, cuts)
        if int(roles["parents"]) >= len(fields):
            continue
        name = re.match(r"^([^,]+),\s*(.+)$", fields[int(roles["name"])])
        if not name:
            continue
        blob = " ".join(fields[i] for i in roles["when"] if i < len(fields))  # type: ignore[union-attr]
        date, place = _date_and_place(blob)
        father, mother = _parse_reg_p_parents(fields[int(roles["parents"])])
        rows.append(_RegPRow(
            surname=name.group(1).strip(), given=name.group(2).strip(),
            birth_year=None if death_rows else date,
            birth_place=None if death_rows else place,
            father=father, mother=mother,
            raw=raw.rstrip(),
            death_year=date if death_rows else None,
            death_place=place if death_rows else None,
        ))
    return rows


# D053's columnar register class: a document that presents as a columnar
# vital-register table is a columnar register class even when
# ``_refusal_reason`` refuses to parse it -- the docs/vital_record_formats.md
# survey's un-parsed families (EWZ, MARR, REG-P, OTHERH, CEM, LAND, SPOUSE)
# as well as the one class the parser handles, REG-FM. The survey's own
# header sniffer is the classifier: a column-0 line with three or more runs
# of two-or-more spaces (>= four columns) carrying one of the survey's
# keywords. Precision is the safe direction here -- a false negative keeps
# the pre-gate behavior (the same-sex guard, D050c, still catches the
# residual same-sex edges), while a false positive would withhold genuine
# prose candidates -- so the sniffer deliberately skips the Koblenz
# family-sheet rows (label-prefixed lines are sheet rows, never column
# headers) and the GEDLIST sigil list, which is not columnar at all.
_COLUMNAR_HEADER_KEYWORDS = (
    "film", "frame", "year", "reg", "pge", "page", "remarks", "born", "birth", "death",
)
_CLASS_SCAN_LINES = 60
_SHEET_LABEL_LINE_RE = re.compile(r"(?i)^\s*(?:husband|wife|father|mother|children)\s*\d*\s*:")


@lru_cache(maxsize=1024)
def is_columnar_register(document_text: str) -> bool:
    """Does this document present as a columnar vital-register table (D053)?

    The docs/vital_record_formats.md survey's header sniffer, verbatim in
    intent: the first line starting at column 0 with three or more runs of
    two-or-more spaces that contains one of
    Film/Frame/Year/Reg/Pge/Page/Remarks/Born/Birth/Death makes the
    document a columnar register. This runs on every document the
    extraction layer sees, including the ones ``_refusal_reason`` refuses
    to parse -- the class question and the parse question are independent.

    Memoized on the document text (D-01/D-02, the same rationale as
    ``_parse_rows``): the caller is per-(subject, document) and
    ``crawl.document_texts`` hands back the identical string object on
    every re-read, so the large key is hashed once; bounded at the same
    1024 as the other text-keyed memos.
    """
    for line in document_text.splitlines()[:_CLASS_SCAN_LINES]:
        if not line or line[0].isspace():
            continue  # the survey's sniffer: the header starts at column 0
        if _SHEET_LABEL_LINE_RE.match(line):
            continue  # a Koblenz family-sheet row, never a column header
        if len(re.findall(r" {2,}", line)) < 3:
            continue  # fewer than four columns -- not a table header
        low = line.lower()
        if any(keyword in low for keyword in _COLUMNAR_HEADER_KEYWORDS):
            return True
    return False


@lru_cache(maxsize=1024)
def _refusal_reason(text: str) -> str | None:
    """Diagnose why ``_parse_rows`` returned [] for this document, or None
    when the document parses (or parses to zero usable rows for other
    reasons).

    Called only on the empty path, from ``register_candidates`` -- which
    holds the document URL for the log line -- so the URL never enters any
    cache key (D-01): this memo is keyed on the document text alone, like
    ``_parse_rows`` next to which it lives. The same URL can carry a
    ~1500-char snippet at one point in the crawl and the full document at
    another (``crawl.py:123``), so a URL key would serve a snippet-derived
    verdict to a later subject holding the full text, or the reverse --
    wrong output, not a cache miss; keying on the text makes that a
    harmless miss by construction. The large key is cheap because
    ``crawl.document_texts`` hands back the identical string object on
    every re-read, so Python's per-object cached ``str`` hash means the
    text is hashed once per document, not once per subject (D-02). Bounded
    at the same ``maxsize=1024`` as the other text-keyed memos.

    What the memo changes is how OFTEN the scan runs, never what it
    derives. The early-exit checks run here in the exact order _parse_rows
    runs them (no header, tokens, record kind, row count, column cuts,
    roles), so a parse that stops and the refusal logged about the same
    document still name the same class; the reason codes are the same
    vocabulary the survey script prints (scripts/survey_register_refusals.py),
    so a logged refusal and a survey histogram row are directly comparable.
    The DEBUG "register refused (%s): %s" line stays per-visit inside
    ``register_candidates`` -- the memo removes the re-derivation, not the
    honest per-visit log. ``_column_cuts`` returning None below is
    unambiguously the straddle guard because the token and row counts it
    also refuses on have already been ruled out.
    """
    index, header = _find_header(text)
    if header is None:
        return REFUSAL_NO_HEADER
    if len(_header_tokens(header)) < 4:
        return REFUSAL_TOO_FEW_HEADER_TOKENS
    kind, kind_reason = _derive_record_kind(text, index, header)
    if kind_reason is not None:
        return kind_reason
    lines = text.splitlines()[index + 1:]
    if len(_data_rows(lines)) < _MIN_DATA_ROWS:
        return REFUSAL_TOO_FEW_DATA_ROWS
    established = _column_cuts(header, lines)
    if established is None:
        return REFUSAL_STRADDLES_CUT
    _, labels = established
    if _roles(labels, kind) is None:
        # Same distinction the survey draws: one label naming both parents
        # is a different layout (combined-father-mother-column), not a
        # missing role mapping.
        for label in labels:
            low = label.lower()
            if "father" in low and "mother" in low:
                return REFUSAL_COMBINED_FATHER_MOTHER
        return REFUSAL_ROLES_INCOMPLETE
    return None


# Two rows are provably different people when the father's name and the
# mother's maiden surname BOTH differ. One differing parent is far more
# often the same person transcribed twice ("Vollmer" / "Pollmer") than
# two families.
def _provably_different(a: _Row, b: _Row) -> bool:
    fa, fb = normalize_name(a.father), normalize_name(b.father)
    ma = normalize_name(a.mother.split(",")[0]) if a.mother else ""
    mb = normalize_name(b.mother.split(",")[0]) if b.mother else ""
    if not (fa and fb and ma and mb):
        return False
    return fa != fb and ma != mb


def _separable(a: _Row, b: _Row) -> bool:
    """Would the graph's identity guards keep these two apart? They split
    on a birth-year gap, or on any difference in birth year or birth
    place. When neither differs, both rows land on one Person and
    whichever is processed first silently decides the parentage."""
    ya = _YEAR_RE.search(a.birth_year or "")
    yb = _YEAR_RE.search(b.birth_year or "")
    if ya and yb and ya.group(1) != yb.group(1):
        return True
    pa = normalize_place(a.birth_place) if a.birth_place else None
    pb = normalize_place(b.birth_place) if b.birth_place else None
    return bool(pa and pb and pa != pb)


def _consistent_with_subject_birth(
    row: _Row, subject_birth_year: str | None, subject_birth_place: str | None,
) -> bool:
    """Could this row be the subject's OWN row, judged by the birth data
    both sides state?

    A row is excluded only when it POSITIVELY disagrees with the threaded
    subject identity on a field both sides state: a different birth year
    (``_YEAR_RE``) or a different normalized birth place
    (``normalize_place``) -- the same two comparisons ``_separable`` makes.
    A row that states no birth data is deliberately NOT excluded (a
    death-kind register row states death data only): absence of evidence
    is not a contradiction, and dropping such rows would delete the
    sibling derivation for every death register. This is the INV-02
    shape -- exclude only what the data itself keeps apart, never guess.
    """
    subject_year = _YEAR_RE.search(subject_birth_year or "")
    row_year = _YEAR_RE.search(row.birth_year or "")
    if subject_year and row_year and subject_year.group(1) != row_year.group(1):
        return False
    subject_place = normalize_place(subject_birth_place) if subject_birth_place else None
    row_place = normalize_place(row.birth_place) if row.birth_place else None
    if subject_place and row_place and subject_place != row_place:
        return False
    return True


def _positive_sibling_subject_match(
    row: _Row, subject_birth_year: str | None, subject_birth_place: str | None,
) -> bool:
    """Could this row be one of the subject's OWN register rows, judged by
    the birth data both sides state -- asked as a POSITIVE match?

    ``_consistent_with_subject_birth`` above answers the weaker question
    "does this row contradict the subject?". That is the right question
    where an absent row is merely one row among many (the subject's own
    facts, the spouse ambiguity guard), because absence of evidence is not
    a contradiction. Sibling-source selection needs the stronger question:
    a source row donates its ENTIRE Father/Mother pair to the derivation,
    so every co-child of that pair is emitted as the subject's sibling
    (M050/S03 T02). Treating a date-less birth-kind row that merely repeats
    the subject's birth place as "the subject's own row" therefore links
    the subject to a different family's children -- the cross-family
    sibling edge this task closes.

    The rule, in the order it is applied:

    * A row that states NO birth data at all keeps the absence-of-
      contradiction answer. Every death-kind register row is this shape by
      design (its when-blob is death data, so its birth fields stay None);
      excluding those would delete the sibling derivation for every death
      register. An undated birth-kind row is indistinguishable from that
      shape at the row level, so it follows the same rule.
    * A subject that states no birth data has nothing to match against, so
      every row is kept (the direct-call default, the parent-cell-only
      subject, the single-person register).
    * Otherwise the row must positively agree on every field both sides
      state: equal ``_YEAR_RE`` year, equal ``normalize_place`` place. A
      stated difference is a refusal (the same two comparisons
      ``_consistent_with_subject_birth`` makes).
    * A dated subject and a birth-kind row that states a birth place but NO
      birth year is NOT a positive match: a place alone does not identify a
      person (two same-named people routinely share a birth place), so the
      row must not hand its parent pair to the subject's derivation. This
      is the shape T02 exists for.
    * A place-only subject requires an equal normalized place: a row that
      states no place offers no positive place agreement, so it is not a
      source.
    """
    subject_year = _YEAR_RE.search(subject_birth_year or "")
    subject_place = normalize_place(subject_birth_place) if subject_birth_place else None
    if not (subject_year or subject_place):
        # Nothing to match positively against: keep today's derivation.
        return True
    if row.birth_year is None and row.birth_place is None:
        # Death-kind (or undated) row: no birth data by design, so the
        # absence of a contradiction is the strongest answer it supports.
        return _consistent_with_subject_birth(
            row, subject_birth_year, subject_birth_place,
        )
    row_year = _YEAR_RE.search(row.birth_year or "")
    row_place = normalize_place(row.birth_place) if row.birth_place else None
    if subject_year and row_year and subject_year.group(1) != row_year.group(1):
        return False
    if subject_place and row_place and subject_place != row_place:
        return False
    if subject_year and row_year is None and row_place is not None:
        # A date-less birth-kind row's place alone is not a positive
        # identity, even when it repeats the subject's place.
        return False
    if subject_place and row_place is None:
        # The subject is identified by place only, and this row states
        # none: no positive place agreement.
        return False
    return True


def _parent_pair_key(row: _Row) -> tuple[str, str] | None:
    """The (father, mother) resolved-name pair that identifies a set of
    full siblings in a register. Returns None when either parent's full
    name cannot be resolved -- an unusable father cell (R010's name-shape
    refusal or a two-word cell withheld by the surname rule) or a mother
    cell without the "Surname, Given" shape. Two rows sharing this key
    are full siblings; a row whose key is None never participates.

    Uses ``father_name()``/``mother_name()`` (the resolved full names,
    father's surname inferred from the family surname) rather than the raw
    cells, so two siblings whose cells differ only in transcription still
    collapse onto one key via ``normalize_name``, while two different
    fathers both named "Sterbweiderich" under different family surnames stay
    apart (the child's surname IS the father's in a patrilineal register).
    """
    father = row.father_name()
    mother = row.mother_name()
    if not father or not mother:
        return None
    return (normalize_name(father), normalize_name(mother))


def _parent_pair_suffix(row: _Row) -> str | None:
    """A stable identity suffix keyed by a register row's resolved
    parent pair (S02), so same-named rows that differ only in their
    Father/Mother columns split into distinct identities instead of
    fusing. None when the parent pair cannot resolve (withheld father
    cell, or a non-'Surname, Given' mother cell), so such a row never
    splits by this signal and keeps its parentage withheld (INV-03)."""
    key = _parent_pair_key(row)
    if key is None:
        return None
    father, mother = key
    return f"register-parents {father} {mother}"


@lru_cache(maxsize=1)
def _variants():
    """The spelling-variant table, read once per process rather than once
    per document -- this runs for every document the crawl reads."""
    return load_variant_table()


def _identity(given: str, surname: str) -> PersonKey:
    """Resolve a name the way the graph Mueller. Matching a register row to
    the crawl subject on raw spelling alone would miss exactly the rows
    worth having: a register writes "Kessler, Magdalene" for the woman
    the family sheets that named her call "Magdalena", and it is the
    register that carries her registered birth date."""
    return person_identity_key(given, surname, _variants())


@lru_cache(maxsize=1024)
def _identity_index(document_text: str) -> dict[PersonKey, tuple[_Row, ...]]:
    """Group a register's parsed rows by the identity key the matcher
    compares against -- the subject-independent half of the register row
    scan, built once per document text instead of once per subject who
    reads it (M011/S02 T04; D083). ``register_candidates`` below used to
    scan every parsed row for every subject
    (``matching = [r for r in rows if _identity(r.given, r.surname) ==
    want]``); a row's identity is subject-independent, and only the
    comparison against the subject's ``want`` key is subject-relative
    (INV-01) -- so the index keeps the scan and the matcher keeps the
    comparison: ``matching = list(_identity_index(document_text).get(want,
    ()))``.

    The index keys rows on the SAME ``_identity`` vocabulary, never on raw
    spellings: a register writes a subject's name with different spellings
    than the family sheets do ("Magdalene" there, "Magdalena" here), and
    ``_identity`` -- normalize + variant table via ``person_identity_key``
    -- is exactly the vocabulary that catches those rows. Keying on raw
    spelling would serve only subjects who spell their name the way the
    register does; keying on the resolved key serves the very rows this
    deliberate match exists to find.

    Rows of the same identity stay in FIRST-ENCOUNTER row order: the
    group-by appends in ``_parse_rows`` order, and dict insertion order
    preserves it, so the matching list keeps today's exact document row
    order -- the order the distinct-parentage guards and every emitted
    fact cite.

    Empty rows parse to an empty mapping. Read-only by convention like
    the sibling parse memos' returns; the values are tuples of frozen
    ``_Row`` (D-08), so nothing a reader holds can be written through.

    Keyed on the document text itself, not the document URL (D-01): the
    same URL can carry a ~1500-char snippet at one point in the crawl and
    the full document at another (``crawl.py:123``), so a URL-keyed index
    would serve a snippet's rows to a reader holding the full text, or the
    reverse -- wrong output, not a cache miss. Keying on the text makes
    that a harmless miss by construction. The large keys are cheap because
    ``crawl.document_texts`` hands back the identical string object on
    every re-read, so Python's per-object cached ``str`` hash means the
    key is hashed once per document, not once per subject (D-02). Bounded
    at ``maxsize=1024`` (D-06): the same bound and the 465-document
    measured precedent as the sibling text-keyed parse memos -- a real
    corpus saturated them at 465 entries with zero eviction, so 1024 is
    roughly double it with headroom.
    """
    grouped: dict[PersonKey, list[_Row]] = {}
    for row in _parse_rows(document_text):
        grouped.setdefault(_identity(row.given, row.surname), []).append(row)
    return {key: tuple(rows) for key, rows in grouped.items()}


@lru_cache(maxsize=1024)
def _relationship_index(document_text: str):
    """Per-document, subject-independent index of the sibling and spouse
    relationships the register's shared Father/Mother cells state (R083).

    Built once per document text instead of once per subject -- the same
    D-01/D-02 memoization rationale as ``_identity_index`` next to which it
    lives. The subject-relative half of sibling/spouse emission is only the
    comparison against the subject's ``want`` key; everything this index
    computes (each row's parent pair, each row's father/mother identity) is
    a property of the document itself, so it is scanned once, not once per
    subject (INV-01 is preserved: this index DERIVES candidate pairs, it
    does not choose which subject they attach to -- ``register_candidates``
    below does that against ``want``).

    Returns ``(siblings, spouses_exact, spouses_variant)``:

    * ``siblings`` maps a parent-pair key (the resolved father+mother
      names) to the ``(identity_key, _Row)`` of every row sharing that
      pair -- all of them full siblings.
    * ``spouses_exact`` maps a parent's EXACT normalized full name
      (``normalize_name`` of the resolved name -- no variant-table
      folding) to a set of ``(other_parent_full_name, child _Row)``, one
      couple per child row. This is the first-class lookup: two spellings
      that only the variant table links (Christine/Christiana) stay
      apart here, so a parent cell may not silently become the other
      person's spouse.
    * ``spouses_variant`` maps the same couples by the variant-folded
      identity key ``_identity`` uses for row matching. It is the
      FALLBACK lookup: ``register_candidates`` consults it only when the
      exact lookup finds nothing for the subject, and every candidate it
      yields is tagged ``parent_match_mode="variant"`` so the crawl
      requires corroboration before admitting the edge (M050/S04).

    The variant identities are computed with the same ``_identity``
    vocabulary as the row index (variant-table resolution, never raw
    spelling), so a subject still has a chance to match a father/mother
    cell through the spelling variants that match a register row -- but
    only as a corroborated fallback, never as the default.
    """
    from .extraction import split_full_name  # circular at module scope

    siblings: dict[tuple[str, str], list[tuple[PersonKey, _Row]]] = {}
    spouses_exact: dict[str, set[tuple[str, _Row]]] = {}
    spouses_variant: dict[PersonKey, set[tuple[str, _Row]]] = {}
    for key, key_rows in _identity_index(document_text).items():
        for row in key_rows:
            pair_key = _parent_pair_key(row)
            if pair_key is not None:
                siblings.setdefault(pair_key, []).append((key, row))
            father = row.father_name()
            mother = row.mother_name()
            if father and mother:
                father_key = _identity(*split_full_name(father))
                mother_key = _identity(*split_full_name(mother))
                # Two columns resolving to the same person do not state a
                # couple between two people.  Withhold the malformed pair
                # rather than manufacturing a self-spouse candidate.
                if father_key != mother_key:
                    # The exact keys stay as written (normalize only):
                    # Christine and Christiana are distinct people here
                    # unless the variant fallback (below) earns the edge
                    # with corroboration.
                    spouses_exact.setdefault(normalize_name(father), set()).add((mother, row))
                    spouses_exact.setdefault(normalize_name(mother), set()).add((father, row))
                    spouses_variant.setdefault(father_key, set()).add((mother, row))
                    spouses_variant.setdefault(mother_key, set()).add((father, row))
    return siblings, spouses_exact, spouses_variant


def register_candidates(
    document_text: str,
    subject_given: str,
    subject_surname: str,
    document_url: str,
    *,
    subject_birth_year: str | None = None,
    subject_birth_place: str | None = None,
):
    """Facts about the crawl subject from a columnar register document.

    Returns the same ``FamilySheetResult`` shape the family-sheet parser
    produces, so nothing downstream needs to know where a fact came from.

    ``subject_birth_year``/``subject_birth_place`` are the subject's
    already-resolved birth data, threaded from ``crawl.process_search_hit``
    via ``extraction.extract_relatives`` (M037/S01). They default to None
    so every direct call site keeps today's behaviour; when present they
    scope the sibling derivation to the subject's own rows (see the
    derivation below). When a name still covers more than one parent pair
    after that scoping -- including the no-birth-data case -- the sibling
    derivation is withheld instead of unioning the pairs (M042/S03, A1).
    """
    from .extraction import (  # circular at module scope
        FamilySheetResult, MarriageFact, ParentChildFact, PersonFact,
        _collapse_record_birth_values, _context_key, _record_context_birth_data,
        split_full_name,
    )

    result = FamilySheetResult()
    if not document_text:
        return result

    # MARR (marriage register): one marriage per row between a groom and a
    # bride, each a full "Surname, Given" name stated outright. A MARR
    # document carries no Father+Mother header, so _parse_rows returns []
    # for it and the REG-FM path below would refuse it; the two families
    # never overlap (no register names all four roles). Subject-relative
    # emission (INV-01): a MarriageFact is emitted only when the subject is
    # the groom or the bride -- the same rule the family-sheet path applies,
    # so a whole marriage register is not replayed as one marriage per
    # visiting subject. Matching goes through the variant table (_identity),
    # exactly like the REG-FM subject match, so a register that spells a
    # spouse differently than the family sheets still links the marriage to
    # the right person. Neither spouse carries birth data (a marriage row
    # states only the event), so the birth/context fields stay None and
    # crawl.py resolves each side by name alone.
    marr_rows = _parse_marr_rows(document_text)
    if marr_rows:
        want = _identity(subject_given, subject_surname)
        for row in marr_rows:
            groom_given, groom_surname = split_full_name(row.groom)
            bride_given, bride_surname = split_full_name(row.bride)
            if want not in (
                _identity(groom_given, groom_surname),
                _identity(bride_given, bride_surname),
            ):
                continue
            # R036: the matched row is the evidence for the marriage fact --
            # carried as the evidence_snippet the marriage's FactSource
            # cites, exactly as the family-sheet path carries its block
            # snippet, so the exported marriage provenance resolves to the
            # row verbatim.
            result.marriages.append(MarriageFact(
                spouse_a=row.groom,
                spouse_b=row.bride,
                marriage_year=row.marriage_year,
                marriage_place=row.marriage_place,
                document_url=document_url,
                evidence_snippet=row.raw[:400],
            ))
        return result

    # REG-P (single "Parents" column): one event per row, father and
    # mother packed into one free-text cell. A REG-P document carries no
    # Father+Mother header, so _parse_rows returns [] for it (refused as
    # no-header below) and the two families never overlap (no register
    # names all three role sets). Subject-relative emission (INV-01): the
    # subject is the child named in the name column, and only the
    # subject's own row emits parent-child facts -- matching goes through
    # the variant table (_identity), exactly like the REG-FM subject
    # match. The father's surname is implied by the family and is only
    # emitted for a single-word father cell (marked with a distinguishing
    # note); a two-word father cell emits nothing (INV-02). The mother's
    # maiden surname is stated outright, so nothing is inferred for her.
    reg_p_rows = _parse_reg_p_rows(document_text)
    if reg_p_rows:
        want = _identity(subject_given, subject_surname)
        for row in reg_p_rows:
            if _identity(row.given, row.surname) != want:
                continue
            full_name = f"{row.given} {row.surname}"
            # R015: the register row IS the evidence for the vital fields
            # it states -- birth for birth-/baptism-kind rows, death for
            # death-kind ones (T03); each supplied field cites the row's
            # own raw line.
            subject_evidence = {
                field_name: row.raw
                for field_name in ("birth_year", "birth_place", "death_year", "death_place")
                if getattr(row, field_name)
            }
            result.person_facts.append(PersonFact(
                full_name, row.birth_year, row.birth_place, row.death_year, row.death_place,
                None, None, True,
                document_url=document_url, evidence=subject_evidence,
            ))
            for parent_name, inferred in (
                (row.father_name(), True), (row.mother_name(), False),
            ):
                if not parent_name:
                    continue
                # R-snip: the evidence snippet stays a plain substring of
                # the document text -- the inference marker is display-only
                # provenance and rides separately (evidence_note), so the
                # explorer and every snippet consumer can match the row
                # verbatim against what was stored.
                evidence = row.raw[:400]
                evidence_note = (
                    "(father's surname inferred from the family surname)"
                    if inferred else ""
                )
                # M042/S04: the row states this child's other parent in
                # the opposite column -- the record's own parent pair.
                other_parent_name = row.mother_name() if inferred else row.father_name()
                result.parent_child_facts.append(ParentChildFact(
                    parent_name, full_name, document_url, evidence,
                    child_birth_year=row.birth_year, child_birth_place=row.birth_place,
                    evidence_note=evidence_note,
                    co_parent_name=other_parent_name or None,
                    # R089: the parent is named only by a Father/Mother
                    # column -- the register parent-cell class.
                    parent_cell_only=True,
                    # M050/S04 T04: the column states the parent's sex and
                    # the origin tag arms the crawl's couple-first mother
                    # rule (this row's two cells are read independently).
                    parent_sex="M" if inferred else "F",
                    parent_cell_origin="register",
                ))
        return result

    rows = _parse_rows(document_text)
    if not rows:
        reason = _refusal_reason(document_text)
        if reason:
            logger.debug("register refused (%s): %s", reason, document_url)
        return result

    # T03 item 3: register rows joined T01's record-context map -- the
    # builder feeds birth-kind register rows' stated (name, birth_year,
    # birth_place) into the same document-level map (death-kind rows state
    # no birth data of their own and feed nothing). Every mention this
    # document emits whose own row states no birth data -- a death-kind row
    # is always one -- resolves its identity against the collapse of what
    # the record states for its name.
    _ctx_blocks, document_map = _record_context_birth_data(document_text)

    def _record_context(given: str, surname: str) -> tuple[str | None, str | None]:
        key = _context_key(given, surname)
        if key is None:
            return (None, None)
        values = document_map.get(key)
        if not values:
            return (None, None)
        return _collapse_record_birth_values(values) or (None, None)

    want = _identity(subject_given, subject_surname)
    # T04: the per-row identity scan is subject-independent -- it moved
    # into the shared per-document identity index above, keyed on the
    # same _identity vocabulary and in the same first-encounter row order
    # this list comprehension used to yield. Only the lookup against
    # ``want`` stays subject-relative here (INV-01); ``rows`` above is
    # still fetched (and its empty path still logs the per-visit refusal
    # DEBUG line) exactly as before.
    matching = list(_identity_index(document_text).get(want, ()))
    # A subject with no register NAME row may still appear in a child's
    # Father/Mother cell.  Do not return early: the row-relative loops below
    # naturally emit no person/parent facts for an empty match, while the
    # spouse derivation must still get its chance to read the parent cells.

    # Every distinct person this one name covers in this document.
    distinct: list[_Row] = []
    for row in matching:
        if all(_provably_different(row, seen) for seen in distinct):
            distinct.append(row)

    # If any two of them would land on the same Person node, asserting
    # either parentage means asserting whichever the document happens to
    # list first. Measured over the cached corpus this is 12.8% of pairs
    # that share a name -- so the row's own facts are still recorded, and
    # only the parentage is withheld.
    unseparable = any(
        not _separable(distinct[i], distinct[j])
        for i in range(len(distinct)) for j in range(i + 1, len(distinct))
    )

    # S02: split only when the rows ARE provably different but NOT
    # birth-separable, and at least two distinct resolved parent pairs
    # exist. The register's Father/Mother columns then become the
    # distinguishing signal that keeps four same-named deceased women
    # apart instead of fusing them (death-year conflict is deliberately
    # not a split signal -- D134).
    split_by_parents = (
        unseparable
        and len({_parent_pair_key(r) for r in matching if _parent_pair_key(r) is not None}) >= 2
    )

    non_name_father_count = 0
    for row in matching:
        full_name = f"{row.given} {row.surname}"
        # R015: the register row IS the evidence for the vital fields it
        # states -- birth for birth-/baptism-kind rows, death for death-kind
        # ones (T03); each supplied field cites the row's own raw line.
        subject_evidence = {
            field_name: row.raw
            for field_name in ("birth_year", "birth_place", "death_year", "death_place")
            if getattr(row, field_name)
        }
        # T03 item 2/3: a death-kind row states no birth data of its own
        # (its when-blob is death data), so its mention is data-less for
        # identity routing and takes the record context the same record
        # states for this name. An undated birth-kind row is the same shape.
        ctx_year, ctx_place = (None, None)
        if row.birth_year is None and row.birth_place is None:
            ctx_year, ctx_place = _record_context(row.given, row.surname)
        suffix = _parent_pair_suffix(row) if split_by_parents else None
        result.person_facts.append(PersonFact(
            full_name, row.birth_year, row.birth_place, row.death_year, row.death_place,
            None, suffix, True,
            document_url=document_url, evidence=subject_evidence,
            context_birth_year=ctx_year, context_birth_place=ctx_place,
        ))
        if split_by_parents:
            if suffix is None:
                continue   # cannot split this row by parent pair; withhold parentage
        elif unseparable:
            continue       # unchanged pre-S02 behaviour
        # The sex is a property of WHICH labelled column produced the name
        # (D-14), never of the name text: a conventionally female given
        # name in the Father column still names a father. It is attached
        # here, where the PersonFact is built -- never on the shared
        # memoized ``_Row``, which is frozen precisely so one subject's
        # reading cannot leak into another's.
        father = row.father_name()
        if row.father.strip() and not _father_cell_is_name(row.father):
            # R010: the cell held content but is not a name at all (digit
            # artefact, dotted abbreviation). A two-word cell withheld by
            # the surname rule is name-shaped and is deliberately NOT
            # counted here -- that refusal is ambiguity, not non-name
            # content, and the INFO line below must say which it saw.
            non_name_father_count += 1
        for parent_name, sex, inferred in (
            (father, "M", True), (row.mother_name(), "F", False),
        ):
            if not parent_name:
                continue
            # R-snip: the evidence snippet stays a plain substring of the
            # document text -- the inference marker is display-only
            # provenance and rides separately (evidence_note), so the
            # explorer and every snippet consumer can match the row
            # verbatim against what was stored.
            evidence = row.raw[:400]
            evidence_note = (
                "(father's surname inferred from the family surname)"
                if inferred and len(row.father.split()) == 1 else ""
            )
            result.parent_child_facts.append(ParentChildFact(
                parent_name, full_name, document_url, evidence,
                child_birth_year=row.birth_year, child_birth_place=row.birth_place,
                evidence_note=evidence_note,
                # S02: the child side routes to the same parent-pair-split
                # identity as the row's own PersonFact above.
                child_identity_suffix=suffix,
                # T03: the child side IS this row's own mention, so a row
                # that states no birth data (death-kind or undated) takes
                # the same record context here. The parent side
                # deliberately takes none: the register has no block
                # geometry to exclude its own same-named rows with (the
                # sheet path's collision exclusion), so feeding parent
                # cells would let a row named after its own father steal
                # the father's identity -- the poison class this slice
                # eliminates.
                child_context_birth_year=ctx_year, child_context_birth_place=ctx_place,
                # M042/S04: the row's opposite column names this child's
                # other parent -- the record's own parent pair, used to
                # split a fused child by the pair instead of dropping the
                # third-parent edge.
                co_parent_name=(row.mother_name() or None) if inferred else (row.father_name() or None),
                # R089: the parent is named only by a Father/Mother column
                # -- the register parent-cell class.
                parent_cell_only=True,
                # M050/S04 T04: the column states the parent's sex and the
                # origin tag arms the crawl's couple-first mother rule.
                parent_sex=sex,
                parent_cell_origin="register",
            ))
            # The parent becomes a named individual in their own right, so
            # graph.families() can fill its HUSB/WIFE slots from the sex
            # the register itself stated (R004) instead of leaving every
            # register-sourced parent pair unresolved. The row carries no
            # birth data for the parent -- the register's columns describe
            # the child's event -- so the fact carries none either; and
            # is_subject stays False so the crawl's subject-birth-data
            # reconciliation (crawl.py) is untouched.
            # R015: the row is also the evidence for the column-stated sex
            # (D-14/D-16: sex comes from the labelled column, never the
            # name text), so the fact cites the same row -- plus the same
            # inference marker the ParentChildFact above carries, when one
            # applies -- now as the display-only evidence note, never as
            # part of the matched snippet (R-snip). Strings are copied out
            # of the frozen, memoized _Row; nothing is written to it.
            result.person_facts.append(PersonFact(
                raw_name=parent_name, sex=sex, document_url=document_url,
                evidence={"sex": evidence},
                evidence_notes={"sex": evidence_note} if evidence_note else {},
            ))

    if non_name_father_count:
        logger.info(
            "register withheld %d father edge(s) (%s): %s",
            non_name_father_count, REFUSAL_NON_NAME_FATHER, document_url,
        )

    # --- Sibling and spouse derivation (R083) ------------------------------
    # The register's Father/Mother columns state two relationship edges the
    # name-cell loop above never emits, and which R083 needs so a
    # missing-person recall can close against a stored edge between two
    # already-present people:
    #
    #   * sibling -- two rows sharing the same resolved father AND mother
    #     are full siblings. The subject's own row names its parents; every
    #     OTHER row sharing that parent pair is a sibling of the subject.
    #   * spouse -- the father and mother a row names are a couple. When
    #     the SUBJECT appears as a parent cell (father or mother) in some
    #     row, the other parent is the subject's spouse.
    #
    # Both are emitted as RelationCandidates so crawl.py's relatives loop
    # stores them through the ordinary sanity/structural gates (INV-03: a
    # rejected edge keeps the person with a note, never drops the node).
    # INV-01 holds: only edges involving the SUBJECT are derived -- a
    # sibling edge between two non-subject people, or a spouse edge between
    # two non-subject parents, is never emitted from this subject's visit
    # (each such person derives its own edges on its own visit). The
    # candidate pairs themselves come from the per-document
    # ``_relationship_index`` (subject-independent, memoized); the only
    # subject-relative steps here are the comparison against ``want`` and,
    # for siblings, the birth-data scoping of which matching rows are the
    # subject's own (M037/S01) plus the one-parent-pair ambiguity refusal
    # (M042/S03, A1).

    siblings, spouses_exact, spouses_variant = _relationship_index(document_text)

    # M050/S04: EXACT normalized name first (no variant-table folding), so a
    # Christine cell never silently becomes Christiana's spouse. Only when the
    # exact lookup finds nothing does the variant map get a chance -- and
    # every couple it yields is tagged "variant" with the row's other parent
    # so crawl.py requires corroboration before admitting the edge. The
    # couples drive BOTH the spouse and the child derivation below.
    exact_want = normalize_name(f"{subject_given} {subject_surname}")
    subject_couples = spouses_exact.get(exact_want, ())
    parent_match_mode = "exact"
    if not subject_couples:
        subject_couples = spouses_variant.get(want, ())
        parent_match_mode = "variant" if subject_couples else None

    # Siblings: the subject's own rows name its parent pair; every other row
    # sharing that pair is a full sibling of the subject. Sorted by parent
    # pair and then by document row order so the candidate list is
    # byte-deterministic across processes (Python string hashing is
    # randomized, so a bare set iteration would not be).
    subject_birth_known = bool(subject_birth_year or subject_birth_place)
    # Sibling sources: the subject's OWN name rows, judged by the birth data
    # both sides state.
    #
    # M037/S01 restricted this to the parent pairs of rows the subject's
    # birth data does not positively contradict. M050/S03 (T02) strengthens
    # it to a POSITIVE match, because a source row donates its WHOLE parent
    # pair to the derivation -- every co-child of that pair is emitted as a
    # sibling. A date-less birth-kind row that states only a birth place
    # used to pass the consistency test on a matching place alone and hand
    # its own family to the subject's derivation (the cross-family sibling
    # edge). ``_positive_sibling_subject_match`` keeps the old
    # absence-of-contradiction answer for a row stating no birth data at all
    # (every death-kind row: death registers state no birth data by design)
    # and for a subject stating none (the direct-call default, the
    # parent-cell-only subject whose ``matching`` is empty, the
    # single-person register).
    sibling_sources = [
        row for row in matching
        if _positive_sibling_subject_match(
            row, subject_birth_year, subject_birth_place,
        )
    ]
    if matching and subject_birth_known and not sibling_sources:
        # Every same-name row is separated from the subject by its own birth
        # data, so no row is the subject's own and no parent pair can be
        # attributed to it: derive no sibling edges and name the reason
        # (INV-02: a withheld edge, never a wrong one).
        logger.debug(
            "register withheld sibling derivation for %d same-name row(s) (%s): %s",
            len(matching), REFUSAL_NO_SIBLING_SOURCE, document_url,
        )
    sibling_keys = {k for r in sibling_sources if (k := _parent_pair_key(r))}
    # M042/S03 (A1): a name that still covers rows from more than one parent
    # pair cannot be attributed to any one of those pairs. Unioning their
    # siblings -- the pre-S03 shape -- linked the subject to every family's
    # co-children (the cross-family sibling edge). A single pair is
    # unambiguous and keeps today's derivation; two or more are withheld
    # rather than guessed (INV-02: a withheld edge, never a wrong one),
    # following the M037 spouse refuse-and-log precedent below. Withheld
    # pairs cover both the no-birth-data residual and the case where the
    # threaded birth data positively disagrees with all but several rows.
    if len(sibling_keys) > 1:
        withheld = {
            normalize_name(f"{row.given} {row.surname}")
            for pair_key in sibling_keys
            for key, row in siblings.get(pair_key, ())
            if key != want
        }
        if withheld:
            logger.debug(
                "register withheld %d sibling candidate(s) (%s): %s",
                len(withheld), REFUSAL_AMBIGUOUS_SAME_NAME_SIBLING, document_url,
            )
        sibling_keys = set()
    if sibling_keys:
        # The dedup key carries the sibling row's own birth data -- mirrors
        # the M026 family-sheet sibling precedent -- so two same-named
        # siblings (distinct birth years) are not collapsed before identity
        # resolution can split them by birth data (INV-02).
        seen_siblings: set[tuple[str, str | None, str | None]] = set()
        for pair_key in sorted(sibling_keys):
            for key, row in siblings.get(pair_key, ()):
                if key == want:
                    continue  # the subject's own row -- never a self-sibling edge
                sibling_name = f"{row.given} {row.surname}"
                dedup_key = (normalize_name(sibling_name), row.birth_year, row.birth_place)
                if dedup_key in seen_siblings:
                    continue
                seen_siblings.add(dedup_key)
                # M050/S03: a date-less sibling row's birth place alone is
                # not a positive identity; the resolved parent pair is the
                # stable signal, and it is handed to identity resolution
                # explicitly instead of letting the row fall onto the
                # same-named default node. A dated row leaves both fields
                # None so the existing birth-data path runs unchanged.
                sibling_identity_suffix = (
                    _parent_pair_suffix(row) if row.birth_year is None else None
                )
                result.candidates.append(RelationCandidate(
                    raw_name=sibling_name,
                    relation_type="sibling",
                    role="subject-is-sibling",
                    confidence=0.85,
                    pattern_name="register_sibling",
                    evidence_snippet=row.raw[:400],
                    document_url=document_url,
                    birth_year=row.birth_year,
                    birth_place=row.birth_place,
                    identity_suffix=sibling_identity_suffix,
                    identity_source=(
                        "parent-pair" if sibling_identity_suffix else None
                    ),
                ))

    # Spouse: when the subject appears as a parent cell in a row, the other
    # parent is the subject's spouse. Deduped by normalized name (a couple
    # appears once per child row, so one pair yields one candidate); the
    # candidate and its evidence row are chosen deterministically (sorted by
    # name then row text) so the output is byte-stable across processes.
    #
    # M037/S01 (T02): scope the derivation to the subject's own identity. A
    # Father/Mother cell states no birth data, so when the register carries
    # two or more DISTINCT same-named identities (the ``_provably_different``
    # partition of ``matching`` above), every couple whose parent cell
    # resolves to this name may belong to the OTHER person -- emitting them
    # all would link the subject to the other same-named person's spouse.
    # Because a parent cell cannot be attributed by birth data, the
    # derivation is WITHHELD for that name rather than guessed (INV-02: a
    # withheld edge, never a wrong one; INV-03 keeps the person and every
    # other derived edge). This holds even when the threaded subject birth
    # data narrows the name rows to one identity: the parent cells state no
    # birth data, so the ambiguity they create is untouched by that
    # narrowing. An unambiguous subject -- a single same-named row, or the
    # parent-cell-only appearance whose ``matching`` (and ``distinct``) is
    # empty -- keeps today's derivation exactly.
    #
    # ``distinct`` collapses rows that are not ``_provably_different``, so the
    # threaded birth data contributes a second identity signal: a same-named
    # row the subject's data positively contradicts sits alongside one it does
    # not, which is two identities the parent cells could name even though the
    # parent-pair partition counted one. When the birth data positively
    # disagrees with all but one of the matching rows, the derivation is
    # withheld for the same reason. When the birth data contradicts EVERY
    # matching row, the subject simply has no name row in this document -- a
    # legitimate parent-cell-only appearance -- so today's derivation is kept
    # (that is the M022/S06 shape, MEM418).
    #
    # M050/S04: ``subject_couples`` above already applied the exact-first /
    # variant-fallback lookup, so this guard sees at most the couples of ONE
    # spelling family; a variant couple is tagged and left to crawl.py's
    # corroboration gate instead of being admitted here.
    if subject_birth_known:
        consistent_rows = sum(
            1 for row in matching
            if _consistent_with_subject_birth(
                row, subject_birth_year, subject_birth_place,
            )
        )
        birth_data_separates = 0 < consistent_rows < len(matching)
    else:
        birth_data_separates = False
    if (len(distinct) >= 2 or birth_data_separates) and subject_couples:
        logger.debug(
            "register withheld %d spouse candidate(s) (%s): %s",
            len({normalize_name(name) for name, _row in subject_couples}),
            REFUSAL_AMBIGUOUS_SAME_NAME_SPOUSE, document_url,
        )
    else:
        seen_spouses: set[str] = set()
        for raw_name, child_row in sorted(
            subject_couples, key=lambda t: (normalize_name(t[0]), t[1].raw)
        ):
            dedup_key = normalize_name(raw_name)
            if dedup_key in seen_spouses:
                continue
            seen_spouses.add(dedup_key)
            result.candidates.append(RelationCandidate(
                raw_name=raw_name,
                relation_type="spouse",
                role="subject-is-spouse",
                confidence=0.85,
                pattern_name="register_spouse",
                evidence_snippet=child_row.raw[:400],
                document_url=document_url,
                register_child_birth_year=child_row.birth_year,
                parent_match_mode=parent_match_mode,
                co_parent_name=raw_name if parent_match_mode == "variant" else None,
            ))

    # Child: the same ``subject_couples`` couples already pair each parent
    # with the row's child -- its ``child_row`` is the row's NAME cell (the
    # child), which the spouse derivation above drops. When the subject is the
    # parent named in that row, the name cell names the subject's child, so
    # emit it as a parent-child candidate and let crawl.py mint and enqueue
    # it for its own search. This is the parent->child direction R083's
    # sibling/spouse derivation stops short of (M036).
    #
    # Role direction reuses "subject-is-parent-list" (already in
    # graph._SUBJECT_IS_PARENT_ROLES), so build_relationship maps it to
    # subject=parent / relative=child -- no new role, no graph.py or
    # review_harness.py change. Sorted by child name then row text so the
    # candidate order is byte-deterministic across processes (Python set
    # iteration is hash-randomized), matching the sibling/spouse loops.
    # The child derivation is deliberately NOT scoped by the T02 ambiguity
    # guard: it is a separate derivation with its own plan (M036), and the
    # ambiguous parent-cell case still names the row's child cell exactly.
    seen_children: set[tuple[str, str | None, str | None]] = set()
    for _other_parent, child_row in sorted(
        subject_couples,
        key=lambda t: (normalize_name(f"{t[1].given} {t[1].surname}"), t[1].raw),
    ):
        child_name = f"{child_row.given} {child_row.surname}"
        if _identity(child_row.given, child_row.surname) == want:
            # A "junior" named for the subject, whose row also names the
            # subject as a parent, must not derive a self-parent-child
            # edge -- same guard as the sibling loop's ``key == want`` skip.
            continue
        # The dedup key carries the child row's own birth data (the
        # register_sibling precedent), so byte-identical child rows do not
        # double-emit while two same-named children with distinct birth
        # years both survive for identity resolution (INV-02).
        dedup_key = (normalize_name(child_name), child_row.birth_year, child_row.birth_place)
        if dedup_key in seen_children:
            continue
        seen_children.add(dedup_key)
        # M050/S03: the same rule as register_sibling, keyed off the CHILD
        # row (the row whose name cell this candidate is). A date-less
        # child row carries the parent pair as its explicit endpoint
        # identity so it cannot attach to a same-named family-sheet child;
        # a dated row leaves both fields None for the birth-data path.
        child_identity_suffix = (
            _parent_pair_suffix(child_row) if child_row.birth_year is None else None
        )
        result.candidates.append(RelationCandidate(
            raw_name=child_name,
            relation_type="parent-child",
            role="subject-is-parent-list",
            confidence=0.85,
            pattern_name="register_child",
            evidence_snippet=child_row.raw[:400],
            document_url=document_url,
            birth_year=child_row.birth_year,
            birth_place=child_row.birth_place,
            identity_suffix=child_identity_suffix,
            identity_source="parent-pair" if child_identity_suffix else None,
            parent_match_mode=parent_match_mode,
            co_parent_name=_other_parent if parent_match_mode == "variant" else None,
        ))

    return result
