"""Offline replay harness for the review verdict corpus (S04, D039;
warning verdicts and recall reports via whole-graph replay, M004).

For every live record in the ``<base>_review_verdicts.jsonl`` sidecar
-- polarity verdicts (S03) and recall reports (S04) -- this module
answers one question per record against the current engine, offline,
from the review export's stored documents only:

- *Fact* verdicts (person facts, marriages, relationships): does the
  engine still DERIVE this exact fact from the raw response text the
  export stored?  ``still_derived`` means the engine still produces the
  exact wrong fact (the refinement has not reached it), ``fixed`` that
  it no longer does, and ``no-longer-derived`` flags a formerly-correct
  fact the engine stopped deriving.  The harness answers "still
  derived", never "still linked" -- the linking question is the warning
  question below.
- *Warning* verdicts (the INV-03 notes: parent-child/relative edge
  rejections, marriage refusals, kept-with-conflict marriage notes,
  visit-conflict withholdings, lifespan flags): does the engine,
  replaying the WHOLE stored corpus, still
  make this judgment?  Answered by the whole-graph replay
  (``review_replay.replay_graph``, which rebuilds the PersonGraph
  through the real engine seam ``crawl.process_search_hit``):
  ``still_rejected`` when the replay reproduces the judgment,
  ``rejection_lifted`` when it no longer does AND the structure the
  judgment withheld now exists AND both honesty gates pass, and
  ``not-derived`` when the candidate no longer arises on the stored
  corpus (nothing the reviewer disapproved entered the graph).
- *Recall* reports (M004/S04; verdict ``missing``, keyed by a
  ``missing/<12 hex>`` content-digest id the export's fact ids can
  never equal): does the current engine, replaying the WHOLE stored
  corpus (the same ``review_replay.replay_graph`` rebuild the warning
  question rides), now derive the reported missing person, their
  asserted relation to the anchor, or the reported vital fact?
  ``still_missing`` means it does not -- gate-free and conservative,
  the gap persists as far as the stored corpus shows (the not-derived
  precedent) -- and ``now_found`` means the replayed graph now carries
  it, gated on ``corpus_readability`` being empty like every
  improvement claim (MEM110).  A report whose person, asserted edge or
  fact the export already carries is honestly unreplayable
  (already-present): a misfiled report must never read as progress.

Counts semantics (REPORT_SCHEMA_VERSION 5; warning verdicts joined in
M004/S03, recall reports in M004/S04, the identity-note state questions in
M006/S01 and M070/S01, the out-of-scope recall answer in M093/S03): the
``missing`` total gains ``recall_out_of_scope`` as a subset -- a recall
report naming a person the gated crawl was never allowed to search is
answered ``out_of_scope`` ("the engine was never asked") and never counted
``still_missing``.  ``still_wrong`` counts incorrect
verdicts whose judgment or value persists (still_derived, still_
rejected, not-derived -- the reviewer's complaint is not resolved, by
whichever cause); ``fixed`` counts incorrect verdicts the engine moved
past (fixed, rejection_lifted); ``regressions`` counts correct verdicts
the engine no longer upholds (no-longer-derived, rejection_lifted); a
correct verdict otherwise counts ``correct`` (a correct still_rejected
is the approved judgment persisting).  A not-derived warning on a
correct verdict is deliberately NOT a regression: nothing the reviewer
disapproved entered the graph.  ``missing`` totals every live recall
report with ``still_missing``/``now_found`` as its outcome subsets, and
an unreplayable recall case folds into the shared ``unreplayable``
bucket -- the same polarity-total-with-subsets shape as the warning
totals (MEM131).

Honest scope (D039 as amended by M004/S03):

- The fact replay is the *extraction layer only*: it re-runs
  ``extraction.extract_relatives`` over the export's stored text with
  every exported person as extraction subject and diffs the values that
  fall out against each recorded verdict.  The harness answers "still
  derived", never "still linked" -- that distinction stays, and is
  exactly why the warning question is new and separate.
- D039's "sanity, structural-integrity and identity-suffix layers are
  NOT replayed" is superseded for the five INV-03 judgment kinds by the
  whole-graph replay: those judgments are re-made by the real engine
  (extraction -> identity resolution -> sanity -> structural integrity
  -> graph mutations) through ``crawl.process_search_hit``.  Every
  identity-note state question (finding 19a) reads the replay's
  canonical identity index (M070/S01): "Identity kept distinct" answers
  ``still_rejected`` / ``rejection_lifted`` / ``not-derived`` by whether
  the owner's name has more than one / exactly one / zero canonical keys;
  "Possible distinct person merged" answers ``rejection_lifted`` when the
  replay now splits the pair (two or more keys, gated), ``still_rejected``
  when the merge note is reproduced, else ``not-derived``; "Place
  spellings merged" answers ``still_rejected`` while the note OR the
  curated place fold persists, ``rejection_lifted`` when the fold no
  longer holds (gated).  The answer word is carried
  in ``derived_now``.  "Sources disagree on" keeps its explicit
  ``unreplayable`` sources-disagree reason: a value-level plurality note
  is not a split/rejoin/merge state.  An unrecognized note format is
  never guessed (the unrecognized-note reason).
- Lift claims are gated honestly: the judgment's cited document must be
  stored, whole and readable (the ``_replay_blocker`` vocabulary, for
  the url-citing kinds), AND the whole store must be readable and
  untruncated (``review_replay.GraphReplay.corpus_readability`` empty:
  graph state is corpus-global, so ANY unreadable document can
  fabricate a lift -- MEM110, lost evidence is never improvement;
  an old capped export is honestly unreplayable, and a fresh
  export with the current tool always stores whole documents).
  ``still_rejected`` is conservative and reportable whenever the
  replay reproduces the judgment, with no gate: a reproduced
  judgment was derived from readable stored text.
- Ties resolve conservative: when the exported fact could match more
  than one replayed derivation (same-named people, the same pair seen
  in several documents), the classification favours ``still_derived``
  for facts and ``still_rejected`` for warnings (the same precedent);
  warning judgments match by identity KEY, never node id, because the
  replay's cross-product processing order is not the crawl's.
- Matching is exact (INV-02: no similarity measures, ever): person
  facts by ``person_identity_key`` + field + value; marriages by sorted
  identity-key pair + field + value; relationship facts by type +
  evidence pattern + endpoint keys (ordered for parent-child, per
  ``graph.build_relationship``'s direction rule); warning judgments by
  kind + endpoints + type + url + pattern, the engine's reason text
  deliberately excluded (a changed sanity rule states a different
  reason but is still the same judgment, so a rule change cannot make
  a reproduced judgment look lifted).  A partially-named person (D-08:
  a key missing either part) can never match, so its verdicts are
  honestly ``unreplayable`` -- never claimed fixed or lifted.
- Recall gates, the same honesty pattern (M004/S04): a report keyed to
  an export person id (fact kind) or an anchor id (person kind) that
  the export lacks is ``unreplayable`` / unknown-person, never guessed
  against a replayed person the export does not have; a partially-named
  report (D-08) can never match -- partial-name; a report naming a
  person, asserted edge or fact the export already carries answers
  already-present, so a misfiled report can never fabricate a now_found
  claim; and a hand-edited recall line whose payload the real store API
  cannot produce is ``unreplayable`` / malformed, never classified by
  guessing.
- Annotation-only: the module reads the export and the verdict sidecar
  and writes nothing anywhere -- no file, no log, no socket, no
  subprocess.  The report is returned as a value; the CLI prints it to
  stdout.  The replay's own logger is silent by construction
  (review_replay's NullHandler).  ``review_verdicts`` and
  ``review_replay`` stay the only review-stack dependencies: the
  HTTP-serving explorer layer is never imported.

Both replays are called through the module namespace (the fact replay
``extraction.extract_relatives(...)``, the whole-graph replay
``review_replay.replay_graph(...)``), so engine refinements -- and test
monkeypatches at ``odessa_tool.extraction.*``,
``odessa_tool.registers.register_candidates``, ``odessa_tool.sanity.*``
or ``odessa_tool.review_replay`` -- are picked up with zero harness
changes.  ``run_harness`` builds each index lazily and only when records
of its kind exist (cost discipline: a fact-only corpus runs at today's
speed; a recall-only corpus builds the whole-graph replay and never the
derivation index, because a recall report's id is a content digest the
export's fact ids can never equal).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from . import extraction
from . import kinship
from . import review_replay
from . import review_verdicts
from .extraction import split_full_name
from .normalization import (
    PersonKey,
    canonical_place,
    load_variant_table,
    person_identity_key,
)

REPORT_SCHEMA_VERSION = 5

# The case statuses.  Fact verdicts keep the schema_version 1 vocabulary
# verbatim ("still derived", never "still linked"); warning verdicts
# gained their own whole-graph-replay statuses in M004/S03 (REPORT_
# SCHEMA_VERSION 2); recall reports joined in M004/S04 (REPORT_SCHEMA_
# VERSION 3: the recall statuses and the recall counts keys changed
# machine-readable meaning); REPORT_SCHEMA_VERSION 4 closes finding 19a:
# "Identity kept distinct" notes gained a replay question; REPORT_SCHEMA_
# VERSION 5 (M093/S03) adds the out-of-scope recall answer class and the
# ``recall_out_of_scope`` counts key: a recall report naming a person
# outside the gated run's scope says "the engine was never asked" instead
# of ``still_missing``.
STATUS_STILL_DERIVED = "still_derived"
STATUS_FIXED = "fixed"
STATUS_UNREPLAYABLE = "unreplayable"
STATUS_NO_LONGER_DERIVED = "no-longer-derived"
STATUS_UNKNOWN_FACT = "unknown-fact"
STATUS_STILL_REJECTED = "still_rejected"
STATUS_REJECTION_LIFTED = "rejection_lifted"
STATUS_NOT_DERIVED = "not-derived"
STATUS_STILL_MISSING = "still_missing"
STATUS_NOW_FOUND = "now_found"
# M093/S03 (REPORT_SCHEMA_VERSION 5): the gated crawl never searched the
# reported identity, so "the engine did not derive them" is not evidence
# about the engine -- the answer is a third class, never still_missing.
STATUS_OUT_OF_SCOPE = "out_of_scope"

# Why a case could not be replayed honestly.  A case is only ever called
# unreplayable when the stored evidence cannot answer the question --
# never as a synonym for "the engine disagrees".  (The schema_version 1
# blanket sanity reason is retired: warning verdicts are classified by
# the whole-graph replay, so no case reports it anymore.)
REASON_NO_SOURCE = "no recorded source"
REASON_ABSENT_TEXT = "cited without stored text"
REASON_TRUNCATED = "stored text truncated"
REASON_PARTIAL_NAME = "partial name"
# Reached only when a recognized identity-note prefix has a shape no
# defined question covers: M070/S01 answers the four known shapes from the
# canonical identity index, so this is a shape refusal, never a guess.
REASON_IDENTITY_NOTE = "identity-layer note: no replay question defined"
REASON_SOURCES_DISAGREE = "sources-disagree note: value reproduced by design (plurality policy)"
REASON_UNRECOGNIZED_NOTE = "unrecognized warning note format"
REASON_UNKNOWN_PERSON = "recall names a person this export does not list"
REASON_ALREADY_PRESENT = "already in this export"
REASON_MALFORMED_RECALL = "malformed recall record"
REASON_OUT_OF_SCOPE = "out of scope (not searched)"

# The place-spellings merge note's two spellings, captured so the replay
# question can ask whether the curated place groups still fold them (M070/S01).
# A note whose shape does not parse keeps the generic identity-note
# refusal: never guessed.
_IDENTITY_PLACE_SPELLINGS_RE = re.compile(
    r"^Place spellings merged: (?:birth|death)[ _]place "
    r"'(?P<first>[^']+)' and '(?P<second>[^']+)' are one place "
    r"per the curated place groups -- keeping the first\.$"
)

# The verdict values classify() accepts; anything else is store drift
# (the real VerdictStore API cannot produce it) and is skipped with a
# stderr warning rather than misreported.  Recall reports ride the same
# classification contract: their verdict value "missing" is written only
# by the store's record_recall_* methods (review_verdicts keeps it out
# of ALLOWED_VERDICTS), so a "missing" record reaching classify() is a
# recall report by construction and routes to _classify_recall.
_CLASSIFIABLE_VERDICTS = frozenset({"correct", "incorrect", "missing"})

# The person vital fields one index fact object is exported per, and the
# marriage fields -- identical to review_export.py's own lists.
_PERSON_FACT_FIELDS = ("birth_year", "birth_place", "death_year", "death_place", "sex")

#: Field names whose value is a place: the graph stores these under their
#: canonical (first-listed) spelling, so a replayed extraction value must be
#: canonicalized the same way before it can match a stored fact.
_PLACE_FACT_FIELDS = frozenset({"birth_place", "death_place", "marriage_place"})


def _canonical_fact_value(field_name: str, value: str) -> str:
    """The value a fact/replay comparison should use: places are canonicalized
    to their first-listed spelling (the form the graph stores), everything
    else is compared verbatim."""
    if field_name in _PLACE_FACT_FIELDS:
        return canonical_place(value)
    return value
_MARRIAGE_FACT_FIELDS = ("marriage_year", "marriage_place")

# Mirror of graph.build_relationship's role buckets (graph.py): which
# RelationCandidate role makes the *captured* relative the parent.  The
# harness deliberately does not import graph.py (the whole graph surface
# plus networkx come with it), so the sets are restated here; a
# dedicated test pins them against graph's own constants so the two
# cannot drift apart silently.
_SUBJECT_IS_CHILD_ROLES = frozenset({"subject-is-child", "father-is-object", "mother-is-object"})
_SUBJECT_IS_PARENT_ROLES = frozenset({"subject-is-parent-list"})

# A schema_version 1 or 2 index holds exactly these relationship types -- the
# same bucket check the explorer's adjacency builder enforces.
_RELATIONSHIP_TYPES = frozenset({"parent-child", "spouse", "sibling"})

# The recall relation vocabulary (review_verdicts.RECALL_RELATIONS,
# restated per this module's mirror-pin pattern so the two cannot drift
# apart silently): the relation of the reported missing person to the
# anchor person.  Given together with the anchor or not at all.
_RECALL_RELATIONS = frozenset({"parent", "child", "sibling", "spouse"})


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
    if version not in (1, 2):
        raise ValueError(
            f"{index_path}: unsupported schema_version {version!r} -- this harness "
            "replays schema_version 1 and 2 review exports only (regenerate the export)"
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
                f"{rel['type']!r} -- a schema_version 1 or 2 index holds only parent-child, "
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
      of a partially-named row) through ``person_identity_key``.  The
      scalar vital fields use their raw value; the compound
      ``death_context`` reading uses its canonical
      ``DeathContext.display_value()`` string (M045);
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

    for (norm_key, _url), result in sorted(cache.items()):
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
                    value = _canonical_fact_value(field_name, value)
                    derived.person_facts.add((fact_key, field_name, value))
                    _add_lookup(derived.person_values, (fact_key, field_name), value)
            # M045/S03: a war-death reading is a compound object, so it is
            # derived here rather than through _PERSON_FACT_FIELDS (that
            # tuple also gates the recall field vocabulary and must not
            # drift).  The value is DeathContext.display_value(), the
            # exact string the review index exports, so _classify_fact's
            # person-fact branch compares byte-for-byte and needs no
            # change.  A death_context recall stays out of scope.
            if pf.death_context is not None:
                context_value = pf.death_context.display_value()
                derived.person_facts.add((fact_key, "death_context", context_value))
                _add_lookup(
                    derived.person_values, (fact_key, "death_context"), context_value,
                )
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
                    value = _canonical_fact_value(field_name, value)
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


def _sorted_person_key_pair(key_a, key_b) -> tuple:
    """A deterministic ordered pair of PersonKeys, sorted by their
    (given, surname) strings -- the same unordered-pair semantics
    review_replay applies to recorded marriages, restated here because
    this module's older ``_sorted_key_pair`` (kept for the fact replay's
    string-keyed marriage values) returns bare (given, surname) tuples,
    not PersonKeys.  A pin test keeps the two from drifting apart."""
    a, b = (key_a.given, key_a.surname), (key_b.given, key_b.surname)
    return (key_a, key_b) if a <= b else (key_b, key_a)


def _warning_edges_by_url(replay) -> dict:
    """Evidence url -> the unordered identity-key pairs of every replayed
    relationship edge that cites it -- the visit-conflict lift question's
    structure index ("any relationship edge carried by that evidence url
    touching the owner key").  Computed once per classify() call."""
    by_url: dict = {}
    for rel in replay.graph.relationships():
        by_url.setdefault(rel.evidence.document_url, set()).add(
            frozenset((replay.person_keys[rel.person_a], replay.person_keys[rel.person_b]))
        )
    return {url: frozenset(pairs) for url, pairs in by_url.items()}


def _replay_persons_by_key(replay) -> dict:
    """Replayed identity key -> every replayed person carrying it -- the
    recall fact question's structure index ("any replayed person with
    that key carries the reported value").  Same-named split identities
    share one key (INV-02: they are different people), so the index holds
    every node per key and the question is answered by any of them.
    Computed once per classify() call (the _warning_edges_by_url
    precedent)."""
    by_key: dict = {}
    for person in replay.graph.people():
        by_key.setdefault(replay.person_keys[person.id], []).append(person)
    return by_key


def _recall_case(fact_id: str, status: str, reason: str | None, comment: str,
                 field_name: str | None = None, value: str | None = None) -> HarnessCase:
    """One classified recall report.  kind="recall"; the reported
    field/value are carried ONLY for the fact kind (a claimed vital
    value, never a name -- the person-kind report's given/surname never
    enter a case, and recall ids are content digests, so both report
    forms stay name-free).  A recall cites no document."""
    return HarnessCase(
        fact_id, "missing", status, "recall", field_name, value,
        reason, None, None, comment,
    )


def _export_edge_present(export: ReviewExport, wanted_pair: frozenset,
                         rel_type: str | None, ordered: tuple | None) -> bool:
    """Whether the export already carries the asserted relationship edge:
    ordered (parent_key, child_key) exact match for parent-child edges
    (graph.build_relationship's direction rule: parent-child edges always
    point parent -> child), unordered type match for sibling/spouse.
    The misfiled-report guard: a report whose edge the export already
    carries answers already-present, never now_found."""
    for rel in export.index["relationships"]:
        if rel.get("type") != rel_type and rel_type is not None:
            continue
        key_a = export.person_keys.get(rel.get("person_a"))
        key_b = export.person_keys.get(rel.get("person_b"))
        if key_a is None or key_b is None:
            continue
        if ordered is not None:
            if (key_a, key_b) == ordered:
                return True
        elif frozenset((key_a, key_b)) == wanted_pair:
            return True
    return False


def _classify_recall_person(export: ReviewExport, replay, rec: dict,
                            scope: frozenset[PersonKey] | None = None) -> HarnessCase:
    """One missing-person recall: the reported (given, surname) resolves
    through the export's variant table to an identity key (INV-02: exact
    normalization only), and the question is whether the replayed graph
    now carries that person or their asserted relation to the anchor.

    Unanchored: already-present when the key is among the export person
    keys (a misfiled report must never read as progress); found when the
    key is among the replayed person keys the export lacks -- the honest
    superset property (the replay's cross-product re-runs (subject,
    document) pairs the crawl never ran, so the engine can derive the
    reported person with zero engine change).

    Anchored: the anchor must be a person the export lists (unknown-person
    otherwise); the asserted edge is already-present when the export
    carries it in the relation's own direction (ordered parent/child per
    build_relationship, unordered sibling/spouse); found when the replayed
    graph carries that edge -- ordered (missing, anchor) or (anchor,
    missing) for parent/child, the relation type on the unordered pair for
    sibling/spouse.

    ``scope`` (M093/S03) is the optional set of in-scope identity keys the
    run's blood-eligibility gate allows to be searched, supplied by the
    caller; its absence is the ungated/legacy case, which runs exactly the
    pre-gate code path.  When it is supplied and the reported identity is
    outside it, both shapes answer ``out_of_scope``: the crawl could never
    have searched that name, so the missing derivation is not evidence
    about the engine.  The test is exact-key membership only (INV-02)."""
    fact_id = rec["fact_id"]
    comment = rec.get("comment") or ""
    given = rec.get("given")
    surname = rec.get("surname")
    relation = rec.get("relation")
    anchor_id = rec.get("anchor_person_id")
    if (
        not isinstance(given, str) or not isinstance(surname, str)
        or not (given or surname)
        or (relation is None) != (anchor_id is None)
        or (relation is not None and relation not in _RECALL_RELATIONS)
    ):
        # Unreachable through the real store API (record_recall_person
        # validates name parts, both-or-neither and the relation
        # vocabulary before appending): only a hand-edited sidecar gets
        # here, and it is never guessed into an answer.
        return _recall_case(fact_id, STATUS_UNREPLAYABLE, REASON_MALFORMED_RECALL, comment)
    key = person_identity_key(given, surname, export.variant_table)
    if not key.is_matchable:
        # D-08: a report with only one name part can never match.
        return _recall_case(fact_id, STATUS_UNREPLAYABLE, REASON_PARTIAL_NAME, comment)
    if scope is not None and key not in scope:
        # The gated crawl was never allowed to search this identity: "not
        # derived" is not a floor degradation, it is an unasked question.
        return _recall_case(fact_id, STATUS_OUT_OF_SCOPE, REASON_OUT_OF_SCOPE, comment)

    if relation is None:
        export_keys = frozenset(export.person_keys.values())
        if key in export_keys:
            return _recall_case(fact_id, STATUS_UNREPLAYABLE, REASON_ALREADY_PRESENT, comment)
        replay_keys = frozenset(replay.person_keys.values())
        if key in replay_keys - export_keys:
            if replay.corpus_readability:
                return _recall_case(fact_id, STATUS_UNREPLAYABLE, REASON_TRUNCATED, comment)
            return _recall_case(fact_id, STATUS_NOW_FOUND, None, comment)
        return _recall_case(fact_id, STATUS_STILL_MISSING, None, comment)

    anchor_key = export.person_keys.get(anchor_id)
    if anchor_key is None:
        # The store cannot validate an anchor against the export (it is
        # export-agnostic), so this is reachable through the real API
        # whenever the export changed under the sidecar: honest gap.
        return _recall_case(fact_id, STATUS_UNREPLAYABLE, REASON_UNKNOWN_PERSON, comment)
    if relation in ("parent", "child"):
        # relation is the reported person's relation TO the anchor, so the
        # asserted ordered parent->child pair follows the engine's
        # direction rule: "parent" puts the reported person above the
        # anchor, "child" below it.
        ordered = (key, anchor_key) if relation == "parent" else (anchor_key, key)
        if _export_edge_present(export, frozenset(), "parent-child", ordered):
            return _recall_case(fact_id, STATUS_UNREPLAYABLE, REASON_ALREADY_PRESENT, comment)
        if ordered in replay.parent_child_pairs:
            if replay.corpus_readability:
                return _recall_case(fact_id, STATUS_UNREPLAYABLE, REASON_TRUNCATED, comment)
            return _recall_case(fact_id, STATUS_NOW_FOUND, None, comment)
        return _recall_case(fact_id, STATUS_STILL_MISSING, None, comment)
    # sibling / spouse: symmetric, unordered.
    pair = frozenset((key, anchor_key))
    if _export_edge_present(export, pair, relation, None):
        return _recall_case(fact_id, STATUS_UNREPLAYABLE, REASON_ALREADY_PRESENT, comment)
    if relation in replay.edge_types_by_pair.get(pair, frozenset()):
        if replay.corpus_readability:
            return _recall_case(fact_id, STATUS_UNREPLAYABLE, REASON_TRUNCATED, comment)
        return _recall_case(fact_id, STATUS_NOW_FOUND, None, comment)
    return _recall_case(fact_id, STATUS_STILL_MISSING, None, comment)


def _classify_recall_fact(export: ReviewExport, replay, rec: dict,
                          persons_by_key: dict,
                          scope: frozenset[PersonKey] | None = None) -> HarnessCase:
    """One missing-vital-fact recall: the reported (field, value) against
    the export person it names, then against the replayed graph.

    The report keys on an export person id, so a person the export lacks
    is honestly unknown-person (never guessed against a replayed person);
    a partially-named owner (D-08) can never match -- partial-name.
    Already-present when the export person's own facts carry exactly
    (field, value): a misfiled report must never read as progress.  Found
    when ANY replayed person with that key carries the reported value (a
    same-named split identity shares the key, and any of its nodes
    answering is an honest derivation).

    ``scope`` defers to the person question for the person the report
    names (M093/S03): a fact about a person the gated crawl was never
    allowed to search answers ``out_of_scope`` rather than reading as a
    floor degradation.  Scope None keeps the pre-gate path byte-identical."""
    fact_id = rec["fact_id"]
    comment = rec.get("comment") or ""
    person_id = rec.get("person_id")
    field_name = rec.get("field")
    value = rec.get("value")
    if (
        not isinstance(person_id, str) or not person_id
        or field_name not in _PERSON_FACT_FIELDS
        or not isinstance(value, str) or not value
    ):
        # Unreachable through the real store API (record_recall_fact
        # validates person_id, the vital-field vocabulary and the
        # non-empty value before appending): hand-edited sidecar only.
        return _recall_case(fact_id, STATUS_UNREPLAYABLE, REASON_MALFORMED_RECALL, comment)
    person = export.people_by_id.get(person_id)
    if person is None:
        return _recall_case(
            fact_id, STATUS_UNREPLAYABLE, REASON_UNKNOWN_PERSON, comment, field_name, value,
        )
    key = export.person_keys[person_id]
    if not key.is_matchable:
        return _recall_case(
            fact_id, STATUS_UNREPLAYABLE, REASON_PARTIAL_NAME, comment, field_name, value,
        )
    if scope is not None and key not in scope:
        return _recall_case(
            fact_id, STATUS_OUT_OF_SCOPE, REASON_OUT_OF_SCOPE, comment, field_name, value,
        )
    cmp_value = _canonical_fact_value(field_name, value)
    if any(
        fact.get("field") == field_name and fact.get("value") == cmp_value
        for fact in (person.get("facts") or [])
    ):
        return _recall_case(
            fact_id, STATUS_UNREPLAYABLE, REASON_ALREADY_PRESENT, comment, field_name, value,
        )
    if any(getattr(p, field_name) == cmp_value for p in persons_by_key.get(key, ())):
        if replay.corpus_readability:
            return _recall_case(
                fact_id, STATUS_UNREPLAYABLE, REASON_TRUNCATED, comment, field_name, value,
            )
        return _recall_case(fact_id, STATUS_NOW_FOUND, None, comment, field_name, value)
    return _recall_case(
        fact_id, STATUS_STILL_MISSING, None, comment, field_name, value,
    )


def _classify_recall(export: ReviewExport, replay, rec: dict,
                     persons_by_key: dict,
                     scope: frozenset[PersonKey] | None = None) -> HarnessCase:
    """Classify one live recall report (verdict ``missing``) against the
    whole-graph replay.  The kind comes from the record's store-validated
    ``recall_kind``; a record whose payload the real store API cannot
    produce (only possible in a hand-edited sidecar) is malformed, never
    guessed."""
    recall_kind = rec.get("recall_kind")
    if recall_kind == "person":
        return _classify_recall_person(export, replay, rec, scope)
    if recall_kind == "fact":
        return _classify_recall_fact(export, replay, rec, persons_by_key, scope)
    return _recall_case(
        rec["fact_id"], STATUS_UNREPLAYABLE, REASON_MALFORMED_RECALL, rec.get("comment") or "",
    )


def _identity_note_reproduced(replay, owner, prefix: str) -> bool:
    """Does the replayed graph still carry this identity-note kind on the
    owner's identity key?

    Matching is by kind + owner + note prefix only: the note's reason text
    is an opaque statement of the disagreement (M070/S01), never part of
    the question."""
    return any(
        judgment.kind == review_replay.KIND_IDENTITY_NOTE
        and judgment.owner == owner
        and judgment.note.startswith(prefix)
        for judgment in replay.rejections
    )


def _identity_note_case(
    fact_id: str,
    verdict: str,
    fact_kind: str,
    status: str,
    answer: str,
    document_url: str | None,
    comment: str,
    reason: str | None = None,
) -> HarnessCase:
    """One classified identity-note verdict.

    ``answer`` is the replay's own answer word in ``derived_now``
    (``still_split`` / ``rejoined`` / ``split`` / ``merged`` /
    ``not_merged`` / ``not_derived``); the report status remains the shared
    warning vocabulary, so existing consumers keep working."""
    return HarnessCase(
        fact_id, verdict, status, fact_kind, None, None,
        reason, document_url, answer, comment,
    )


def _classify_identity_note(
    export: ReviewExport,
    replay,
    fact: FactEntry,
    rec: dict,
    owner,
    note_text: str,
    document_url: str | None,
) -> HarnessCase:
    """Answer one identity-layer note with the M070/S01 replay questions.

    The three state notes get a defined question against the replay's
    canonical identity index (the exact index ``get_or_create_person``
    built):

    - ``Identity kept distinct`` -- are two or more canonical identities
      still indexed under the owner's name?  Yes: still split
      (``still_rejected``, conservative).  Exactly one: the split has
      dissolved (``rejection_lifted``, gated on the whole-store
      readability).  None: the identity is absent (``not-derived``).
    - ``Possible distinct person merged`` -- did the replay keep the two
      conflicting mentions apart?  Two or more canonical identities: the
      merge no longer happens, so the complaint is lifted (gated).  One
      identity with the merge note reproduced: still merged
      (``still_rejected``).  Otherwise the note no longer arises
      (``not-derived``).
    - ``Place spellings merged`` -- does the replay still state the merge
      note, or do the curated place groups still fold the two spellings?
      Either: still merged (``still_rejected``).  The fold no longer holds:
      lifted (gated).  A note whose shape does not parse returns ``None``
      so the caller keeps the generic refusal -- never guessed.

    ``Sources disagree on`` keeps its explicit sources-disagree refusal: it
    is a value-level plurality note, not a split/rejoin/merge state, and a
    lift claim the note cannot carry is never made.  A note shape the
    regexes do not recognize returns ``None`` so the caller keeps the
    generic identity-note refusal -- never guessed.
    """
    fact_id = fact.fact_id
    verdict = rec["verdict"]
    fact_kind = fact.kind
    comment = rec.get("comment") or ""

    if note_text.startswith("Identity kept distinct"):
        keys = replay.identity_keys_for(owner)
        if len(keys) > 1:
            return _identity_note_case(
                fact_id, verdict, fact_kind, STATUS_STILL_REJECTED,
                "still_split", document_url, comment,
            )
        if len(keys) == 1:
            if replay.corpus_readability:
                return _identity_note_case(
                    fact_id, verdict, fact_kind, STATUS_UNREPLAYABLE,
                    "rejoined", document_url, comment, REASON_TRUNCATED,
                )
            return _identity_note_case(
                fact_id, verdict, fact_kind, STATUS_REJECTION_LIFTED,
                "rejoined", document_url, comment,
            )
        return _identity_note_case(
            fact_id, verdict, fact_kind, STATUS_NOT_DERIVED,
            "not_derived", document_url, comment,
        )

    if note_text.startswith("Possible distinct person merged:"):
        keys = replay.identity_keys_for(owner)
        if len(keys) > 1:
            answer = "split"
            if replay.corpus_readability:
                return _identity_note_case(
                    fact_id, verdict, fact_kind, STATUS_UNREPLAYABLE,
                    answer, document_url, comment, REASON_TRUNCATED,
                )
            return _identity_note_case(
                fact_id, verdict, fact_kind, STATUS_REJECTION_LIFTED,
                answer, document_url, comment,
            )
        if _identity_note_reproduced(
            replay, owner, "Possible distinct person merged:",
        ):
            return _identity_note_case(
                fact_id, verdict, fact_kind, STATUS_STILL_REJECTED,
                "merged", document_url, comment,
            )
        return _identity_note_case(
            fact_id, verdict, fact_kind, STATUS_NOT_DERIVED,
            "not_derived", document_url, comment,
        )

    if note_text.startswith("Sources disagree on"):
        return _identity_note_case(
            fact_id, verdict, fact_kind, STATUS_UNREPLAYABLE,
            "not_derived", document_url, comment, REASON_SOURCES_DISAGREE,
        )

    if note_text.startswith("Place spellings merged:"):
        if _identity_note_reproduced(replay, owner, "Place spellings merged:"):
            return _identity_note_case(
                fact_id, verdict, fact_kind, STATUS_STILL_REJECTED,
                "merged", document_url, comment,
            )
        match = _IDENTITY_PLACE_SPELLINGS_RE.match(note_text)
        if match is None:
            return None
        if canonical_place(match.group("first")) == canonical_place(match.group("second")):
            # The curated groups still fold the two stated spellings: the
            # merge decision is still in force even though this corpus no
            # longer emits the note (a different document order, not a
            # policy change), so the reviewer's complaint is NOT resolved
            # -- never a lift claim.
            return _identity_note_case(
                fact_id, verdict, fact_kind, STATUS_STILL_REJECTED,
                "merged", document_url, comment,
            )
        # The curated fold no longer holds: the engine would no longer
        # merge these spellings, so the complaint is answered -- lift it,
        # gated on the whole-store readability (MEM110).
        if replay.corpus_readability:
            return _identity_note_case(
                fact_id, verdict, fact_kind, STATUS_UNREPLAYABLE,
                "not_merged", document_url, comment, REASON_TRUNCATED,
            )
        return _identity_note_case(
            fact_id, verdict, fact_kind, STATUS_REJECTION_LIFTED,
            "not_merged", document_url, comment,
        )

    return None


def _classify_warning(export: ReviewExport, replay, fact: FactEntry,
                      rec: dict, edges_by_url: dict) -> HarnessCase:
    """Classify one resolved verdict on an INV-03 warning against the
    whole-graph replay.

    The question, per judgment kind: does the current engine, replaying
    the stored corpus, still make this judgment?

    - ``still_rejected`` -- the replayed graph's judgment indexes carry
      the matching judgment.  Conservative, reportable whenever
      reproduced: a reproduced judgment was derived from readable stored
      text, and ties across same-named split identities resolve this way
      (the D039 precedent).
    - ``rejection_lifted`` -- no matching judgment AND the structure the
      judgment withheld now exists AND both honesty gates pass: the
      judgment's cited document readable and whole (the url-citing
      kinds only -- refusals and lifespan flags cite no url), and the
      whole store untruncated and readable (``corpus_readability``
      empty: graph state is corpus-global, so ANY unreadable document
      can fabricate a lift -- MEM110).
    - ``not-derived`` -- the candidate no longer arises on the stored
      corpus: no matching judgment, no withheld structure.  On incorrect
      verdicts this still counts still_wrong (the reviewer's missing
      edge/flag persists, by a different cause); on correct verdicts it
      counts correct -- NOT a regression.

    Judgments whose note cannot be honestly answered never reach the
    indexes: a partially-named owner (D-08) can never win a match, an
    identity-layer note whose shape no defined question covers keeps the
    generic identity-note refusal (M070/S01), and an unrecognized note
    format is never guessed.
    """
    verdict = rec["verdict"]
    comment = rec.get("comment") or ""
    entry = fact.entry
    note = entry.get("text") or ""
    document_url = entry.get("document_url")

    owner = export.person_keys.get(fact.owner.get("id"))
    if owner is None or not owner.is_matchable:
        # D-08: a key missing either part matches nothing -- such a
        # judgment can never win a replay match, so it is never claimed
        # lifted (the honest answer, not a synonym for disagreement).
        return HarnessCase(
            fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, None, None,
            REASON_PARTIAL_NAME, document_url, None, comment,
        )
    parsed = review_replay.parse_warning_note(note, export.variant_table)
    if parsed is None:
        # An unrecognized note format is never guessed into a judgment:
        # the harness only answers the note formats it knows the engine
        # produces.
        return HarnessCase(
            fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, None, None,
            REASON_UNRECOGNIZED_NOTE, document_url, None, comment,
        )
    if parsed.kind == review_replay.KIND_IDENTITY_NOTE:
        case = _classify_identity_note(
            export, replay, fact, rec, owner, parsed.reason or "", document_url,
        )
        if case is not None:
            return case
        # A recognized identity-note prefix whose shape has no defined
        # question is honestly unreplayable -- never guessed.
        return HarnessCase(
            fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, None, None,
            REASON_IDENTITY_NOTE, document_url, None, comment,
        )

    if parsed.kind == review_replay.KIND_PARENT_CHILD_REJECTION:
        # The note's carrier is the child; the rejected edge was the
        # ordered (parent -> child) pair on the judgment's cited
        # document (the fixed family-sheet path).
        parent_key = parsed.endpoints[0]
        still = (parent_key, owner, parsed.url) in replay.sheet_rejections
        structure = (parent_key, owner) in replay.parent_child_pairs
        blocker = _replay_blocker(export.documents, parsed.url)
    elif parsed.kind == review_replay.KIND_RELATIVE_REJECTION:
        # The carrier is the relative; the withheld edge is of that
        # type on the unordered pair (the note does not know which
        # side build_relationship made the parent, and neither does
        # the lift question need to: edge_types_by_pair is unordered).
        pair = frozenset((owner, parsed.endpoints[0]))
        still = (
            parsed.rel_type, parsed.pattern, parsed.url, pair
        ) in replay.relative_rejections
        structure = parsed.rel_type in replay.edge_types_by_pair.get(pair, frozenset())
        blocker = _replay_blocker(export.documents, parsed.url)
    elif parsed.kind == review_replay.KIND_MARRIAGE_REFUSAL:
        # The engine records the refusal on BOTH spouses, each naming
        # the other; the refused marriage is the unordered pair.
        pair = frozenset((owner, parsed.endpoints[0]))
        still = pair in replay.marriage_refusals
        structure = (
            _sorted_person_key_pair(owner, parsed.endpoints[0])
            in replay.recorded_marriages
        )
        blocker = None  # a refusal cites no url: no per-judgment gate
    elif parsed.kind == review_replay.KIND_MARRIAGE_KEPT_CONFLICT:
        # M047/S01: the marriage WAS recorded and the note marks a
        # death/marriage provenance conflict for the reviewer to
        # resolve. The question is whether the conflict still arises on
        # the replayed corpus: the replayed graph carries the note
        # (still_rejected) or recorded the marriage without it
        # (rejection_lifted). The note is attached to both spouses and
        # cites no url, so there is no per-judgment blocker.
        pair = frozenset((owner, parsed.endpoints[0]))
        still = pair in replay.marriage_conflicts
        structure = (
            _sorted_person_key_pair(owner, parsed.endpoints[0])
            in replay.recorded_marriages
        ) and (pair not in replay.marriage_conflicts)
        blocker = None
    elif parsed.kind == review_replay.KIND_LIFESPAN_FLAG:
        # The flag is the person's own "Sanity check:" note (any such
        # note on the owner key is the same judgment: the reason is an
        # opaque blob).  The withheld structure is the person existing
        # unflagged; no replayed person at all is not a lift.
        still = owner in replay.lifespan_flags
        structure = owner in frozenset(replay.person_keys.values())
        blocker = None  # a flag cites no url: no per-judgment gate
    else:  # review_replay.KIND_VISIT_CONFLICT
        # The conflict withheld the document's relatives from the
        # subject; the structure is any relationship edge carried by
        # that same evidence url touching the owner key.
        still = (owner, parsed.url) in replay.visit_conflicts
        structure = parsed.url is not None and any(
            owner in pair for pair in edges_by_url.get(parsed.url, frozenset())
        )
        blocker = _replay_blocker(export.documents, parsed.url)

    case_url = parsed.url or document_url
    if still:
        return HarnessCase(
            fact.fact_id, verdict, STATUS_STILL_REJECTED, fact.kind, None, None,
            None, case_url, None, comment,
        )
    if structure:
        if blocker is not None:
            return HarnessCase(
                fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, None, None,
                blocker, case_url, None, comment,
            )
        if replay.corpus_readability:
            # Any unreadable store file (truncated or rotted) can have
            # fabricated the graph state a lift claim would rest on:
            # the claim is withheld, never guessed (MEM110).
            return HarnessCase(
                fact.fact_id, verdict, STATUS_UNREPLAYABLE, fact.kind, None, None,
                REASON_TRUNCATED, case_url, None, comment,
            )
        return HarnessCase(
            fact.fact_id, verdict, STATUS_REJECTION_LIFTED, fact.kind, None, None,
            None, case_url, None, comment,
        )
    return HarnessCase(
        fact.fact_id, verdict, STATUS_NOT_DERIVED, fact.kind, None, None,
        None, case_url, None, comment,
    )


def _classify_fact(export: ReviewExport, derived: DerivedIndex, fact: FactEntry,
                   rec: dict) -> HarnessCase:
    """Classify one resolved verdict against the replayed derivation."""
    verdict = rec["verdict"]
    comment = rec.get("comment") or ""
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
        still = (key, field_name, _canonical_fact_value(field_name, value)) in derived.person_facts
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
        still = (pair, field_name, _canonical_fact_value(field_name, value)) in derived.marriage_facts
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


def classify(export: ReviewExport, derived, verdicts: dict[str, dict],
             replay=None, *, scope: frozenset[PersonKey] | None = None) -> list[HarnessCase]:
    """Classify every resolved record against the replays.

    Iterates ``review_verdicts.VerdictStore.for_index(...).resolved()``
    plus ``.recalls()`` output (cleared tombstones already dropped).
    The fact kind comes from the index, never from the verdict record's
    free-form ``fact_kind`` (S03 known limitation 2).  A verdict for a
    fact id the export lacks is real sidecar drift (the store's
    ``record`` does not validate against the index) and is reported
    ``unknown-fact``.  The same status is reported when the id exists
    but the record's stored ``stable_key`` disagrees with the key that
    id computes now: a later crawl recycled the id, so the record
    judges a different fact (fail-closed -- the verdict is refused,
    the fact and the person are untouched, INV-03 shape).  A recall
    report (verdict ``missing``) routes to
    the recall classification BEFORE the export.facts_by_id lookup: a
    recall id is a content digest the export's fact ids can never equal,
    so the unknown-fact branch must never swallow it.

    ``derived`` (the extraction-level derivation index) is required by
    fact-kind verdicts, ``replay`` (the whole-graph replay) by warning-
    kind verdicts AND recall reports; run_harness builds each only when
    records of its kind exist, so through run_harness a warning case or
    a recall case is never reached with no replay built and a fact case
    never with no derivation index.  A direct caller violating that
    contract is refused loudly rather than misreported."""
    cases: list[HarnessCase] = []
    edges_by_url = _warning_edges_by_url(replay) if replay is not None else None
    persons_by_key = _replay_persons_by_key(replay) if replay is not None else None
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
        if verdict == "missing":
            # A recall report: never an export fact id (the store's
            # record_recall_* methods digest the id, and "missing" is
            # deliberately outside ALLOWED_VERDICTS) -- route BEFORE the
            # facts_by_id lookup so unknown-fact cannot swallow it.
            if replay is None:
                raise ValueError(
                    f"{export.index_path}: recall report {fact_id} reached with no "
                    "whole-graph replay built -- run_harness builds one whenever "
                    "recall reports exist (direct callers must pass replay)"
                )
            cases.append(_classify_recall(export, replay, rec, persons_by_key, scope))
            continue
        fact = export.facts_by_id.get(fact_id)
        if fact is None:
            cases.append(HarnessCase(fact_id, verdict or "", STATUS_UNKNOWN_FACT))
            continue
        # Fail-closed identity check (INV-03 shape: a failed check
        # rejects the verdict, never the fact or the person).  A later
        # crawl recycles fact ids, so the id alone does not prove the
        # record and this fact are the same thing: when the record
        # carries a non-empty stable_key and the id now computes a
        # different key, classifying it against this fact would attach
        # an old judgment to a different person.  Report it as
        # unknown-fact (the export does not contain the fact the record
        # judged) and keep the status/schema unchanged so the gate's
        # unknown_facts accounting still sees it.  Keyless records (the
        # pre-stable_key legacy path) keep today's behaviour.
        stored_key = rec.get("stable_key")
        if stored_key and stored_key != review_verdicts.stable_key_for_fact(fact):
            cases.append(HarnessCase(fact_id, verdict or "", STATUS_UNKNOWN_FACT))
            continue
        if fact.kind == "warning":
            if replay is None:
                raise ValueError(
                    f"{export.index_path}: warning verdict {fact_id} reached with no "
                    "whole-graph replay built -- run_harness builds one whenever "
                    "warning-kind verdicts exist (direct callers must pass replay)"
                )
            cases.append(_classify_warning(export, replay, fact, rec, edges_by_url))
        else:
            if derived is None:
                raise ValueError(
                    f"{export.index_path}: fact verdict {fact_id} reached with no "
                    "derivation index built -- run_harness builds one whenever "
                    "fact-kind verdicts exist (direct callers must pass derived)"
                )
            cases.append(_classify_fact(export, derived, fact, rec))
    cases.sort(key=lambda case: case.fact_id)
    return cases


def _count_cases(cases: list[HarnessCase]) -> dict[str, int]:
    """The report's counts.  Fact and warning verdicts are counted
    together (REPORT_SCHEMA_VERSION 2): the reviewer's question -- is
    the engine still wrong, fixed, or regressing -- is one question per
    verdict, whichever replay answered it.  incorrect + still_rejected
    and incorrect + not-derived are still_wrong (the reviewer's missing
    edge/flag persists); incorrect + rejection_lifted is fixed; correct
    + rejection_lifted is a regression; a correct still_rejected or a
    correct not-derived is correct (the approved judgment persists /
    nothing disapproved entered the graph).

    REPORT_SCHEMA_VERSION 3 adds the recall counts (M004/S04, the
    MEM131 pattern extended): ``missing`` totals every live recall
    report, ``still_missing``/``now_found`` are its outcome subsets,
    and an unreplayable recall case folds into the existing shared
    ``unreplayable`` bucket beside polarity verdicts' own.

    REPORT_SCHEMA_VERSION 5 adds ``recall_out_of_scope`` (M093/S03): the
    out-of-scope subset of ``missing``, counted on the same
    total-with-subsets shape.  ``missing`` still counts every live recall
    report exactly once and ``still_missing`` is never incremented for an
    out-of-scope answer -- an unasked question is not a floor
    degradation."""
    counts = {
        "incorrect": 0,
        "still_wrong": 0,
        "fixed": 0,
        "unreplayable": 0,
        "correct": 0,
        "regressions": 0,
        "unknown": 0,
        "missing": 0,
        "still_missing": 0,
        "now_found": 0,
        "recall_out_of_scope": 0,
    }
    for case in cases:
        if case.status == STATUS_UNKNOWN_FACT:
            counts["unknown"] += 1
        elif case.verdict == "missing":
            counts["missing"] += 1
            if case.status == STATUS_OUT_OF_SCOPE:
                counts["recall_out_of_scope"] += 1
            elif case.status == STATUS_STILL_MISSING:
                counts["still_missing"] += 1
            elif case.status == STATUS_NOW_FOUND:
                counts["now_found"] += 1
            elif case.status == STATUS_UNREPLAYABLE:
                counts["unreplayable"] += 1
        elif case.verdict == "incorrect":
            counts["incorrect"] += 1
            if case.status in (STATUS_STILL_DERIVED, STATUS_STILL_REJECTED,
                               STATUS_NOT_DERIVED):
                counts["still_wrong"] += 1
            elif case.status == STATUS_FIXED:
                counts["fixed"] += 1
            elif case.status == STATUS_REJECTION_LIFTED:
                counts["fixed"] += 1
            elif case.status == STATUS_UNREPLAYABLE:
                counts["unreplayable"] += 1
        else:
            counts["correct"] += 1
            if case.status == STATUS_NO_LONGER_DERIVED:
                counts["regressions"] += 1
            elif case.status == STATUS_REJECTION_LIFTED:
                counts["regressions"] += 1
            elif case.status == STATUS_UNREPLAYABLE:
                counts["unreplayable"] += 1
    return counts


# ----------------------------------------------------------------------
# Wiring + report rendering
# ----------------------------------------------------------------------


def _run_scope_summary_path(index_path: Path) -> Path:
    """The sibling ``<base>_scope_summary.json`` of a ``<base>_review.json``
    index: the run wrote both terminal artefacts into the same directory
    under the same base name, so the file replace is exact, never a glob."""
    stem = index_path.stem
    base = stem[:-len("_review")] if stem.endswith("_review") else stem
    return index_path.parent / f"{base}_scope_summary.json"


def _inferred_scope(index_path: Path, export, replay) -> frozenset | None:
    """The run's blood-eligibility ring as identity keys, read from the run's
    own scope artefact (M093/S03 -- the wiring the review required change 2
    asks for): for a ``gated``/``gated-override`` posture the replay's ring
    (``kinship.blood_scope_ids`` over the replay graph, rooted at the
    export's depth-0 subject, the single explicit subject a gated run is
    allowed to name) mapped through ``replay.person_keys``; for a ``full``
    posture or a run with no scope artefact, ``None`` -- the ungated case
    whose answers stay byte-identical to the pre-gate harness.

    Records nothing, fetches nothing; the artefact read is counts-only (the
    nine-key posture record carries no names, INV-05).  A gated posture
    whose ring cannot be computed raises ValueError -- a gated run reported
    as ungated would misread its own floor degradation as ``still_missing``,
    exactly the misattribution STATUS_OUT_OF_SCOPE exists to prevent, so a
    missing root is never silently forgiven.
    """
    scope_path = _run_scope_summary_path(index_path)
    if not scope_path.is_file():
        return None
    try:
        posture = json.loads(scope_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(
            f"scope artefact {scope_path} is unreadable: {exc}") from exc
    if not isinstance(posture, dict) or posture.get("gate_scope") not in (
        "gated", "gated-override",
    ):
        return None
    # The gated root: the export's depth-0 subject identity key.  A gated
    # run has exactly one explicit subject (pre-flight refusal), so the
    # sort keeps this deterministic for a legacy multi-subject export.
    key_given = key_surname = None
    for key, (_given, _surname, depth) in sorted(
        review_replay._export_subjects(export).items(),
        key=lambda item: (item[0], item[1][2]),
    ):
        if depth == 0:
            key_given, key_surname = key
            break
    if key_given is None:
        raise ValueError(
            f"gated posture record {scope_path} has no depth-0 subject in "
            f"{index_path}: the replay root is underivable"
        )
    root_id = next(
        (
            person_id for person_id in sorted(replay.person_keys)
            if replay.person_keys[person_id].given == key_given
            and replay.person_keys[person_id].surname == key_surname
        ),
        None,
    )
    if root_id is None:
        raise ValueError(
            f"gated posture record {scope_path} names a subject the replay "
            f"graph does not hold: the scope ring is underivable"
        )
    ring_ids = kinship.blood_scope_ids(replay.graph, root_id)
    return frozenset(
        replay.person_keys[person_id]
        for person_id in ring_ids
        if person_id in replay.person_keys
    )


def run_harness(index_path: Path | str, *,
                scope: frozenset[PersonKey] | None = None) -> HarnessReport:
    """Load the export, replay the current engine (extraction derivations
    for fact verdicts, the whole-graph rebuild for warning verdicts and
    recall reports), and classify every resolved record.  Reads only;
    writes nothing.

    Each replay index is built lazily and only when records of its kind
    exist (cost discipline): a fact-only corpus never builds the whole-
    graph replay, a warning-only or recall-only corpus never builds the
    derivation index (a recall report's id is a content digest the
    export's fact ids can never equal, so recall records need the replay
    and only the replay).  A warning or recall case reached with no
    replay is unreachable by construction -- classify() refuses the
    impossible loudly if a direct caller ever violates the contract.

    ``scope`` is the optional in-scope identity-key set the run's blood-
    eligibility gate allows (M093/S03), computed by the caller with
    ``kinship.blood_scope_ids`` over this replay graph rooted at the
    export's recorded subject and mapped through ``replay.person_keys``;
    ``None`` means the caller did not supply one -- and for an explicit
    value that remains exactly the caller's statement.  When ``scope`` is
    ``None``, the run's own sibling ``<base>_scope_summary.json`` decides
    (review required change 2: the product surface must wire this): a
    ``gated``/``gated-override`` posture infers the ring over the replay
    graph (see :func:`_inferred_scope`); a ``full`` posture or no artefact
    leaves every answer byte-identical to the pre-gate harness."""
    export = load_review_export(index_path)
    store = review_verdicts.VerdictStore.for_index(export.index_path)
    records = dict(store.resolved())
    records.update(store.recalls())
    classifiable: dict[str, dict] = {}
    for fact_id, rec in records.items():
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
        # Partition the resolvable records by index fact kind (unknown
        # fact ids need neither index; recall reports need only the
        # whole-graph replay -- their id is never an export fact id).  A
        # fact-only corpus runs at today's speed: no whole-graph replay
        # is built for it.
        needs_derived = needs_replay = False
        for fact_id, rec in classifiable.items():
            if rec.get("verdict") == "missing":
                needs_replay = True
                continue
            fact = export.facts_by_id.get(fact_id)
            if fact is None:
                continue
            if fact.kind == "warning":
                needs_replay = True
            else:
                needs_derived = True
        derived = replay_derivations(export) if needs_derived else None
        replay = review_replay.replay_graph(export) if needs_replay else None
        if scope is None and replay is not None:
            scope = _inferred_scope(Path(index_path), export, replay)
        cases = classify(export, derived, classifiable, replay, scope=scope)
    return HarnessReport(counts=_count_cases(cases), cases=cases)


def _case_line(case: HarnessCase) -> str:
    if case.status == STATUS_UNKNOWN_FACT:
        return (
            f"{case.fact_id} -> unknown-fact (this export either lacks the fact "
            "or its fact_id now names a different fact -- the id was recycled "
            "by a later crawl)"
        )
    parts = [case.fact_id, f"[{case.kind}]"]
    if case.field is not None or case.value is not None:
        # A warning verdict carries no field/value (its status and
        # reason carry the answer), and a relationship fact has no
        # field/value either: the placeholder would read "None=None".
        parts.append(f"{case.field}={case.value}")
    parts.append(f"-> {case.status}")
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
    """The human report: one counts summary line first (the counts
    include warning verdicts and recall reports, both classified by the
    whole-graph replay -- stated on the line, so a v2-era reader cannot
    mistake the semantics), then one line per case (record id, kind,
    field=value, status, cited document, and the reviewer's comment
    where there is one).  Record ids carry no names, so the whole report
    is INV-05-safe console output."""
    counts = report.counts
    summary = (
        f"review harness: {counts['incorrect']} incorrect verdict(s): "
        f"{counts['still_wrong']} still-wrong, {counts['fixed']} fixed, "
        f"{counts['unreplayable']} unreplayable; "
        f"{counts['correct']} correct verdict(s): {counts['regressions']} no-longer-derived; "
        f"{counts['unknown']} unknown fact id(s); "
        f"{counts['missing']} recall report(s): {counts['still_missing']} still-missing, "
        f"{counts['now_found']} now-found, {counts['recall_out_of_scope']} out-of-scope "
        "(counts include warning verdicts and recall reports, both answered by whole-graph replay)"
    )
    lines = [summary]
    lines.extend(_case_line(case) for case in report.cases)
    return "\n".join(lines)


def format_json(report: HarnessReport) -> str:
    """A schema_version 5 machine-readable report -- WITHOUT comments
    (the human report is where a reviewer's free text belongs; the JSON
    is for scripted before/after measurement and must stay name-free and
    comment-free).  Version 4 closed finding 19a ("Identity kept
    distinct" notes gain a replay question); version 5 (M093/S03) adds
    the out-of-scope recall answer (status ``out_of_scope``) and the
    ``recall_out_of_scope`` counts key, so a gated run's "the engine was
    never asked" answer cannot be read as ``still_missing`` in a
    pinned-version report.  The case shape is unchanged (kind="warning",
    field/value None, status and reason carry the answer).  Recall cases
    keep kind="recall" with the fact kind's field/value (a claimed vital
    value, never a name -- recall ids are content digests) and
    verdict="missing"."""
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
        help="Print a schema_version-3 JSON report instead of the human report "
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