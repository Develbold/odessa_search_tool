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
from typing import Literal

from .models import RelationCandidate, RelationType
from .normalization import normalize_name
from .parsing import split_paragraphs

PatternKind = Literal["relative", "self_alias"]

_NAME_GROUP = r"([A-ZÀ-Ý][\wÀ-ÿ'.-]+(?:\s+[A-ZÀ-Ý][\wÀ-ÿ'.-]+){0,3})"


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

_LIST_SPLIT_RE = re.compile(r"\s*(?:,|;|\band\b|\bund\b|&)\s*")

_MAX_NAME_WORDS = 5
_MAX_NAME_LEN = 60
_NOT_A_NAME = {"no entry", "unknown", "n/a", "none", "?"}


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

    return result
