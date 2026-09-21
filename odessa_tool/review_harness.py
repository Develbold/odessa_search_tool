"""Offline replay harness for the review verdict corpus (S04, D039).

For every live verdict in the ``<base>_review_verdicts.jsonl`` sidecar
(S03), this module answers one question against the current extraction
engine: *does the engine still derive this exact fact from the raw
response text the review export stored?*  The verdicts become a
regression corpus: ``still_derived`` means the engine still produces the
exact wrong fact (the refinement has not reached it), ``fixed`` means
the engine no longer produces it, and the honest ``unreplayable``
statuses cover the cases where no replay could honestly answer.

Honest scope (D039):

- The harness replays the *extraction layer only*.  It re-runs
  ``extraction.extract_relatives`` over the export's stored text with
  every exported person as extraction subject and diffs the values that
  fall out against each recorded verdict.  The sanity, structural-
  integrity and identity-suffix layers are NOT replayed: they need
  whole-graph state (already-recorded birth data, node splits, edge
  history) that a per-document replay does not have.  A relationship
  that the engine still derives but that sanity would reject is
  therefore reported ``still_derived`` -- the harness answers "still
  derived", never "still linked".
- Ties resolve conservative: when the exported fact could match more
  than one replayed derivation (same-named people, the same pair seen
  in several documents), the classification favours ``still_derived``.
  An incorrect verdict only leaves the corpus when the engine provably
  no longer derives that exact value from ANY stored document; a
  correct verdict only earns the ``no-longer-derived`` regression flag
  when the engine provably no longer derives it anywhere.
- Matching is exact (INV-02: no similarity measures, ever): person
  facts by ``person_identity_key`` + field + value; marriages by sorted
  identity-key pair + field + value; relationship facts by type +
  evidence pattern + endpoint keys (ordered for parent-child, per
  ``graph.build_relationship``'s direction rule).  A partially-named
  person (D-08: a key missing either part) can never match, so its
  verdicts are honestly ``unreplayable`` -- never claimed fixed.
- Annotation-only: the module reads the export and the verdict sidecar
  and writes nothing anywhere -- no file, no log, no socket, no
  subprocess.  The report is returned as a value; the CLI (T02) prints
  it to stdout.  ``review_verdicts`` stays the only review-stack
  dependency: the HTTP-serving explorer layer is never imported.

The replay calls ``extraction.extract_relatives`` through the module
namespace (``extraction.extract_relatives(...)``), so refinements in
``extraction.py``/``registers.py`` -- and test monkeypatches at
``odessa_tool.extraction.*`` or ``odessa_tool.registers.register_
candidates`` -- are picked up with zero harness changes
(``extract_relatives`` imports ``register_candidates`` at call time).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import extraction
from . import review_verdicts
from .extraction import split_full_name
from .normalization import load_variant_table, person_identity_key

REPORT_SCHEMA_VERSION = 1

# The five case statuses.  The must-have vocabulary, verbatim.
STATUS_STILL_DERIVED = "still_derived"
STATUS_FIXED = "fixed"
STATUS_UNREPLAYABLE = "unreplayable"
STATUS_NO_LONGER_DERIVED = "no-longer-derived"
STATUS_UNKNOWN_FACT = "unknown-fact"

# Why a case could not be replayed honestly.  A case is only ever called
# unreplayable when the stored evidence cannot answer the question --
# never as a synonym for "the engine disagrees".
REASON_NO_SOURCE = "no recorded source"
REASON_ABSENT_TEXT = "cited without stored text"
REASON_TRUNCATED = "stored text truncated"
REASON_PARTIAL_NAME = "partial name"
REASON_SANITY = "sanity warning: not an extraction fact (the harness replays extraction only)"

# The verdict values classify() accepts; anything else is store drift
# (the real VerdictStore API cannot produce it) and is skipped with a
# stderr warning rather than misreported.
_CLASSIFIABLE_VERDICTS = frozenset({"correct", "incorrect"})

# The person vital fields one index fact object is exported per, and the
# marriage fields -- identical to review_export.py's own lists.
_PERSON_FACT_FIELDS = ("birth_year", "birth_place", "death_year", "death_place", "sex")
_MARRIAGE_FACT_FIELDS = ("marriage_year", "marriage_place")

# Mirror of graph.build_relationship's role buckets (graph.py): which
# RelationCandidate role makes the *captured* relative the parent.  The
# harness deliberately does not import graph.py (the whole graph surface
# plus networkx come with it), so the sets are restated here; a
# dedicated test pins them against graph's own constants so the two
# cannot drift apart silently.
_SUBJECT_IS_CHILD_ROLES = frozenset({"subject-is-child", "father-is-object", "mother-is-object"})
_SUBJECT_IS_PARENT_ROLES = frozenset({"subject-is-parent-list"})

# A schema_version 1 index holds exactly these relationship types -- the
# same bucket check the explorer's adjacency builder enforces.
_RELATIONSHIP_TYPES = frozenset({"parent-child", "spouse", "sibling"})


# ----------------------------------------------------------------------
# Loader
# ----------------------------------------------------------------------


class DocumentStore:
    """The export's documents store, read lazily, url-keyed.

    ``kind=absent`` entries hold no file (there is nothing honest to
    put in one) and answer ``None`` for text; ``document`` and
    ``snippet`` entries read their store file the first time their text
    is needed and cache it.  Nothing is ever written.
    """

    def __init__(self, entries: list[dict], documents_dir: Path) -> None:
        self._entries: dict[str, dict] = {
            entry["url"]: entry for entry in entries if isinstance(entry, dict) and entry.get("url")
        }
        self._documents_dir = documents_dir
        self._text_cache: dict[str, str | None] = {}

    def entry(self, url: str) -> dict | None:
        return self._entries.get(url)

    def kind(self, url: str) -> str | None:
        """The store kind for a cited url, or None when the index does
        not list the url at all (drift between a fact's citation and the
        documents store -- replayed as if absent, honestly)."""
        entry = self._entries.get(url)
        return entry.get("kind") if entry else None

    def truncated(self, url: str) -> bool:
        entry = self._entries.get(url)
        return bool(entry.get("truncated")) if entry else False

    def text(self, url: str) -> str | None:
        """The stored response text for a url, read from its store file
        on first access.  None for kind=absent entries, urls the store
        does not list, or an unreadable file -- all honest gaps, never
        guessed text."""
        if url in self._text_cache:
            return self._text_cache[url]
        entry = self._entries.get(url)
        text: str | None = None
        if entry and entry.get("kind") in ("document", "snippet") and entry.get("document"):
            try:
                payload = json.loads(
                    (self._documents_dir / entry["document"]).read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError):
                text = None  # a store file that vanished or rotted: honest gap
            else:
                raw = payload.get("text")
                text = raw if isinstance(raw, str) else None
        self._text_cache[url] = text
        return text

    def stored_urls(self) -> list[str]:
        """Every url whose stored text can be replayed (kind document or
        snippet), sorted for determinism."""
        return sorted(
            url for url, entry in self._entries.items()
            if entry.get("kind") in ("document", "snippet")
        )


@dataclass
class FactEntry:
    """One verdict-able fact: its id, which kind of index item owns it,
    the fact object itself, and that owner entry."""

    fact_id: str
    kind: str  # "person" | "relationship" | "marriage" -- from the INDEX
    entry: dict
    owner: dict


@dataclass
class ReviewExport:
    """One loaded review export plus the lookups the replay needs."""

    index_path: Path
    documents_dir: Path
    index: dict
    people_by_id: dict[str, dict]
    person_keys: dict[str, object]  # person id -> PersonKey (D-08 aware)
    facts_by_id: dict[str, FactEntry]
    documents: DocumentStore
    variant_table: object


def load_review_export(index_path: Path | str) -> ReviewExport:
    """Load and validate one review index -- loudly, mirroring the
    explorer's ``ReviewSession.load``.

    A missing or unreadable file raises OSError naming the file; a
    corrupt, non-object or future-schema index raises ValueError naming
    the file, exactly like the explorer's loader.  A relationship or
    marriage entry that references a person the index does not list is
    the same loud ValueError (the explorer's adjacency builder refuses
    those too).  The documents dir resolves as the bare sibling name the
    index carries; when the index lists stored documents but that
    directory is missing, the loader refuses loudly as well (a moved or
    trimmed store is a broken export, never a replay against nothing).
    """
    index_path = Path(index_path)
    raw = index_path.read_text(encoding="utf-8")  # missing file: loud OSError
    try:
        index = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{index_path}: corrupt review index JSON ({exc})") from exc
    if not isinstance(index, dict):
        raise ValueError(f"{index_path}: review index is not a JSON object")
    version = index.get("schema_version")
    if version != 1:
        raise ValueError(
            f"{index_path}: unsupported schema_version {version!r} -- this harness "
            "replays schema_version 1 review exports only (regenerate the export)"
        )
    documents_dir_name = index.get("documents_dir")
    if (
        not isinstance(documents_dir_name, str)
        or not documents_dir_name
        or documents_dir_name in (".", "..")
        or Path(documents_dir_name).name != documents_dir_name
    ):
        raise ValueError(
            f"{index_path}: the index does not name its documents dir as a bare "
            f"sibling directory name (got {documents_dir_name!r})"
        )
    if not isinstance(index.get("subject"), dict):
        raise ValueError(f"{index_path}: the index 'subject' is not an object")
    for key in ("people", "relationships", "marriages", "documents"):
        if not isinstance(index.get(key), list):
            raise ValueError(f"{index_path}: the index '{key}' is not a list")
    for person in index["people"]:
        if not isinstance(person, dict) or not isinstance(person.get("id"), str):
            raise ValueError(f"{index_path}: a person entry lacks a string 'id'")
    for rel in index["relationships"]:
        if not isinstance(rel, dict) or not all(
            isinstance(rel.get(key), str) for key in ("type", "person_a", "person_b")
        ):
            raise ValueError(
                f"{index_path}: a relationship entry lacks 'type'/'person_a'/'person_b'"
            )
        if rel["type"] not in _RELATIONSHIP_TYPES:
            raise ValueError(
                f"{index_path}: relationship {rel.get('fact_id')!r} has unsupported type "
                f"{rel['type']!r} -- a schema_version 1 index holds only parent-child, "
                "spouse and sibling edges"
            )
    for marriage in index["marriages"]:
        if not isinstance(marriage, dict) or not all(
            isinstance(marriage.get(key), str) for key in ("person_a", "person_b")
        ):
            raise ValueError(
                f"{index_path}: a marriage entry lacks 'person_a'/'person_b'"
            )

    people_by_id: dict[str, dict] = {}
    for person in index["people"]:
        if person["id"] in people_by_id:
            raise ValueError(f"{index_path}: duplicate person id {person['id']!r}")
        people_by_id[person["id"]] = person

    for rel in index["relationships"]:
        for endpoint in (rel["person_a"], rel["person_b"]):
            if endpoint not in people_by_id:
                raise ValueError(
                    f"{index_path}: relationship {rel.get('fact_id')!r} references "
                    f"person {endpoint!r}, who the index does not list"
                )
    for marriage in index["marriages"]:
        for endpoint in (marriage["person_a"], marriage["person_b"]):
            if endpoint not in people_by_id:
                raise ValueError(
                    f"{index_path}: marriage entry references person {endpoint!r}, "
                    "who the index does not list"
                )

    documents_dir = index_path.parent / documents_dir_name
    if index["documents"] and not documents_dir.is_dir():
        # Every CLI-produced export mkdirs its documents store (even an
        # empty one), so a missing store means the export was moved,
        # trimmed or damaged: refuse loudly instead of replaying against
        # nothing -- a replay that saw no text would misreport every
        # lost-evidence verdict as fixed.
        raise OSError(
            f"{index_path}: the documents store directory {documents_dir} "
            "is missing -- the export cannot be replayed"
        )
    documents = DocumentStore(index["documents"], documents_dir)

    # The exact key machinery the crawl used to attach facts to people
    # (graph.get_or_create_person): normalize + variant table, nothing
    # fuzzy.  A key missing either part is non-matchable (D-08) and can
    # never win a replay match (classify() reports it unreplayable).
    variant_table = load_variant_table()
    person_keys = {
        person_id: person_identity_key(
            person.get("primary_given", ""), person.get("primary_surname", ""), variant_table,
        )
        for person_id, person in people_by_id.items()
    }

    facts_by_id: dict[str, FactEntry] = {}
    for person in index["people"]:
        for fact in (person.get("facts") or []):
            if isinstance(fact, dict) and fact.get("fact_id"):
                facts_by_id[fact["fact_id"]] = FactEntry(
                    fact["fact_id"], "person", fact, person,
                )
        for warning in (person.get("warnings") or []):
            if isinstance(warning, dict) and warning.get("fact_id"):
                facts_by_id[warning["fact_id"]] = FactEntry(
                    warning["fact_id"], "warning", warning, person,
                )
    for rel in index["relationships"]:
        if isinstance(rel, dict) and rel.get("fact_id"):
            facts_by_id[rel["fact_id"]] = FactEntry(rel["fact_id"], "relationship", rel, rel)
    for marriage in index["marriages"]:
        for fact in (marriage.get("facts") or []):
            if isinstance(fact, dict) and fact.get("fact_id"):
                facts_by_id[fact["fact_id"]] = FactEntry(fact["fact_id"], "marriage", fact, marriage)

    return ReviewExport(
        index_path=index_path,
        documents_dir=documents_dir,
        index=index,
        people_by_id=people_by_id,
        person_keys=person_keys,
        facts_by_id=facts_by_id,
        documents=documents,
        variant_table=variant_table,
    )


# ----------------------------------------------------------------------
# Replay
# ----------------------------------------------------------------------


def _sorted_key_pair(key_a, key_b) -> tuple:
    """A deterministic unordered pair of identity keys: sorted by their
    (given, surname) strings."""
    a, b = (key_a.given, key_a.surname), (key_b.given, key_b.surname)
    return (a, b) if a <= b else (b, a)


@dataclass
class DerivedIndex:
    """What the current engine derives from the export's stored text,
    shaped for exact matching:

    - ``person_facts`` / ``person_values``: (identity key, field, value)
      triples and per-(key, field) value sets for PersonFacts, keyed on
      ``split_full_name`` of the fact's raw name (or the explicit parts
      of a partially-named row) through ``person_identity_key``;
    - ``marriage_facts`` / ``marriage_values``: the same shape keyed on
      the sorted identity-key pair of a MarriageFact's spouses;
    - ``parent_child_pairs``: ordered (parent, child) key pairs from
      ParentChildFacts;
    - ``parent_child_candidates``: (pattern_name, parent, child) for
      RelationCandidates whose ordered parent/child keys follow
      ``graph.build_relationship``'s direction rule;
    - ``symmetric_candidates``: (relation_type, pattern_name, unordered
      key pair) for spouse/sibling candidates.
    """

    person_facts: set = field(default_factory=set)
    person_values: dict = field(default_factory=dict)
    marriage_facts: set = field(default_factory=set)
    marriage_values: dict = field(default_factory=dict)
    parent_child_pairs: set = field(default_factory=set)
    parent_child_candidates: set = field(default_factory=set)
    symmetric_candidates: set = field(default_factory=set)


def _add_lookup(table: dict, key, value) -> None:
    table.setdefault(key, set()).add(value)


def replay_derivations(export: ReviewExport) -> DerivedIndex:
    """Re-run the current extraction engine over every stored document
    with every exported person as extraction subject.

    One ``extraction.extract_relatives`` call per (identity key, url),
    cached -- subjects are deduplicated by identity key because two
    exported people sharing a key differ only by an identity suffix,
    which node-splitting introduced and extraction never sees.  The call
    goes through the module namespace so engine refinements (and test
    monkeypatches on ``odessa_tool.extraction`` /
    ``odessa_tool.registers.register_candidates``) are picked up with
    zero harness changes.
    """
    derived = DerivedIndex()
    subjects: dict[tuple[str, str], tuple[str, str]] = {}
    for person_id in sorted(export.people_by_id):
        person = export.people_by_id[person_id]
        given = person.get("primary_given") or ""
        surname = person.get("primary_surname") or ""
        key = export.person_keys[person_id]
        # Deterministic representative per identity key: the first
        # exported spelling in person-id order.
        subjects.setdefault((key.given, key.surname), (given, surname))

    stored_urls = export.documents.stored_urls()
    cache: dict[tuple[tuple[str, str], str], extraction.ExtractionResult] = {}
    for norm_key, (given, surname) in sorted(subjects.items()):
        for url in stored_urls:
            text = export.documents.text(url)
            if text is None:
                continue  # kind=absent or unreadable: nothing honest to replay
            cache[(norm_key, url)] = extraction.extract_relatives(text, given, surname, url)

    for (norm_key, url), result in sorted(cache.items()):
        variant_table = export.variant_table
        for pf in result.person_facts:
            if pf.explicit_parts is not None:
                fact_given, fact_surname = pf.explicit_parts
            else:
                fact_given, fact_surname = split_full_name(pf.raw_name)
            fact_key = person_identity_key(fact_given, fact_surname, variant_table)
            for field_name in _PERSON_FACT_FIELDS:
                value = getattr(pf, field_name)
                if value:
                    derived.person_facts.add((fact_key, field_name, value))
                    _add_lookup(derived.person_values, (fact_key, field_name), value)
        for mf in result.marriages:
            a_given, a_surname = split_full_name(mf.spouse_a)
            b_given, b_surname = split_full_name(mf.spouse_b)
            pair = _sorted_key_pair(
                person_identity_key(a_given, a_surname, variant_table),
                person_identity_key(b_given, b_surname, variant_table),
            )
            for field_name in _MARRIAGE_FACT_FIELDS:
                value = getattr(mf, field_name)
                if value:
                    derived.marriage_facts.add((pair, field_name, value))
                    _add_lookup(derived.marriage_values, (pair, field_name), value)
        for pcf in result.parent_child_facts:
            parent_given, parent_surname = split_full_name(pcf.parent_name)
            child_given, child_surname = split_full_name(pcf.child_name)
            derived.parent_child_pairs.add((
                person_identity_key(parent_given, parent_surname, variant_table),
                person_identity_key(child_given, child_surname, variant_table),
            ))
        for candidate in result.relatives:
            rel_given, rel_surname = split_full_name(candidate.raw_name)
            relative_key = person_identity_key(rel_given, rel_surname, variant_table)
            subject_key = person_identity_key(norm_key[0], norm_key[1], variant_table)
            if candidate.relation_type == "parent-child":
                # Ordered per graph.build_relationship's direction rule.
                if candidate.role in _SUBJECT_IS_CHILD_ROLES:
                    parent_key, child_key = relative_key, subject_key
                elif candidate.role in _SUBJECT_IS_PARENT_ROLES:
                    parent_key, child_key = subject_key, relative_key
                else:
                    continue  # not a role that asserts parentage
                derived.parent_child_candidates.add(
                    (candidate.pattern_name, parent_key, child_key)
                )
            else:
                derived.symmetric_candidates.add((
                    candidate.relation_type,
                    candidate.pattern_name,
                    frozenset((subject_key, relative_key)),
                ))
    return derived


# ----------------------------------------------------------------------
# Classification
# ----------------------------------------------------------------------


@dataclass
class HarnessCase:
    """One classified verdict."""

    fact_id: str
    verdict: str
    status: str
    kind: str | None = None
    field: str | None = None
    value: str | None = None
    reason: str | None = None
    document_url: str | None = None
    derived_now: str | None = None
    comment: str = ""


@dataclass
class HarnessReport:
    """The harness report: seven counts plus one record per verdict."""

    counts: dict[str, int]
    cases: list[HarnessCase] = field(default_factory=list)


def _replay_blocker(documents: DocumentStore, document_url: str | None) -> str | None:
    """Why a not-re-derived fact cannot be replayed from its recorded
    source, or None when the cited document is stored, whole and
    readable."""
    if not document_url:
        return REASON_NO_SOURCE
    kind = documents.kind(document_url)
    if kind is None or kind == "absent":
        # kind=absent: the crawler cited a url it never held text for.
        # A url the store does not list at all is the same gap seen from
        # a drifted store.
        return REASON_ABSENT_TEXT
    if documents.truncated(document_url):
        return REASON_TRUNCATED
    if documents.text(document_url) is None:
        # The index still lists the url as stored text, but its store
        # file is gone or unreadable (a rotted or moved store): the same
        # honest gap at file level.  Lost evidence is never claimed
        # fixed -- a vanished file would otherwise read as refinement
        # progress with zero engine change.
        return REASON_ABSENT_TEXT
    return None


def _derived_now_value(values: set) -> str | None:
    """The deterministic "what does the engine derive now" answer: every
    derived value for this (key, field), sorted and joined -- usually a
    single value, but a same-named identity split shares one key, so a
    key can carry more than one now-derived value (INV-02: they are
    different people, and the report must not pretend otherwise)."""
    strings = sorted(v for v in values if isinstance(v, str))
    return " | ".join(strings) if strings else None


def _classify_fact(export: ReviewExport, derived: DerivedIndex, fact: FactEntry,
                   rec: dict) -> HarnessCase:
    """Classify one resolved verdict against the replayed derivation."""
    verdict = rec["verdict"]
    comment = rec.get("comment") or ""
    if fact.kind == "warning":
        # A sanity/identity judgment, not an extraction fact: the
        # per-document replay (D039) has no whole-graph state to re-run
        # sanity against, so no replay can honestly answer -- never
        # guessed, the reason says what it is.
        entry = fact.entry
        return HarnessCase(
            fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, None, None,
            REASON_SANITY, entry.get("document_url"), None, comment,
        )
    if fact.kind == "person":
        field_name = fact.entry.get("field")
        value = fact.entry.get("value")
        document_url = fact.entry.get("document_url")
        key = export.person_keys.get(fact.owner.get("id"))
        if key is None or not key.is_matchable:
            # D-08: a key missing either part matches nothing -- two rows
            # sharing only a surname must never collapse into one person,
            # so such a verdict is never claimed fixed.
            return HarnessCase(
                fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, field_name, value,
                REASON_PARTIAL_NAME, document_url, None, comment,
            )
        still = (key, field_name, value) in derived.person_facts
        if still:
            return HarnessCase(
                fact.fact_id, verdict, STATUS_STILL_DERIVED, fact.kind, field_name, value,
                None, document_url, None, comment,
            )
        reason = _replay_blocker(export.documents, document_url)
        if reason:
            return HarnessCase(
                fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, field_name, value,
                reason, document_url, None, comment,
            )
        if verdict == "incorrect":
            derived_now = _derived_now_value(derived.person_values.get((key, field_name), set()))
            return HarnessCase(
                fact.fact_id, verdict, STATUS_FIXED, fact.kind, field_name, value,
                None, document_url, derived_now, comment,
            )
        return HarnessCase(
            fact.fact_id, verdict, STATUS_NO_LONGER_DERIVED, fact.kind, field_name, value,
            None, document_url, None, comment,
        )

    if fact.kind == "marriage":
        field_name = fact.entry.get("field")
        value = fact.entry.get("value")
        document_url = fact.entry.get("document_url")
        owner = fact.owner
        key_a = export.person_keys.get(owner.get("person_a"))
        key_b = export.person_keys.get(owner.get("person_b"))
        if (
            key_a is None or key_b is None
            or not key_a.is_matchable or not key_b.is_matchable
        ):
            return HarnessCase(
                fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, field_name, value,
                REASON_PARTIAL_NAME, document_url, None, comment,
            )
        pair = _sorted_key_pair(key_a, key_b)
        still = (pair, field_name, value) in derived.marriage_facts
        if still:
            return HarnessCase(
                fact.fact_id, verdict, STATUS_STILL_DERIVED, fact.kind, field_name, value,
                None, document_url, None, comment,
            )
        reason = _replay_blocker(export.documents, document_url)
        if reason:
            return HarnessCase(
                fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, field_name, value,
                reason, document_url, None, comment,
            )
        if verdict == "incorrect":
            derived_now = _derived_now_value(derived.marriage_values.get((pair, field_name), set()))
            return HarnessCase(
                fact.fact_id, verdict, STATUS_FIXED, fact.kind, field_name, value,
                None, document_url, derived_now, comment,
            )
        return HarnessCase(
            fact.fact_id, verdict, STATUS_NO_LONGER_DERIVED, fact.kind, field_name, value,
            None, document_url, None, comment,
        )

    # kind == "relationship": the entry carries its own evidence (type,
    # endpoints, document_url, pattern_name).
    owner = fact.owner
    rel_type = owner.get("type")
    evidence = owner.get("evidence") or {}
    pattern_name = evidence.get("pattern_name") or ""
    document_url = evidence.get("document_url")
    key_a = export.person_keys.get(owner.get("person_a"))
    key_b = export.person_keys.get(owner.get("person_b"))
    if (
        key_a is None or key_b is None
        or not key_a.is_matchable or not key_b.is_matchable
    ):
        return HarnessCase(
            fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, None, None,
            REASON_PARTIAL_NAME, document_url, None, comment,
        )
    if rel_type == "parent-child":
        still = (
            (key_a, key_b) in derived.parent_child_pairs
            or (pattern_name, key_a, key_b) in derived.parent_child_candidates
        )
    else:  # spouse / sibling: symmetric, unordered
        still = (rel_type, pattern_name, frozenset((key_a, key_b))) in derived.symmetric_candidates
    if still:
        return HarnessCase(
            fact.fact_id, verdict, STATUS_STILL_DERIVED, fact.kind, None, None,
            None, document_url, None, comment,
        )
    reason = _replay_blocker(export.documents, document_url)
    if reason:
        return HarnessCase(
            fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, None, None,
            reason, document_url, None, comment,
        )
    if verdict == "incorrect":
        # The engine no longer derives this edge from any stored
        # document.  There is no "derived instead" value for an edge, so
        # derived_now stays unset.
        return HarnessCase(
            fact.fact_id, verdict, STATUS_FIXED, fact.kind, None, None,
            None, document_url, None, comment,
        )
    return HarnessCase(
        fact.fact_id, verdict, STATUS_NO_LONGER_DERIVED, fact.kind, None, None,
        None, document_url, None, comment,
    )


def classify(export: ReviewExport, derived: DerivedIndex,
             verdicts: dict[str, dict]) -> list[HarnessCase]:
    """Classify every resolved verdict against the replayed derivation.

    Iterates ``review_verdicts.VerdictStore.for_index(...).resolved()``
    output (cleared tombstones already dropped).  The fact kind comes
    from the index, never from the verdict record's free-form
    ``fact_kind`` (S03 known limitation 2).  A verdict for a fact id the
    export lacks is real sidecar drift (the store's ``record`` does not
    validate against the index) and is reported ``unknown-fact``.
    """
    cases: list[HarnessCase] = []
    for fact_id, rec in sorted(verdicts.items()):
        verdict = rec.get("verdict")
        if verdict not in _CLASSIFIABLE_VERDICTS:
            # Defensive twin of run_harness's filter (classify is also a
            # public entry point): store drift is skipped loudly, never
            # misreported.
            print(
                f"review_harness: skipping verdict with unsupported verdict value "
                f"{verdict!r} for fact {fact_id} in {export.index_path}",
                file=sys.stderr,
            )
            continue
        fact = export.facts_by_id.get(fact_id)
        if fact is None:
            cases.append(HarnessCase(fact_id, verdict or "", STATUS_UNKNOWN_FACT))
            continue
        cases.append(_classify_fact(export, derived, fact, rec))
    cases.sort(key=lambda case: case.fact_id)
    return cases


def _count_cases(cases: list[HarnessCase]) -> dict[str, int]:
    counts = {
        "incorrect": 0,
        "still_wrong": 0,
        "fixed": 0,
        "unreplayable": 0,
        "correct": 0,
        "regressions": 0,
        "unknown": 0,
    }
    for case in cases:
        if case.status == STATUS_UNKNOWN_FACT:
            counts["unknown"] += 1
        elif case.verdict == "incorrect":
            counts["incorrect"] += 1
            if case.status == STATUS_STILL_DERIVED:
                counts["still_wrong"] += 1
            elif case.status == STATUS_FIXED:
                counts["fixed"] += 1
            elif case.status == STATUS_UNREPLAYABLE:
                counts["unreplayable"] += 1
        else:
            counts["correct"] += 1
            if case.status == STATUS_NO_LONGER_DERIVED:
                counts["regressions"] += 1
            elif case.status == STATUS_UNREPLAYABLE:
                counts["unreplayable"] += 1
    return counts


# ----------------------------------------------------------------------
# Wiring + report rendering
# ----------------------------------------------------------------------


def run_harness(index_path: Path | str) -> HarnessReport:
    """Load the export, replay the current engine's derivations, and
    classify every resolved verdict.  Reads only; writes nothing."""
    export = load_review_export(index_path)
    verdicts = review_verdicts.VerdictStore.for_index(export.index_path).resolved()
    classifiable: dict[str, dict] = {}
    for fact_id, rec in verdicts.items():
        if rec.get("verdict") in _CLASSIFIABLE_VERDICTS:
            classifiable[fact_id] = rec
        else:
            # Store drift the real VerdictStore API cannot produce (a
            # hand-edited sidecar): skipped loudly, never misreported.
            print(
                f"review_harness: skipping verdict with unsupported verdict value "
                f"{rec.get('verdict')!r} for fact {fact_id} in {export.index_path}",
                file=sys.stderr,
            )
    cases: list[HarnessCase] = []
    if classifiable:
        derived = replay_derivations(export)
        cases = classify(export, derived, classifiable)
    return HarnessReport(counts=_count_cases(cases), cases=cases)


def _case_line(case: HarnessCase) -> str:
    if case.status == STATUS_UNKNOWN_FACT:
        return f"{case.fact_id} -> unknown-fact (verdict for a fact this export lacks)"
    parts = [
        case.fact_id,
        f"[{case.kind}]",
        f"{case.field}={case.value}",
        f"-> {case.status}",
    ]
    if case.reason:
        parts.append(f"({case.reason})")
    if case.document_url:
        parts.append(f"doc={case.document_url}")
    if case.derived_now is not None:
        parts.append(f"derived_now={case.derived_now}")
    if case.comment:
        parts.append(f"comment: {case.comment}")
    return " ".join(parts)


def format_report(report: HarnessReport) -> str:
    """The human report: one counts summary line first, then one line per
    case (fact id, kind, field=value, status, cited document, and the
    reviewer's comment where there is one).  Fact ids carry no names, so
    the whole report is INV-05-safe console output."""
    counts = report.counts
    summary = (
        f"review harness: {counts['incorrect']} incorrect verdict(s): "
        f"{counts['still_wrong']} still-wrong, {counts['fixed']} fixed, "
        f"{counts['unreplayable']} unreplayable; "
        f"{counts['correct']} correct verdict(s): {counts['regressions']} no-longer-derived; "
        f"{counts['unknown']} unknown fact id(s)"
    )
    lines = [summary]
    lines.extend(_case_line(case) for case in report.cases)
    return "\n".join(lines)


def format_json(report: HarnessReport) -> str:
    """A schema_version 1 machine-readable report -- WITHOUT comments
    (the human report is where a reviewer's free text belongs; the JSON
    is for scripted before/after measurement and must stay name-free and
    comment-free)."""
    payload = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "counts": dict(report.counts),
        "cases": [
            {
                "fact_id": case.fact_id,
                "kind": case.kind,
                "field": case.field,
                "value": case.value,
                "verdict": case.verdict,
                "status": case.status,
                "reason": case.reason,
                "document_url": case.document_url,
                "derived_now": case.derived_now,
            }
            for case in report.cases
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)


# ----------------------------------------------------------------------
# CLI wiring (S04 T02) -- the operator entry point, per D040: registered
# and dispatched exactly like review-serve, before any crawl-argument
# validation.  The module itself stays annotation-only; ``run`` is what
# prints the report to stdout and nothing more.
# ----------------------------------------------------------------------


def register(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``review-harness`` parser to the CLI, the exact cache_cli /
    review-serve pattern (``set_defaults(command=...)``, dispatched in
    ``cli.main`` before any crawl-argument validation, per D040)."""
    parser = subparsers.add_parser(
        "review-harness",
        help="Replay the review verdict corpus against the current extraction engine",
        description="Offline replay harness for a review export's verdict sidecar: re-derives "
                    "every exported person's facts from the stored response text through the "
                    "current extraction engine and reports, for each recorded verdict, whether "
                    "the engine still derives that exact fact. Never fetches, never writes a "
                    "file -- the report goes to stdout only (--json for a machine-readable, "
                    "comment-free report)",
    )
    parser.set_defaults(command="review-harness")
    parser.add_argument(
        "index", type=Path,
        help="Path to a <base>_review.json review index (its documents store is resolved "
             "as the sibling directory the index names)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Print a schema_version-1 JSON report instead of the human report "
             "(machine-readable before/after measurement; comment-free)",
    )


def run(args: argparse.Namespace) -> int:
    """Run ``review-harness``: replay and classify, print one report.

    Deliberately thin over :func:`run_harness` -- a missing, unreadable,
    corrupt or future-schema index, or a missing documents store, fails
    here with exit 2 naming the file (review-serve's convention: a broken
    export is reported loudly, never half-processed); exit 0 on a
    completed report, an empty verdict store included.  Like the cache
    commands and review-serve, this path never needs
    --given/--surname/--contact, never creates odessa_results, never
    prompts about robots.txt, and never fetches; the module writes
    nothing anywhere.  stderr stays silent on the happy path (the one
    loud line the replay itself may print is a hand-edited sidecar
    verdict whose value the real store API cannot produce)."""
    try:
        report = run_harness(args.index)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(format_json(report) if args.json else format_report(report))
    return 0