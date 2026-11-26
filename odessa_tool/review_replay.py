"""Offline whole-graph replay for warning-verdict classification (M004/S03).

Where the extraction-level harness (review_harness.replay_derivations,
D039) answers "does the engine still DERIVE this fact from the stored
text?", warning verdicts are whole-graph judgments (INV-03 notes: the
INV-03 rejections, refusals, withholdings and lifespan flags the crawler
recorded as notes), and answering them needs graph state: already-
recorded birth data, node splits, parent sets and edge history. This
module rebuilds that state offline: it replays the review export's
stored documents through the REAL engine -- one
``crawl.process_search_hit`` call (the per-hit seam extracted in
M004/S03 T01) per (subject, document) pair -- and exposes the replayed
``PersonGraph`` plus the judgment indexes and corpus-readability gate
the harness's warning classification reads. Engine changes flow into
the replay automatically because the replay runs the engine's own code
path, never a harness-side copy.

Determinism and shape (must-have 5):

- Subjects are the export's identity keys (``person_identity_key`` with
  the export's variant table, INV-02: exact normalization only, no edit
  distance), deduplicated per key with the first person-id-order
  representative spelling -- the same subject-dedup semantics
  ``review_harness.replay_derivations`` uses: suffixed export people
  share a key and are ONE extraction subject, matching crawl semantics
  where the BFS resolves the default identity for a name.
- The subject x document cross-product (sorted keys x sorted stored
  urls) is a deliberate SUPERSET of the pairs the original crawl ran:
  every BFS subject is a graph person, and every document the crawl
  processed is stored (INV-01), but the cross-product also re-runs
  pairs the crawl never reached (a person mentioned in a document that
  was only ever processed from another subject's search). The replayed
  graph is therefore an honest superset state: it can carry people and
  judgments the original crawl never produced -- that property is
  documented and pinned by test. It is also why the replayed graph's
  judgment identities are matched by identity KEY (and type/url/
  pattern), never by node id: the cross-product's processing order is
  not the crawl's, so which same-named node plays "default" can differ
  where several same-named people share one key. The opaque reason
  text is likewise not part of a judgment's identity.
- No BFS growth and no generation assignments: ``queue=None`` (the
  seam's no-queue path -- ``config`` is never read there, so ``None``
  is legal) and ``set_generation_root`` is never called; judgments do
  not consult generations.

Honesty:

- Annotation-only (D040): the replay reads the export and writes
  nothing anywhere -- no file, no log, no socket, no subprocess. The
  module's logger is silent by construction (NullHandler attached,
  ``propagate=False``): the engine's warning lines are swallowed, and
  nothing the replay does can grow a log file.
- ``corpus_readability`` collects every stored url that is truncated or
  whose store file is unreadable. Graph state is corpus-global: ANY
  unreadable document can fabricate a "rejection lifted" claim (the
  judgment's provoking row may have fallen beyond the cut or rotted
  away), so the gate is global (MEM110: lost evidence is never
  improvement).
- Identity-layer notes (Identity kept distinct / Possible distinct
  person merged / Sources disagree / Place spellings merged) are
  recognized and carried as their own kind. The replay exposes the
  graph's canonical identity index (``GraphReplay.identity_index``,
  ``identity_keys_for``) so the harness can answer the split/rejoin/merge
  state questions against the live population; the value-level
  ``Sources disagree`` note keeps its documented refusal. Unrecognized
  note formats parse to None and are never guessed.

Import discipline (avoids the import cycle): ``review_harness`` imports
this module; this module imports only stdlib plus ``odessa_tool.crawl``
/ ``.graph`` / ``.normalization`` and takes the LOADED review export as
a parameter -- never ``review_harness`` itself, never the HTTP-serving
explorer layer.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from . import crawl
from .graph import PersonGraph
from .normalization import PersonKey, VariantTable, person_identity_key

__all__ = [
    "KIND_IDENTITY_NOTE",
    "KIND_LIFESPAN_FLAG",
    "KIND_MARRIAGE_KEPT_CONFLICT",
    "KIND_MARRIAGE_REFUSAL",
    "KIND_PARENT_CHILD_REJECTION",
    "KIND_RELATIVE_REJECTION",
    "KIND_VISIT_CONFLICT",
    "GraphReplay",
    "ParsedWarning",
    "WarningJudgment",
    "parse_warning_note",
    "replay_graph",
]

# The replay's own logger, deliberately silent: NullHandler attached and
# propagation off, so the engine's warning/INFO lines (passed this
# logger inside the seam) and this module's own future lines write
# nothing anywhere -- not to a file, not to the "odessa" logger tree.
_logger = logging.getLogger("odessa.review_replay")
_logger.addHandler(logging.NullHandler())
_logger.propagate = False


# ----------------------------------------------------------------------
# The judgment kinds (the INV-03 note producers, crawl.py)
# ----------------------------------------------------------------------

KIND_PARENT_CHILD_REJECTION = "parent_child_rejection"
KIND_RELATIVE_REJECTION = "relative_rejection"
KIND_MARRIAGE_REFUSAL = "marriage_refusal"
KIND_MARRIAGE_KEPT_CONFLICT = "marriage_kept_conflict"
KIND_VISIT_CONFLICT = "visit_conflict"
KIND_LIFESPAN_FLAG = "lifespan_flag"
KIND_IDENTITY_NOTE = "identity_note"

# The pattern name of the family-sheet parent-child fact path -- the
# producer of the sheet-rejection notes (crawl.py's parent_child_facts
# loop). The extraction layer emits this pattern name for no other
# candidate, so it separates sheet rejections from relatives-loop
# rejections, which can share the "Not linked as parent-child to ..."
# wording with a different pattern (prose/list patterns).
_SHEET_PC_PATTERN = "family_sheet_parent_child_fact"

# The engine's identity-layer notes (graph.py), recognized and given
# their own kind marker so review_harness can ask the split/rejoin/merge
# replay question (M070/S01).  The marker is what keeps them distinct
# from an unrecognized note format, which is never guessed.
_IDENTITY_NOTE_PREFIXES = (
    "Identity kept distinct",
    "Possible distinct person merged:",
    "Sources disagree on",
    "Place spellings merged:",
)


# The engine's exact note formats (crawl.py), pinned by the corpus test
# against real producer output. Endpoint names are captured whole and
# resolved through person_identity_key; the reason substring is an
# opaque blob on purpose -- a changed sanity rule states a different
# reason but is still the same judgment, so the identity is
# endpoints + type + url + pattern only.
#
# parent-child sheet rejection (owner=child, the note carrier):
#   "Not linked as parent-child to {parent}: {reason} "
#   "(pattern family_sheet_parent_child_fact, source {url})"
# relatives-loop rejection (owner=relative, the note carrier):
#   "Not linked as {parent-child|spouse|sibling} to {subject}: {reason} "
#   "(pattern {pattern}, source {url})"
# Both come from one producer family with identical tails, so one regex
# parses both and the fixed sheet pattern name picks the kind.
_NOT_LINKED_RE = re.compile(
    r"^Not linked as (?P<type>parent-child|spouse|sibling) to (?P<name>.+?): "
    r"(?P<reason>.*?) \(pattern (?P<pattern>[^,]+), source (?P<url>\S+)\)$"
)

# marriage refusal (attached to BOTH spouses, each naming the other):
#   "Marriage to {spouse}: not recorded..." -- verbatim:
#   "Marriage to {spouse display name} not recorded: {reason}"
_MARRIAGE_REFUSAL_RE = re.compile(
    r"^Marriage to (?P<spouse>.+?) not recorded: (?P<reason>.+)$"
)

# marriage kept with a death/marriage conflict (M047/S01, D047; attached
# to BOTH spouses, each naming the other):
#   "Marriage to {spouse display name} kept with death/marriage conflict: {reason}"
# No overlap with the refusal regex above -- that one keys on
# "not recorded:", this one on "kept with death/marriage conflict:".
_MARRIAGE_KEPT_CONFLICT_RE = re.compile(
    r"^Marriage to (?P<spouse>.+?) kept with death/marriage conflict: (?P<reason>.+)$"
)

# visit conflict (owner=subject; the url is parsed from the text --
# this kind has no "... (pattern ..., source ...)" tail, so the
# exporter's own "source (\S+)\)" regex leaves its document_url None):
#   "Relatives from {url} not linked to this person: {conflict} "
#   "-- likely a different same-named person's document."
_VISIT_CONFLICT_RE = re.compile(
    r"^Relatives from (?P<url>\S+?) not linked to this person: "
    r"(?P<reason>.*?) -- likely a different same-named person's document\.$"
)

# lifespan flag (owner=the flagged person):
#   "Sanity check: {reason}"
_LIFESPAN_RE = re.compile(r"^Sanity check: (?P<reason>.+)$")


@dataclass(frozen=True)
class ParsedWarning:
    """One parsed INV-03 note: its judgment kind plus the match-relevant
    fields, with the engine's reason text kept as an opaque blob.

    ``endpoints`` holds the *other* endpoint keys parsed from the note
    text (the owner -- the person the note is recorded on -- is supplied
    by the caller, which knows the carrier). ``url``/``pattern`` are the
    cited document and extraction pattern for the kinds that carry one.
    """

    kind: str
    rel_type: str | None
    reason: str | None
    endpoints: tuple[PersonKey, ...]
    url: str | None
    pattern: str | None


def _name_key(display_name: str, variant_table: VariantTable) -> PersonKey:
    """Resolve a note's endpoint display name ("Given [Middle] Surname",
    the engine's ``Person.display_name()`` shape) to an identity key.

    The last word is the surname, the rest the given name -- the inverse
    of ``Person.display_name``'s composition. A name that resolves with
    a missing part yields a non-matchable key (D-08): such a judgment
    can never win a replay match, which is exactly the honest answer.
    """
    name = display_name.strip()
    if not name:
        return PersonKey(given="", surname="")
    if " " in name:
        given, surname = name.rsplit(" ", 1)
    else:
        given, surname = "", name
    return person_identity_key(given, surname, variant_table)


def parse_warning_note(text: str, variant_table: VariantTable) -> ParsedWarning | None:
    """Parse one INV-03 note into a structured judgment, or None.

    Handles exactly the engine's five judgment-note formats plus the
    four recognized-but-not-replayed identity-note prefixes; anything
    else returns None (an unrecognized note is never guessed into a
    judgment). The reason substring is captured as an opaque blob and
    deliberately carries no identity: two notes stating the same
    judgment under different rule texts parse to the same
    (kind, rel_type, endpoints, url, pattern) -- see
    :class:`WarningJudgment`."""
    if not text:
        return None
    match = _NOT_LINKED_RE.match(text)
    if match:
        rel_type = match.group("type")
        pattern = match.group("pattern")
        kind = (
            KIND_PARENT_CHILD_REJECTION
            if rel_type == "parent-child" and pattern == _SHEET_PC_PATTERN
            else KIND_RELATIVE_REJECTION
        )
        return ParsedWarning(
            kind=kind,
            rel_type=rel_type,
            reason=match.group("reason"),
            endpoints=(_name_key(match.group("name"), variant_table),),
            url=match.group("url"),
            pattern=pattern,
        )
    match = _MARRIAGE_KEPT_CONFLICT_RE.match(text)
    if match:
        return ParsedWarning(
            kind=KIND_MARRIAGE_KEPT_CONFLICT,
            rel_type=None,
            reason=match.group("reason"),
            endpoints=(_name_key(match.group("spouse"), variant_table),),
            url=None,
            pattern=None,
        )
    match = _MARRIAGE_REFUSAL_RE.match(text)
    if match:
        return ParsedWarning(
            kind=KIND_MARRIAGE_REFUSAL,
            rel_type=None,
            reason=match.group("reason"),
            endpoints=(_name_key(match.group("spouse"), variant_table),),
            url=None,
            pattern=None,
        )
    match = _VISIT_CONFLICT_RE.match(text)
    if match:
        return ParsedWarning(
            kind=KIND_VISIT_CONFLICT,
            rel_type=None,
            reason=match.group("reason"),
            endpoints=(),
            url=match.group("url"),
            pattern=None,
        )
    match = _LIFESPAN_RE.match(text)
    if match:
        return ParsedWarning(
            kind=KIND_LIFESPAN_FLAG,
            rel_type=None,
            reason=match.group("reason"),
            endpoints=(),
            url=None,
            pattern=None,
        )
    for prefix in _IDENTITY_NOTE_PREFIXES:
        if text.startswith(prefix):
            # The whole note is the opaque blob: the split/rejoin/merge
            # question (M070/S01) is answered from the identity index by
            # review_harness, not from anything extractable here.
            return ParsedWarning(
                kind=KIND_IDENTITY_NOTE, rel_type=None, reason=text,
                endpoints=(), url=None, pattern=None,
            )
    return None


# ----------------------------------------------------------------------
# The replay
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class WarningJudgment:
    """One judgment the replayed graph carries: a parsed INV-03 note plus
    its owner's identity key.

    ``identity`` is the judgment's match key: kind + type + owner +
    endpoints + url + pattern. The engine's reason text (``reason``) and
    the verbatim note (``note``) are deliberately NOT part of it -- a
    changed sanity rule states a different reason but is still the same
    judgment, so a changed rule cannot make a reproduced judgment look
    lifted."""

    kind: str
    owner: PersonKey
    rel_type: str | None
    endpoints: tuple[PersonKey, ...]
    url: str | None
    pattern: str | None
    reason: str | None
    note: str

    @property
    def identity(self) -> tuple:
        return (
            self.kind, self.rel_type, self.owner, self.endpoints,
            self.url, self.pattern,
        )


def _sorted_key_pair(key_a: PersonKey, key_b: PersonKey) -> tuple[PersonKey, PersonKey]:
    """A deterministic ordered pair of identity keys, sorted by their
    (given, surname) strings -- the same unordered-pair semantics
    review_harness applies to marriage keys (mirrored here; this module
    cannot import review_harness without the cycle)."""
    a, b = (key_a.given, key_a.surname), (key_b.given, key_b.surname)
    return (key_a, key_b) if a <= b else (key_b, key_a)


def _export_subjects(export) -> dict[tuple[str, str], tuple[str, str, int]]:
    """The replay's extraction subjects: the export's identity keys,
    deduplicated per key with the first person-id-order representative
    spelling and that representative's depth (bookkeeping only) -- the
    same subject-dedup semantics review_harness.replay_derivations
    uses."""
    subjects: dict[tuple[str, str], tuple[str, str, int]] = {}
    for person_id in sorted(export.people_by_id):
        person = export.people_by_id[person_id]
        given = person.get("primary_given") or ""
        surname = person.get("primary_surname") or ""
        key = export.person_keys[person_id]
        subjects.setdefault(
            (key.given, key.surname),
            (given, surname, person.get("depth_discovered") or 0),
        )
    return subjects


@dataclass
class GraphReplay:
    """The deterministic offline whole-graph replay of a review export.

    Attributes:

    - ``graph``: the replayed PersonGraph, rebuilt by the real engine
      (one ``crawl.process_search_hit`` call per (subject, document)
      pair over the sorted cross-product). It carries no generation
      assignments and no BFS growth -- judgments do not consult them.
    - ``person_keys``: replayed person id -> identity key, computed from
      the replayed persons' primary spellings through
      ``person_identity_key``, the same way the export loader keys
      export persons.
    - ``rejections``: every replayed person's notes parsed by the same
      ``parse_warning_note``, as per-kind records with owner key, other
      endpoint key(s), type, url and pattern (sorted, deterministic).
    - ``parent_child_pairs`` / ``edge_records``: the linked-edges index
      -- ordered (parent key, child key) pairs for parent-child edges,
      plus (type, pattern, unordered key pair) records for every edge,
      mirroring review_harness's relationship matching shapes.
    - ``edge_types_by_pair``: unordered key pair -> the relationship
      types recorded on it ("an edge of that type on the unordered
      pair", regardless of which pattern supplied it).
    - ``recorded_marriages``: sorted-pair identity keys of every
      recorded marriage (mirroring graph.recorded_marriages's sorted
      id-pair semantics, at key level).
    - ``sheet_rejections`` / ``relative_rejections`` / ``marriage_
      refusals`` / ``lifespan_flags`` / ``visit_conflicts``: the
      per-kind judgment indexes, keyed exactly the way the harness's
      per-kind questions match: (parent, child, url) for sheet
      rejections; (type, pattern, url, unordered key pair) for
      relatives-loop rejections; unordered key pairs for refused
      marriages; owner keys for lifespan flags; (owner key, url) for
      visit conflicts.
    - ``marriage_conflicts``: unordered key pairs carrying a
      "kept with death/marriage conflict" note (M047/S01). The
      marriage IS recorded -- the note marks a provenance conflict the
      reviewer resolves, so a lift claim must first see the conflict
      gone from the replayed graph.
    - ``corpus_readability``: every stored url that is truncated or
      whose store file is unreadable. Empty means the whole store is
      readable and whole; non-empty is the honesty gate's signal that
      the replayed graph state cannot be trusted to rule a judgment
      lifted (graph state is corpus-global).
    - ``identity_key_counts``: name identity key -> number of replayed
      persons carrying that key (the pre-M070 question shape).
    - ``identity_index``: a copy of the graph's canonical identity index
      ``(canonical given, canonical surname, canonical suffix) -> person
      id`` -- exactly ``get_or_create_person``'s index, so the replay can
      answer which side of a split/rejoin/merge a mention belongs to.
      ``identity_keys_by_person`` is its inverse for the replayed people,
      and ``identity_keys_for(name_key)`` returns every canonical key
      under one name (one key: one identity; two or more: a split).
    """

    graph: PersonGraph
    person_keys: dict[str, PersonKey]
    rejections: tuple[WarningJudgment, ...]
    parent_child_pairs: frozenset
    edge_records: frozenset
    edge_types_by_pair: dict[frozenset, frozenset]
    recorded_marriages: frozenset
    sheet_rejections: frozenset
    relative_rejections: frozenset
    marriage_refusals: frozenset
    marriage_conflicts: frozenset
    lifespan_flags: frozenset
    visit_conflicts: frozenset
    corpus_readability: frozenset
    identity_key_counts: dict  # PersonKey -> number of replayed persons with that key
    identity_index: dict[tuple[str, str, str | None], str]
    identity_keys_by_person: dict[str, tuple[str, str, str | None]]

    def identity_keys_for(
        self, key: PersonKey,
    ) -> tuple[tuple[str, str, str | None], ...]:
        """Every canonical identity-index key recorded under one name
        identity key, sorted (deterministic).

        Zero means the replayed graph holds no matchable identity under
        the name; one means a single identity (a split has been rejoined
        or never existed); two or more means same-named identities are
        still kept apart. This is the one question the identity-note
        classification asks, and it reads the graph's own index rather
        than a harness-side approximation."""
        return tuple(sorted(
            (
                index_key
                for index_key in self.identity_index
                if index_key[0] == key.given and index_key[1] == key.surname
            ),
            key=lambda index_key: (index_key[0], index_key[1], index_key[2] or ""),
        ))


def replay_graph(export) -> GraphReplay:
    """Deterministically rebuild the PersonGraph from the export's stored
    documents through the real engine seam.

    ``export`` is a loaded ``review_harness.ReviewExport`` (passed in as
    a parameter on purpose: importing review_harness here would close
    the review_harness -> review_replay import cycle). Reads only --
    nothing is written anywhere, and the replay's own logger is silent
    (annotation-only, D040).
    """
    graph = PersonGraph()
    variant_table = export.variant_table
    subjects = _export_subjects(export)
    urls = export.documents.stored_urls()

    for (_key_given, _key_surname), (given, surname, depth) in sorted(subjects.items()):
        for url in urls:
            text = export.documents.text(url)
            if text is None:
                # kind=absent or a rotted store file: nothing honest to
                # replay from this pair -- skipped, never guessed text.
                continue
            person = graph.get_or_create_person(given, surname, variant_table, depth)
            crawl.process_search_hit(
                graph, person, given, surname, text, url, depth,
                config=None, variant_table=variant_table, logger=_logger,
                queue=None,
            )

    person_keys = {
        person.id: person_identity_key(person.primary_given, person.primary_surname, variant_table)
        for person in graph.people()
    }

    judgments: list[WarningJudgment] = []
    for person in sorted(graph.people(), key=lambda p: p.id):
        owner = person_keys[person.id]
        for note in person.notes:
            parsed = parse_warning_note(note, variant_table)
            if parsed is not None:
                judgments.append(WarningJudgment(
                    kind=parsed.kind, owner=owner, rel_type=parsed.rel_type,
                    endpoints=parsed.endpoints, url=parsed.url, pattern=parsed.pattern,
                    reason=parsed.reason, note=note,
                ))
    judgments.sort(key=lambda j: (
        j.kind, j.owner.given, j.owner.surname, j.rel_type or "",
        j.url or "", j.pattern or "",
        tuple((e.given, e.surname) for e in j.endpoints), j.note,
    ))

    parent_child_pairs: set[tuple[PersonKey, PersonKey]] = set()
    edge_records: set[tuple[str, str, frozenset]] = set()
    edge_types_by_pair: dict[frozenset, set[str]] = {}
    for rel in graph.relationships():
        key_a = person_keys[rel.person_a]
        key_b = person_keys[rel.person_b]
        if rel.type == "parent-child":
            parent_child_pairs.add((key_a, key_b))
        pair = frozenset((key_a, key_b))
        edge_records.add((rel.type, rel.evidence.pattern_name, pair))
        edge_types_by_pair.setdefault(pair, set()).add(rel.type)

    # Per-kind judgment indexes, shaped for the harness's exact per-kind
    # matching (see GraphReplay's docstring). Owner keys can be
    # non-matchable (a partially-named person is a legal export person);
    # such records stay in the index and simply can never win a match.
    sheet_rejections = frozenset(
        (j.endpoints[0], j.owner, j.url)
        for j in judgments
        if j.kind == KIND_PARENT_CHILD_REJECTION and j.endpoints
    )
    relative_rejections = frozenset(
        (j.rel_type, j.pattern, j.url, frozenset((j.owner, *j.endpoints)))
        for j in judgments
        if j.kind == KIND_RELATIVE_REJECTION and j.endpoints
    )
    marriage_refusals = frozenset(
        frozenset((j.owner, *j.endpoints))
        for j in judgments
        if j.kind == KIND_MARRIAGE_REFUSAL and j.endpoints
    )
    marriage_conflicts = frozenset(
        frozenset((j.owner, *j.endpoints))
        for j in judgments
        if j.kind == KIND_MARRIAGE_KEPT_CONFLICT and j.endpoints
    )
    lifespan_flags = frozenset(j.owner for j in judgments if j.kind == KIND_LIFESPAN_FLAG)
    visit_conflicts = frozenset(
        (j.owner, j.url) for j in judgments if j.kind == KIND_VISIT_CONFLICT
    )

    corpus_readability = frozenset(
        url for url in export.documents.stored_urls()
        if export.documents.truncated(url) or export.documents.text(url) is None
    )

    identity_key_counts: dict = {}
    for pk in person_keys.values():
        identity_key_counts[pk] = identity_key_counts.get(pk, 0) + 1

    identity_index = graph.identity_index_snapshot()
    identity_keys_by_person = {
        person_id: index_key
        for index_key, person_id in identity_index.items()
    }

    return GraphReplay(
        graph=graph,
        person_keys=person_keys,
        rejections=tuple(judgments),
        parent_child_pairs=frozenset(parent_child_pairs),
        edge_records=frozenset(edge_records),
        edge_types_by_pair={
            pair: frozenset(types) for pair, types in edge_types_by_pair.items()
        },
        recorded_marriages=frozenset(
            _sorted_key_pair(person_keys[person_a_id], person_keys[person_b_id])
            for person_a_id, person_b_id, *_rest in graph.recorded_marriages()
        ),
        sheet_rejections=sheet_rejections,
        relative_rejections=relative_rejections,
        marriage_refusals=marriage_refusals,
        marriage_conflicts=marriage_conflicts,
        lifespan_flags=lifespan_flags,
        visit_conflicts=visit_conflicts,
        corpus_readability=corpus_readability,
        identity_key_counts=identity_key_counts,
        identity_index=identity_index,
        identity_keys_by_person=identity_keys_by_person,
    )