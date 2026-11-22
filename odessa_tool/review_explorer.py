"""Review explorer (slice 03-02 T01, S03 T02, S02 T01+T02): a
stdlib-only-at-import-time localhost server that turns an existing review
export (S01's ``<base>_review.json`` plus its documents store and optional
legacy graphs store) into an addressable read/write surface for a
reviewer's browser.  Family SVGs are rendered on demand by a lazily
imported renderer, so the heavy networkx/matplotlib dependency is paid
only when a person's graph is actually requested -- and never at server
startup.

The contract is structural, not a matter of defaults:

- Loopback only: ``build_server`` binds ``("127.0.0.1", port)``
  unconditionally -- the signature has no host parameter at all, so this
  server can never listen on any other address, and a request whose Host
  header is not 127.0.0.1/localhost is refused with 403 (a
  DNS-rebinding guard, checked before any route runs).
- The review index and documents store remain read-only and are never
  modified.  There are exactly two write paths, both gitignored sibling
  sidecars next to the index: the verdict sidecar, owned entirely by
  ``review_verdicts.VerdictStore`` (MEM046), and the M055 candidate
  sidecar, appended to only by an accept/reject decision (one status line
  per decision, never an in-place edit).  A full request session that
  makes no verdict or candidate write changes no byte on disk (pinned by
  a narrowed directory-snapshot test in the suite).
- Never issues a request: the module imports no client-network module
  and opens no outbound connection of any kind (pinned by a source-level
  test); the only network activity is ``http.server`` listening on
  127.0.0.1.

Stores:

- Documents store: a sibling directory named by the ``documents_dir`` key
  in the index (required; every schema_version 1 and 2 export has this
  key).
- Graphs store (legacy, optional): a sibling directory named by the
  ``graphs_dir`` key in an older index.  A file that exists there is
  served byte-identically, so a pre-existing store and the pre-M008
  ``P<n>.png`` stores keep working.  Current exports write no store:
  the person payload names ``P<n>.svg`` and the route renders that
  family on demand from the review index (``review_graph_render``,
  imported lazily so this module stays stdlib-only at import time).
  Nothing is written to the export directory by a render.
- Candidate store (M055/S05, optional): the append-only JSONL sidecar
  ``<base>_review_candidates.jsonl`` sibling to the index, written by the
  non-Bessarabian parsers through ``candidate_facts.CandidateStore``.
  This module reads it with its own restated reader (the source pin
  allows exactly one project import, ``review_verdicts``) and appends one
  status line per reviewer decision.  A missing file is an empty queue,
  never an error; malformed lines are skipped loudly without echoing
  their content (INV-05).

Endpoints:

- ``GET /``                     the embedded single-file explorer shell
                                (``_SHELL_HTML``): vanilla HTML/CSS/JS, no
                                framework, zero external references of any
                                kind (no CDN, no fonts, no images, no URL
                                literals) -- the review session renders with
                                the network cable unplugged. Every dynamic
                                value reaches the page through
                                ``textContent``/``createElement`` -- markup
                                is never built from data: the stored document
                                text is real site data, not trusted markup,
                                and XSS is the one injection surface this
                                page has; it stays closed.  A person page
                                INLINES the M008 clickable SVG (fetched as
                                text from /api/graphs/ and parsed with
                                DOMParser -- an SVG referenced via <img> is a
                                non-interactive image context, so the
                                per-node <a> anchors the exporter bakes are
                                live only inside the page's own DOM;
                                hover stays scoped by the SVG's own root
                                class); pre-M008 ``.png`` entries keep the
                                ``<img>`` image form, and both shapes
                                degrade to the same honest did-not-load
                                note.  The boot also honors the
                                link-target contract: a ``?person=``
                                query param (the href every SVG node
                                carries, restated in the shell and
                                drift-pinned against the exporter's
                                template) opens that person on load -- a
                                node click is a native page load of this
                                same shell.
- ``GET /api/session``          schema_version, subject, counts
- ``GET /api/people``           compact person list with review progress
                                (M066/S02), carrying an optional ``?q=``
                                name filter (the cache CLI's token semantics:
                                every whitespace-separated token
                                casefold-contained, order-insensitive), an
                                optional ``?export_type=`` progress scope
                                (the list narrows to that scope's population
                                and each person's counts are that scope's
                                rollup), and an optional
                                ``?sort=least-reviewed`` order (default
                                ``id``).  The payload is
                                ``{scope, sort, totals, people}``: every
                                person entry carries ``reviewed``/``total``/
                                ``done`` (plus ``open``/``unsure`` and its
                                ``progress_scope``), the totals carry the
                                scope's ``people_total``/``people_done`` and
                                distinct-fact counts.  Every entry carries
                                ``linked_gedcom`` read straight off the
                                index entry (S03: True/False for who the
                                linked GEDCOM export Siedkamp contain, None
                                when the export wrote no linked GEDCOM)
- ``GET /api/people/<id>``      the index's person entry plus ``family``
                                (parents / children / spouses / siblings,
                                every edge carrying its stable fact_id,
                                confidence and evidence provenance) plus
                                the person's marriages with their facts
                                and the other spouse, plus a ``graph``
                                field (``{file, reason}``) for the
                                person's immediate-family graph
                                (``P<n>.svg`` on M008 exports, ``P<n>.png``
                                on pre-M008 stores)
- ``GET /api/documents``        the Documents tab corpus: one row per
                                stored document (index kind 'document' only),
                                URL-alphabetical, with URL, stored/full char
                                counts, distinct-person and total-citing-item
                                counts, and a reverse cited-by list computed
                                read-only from the review index
- ``GET /api/documents/<name>`` one stored response text, served only when
                                the name is a documents-store filename
                                (40 lowercase hex chars + ``.json``) that
                                exists inside the export's documents dir
                                -- the traversal guard; ``kind=absent``
                                entries have no file by design and 404
                                honestly
- ``GET /api/graphs/<name>``    one per-person immediate-family graph, served
                                only when the name matches the graphs-store
                                filename pattern (``P<digits>.svg``, the M008
                                clickable-SVG contract, or ``P<digits>.png``,
                                the pre-M008 stores).  An existing file in a
                                legacy ``graphs_dir`` is served byte-for-byte;
                                a missing ``.svg`` is rendered on demand from
                                the review index and never written to disk.
                                The Content-Type follows the extension
                                (``image/svg+xml`` / ``image/png``).  Absent
                                people 404 with the honest no-family-edges /
                                not-in-index vocabulary.
- ``GET /api/relationships``    the Relationships tab corpus: every
                                relationship edge (parent-child, spouse,
                                sibling) and every recorded marriage couple
                                flattened into one list grouped
                                kind-then-pair-name, each row carrying the
                                evidence snippet, fact_id(s) and the current
                                verdict state; marriage rows carry per-field
                                (marriage_year / marriage_place) verdicts
- ``GET /api/candidates``      the Candidates tab queue (M055/S05): the S01
                                candidate projection grouped format-then-kind,
                                every row carrying its role, both endpoint
                                names, the verbatim evidence snippet, the
                                document URL and its stored filename, its
                                status and recorded-at, plus total and
                                per-group pending/accepted/rejected counts.
                                Read-only; a missing candidate store answers
                                an honest empty queue.
- ``POST /api/candidates/<id>`` body ``{status: "accepted"|"rejected"|
                                "pending"}``; host + same-origin + JSON guards
                                exactly like the verdict writes, vocabulary and
                                candidate-id checks before any append, then one
                                status line appended to the candidate store;
                                answers the stored record with status 200.
                                Unknown id or status is an honest 400 that
                                leaves the store byte-identical; a write
                                failure is a 500 naming the store path only.
- ``GET /api/verdicts``         resolved (non-cleared) verdicts as a JSON
                                object keyed by fact_id
- ``POST /api/verdicts``        body ``{fact_id, verdict, comment,
                                person_id, fact_kind}``; validates and
                                appends via ``VerdictStore``; answers the
                                stored record with status 200
- ``DELETE /api/verdicts/<id>`` appends a cleared tombstone for the
                                verdict on a current fact or a recorded
                                (stale) one; an id that is neither stays
                                an honest 400; answers ``{"fact_id": ...,
                                "verdict": null}``
- ``GET /api/recalls``          live recall reports (S04: a person or vital
                                fact the reviewer knows is missing, verdict
                                "missing") as a JSON object keyed by fact_id
- ``POST /api/recalls``         body ``{recall_kind: "person"|"fact", ...}``
                                -- person kind: given/surname with at least
                                one non-empty part, relation and
                                anchor_person_id both-or-neither (the anchor
                                must be a person of this session); fact kind:
                                person_id (must exist), field from the vital
                                vocabulary, non-empty value; validated
                                guard-by-guard with honest 400s, then appended
                                via ``VerdictStore.record_recall_*``; answers
                                the stored record with status 200
- ``DELETE /api/recalls/<id>``  appends a cleared tombstone for the recall id
                                -- recall ids carry a slash (``missing/<hex>``)
                                so the id must be percent-encoded in the path,
                                exactly like verdict fact_ids (the handler
                                splits path segments before unquoting);
                                answers ``{"fact_id": ..., "verdict": null}``
- ``GET /api/open``             the assembled open-facts payload used by
                                the Open facts tab: still-unadjudicated
                                export facts, the facts the reviewer already
                                labelled correct/incorrect, and live recall
                                reports joined to person ids, with kind
                                labels, fact ids, recorded-at, comments,
                                staleness badges, the fold rule (one fact,
                                one row), each row's own polarity label and
                                judged badge, and per-row counted flags the
                                tab's client-side header count sums (an
                                adjudicated row is visible and selectable by
                                its label but is not open work).  The payload
                                is computed read-only
                                from the existing review index and the
                                verdict/recall sidecar; no new schema or store
                                is introduced (the route handler itself is
                                added in S02 T02; the builder and row semantics
                                live here so S02 reads them from source).
- ``GET /api/verdict-summary``   the Verdict summary tab rollup (M019 S01):
                                per fact-kind (person / relationship /
                                marriage) correct / incorrect / recall /
                                still-open / cleared-recall counts plus a
                                separate warning bucket, computed read-only
                                from the full verdict sidecar and the
                                index's fact map; no write path, no drift.
                                An optional ``?export_type=<scope>``
                                narrows every count to one GEDCOM export
                                scope (quick task 15), using the same
                                per-person ``export_types`` membership the
                                People tab filters on; an unknown scope is
                                an honest 400, never a silent full rollup.
                                Since M066/S04 the payload names its scope
                                (``all-facts`` for the unscoped view), and
                                the totals carry the finish signal
                                ``finish_signal = open + unsure`` (D203's
                                finish line) plus ``people_total`` /
                                ``people_done``; an **absent** scope is the
                                default ``blood-spouse-parents-closure``,
                                while an explicit ``all-facts``/blank value
                                keeps the unscoped view reachable.
- ``GET /api/progress``         the one closeout answer (M066/S04):
                                ``{scope, default_scope, totals, summary}``
                                for a named scope, defaulting to
                                ``blood-spouse-parents-closure``.  ``totals``
                                is the person rollup (open / unsure /
                                judged / people_total / people_done) plus
                                ``finish_signal = open + unsure`` and its
                                ``finished`` zero test; ``summary`` is the
                                kind-view rollup for the same scope, so a
                                closeout prints one scope's numbers without
                                a second interpretation.  Read-only.
- ``GET /api/timeline``         the Discovery timeline graph payload (M020
                                S01): every person in the index's own id
                                order (the search's discovery order,
                                P0..Pn), each with ``depth_discovered`` and
                                per-fact verdict state, plus the
                                relationship edges the graph draws;
                                read-only, no write path.

Unknown ids and unknown routes answer 404 with an honest JSON error
body; every response carries ``application/json; charset=utf-8``,
``X-Content-Type-Options: nosniff`` and ``Cache-Control: no-store``. The
stderr access log stays BaseHTTPRequestHandler's own (method, path,
status -- metadata only, INV-05: no names, no document text ever reach
the console; the HTTP surface intentionally carries the full review
session to the loopback browser, which is the workbench's purpose).

Data flows one way: review_export.py wrote the session; this module reads
it and hands it to the browser. S03's verdict UI and S04's replay harness
key on the fact_ids these payloads already carry.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import review_verdicts

#: A documents-store filename: sha1(url).hexdigest() + ".json". This is
#: the only shape the /api/documents/ route ever hands to the filesystem
#: (the traversal guard: an unvalidated name never reaches the disk).
_DOCUMENT_NAME_RE = re.compile(r"^[0-9a-f]{40}\.json$")

#: A graphs-store filename: P<digits>.svg (the M008 clickable-SVG
#: contract) or P<digits>.png (the pre-M008 stores the same route keeps
#: serving). Local restatement of review_export.PERSON_GRAPH_FILENAME_RE
#: -- the explorer must NOT reach into the odessa_tool package (the
#: source-pin test forbids outbound project imports other than
#: review_verdicts). The dual-extension drift pin in
#: tests/test_review_explorer.py keeps the explorer's restatement in sync
#: with the exporter's constant (every name the exporter writes stays
#: servable) and with the retired PNG shape, the same way _RECALL_KINDS
#: restates the store's vocabulary.
_GRAPH_NAME_RE = re.compile(r"^P\d+\.(?:png|svg)$")


def _graph_content_type(name: str) -> str:
    """The Content-Type for one served graph, by extension: the M008
    clickable-SVG contract (``P<n>.svg``) serves as ``image/svg+xml``;
    the pre-M008 ``P<n>.png`` stores keep their ``image/png`` through the
    same route. Only a name that matched :data:`_GRAPH_NAME_RE` ever
    reaches a 200, so the ``.png`` default is exact, never a guess."""
    if name.endswith(".svg"):
        return "image/svg+xml"
    return "image/png"

#: Host header values the local browser may present. Anything else --
#: another name, a suffix lookalike, an IPv6 loopback the server is not
#: even bound to -- is refused with 403.
_ALLOWED_HOST_NAMES = frozenset({"127.0.0.1", "localhost"})

_PARENT_CHILD = "parent-child"
#: A schema_version 1 or 2 index holds exactly these relationship types (the
#: exporter writes what PersonGraph.relationships() holds); anything else
#: is a loud load error, never a guessed bucket.
_SYMMETRIC_BUCKETS = {"spouse": "spouses", "sibling": "siblings"}
_FAMILY_BUCKETS = ("parents", "children", "spouses", "siblings")

#: The four relationship kinds the Relationships tab flattens into one
#: corpus, in the tab's kind-selector order: the three edge types the
#: exporter writes (parent-child, spouse, sibling) plus the recorded
#: marriage couple.  The payload groups rows kind-then-pair-name using
#: this order as the kind rank.
_RELATIONSHIP_KINDS = ("parent-child", "spouse", "sibling", "marriage")

#: The three reviewable fact families the verdict-summary rollup buckets
#: over (M019 S01).  Warning-kind facts ride their own bucket (MEM126).
_SUMMARY_KINDS = ("person", "relationship", "marriage")

#: The people-list orderings (M066/S02 T02).  ``id`` is the historical
#: numeric-person-id order and stays the default, so a caller that names no
#: sort gets the same order it always got; ``least-reviewed`` puts the next
#: person to work on first (see ``ReviewSession.people_payload``).
_PEOPLE_SORTS = ("id", "least-reviewed")

#: Canonical GEDCOM export-scope names, restated from
#: ``review_export.EXPORT_TYPE_ORDER`` (quick task 15).  This module stays
#: stdlib-only at import time, so it cannot import the exporter; the test
#: suite pins the two tuples equal, the same restatement precedent the
#: shell uses for ``PERSON_URL_PARAM``.  The Facts and Verdict summary
#: tabs filter on the per-person ``export_types`` membership these name.
_EXPORT_TYPE_ORDER = (
    "full",
    "linked",
    "blood-relatives",
    "blood-spouse-parents",
    "blood-spouse-parents-closure",
    "kinship",
)

#: The scope a progress payload counts when the caller names none (M066/S04,
#: D203, R113).  Progress is only meaningful against a population, and the
#: whole-export corpus is deliberately not a finishable denominator (D203),
#: so an unnamed progress scope resolves to the measured closure scope
#: instead of to "everything".
DEFAULT_PROGRESS_SCOPE = "blood-spouse-parents-closure"

#: The name a payload gives the unscoped view ("every fact in the export").
#: It is a scope name like any other, so no progress payload ever answers
#: ``scope: null``: the payload always says what it counted.
ALL_FACTS_SCOPE = "all-facts"

#: Every scope name a progress payload may report: the unscoped view's name
#: plus the six canonical export types.
PROGRESS_SCOPE_NAMES: tuple[str, ...] = (ALL_FACTS_SCOPE, *_EXPORT_TYPE_ORDER)


def resolve_progress_scope(export_type: str | None) -> tuple[str | None, str]:
    """Resolve one caller's scope argument to ``(count_scope, scope_name)``.

    ``None``, the empty string and :data:`ALL_FACTS_SCOPE` all mean the
    unscoped view: ``count_scope`` is ``None`` (the scope predicates' own
    unscoped sentinel) while ``scope_name`` is :data:`ALL_FACTS_SCOPE`, so
    the payload still names what it counted.  Any other value must be a
    canonical export type; an unknown name raises ``ValueError`` -- a loud
    rejection, never a silent empty payload (the S02 contract).

    A payload therefore cannot be built without a named scope: every
    return path carries a non-empty ``scope_name``.
    """
    if export_type in (None, "", ALL_FACTS_SCOPE):
        return None, ALL_FACTS_SCOPE
    if export_type not in _EXPORT_TYPE_ORDER:
        raise ValueError(f"unknown export type {export_type!r}")
    return export_type, export_type


def parse_progress_scope_param(raw: str | None) -> str:
    """The scope name a served progress route counts for one query value.

    An **absent** ``export_type`` is the milestone's default scope
    (:data:`DEFAULT_PROGRESS_SCOPE`); an explicit blank value or
    ``all-facts`` is the unscoped view; a canonical export type is itself.
    An unknown name raises ``ValueError`` so the route answers 400 rather
    than silently counting everything (the pre-S04 behaviour).
    """
    if raw is None:
        return DEFAULT_PROGRESS_SCOPE
    name = raw.strip()
    if name in ("", ALL_FACTS_SCOPE):
        return ALL_FACTS_SCOPE
    if name not in _EXPORT_TYPE_ORDER:
        raise ValueError(f"unknown export type {name!r}")
    return name

#: The M055 candidate vocabulary and projection field order, restated
#: from ``candidate_facts`` (the S01 store module).  The explorer must not
#: reach into the package (the source-pin test allows exactly one project
#: import, the verdict sidecar), so the same restatement discipline as
#: ``_EXPORT_TYPE_ORDER``/``_RELATIONSHIP_KINDS`` applies: tests pin these
#: three tuples against ``candidate_facts.CANDIDATE_KINDS``,
#: ``CANDIDATE_STATUSES`` and ``_CANDIDATE_FIELD_NAMES`` so the served
#: projection cannot drift from the stored record it reads.
_CANDIDATE_KINDS = ("spouse", "parent-child", "marriage")
_CANDIDATE_STATUSES = frozenset({"pending", "accepted", "rejected"})
#: The candidate fields in S01 projection order, verbatim.
_CANDIDATE_FIELD_NAMES = (
    "format",
    "kind",
    "role",
    "subject_name",
    "relative_name",
    "document_url",
    "row_index",
    "evidence_snippet",
    "subject_birth_year",
    "subject_birth_place",
    "relative_birth_year",
    "relative_birth_place",
    "marriage_year",
    "marriage_place",
)

_ERROR_ECHO_LIMIT = 120
_BODY_CAP = 65536  # 64 KiB -- cap for POST request bodies

#: Recall-report vocabularies (S04), restated from the store module the
#: same way the store restates ``review_export._VITAL_FIELDS``: each
#: module keeps its own constant and the test suite pins the chain
#: (explorer <-> store <-> export) so the three cannot drift apart.
_RECALL_KINDS = frozenset({"person", "fact"})
_RECALL_RELATIONS = frozenset({"parent", "child", "sibling", "spouse"})
_RECALL_FACT_FIELDS = ("birth_year", "birth_place", "death_year", "death_place", "sex")


def _echo(text: str, limit: int = _ERROR_ECHO_LIMIT) -> str:
    """The offending token for an honest error body, length-capped so a
    junk path cannot flood an error message."""
    return text if len(text) <= limit else text[:limit] + "..."


def _candidate_store_path_for_index(index_path: Path) -> Path:
    """The candidate sidecar sitting next to one review export (M055/S05).

    Restates ``candidate_facts.candidate_store_path_for_index`` -- the
    explorer cannot import it (source pin), so the test suite pins the two
    derivations equal, the same drift pin ``_GRAPH_NAME_RE`` carries:

    ``GruneWoltdamm_Wilhelm_review.json`` ->
    ``GruneWoltdamm_Wilhelm_review_candidates.jsonl``

    Always a sibling of the index (never escaping its parent), and a
    gitignored artifact by convention (INV-05: the file carries real
    family data).
    """
    name = index_path.name
    if name.endswith("_review.json"):
        stem = name[: -len("_review.json")]
        return index_path.parent / f"{stem}_review_candidates.jsonl"
    return index_path.parent / f"{index_path.stem}_candidates.jsonl"


def _read_candidate_records(path: Path) -> dict[str, dict]:
    """The newest stored record per ``candidate_id`` (last line wins).

    Mirrors ``candidate_facts.CandidateStore.load`` byte-for-byte in
    behaviour: a missing file is an empty store; blank lines are skipped
    silently; a malformed line -- unparsable JSON, a non-object, no
    ``candidate_id``, or a status outside the vocabulary -- is skipped
    fail-closed with exactly one stderr warning that names the line number
    and the store path but never the line content (INV-05: a row's
    evidence snippet carries real family data).
    """
    records: dict[str, dict] = {}
    if not path.exists():
        return records
    with open(path, encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, start=1):
            raw = raw.rstrip("\n")
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                print(
                    f"review_explorer: skipping malformed candidate line {lineno} "
                    f"in {path}",
                    file=sys.stderr,
                )
                continue
            if not isinstance(obj, dict):
                print(
                    f"review_explorer: skipping non-object candidate line {lineno} "
                    f"in {path}",
                    file=sys.stderr,
                )
                continue
            candidate_id = obj.get("candidate_id")
            if not isinstance(candidate_id, str) or not candidate_id:
                print(
                    "review_explorer: skipping candidate record without "
                    f"candidate_id at {lineno} in {path}",
                    file=sys.stderr,
                )
                continue
            if obj.get("status") not in _CANDIDATE_STATUSES:
                print(
                    "review_explorer: skipping candidate record with an unknown "
                    f"status at {lineno} in {path}",
                    file=sys.stderr,
                )
                continue
            records[candidate_id] = obj
    return records


def _candidate_status_counts(rows: list[dict]) -> dict[str, int]:
    """Total/pending/accepted/rejected counts over projection rows."""
    counts = {"total": len(rows), "pending": 0, "accepted": 0, "rejected": 0}
    for row in rows:
        counts[row["status"]] += 1
    return counts


@dataclass
class VerdictResolution:
    """One live sidecar read mapped onto the current export's fact ids.

    M056/S03 makes the read path resolve every stored record through the
    cross-crawl identity order instead of trusting its stored ``fact_id``
    (which a re-crawl's ``P<n>`` renumber recycles, D150).  The four views
    below are the parts every payload needs:

    - ``records``: every live stored record, keyed by its own ``fact_id``
      (last line wins, the store's documented rule).
    - ``targets``: stored ``fact_id`` -> the current fact id the record
      names.  A record whose fact is genuinely gone maps to its own id (it
      keeps the pre-S03 stale shape); a refused record maps to ``None``.
    - ``resolved``: current fact id -> the record applied to it.  A stored
      id that now resolves to a *different* current id is re-keyed here,
      which is what makes a verdict reattach after a renumber.
    - ``reattached``: stored ``fact_id`` -> record whose target id differs
      from the stored one (reported so the stale sidecar stays visible).
    - ``refused``: stored ``fact_id`` -> record that names no current fact
      while the stored id now holds different content (the recycled-id
      case, INV-03: the verdict is rejected, never the fact).
    """

    records: dict[str, dict] = field(default_factory=dict)
    targets: dict[str, str | None] = field(default_factory=dict)
    resolved: dict[str, dict] = field(default_factory=dict)
    reattached: dict[str, dict] = field(default_factory=dict)
    refused: dict[str, dict] = field(default_factory=dict)


class ReviewSession:
    """In-memory view of one review export: the parsed index plus the
    lookups the API needs (people by id, family adjacency, marriages by
    sorted person pair, document entries by store filename).

    Built once per server by :func:`build_server`; read-only afterwards
    and safe to share across the server's handler threads.
    """

    def __init__(
        self, index: dict, index_path: Path, documents_dir: Path,
        graphs_dir: Path | None = None,
    ) -> None:
        self.index = index
        self.index_path = index_path
        self.documents_dir = documents_dir
        self.graphs_dir: Path | None = graphs_dir
        self.schema_version = index["schema_version"]
        self.subject = index["subject"]
        self.people = index["people"]
        self.relationships = index["relationships"]
        self.marriages = index["marriages"]
        self.documents = index["documents"]
        self.people_by_id: dict[str, dict] = {
            person["id"]: person for person in self.people
        }
        # Cross-crawl stable-person index (S02): the path-independent D150
        # content digest -> the in-run P<n> handles that share it.  Two
        # people whose identical name and identical stated birth/death data
        # derive one digest (INV-02's residual duplicate), so the value is
        # always a list -- resolution reports the collision instead of
        # guessing between them.  A pre-M048 entry carrying no ``stable_id``
        # is simply not keyed (it can still be addressed by its P<n>).
        people_by_stable_id: dict[str, list[str]] = {}
        for person in self.people:
            stable_id = person.get("stable_id")
            # Only a real string digest is a stable-person key; a missing
            # field (pre-M048 index) or a malformed non-string value is
            # simply not keyed, so it can never shadow the string lookup.
            if not isinstance(stable_id, str) or not stable_id:
                continue
            people_by_stable_id.setdefault(stable_id, []).append(person["id"])
        for ids in people_by_stable_id.values():
            ids.sort(key=lambda pid: int(pid[1:]))
        self.people_by_stable_id: dict[str, list[str]] = people_by_stable_id
        self.documents_by_filename: dict[str, dict] = {
            entry["document"]: entry
            for entry in self.documents
            if entry.get("document")
        }
        # kind=absent entries hold no filename (document is None): their
        # store filename is still derivable -- sha1 of the cited url -- so
        # a hand-visited document link can 404 with the honest reason.
        self.absent_filenames: set[str] = {
            f"{hashlib.sha1(entry['url'].encode('utf-8')).hexdigest()}.json"
            for entry in self.documents
            if entry.get("kind") == "absent" and entry.get("url")
        }
        self.marriages_by_pair: dict[tuple[str, str], dict] = {}
        for marriage in self.marriages:
            pair = tuple(sorted((marriage["person_a"], marriage["person_b"])))
            self.marriages_by_pair.setdefault(pair, marriage)
        # reason (e.g. "no-family-edges") per person id, for honest 404s in
        # graph_read when a file is absent but the index explains why.
        self.graph_reason_by_id: dict[str, str | None] = {
            person["id"]: person["graph"].get("reason")
            for person in self.people
            if isinstance(person.get("graph"), dict)
        }
        # Every person named by at least one relationship.  This is the
        # exporter's endpoint set, and the set of people whose family graph
        # is renderable on demand (everyone else honestly has no family
        # edges).  Computed once, read-only after construction.
        self.family_endpoint_ids: frozenset[str] = frozenset(
            endpoint
            for rel in self.relationships
            for endpoint in (rel["person_a"], rel["person_b"])
        )
        # Lazily rendered SVGs, bounded so a long review session cannot
        # grow without limit.  The index is immutable for the session's
        # lifetime, so a cached sheet cannot go stale; the lock also keeps
        # matplotlib's process-global state safe under ThreadingHTTPServer.
        self._graph_bytes_cache: "OrderedDict[str, bytes]" = OrderedDict()
        self._graph_render_lock = threading.Lock()
        self._adjacency = self._build_adjacency()
        self.valid_fact_ids: frozenset[str] = self._collect_fact_ids()
        # The fact join is computed once (M048): the index is immutable for
        # the session's lifetime, so every payload and every write can share
        # one mapping instead of rebuilding it per request.
        self._fact_map_cache: dict[str, dict] | None = None
        # The cross-cycle identity indexes (M056/S03): stable_fact_id ->
        # [fact_id] and stable_key -> [fact_id], also derived once because
        # the index behind them is immutable for the session's lifetime.
        # The shared ``review_verdicts.FactIdentityIndex`` (M066/S03/T02) is
        # the canonical shape; every resolver in the repo uses it.
        self._fact_identity_index_cache: (
            review_verdicts.FactIdentityIndex | None
        ) = None
        # The person progress rollup (M066/S02): one pass over ``fact_map``
        # per scope, cached until the verdict view changes.  The export is
        # immutable for the session's lifetime, so the only invalidation
        # input is the sidecar's own state (see ``_verdict_view_stamp``);
        # clearing on a new stamp also bounds the cache at one entry per
        # scope instead of one per verdict write in a long review session.
        self._person_progress_cache: dict[str, dict] = {}
        self._person_progress_stamp: tuple | None = None
        self.verdicts: review_verdicts.VerdictStore | None = None
        #: The M055 candidate sidecar (S05): read through the projection and
        #: appended to only by an accept/reject decision.  Derived from the
        #: index path exactly like the verdict sidecar; a missing file is an
        #: empty queue, never an error.
        self.candidates_path: Path = _candidate_store_path_for_index(
            Path(index_path)
        )
        #: Serializes a candidate decision's read-then-append under the
        #: server's handler threads, so two reviewer clicks can never
        #: interleave a status line.  (The store itself is append-only, so
        #: a torn line would be skipped loudly rather than corrupting a
        #: decision -- this lock keeps that from happening at all.)
        self._candidate_write_lock = threading.Lock()

    @classmethod
    def load(cls, index_path: Path | str) -> "ReviewSession":
        """Load and validate one review index -- loudly, before any bind.

        A missing or unreadable file raises OSError naming the file; a
        corrupt or future-schema index raises ValueError naming the file.
        Both happen in ``load``, so a broken export can never produce a
        half-serving server.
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
                f"{index_path}: unsupported schema_version {version!r} -- this explorer "
                "serves schema_version 1 and 2 review exports only (regenerate the export)"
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
        for marriage in index["marriages"]:
            if not isinstance(marriage, dict) or not all(
                isinstance(marriage.get(key), str) for key in ("person_a", "person_b")
            ):
                raise ValueError(
                    f"{index_path}: a marriage entry lacks 'person_a'/'person_b'"
                )
        graphs_dir: Path | None = None
        graphs_dir_name = index.get("graphs_dir")
        if graphs_dir_name is not None:
            if (
                not isinstance(graphs_dir_name, str)
                or not graphs_dir_name
                or graphs_dir_name in (".", "..")
                or Path(graphs_dir_name).name != graphs_dir_name
            ):
                raise ValueError(
                    f"{index_path}: the index does not name its graphs dir as a bare "
                    f"sibling directory name (got {graphs_dir_name!r})"
                )
            graphs_dir = index_path.parent / graphs_dir_name
        session = cls(index, index_path, index_path.parent / documents_dir_name, graphs_dir)
        session.verdicts = review_verdicts.VerdictStore.for_index(index_path)
        return session

    # -- fact join / effective verdicts (M048) ------------------------

    def fact_map(self) -> dict[str, dict]:
        """The export's fact_id -> index-entry join, computed once.

        The index is immutable for the session's lifetime, so the cached
        mapping cannot go stale; every payload and the write path share it
        (and the stable-key computation reads the same entries either way).
        """
        if self._fact_map_cache is None:
            self._fact_map_cache = _index_fact_map(self)
        return self._fact_map_cache

    def shared_identity_index(self) -> review_verdicts.FactIdentityIndex:
        """The one canonical identity index over this session's facts.

        Built once by ``review_verdicts.fact_identity_index`` -- the same
        builder the export hook and the offline scripts use -- because the
        index is immutable for the session's lifetime.  A fact whose entry
        carries no identity is omitted, so an empty identity can never
        match an empty stored field.
        """
        if self._fact_identity_index_cache is None:
            self._fact_identity_index_cache = review_verdicts.fact_identity_index(
                self.fact_map()
            )
        return self._fact_identity_index_cache

    def fact_identity_index(self) -> dict[str, dict[str, list[str]]]:
        """The two cross-crawl identity indexes over the current export.

        ``{"stable_fact_id": {id: [fact_id, ...]}, "stable_key":
        {key: [fact_id, ...]}}``, derived from
        :meth:`shared_identity_index`.  Kept as the plain-dict view the
        reviewed-marker and payload code index by kind; the resolution rule
        itself lives in ``review_verdicts.resolve_identity_target``.
        """
        index = self.shared_identity_index()
        return {
            "stable_fact_id": index.stable_fact_id,
            "stable_key": index.stable_key,
        }

    def resolve_fact_target(self, rec: dict) -> str | None:
        """The current fact id one stored record names, or ``None``.

        The M056/S03 resolution order, strongest identity first:

        1. the stored ``stable_fact_id`` when it names exactly one current
           fact (the D151 content identity -- this is what reattaches a
           verdict across a ``P<n>`` renumber without an operator step);
        2. the record's own ``fact_id`` when it is drift-safe
           (:func:`_verdict_agrees_with_fact`: the id exists and its
           content still matches the stored legacy key, or the record
           carries no key at all -- the pre-M048 shape);
        3. the stored legacy ``stable_key`` when it names exactly one
           current fact.

        An identity that names more than one current fact is never used
        (INV-02: merging/picking two real people is worse than leaving the
        record unresolved), and an identity naming none falls through to
        the next tier.  ``None`` therefore means "resolves nowhere": the
        fact is gone, or every identity it carries is ambiguous.

        The walk itself is ``review_verdicts.resolve_identity_target``
        (M066/S03/T02): the export hook, the offline scripts and this read
        path share ONE implementation of the resolution rule, so a record
        reattaches identically whichever surface sees it.
        """
        resolution = review_verdicts.resolve_identity_target(
            rec,
            facts_by_id=self.fact_map(),
            index=self.shared_identity_index(),
            stop_on_ambiguous=False,
        )
        return resolution.fact_id

    def _verdict_resolution(self) -> VerdictResolution:
        """Resolve every live stored record onto the current export's ids.

        One sidecar read (``VerdictStore.resolved()``) feeds the whole
        view, so the payloads agree byte-for-byte with each other.  When
        two stored records name the same current fact, the newer
        ``recorded_at`` wins and ties break by stored ``fact_id``
        ascending -- the same rule ``_reviewed_by_identity`` and
        ``_pick_newest_recall`` use.
        """
        resolution = VerdictResolution()
        if self.verdicts is None:
            return resolution
        fact_map = self.fact_map()
        resolution.records = self.verdicts.resolved()
        for stored_id, rec in resolution.records.items():
            target = self.resolve_fact_target(rec)
            if target is None:
                if stored_id in fact_map:
                    # The id is occupied by different content: refuse the
                    # verdict, keep the fact (INV-03).
                    resolution.refused[stored_id] = rec
                    resolution.targets[stored_id] = None
                    continue
                # No fact carries the id, so nothing was recycled into it:
                # keep the record under its own id, which is what makes a
                # genuinely gone fact stay a clearable stale row.
                resolution.targets[stored_id] = stored_id
                resolution.resolved[stored_id] = rec
                continue
            resolution.targets[stored_id] = target
            if target != stored_id:
                resolution.reattached[stored_id] = rec
            resolution.resolved[target] = _newer_record(
                resolution.resolved.get(target), rec
            )
        return resolution

    def resolved_fact_verdicts(self) -> dict[str, dict]:
        """The effective verdict view, keyed by the *current* fact id.

        A stored record is re-keyed to the fact its cross-crawl identity
        names (see :meth:`resolve_fact_target`), so a verdict recorded in
        crawl A applies to the same fact in crawl B after the ids shifted.
        The fail-closed half is unchanged: a record whose stored id now
        names different content and whose identities resolve nowhere is
        refused rather than applied -- the fact stays visible and
        unadjudicated instead of silently wearing someone else's judgment
        (INV-03).  A record whose fact is gone keeps its own id here, so
        the stale row and the ledger counts stay honest.

        Refused records are reported by :meth:`drifted_verdicts`; records
        that reattached from a stale id are reported by
        :meth:`reattached_verdicts`, so neither change is silent.
        """
        return self._verdict_resolution().resolved

    def drifted_verdicts(self) -> dict[str, dict]:
        """The live records the effective view refuses, keyed by their
        stored ``fact_id``.

        A record is drifted only when it resolves nowhere *and* its stored
        id still names different content -- i.e. a later crawl recycled
        the id and no identity of the record names its real fact.  A
        record that reattached to its true fact is applied there and is
        reported as reattached instead, never as drift.
        """
        return self._verdict_resolution().refused

    def reattached_verdicts(self) -> dict[str, dict]:
        """The live records whose stored ``fact_id`` no longer names the
        fact they judge, keyed by that stored id.

        Each one is applied under the current id its cross-crawl identity
        resolves to.  Reported for observability: the sidecar's ids are
        stale even though the review is not lost, so the operator can
        still migrate it (``scripts/reanchor_verdicts_by_stable_id.py``).
        """
        return self._verdict_resolution().reattached

    def verdict_source_records(self, fact_id: str) -> dict[str, dict]:
        """Every live stored record that applies to *fact_id*, by stored id.

        Usually just ``{fact_id: rec}``.  After a renumber the record lives
        under the old crawl's id, so the DELETE route must clear those
        source ids too -- otherwise a tombstone on the current id would
        leave the reattached label in force.
        """
        resolution = self._verdict_resolution()
        return {
            stored_id: rec
            for stored_id, rec in resolution.records.items()
            if resolution.targets.get(stored_id) == fact_id
        }

    # -- lookups ------------------------------------------------------

    def _build_adjacency(self) -> dict[str, dict[str, list[dict]]]:
        """Per-person family buckets built from the index's relationships.

        A parent-child edge is directional (person_a is the parent,
        person_b the child); spouse and sibling edges are symmetric. The
        direction rule is the one thing a family view must not get wrong,
        so it is pinned by a dedicated test.
        """
        adjacency = {
            person_id: {bucket: [] for bucket in _FAMILY_BUCKETS}
            for person_id in self.people_by_id
        }
        for rel in self.relationships:
            rel_type = rel["type"]
            a_id, b_id = rel["person_a"], rel["person_b"]
            for endpoint in (a_id, b_id):
                if endpoint not in adjacency:
                    raise ValueError(
                        f"{self.index_path}: relationship {rel.get('fact_id')!r} references "
                        f"person {endpoint!r}, who the index does not list"
                    )
            edge_from_a = self._family_edge(rel, b_id, rel.get("person_b_name"))
            edge_from_b = self._family_edge(rel, a_id, rel.get("person_a_name"))
            if rel_type == _PARENT_CHILD:
                adjacency[a_id]["children"].append(edge_from_a)
                adjacency[b_id]["parents"].append(edge_from_b)
            elif rel_type in _SYMMETRIC_BUCKETS:
                bucket = _SYMMETRIC_BUCKETS[rel_type]
                adjacency[a_id][bucket].append(edge_from_a)
                adjacency[b_id][bucket].append(edge_from_b)
            else:
                raise ValueError(
                    f"{self.index_path}: relationship {rel.get('fact_id')!r} has unsupported "
                    f"type {rel_type!r} -- a schema_version 1 or 2 index holds only parent-child, "
                    "spouse and sibling edges"
                )
        return adjacency

    def _collect_fact_ids(self) -> frozenset[str]:
        """All valid fact_ids in this session: person facts, relationship
        facts, marriage facts, and the INV-03 warning items (the crawler's
        withheld/flagged judgments).  The POST route rejects unknown ids."""
        ids: set[str] = set()
        for person in self.people:
            for fact in (person.get("facts") or []):
                fid = fact.get("fact_id")
                if fid:
                    ids.add(fid)
            for warning in (person.get("warnings") or []):
                fid = warning.get("fact_id")
                if fid:
                    ids.add(fid)
        for rel in self.relationships:
            fid = rel.get("fact_id")
            if fid:
                ids.add(fid)
        for marriage in self.marriages:
            for fact in (marriage.get("facts") or []):
                fid = fact.get("fact_id")
                if fid:
                    ids.add(fid)
        return frozenset(ids)

    @staticmethod
    def _family_edge(rel: dict, person_id: str, person_name: str | None) -> dict:
        """One directed family edge pointing at ``person_id``, carrying the
        stable fact_id and provenance S03's verdicts Siedkamp key on."""
        evidence = rel.get("evidence") or {}
        return {
            "id": person_id,
            "name": person_name,
            "type": rel.get("type"),
            "fact_id": rel.get("fact_id"),
            "confidence": rel.get("confidence"),
            "evidence": {
                "document_url": evidence.get("document_url"),
                "evidence_text": evidence.get("evidence_text"),
                "pattern_name": evidence.get("pattern_name"),
                "document": evidence.get("document"),
            },
        }

    # -- endpoint payloads --------------------------------------------

    def session_payload(self) -> dict:
        by_kind: dict[str, int] = {}
        truncated = 0
        for entry in self.documents:
            kind = str(entry.get("kind"))
            by_kind[kind] = by_kind.get(kind, 0) + 1
            if entry.get("truncated"):
                truncated += 1
        counts = {"document": 0, "snippet": 0, "absent": 0}
        counts.update(by_kind)
        counts["truncated"] = truncated
        return {
            "schema_version": self.schema_version,
            "subject": self.subject,
            "counts": {
                "people": len(self.people),
                "relationships": len(self.relationships),
                "marriages": len(self.marriages),
                "documents": counts,
            },
        }

    def people_payload(
        self,
        q: str | None,
        export_type: str | None = None,
        sort: str | None = None,
    ) -> dict:
        """The compact person list, plus each person's review progress.

        ``q`` filters with the cache CLI's name semantics: every
        whitespace-separated token must appear casefold-contained,
        order-insensitively, in the person's names (display name plus
        every given name and surname variant the index holds, so a
        variant spelling finds the person too).

        ``export_type`` names the progress scope (M066/S02): the list is
        narrowed to that scope's population -- the same people the
        summary counts -- and each person's progress is the rollup over
        every fact touching them in that scope.  ``None``/the empty string
        is the unscoped view over the whole export, named
        :data:`ALL_FACTS_SCOPE` in the payload; an unknown name raises
        ``ValueError``.

        ``sort`` orders the list.  ``id`` (the default) is the historical
        numeric-person-id order, so a caller that names no sort gets the
        order it always got.  ``least-reviewed`` puts the next person to
        work on first: people with work left precede people who are done,
        then fewest judged facts first, then the most open/unsure facts,
        then numeric person id -- a total order, so repeated requests and
        equal progress never reorder the list arbitrarily.  An unknown
        value raises ``ValueError``.

        The payload names its scope -- always a name, never ``None``
        (M066/S04) -- and carries a ``totals`` block copied from the
        scope's rollup (``people_total``/``people_done`` plus the
        distinct-fact ``total``/``reviewed``/``judged``/``unsure``/
        ``open`` counts and the finish signal ``finish_signal`` =
        ``open + unsure`` with its ``finished`` boolean).  The totals
        describe the scope, not the name filter: a ``q`` narrows the
        returned ``people`` but never moves the progress numbers, and
        ``totals`` therefore agrees with the kind-view summary for the
        same scope.

        The per-person progress is read from
        :meth:`person_progress_payload`, which is computed once per
        (session, scope) and cached against the verdict view; this method
        adds no second fact pass.
        """
        sort_name = sort or "id"
        if sort_name not in _PEOPLE_SORTS:
            raise ValueError(
                f"unknown sort {sort_name!r} -- allowed: "
                + ", ".join(_PEOPLE_SORTS)
            )
        count_scope, _scope_name = resolve_progress_scope(export_type)
        progress = self.person_progress_payload(count_scope)
        people_progress = progress["people"]
        tokens = (q or "").split()
        payload = []
        for person in sorted(self.people, key=lambda p: int(p["id"][1:])):
            person_id = person["id"]
            counts = people_progress.get(person_id)
            if counts is None:
                # The scope's population is the rollup's people map: a
                # person the scope never stamped is not in this list.
                continue
            if tokens and not self._name_query_matches(person, tokens):
                continue
            payload.append({
                "id": person_id,
                "name": self._person_name(person),
                "generation": person.get("generation"),
                "depth_discovered": person.get("depth_discovered"),
                "fact_count": len(person.get("facts") or []),
                "note_count": len(person.get("notes") or []),
                # Linked-GEDCOM membership (S03): read straight off the
                # index entry, never recomputed here.  True/False on an
                # index that recorded the linked GEDCOM's people (every
                # entry, linked and unlinked alike), and None when the
                # index entry predates the field (the export wrote no
                # linked GEDCOM -- a review-only export serves the list
                # unmarked).  The shell badges strictly on true, so a
                # null renders nothing and raises nothing.
                "linked_gedcom": person.get("linked_gedcom"),
                # Export-type membership (S06): the review index stamps a
                # sorted list of the canonical export-type names whose set
                # contains this person.  Read straight off the entry, never
                # recomputed here.  An index written before S06 carries no
                # field, so this serves None -- the shell's filter treats a
                # null/missing value as "no types" and never fabricates one.
                "export_types": person.get("export_types"),
                # M066/S02: the person's rollup over every fact touching
                # them.  ``reviewed`` is the judged count (D203), ``done``
                # is ``unsure == 0 and open == 0``, and ``progress_scope``
                # names the scope these numbers were counted in so a
                # single row cannot be read out of context.
                "reviewed": counts["reviewed"],
                "total": counts["total"],
                "done": counts["done"],
                "open": counts["open"],
                "unsure": counts["unsure"],
                "progress_scope": progress["scope"],
            })
        if sort_name == "least-reviewed":
            payload.sort(
                key=lambda p: (
                    p["done"],                    # not-done first, done last
                    p["reviewed"],                # least judged first
                    -(p["open"] + p["unsure"]),   # most work left next
                    int(p["id"][1:]),             # stable final tie-break
                )
            )
        return {
            "scope": progress["scope"],
            "sort": sort_name,
            "totals": dict(progress["totals"]),
            "people": payload,
        }

    @staticmethod
    def _person_name(person: dict) -> str:
        return (
            f"{person.get('primary_given') or ''} {person.get('primary_surname') or ''}"
        ).strip()

    @classmethod
    def _name_query_matches(cls, person: dict, tokens: list[str]) -> bool:
        parts = [
            cls._person_name(person),
            *(person.get("given_names") or []),
            *(person.get("surnames") or []),
        ]
        haystack = " ".join(part for part in parts if part).casefold()
        return all(token.casefold() in haystack for token in tokens)

    def person_graph(self, person_id: str) -> dict:
        """Normalized ``{file, reason}`` graph entry for one person.

        - A legacy index entry naming a real static file is passed through
          unchanged (old SVG stores and the pre-M008 PNG stores keep
          serving byte-identically).
        - Otherwise a person with at least one relationship names
          ``P<n>.svg``; the route renders that family on demand.
        - A person with no relationships, or no person entry, carries an
          honest null with the exporter's reason vocabulary.

        Never raises: a malformed index entry rejects the graph, never
        the person (INV-03 shape).
        """
        person = self.people_by_id.get(person_id)
        if person is None:
            return {"file": None, "reason": "not-in-index"}
        raw = person.get("graph")
        if isinstance(raw, dict) and raw.get("reason") is None:
            file_name = raw.get("file")
            if isinstance(file_name, str) and _GRAPH_NAME_RE.fullmatch(file_name):
                # A legacy store's file is authoritative only while it is
                # still on disk; a deleted file falls through to the
                # on-demand renderer instead of serving a broken image.
                if self.graphs_dir is not None and (self.graphs_dir / file_name).is_file():
                    return {"file": file_name, "reason": None}
        if person_id in self.family_endpoint_ids:
            return {"file": f"{person_id}.svg", "reason": None}
        reason = raw.get("reason") if isinstance(raw, dict) else None
        return {"file": None, "reason": reason or "no-family-edges"}

    def person_payload(self, person_id: str) -> dict:
        """The index's own person entry, plus family adjacency, marriages,
        and a normalized graph entry. Unknown ids never reach here (the
        handler 404s them).  ``linked_gedcom`` rides along with the index
        entry verbatim (S03: stamped by the exporter on a gedcom+review
        run, absent under a review-only one) -- pass-through, never
        recomputed."""
        entry = json.loads(json.dumps(self.people_by_id[person_id]))
        entry["family"] = json.loads(json.dumps(self._adjacency[person_id]))
        entry["marriages"] = [
            json.loads(json.dumps(self._marriage_view(marriage, person_id)))
            for marriage in self.marriages
            if person_id in (marriage.get("person_a"), marriage.get("person_b"))
        ]
        entry["graph"] = self.person_graph(person_id)
        return entry

    def stable_person_resolution(self, stable_id: str) -> dict | None:
        """Resolve one cross-crawl stable id to the person it addresses.

        Three honest outcomes, never a guess:

        - exactly one P<n> carries the digest -> that person's full
          :meth:`person_payload` (a unique stable-person URL);
        - two or more P<n> share it -> ``{"stable_id", "ambiguous": true,
          "people": [...]}``, a disambiguation list of the distinct in-run
          handles (the INV-02 residual duplicate: same name and same
          stated birth/death data, left for a human to merge);
        - no P<n> carries it -> ``None`` (the handler answers 404).

        Read-only: computed from the in-memory index, no file or store is
        touched.
        """
        ids = self.people_by_stable_id.get(stable_id)
        if not ids:
            return None
        if len(ids) == 1:
            return self.person_payload(ids[0])
        people = []
        for pid in ids:
            person = self.people_by_id[pid]
            people.append({
                "id": pid,
                "name": self._person_name(person),
                "generation": person.get("generation"),
                "depth_discovered": person.get("depth_discovered"),
            })
        return {"stable_id": stable_id, "ambiguous": True, "people": people}

    @staticmethod
    def _marriage_view(marriage: dict, person_id: str) -> dict:
        a_id = marriage.get("person_a")
        if person_id == a_id:
            other_id, other_name = marriage.get("person_b"), marriage.get("person_b_name")
        else:
            other_id, other_name = a_id, marriage.get("person_a_name")
        return {
            "other_spouse": {"id": other_id, "name": other_name},
            "facts": marriage.get("facts") or [],
        }

    def documents_payload(self) -> list[dict]:
        """The Documents tab corpus: one row per stored document (index
        kind 'document' only -- snippet and absent entries hold no stored
        text and are not a browsable document), URL-alphabetical.

        Computed read-only from the review index plus the documents
        store, exactly like every other GET payload: no store is opened,
        no file is written.  Each row carries the stored/full char counts
        straight off the index entry, the distinct-person count (unique
        persons across every person fact, relationship and marriage that
        cites the document -- a relationship or marriage cites it from
        BOTH endpoints, so each contributes both people), the total
        citing-item count (one per person fact, relationship and marriage
        fact), and the reverse ``cited_by`` list.

        A document nothing cites appears honestly at 0/0 with an empty
        ``cited_by`` -- never dropped, never guessed (INV-03 shape: the
        gap is visible, not fabricated).

        ``cited_by`` entries are the three citation shapes, each carrying
        a primary ``person_id``/``person_name`` for the shell's
        ``showPerson`` jump and, for relationships and marriages, the
        secondary person as ``person_b_id``/``person_b_name``:

        - person fact:  kind ``person``, ``field`` + ``value``.
        - relationship: kind ``relationship``, ``type`` + the two people.
        - marriage fact: kind ``marriage``, ``field`` + ``value`` + the
          two spouses.
        """
        # Reverse index: document filename -> citing items, built once by
        # walking the index's person facts, relationships and marriage
        # facts in their deterministic export order.
        citing: dict[str, list[dict]] = {}

        for person in self.people:
            person_id = person["id"]
            person_name = self._person_name(person)
            for fact in (person.get("facts") or []):
                filename = fact.get("document")
                if not filename:
                    continue
                citing.setdefault(filename, []).append({
                    "kind": "person",
                    "person_id": person_id,
                    "person_name": person_name,
                    "fact_id": fact.get("fact_id"),
                    "field": fact.get("field"),
                    "value": fact.get("value"),
                })

        for rel in self.relationships:
            evidence = rel.get("evidence") or {}
            filename = evidence.get("document")
            if not filename:
                continue
            citing.setdefault(filename, []).append({
                "kind": "relationship",
                "person_id": rel.get("person_a"),
                "person_name": rel.get("person_a_name"),
                "person_b_id": rel.get("person_b"),
                "person_b_name": rel.get("person_b_name"),
                "fact_id": rel.get("fact_id"),
                "type": rel.get("type"),
            })

        for marriage in self.marriages:
            a_id = marriage.get("person_a")
            a_name = marriage.get("person_a_name")
            b_id = marriage.get("person_b")
            b_name = marriage.get("person_b_name")
            for fact in (marriage.get("facts") or []):
                filename = fact.get("document")
                if not filename:
                    continue
                citing.setdefault(filename, []).append({
                    "kind": "marriage",
                    "person_id": a_id,
                    "person_name": a_name,
                    "person_b_id": b_id,
                    "person_b_name": b_name,
                    "fact_id": fact.get("fact_id"),
                    "field": fact.get("field"),
                    "value": fact.get("value"),
                })

        rows: list[dict] = []
        for entry in self.documents:
            if entry.get("kind") != "document":
                continue
            filename = entry.get("document")
            items = citing.get(filename, [])
            # Distinct persons: the primary person of every item plus the
            # secondary endpoint of every relationship/marriage item.
            distinct: set[str] = set()
            for item in items:
                distinct.add(item["person_id"])
                if item.get("person_b_id"):
                    distinct.add(item["person_b_id"])
            rows.append({
                "url": entry["url"],
                "document": filename,
                "stored_chars": entry.get("stored_chars"),
                "full_chars": entry.get("full_chars"),
                "distinct_persons": len(distinct),
                "citing_facts": len(items),
                "cited_by": items,
            })
        rows.sort(key=lambda row: row["url"])
        return rows

    @staticmethod
    def _pair_name(a_name: str | None, b_name: str | None) -> str:
        """The canonical pair label for grouping/sorting: the two display
        names casefolded and alphabetized, joined by ``" / "``.  A missing
        name contributes nothing, so an unnamed endpoint sorts on its
        partner alone.  Direction is preserved on the row's own
        person_a/person_b fields; this key is only the group label."""
        parts = sorted(part.casefold() for part in (a_name or "", b_name or "") if part)
        return " / ".join(parts)

    def relationships_payload(self) -> list[dict]:
        """The Relationships tab corpus: every relationship edge and every
        recorded marriage couple flattened into one list, grouped
        kind-then-pair-name, each row carrying evidence snippet, fact_id(s),
        and the current verdict state read from the sidecar.

        Computed read-only from the review index plus the verdict sidecar,
        exactly like every other GET payload: no store is opened, no file is
        written, and a request that changes nothing on the verdict sidecar
        changes no byte on disk.

        Row shapes:

        - Relationship edge: ``kind`` is the edge type (parent-child,
          spouse, sibling), with one ``fact_id``, one evidence snippet,
          and one ``verdict`` (the resolved record for that fact_id, or
          null when unadjudicated).
        - Marriage couple: ``kind`` is ``"marriage"``, with a ``fields``
          list carrying each recorded field (marriage_year, marriage_place)
          with its own fact_id, value, evidence snippet and verdict -- the
          per-field verdicts the tab renders inline.

        Every row carries ``person_a``/``person_a_name`` and
        ``person_b``/``person_b_name`` (a parent-child edge keeps the
        parent as person_a), so the shell can jump to either person.
        """
        if self.verdicts is None:
            resolved: dict[str, dict] = {}
        else:
            resolved = self.resolved_fact_verdicts()
        reviewed_by = self._reviewed_by_identity()
        fact_map = self.fact_map()

        rows: list[dict] = []
        for rel in self.relationships:
            evidence = rel.get("evidence") or {}
            fact_id = rel.get("fact_id")
            rows.append({
                "kind": rel["type"],
                "pair_name": self._pair_name(
                    rel.get("person_a_name"), rel.get("person_b_name")
                ),
                "person_a": rel["person_a"],
                "person_a_name": rel.get("person_a_name"),
                "person_b": rel["person_b"],
                "person_b_name": rel.get("person_b_name"),
                "fact_id": fact_id,
                "evidence": evidence.get("evidence_text"),
                "document": evidence.get("document"),
                "document_url": evidence.get("document_url"),
                "confidence": rel.get("confidence"),
                "verdict": resolved.get(fact_id) if fact_id else None,
                "reviewed": _reviewed_dict(
                    _reviewed_for_info(reviewed_by, fact_map.get(fact_id, {}))
                ) if fact_id else None,
            })

        for marriage in self.marriages:
            fields: list[dict] = []
            for fact in (marriage.get("facts") or []):
                fact_id = fact.get("fact_id")
                fields.append({
                    "field": fact.get("field"),
                    "fact_id": fact_id,
                    "value": fact.get("value"),
                    "evidence": fact.get("evidence_text"),
                    "document": fact.get("document"),
                    "document_url": fact.get("document_url"),
                    "verdict": resolved.get(fact_id) if fact_id else None,
                    "reviewed": _reviewed_dict(
                        _reviewed_for_info(reviewed_by, fact_map.get(fact_id, {}))
                    ) if fact_id else None,
                })
            rows.append({
                "kind": "marriage",
                "pair_name": self._pair_name(
                    marriage.get("person_a_name"), marriage.get("person_b_name")
                ),
                "person_a": marriage["person_a"],
                "person_a_name": marriage.get("person_a_name"),
                "person_b": marriage["person_b"],
                "person_b_name": marriage.get("person_b_name"),
                "fields": fields,
            })

        rows.sort(key=lambda row: (
            _RELATIONSHIP_KINDS.index(row["kind"]), row["pair_name"]
        ))
        return rows

    # -- candidate queue (M055/S05) ------------------------------------

    def candidate_projection(self) -> list[dict]:
        """The S01 candidate projection, read verbatim from the sidecar.

        One row per stored candidate, sorted by ``candidate_id``, holding
        every :data:`_CANDIDATE_FIELD_NAMES` field exactly as stored plus
        the row's ``status`` and ``recorded_at``.  Nothing is re-derived
        and nothing is defaulted: a reader sees what the reviewer's
        decision was recorded against.  A missing store is an empty
        projection; malformed lines are skipped with an INV-05-safe
        warning (line number and path only).
        """
        rows: list[dict] = []
        for candidate_id, record in sorted(
            _read_candidate_records(self.candidates_path).items()
        ):
            row: dict = {"candidate_id": candidate_id}
            for field_name in _CANDIDATE_FIELD_NAMES:
                row[field_name] = record.get(field_name)
            row["status"] = record["status"]
            row["recorded_at"] = record.get("recorded_at")
            rows.append(row)
        return rows

    def candidates_payload(self) -> dict:
        """The Candidates tab queue: the projection grouped format then kind.

        Shape (pinned by the test suite -- this is the explorer's own
        read-only contract around S01's projection, not a second store):

        - ``schema_version``: 1
        - ``counts``: total/pending/accepted/rejected over every candidate,
          plus ``formats``/``kinds`` (distinct values present)
        - ``groups``: one entry per format (alphabetical), each with its own
          status counts and a ``kinds`` list in :data:`_CANDIDATE_KINDS`
          order, each kind carrying its own status counts and the
          projection rows verbatim (sorted by ``candidate_id``)
        - ``documents``: document URL -> the served documents-store filename
          (``sha1(url).json``), so the panel can link each candidate's
          verbatim evidence to its stored document without guessing a
          digest client-side

        A missing or empty store answers zero counts and no groups -- an
        honest empty queue, never an error.
        """
        rows = self.candidate_projection()
        documents: dict[str, str] = {}
        groups_by_format: dict[str, dict[str, list[dict]]] = {}
        for row in rows:
            document_url = row.get("document_url")
            if isinstance(document_url, str) and document_url:
                documents[document_url] = (
                    f"{hashlib.sha1(document_url.encode('utf-8')).hexdigest()}.json"
                )
            format_name = row.get("format") or ""
            kind_name = row.get("kind") or ""
            groups_by_format.setdefault(format_name, {}).setdefault(
                kind_name, []
            ).append(row)

        groups: list[dict] = []
        for format_name in sorted(groups_by_format):
            kinds: list[dict] = []
            # Known kinds in vocabulary order, then anything else the store
            # holds -- an unrecognised kind is still shown, never silently
            # dropped from a queue that exists to surface what was stored.
            kind_order = list(_CANDIDATE_KINDS) + sorted(
                kind
                for kind in groups_by_format[format_name]
                if kind not in _CANDIDATE_KINDS
            )
            for kind_name in kind_order:
                kind_rows = groups_by_format[format_name].get(kind_name)
                if not kind_rows:
                    continue
                kinds.append({
                    "kind": kind_name,
                    "counts": _candidate_status_counts(kind_rows),
                    "candidates": kind_rows,
                })
            format_rows = [
                row
                for kind_rows in groups_by_format[format_name].values()
                for row in kind_rows
            ]
            groups.append({
                "format": format_name,
                "counts": _candidate_status_counts(format_rows),
                "kinds": kinds,
            })

        counts = _candidate_status_counts(rows)
        counts["formats"] = len(groups_by_format)
        counts["kinds"] = len({row.get("kind") for row in rows})
        return {
            "schema_version": 1,
            "counts": counts,
            "groups": groups,
            "documents": documents,
        }

    def set_candidate_status(self, candidate_id: str, status: str) -> dict:
        """Append one accept/reject decision; return the stored record.

        Mirrors ``candidate_facts.CandidateStore.set_status``: the status
        must be in :data:`_CANDIDATE_STATUSES` and the candidate must
        already exist, both checked **before** any append, so a refused
        decision leaves the file byte-identical.  The whole candidate
        record is rewritten with the new status (append-only: history is
        never edited), which keeps last-line-wins able to answer the
        candidate's fields from the newest line alone.

        Raises ``ValueError`` for an unknown status or candidate id and
        lets an ``OSError`` from the write propagate to the handler (which
        answers an honest 500 -- the review gate must not silently drop a
        decision it was asked to keep).
        """
        if status not in _CANDIDATE_STATUSES:
            raise ValueError(
                f"Invalid candidate status {_echo(status)!r}; "
                f"allowed: {', '.join(sorted(_CANDIDATE_STATUSES))}"
            )
        with self._candidate_write_lock:
            current = _read_candidate_records(self.candidates_path).get(candidate_id)
            if current is None:
                raise ValueError(
                    f"Unknown candidate_id {_echo(candidate_id)!r}; "
                    "only a stored candidate can be decided"
                )
            entry = dict(current)
            entry["candidate_id"] = candidate_id
            entry["status"] = status
            entry["recorded_at"] = datetime.now(timezone.utc).isoformat()
            line = json.dumps(entry, ensure_ascii=False)
            assert "\n" not in line, "json.dumps produced an embedded newline"
            with open(self.candidates_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
                os.fsync(fh.fileno())
        return entry

    def document_read(self, name: str) -> tuple[int, str | None, bytes]:
        """(status, error_message, body) for GET /api/documents/<name>.

        The name must be a documents-store filename and must resolve
        inside the export's documents dir; anything else is an honest
        404. An index entry of kind=absent has no file by design and 404s
        with the reason spelled out.
        """
        if not _DOCUMENT_NAME_RE.fullmatch(name):
            return 404, (
                f"no documents-store file named {_echo(name)!r} -- documents-store "
                "filenames are 40 lowercase hex chars plus '.json' (sha1 of the url)"
            ), b""
        path = self.documents_dir / name
        if path.resolve().parent != self.documents_dir.resolve():
            return 404, (
                f"refusing to serve {_echo(name)!r}: outside this export's documents dir"
            ), b""
        try:
            return 200, None, path.read_bytes()
        except FileNotFoundError:
            if name in self.documents_by_filename:
                return 404, (
                    f"the export is incomplete: the index names document {name} but its "
                    "file is missing from the documents dir"
                ), b""
            if name in self.absent_filenames:
                return 404, (
                    "this document is cited by the index but held no stored text "
                    "(kind=absent: the export deliberately wrote no file for it)"
                ), b""
            return 404, f"no documents-store file named {name} in this export", b""
        except OSError as exc:
            return 500, f"cannot read the document file {name}: {exc}", b""

    def _dynamic_graph_bytes(self, person_id: str) -> bytes:
        """Render (or reuse a cached) family SVG for one person.

        The cache is bounded and guarded by a lock: matplotlib uses
        process-global state and the server is threaded. Raises whatever
        the renderer raises; ``graph_read`` maps that to an honest HTTP
        response.  Nothing here writes to the export directory."""
        with self._graph_render_lock:
            cached = self._graph_bytes_cache.get(person_id)
            if cached is not None:
                self._graph_bytes_cache.move_to_end(person_id)
                return cached
            from .review_graph_render import render_person_svg_bytes

            body = render_person_svg_bytes(self.index, person_id)
            self._graph_bytes_cache[person_id] = body
            if len(self._graph_bytes_cache) > 128:
                self._graph_bytes_cache.popitem(last=False)
            return body

    def graph_read(self, name: str) -> tuple[int, str | None, bytes]:
        """(status, error_message, body) for GET /api/graphs/<name>.

        An existing file in a legacy graphs store is served byte-for-byte
        (the old SVG stores and the pre-M008 PNG stores keep working).
        A missing ``.svg`` is rendered on demand from the review index:
        the person must exist and have at least one relationship.  Anything
        else is a 404 with the index's honest reason vocabulary.
        """
        if not _GRAPH_NAME_RE.fullmatch(name):
            return 404, (
                f"no graph file named {_echo(name)!r} -- graph filenames are "
                "'P' plus the person number plus '.svg' or '.png'"
            ), b""

        # A legacy store wins: the bytes on disk are the reviewed artifact.
        if self.graphs_dir is not None:
            path = self.graphs_dir / name
            if path.resolve().parent != self.graphs_dir.resolve():
                return 404, (
                    f"refusing to serve {_echo(name)!r}: outside this export's graphs dir"
                ), b""
            try:
                return 200, None, path.read_bytes()
            except FileNotFoundError:
                pass  # fall through to the on-demand path / honest 404
            except OSError as exc:
                return 500, f"cannot read the graph file {name}: {exc}", b""

        # Both extensions are 4 characters (".svg"/.png"), so this parse is
        # extension-blind: "P1.png" and "P1.svg" both strip to "P1".
        person_id = name[:-4]
        if name.endswith(".svg"):
            if person_id not in self.people_by_id:
                return 404, f"no graph file named {name} in this export", b""
            if person_id not in self.family_endpoint_ids:
                # A person with no relationship edge has no family sheet --
                # the same honest absence an export-time render recorded.
                reason = self.graph_reason_by_id.get(person_id) or "no-family-edges"
                return 404, reason, b""
            try:
                return 200, None, self._dynamic_graph_bytes(person_id)
            except Exception as exc:  # noqa: BLE001 -- honest 500, never a traceback
                return 500, f"cannot render the graph for {person_id}: {exc}", b""

        # A .png request only ever names a legacy store file, and it was
        # absent above.  Report the index's recorded reason when there is one.
        reason = self.graph_reason_by_id.get(person_id)
        if reason is not None:
            return 404, reason, b""
        return 404, f"no graph file named {name} in this export", b""

    def _reviewed_by_identity(self) -> dict[str, dict[str, dict]]:
        """Map each prior-cycle cross-crawl identity to its newest record.

        Returns ``{"stable_fact_id": {id: rec}, "stable_key": {key: rec}}``
        so a fact's "reviewed" marker can prefer the strong identity (the
        D151 ``stable_fact_id``) and fall back to the legacy
        ``stable_key`` -- the same order :meth:`resolve_fact_target` uses.

        Walks ``self.verdicts.load()`` (every record, verdicts and recall
        reports alike, last-line-wins per fact_id) and keeps, per non-empty
        identity, the record with the highest ``recorded_at``; ties break
        by ``fact_id`` ascending (the same rule as ``_pick_newest_recall``).
        Records that carry no identity (pre-change records) never match.
        An identity the current index maps to two or more facts is left
        out entirely -- a marker is never drawn from an ambiguous identity
        (INV-02).  Returns two empty maps when the sidecar is absent or the
        session holds no store, so the read path degrades to "not
        reviewed" silently (INV-03 shape: the gap is visible, never
        fabricated).
        """
        index = self.fact_identity_index()
        reviewed: dict[str, dict[str, dict]] = {
            identity_kind: {} for identity_kind in _REVIEWED_IDENTITY_ORDER
        }
        if self.verdicts is None:
            return reviewed
        for fact_id, rec in self.verdicts.load().items():
            for identity_kind in _REVIEWED_IDENTITY_ORDER:
                identity = _stored_identity(rec, identity_kind)
                if not identity:
                    continue
                if len(index[identity_kind].get(identity) or ()) > 1:
                    continue  # ambiguous identity: never used
                current = reviewed[identity_kind].get(identity)
                if current is None or _record_is_newer(rec, current, fact_id):
                    reviewed[identity_kind][identity] = rec
        return reviewed

    # -- open-facts payload (M013 S01) --------------------------------

    def open_facts_payload(self) -> dict:
        """Assemble the open-facts payload for the Open facts tab.

        Inputs are exactly what this session already reads: the index's
        fact entries (person facts/warnings, relationships, marriage
        facts) plus ``VerdictStore.resolved()`` and ``VerdictStore.recalls()``.
        The sidecar is read through the store's public API only; the
        only extra read is ``VerdictStore.load()`` to find the latest
        record (including cleared tombstones) for provenance.  The result
        is ``{"rows": [...], "notes": [...]}``.

        Row semantics:

        - Open verdict rows: every index fact whose fact_id is not in the
          resolved view.  A cleared-latest record returns the fact to the
          open set and the row carries the tombstone's recorded_at/comment.
          counted=true, stale=false, judged=false, verdict=null.
        - Adjudicated verdict rows: every index fact carrying a live
          correct/incorrect verdict and no folded recall row.  The row
          keeps the export fact's own entry plus ``verdict`` ("correct" or
          "incorrect"), ``judged=true`` and the verdict's own
          recorded_at/comment, so the reviewer can select the facts they
          labelled by that label (and clear or re-label them).  This row is
          not open work -- counted=false -- so the tab's header count stays
          the count of open facts.
        - Unsure verdict rows: every index fact carrying a live ``unsure``
          record and no folded recall row.  Same shape as an adjudicated
          row, but ``verdict="unsure"``, ``judged=false`` and
          counted=false: the reviewer saw the fact but could not decide
          it, so it is neither open work nor a judgment (M066/S01, D204).
          This is the row the ``unsure`` chip selects.
        - Folded recall rows: a live fact-kind recall folds onto the export
          fact ``{person_id}/{field}`` when the export carries it.  The newest
          live recall wins (recorded_at descending, fact_id ascending);
          the chosen recall becomes the fact's one row.  ``verdict`` is the
          export fact's live label ("correct"/"incorrect") or null when it
          carries none, so the row classifies by its label.  counted=true.
          The underlying open verdict row, if any, is suppressed.
        - Standalone recall rows: live recall reports that did not fold
          (person-kind recalls, or fact-kind recalls whose export fact is
          absent).  counted=true, verdict=null.  stale=true when the
          recall's person_id is a non-empty id that the export no longer
          lists; unanchored person-kind recalls (person_id == "") are never
          stale.
        - Stale verdict rows: resolved records whose fact_id is not among
          the export's fact ids, plus live ``unsure`` records whose fact is
          gone.  counted=false; the row restates the record's own verdict
          label.  Cleared-latest records on dropped fact ids emit nothing.
        - Degrade note: when the sidecar has unparsable lines, a single
          ``malformed_sidecar_lines`` note is appended; a missing sidecar
          is a fresh export and produces no note.
        - Drift note: when the sidecar holds records whose ``fact_id`` a
          later crawl recycled for different content *and* whose
          cross-crawl identities resolve nowhere, a single
          ``drifted_verdict_records`` note reports the count.  Those
          records are refused by the effective view (INV-03: a failed
          identity check rejects the verdict, never the fact or the
          person), so the note is what keeps the drift visible.
        - Reattach note: when a record's stored ``fact_id`` no longer
          names the fact it judges but its cross-crawl identity resolves
          to exactly one current fact, the record is applied under that
          fact and one ``reattached_verdict_records`` note reports the
          count -- the review is not lost, but the sidecar's ids are stale
          and the operator can still migrate it.
        """
        if self.verdicts is None:
            resolution = VerdictResolution()
            recalls: dict[str, dict] = {}
            latest: dict[str, dict] = {}
            malformed = 0
        else:
            resolution = self._verdict_resolution()
            recalls = self.verdicts.recalls()
            latest = self.verdicts.load()
            malformed = self.verdicts.malformed_lines()
        resolved = resolution.resolved
        drifted = len(resolution.refused)
        reattached = len(resolution.reattached)

        fact_map = self.fact_map()
        reviewed_by = self._reviewed_by_identity()
        # The facts a refused (drifted) verdict was about, identified by the
        # record's stored cross-cycle key.  The chip filters on this flag;
        # a key that matches no current fact (gone) has no row to mark.
        drifted_keys = {
            identity
            for identity in (
                _stored_identity(rec, "stable_key")
                for rec in resolution.refused.values()
            )
            if identity
        }
        stale_unsure = {
            fid: rec for fid, rec in latest.items()
            if live_verdict_state(rec) == "unsure"
            and fid not in fact_map
            and fid not in resolved
        }
        folded_export_ids, folded_recall_ids, folded_rows = _folded_recall_rows(
            self, recalls, fact_map, resolved, latest, reviewed_by, drifted_keys
        )
        open_rows = _open_verdict_rows(
            self, fact_map, resolved, latest, folded_export_ids, reviewed_by,
            drifted_keys,
        )
        standalone_rows = _standalone_recall_rows(
            self, recalls, folded_recall_ids, reviewed_by
        )
        stale_rows = _stale_verdict_rows(
            self, resolved, fact_map, stale_unsure
        )

        rows = _order_open_facts_rows(open_rows + folded_rows + standalone_rows + stale_rows)
        notes: list[dict] = []
        if malformed:
            notes.append({
                "code": "malformed_sidecar_lines",
                "message": (
                    f"{malformed} unparsable sidecar lines skipped; "
                    "their records are missing from this view."
                ),
            })
        if drifted:
            notes.append({
                "code": "drifted_verdict_records",
                "message": (
                    f"{drifted} verdict records name a fact_id that now denotes "
                    "different content (the id was recycled by a later crawl) and "
                    "no cross-crawl identity of theirs resolves to a current fact; "
                    "they are not applied to any fact. Use the drifted chip to "
                    "find the facts that can still be matched, then re-record "
                    "them, or migrate the sidecar."
                ),
            })
        if reattached:
            notes.append({
                "code": "reattached_verdict_records",
                "message": (
                    f"{reattached} verdict records name a fact_id this export no "
                    "longer carries (or that now denotes different content); each "
                    "was reattached to the fact its cross-crawl identity names. "
                    "The judgments are applied; run "
                    "scripts/reanchor_verdicts_by_stable_id.py --apply to migrate "
                    "the sidecar's stale ids."
                ),
            })
        return {"rows": rows, "notes": notes}

    # -- verdict-summary payload (M019 S01) ---------------------------

    def verdict_summary_payload(self, export_type: str | None = None) -> dict:
        """Roll review progress up over the full verdict sidecar.

        ``export_type`` (quick task 15) optionally narrows every count to a
        single GEDCOM export scope, using each index person's stamped
        ``export_types`` membership.  A fact qualifies when any person it
        names belongs to the scope -- a relationship or marriage spans two
        people, and one endpoint in scope makes the fact relevant to that
        export.  Unanchored recall rows name no person, so a specific
        scope excludes them.  ``None`` (or ``""``/:data:`ALL_FACTS_SCOPE`)
        keeps the full rollup and names it ``all-facts``; an unknown name
        raises ``ValueError``.

        Returns ``{"scope": <name>, "kinds": {...}, "warning": {...},
        "judged": [...], "totals": {...}}`` where ``kinds`` has one row per
        fact-kind (``person``, ``relationship``, ``marriage``) and
        ``warning`` is the separate warning bucket (MEM126: warning-kind
        verdicts never fold into incorrect).  ``scope`` always names what
        was counted (M066/S04), never ``None``.  ``totals`` sums the three
        kind rows (warning is deliberately excluded, as in the table) and
        adds the finish signal: ``open`` (the table's ``still_open``),
        ``unsure``, ``finish_signal = open + unsure`` (D203's finish line),
        ``finished`` (``finish_signal == 0``) and the scope's
        ``people_total``/``people_done`` pair read from the person rollup
        for this same scope.

        Each kind row carries six numbers:

        - ``correct`` / ``incorrect`` -- live polarity verdicts bucketed
          by the fact's index kind (the index is authoritative, so a
          verdict's own ``fact_kind`` field cannot drift the count);
        - ``unsure`` -- live ``unsure`` records (M066/S01, D204): facts the
          reviewer saw but could not decide from the document.  They are
          bucketed by the index kind, never enter ``correct``/
          ``incorrect`` or ``judged``, and leave ``still_open`` because a
          live verdict exists;
        - ``recall`` -- live (uncleared) recall reports.  Recall reports
          name missing people and missing vital facts, so every recall
          lands under ``person``; relationship and marriage are always 0
          (no recall mechanism exists for those kinds);
        - ``still_open`` -- un-adjudicated index facts of that kind (no
          live verdict at all; a cleared verdict returns the fact here);
        - ``cleared`` -- cleared recall reports (a ``"cleared"``
          tombstone whose record was a recall), the resolved half of the
          recall loop.

        The warning bucket carries ``correct`` / ``incorrect`` (warning
        facts the reviewer adjudicated) and ``still_open`` (un-adjudicated
        warning facts).  It deliberately carries no ``unsure`` number, so
        an unsure warning fact leaves the warning row rather than being
        misattributed to a kind.

        ``judged`` is the read-only list of the actual adjudicated facts
        behind those correct/incorrect counts (M049 S03): one entry per
        live polarity verdict, carrying its kind, polarity, ``fact_id``,
        and person identity (plus the second person for relationship and
        marriage facts, and ``field``/``value`` for person and marriage
        facts).  It lets the summary list the judged facts behind each
        count in place, independent of any Facts-tab filter state.

        Computed read-only from the index's fact map plus the full sidecar
        (``VerdictStore.load()`` for the cleared-recall tombstones,
        ``resolved()`` and ``recalls()`` for the live views).  No store is
        opened for writing, no file is written, and a request that changes
        nothing on the sidecar changes no byte on disk.
        """
        if self.verdicts is None:
            resolved: dict[str, dict] = {}
            recalls: dict[str, dict] = {}
            latest: dict[str, dict] = {}
        else:
            resolved = self.resolved_fact_verdicts()
            recalls = self.verdicts.recalls()
            latest = self.verdicts.load()

        fact_map = self.fact_map()
        folded_export_ids, _, _ = _folded_recall_rows(
            self, recalls, fact_map, resolved, latest, {}, set()
        )

        count_scope, scope_name = resolve_progress_scope(export_type)

        def person_in_scope(person_id: str) -> bool:
            """True when the person's stamped export_types names the scope.

            ``None`` membership (a review-only index that wrote no
            export_types) reads as "no scopes": an old index filtered by a
            specific type shows nothing rather than a fabricated match.
            Delegates to the one scope predicate the person rollup also
            shares, so the kind view and the person view cannot disagree.
            """
            return _person_in_scope(self, count_scope, person_id)

        def fact_in_scope(info: dict | None, fallback_person_id: str = "") -> bool:
            """Any-endpoint membership: one person in scope keeps the fact."""
            return _fact_in_scope(self, count_scope, info, fallback_person_id)

        kinds: dict[str, dict[str, int]] = {
            kind: {"correct": 0, "incorrect": 0, "unsure": 0, "recall": 0,
                   "still_open": 0, "cleared": 0}
            for kind in _SUMMARY_KINDS
        }
        warning: dict[str, int] = {"correct": 0, "incorrect": 0, "still_open": 0}

        # Live polarity verdicts bucketed by the fact's index kind (the
        # index is authoritative, so an empty/stale record fact_kind can
        # never miscount); unknown fact_ids fall back to the record's own
        # fact_kind so a stale verdict still lands somewhere honest.
        for fact_id, rec in resolved.items():
            info = fact_map.get(fact_id)
            if not fact_in_scope(info, rec.get("person_id", "")):
                continue
            kind = (info or {}).get("kind") or rec.get("fact_kind", "")
            verdict = rec.get("verdict", "")
            if kind == "warning":
                target = warning
            elif kind in kinds:
                target = kinds[kind]
            else:
                # A resolved verdict with an unknown kind is not a
                # person/relationship/marriage fact; keep it out of the
                # three-kind rollup rather than misattributing it.
                continue
            if verdict in ("correct", "incorrect"):
                target[verdict] += 1

        # The read-only judged-facts list behind those correct/incorrect
        # counts.  Same kind resolution as the count loop (the index kind
        # is authoritative; a junk kind is dropped, never misattributed).
        judged: list[dict] = []
        for fact_id, rec in resolved.items():
            verdict = rec.get("verdict", "")
            if verdict not in ("correct", "incorrect"):
                continue
            info = fact_map.get(fact_id)
            if not fact_in_scope(info, rec.get("person_id", "")):
                continue
            kind = (info or {}).get("kind") or rec.get("fact_kind", "")
            if kind not in ("person", "relationship", "marriage", "warning"):
                continue
            person_id = (info or {}).get("person_id") or rec.get("person_id", "")
            person_name = (info or {}).get("person_name")
            if person_name is None:
                person = self.people_by_id.get(person_id)
                person_name = (
                    self._person_name(person) if person is not None else person_id
                )
            entry = (info or {}).get("entry") or {}
            row = {
                "kind": kind,
                "verdict": verdict,
                "fact_id": fact_id,
                "person_id": person_id,
                "person_name": person_name,
                "field": entry.get("field"),
                "value": entry.get("value"),
                # A record whose fact_id the export no longer carries is a
                # stale entry: it still counts (the sidecar is the review
                # ledger) but the DELETE route cannot clear it because the
                # id is not a fact of this session.  The drill-down renders
                # it read-only, the same shape the Facts tab uses.
                "stale": info is None,
            }
            if info is not None and kind in ("relationship", "marriage"):
                row["person_b_id"] = info.get("person_b_id")
                row["person_b_name"] = info.get("person_b_name")
            judged.append(row)

        # Recall reports are person-domain (missing person / missing vital
        # fact), so the whole live-recall set lands under ``person``.  An
        # unanchored recall names no person and therefore belongs to no
        # export scope: a specific type excludes it.
        kinds["person"]["recall"] = sum(
            1 for rec in recalls.values()
            if person_in_scope(rec.get("person_id", ""))
        )

        # Cleared recalls: the last record is a cleared tombstone whose
        # fact_kind marks the original as a recall report.
        for rec in latest.values():
            if rec.get("verdict") == "cleared" and rec.get("fact_kind") in (
                "recall_person", "recall_fact"
            ):
                if person_in_scope(rec.get("person_id", "")):
                    kinds["person"]["cleared"] += 1

        # Live unsure verdicts: the shared bucket helper classifies each
        # fact's latest live record, so a fact the reviewer saw but could
        # not decide moves out of still_open into its kind's unsure number
        # while staying out of correct/incorrect (M066/S01, D204).  A fact
        # the reviewer also reported missing stays a recall row (one fact,
        # one row), so folded_export_ids wins.  The warning bucket carries
        # no unsure column (MEM126 keeps its three numbers), so an unsure
        # warning leaves that row rather than being misattributed.
        live_unsure_ids: set[str] = set()
        for fact_id, info in fact_map.items():
            if fact_id in resolved or fact_id in folded_export_ids:
                continue
            if _effective_verdict_state(fact_id, resolved, latest, info) != "unsure":
                continue
            if not fact_in_scope(info):
                continue
            live_unsure_ids.add(fact_id)
            kind = info["kind"]
            if kind in kinds:
                kinds[kind]["unsure"] += 1

        # Still-open: every index fact with no live verdict at all (no
        # correct/incorrect, no unsure) and no folded live recall (a fact
        # the reviewer reported missing is a recall row, not a still-open
        # row -- one fact, one row).
        for fact_id, info in fact_map.items():
            if (
                fact_id in resolved
                or fact_id in live_unsure_ids
                or fact_id in folded_export_ids
            ):
                continue
            if not fact_in_scope(info):
                continue
            kind = info["kind"]
            if kind == "warning":
                warning["still_open"] += 1
            elif kind in kinds:
                kinds[kind]["still_open"] += 1

        # The three-kind totals the finish-signal work reads (M066/S04).
        # The warning bucket stays separate, exactly as in the table, so the
        # totals are person + relationship + marriage.  ``open`` is the
        # table's ``still_open`` under the name the finish line uses; the
        # finish signal is open + unsure (D203), and people-done comes from
        # the person rollup for this same scope so the closeout cannot print
        # two different population numbers.  Warnings are outside every
        # denominator (a debug metric, D203).
        totals = {
            state: sum(kinds[kind][state] for kind in _SUMMARY_KINDS)
            for state in (
                "correct", "incorrect", "unsure", "recall",
                "still_open", "cleared",
            )
        }
        rollup = self.person_progress_payload(count_scope)
        totals["open"] = totals["still_open"]
        totals["finish_signal"] = totals["open"] + totals["unsure"]
        totals["finished"] = totals["finish_signal"] == 0
        totals["people_total"] = rollup["totals"]["people_total"]
        totals["people_done"] = rollup["totals"]["people_done"]

        return {
            "scope": scope_name,
            "kinds": kinds,
            "warning": warning,
            "judged": judged,
            "totals": totals,
        }

    def progress_payload(self, export_type: str | None = None) -> dict:
        """The one closeout answer: a named scope's finish signal and done.

        This is the milestone's defaulted progress surface (M066/S04,
        D203, R113).  Omitting the scope counts the default
        :data:`DEFAULT_PROGRESS_SCOPE` -- not the whole-export corpus,
        which is deliberately not a finishable denominator -- and
        :data:`ALL_FACTS_SCOPE` (or ``None``/``""``) asks for the unscoped
        view.  The payload always names its scope, so a number can never be
        read without its population:

        - ``scope`` -- the name that was counted (never ``None``);
        - ``default_scope`` -- the constant an unnamed call resolves to;
        - ``totals`` -- the person rollup's distinct-fact counts
          (``total``/``reviewed``/``judged``/``unsure``/``open``), the
          scope's ``people_total``/``people_done`` pair, and the finish
          signal ``finish_signal = open + unsure`` with its ``finished``
          boolean (D203's finish line is ``finish_signal == 0``);
        - ``summary`` -- the kind-view rollup for the same scope
          (``kinds``/``warning``/``judged``/``totals``), so the closeout
          can quote one scope's per-kind table alongside the signal.

        Read-only and cached: both halves are the existing per-scope
        payloads, so this adds no extra fact pass.
        """
        requested = DEFAULT_PROGRESS_SCOPE if export_type is None else export_type
        count_scope, scope_name = resolve_progress_scope(requested)
        rollup = self.person_progress_payload(count_scope)
        summary = self.verdict_summary_payload(count_scope)
        totals = dict(rollup["totals"])
        totals["finish_signal"] = totals["open"] + totals["unsure"]
        totals["finished"] = totals["finish_signal"] == 0
        return {
            "scope": scope_name,
            "default_scope": DEFAULT_PROGRESS_SCOPE,
            "totals": totals,
            "summary": {
                "kinds": summary["kinds"],
                "warning": summary["warning"],
                "judged": summary["judged"],
                "totals": summary["totals"],
            },
        }

    # -- person progress rollup (M066/S02) ----------------------------

    def _verdict_view_stamp(self) -> tuple:
        """A cheap identity for the current verdict view.

        The sidecar is append-only, so a write always grows it; an operator
        edit (or a same-size hand repair) moves its nanosecond mtime.  The
        pair is therefore enough to tell the rollup cache when the view it
        summarized is gone, without re-reading the JSONL file (which is
        exactly the cost the cache exists to avoid).

        A session with no store and a session whose store file does not
        exist yet both answer a stable empty stamp: both views hold no
        record, so the rollup is the same all-open payload.
        """
        store = self.verdicts
        if store is None:
            return ("no-store",)
        path = Path(store.path)
        try:
            stat = path.stat()
        except OSError:
            return ("absent", str(path))
        return (str(path), stat.st_size, stat.st_mtime_ns)

    def person_progress_payload(self, export_type: str | None = None) -> dict:
        """Roll review progress up per person over every fact touching them.

        The unit is the person, not the fact: one pass over the session's
        ``fact_map`` groups every reviewable fact under each of its
        endpoints (``person_id`` and, for a relationship or marriage,
        ``person_b_id``), classifies it with the one shared bucket helper
        (:func:`_effective_verdict_state`, the same classification the
        kind-view summary uses) and answers per person:

        - ``total`` -- reviewable facts touching the person (person fields,
          marriage fields and relationship edges);
        - ``reviewed`` -- the judged count (D203's "reviewed facts":
          ``correct`` + ``incorrect`` resolved through the resolver).  It is
          an alias of ``judged`` under the name the people list shows;
        - ``judged`` -- live polarity verdicts;
        - ``unsure`` -- live ``unsure`` records (M066/S01, D204), which keep
          the person from done while never counting as judged;
        - ``open`` -- no live verdict at all;
        - ``done`` -- ``unsure == 0 and open == 0`` (D203): every fact
          touching the person is judged.  A person with no reviewable fact
          is done vacuously, which is what keeps warnings out of the
          denominator (D203: warnings are a debug metric, never judged and
          never in the denominator) instead of making progress unreachable.

        The scope is the summary's: ``export_type`` names one GEDCOM export
        scope and a fact qualifies when **any** endpoint is stamped in it;
        ``None`` is the unscoped view over the whole export.  The people
        map holds exactly the people stamped in the scope (everyone when
        unscoped), so ``totals.people_total`` is the scope's population and
        ``totals.people_done`` is the 16-of-165 numerator/denominator pair.
        An endpoint of an in-scope fact that is itself out of scope is not
        counted: it is not part of that scope's population.  A relationship
        or marriage fact therefore counts once for each in-scope endpoint,
        so per-person ``total`` values do **not** sum to the fact totals
        when edges are shared; the ``totals`` block counts each fact once.

        ``totals`` carries ``total``/``reviewed``/``judged``/``unsure``/
        ``open`` over distinct facts plus ``people_total``/``people_done``
        and the finish signal (M066/S04): ``finish_signal`` is
        ``open + unsure`` (D203's finish line, zero when the scope is
        finished) and ``finished`` is ``finish_signal == 0``.  Its
        judged/unsure/open numbers equal the kind-view summary's
        ``correct + incorrect`` / ``unsure`` / ``still_open`` for the same
        scope, including a judged record whose fact the current export no
        longer carries (the kind view lists it as a stale judged entry, so
        the person view counts it for the person the record names).  A
        fact the reviewer reported missing is a recall row in the kind
        view, never open work, so it is not in the person denominator
        either -- a failed check rejects the fact from the progress
        denominator, never the person (INV-03 shape).

        The payload always names its scope, never ``None``: the unscoped
        view is named :data:`ALL_FACTS_SCOPE` (M066/S04).  Pass
        :data:`DEFAULT_PROGRESS_SCOPE` (or use :meth:`progress_payload`)
        for the milestone's default closure count.

        Computed once per (session, scope) and cached against the export
        and the verdict view: the export is immutable for the session's
        lifetime and :meth:`_verdict_view_stamp` invalidates on any sidecar
        change, so a reviewer's click is paid for once, not per request.
        Read-only: no store is opened for writing and no file is written.
        """
        count_scope, _scope_name = resolve_progress_scope(export_type)
        stamp = self._verdict_view_stamp()
        if self._person_progress_stamp != stamp:
            self._person_progress_cache.clear()
            self._person_progress_stamp = stamp
        cache_key = count_scope or ""
        cached = self._person_progress_cache.get(cache_key)
        if cached is None:
            cached = self._compute_person_progress(count_scope)
            self._person_progress_cache[cache_key] = cached
        return cached

    def _compute_person_progress(self, export_type: str | None) -> dict:
        """Build one scope's person rollup (see person_progress_payload).

        ``export_type`` is the *count* scope: ``None`` is the unscoped view
        (the payload names it :data:`ALL_FACTS_SCOPE`) and a canonical
        export-type name narrows the population to that scope's stamped
        people.
        """
        if self.verdicts is None:
            resolved: dict[str, dict] = {}
            recalls: dict[str, dict] = {}
            latest: dict[str, dict] = {}
        else:
            resolved = self.resolved_fact_verdicts()
            recalls = self.verdicts.recalls()
            latest = self.verdicts.load()

        fact_map = self.fact_map()
        # The same fold the summary applies: a fact the reviewer reported
        # missing is a recall row there, never still-open work, and a
        # fact carrying both an unsure record and a live recall folds to
        # its one recall row (one fact, one row).
        folded_export_ids, _, _ = _folded_recall_rows(
            self, recalls, fact_map, resolved, latest, {}, set()
        )

        people: dict[str, dict] = {}
        for person in self.people:
            person_id = person["id"]
            if not _person_in_scope(self, export_type, person_id):
                continue
            people[person_id] = {
                "total": 0,
                "reviewed": 0,
                "judged": 0,
                "unsure": 0,
                "open": 0,
                "done": True,
            }

        totals = {
            "total": 0,
            "reviewed": 0,
            "judged": 0,
            "unsure": 0,
            "open": 0,
            "people_total": len(people),
            "people_done": 0,
        }

        def count(endpoint: str, bucket: str) -> None:
            """Count one fact for one endpoint, if that endpoint is in scope."""
            counts = people.get(endpoint)
            if counts is None:
                return
            counts["total"] += 1
            counts[bucket] += 1

        for fact_id, info in fact_map.items():
            kind = info["kind"]
            if kind == "warning":
                # D203: warnings are a debug metric, never in the
                # denominator and never judged.
                continue
            if not _fact_in_scope(self, export_type, info):
                continue
            state = _effective_verdict_state(fact_id, resolved, latest, info)
            if state in ("correct", "incorrect"):
                bucket = "judged"
            elif state == "unsure":
                if fact_id in folded_export_ids:
                    continue
                bucket = "unsure"
            else:
                if fact_id in folded_export_ids:
                    continue
                bucket = "open"
            # Dedupe in case a malformed export ever names one person as
            # both endpoints: one fact touches one person once.
            for endpoint in dict.fromkeys(
                pid for pid in (info.get("person_id"), info.get("person_b_id")) if pid
            ):
                count(endpoint, bucket)
            totals["total"] += 1
            totals[bucket] += 1

        # A judged record whose fact the current export no longer carries
        # is still a judged entry in the kind view (its ``judged`` list
        # shows it as stale), so the person view counts it for the person
        # the record names -- the person view and the kind view cannot
        # disagree.  Unsure and open are fact_map-only in the kind view, so
        # a stale unsure record stays out of both here as well.
        for fact_id, rec in resolved.items():
            if fact_id in fact_map:
                continue
            kind = rec.get("fact_kind", "")
            if kind not in _SUMMARY_KINDS:
                continue
            if not _fact_in_scope(self, export_type, None, rec.get("person_id", "")):
                continue
            state = live_verdict_state(rec)
            if state not in ("correct", "incorrect"):
                continue
            count(rec.get("person_id", ""), "judged")
            totals["total"] += 1
            totals["judged"] += 1

        person_done = 0
        for counts in people.values():
            counts["reviewed"] = counts["judged"]
            counts["done"] = counts["unsure"] == 0 and counts["open"] == 0
            if counts["done"]:
                person_done += 1
        totals["reviewed"] = totals["judged"]
        totals["people_done"] = person_done
        # M066/S04: the finish line is open + unsure = 0 (D203); warnings
        # are outside the denominator entirely, so this sum is the whole
        # remaining obligation for the scope.
        totals["finish_signal"] = totals["open"] + totals["unsure"]
        totals["finished"] = totals["finish_signal"] == 0

        return {
            "scope": export_type or ALL_FACTS_SCOPE,
            "people": people,
            "totals": totals,
        }

    # -- timeline payload (M020 S01 T01) ------------------------------

    def _timeline_family_for(self, person_id: str) -> dict:
        """Per-person family adjacency for the timeline payload: the four
        buckets (parents / children / spouses / siblings) with each edge
        deep-copied from the shared ``_adjacency`` (never mutated -- the
        copy is a ``json.loads(json.dumps(...))`` round-trip), and spouse
        edges additionally carrying their recorded marriage facts.

        Marriage facts are looked up by the same ``marriages_by_pair`` key
        every other payload uses (``tuple(sorted((person_id, other)))``)
        and attached as a list of ``{field, fact_id, value,
        evidence_text}`` -- an empty list when no marriage is recorded, the
        honest gap (INV-03 shape: visible, never silent). No recomputation,
        no schema change, no new verdict kind.
        """
        family = json.loads(json.dumps(self._adjacency[person_id]))
        for edge in family.get("spouses", []):
            pair = tuple(sorted((person_id, edge["id"])))
            marriage = self.marriages_by_pair.get(pair)
            if marriage is None:
                edge["marriage_facts"] = []
                continue
            edge["marriage_facts"] = [
                {
                    "field": fact.get("field"),
                    "fact_id": fact.get("fact_id"),
                    "value": fact.get("value"),
                    "evidence_text": fact.get("evidence_text"),
                }
                for fact in (marriage.get("facts") or [])
            ]
        return family

    def timeline_payload(self) -> dict:
        """The Discovery timeline graph payload: every person in the
        index's own id order (the search's discovery order, P0..Pn),
        each carrying ``depth_discovered`` and per-fact verdict state
        read from the sidecar, plus the relationship edges the graph draws
        between nodes.

        The person order is the index's list order *exactly* -- never
        re-sorted -- so a person's position is its discovery sequence
        number (P1, P2, ...), not a lexical id sort (which would put P10
        before P2).  The verdict state is the same re-keyed effective view
        every other payload reads (:meth:`resolved_fact_verdicts`, keyed by
        the current fact id so a renumbered verdict reattaches): no new
        verdict kind, no schema change, the D085 mutation-bump contract
        untouched.  Computed read-only.
        """
        if self.verdicts is None:
            resolved: dict[str, dict] = {}
        else:
            resolved = self.resolved_fact_verdicts()
        reviewed_by = self._reviewed_by_identity()
        fact_map = self.fact_map()

        people: list[dict] = []
        for person in self.people:  # index order == id order (discovery order)
            facts: list[dict] = []
            for fact in (person.get("facts") or []):
                fid = fact.get("fact_id")
                facts.append({
                    "fact_id": fid,
                    "field": fact.get("field"),
                    "value": fact.get("value"),
                    "verdict": resolved.get(fid) if fid else None,
                    "reviewed": _reviewed_dict(
                        _reviewed_for_info(reviewed_by, fact_map.get(fid, {}))
                    ) if fid else None,
                })
            people.append({
                "id": person["id"],
                "name": self._person_name(person),
                "generation": person.get("generation"),
                "depth_discovered": person.get("depth_discovered"),
                "facts": facts,
                "family": self._timeline_family_for(person["id"]),
            })

        relationships: list[dict] = []
        for rel in self.relationships:
            fid = rel.get("fact_id")
            relationships.append({
                "type": rel["type"],
                "person_a": rel["person_a"],
                "person_b": rel["person_b"],
                "fact_id": fid,
                "reviewed": _reviewed_dict(
                    _reviewed_for_info(reviewed_by, fact_map.get(fid, {}))
                ) if fid else None,
            })

        return {"people": people, "relationships": relationships}


# ----------------------------------------------------------------------
# Open-facts payload helpers (M013 S01)
# ----------------------------------------------------------------------


#: The four buckets one live sidecar record can occupy (M066/S01, D204).
#: ``correct``/``incorrect`` judge the fact, ``unsure`` records that the
#: reviewer saw it but could not decide it from the document, and ``open``
#: means there is no live verdict at all.
VERDICT_BUCKET_STATES: tuple[str, ...] = ("correct", "incorrect", "unsure", "open")


def live_verdict_state(record: dict | None) -> str:
    """Classify one live sidecar record into ``correct`` / ``incorrect`` /
    ``unsure`` / ``open``.

    This is the one bucket helper the Verdict summary, the Open-facts rows
    and the person progress rollup share (M066/S01, D204), so the kind view
    and the person view cannot disagree about what a record means:

    - ``correct`` / ``incorrect`` -- a live polarity verdict
      (``review_verdicts.JUDGED_VERDICTS``), the values every judged count
      is built from;
    - ``unsure`` -- a live record the reviewer saw but could not decide
      from the document in front of them; it is deliberately not a
      polarity, so it never enters a judged count;
    - ``open`` -- no live verdict at all: no record, a ``cleared``
      tombstone (the fact returned to open), a recall report, or a
      hand-edited out-of-vocabulary value.  An unknown value reads as open
      rather than as a judgment -- the fail-closed shape ``resolved()``
      applies to store drift.
    """
    verdict = (record or {}).get("verdict")
    if verdict == "unsure":
        return "unsure"
    if verdict in review_verdicts.JUDGED_VERDICTS:
        return verdict
    return "open"


def _row_verdict_label(state: str) -> str | None:
    """The ``verdict`` label an Open-facts row carries for one bucket
    state: the three live labels verbatim, ``None`` for an open row (no
    live verdict, including a cleared tombstone)."""
    return state if state in ("correct", "incorrect", "unsure") else None


# ----------------------------------------------------------------------
# Export-scope predicates (M066/S02)
# ----------------------------------------------------------------------


def _person_in_scope(
    session: "ReviewSession", export_type: str | None, person_id: str
) -> bool:
    """True when the person's stamped ``export_types`` names the scope.

    ``None`` membership (a review-only index that wrote no export_types)
    reads as "no scopes": an old index filtered by a specific type shows
    nothing rather than a fabricated match.  ``export_type`` is ``None``
    for the unscoped view, which contains everyone.
    """
    if export_type is None:
        return True
    person = session.people_by_id.get(person_id or "")
    return person is not None and export_type in (person.get("export_types") or [])


def _fact_in_scope(
    session: "ReviewSession",
    export_type: str | None,
    info: dict | None,
    fallback_person_id: str = "",
) -> bool:
    """Any-endpoint scope membership: one person in scope keeps the fact.

    A relationship or marriage spans two people, and one endpoint in scope
    makes the fact relevant to that export.  When the fact is not in the
    current export (a stale verdict record), the record's own person id is
    the only endpoint evidence available.
    """
    if export_type is None:
        return True
    if info is not None:
        ids = (info.get("person_id"), info.get("person_b_id"))
    else:
        ids = (fallback_person_id,)
    return any(_person_in_scope(session, export_type, pid) for pid in ids if pid)


def _effective_verdict_state(
    fact_id: str,
    resolved: dict[str, dict],
    latest: dict[str, dict],
    info: dict | None,
) -> str:
    """The bucket state for one current fact under the effective verdict
    view.

    A correct/incorrect record counts only when ``resolved`` (the effective
    view, which reattaches cross-crawl identities and refuses drifted ones)
    applies it to this fact.  A refused record in the raw ``latest`` map
    therefore leaves the fact **open**: a recycled ``fact_id`` must never
    make a fact wear another fact's judgment (INV-03).

    ``unsure`` is read from the raw latest record because ``resolved()``
    deliberately excludes it (it is not a judgment), but only when the
    record still agrees with the fact its id names
    (:func:`_verdict_agrees_with_fact`) -- the same fail-closed identity
    check the judged view applies, so a recycled id cannot label new
    content unsure.  Everything else -- no record, a cleared tombstone, a
    recall report, a refused or out-of-vocabulary value -- is open.
    """
    if fact_id in resolved:
        return live_verdict_state(resolved[fact_id])
    rec = latest.get(fact_id)
    if (
        live_verdict_state(rec) == "unsure"
        and _verdict_agrees_with_fact(rec, info)
    ):
        return "unsure"
    return "open"


def _stored_identity(rec: dict, field_name: str) -> str:
    """One stored identity field as a non-empty string, or ``""``.

    A hand-edited or truncated sidecar line can carry a non-string value
    (``null``, a number, an object).  Such a record degrades to "no
    identity" for that tier instead of raising out of a payload render --
    the read path rejects the identity, never the fact or the person
    (INV-03).
    """
    value = rec.get(field_name)
    return value if isinstance(value, str) and value else ""


def _fact_stable_fact_id(info: dict) -> str:
    """The cross-crawl stable fact id for one ``_index_fact_map`` value.

    Delegates to ``review_verdicts.stable_fact_id_for_fact`` so the write
    path (which persists the id beside the fact at record time) and the
    read path (which resolves a stored record by it) can never drift
    (R082).  Every kind the current exporter writes carries an explicit
    ``stable_fact_id`` on its index entry; a legacy entry that carries
    neither that field nor a derivable ``stable_id`` answers ``""`` -- an
    identity that never matches a stored record -- so an old index
    degrades to the ``stable_key`` fallback instead of fabricating a
    binding (the same fail-closed shape as :func:`_fact_stable_key`).
    """
    return review_verdicts.stable_fact_id_for_fact(info)


#: The identity kinds a "reviewed" marker may be drawn from, strongest
#: first.  ``_reviewed_by_identity`` builds one map per kind and
#: :func:`_reviewed_lookup` walks this order.
_REVIEWED_IDENTITY_ORDER: tuple[str, ...] = ("stable_fact_id", "stable_key")


def _record_is_newer(candidate: dict, current: dict, candidate_id: str) -> bool:
    """Whether *candidate* supersedes *current* under the one ordering rule
    every cross-cycle map uses: higher ``recorded_at`` wins, ties break by
    ``fact_id`` ascending."""
    candidate_date = candidate.get("recorded_at") or ""
    current_date = current.get("recorded_at") or ""
    if candidate_date != current_date:
        return candidate_date > current_date
    return candidate_id < (current.get("fact_id") or "")


def _newer_record(current: dict | None, candidate: dict) -> dict:
    """The winning record when two stored records name the same current
    fact: *current* stays unless *candidate* is newer by
    :func:`_record_is_newer`."""
    if current is None:
        return candidate
    candidate_id = candidate.get("fact_id") or ""
    return candidate if _record_is_newer(candidate, current, candidate_id) else current


def _reviewed_lookup(
    reviewed_by: dict[str, dict[str, dict]],
    *,
    stable_fact_id: str = "",
    stable_key: str = "",
) -> dict | None:
    """The prior record for one fact identity, strongest identity first.

    *reviewed_by* is :meth:`ReviewSession._reviewed_by_identity`'s two-map
    shape.  The ``stable_fact_id`` is tried first and only falls back to
    the legacy ``stable_key`` when it names no prior record, mirroring the
    resolution order; both maps already exclude ambiguous identities, so
    a marker is never drawn from one (INV-02).
    """
    if stable_fact_id:
        rec = (reviewed_by.get("stable_fact_id") or {}).get(stable_fact_id)
        if rec is not None:
            return rec
    if stable_key:
        return (reviewed_by.get("stable_key") or {}).get(stable_key)
    return None


def _reviewed_for_info(
    reviewed_by: dict[str, dict[str, dict]], info: dict
) -> dict | None:
    """The prior record for one ``_index_fact_map`` value, via both of the
    identities its index entry carries."""
    return _reviewed_lookup(
        reviewed_by,
        stable_fact_id=_fact_stable_fact_id(info),
        stable_key=_fact_stable_key(info),
    )


def _fact_stable_key(info: dict) -> str:
    """The cross-cycle stable key for one ``_index_fact_map`` value.

    Delegates to ``review_verdicts.stable_key_for_fact`` (M066/S03/T02),
    which reads both the ``FactEntry`` shape and this flat index-map shape
    (``person_name``/``person_b_name`` beside ``kind``/``entry``) with one
    code path.  The write path (cycle 1) and the read path (cycle 2)
    therefore compute the identical key (R082); the resolution walk in
    ``review_verdicts.resolve_identity_target`` uses the same helper, so a
    record reattaches identically through the explorer, the export hook and
    the offline migrations.

    Unknown kinds answer ``""`` -- a key that never matches a stored record
    -- so a kind the caller does not expect degrades to "not reviewed"
    instead of fabricating a match (INV-03 shape).
    """
    return review_verdicts.stable_key_for_fact(info)


def _verdict_agrees_with_fact(rec: dict, info: dict | None) -> bool:
    """Whether one stored verdict record still names the fact its
    ``fact_id`` denotes (M048).

    Delegates the content comparison to
    ``review_verdicts.verdict_agrees_with_fact`` (M066/S03/T02) -- the same
    check the export hook and the offline migrations apply -- after keeping
    the read path's one local nuance: ``info is None`` means the id names no
    fact in this export, so nothing was recycled into it and the record is
    kept (the stale-verdict row path reports it honestly).  See the shared
    helper for the empty-key/unknown-kind rules.
    """
    if info is None:
        return True
    return review_verdicts.verdict_agrees_with_fact(rec, info)


def _reviewed_dict(rec: dict | None) -> dict | None:
    """The ``reviewed`` payload field drawn from a matched prior record:
    ``{verdict, comment, recorded_at}``, or None when there is no match."""
    if not rec:
        return None
    return {
        "verdict": rec.get("verdict"),
        "comment": rec.get("comment"),
        "recorded_at": rec.get("recorded_at"),
    }


def _index_fact_map(session: ReviewSession) -> dict[str, dict]:
    """Map every export fact_id to its index entry plus join metadata.

    The returned dict values carry ``kind`` (person/warning/relationship/
    marriage), the original index ``entry``, a primary ``person_id`` for
    grouping/join, and the corresponding display name.  Relationship and
    marriage entries also carry the secondary person id/name.
    """
    mapping: dict[str, dict] = {}
    for person in session.people:
        person_id = person["id"]
        person_name = session._person_name(person)
        for fact in (person.get("facts") or []):
            fid = fact.get("fact_id")
            if not fid:
                continue
            mapping[fid] = {
                "kind": "person",
                "entry": fact,
                "person_id": person_id,
                "person_name": person_name,
            }
        for warning in (person.get("warnings") or []):
            fid = warning.get("fact_id")
            if not fid:
                continue
            mapping[fid] = {
                "kind": "warning",
                "entry": warning,
                "person_id": person_id,
                "person_name": person_name,
            }
    for rel in session.relationships:
        fid = rel.get("fact_id")
        if not fid:
            continue
        mapping[fid] = {
            "kind": "relationship",
            "entry": rel,
            "person_id": rel["person_a"],
            "person_name": rel.get("person_a_name"),
            "person_b_id": rel["person_b"],
            "person_b_name": rel.get("person_b_name"),
        }
    for marriage in session.marriages:
        a_id = marriage["person_a"]
        b_id = marriage["person_b"]
        a_name = marriage.get("person_a_name")
        b_name = marriage.get("person_b_name")
        for fact in (marriage.get("facts") or []):
            fid = fact.get("fact_id")
            if not fid:
                continue
            mapping[fid] = {
                "kind": "marriage",
                "entry": fact,
                "person_id": a_id,
                "person_name": a_name,
                "person_b_id": b_id,
                "person_b_name": b_name,
            }
    return mapping


def _open_verdict_rows(
    session: ReviewSession,
    fact_map: dict[str, dict],
    resolved: dict[str, dict],
    latest: dict[str, dict],
    folded_export_ids: set[str],
    reviewed_by: dict[str, dict],
    drifted_keys: set[str],
) -> list[dict]:
    """One verdict-store row per index fact that is not represented by a
    folded recall row.

    A fact with no live verdict at all is an *open* row (``judged``
    false, ``verdict`` null, counted).  A fact the reviewer already
    labelled correct/incorrect also keeps its row, carrying that label in
    ``verdict`` -- otherwise the reviewer could never select the facts
    they labelled, and the Verdict summary's correct/incorrect counts
    would deep-link to nothing.  Such an adjudicated row is *not* open
    work, so it is ``counted: false`` (the tab's header count is the sum
    of ``counted``) while staying visible and clearable/re-labellable.

    A fact carrying a live ``unsure`` record is the same shape without a
    polarity (M066/S01): ``verdict`` carries ``"unsure"`` and the row is
    not open work (``counted: false``), so the Open-facts ``unsure`` chip
    selects exactly the facts the reviewer saw but could not decide, and
    the fact never appears under the summary's correct/incorrect counts.
    """
    rows: list[dict] = []
    for fid, info in fact_map.items():
        if fid in folded_export_ids:
            continue
        entry = info["entry"]
        key = _fact_stable_key(info)
        judged = fid in resolved
        state = _effective_verdict_state(fid, resolved, latest, info)
        label = _row_verdict_label(state)
        row = dict(entry)
        row.update({
            "kind": info["kind"],
            "store": "verdict",
            "fact_id": fid,
            "export_fact_id": fid,
            "recall_id": None,
            "person_id": info["person_id"],
            "person_name": info.get("person_name"),
            "stale": False,
            "counted": label is None,
            "judged": judged,
            "verdict": label,
            "reviewed": _reviewed_dict(_reviewed_for_info(reviewed_by, info)),
            "drifted": key in drifted_keys,
        })
        if info["kind"] == "relationship":
            row.setdefault("person_a", info["person_id"])
            row.setdefault("person_a_name", info.get("person_name"))
            row.setdefault("person_b", info.get("person_b_id"))
            row.setdefault("person_b_name", info.get("person_b_name"))
        elif info["kind"] == "marriage":
            row.setdefault("person_a", info["person_id"])
            row.setdefault("person_a_name", info.get("person_name"))
            row.setdefault("person_b", info.get("person_b_id"))
            row.setdefault("person_b_name", info.get("person_b_name"))
        rec = latest.get(fid)
        if rec is not None:
            row["recorded_at"] = rec.get("recorded_at")
            row["comment"] = rec.get("comment")
        else:
            row["recorded_at"] = None
            row["comment"] = None
        rows.append(row)
    return rows


def _folded_recall_rows(
    session: ReviewSession,
    recalls: dict[str, dict],
    fact_map: dict[str, dict],
    resolved: dict[str, dict],
    latest: dict[str, dict],
    reviewed_by: dict[str, dict],
    drifted_keys: set[str],
) -> tuple[set[str], set[str], list[dict]]:
    """Fold live fact-kind recalls onto export facts they name.

    Returns ``(folded_export_ids, folded_recall_ids, rows)``.  When several
    live recalls target the same ``{person_id}/{field}`` export fact, the
    newest recorded_at wins; ties break by fact_id ascending.

    The folded row classifies by the export fact's own live label: a
    correct/incorrect verdict (via the effective view) or an ``unsure``
    record (via the raw latest record, which ``resolved()`` deliberately
    excludes); an unlabelled export fact leaves ``verdict`` null.
    """
    candidates: dict[str, list[dict]] = {}
    for rec in recalls.values():
        if rec.get("fact_kind") != "recall_fact":
            continue
        person_id = rec.get("person_id")
        field = rec.get("field")
        export_fid = f"{person_id}/{field}"
        if export_fid not in fact_map:
            continue
        candidates.setdefault(export_fid, []).append(rec)

    folded_export_ids: set[str] = set()
    folded_recall_ids: set[str] = set()
    rows: list[dict] = []
    for export_fid, recs in candidates.items():
        chosen = _pick_newest_recall(recs)
        rid = chosen["fact_id"]
        folded_export_ids.add(export_fid)
        folded_recall_ids.add(rid)
        person = session.people_by_id.get(chosen["person_id"])
        person_name = session._person_name(person) if person else None
        state = _effective_verdict_state(
            export_fid, resolved, latest, fact_map[export_fid]
        )
        row = dict(chosen)
        row.update({
            "kind": "recall_fact",
            "store": "recall",
            "fact_id": rid,
            "export_fact_id": export_fid,
            "recall_id": rid,
            "person_id": chosen["person_id"],
            "person_name": person_name,
            "judged": state in review_verdicts.JUDGED_VERDICTS,
            "verdict": _row_verdict_label(state),
            "stale": False,
            "counted": True,
            "reviewed": _reviewed_dict(
                _reviewed_lookup(
                    reviewed_by,
                    # The recall's own cross-crawl identity first (a fact-kind
                    # recall persists the same stable_fact_id the export fact
                    # carries), then the legacy name+field+value key.
                    stable_fact_id=_stored_identity(chosen, "stable_fact_id"),
                    stable_key=review_verdicts.stable_fact_key(
                        person_name, chosen.get("field"), chosen.get("value")
                    ),
                )
            ),
            # A drifted record is matched to the export fact's own identity
            # (the fold's recall value may deliberately differ from it).
            "drifted": _fact_stable_key(fact_map[export_fid]) in drifted_keys,
        })
        rows.append(row)
    return folded_export_ids, folded_recall_ids, rows


def _pick_newest_recall(recs: list[dict]) -> dict:
    """Newest recorded_at wins; ties break by fact_id ascending."""
    best = recs[0]
    best_date = best.get("recorded_at") or ""
    best_id = best.get("fact_id") or ""
    for rec in recs[1:]:
        date = rec.get("recorded_at") or ""
        fid = rec.get("fact_id") or ""
        if date > best_date or (date == best_date and fid < best_id):
            best = rec
            best_date = date
            best_id = fid
    return best


def _standalone_recall_rows(
    session: ReviewSession,
    recalls: dict[str, dict],
    folded_recall_ids: set[str],
    reviewed_by: dict[str, dict],
) -> list[dict]:
    """Live recall reports that did not fold onto an export fact."""
    rows: list[dict] = []
    for rec in recalls.values():
        if rec["fact_id"] in folded_recall_ids:
            continue
        person_id = rec.get("person_id") or ""
        person = session.people_by_id.get(person_id)
        person_name = session._person_name(person) if person else None
        stale = bool(person_id and person_id not in session.people_by_id)
        # Only a fact-kind recall carries a cross-crawl identity: the
        # stable_fact_id it persisted at write time, plus the legacy
        # name+field+value key.  A person-kind recall has no field/value, so
        # its ``reviewed`` is always None (no identity is ever written for
        # it).
        stable_fact_id = ""
        key = ""
        if rec.get("fact_kind") == "recall_fact":
            stable_fact_id = _stored_identity(rec, "stable_fact_id")
            key = review_verdicts.stable_fact_key(
                person_name, rec.get("field"), rec.get("value")
            )
        row = dict(rec)
        row.update({
            "kind": rec["fact_kind"],
            "store": "recall",
            "fact_id": rec["fact_id"],
            "export_fact_id": None,
            "recall_id": rec["fact_id"],
            "person_id": person_id,
            "person_name": person_name,
            "judged": False,
            "verdict": None,
            "stale": stale,
            "counted": True,
            "reviewed": _reviewed_dict(
                _reviewed_lookup(
                    reviewed_by,
                    stable_fact_id=stable_fact_id,
                    stable_key=key,
                )
            ),
            "drifted": False,
        })
        rows.append(row)
    return rows


def _stale_verdict_rows(
    session: ReviewSession,
    resolved: dict[str, dict],
    fact_map: dict[str, dict],
    unsure: dict[str, dict],
) -> list[dict]:
    """Judged or unsure verdict records whose fact_id the current export
    no longer carries, i.e. the genuinely unmatched ones.

    The effective view is keyed by the *current* fact id, so a record that
    reattached after a renumber no longer appears here: it is applied under
    the fact its cross-crawl identity names, and only a record that
    resolves nowhere (its fact is gone, or every identity it carries is
    ambiguous) is left as a stale row.  Cleared-latest records never reach
    ``resolved()``, so they emit nothing here.

    *unsure* is the live-``unsure`` subset of ``load()``; an unsure record
    whose fact the export dropped still gets a stale row (``verdict =
    "unsure"``), so the review ledger never loses a record silently -- the
    stale chip, not the unsure chip, selects it.
    """
    rows: list[dict] = []
    for fid, rec in resolved.items():
        if fid in fact_map:
            continue
        person_id = rec.get("person_id") or ""
        person = session.people_by_id.get(person_id)
        person_name = session._person_name(person) if person else None
        rows.append({
            "kind": rec.get("fact_kind", ""),
            "store": "verdict",
            "fact_id": fid,
            "export_fact_id": None,
            "recall_id": None,
            "person_id": person_id,
            "person_name": person_name,
            "recorded_at": rec.get("recorded_at"),
            "comment": rec.get("comment"),
            "stale": True,
            "counted": False,
            "judged": False,
            "verdict": rec.get("verdict"),
            "reviewed": _reviewed_dict(rec),
            "drifted": False,
        })
    for fid, rec in unsure.items():
        person_id = rec.get("person_id") or ""
        person = session.people_by_id.get(person_id)
        person_name = session._person_name(person) if person else None
        rows.append({
            "kind": rec.get("fact_kind", ""),
            "store": "verdict",
            "fact_id": fid,
            "export_fact_id": None,
            "recall_id": None,
            "person_id": person_id,
            "person_name": person_name,
            "recorded_at": rec.get("recorded_at"),
            "comment": rec.get("comment"),
            "stale": True,
            "counted": False,
            "judged": False,
            "verdict": "unsure",
            "reviewed": _reviewed_dict(rec),
            "drifted": False,
        })
    return rows


def _order_open_facts_rows(rows: list[dict]) -> list[dict]:
    """Group rows by primary person, alphabetical by name/id; within a
    group newest recorded_at first, with null dates last.  The ordering
    is a presentation convenience; the client-side header count is a
    simple sum of ``counted`` flags."""
    from collections import defaultdict

    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows:
        pid = row.get("person_id") or ""
        name = (row.get("person_name") or "").lower()
        grouped[(name, pid)].append(row)

    ordered: list[dict] = []
    for key in sorted(grouped):
        group = grouped[key]
        dated = [r for r in group if r.get("recorded_at")]
        undated = [r for r in group if not r.get("recorded_at")]
        dated.sort(key=lambda r: (r.get("recorded_at"), r.get("fact_id")), reverse=True)
        ordered.extend(dated)
        ordered.extend(undated)
    return ordered


class ReviewRequestHandler(BaseHTTPRequestHandler):
    """JSON API over the ReviewSession attached to the server as
    ``server.session`` by :func:`build_server`: the GET routes below plus
    the verdict and recall write routes (POST/DELETE); every other verb
    answers 405 with the honest JSON body."""

    protocol_version = "HTTP/1.1"

    @property
    def session(self) -> ReviewSession:
        return self.server.session

    # -- dispatch ------------------------------------------------------

    def do_GET(self) -> None:
        try:
            self._route_get()
        except OSError:
            pass  # the browser connection died mid-response; nothing to answer
        except Exception:
            self.log_error("internal error serving %r", self.requestline[:200])
            try:
                self._send_json_error(500, "internal error while serving this request")
            except OSError:
                pass

    def _method_not_allowed(self) -> None:
        if not self._host_allowed():
            self._send_forbidden()
            return
        self._send_json_error(
            405,
            f"method {self.command!r} is not allowed on this route",
        )

    do_PUT = do_PATCH = do_OPTIONS = do_HEAD = _method_not_allowed

    def do_POST(self) -> None:
        try:
            parsed = urlsplit(self.path)
            segments = [unquote(part) for part in parsed.path.split("/")]
            if segments == ["", "api", "verdicts"]:
                self._handle_post_verdicts()
                return
            if segments == ["", "api", "recalls"]:
                self._handle_post_recalls()
                return
            if (
                len(segments) == 4
                and segments[1] == "api"
                and segments[2] == "candidates"
            ):
                self._handle_post_candidate_status(segments[3])
                return
            self._method_not_allowed()
        except OSError:
            pass
        except Exception:
            self.log_error("internal error serving %r", self.requestline[:200])
            try:
                self._send_json_error(500, "internal error while serving this request")
            except OSError:
                pass

    def do_DELETE(self) -> None:
        try:
            parsed = urlsplit(self.path)
            segments = [unquote(part) for part in parsed.path.split("/")]
            if len(segments) == 4 and segments[1] == "api" and segments[2] == "verdicts":
                self._handle_delete_verdict(segments[3])
                return
            if len(segments) == 4 and segments[1] == "api" and segments[2] == "recalls":
                self._handle_delete_recall(segments[3])
                return
            self._method_not_allowed()
        except OSError:
            pass
        except Exception:
            self.log_error("internal error serving %r", self.requestline[:200])
            try:
                self._send_json_error(500, "internal error while serving this request")
            except OSError:
                pass

    def __getattr__(self, name):
        # Any verb without an explicit do_* alias (do_TRACE, do_BREW, ...)
        # resolves here: every non-GET method is 405 with the honest JSON
        # error body, never http.server's default 501 with an HTML page.
        if name.startswith("do_"):
            return self._method_not_allowed
        raise AttributeError(name)

    def send_error(self, code, message=None, explain=None) -> None:
        """Failure paths http.server raises on its own (bad request line,
        unsupported version, ...) answer as honest JSON too, never the
        default HTML error page."""
        self._send_json(
            {"error": message or f"request failed with status {code}", "status": code},
            code,
        )

    # -- routing ------------------------------------------------------

    def _host_allowed(self) -> bool:
        host_header = (self.headers.get("Host") or "").strip().casefold()
        if not host_header:
            return False
        if ":" in host_header and not host_header.endswith("]"):
            host_name = host_header.rsplit(":", 1)[0]
        else:
            host_name = host_header
        return host_name in _ALLOWED_HOST_NAMES

    def _route_get(self) -> None:
        if not self._host_allowed():
            self._send_forbidden()
            return
        parsed = urlsplit(self.path)
        segments = [unquote(part) for part in parsed.path.split("/")]
        if segments == ["", ""]:
            self._send_bytes(_SHELL_HTML.encode("utf-8"), 200, "text/html; charset=utf-8")
            return
        if segments == ["", "api", "session"]:
            self._send_json(self.session.session_payload())
            return
        if segments == ["", "api", "people"]:
            query = parse_qs(parsed.query, keep_blank_values=True)
            q = (query.get("q") or [""])[0]
            # M066/S04: the People list stays the whole-index list by default
            # (S02's "lists every person the crawl produced" contract); an
            # explicit scope -- including ``all-facts`` -- narrows it.  The
            # payload always names the scope it counted either way.
            raw_scope = query.get("export_type")
            try:
                export_type = (
                    ALL_FACTS_SCOPE
                    if raw_scope is None
                    else parse_progress_scope_param(raw_scope[0])
                )
            except ValueError as exc:
                self._send_json_error(
                    400,
                    f"{_echo(str(exc))} -- known types: "
                    + ", ".join(_EXPORT_TYPE_ORDER),
                )
                return
            sort = (query.get("sort") or [""])[0] or None
            if sort is not None and sort not in _PEOPLE_SORTS:
                self._send_json_error(
                    400,
                    f"unknown sort {_echo(sort)!r} -- allowed: "
                    + ", ".join(_PEOPLE_SORTS),
                )
                return
            self._send_json(self.session.people_payload(q, export_type, sort))
            return
        if len(segments) == 4 and segments[1] == "api" and segments[2] == "people":
            person_id = segments[3]
            if person_id in self.session.people_by_id:
                self._send_json(self.session.person_payload(person_id))
            else:
                self._send_json_error(
                    404,
                    f"no person with id {_echo(person_id)!r} in this review session",
                )
            return
        if (
            len(segments) == 5
            and segments[1] == "api"
            and segments[2] == "people"
            and segments[3] == "stable"
        ):
            stable_id = segments[4]
            payload = self.session.stable_person_resolution(stable_id)
            if payload is None:
                self._send_json_error(
                    404,
                    f"no person with stable id {_echo(stable_id)!r} in this review session",
                )
            else:
                self._send_json(payload)
            return
        if segments == ["", "api", "documents"]:
            self._send_json(self.session.documents_payload())
            return
        if len(segments) == 4 and segments[1] == "api" and segments[2] == "documents":
            status, message, body = self.session.document_read(segments[3])
            if status == 200:
                self._send_bytes(body, 200, "application/json; charset=utf-8")
            else:
                self._send_json_error(status, message or "request failed")
            return
        if len(segments) == 4 and segments[1] == "api" and segments[2] == "graphs":
            status, message, body = self.session.graph_read(segments[3])
            if status == 200:
                self._send_bytes(body, 200, _graph_content_type(segments[3]))
            else:
                self._send_json_error(status, message or "request failed")
            return
        if segments == ["", "api", "verdicts"]:
            self._send_json(self.session.resolved_fact_verdicts())
            return
        if segments == ["", "api", "recalls"]:
            self._send_json(self.session.verdicts.recalls())
            return
        if segments == ["", "api", "open"]:
            self._send_json(self.session.open_facts_payload())
            return
        if segments == ["", "api", "verdict-summary"]:
            query = parse_qs(parsed.query, keep_blank_values=True)
            try:
                scope = parse_progress_scope_param(
                    (query.get("export_type") or [None])[0]
                )
            except ValueError as exc:
                self._send_json_error(
                    400,
                    f"{_echo(str(exc))} -- known types: "
                    + ", ".join(PROGRESS_SCOPE_NAMES),
                )
                return
            self._send_json(
                self.session.verdict_summary_payload(scope)
            )
            return
        if segments == ["", "api", "progress"]:
            # M066/S04: the one closeout call -- an unnamed scope is the
            # default closure scope (D203), and the payload names it.
            query = parse_qs(parsed.query, keep_blank_values=True)
            try:
                scope = parse_progress_scope_param(
                    (query.get("export_type") or [None])[0]
                )
            except ValueError as exc:
                self._send_json_error(
                    400,
                    f"{_echo(str(exc))} -- known types: "
                    + ", ".join(PROGRESS_SCOPE_NAMES),
                )
                return
            self._send_json(self.session.progress_payload(scope))
            return
        if segments == ["", "api", "relationships"]:
            self._send_json(self.session.relationships_payload())
            return
        if segments == ["", "api", "candidates"]:
            try:
                payload = self.session.candidates_payload()
            except OSError:
                # do_GET treats a bare OSError as a dead browser connection;
                # an unreadable candidate store is not that -- answer the
                # honest 500 and name the path, never the row content.
                self.log_error(
                    "candidate store unreadable at %s", self.session.candidates_path
                )
                self._send_json_error(
                    500, "the candidate store could not be read"
                )
                return
            self._send_json(payload)
            return
        if segments == ["", "api", "timeline"]:
            self._send_json(self.session.timeline_payload())
            return
        self._send_json_error(
            404,
            f"no such route {_echo(parsed.path, 200)!r} -- served routes: GET / (the "
            "explorer shell), /api/session, /api/people, /api/people/<id>, "
            "/api/people/stable/<id>, "
            "/api/documents, /api/documents/<name>, /api/graphs/<name>, /api/verdicts, "
            "/api/recalls, /api/open, /api/verdict-summary, /api/progress, "
            "/api/relationships, "
            "/api/candidates (GET) and /api/candidates/<id> (POST), "
            "/api/timeline",
        )

    # -- responses ------------------------------------------------------

    def _send_forbidden(self) -> None:
        self._send_json_error(
            403,
            "forbidden: Host header is not 127.0.0.1 or localhost -- this explorer "
            "serves the loopback only (DNS-rebinding guard)",
        )

    # -- write-path guards (POST/DELETE only) --------------------------

    def _same_origin_allowed(self) -> bool:
        """Return False when Origin or Referer is present but its host is
        not 127.0.0.1/localhost.  Absent headers are allowed (a plain
        fetch from the shell may omit Origin on same-origin requests)."""
        for header_name in ("Origin", "Referer"):
            value = (self.headers.get(header_name) or "").strip()
            if not value:
                continue
            netloc = urlsplit(value).netloc
            if not netloc:
                return False
            host_name = (
                netloc.rsplit(":", 1)[0]
                if ":" in netloc and not netloc.endswith("]")
                else netloc
            )
            if host_name.casefold() not in _ALLOWED_HOST_NAMES:
                return False
        return True

    def _check_write_guards(self) -> bool:
        """Run host + same-origin guards; send the error and return False
        if either fails."""
        if not self._host_allowed():
            self._send_forbidden()
            return False
        if not self._same_origin_allowed():
            self._send_json_error(
                403,
                "forbidden: Origin/Referer host is not 127.0.0.1 or localhost "
                "(same-origin guard -- a cross-origin page cannot write verdicts)",
            )
            return False
        return True

    def _read_json_body(self) -> tuple[bool, dict | None]:
        """Read + parse the POST body; on any error send the response and
        return (False, None).  On success return (True, parsed_dict)."""
        ct = (self.headers.get("Content-Type") or "").strip().casefold()
        if not (ct == "application/json" or ct.startswith("application/json;")):
            self._send_json_error(415, "Content-Type must be application/json")
            return False, None
        length_str = (self.headers.get("Content-Length") or "").strip()
        if not length_str:
            self._send_json_error(400, "Content-Length is required for write requests")
            return False, None
        try:
            length = int(length_str)
        except ValueError:
            self._send_json_error(400, "Content-Length is not a valid integer")
            return False, None
        if length < 0 or length > _BODY_CAP:
            self._send_json_error(
                413,
                f"request body too large ({length} bytes; cap is {_BODY_CAP})",
            )
            return False, None
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            self._send_json_error(400, f"request body is not valid JSON ({_echo(str(exc))})")
            return False, None
        if not isinstance(body, dict):
            self._send_json_error(400, "request body must be a JSON object")
            return False, None
        return True, body

    def _handle_post_candidate_status(self, candidate_id: str) -> None:
        """POST /api/candidates/<id>: append one accept/reject decision.

        The body is ``{"status": "accepted"|"rejected"}`` (the full
        candidate vocabulary is accepted, so a reviewer can also reset to
        ``pending``, exactly like the store's own ``set_status``).  Guards
        run in the same order as every other write route: host, same
        origin, JSON body, then the vocabulary and the candidate id -- so
        a refused decision never touches the store.  A write failure is an
        honest 500 naming the store path only, never the row content.
        """
        if not self._check_write_guards():
            return
        ok, body = self._read_json_body()
        if not ok:
            return
        status = body.get("status", "")
        if not isinstance(status, str) or status not in _CANDIDATE_STATUSES:
            self._send_json_error(
                400,
                f"status is required and must be one of "
                f"{', '.join(sorted(_CANDIDATE_STATUSES))} "
                f"(got {_echo(status if isinstance(status, str) else type(status).__name__)!r})",
            )
            return
        try:
            record = self.session.set_candidate_status(candidate_id, status)
        except ValueError as exc:
            self._send_json_error(400, str(exc))
            return
        except OSError:
            self.log_error(
                "candidate store write failed for %s", self.session.candidates_path
            )
            self._send_json_error(
                500,
                "the candidate store could not be written -- the decision was "
                "not recorded",
            )
            return
        self._send_json(record)

    def _handle_post_verdicts(self) -> None:
        if not self._check_write_guards():
            return
        ok, body = self._read_json_body()
        if not ok:
            return
        fact_id = body.get("fact_id", "")
        if not fact_id or not isinstance(fact_id, str):
            self._send_json_error(400, "fact_id is required and must be a non-empty string")
            return
        if fact_id not in self.session.valid_fact_ids:
            self._send_json_error(
                400,
                f"unknown fact_id {_echo(fact_id)!r} -- not a fact in this review session",
            )
            return
        verdict = body.get("verdict", "")
        comment = body.get("comment", "")
        person_id = body.get("person_id", "")
        fact_kind = body.get("fact_kind", "")
        if not isinstance(comment, str):
            comment = ""
        if not isinstance(person_id, str):
            person_id = ""
        if not isinstance(fact_kind, str):
            fact_kind = ""
        # The cross-cycle stable key is computed from the index entry at
        # write time (R082): a future cycle cannot reconstruct this cycle's
        # name/field/value from its shifted ids, so it is persisted now.
        # The stable_fact_id (M048/S04, D151) is the stronger content
        # identity the index exports beside the fact; it names the fact
        # unambiguously where the name+field+value key cannot.
        info = self.session.fact_map().get(fact_id, {})
        try:
            record = self.session.verdicts.record(
                fact_id=fact_id, verdict=verdict, comment=comment,
                person_id=person_id, fact_kind=fact_kind,
                stable_key=_fact_stable_key(info),
                stable_fact_id=review_verdicts.stable_fact_id_for_fact(info),
            )
        except ValueError as exc:
            self._send_json_error(400, str(exc))
            return
        self._send_json(record)

    def _handle_delete_verdict(self, fact_id: str) -> None:
        if not self._check_write_guards():
            return
        # A stale verdict (the export no longer carries its fact_id) is
        # clearable too: the sidecar still holds the record, and retiring an
        # orphaned label is the only way to get it out of the review ledger.
        # The id must be either a current fact or the id of a live stored
        # record -- anything else stays an honest 400.
        sources = self.session.verdict_source_records(fact_id) if fact_id else {}
        if (
            not fact_id
            or (
                fact_id not in self.session.valid_fact_ids
                and not sources
            )
        ):
            self._send_json_error(
                400,
                f"unknown fact_id {_echo(fact_id)!r} -- not a fact in this review "
                "session and not a recorded verdict",
            )
            return
        # Clear every stored record that applies to this fact.  After a
        # re-crawl's renumber a verdict is reattached from the older crawl's
        # id, so a tombstone on the current id alone would leave the label
        # in force -- the reviewer's clear must win over the stale id.
        cleared: list[str] = []
        for source_id, rec in sources.items():
            self.session.verdicts.clear(
                fact_id=source_id,
                person_id=rec.get("person_id", ""),
                fact_kind=rec.get("fact_kind", ""),
            )
            cleared.append(source_id)
        if fact_id not in cleared:
            existing = self.session.verdicts.load().get(fact_id, {})
            self.session.verdicts.clear(
                fact_id=fact_id,
                person_id=existing.get("person_id", ""),
                fact_kind=existing.get("fact_kind", ""),
            )
        self._send_json({"fact_id": fact_id, "verdict": None})

    # -- recall reports (S04) ------------------------------------------

    def _handle_post_recalls(self) -> None:
        """POST /api/recalls: file a missing-person or missing-fact recall
        report.  The same guards-first battery as POST /api/verdicts
        (host, same-origin, content-type, body cap, JSON shape), then
        per-guard schema validation -- each guard answers its own honest
        400 before any state is touched -- and finally the append through
        ``VerdictStore.record_recall_*`` (the sole write path; this module
        still never opens the store itself)."""
        if not self._check_write_guards():
            return
        ok, body = self._read_json_body()
        if not ok:
            return
        recall_kind = body.get("recall_kind", "")
        if recall_kind not in _RECALL_KINDS:
            self._send_json_error(
                400,
                f"recall_kind must be one of {sorted(_RECALL_KINDS)}, "
                f"got {_echo(str(recall_kind))!r}",
            )
            return
        comment = body.get("comment", "")
        if not isinstance(comment, str):
            comment = ""
        try:
            if recall_kind == "person":
                record = self._recall_person_from_body(body, comment)
            else:
                record = self._recall_fact_from_body(body, comment)
        except ValueError as exc:
            self._send_json_error(400, str(exc))
            return
        self._send_json(record)

    def _recall_person_from_body(self, body: dict, comment: str) -> dict:
        """Validate a person-kind recall body and append it via the store.

        Raises ValueError with an honest message for every schema
        violation; the unknown-anchor guard runs here because only this
        module knows the session's people.  Falsy relation/anchor values
        count as absent (the store's both-or-neither truthiness)."""
        given = body.get("given", "")
        surname = body.get("surname", "")
        if not isinstance(given, str) or not isinstance(surname, str):
            raise ValueError("given and surname must be strings")
        if not given and not surname:
            raise ValueError(
                "a missing-person recall needs at least one non-empty name part "
                "(given or surname)"
            )
        relation = body.get("relation") or None
        anchor = body.get("anchor_person_id") or None
        if (relation is not None and not isinstance(relation, str)) or (
            anchor is not None and not isinstance(anchor, str)
        ):
            raise ValueError("relation and anchor_person_id must be strings")
        if bool(relation) != bool(anchor):
            raise ValueError(
                "relation and anchor_person_id are both-or-neither: file the relation "
                "together with the person it is relative to, or neither for an "
                f"unanchored report (got relation={relation!r}, "
                f"anchor_person_id={anchor!r})"
            )
        if relation is not None and relation not in _RECALL_RELATIONS:
            raise ValueError(
                f"Invalid relation {relation!r}; allowed: {sorted(_RECALL_RELATIONS)}"
            )
        if anchor is not None and anchor not in self.session.people_by_id:
            raise ValueError(
                f"unknown anchor_person_id {_echo(anchor)!r} -- not a person in this "
                "review session"
            )
        return self.session.verdicts.record_recall_person(
            given=given,
            surname=surname,
            relation=relation,
            anchor_person_id=anchor,
            comment=comment,
        )

    def _recall_fact_from_body(self, body: dict, comment: str) -> dict:
        """Validate a fact-kind recall body and append it via the store.

        The unknown-person guard runs here (the session's people), the
        vital-field vocabulary against this module's restated constant
        (pinned against the store's), then the store's own validation as
        the last line of defense."""
        person_id = body.get("person_id", "")
        field = body.get("field", "")
        value = body.get("value", "")
        if not isinstance(person_id, str) or not person_id:
            raise ValueError("person_id is required and must be a non-empty string")
        if person_id not in self.session.people_by_id:
            raise ValueError(
                f"unknown person_id {_echo(person_id)!r} -- not a person in this "
                "review session"
            )
        if not isinstance(field, str) or field not in _RECALL_FACT_FIELDS:
            raise ValueError(
                f"Invalid recall field {_echo(str(field))!r}; "
                f"allowed: {list(_RECALL_FACT_FIELDS)}"
            )
        if not isinstance(value, str) or not value:
            raise ValueError("value must be a non-empty string")
        # The cross-cycle stable key uses the person's display name (the
        # only name/field/value identity a recall record carries), so a
        # later cycle can fold and match this recall under shifted ids.
        person = self.session.people_by_id[person_id]
        stable_key = review_verdicts.stable_fact_key(
            self.session._person_name(person), field, value
        )
        # A missing fact is by definition absent from the export, so its
        # cross-crawl id is derived from the person's stable id and the
        # field alone -- the same shape a person fact uses (M048/S04).
        stable_id = person.get("stable_id") or ""
        stable_fact_id = f"{stable_id}/{field}" if stable_id else ""
        return self.session.verdicts.record_recall_fact(
            person_id=person_id,
            field=field,
            value=value,
            comment=comment,
            stable_key=stable_key,
            stable_fact_id=stable_fact_id,
        )

    def _handle_delete_recall(self, recall_id: str) -> None:
        """DELETE /api/recalls/<id>: tombstone one live recall report via
        the store's clear path, with person_id/fact_kind taken from the
        existing record (the _handle_delete_verdict pattern).  The id must
        be a live recall -- unknown or already-tombstoned ids answer 400."""
        if not self._check_write_guards():
            return
        live = self.session.verdicts.recalls()
        if not recall_id or recall_id not in live:
            self._send_json_error(
                400,
                f"unknown recall id {_echo(recall_id)!r} -- not a live recall report "
                "in this review session",
            )
            return
        existing = live.get(recall_id, {})
        self.session.verdicts.clear(
            fact_id=recall_id,
            person_id=existing.get("person_id", ""),
            fact_kind=existing.get("fact_kind", ""),
        )
        self._send_json({"fact_id": recall_id, "verdict": None})

    def _send_json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(body, status, "application/json; charset=utf-8")

    def _send_json_error(self, status: int, message: str) -> None:
        self._send_json({"error": message, "status": status}, status)

    def _send_bytes(self, body: bytes, status: int, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if status != 200:
            self.send_header("Connection", "close")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(body)


def build_server(index_path: Path | str, port: int) -> ThreadingHTTPServer:
    """Build the explorer's server for one review export.

    The session is loaded and validated BEFORE the bind, so a missing,
    corrupt or future-schema index fails loudly without ever opening a
    port. The bind address is ``("127.0.0.1", port)`` unconditionally --
    there is deliberately no host parameter in this signature; a taken
    port raises a loud OSError naming the port.

    The returned ThreadingHTTPServer has not started serving yet; the
    caller runs ``serve_forever`` (the CLI) or drives it in a thread
    (tests). The session rides on the server instance, so the handler
    class itself stays free of global state.
    """
    session = ReviewSession.load(Path(index_path))
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), ReviewRequestHandler)
    except OSError as exc:
        raise OSError(
            f"cannot bind the review explorer to 127.0.0.1:{port} -- the port is "
            f"taken or unavailable ({exc})"
        ) from exc
    server.session = session
    return server


# -- operator entry point (T03) -----------------------------------------


def register(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``review-serve`` parser to the CLI, the exact cache_cli
    pattern (set_defaults(command=...), dispatched in cli.main before any
    crawl-argument validation). The arguments are deliberately minimal:
    the export path and a port. No host argument exists -- loopback-only
    is structural, not a default (see :func:`build_server`)."""
    parser = subparsers.add_parser(
        "review-serve",
        help="Serve the review explorer for an existing review export",
        description="Serve a read-only, offline explorer for an existing review export "
                    "(a <base>_review.json index plus its documents store, written by a "
                    "run with 'review' among --formats). Binds 127.0.0.1 only -- there is "
                    "no host override -- never issues a request and never modifies the "
                    "export (verdict and recall writes ride the gitignored sidecar only)",
    )
    parser.set_defaults(command="review-serve")
    parser.add_argument(
        "index", type=Path,
        help="Path to a <base>_review.json review index (its documents store is resolved "
             "as the sibling directory the index names)",
    )
    parser.add_argument(
        "--port", type=int, default=8765,
        help="Port to serve on, at 127.0.0.1 only (default 8765)",
    )


def serve(args: argparse.Namespace) -> int:
    """Run ``review-serve``: load the export, bind, serve until Ctrl-C.

    Deliberately thin over :func:`build_server`, which loads and validates
    the session BEFORE the bind: a missing, corrupt or future-schema index
    fails here with exit 2 naming the file -- never a half-serving server
    -- and a taken port fails loudly naming the port. Ctrl-C is a clean
    exit 0. Like the cache commands, this path never needs
    --given/--surname/--contact, never creates odessa_results, and never
    touches the network or the crawl; the startup lines are metadata only
    (counts and the bound URL -- no names, no document text, INV-05).
    """
    try:
        server = build_server(args.index, args.port)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    port = server.server_address[1]
    counts = server.session.session_payload()["counts"]
    documents = counts["documents"]
    verdict_count = len(server.session.verdicts.resolved())
    candidate_counts = server.session.candidates_payload()["counts"]
    print(f"serving review explorer at http://127.0.0.1:{port} (Ctrl-C to stop)")
    print(
        f"  {counts['people']} people, {counts['relationships']} relationships, "
        f"{counts['marriages']} marriages; documents: {documents['document']} stored, "
        f"{documents['snippet']} snippet, {documents['absent']} cited without text, "
        f"{documents['truncated']} truncated; {verdict_count} verdicts loaded; "
        f"{candidate_counts['total']} candidates "
        f"({candidate_counts['pending']} pending, {candidate_counts['accepted']} "
        f"accepted, {candidate_counts['rejected']} rejected)"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


#: The embedded single-file explorer shell (T02): one HTML page with
#: inline CSS and vanilla JS, served at ``GET /`` as the only static
#: route. Self-contained like the export itself -- zero external
#: references of any kind (no CDN, no fonts, no images, no URL literals:
#: the review session renders with the network cable unplugged), no
#: framework, and every dynamic value reaches the page through
#: ``textContent``/``createElement`` -- markup is never built from data
#: (the stored document text is real site data, not trusted markup; XSS
#: is the one injection surface this page has, and it stays closed).
_SHELL_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Odessa review explorer</title>
<style>
* { box-sizing: border-box; }
html { height: 100%; }
body { margin: 0; font-family: system-ui, sans-serif; background: #f4f1ea; color: #22261f; height: 100%; display: flex; flex-direction: column; overflow: hidden; }
header { flex: 0 0 auto; background: #2f3b2f; color: #f4f1ea; padding: 0.6rem 1rem; }
header h1 { margin: 0 0 0.2rem; font-size: 1.05rem; }
#session-line { margin: 0; font-size: 0.85rem; opacity: 0.9; }
/* App frame: the workbench fills the window at any size -- the layout
   row gets exactly the space under the header, each pane is its own
   scroll region, and the stored-text view opens beside the facts, not
   below them. Window resizes reflow the whole frame. */
#layout { display: flex; flex: 1 1 auto; min-height: 0; gap: 1rem; padding: 1rem; }
#people-pane { flex: 0 0 300px; max-width: 100%; background: #fff; border: 1px solid #d8d2c4; border-radius: 6px; padding: 0.6rem; display: flex; flex-direction: column; overflow: hidden; }
#detail-pane { flex: 1 1 auto; min-width: 320px; display: flex; gap: 1rem; align-items: stretch; min-height: 0; }
#person-view { background: #fff; border: 1px solid #d8d2c4; border-radius: 6px; padding: 0.8rem; flex: 1 1 auto; min-width: 0; overflow-y: auto; }
label[for=search] { font-size: 0.8rem; color: #6b6353; }
#search { width: 100%; margin-top: 0.2rem; padding: 0.4rem; font-size: 0.95rem; border: 1px solid #b9b29f; border-radius: 4px; }
label[for=export-type-filter] { font-size: 0.8rem; color: #6b6353; margin-top: 0.5rem; }
#export-type-filter { width: 100%; margin-top: 0.2rem; padding: 0.35rem; font-size: 0.9rem; border: 1px solid #b9b29f; border-radius: 4px; background: #fff; }
label[for=people-sort] { font-size: 0.8rem; color: #6b6353; margin-top: 0.5rem; }
#people-sort { width: 100%; margin-top: 0.2rem; padding: 0.35rem; font-size: 0.9rem; border: 1px solid #b9b29f; border-radius: 4px; background: #fff; }
#people-progress { margin: 0.45rem 0 0; }
#people-count { margin: 0.4rem 0 0.2rem; }
#people-list { list-style: none; margin: 0; padding: 0; flex: 1 1 auto; overflow-y: auto; }
#people-list li a { display: block; width: 100%; text-align: left; background: none; border: none; padding: 0.3rem 0.4rem; font: inherit; cursor: pointer; border-radius: 4px; color: inherit; text-decoration: none; }
#people-list li a:hover { background: #ece6d8; }
#people-list li.selected a { background: #2f3b2f; color: #f4f1ea; }
/* Linked-GEDCOM badge (S03): marks everyone the linked GEDCOM export Siedkamp
   contain. Its own colors keep it legible on the normal background and on
   the selected button's dark one (-- the selected rule flips to a light
   surface so the badge never vanishes when the person is open). */
.badge-linked { display: inline-block; font-size: 0.72rem; font-weight: bold; padding: 0 0.3rem; margin-right: 0.3rem; border-radius: 3px; background: #e7eede; color: #1a4a1a; border: 1px solid #9fae91; }
#people-list li.selected a .badge-linked { background: #f4f1ea; color: #245024; border-color: #f4f1ea; }
/* Review-progress badge (M066/S02): the person's judged/total counts, and
   a done mark for the people with no open or unsure fact left.  It stays
   legible on the selected row's dark surface like the linked badge. */
.badge-progress { display: inline-block; font-size: 0.72rem; color: #5a5140; padding: 0 0.25rem; margin-right: 0.3rem; border-radius: 3px; border: 1px solid #cfc7b4; background: #f6f3ea; }
.badge-done { display: inline-block; font-size: 0.72rem; font-weight: bold; padding: 0 0.3rem; margin-right: 0.3rem; border-radius: 3px; background: #e7eede; color: #1a4a1a; border: 1px solid #9fae91; }
#people-list li.selected a .badge-progress { background: #f4f1ea; color: #3f382a; border-color: #f4f1ea; }
#people-list li.selected a .badge-done { background: #f4f1ea; color: #245024; border-color: #f4f1ea; }
.hint { color: #77705f; font-style: italic; font-size: 0.85rem; }
.missing { color: #8a3b2e; font-size: 0.85rem; }
.fact-id { font-family: ui-monospace, monospace; font-size: 0.75rem; color: #6b6353; }
table { border-collapse: collapse; width: 100%; margin: 0.3rem 0 0.9rem; background: #fff; }
th, td { border: 1px solid #d8d2c4; padding: 0.3rem 0.5rem; text-align: left; vertical-align: top; font-size: 0.87rem; }
th { background: #ece6d8; }
td code { font-family: ui-monospace, monospace; font-size: 0.82rem; }
button.doc-btn { font: inherit; font-size: 0.82rem; cursor: pointer; background: #e7eede; border: 1px solid #9fae91; border-radius: 4px; padding: 0.1rem 0.45rem; }
button.doc-btn:hover { background: #d5e0c6; }
a.person-link { font: inherit; font-size: 0.87rem; cursor: pointer; background: none; border: none; padding: 0; color: #2c4a2c; text-decoration: underline; }
/* M056 S02 (R109): the person page's stable-id link and the collision
   disambiguation list.  A stable id is a lookup key (D150), rendered in
   the same monospace face as other ids so it never reads as a name. */
a.stable-link { font-family: ui-monospace, monospace; font-size: 0.8rem; color: #2c4a2c; text-decoration: underline; }
.stable-people { margin: 0.3rem 0; padding-left: 1.2rem; }
.note { color: #7a6a3a; font-size: 0.82rem; font-style: italic; }
h2 { margin: 0.1rem 0 0.2rem; }
h3 { margin: 0.9rem 0 0.35rem; font-size: 0.95rem; }
.doc-view { background: #fff; border: 1px solid #d8d2c4; border-radius: 6px; padding: 0.8rem; flex: 0 0 clamp(320px, 38vw, 720px); min-width: 320px; overflow-y: auto; }
#document-view[hidden] { display: none; }
.doc-view pre { white-space: pre-wrap; word-break: break-word; background: #f8f6ef; border: 1px solid #e2dccd; border-radius: 4px; padding: 0.6rem; font-size: 0.83rem; margin: 0.5rem 0; }
.doc-view mark { background: #ffd75e; }
button.close-btn { float: right; background: none; border: 1px solid #b9b29f; border-radius: 4px; font: inherit; font-size: 0.8rem; cursor: pointer; }
.verdict-cell { min-width: 160px; }
.verdict-badge { display: inline-block; font-size: 0.78rem; font-weight: bold; padding: 0.1rem 0.3rem; border-radius: 3px; margin-right: 0.3rem; }
.verdict-correct { background: #d4f4dd; color: #1a6630; }
/* M065 S04 (R112): the winner marker on the additive statement view --
   the one stated value the derived fact kept, in the same green as the
   correct-verdict badge.  Strictly data-driven: only a truthy
   stmt.winner renders it. */
.winner-badge { display: inline-block; font-size: 0.72rem; font-weight: bold; padding: 0 0.3rem; border-radius: 3px; background: #d4f4dd; color: #1a6630; border: 1px solid #9fae91; }
/* M062 S02: a person whose documents state DIFFERENT emigration
   destinations is flagged at the section heading -- the reviewer must see
   that the derived value resolved a conflict, not that the documents
   agreed.  Rendered strictly when the served statement values disagree. */
.disagree-badge { display: inline-block; font-size: 0.72rem; font-weight: bold; padding: 0 0.35rem; border-radius: 3px; background: #f4e8d4; color: #7a3d1e; border: 1px solid #c9a06a; margin-left: 0.5rem; }
.verdict-incorrect { background: #f4d4d4; color: #6b1a1a; }
.verdict-comment-text { font-size: 0.78rem; color: #4a3f2f; font-style: italic; display: block; margin-bottom: 0.2rem; }
.verdict-input { font-size: 0.78rem; border: 1px solid #b9b29f; border-radius: 3px; padding: 0.15rem 0.3rem; width: 100px; }
.verdict-btn { font: inherit; font-size: 0.75rem; cursor: pointer; border: 1px solid #b9b29f; border-radius: 3px; padding: 0.1rem 0.35rem; margin-left: 2px; }
.v-correct { background: #e8f4e8; border-color: #7fb07f; }
.v-correct:hover { background: #d0e8d0; }
.v-incorrect { background: #f4e8e8; border-color: #b07f7f; }
.v-incorrect:hover { background: #e8d0d0; }
.verdict-unsure { background: #f4efd4; color: #6b5a1a; }
.v-unsure { background: #f7f2dd; border-color: #b0a070; }
.v-unsure:hover { background: #efe6c8; }
.v-clear { background: #f0f0f0; }
.v-clear:hover { background: #e0e0e0; }
.verdict-err { color: #8a3b2e; font-size: 0.75rem; display: block; margin-top: 0.1rem; }
.recall-form { margin: 0.2rem 0 0.5rem; }
.recall-title { margin: 0.4rem 0 0.15rem; font-weight: bold; font-size: 0.87rem; }
.recall-line { margin: 0.15rem 0; }
.recall-label { display: inline-block; min-width: 160px; font-size: 0.8rem; color: #6b6353; vertical-align: top; }
.recall-input { font-size: 0.82rem; border: 1px solid #b9b29f; border-radius: 3px; padding: 0.15rem 0.3rem; width: 240px; }
.recall-row { margin: 0.3rem 0; font-size: 0.87rem; }
.recall-text { margin-right: 0.4rem; }
.recall-list { margin: 0.2rem 0; }
.family-graph { max-width: 100%; height: auto; display: block; border: 1px solid #c8c0af; margin: 0.4rem 0; }
/* Open facts tab (M013 S02): workbench pane, person-grouped rows. */
#tab-bar { flex: 0 0 auto; padding: 0.4rem 1rem 0; background: #f4f1ea; border-bottom: 1px solid #d8d2c4; }
.tab-btn { display: inline-block; font: inherit; font-size: 0.9rem; padding: 0.35rem 0.8rem; border: 1px solid #b9b29f; border-bottom: none; border-radius: 4px 4px 0 0; background: #e8e4da; color: inherit; text-decoration: none; cursor: pointer; margin-right: 0.3rem; }
.tab-btn:hover { background: #f0ece0; }
.tab-btn.active { background: #fff; font-weight: bold; }
#open-facts-pane { display: none; flex-direction: column; flex: 1 1 auto; min-height: 0; padding: 1rem; overflow-y: auto; }
#open-facts-pane.active { display: flex; }
#layout.hidden { display: none; }
.open-header { margin-bottom: 0.6rem; }
.open-note { background: #fff3cd; border: 1px solid #e6c88e; border-radius: 4px; padding: 0.5rem; margin-bottom: 0.6rem; color: #5a4a20; }
.open-group { margin: 0.8rem 0 0.4rem; font-weight: bold; color: #4a4a3a; }
.open-row { background: #fff; border: 1px solid #d8d2c4; border-radius: 4px; padding: 0.5rem; margin-bottom: 0.4rem; }
.open-row-header { display: block; margin-bottom: 0.3rem; }
.open-row-header > * { display: inline-block; margin-right: 0.5rem; vertical-align: baseline; }
.open-kind { font-size: 0.78rem; text-transform: uppercase; color: #6b6353; }
.open-fact-id { font-family: ui-monospace, monospace; font-size: 0.72rem; color: #6b6353; }
.badge { display: inline-block; font-size: 0.72rem; font-weight: bold; padding: 0 0.3rem; border-radius: 3px; margin-left: 0.3rem; }
.badge-stale { background: #f4e8d4; color: #7a5c2e; }
.badge-judged { background: #e7eede; color: #1a4a1a; }
.badge-reviewed { background: #e8e8ef; color: #4a4a6a; }
.open-actions { display: block; margin-top: 0.3rem; }
.open-actions > * { display: inline-block; margin-right: 0.4rem; vertical-align: middle; }
.open-comment { font: inherit; font-size: 0.78rem; border: 1px solid #b9b29f; border-radius: 3px; padding: 0.15rem 0.3rem; width: 160px; }
.open-hint { color: #77705f; font-style: italic; }
/* Open facts tab filter (M016 S01): name box + state chips. */
.open-filter-row { margin-bottom: 0.5rem; }
#open-search { font: inherit; font-size: 0.85rem; border: 1px solid #b9b29f; border-radius: 3px; padding: 0.2rem 0.4rem; width: 280px; }
.open-chip-row { margin-bottom: 0.6rem; }
.open-chip { font: inherit; font-size: 0.78rem; padding: 0.15rem 0.6rem; border: 1px solid #b9b29f; border-radius: 999px; background: #e8e4da; cursor: pointer; margin-right: 0.3rem; }
.open-chip:hover { background: #f0ece0; }
.open-chip.active { background: #ddd7c6; font-weight: bold; }
/* Documents tab (M017 S01): corpus list, per-document stats, raw-text
   + cited-by jump.  The pane is a third top-level tab zone like the
   open-facts pane; each row expands in place to the stored text and the
   reverse cited-by list, so the raw-text view lives inside this pane
   rather than the person-page document-view beside the facts. */
#documents-pane { display: none; flex-direction: column; flex: 1 1 auto; min-height: 0; padding: 1rem; overflow-y: auto; }
#documents-pane.active { display: flex; }
.doc-row { background: #fff; border: 1px solid #d8d2c4; border-radius: 4px; padding: 0.5rem; margin-bottom: 0.4rem; }
.doc-url { font-family: ui-monospace, monospace; font-size: 0.78rem; color: #2c4a2c; word-break: break-all; }
.doc-meta { font-size: 0.78rem; color: #6b6353; margin: 0.1rem 0 0.3rem; }
.doc-detail { border-top: 1px solid #e2dccd; margin-top: 0.4rem; padding-top: 0.4rem; }
.doc-detail pre { white-space: pre-wrap; word-break: break-word; background: #f8f6ef; border: 1px solid #e2dccd; border-radius: 4px; padding: 0.6rem; font-size: 0.83rem; margin: 0.5rem 0; }
.doc-cited-by { margin: 0.2rem 0; padding-left: 1.2rem; }
.doc-cited-by li { margin: 0.15rem 0; font-size: 0.87rem; }
/* Relationships tab (M018 S01 T02): a flat corpus of every relationship
   edge and recorded marriage couple, grouped kind-then-pair-name, with a
   kind selector (all four on by default) and inline per-fact verdicts. */
#relationships-pane { display: none; flex-direction: column; flex: 1 1 auto; min-height: 0; padding: 1rem; overflow-y: auto; }
#relationships-pane.active { display: flex; }
.relationship-chip { font: inherit; font-size: 0.78rem; padding: 0.15rem 0.6rem; border: 1px solid #b9b29f; border-radius: 999px; background: #e8e4da; cursor: pointer; margin-right: 0.3rem; }
.relationship-chip:hover { background: #f0ece0; }
.relationship-chip.active { background: #ddd7c6; font-weight: bold; }
.relationship-group { margin: 0.8rem 0 0.4rem; font-weight: bold; color: #4a4a3a; }
.relationship-row { background: #fff; border: 1px solid #d8d2c4; border-radius: 4px; padding: 0.5rem; margin-bottom: 0.4rem; }
.relationship-row-header { display: block; margin-bottom: 0.3rem; }
.relationship-pair { font-weight: bold; }
.relationship-kind { font-size: 0.78rem; text-transform: uppercase; color: #6b6353; margin-left: 0.4rem; }
.relationship-people { margin: 0.15rem 0; font-size: 0.87rem; }
.relationship-evidence { font-size: 0.82rem; color: #4a3f2f; margin: 0.15rem 0; }
.relationship-field { border-top: 1px solid #e2dccd; margin-top: 0.3rem; padding-top: 0.3rem; }
.relationship-field-line { font-size: 0.87rem; margin: 0.1rem 0; }
.relationship-verdict { margin-top: 0.2rem; }
/* Candidates tab (M055/S05): the review queue for the relationship
   candidates the non-Bessarabian parsers emit.  Grouped format then
   kind; each row shows the role, both endpoints, the verbatim evidence
   and a link to the stored document, with accept/reject controls that
   append a decision line to the candidate sidecar. */
#candidates-pane { display: none; flex-direction: column; flex: 1 1 auto; min-height: 0; padding: 1rem; overflow-y: auto; }
#candidates-pane.active { display: flex; }
.candidate-format { margin: 0.9rem 0 0.4rem; font-weight: bold; color: #4a4a3a; }
.candidate-kind { margin: 0.5rem 0 0.3rem; font-size: 0.8rem; text-transform: uppercase; color: #6b6353; }
.candidate-row { background: #fff; border: 1px solid #d8d2c4; border-radius: 4px; padding: 0.5rem; margin-bottom: 0.4rem; }
.candidate-row-header { display: block; margin-bottom: 0.3rem; }
.candidate-role { font-weight: bold; }
.candidate-status { font-size: 0.78rem; margin-left: 0.5rem; color: #6b6353; }
.candidate-status-pending { color: #7a5a1f; }
.candidate-status-accepted { color: #2c5a2c; }
.candidate-status-rejected { color: #7a2c2c; }
.candidate-endpoints { margin: 0.15rem 0; font-size: 0.87rem; }
.candidate-evidence { white-space: pre-wrap; word-break: break-word; background: #f8f6ef; border: 1px solid #e2dccd; border-radius: 4px; padding: 0.4rem 0.5rem; font-size: 0.8rem; margin: 0.3rem 0; }
.candidate-document { font-size: 0.82rem; margin: 0.15rem 0; }
.candidate-actions { margin-top: 0.25rem; }
.candidate-decision { font: inherit; font-size: 0.8rem; padding: 0.15rem 0.6rem; border: 1px solid #b9b29f; border-radius: 4px; background: #e8e4da; cursor: pointer; margin-right: 0.3rem; }
.candidate-decision:hover { background: #f0ece0; }
.candidate-decision.active { font-weight: bold; }
.candidate-decision-accepted.active { background: #d9e8d3; }
.candidate-decision-rejected.active { background: #f0d7d3; }
.candidate-err { color: #7a2c2c; font-size: 0.8rem; margin-left: 0.4rem; }
/* Verdict summary tab (M019 S01): per-kind review-progress rollup.
   Each number is a link that drills into the Open facts tab filtered to
   that kind + state; the kind chips are the open-facts pane's kind
   filter (client-side over the cached payload, like M016's state chips). */
#summary-pane { display: none; flex-direction: column; flex: 1 1 auto; min-height: 0; padding: 1rem; overflow-y: auto; }
#summary-pane.active { display: flex; }
.summary-table { max-width: 760px; }
.summary-link { font: inherit; font-size: 0.87rem; cursor: pointer; background: none; border: none; padding: 0; color: #2c4a2c; text-decoration: underline; }
.summary-link:hover { color: #1a4a1a; }
/* Discovery timeline graph (M020 S01 T02): a sixth top-level tab that
   draws the whole corpus in the search's discovery order on a
   scrollable/zoomable canvas.  Nodes are people positioned left-to-right
   in discovery order; edges join related people; each node carries a
   depth badge and an aggregate of its facts' verdicts. */
#discovery-pane { display: none; flex-direction: column; flex: 1 1 auto; min-height: 0; padding: 1rem; }
#discovery-pane.active { display: flex; }
.discovery-toolbar { display: flex; align-items: center; gap: 0.5rem; margin-bottom: 0.5rem; }
.discovery-zoom { font: inherit; font-size: 0.85rem; padding: 0.15rem 0.6rem; border: 1px solid #b9b29f; border-radius: 4px; background: #e8e4da; cursor: pointer; }
.discovery-zoom:hover { background: #f0ece0; }
#discovery-canvas { flex: 1 1 auto; min-height: 0; overflow: auto; border: 1px solid #d8d2c4; border-radius: 4px; background: #faf8f2; position: relative; }
#discovery-stage { position: relative; transform-origin: 0 0; }
.discovery-edges { position: absolute; top: 0; left: 0; pointer-events: none; }
.timeline-node { position: absolute; width: 180px; background: #fff; border: 1px solid #d8d2c4; border-radius: 4px; padding: 0.4rem; box-sizing: border-box; }
.timeline-node-header { display: flex; align-items: center; gap: 0.3rem; margin-bottom: 0.3rem; }
.timeline-node-name { font-weight: bold; color: #2c4a2c; text-decoration: underline; cursor: pointer; }
.timeline-chevron { color: #6b5d45; cursor: pointer; }
.timeline-depth { font-size: 0.75rem; color: #4a3f2f; background: #e8e4da; border-radius: 999px; padding: 0.05rem 0.4rem; white-space: nowrap; }
.timeline-aggregate { font-size: 0.75rem; color: #4a3f2f; margin-top: 0.2rem; }
.timeline-facts { border-top: 1px solid #e2dccd; margin-top: 0.3rem; padding-top: 0.3rem; }
.timeline-fact { font-size: 0.82rem; margin: 0.2rem 0; }
.timeline-fact-line { font-size: 0.82rem; }
.timeline-verdict { margin-top: 0.15rem; }
.timeline-family { border-top: 1px solid #e2dccd; margin-top: 0.3rem; padding-top: 0.3rem; }
.timeline-family-bucket { margin: 0.25rem 0; }
.timeline-family-label { font-size: 0.75rem; font-weight: bold; color: #4a3f2f; text-transform: uppercase; letter-spacing: 0.02em; }
.timeline-family-row { font-size: 0.82rem; margin: 0.15rem 0; padding-left: 0.4rem; }
.timeline-family-empty { font-size: 0.78rem; color: #6b5d45; }
.timeline-marriage-fact { margin: 0.15rem 0 0.15rem 0.6rem; }
.timeline-marriage-fact-line { font-size: 0.78rem; color: #4a3f2f; }
</style>
</head>
<body>
<header>
<h1>Odessa review explorer</h1>
<p id="session-line" class="hint">loading the review session…</p>
</header>
<div id="route-note" class="note" hidden></div>
<div id="tab-bar">
<a href="?tab=people" id="tab-people" class="tab-btn active">People</a>
<a href="?tab=open" id="tab-open" class="tab-btn">Facts</a>
<a href="?tab=documents" id="tab-documents" class="tab-btn">Documents</a>
<a href="?tab=relationships" id="tab-relationships" class="tab-btn">Relationships</a>
<a href="?tab=candidates" id="tab-candidates" class="tab-btn">Candidates</a>
<a href="?tab=summary" id="tab-summary" class="tab-btn">Verdict summary</a>
<a href="?tab=discovery" id="tab-discovery" class="tab-btn">Discovery</a>
</div>
<div id="layout">
<nav id="people-pane">
<label for="search">filter people by name</label>
<input id="search" type="search" placeholder="every token must appear, any order" autocomplete="off">
<label for="export-type-filter">filter by export type</label>
<select id="export-type-filter">
<option value="">All</option>
<option value="full">full</option>
<option value="linked">linked</option>
<option value="blood-relatives">blood-relatives</option>
<option value="blood-spouse-parents">blood-spouse-parents</option>
<option value="blood-spouse-parents-closure">blood-spouse-parents-closure</option>
<option value="kinship">kinship</option>
</select>
<label for="people-sort">sort people</label>
<select id="people-sort">
<option value="id">by person id</option>
<option value="least-reviewed">least reviewed first</option>
</select>
<p id="people-progress" class="hint"></p>
<p id="people-count" class="hint"></p>
<ul id="people-list"><li class="hint">loading…</li></ul>
</nav>
<main id="detail-pane">
<section id="person-view"><p class="hint">choose a person on the left; every derived fact appears next to the exact response text it was derived from.</p></section>
<section id="document-view" class="doc-view" hidden></section>
</main>
</div>
<div id="open-facts-pane">
<div class="open-header"><strong id="open-count">0 facts</strong><span class="hint"> — unadjudicated verdict rows and live recall reports</span><span id="open-shown"></span></div>
<div class="open-filter-row">
<label for="open-search">filter by person name</label>
<input id="open-search" type="search" placeholder="case-insensitive part of the person name or id" autocomplete="off">
<label for="open-export-type-filter">filter by export type</label>
<select id="open-export-type-filter">
<option value="">All</option>
<option value="full">full</option>
<option value="linked">linked</option>
<option value="blood-relatives">blood-relatives</option>
<option value="blood-spouse-parents">blood-spouse-parents</option>
<option value="blood-spouse-parents-closure">blood-spouse-parents-closure</option>
<option value="kinship">kinship</option>
</select>
</div>
<div id="open-kind-chips" class="open-chip-row"></div>
<div id="open-chips" class="open-chip-row"></div>
<div id="open-notes"></div>
<div id="open-rows"></div>
<p id="open-empty" class="open-hint" hidden>no facts</p>
</div>
<div id="documents-pane">
<div class="open-header"><strong id="documents-count">0 documents</strong><span class="hint"> — every stored document with its size and citation counts; click a row to open the raw text and who cites it</span></div>
<div id="documents-list"></div>
</div>
<div id="relationships-pane">
<div class="open-header"><strong id="relationships-count">0 relationships</strong><span class="hint"> — every relationship edge and recorded marriage couple, grouped by kind then pair; filter by kind below</span><span id="relationships-shown"></span></div>
<div id="relationship-chips" class="open-chip-row"></div>
<div id="relationships-list"></div>
</div>
<div id="candidates-pane">
<div class="open-header"><strong id="candidates-count">0 candidates</strong><span class="hint"> — relationship candidates from the non-Bessarabian formats, grouped by format then kind; each row shows its role, both endpoints, the verbatim evidence and a link to the stored document, with accept/reject controls that append a decision to the candidate store</span><span id="candidates-shown"></span></div>
<div id="candidates-list"></div>
<p id="candidates-empty" class="open-hint" hidden>no candidates</p>
</div>
<div id="summary-pane">
<div class="open-header"><strong>verdict summary</strong><span class="hint"> — review progress per fact kind; correct and incorrect counts list the judged facts behind them below the table, while unsure, recall, still open and cleared numbers open the matching rows in the Facts tab</span></div>
<div class="open-filter-row">
<label for="summary-export-type-filter">filter by export type</label>
<select id="summary-export-type-filter">
<option value="">All</option>
<option value="full">full</option>
<option value="linked">linked</option>
<option value="blood-relatives">blood-relatives</option>
<option value="blood-spouse-parents">blood-spouse-parents</option>
<option value="blood-spouse-parents-closure">blood-spouse-parents-closure</option>
<option value="kinship">kinship</option>
</select>
</div>
<p id="summary-signal" class="hint"></p>
<div id="summary-list"></div>
<div id="summary-drilldown"></div>
</div>
<div id="discovery-pane">
<div class="open-header"><strong>discovery timeline</strong><span class="hint"> — the whole corpus in the search's discovery order; edges join related people, each node carries its depth and its facts' verdicts, and clicking a node expands its facts inline</span><span id="discovery-shown"></span></div>
<div class="discovery-toolbar">
<button type="button" id="discovery-zoom-in" class="discovery-zoom">zoom in</button>
<button type="button" id="discovery-zoom-out" class="discovery-zoom">zoom out</button>
<span id="discovery-zoom-label" class="hint"></span>
</div>
<div id="discovery-canvas"><div id="discovery-stage"></div></div>
</div>
<script>
"use strict";
/* Rendering rule: every dynamic value reaches the page through
   textContent or createTextNode -- markup is never built from data. The
   stored document text is real site data, not trusted markup, and this
   is the one injection surface this page has; it stays closed. */

var people = [];
/* The compact people list indexed by id, rebuilt whenever /api/people
   resolves.  The Facts tab's export-type filter reads export_types from
   here (the same per-person membership the People tab filters on). */
var peopleById = {};
/* M066/S02: the last /api/people payload's scope, sort and totals.  The
   People pane shows people-done and the scope it was counted in, so the
   number is never read without its denominator and its scope. */
var peopleProgress = { scope: null, sort: "id", totals: null };
var selectedId = null;
var currentTabName = "people";
var searchTimer = null;
var verdicts = {};
var recalls = {};
/* A single optional hook run after every successful verdict write (POST
   or DELETE).  The Discovery timeline registers its aggregate re-deriver
   here so a node's correct/incorrect/open counts refresh in place when a
   fact is adjudicated inline -- the aggregate stays derived from the
   verdicts map, never stored. */
var onVerdictChange = null;

function el(tag, cls, text) {
  var node = document.createElement(tag);
  if (cls) { node.className = cls; }
  if (text !== undefined && text !== null) { node.textContent = String(text); }
  return node;
}

function actionButton(label, handler, cls) {
  var b = el("button", cls, label);
  b.type = "button";
  b.addEventListener("click", handler);
  return b;
}

function getJSON(path) {
  return fetch(path).then(function (resp) {
    return resp.json().then(function (payload) {
      return { status: resp.status, payload: payload };
    });
  });
}

/* Verdict controls: mark correct/incorrect with a free-text comment, or
   clear. Every element is built with el()/createElement -- no markup is
   ever built from user data. The verdicts map is the single source of
   truth; fillVerdictCell re-renders the cell in place after each write. */

function verdictCell(factId, personId, factKind) {
  var cell = el("td", "verdict-cell");
  if (!factId) {
    cell.appendChild(el("span", "note", "no fact_id"));
    return cell;
  }
  fillVerdictCell(cell, factId, personId, factKind);
  return cell;
}

function fillVerdictCell(cell, factId, personId, factKind) {
  cell.textContent = "";
  var current = verdicts[factId] || null;
  if (current) {
    cell.appendChild(el("span", "verdict-badge verdict-" + current.verdict, current.verdict));
    if (current.comment) {
      cell.appendChild(el("span", "verdict-comment-text", current.comment));
    }
  }
  var commentInput = document.createElement("input");
  commentInput.type = "text";
  commentInput.className = "verdict-input";
  commentInput.placeholder = "comment";
  commentInput.value = (current && current.comment) ? current.comment : "";
  cell.appendChild(commentInput);
  cell.appendChild(document.createTextNode(" "));
  cell.appendChild(actionButton("correct", function () {
    submitVerdict(cell, factId, "correct", commentInput.value, personId, factKind);
  }, "verdict-btn v-correct"));
  cell.appendChild(document.createTextNode(" "));
  cell.appendChild(actionButton("incorrect", function () {
    submitVerdict(cell, factId, "incorrect", commentInput.value, personId, factKind);
  }, "verdict-btn v-incorrect"));
  if (current) {
    cell.appendChild(document.createTextNode(" "));
    cell.appendChild(actionButton("clear", function () {
      clearVerdictAction(cell, factId, personId, factKind);
    }, "verdict-btn v-clear"));
  }
  cell.appendChild(el("span", "verdict-err", ""));
}

function submitVerdict(cell, factId, verdict, comment, personId, factKind) {
  var body = JSON.stringify({
    fact_id: factId, verdict: verdict, comment: comment,
    person_id: personId, fact_kind: factKind
  });
  fetch("/api/verdicts", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: body
  }).then(function (resp) {
    return resp.json().then(function (payload) { return { status: resp.status, payload: payload }; });
  }).then(function (result) {
    if (result.status === 200) {
      verdicts[factId] = result.payload;
      fillVerdictCell(cell, factId, personId, factKind);
      if (onVerdictChange) { onVerdictChange(); }
    } else {
      var errSpan = cell.querySelector(".verdict-err");
      if (errSpan) {
        errSpan.textContent = (result.payload && result.payload.error)
          ? result.payload.error : "write failed (status " + result.status + ")";
      }
    }
  }).catch(function () {
    var errSpan = cell.querySelector(".verdict-err");
    if (errSpan) { errSpan.textContent = "write failed: network error"; }
  });
}

function clearVerdictAction(cell, factId, personId, factKind) {
  fetch("/api/verdicts/" + encodeURIComponent(factId), { method: "DELETE" })
  .then(function (resp) {
    return resp.json().then(function (payload) { return { status: resp.status, payload: payload }; });
  }).then(function (result) {
    if (result.status === 200) {
      delete verdicts[factId];
      fillVerdictCell(cell, factId, personId, factKind);
      if (onVerdictChange) { onVerdictChange(); }
    } else {
      var errSpan = cell.querySelector(".verdict-err");
      if (errSpan) {
        errSpan.textContent = (result.payload && result.payload.error)
          ? result.payload.error : "clear failed (status " + result.status + ")";
      }
    }
  }).catch(function () {
    var errSpan = cell.querySelector(".verdict-err");
    if (errSpan) { errSpan.textContent = "clear failed: network error"; }
  });
}

/* Recall reports (S04): a missing person or a missing vital fact the
   reviewer knows this export lacks.  Filing rides POST /api/recalls; the
   list below shows this person's reports (person-kind reports anchored
   here plus fact-kind reports naming this person) and clears them
   through DELETE /api/recalls/<id> -- recall ids carry a slash
   ("missing/<hex>"), so they are encodeURIComponent-ed in the path
   exactly like verdict fact_ids.  Every value reaches the page through
   el()/textContent: the given/surname and comment are reviewer input and
   must never become markup. */
var RECALL_FIELDS = ["birth_year", "birth_place", "death_year", "death_place", "sex"];

function recallLabel(rec) {
  if (rec.recall_kind === "person") {
    var name = [rec.given, rec.surname].filter(function (part) { return part; }).join(" ");
    var rel = rec.relation ? (" — " + rec.relation + " of this person") : "";
    return "missing person: " + name + rel;
  }
  return "missing fact: " + rec.field + " = " + rec.value;
}

/* This person's recall reports: person-kind reports anchored here (the
   store carries the anchor id in person_id) plus fact-kind reports naming
   this person.  Unanchored person-kind reports (person_id "") belong to
   no person page by design. */
function recallListFor(personId) {
  return Object.keys(recalls).map(function (id) { return recalls[id]; })
    .filter(function (rec) {
      return rec && rec.person_id === personId
        && (rec.recall_kind === "person" || rec.recall_kind === "fact");
    });
}

function fillRecallList(listEl, personId, errSpan) {
  listEl.textContent = "";
  var entries = recallListFor(personId);
  if (!entries.length) {
    listEl.appendChild(el("p", "hint", "no recall reports for this person"));
    return;
  }
  entries.forEach(function (rec) {
    var row = el("div", "recall-row");
    row.appendChild(el("span", "recall-text", recallLabel(rec)));
    row.appendChild(actionButton("clear", function () {
      deleteRecall(rec.fact_id, errSpan, personId, listEl);
    }, "verdict-btn v-clear"));
    if (rec.comment) { row.appendChild(el("div", "verdict-comment-text", rec.comment)); }
    row.appendChild(el("div", "fact-id", rec.fact_id || ""));
    listEl.appendChild(row);
  });
}

function postRecall(body, errSpan, onFiled) {
  fetch("/api/recalls", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  }).then(function (resp) {
    return resp.json().then(function (payload) { return { status: resp.status, payload: payload }; });
  }).then(function (result) {
    if (result.status === 200) {
      recalls[result.payload.fact_id] = result.payload;
      errSpan.textContent = "";
      onFiled(result.payload);
    } else {
      errSpan.textContent = (result.payload && result.payload.error)
        ? result.payload.error : "report failed (status " + result.status + ")";
    }
  }).catch(function () {
    errSpan.textContent = "report failed: network error";
  });
}

function deleteRecall(id, errSpan, personId, listEl) {
  fetch("/api/recalls/" + encodeURIComponent(id), { method: "DELETE" })
  .then(function (resp) {
    return resp.json().then(function (payload) { return { status: resp.status, payload: payload }; });
  }).then(function (result) {
    if (result.status === 200) {
      delete recalls[id];
      errSpan.textContent = "";
      fillRecallList(listEl, personId, errSpan);
    } else {
      errSpan.textContent = (result.payload && result.payload.error)
        ? result.payload.error : "clear failed (status " + result.status + ")";
    }
  }).catch(function () {
    errSpan.textContent = "clear failed: network error";
  });
}

function recallFormRow(labelText, input) {
  var line = el("div", "recall-line");
  var label = el("label", "recall-label", labelText);
  if (input.id) { label.htmlFor = input.id; }
  line.appendChild(label);
  line.appendChild(input);
  return line;
}

function recallPersonForm(personId, errSpan, listEl) {
  var form = el("div", "recall-form");
  form.appendChild(el("p", "recall-title", "report a missing person"));
  var given = document.createElement("input");
  given.type = "text"; given.id = "recall-person-given";
  given.className = "recall-input"; given.placeholder = "given name";
  var surname = document.createElement("input");
  surname.type = "text"; surname.id = "recall-person-surname";
  surname.className = "recall-input"; surname.placeholder = "surname";
  var relation = document.createElement("select");
  relation.id = "recall-person-relation";
  relation.className = "recall-input";
  var unanchored = el("option", null, "not related to this person");
  unanchored.value = "";
  relation.appendChild(unanchored);
  ["sibling", "spouse", "parent", "child"].forEach(function (rel) {
    var opt = el("option", null, rel + " of this person");
    opt.value = rel;
    relation.appendChild(opt);
  });
  var comment = document.createElement("input");
  comment.type = "text"; comment.id = "recall-person-comment";
  comment.className = "recall-input"; comment.placeholder = "comment";
  form.appendChild(recallFormRow("given", given));
  form.appendChild(recallFormRow("surname", surname));
  form.appendChild(recallFormRow("relation to this person", relation));
  form.appendChild(recallFormRow("comment", comment));
  form.appendChild(actionButton("report missing person", function () {
    var body = {
      recall_kind: "person",
      given: given.value, surname: surname.value, comment: comment.value
    };
    if (relation.value) {
      body.relation = relation.value;
      body.anchor_person_id = personId;
    }
    postRecall(body, errSpan, function () {
      given.value = ""; surname.value = ""; relation.value = ""; comment.value = "";
      fillRecallList(listEl, personId, errSpan);
    });
  }, "verdict-btn v-correct"));
  return form;
}

function recallFactForm(personId, errSpan, listEl) {
  var form = el("div", "recall-form");
  form.appendChild(el("p", "recall-title", "report a missing fact"));
  var field = document.createElement("select");
  field.id = "recall-fact-field";
  field.className = "recall-input";
  RECALL_FIELDS.forEach(function (name) {
    var opt = el("option", null, name);
    opt.value = name;
    field.appendChild(opt);
  });
  var value = document.createElement("input");
  value.type = "text"; value.id = "recall-fact-value";
  value.className = "recall-input";
  value.placeholder = "value the export should carry";
  var comment = document.createElement("input");
  comment.type = "text"; comment.id = "recall-fact-comment";
  comment.className = "recall-input"; comment.placeholder = "comment";
  form.appendChild(recallFormRow("field", field));
  form.appendChild(recallFormRow("value", value));
  form.appendChild(recallFormRow("comment", comment));
  form.appendChild(actionButton("report missing fact", function () {
    postRecall({
      recall_kind: "fact", person_id: personId,
      field: field.value, value: value.value, comment: comment.value
    }, errSpan, function () {
      value.value = ""; comment.value = "";
      fillRecallList(listEl, personId, errSpan);
    });
  }, "verdict-btn v-correct"));
  return form;
}

function recallSection(personId) {
  var box = el("div", "family");
  box.id = "recall-area";
  box.appendChild(el("h3", null,
    "recall reports -- name a person or a vital fact you know is missing from these results"));
  var errSpan = el("span", "verdict-err recall-err", "");
  var listEl = el("div", "recall-list");
  fillRecallList(listEl, personId, errSpan);
  box.appendChild(recallPersonForm(personId, errSpan, listEl));
  box.appendChild(recallFactForm(personId, errSpan, listEl));
  box.appendChild(el("p", "recall-label", "filed reports for this person"));
  box.appendChild(listEl);
  box.appendChild(errSpan);
  return box;
}

/* A person opened before /api/recalls answered gets its recall section
   rebuilt in place once the recall map arrives. */
function refreshRecallSection() {
  if (selectedId === null) { return; }
  var existing = document.getElementById("recall-area");
  if (existing) { existing.replaceWith(recallSection(selectedId)); }
}

function tokens(query) {
  return query.split(/\s+/)
    .filter(function (t) { return t.length > 0; })
    .map(function (t) { return t.toLowerCase(); });
}

/* M066/S02: the People tab's one list request.  The order is the server's
   (it has the progress numbers), so the least-reviewed total order is
   pinned in one place and every caller sees the same sequence.  The name
   and export-type filters stay client-side over the returned list (no
   request per keystroke). */
function peopleQuery() {
  var params = [];
  var sort = document.getElementById("people-sort").value;
  if (sort && sort !== "id") {
    params.push("sort=" + encodeURIComponent(sort));
  }
  return params.length ? "?" + params.join("&") : "";
}

function loadPeople(onDone) {
  getJSON("/api/people" + peopleQuery()).then(function (result) {
    if (result.status === 200) {
      var payload = result.payload || {};
      people = payload.people || [];
      peopleProgress = {
        scope: payload.scope || null,
        sort: payload.sort || "id",
        totals: payload.totals || null
      };
      peopleById = {};
      people.forEach(function (p) { peopleById[p.id] = p; });
      renderPeople();
    } else {
      var list = document.getElementById("people-list");
      list.textContent = "";
      list.appendChild(el("li", "missing",
        (result.payload && result.payload.error) ||
        "the people list could not be fetched"));
    }
    if (onDone) { onDone(); }
  }).catch(function () {
    var list = document.getElementById("people-list");
    list.textContent = "";
    list.appendChild(el("li", "missing",
      "the people list could not be fetched"));
    if (onDone) { onDone(); }
  });
}

/* The search filter carries the same rule as the server's ?q=: every
   whitespace-separated token must appear, casefold-contained and
   order-insensitively. The client applies it to the display names the
   people list carries; the server's ?q= stays available for variant
   spellings beyond the display name. */
function renderPeople() {
  var wanted = tokens(document.getElementById("search").value);
  /* The export-type filter (S06): an unset/All value shows everyone;
     otherwise a person qualifies only when their stamped export_types
     array contains the selected type.  A pre-S06 index entry carries
     no export_types at all -- null/missing reads as "no types", so it
     is excluded under a specific type and never crashes the filter.  The
     filter stays client-side over the loaded list (no fetch), so the
     progress badges stay the unscoped view the payload names. */
  var wantedType = document.getElementById("export-type-filter").value;
  var list = document.getElementById("people-list");
  var count = document.getElementById("people-count");
  var progress = document.getElementById("people-progress");
  list.textContent = "";
  var shown = people.filter(function (p) {
    var hay = (p.name || "").toLowerCase();
    if (!wanted.every(function (t) { return hay.indexOf(t) !== -1; })) {
      return false;
    }
    if (wantedType) {
      return (p.export_types || []).indexOf(wantedType) !== -1;
    }
    return true;
  });
  if (people.length === 0) {
    list.appendChild(el("li", "hint",
      peopleProgress.scope && peopleProgress.scope !== "all-facts"
        ? "no person in this export scope"
        : "no people in this review session"));
  } else if (shown.length === 0) {
    list.appendChild(el("li", "hint", "no person matches this filter"));
  }
  shown.forEach(function (p) {
    var li = document.createElement("li");
    if (p.id === selectedId) { li.className = "selected"; }
    var link = personLink(p.id, "", null);
    /* The linked-GEDCOM badge (S03): strictly true -- a pre-S03 index
       serves null/missing and a stamped-out person serves false, and
       none of those renders a badge, so the bar shows only the people
       the linked GEDCOM export really contains. */
    if (p.linked_gedcom === true) {
      var badge = el("span", "badge-linked", "ged");
      badge.title = "in linked GEDCOM export";
      badge.setAttribute("aria-label", "in linked GEDCOM export");
      link.appendChild(badge);
    }
    /* M066/S02: the person's judged/total progress and, when every fact
       touching them is judged, a done mark -- so the least-reviewed sort
       has a visible reason and a finished person is recognisable. */
    if (typeof p.total === "number" && typeof p.reviewed === "number") {
      var pbadge = el("span", "badge-progress",
        p.reviewed + "/" + p.total);
      pbadge.title = p.reviewed + " of " + p.total +
        " facts touching this person are judged" +
        (p.open ? ", " + p.open + " open" : "") +
        (p.unsure ? ", " + p.unsure + " unsure" : "");
      link.appendChild(pbadge);
      if (p.done) {
        var doneBadge = el("span", "badge-done", "done");
        doneBadge.title = "every fact touching this person is judged";
        link.appendChild(doneBadge);
      }
    }
    link.appendChild(document.createTextNode(p.name || p.id));
    li.appendChild(link);
    list.appendChild(li);
  });
  var totals = peopleProgress.totals;
  if (totals && typeof totals.people_done === "number") {
    /* M066/S04: the payload always names its scope; ``all-facts`` is the
       unscoped view and reads as plain English here. */
    var scopeLabel = peopleProgress.scope && peopleProgress.scope !== "all-facts"
      ? "scope: " + peopleProgress.scope
      : "scope: all facts";
    progress.textContent = totals.people_done + " of " +
      totals.people_total + " people done — " + scopeLabel;
  } else {
    progress.textContent = "";
  }
  count.textContent = shown.length + " of " + people.length + " people shown";
}

/* Debounced search input: one render per pause in typing, and no request
   at all -- the filter runs over the list already in memory. */
var searchBox = document.getElementById("search");
searchBox.addEventListener("input", function () {
  if (searchTimer !== null) { window.clearTimeout(searchTimer); }
  searchTimer = window.setTimeout(function () {
    searchTimer = null;
    renderPeople();
  }, 150);
});

/* Export-type filter: one re-render per change, over the list already in
   memory -- no request (the index carries export_types per person, and
   the progress badges stay labelled with the payload's own unscoped
   scope). */
var exportTypeFilter = document.getElementById("export-type-filter");
exportTypeFilter.addEventListener("change", function () {
  renderPeople();
});

/* M066/S02: the least-reviewed sort.  A change re-fetches, because the
   total order is the server's (it has the progress numbers) and pinning
   it there keeps the order deterministic for every caller. */
var peopleSortSelect = document.getElementById("people-sort");
peopleSortSelect.addEventListener("change", function () {
  loadPeople(null);
});

function clearPerson() {
  selectedId = null;
  renderPeople();
  closeDocumentView();
  var view = document.getElementById("person-view");
  view.textContent = "";
  view.appendChild(el("p", "hint",
    "choose a person on the left; every derived fact appears next to the exact response text it was derived from."));
}

function showPerson(id) {
  selectedId = id;
  renderPeople();
  closeDocumentView();  // a document view belongs to the fact it was opened from
  getJSON("/api/people/" + encodeURIComponent(id)).then(function (result) {
    if (result.status !== 200) {
      renderPersonError(id, result.payload);
      return;
    }
    renderPerson(result.payload);
  }).catch(function () {
    renderPersonError(id, null);
  });
}

function renderPersonError(id, payload) {
  var view = document.getElementById("person-view");
  view.textContent = "";
  view.appendChild(el("h2", null, id));
  view.appendChild(el("p", "missing",
    payload && payload.error ? payload.error : "the person could not be fetched"));
}

/* M056 S02 (R109): the stable-person entry point.  selectedId is set to the
   sid:<hex> handle synchronously so serializeState() writes
   ?person=sid:<hex> before the fetch resolves.  A unique digest then
   rewrites the URL to the canonical ?person=P<n> (replaceState): a stable
   URL is a lookup key, the P<n> handle is what the in-run list addresses
   (D150).  A digest shared by more than one person renders the
   disambiguation list and keeps the stable URL -- never an auto-pick.
   An unknown digest still lands on the honest 404 (renderPersonError)
   with the stable URL holding the requested id. */
function showStablePerson(stableId) {
  selectedId = STABLE_PERSON_PREFIX + stableId;
  renderPeople();       // no list entry highlights: a stable id is not a list handle
  closeDocumentView();
  getJSON("/api/people/stable/" + encodeURIComponent(stableId)).then(function (result) {
    if (result.status !== 200) {
      renderPersonError(stableId, result.payload);
      return;
    }
    var payload = result.payload;
    if (payload && payload.ambiguous) {
      renderStableDisambiguation(payload);
      return;
    }
    selectedId = payload.id;
    renderPeople();
    renderPerson(payload);
    history.replaceState(null, "", serializeState());
  }).catch(function () {
    renderPersonError(stableId, null);
  });
}

/* A stable id carried by two or more people -- INV-02's residual duplicate:
   identical name and identical stated data derive one digest -- lists the
   distinct in-run P<n> handles instead of picking one.  The list is the
   disambiguation surface; every entry is a personLink, so a reviewer's
   choice is an explicit navigation, never an inference. */
function renderStableDisambiguation(payload) {
  var view = document.getElementById("person-view");
  view.textContent = "";
  view.appendChild(el("h2", null, "stable id " + payload.stable_id));
  view.appendChild(el("p", "hint",
    "this stable id belongs to " + payload.people.length +
    " people in this review session; choose one below."));
  var list = el("ul", "stable-people");
  payload.people.forEach(function (p) {
    var li = document.createElement("li");
    li.appendChild(personLink(p.id, p.name + " (" + p.id + ")", null));
    list.appendChild(li);
  });
  view.appendChild(list);
}

/* M022 S03 (R079): the routed person entry point.  openPerson switches to
   the People tab (person detail lives there) and opens the person through
   the pure showPerson, then writes the serialized snapshot to history so a
   person selection is a real navigation step back/forward restores.  A bad
   id still lands on the honest 404 (renderPersonError) with the URL holding
   the requested id -- no thrown error. */
function openPerson(id) {
  switchTab("people");
  showPerson(id);
  history.pushState(null, "", serializeState());
}

/* A person entry point as a plain <a href="?tab=people&person=<id>">
   anchor: a left-click is a SPA pushState (preventDefault + openPerson),
   while a middle-click/new-tab performs a native load of the minimal URL
   the boot restores through ?person= (and ?tab=people). */
function personLink(id, label, cls) {
  var a = el("a", cls, label);
  a.setAttribute("href", "?tab=people&person=" + encodeURIComponent(id));
  a.addEventListener("click", function (ev) {
    ev.preventDefault();
    openPerson(id);
  });
  return a;
}

/* M056 S02 (R109): the stable-person counterpart to openPerson/personLink.
   The href carries the sid:-prefixed stable id in the existing person param,
   so a middle-click/new-tab is a native load of the same shell and the boot
   restores it through applyState's stable dispatch. */
function openStablePerson(stableId) {
  switchTab("people");
  showStablePerson(stableId);
  history.pushState(null, "", serializeState());
}

function stablePersonLink(stableId, label, cls) {
  var a = el("a", cls, label);
  a.setAttribute("href", "?tab=people&person=" +
    encodeURIComponent(STABLE_PERSON_PREFIX + stableId));
  a.addEventListener("click", function (ev) {
    ev.preventDefault();
    openStablePerson(stableId);
  });
  return a;
}

function evidenceCell(evidenceText, evidenceNote) {
  var cell = el("td");
  if (typeof evidenceText === "string" && evidenceText.length > 0) {
    cell.appendChild(el("code", null, evidenceText));
  } else if (typeof evidenceText === "string") {
    cell.appendChild(el("span", "note", "(empty evidence text)"));  // the export keeps "" as a visible gap
  } else {
    cell.appendChild(el("span", "note", "no evidence text"));
  }
  if (evidenceNote) {
    // Parser-added provenance annotation (e.g. a surname-inference
    // marker): display-only context, deliberately NOT part of the
    // matched snippet.
    cell.appendChild(el("div", "note", evidenceNote));
  }
  return cell;
}

/* The honest provenance cell shared by person facts, marriage facts and
   family edges: a stored-text button when the export holds the file, a
   kind=absent note when a url was cited but held no text, and a plain
   no-provenance note when nothing was cited at all. */
function provenanceCell(docName, docUrl, evidenceText) {
  var cell = el("td");
  if (docName) {
    var open = actionButton("stored text", function () {
      showDocument(docName, evidenceText);
    }, "doc-btn");
    if (docUrl) { open.title = docUrl; }
    cell.appendChild(open);
  } else if (docUrl) {
    cell.appendChild(el("span", "missing", "no stored text (cited url is kind=absent)"));
  } else {
    cell.appendChild(el("span", "note", "no provenance"));
  }
  return cell;
}

function factsTable(facts, personId, factKind) {
  var table = document.createElement("table");
  var head = document.createElement("tr");
  ["field", "value", "evidence text", "document", "verdict"].forEach(function (label) {
    head.appendChild(el("th", null, label));
  });
  table.appendChild(head);
  facts.forEach(function (fact) {
    var row = document.createElement("tr");
    var fieldCell = el("td", null, fact.field);
    if (fact.fact_id) { fieldCell.appendChild(el("div", "fact-id", fact.fact_id)); }
    row.appendChild(fieldCell);
    row.appendChild(el("td", null, fact.value));
    row.appendChild(evidenceCell(fact.evidence_text, fact.evidence_note));
    row.appendChild(provenanceCell(fact.document, fact.document_url, fact.evidence_text));
    row.appendChild(verdictCell(fact.fact_id || null, personId || "", factKind || "person"));
    table.appendChild(row);
  });
  return table;
}

/* M065 S04 (R112): one statement's evidence rows, rendered through the
   shared evidenceCell shape (a <code> matched snippet plus its parser
   note).  The first row goes inline; any further rows become .note
   lines, so a claim matched in two documents still shows every snippet.
   Text only -- every node is built with el()/textContent. */
function statementEvidence(evidenceList) {
  var rows = (evidenceList || []).filter(function (ev) {
    return !!ev && (typeof ev.evidence_text === "string" || !!ev.note);
  });
  var cell = el("td");
  if (!rows.length) {
    // The export keeps an empty list for a source-less claim: honest absence.
    cell.appendChild(el("span", "note", "no evidence text"));
    return cell;
  }
  var first = evidenceCell(rows[0].evidence_text, rows[0].note);
  while (first.firstChild) { cell.appendChild(first.firstChild); }
  rows.slice(1).forEach(function (ev) {
    var text = (typeof ev.evidence_text === "string" && ev.evidence_text.length > 0)
      ? ev.evidence_text
      : "(empty evidence text)";
    cell.appendChild(el("div", "note", ev.note ? text + " — " + ev.note : text));
  });
  return cell;
}

/* M065 S04 (R112): the additive per-person statement table.  Every stated
   value a document claimed for a vital field, with its own document and
   evidence, beside the derived `facts` winners table.  The winner cell
   carries the badge strictly when the export marks stmt.winner true. */
function statementsTable(statements) {
  var table = document.createElement("table");
  var head = document.createElement("tr");
  ["field", "value", "evidence text", "document", "winner"].forEach(function (label) {
    head.appendChild(el("th", null, label));
  });
  table.appendChild(head);
  statements.forEach(function (stmt) {
    var row = document.createElement("tr");
    var fieldCell = el("td", null, stmt.field);
    if (stmt.statement_id) { fieldCell.appendChild(el("div", "fact-id", stmt.statement_id)); }
    row.appendChild(fieldCell);
    row.appendChild(el("td", null, stmt.value));
    var evidenceList = stmt.evidence || [];
    row.appendChild(statementEvidence(evidenceList));
    var firstEvidenceText = evidenceList.length ? evidenceList[0].evidence_text : null;
    row.appendChild(provenanceCell(stmt.document, stmt.document_url, firstEvidenceText));
    var winnerCell = el("td");
    if (stmt.winner) {
      var badge = el("span", "winner-badge", "winner");
      badge.title = "the value the derived fact kept";
      winnerCell.appendChild(badge);
    }
    row.appendChild(winnerCell);
    table.appendChild(row);
  });
  return table;
}

/* The additive section itself: every person entry carries `statements`
   (S02), so a person whose documents disagree shows both stated values
   and both saying documents.  A pre-S02 payload carries no key and
   degrades to the honest empty note -- never a thrown error. */
function statementSection(statements) {
  var box = el("div");
  box.appendChild(el("h3", null, "all statements"));
  if (!statements || !statements.length) {
    box.appendChild(el("p", "hint", "no statements recorded"));
    return box;
  }
  box.appendChild(statementsTable(statements));
  return box;
}

/* M062 S02: a person's emigration remarks, rendered as their own rows
   beside the derived facts (the same store the export serves -- no second
   parser, S01 owns the extraction).  The destination is the statement's
   own stated value, the evidence cell carries the verbatim children-row
   line, and the document cell is the shared clickable provenance.  The
   winner badge marks the one claim the derived emigration_destination
   fact kept, exactly as the vital statement table does. */
function emigrationStatements(person) {
  return (person.statements || []).filter(function (stmt) {
    return !!stmt && stmt.field === "emigration_destination";
  });
}

function emigrationSection(person) {
  var box = el("div", "emigration-section");
  var statements = emigrationStatements(person);
  if (!statements.length) { return box; }
  var heading = el("h3", null, "emigration");
  /* Distinct stated destinations, in arrival order.  A person whose
     documents name two different destinations gets the flag; the flag is
     derived only from the served statements, never from the winner. */
  var destinations = [];
  statements.forEach(function (stmt) {
    var value = (stmt.value === undefined || stmt.value === null) ? "" : String(stmt.value);
    if (value && destinations.indexOf(value) === -1) { destinations.push(value); }
  });
  if (destinations.length > 1) {
    var flag = el("span", "disagree-badge", "conflicting destinations");
    flag.title = "documents state different destinations: " + destinations.join(", ");
    heading.appendChild(flag);
  }
  box.appendChild(heading);
  var table = document.createElement("table");
  var head = document.createElement("tr");
  ["destination", "evidence text", "document", "winner"].forEach(function (label) {
    head.appendChild(el("th", null, label));
  });
  table.appendChild(head);
  statements.forEach(function (stmt) {
    var row = document.createElement("tr");
    row.appendChild(el("td", null, stmt.value));
    var evidenceList = stmt.evidence || [];
    row.appendChild(statementEvidence(evidenceList));
    var firstEvidenceText = evidenceList.length ? evidenceList[0].evidence_text : null;
    row.appendChild(provenanceCell(stmt.document, stmt.document_url, firstEvidenceText));
    var winnerCell = el("td");
    if (stmt.winner) {
      var badge = el("span", "winner-badge", "winner");
      badge.title = "the destination the derived fact kept";
      winnerCell.appendChild(badge);
    }
    row.appendChild(winnerCell);
    table.appendChild(row);
  });
  box.appendChild(table);
  return box;
}

/* The honest did-not-load note shared by both graph shapes: an <img>
   whose file 404s (the onerror path) and an SVG whose fetch or parse
   failed (the inline path below) degrade to the same note -- the
   absence vocabulary never changes shape (M008 T05). */
function graphFailedNote(fileName) {
  return el("p", "missing", "the graph file “" + fileName + "” did not load");
}

/* M008 T05: a .svg graph entry names the clickable store -- the document
   is fetched as text and INLINED through DOMParser, because an SVG
   referenced via <img> is a non-interactive image context: the per-node
   <a> anchors the exporter baked (the link-target contract) are live
   only when the <svg> element sits in the page's own DOM.  The root
   keeps its own class (the SVG's hover rules are scoped under it, so
   once its internal <style> becomes document-global CSS only this
   graph's nodes highlight) and gains the family-graph sizing class the
   <img> path already styles.  A fetch, parse or shape failure -- and a
   section whose person the reviewer has already navigated away from
   (renderPerson tears the box down; an in-flight fetch must not paint
   a detached one) -- leaves the page honest: the shared did-not-load
   note, or nothing. */
function inlineFamilySvg(box, fileName) {
  fetch("/api/graphs/" + encodeURIComponent(fileName)).then(function (resp) {
    if (!resp.ok) { throw new Error("status " + resp.status); }
    return resp.text();
  }).then(function (svgText) {
    var doc = new DOMParser().parseFromString(svgText, "image/svg+xml");
    var svg = doc.querySelector("svg");
    if (!svg) { throw new Error("no <svg> element in the graph document"); }
    if (!box.isConnected) { return; }
    svg.setAttribute("class",
      (svg.getAttribute("class") || "") + " family-graph");
    box.appendChild(svg);
  }).catch(function () {
    if (!box.isConnected) { return; }
    box.appendChild(graphFailedNote(fileName));
  });
}

function graphSection(person) {
  var box = el("div", "family");
  box.appendChild(el("h3", null, "immediate family graph"));
  var g = person.graph || {file: null, reason: "not-in-index"};
  if (g.file) {
    if (String(g.file).slice(-4) === ".svg") {
      inlineFamilySvg(box, g.file);
    } else {
      /* Pre-M008 store: the raster graph is an image, shown as one (the
         <img> path, unchanged) -- only the .svg store is clickable. */
      var name = [person.primary_given, person.primary_surname]
        .filter(function (part) { return part; }).join(" ") || person.id;
      var img = document.createElement("img");
      img.className = "family-graph";
      img.alt = "immediate family graph for " + name;
      img.src = "/api/graphs/" + encodeURIComponent(g.file);
      img.onerror = function () {
        if (img.parentNode) {
          img.parentNode.replaceChild(graphFailedNote(g.file), img);
        }
      };
      box.appendChild(img);
    }
  } else {
    var reason = g.reason || "not-in-index";
    var msg;
    if (reason === "no-family-edges") {
      msg = "no graph: this person has no recorded parents, spouses, children or siblings";
    } else if (reason === "render-failed") {
      msg = "no graph: rendering this person’s family graph failed during export (see the export log)";
    } else if (reason === "no-graphs-store") {
      msg = "no graph: this export was written without the per-person graphs store — re-run the export to render them";
    } else if (reason === "not-in-index") {
      msg = "no graph: the index records none for this person";
    } else {
      msg = "no graph: " + reason;
    }
    box.appendChild(el("p", "missing", msg));
  }
  return box;
}

function familySection(bucket, edges, personId) {
  var box = el("div", "family");
  box.appendChild(el("h3", null, bucket));
  if (!edges.length) {
    box.appendChild(el("p", "hint", "none"));
    return box;
  }
  var table = document.createElement("table");
  var head = document.createElement("tr");
  ["person", "confidence", "evidence text", "document", "verdict"].forEach(function (label) {
    head.appendChild(el("th", null, label));
  });
  table.appendChild(head);
  edges.forEach(function (edge) {
    var row = document.createElement("tr");
    var personCell = el("td");
    personCell.appendChild(personLink(edge.id, edge.name || edge.id, "person-link"));
    if (edge.fact_id) { personCell.appendChild(el("div", "fact-id", edge.fact_id)); }
    row.appendChild(personCell);
    row.appendChild(el("td", null,
      edge.confidence === undefined || edge.confidence === null
        ? "no confidence recorded" : edge.confidence));
    var evidence = edge.evidence || {};
    row.appendChild(evidenceCell(evidence.evidence_text, evidence.evidence_note));
    row.appendChild(provenanceCell(evidence.document, evidence.document_url, evidence.evidence_text));
    row.appendChild(verdictCell(edge.fact_id || null, personId || "", "relationship"));
    table.appendChild(row);
  });
  box.appendChild(table);
  return box;
}

function marriagesSection(marriages, personId) {
  var box = el("div", "family");
  box.appendChild(el("h3", null, "marriages"));
  if (!marriages.length) {
    box.appendChild(el("p", "hint", "no marriages recorded"));
    return box;
  }
  marriages.forEach(function (marriage) {
    var other = marriage.other_spouse || {};
    var line = el("p");
    line.appendChild(el("strong", null, "married to "));
    line.appendChild(personLink(other.id, other.name || other.id, "person-link"));
    box.appendChild(line);
    box.appendChild(factsTable(marriage.facts || [], personId || "", "marriage"));
  });
  return box;
}

/* The INV-03 warnings: every judgment the crawler withheld or flagged
   during the search (a rejected parent-child edge, a refused merge, an
   inferred grouping), exactly as it was logged. Each carries a stable
   fact id, so the reviewer labels it correct (the withholding was
   right) or incorrect (a false-positive rejection the engine should
   revisit) exactly like a derived fact. */
function warningsSection(warnings, personId) {
  var box = el("div", "family");
  if (!warnings || !warnings.length) { return box; }
  box.appendChild(el("h3", null,
    "warnings -- judgments the crawler withheld or flagged; label each correct or incorrect"));
  var table = document.createElement("table");
  var head = document.createElement("tr");
  ["warning", "document", "verdict"].forEach(function (label) {
    head.appendChild(el("th", null, label));
  });
  table.appendChild(head);
  warnings.forEach(function (warning) {
    var row = document.createElement("tr");
    var textCell = el("td");
    textCell.appendChild(el("code", null, warning.text || ""));
    if (warning.fact_id) { textCell.appendChild(el("div", "fact-id", warning.fact_id)); }
    row.appendChild(textCell);
    row.appendChild(provenanceCell(warning.document, warning.document_url, null));
    row.appendChild(verdictCell(warning.fact_id || null, personId || "", "warning"));
    table.appendChild(row);
  });
  box.appendChild(table);
  return box;
}

function listSection(title, items) {
  var box = el("div");
  box.appendChild(el("h3", null, title));
  if (!items || !items.length) {
    box.appendChild(el("p", "hint", "none"));
    return box;
  }
  var list = document.createElement("ul");
  items.forEach(function (item) { list.appendChild(el("li", null, item)); });
  box.appendChild(list);
  return box;
}

function renderPerson(person) {
  var view = document.getElementById("person-view");
  view.textContent = "";
  var name = [person.primary_given, person.primary_surname]
    .filter(function (part) { return part; }).join(" ");
  view.appendChild(el("h2", null, name || person.id));
  var meta = "id " + person.id + " — " +
    (person.generation === undefined || person.generation === null
      ? "generation not recorded" : "generation " + person.generation);
  if (person.depth_discovered !== undefined && person.depth_discovered !== null) {
    meta += ", discovered at depth " + person.depth_discovered;
  }
  view.appendChild(el("p", "hint", meta));
  /* M056 S02 (R109): the stable id is surfaced on the person page so the
     durable, path-independent link is discoverable and clickable; a
     pre-M048 payload carries no stable_id and simply omits the line. */
  if (person.stable_id) {
    var stableLine = el("p", "hint");
    stableLine.appendChild(document.createTextNode("stable id "));
    stableLine.appendChild(stablePersonLink(person.stable_id, person.stable_id, "stable-link"));
    view.appendChild(stableLine);
  }
  view.appendChild(listSection("notes", person.notes));
  view.appendChild(listSection("sources", person.sources));
  view.appendChild(warningsSection(person.warnings, person.id));
  view.appendChild(el("h3", null, "derived vital facts"));
  if (person.facts && person.facts.length) {
    view.appendChild(factsTable(person.facts, person.id, "person"));
  } else {
    view.appendChild(el("p", "hint", "no vital facts with values were derived"));
  }
  /* M062 S02: emigration claims get their own section first -- the
     derived emigration_destination fact above is correctable through the
     same verdict controls as a vital, and these rows show every stated
     destination with its verbatim row and document. */
  view.appendChild(emigrationSection(person));
  /* M065 S04 (R112): the additive statement view sits beside the derived
     winners, so a reviewer sees every stated value and the disagreement
     the merge resolved.  A payload without the additive key degrades to
     the empty-state note, never an error. */
  view.appendChild(statementSection(person.statements || []));
  view.appendChild(graphSection(person));
  var family = person.family || {};
  view.appendChild(familySection("parents", family.parents || [], person.id));
  view.appendChild(familySection("spouses", family.spouses || [], person.id));
  view.appendChild(familySection("children", family.children || [], person.id));
  view.appendChild(familySection("siblings", family.siblings || [], person.id));
  view.appendChild(marriagesSection(person.marriages || [], person.id));
  view.appendChild(recallSection(person.id));
}

function closeDocumentView() {
  var view = document.getElementById("document-view");
  view.hidden = true;
  view.textContent = "";
}

function showDocument(name, evidenceText) {
  getJSON("/api/documents/" + encodeURIComponent(name)).then(function (result) {
    var view = document.getElementById("document-view");
    view.hidden = false;
    view.textContent = "";
    view.appendChild(actionButton("close", closeDocumentView, "close-btn"));
    view.appendChild(el("h3", null, "stored response text"));
    if (result.status !== 200) {
      view.appendChild(el("p", "missing", result.payload && result.payload.error
        ? result.payload.error
        : "the document did not resolve (status " + result.status + ")"));
      return;
    }
    var doc = result.payload;
    view.appendChild(el("p", "fact-id",
      "kind: " + doc.kind + " — truncated: " + doc.truncated +
      " — stored_chars: " + doc.stored_chars + " — full_chars: " + doc.full_chars));
    if (doc.url) { view.appendChild(el("p", "fact-id", doc.url)); }
    if (doc.truncated) {
      view.appendChild(el("p", "note",
        "the stored text is a truncated prefix of the full response"));
    }
    renderStoredText(view, doc, evidenceText);
  }).catch(function () {
    var view = document.getElementById("document-view");
    view.hidden = false;
    view.textContent = "";
    view.appendChild(el("p", "missing", "the document could not be fetched"));
  });
}

/* The snippet-vs-store contract: every exported snippet is recorded as a
   plain substring of the stored document text, so matching is exact
   first. When that fails, fall back to a whitespace-normalized match
   (the same run of spaces/line breaks may differ between the recorded
   row and the store) and mark the mapped raw range. When nothing can
   be marked, say honestly why -- a truncated store keeps only a prefix
   of the full response, so evidence recorded from beyond that prefix
   cannot be shown. */
function normalizedFind(text, needle) {
  var map = [];
  var nt = "";
  var pendingSpace = false;
  for (var i = 0; i < text.length; i++) {
    var ch = text.charAt(i);
    if (/\s/.test(ch)) {
      if (!pendingSpace) { pendingSpace = true; nt += " "; map.push(i); }
      /* further whitespace of the same run has no normalized position */
    } else {
      pendingSpace = false;
      nt += ch;
      map.push(i);
    }
  }
  var nn = needle.replace(/\s+/g, " ");
  if (!nn.replace(/ /g, "").length) { return null; }
  var at = nt.indexOf(nn);
  if (at === -1) { return null; }
  var start = map[at];
  var end = (at + nn.length - 1 < map.length) ? map[at + nn.length - 1] + 1 : text.length;
  return [start, end];
}

function renderStoredText(view, doc, evidenceText) {
  var text = doc.text;
  var pre = document.createElement("pre");
  var needle = typeof evidenceText === "string" ? evidenceText : "";
  if (needle.length === 0) {
    pre.textContent = text;
    view.appendChild(pre);
    return;
  }
  var span = null;
  var at = text.indexOf(needle);
  if (at !== -1) {
    span = [at, at + needle.length];
  } else {
    span = normalizedFind(text, needle);
  }
  if (span === null) {
    pre.textContent = text;
    view.appendChild(pre);
    if (doc.truncated) {
      view.appendChild(el("p", "note",
        "this fact's evidence lies beyond the stored text: the store keeps the first " +
        (doc.stored_chars != null ? doc.stored_chars : "truncated") +
        " of the full " + (doc.full_chars != null ? doc.full_chars : "unbounded") +
        " characters of the response"));
    } else {
      view.appendChild(el("p", "note", "snippet not found in stored text"));
    }
    return;
  }
  if (span[0] > 0) { pre.appendChild(document.createTextNode(text.slice(0, span[0]))); }
  pre.appendChild(el("mark", null, text.slice(span[0], span[1])));
  if (span[1] < text.length) { pre.appendChild(document.createTextNode(text.slice(span[1]))); }
  view.appendChild(pre);
  var mark = pre.querySelector("mark");
  if (mark && mark.scrollIntoView) {
    mark.scrollIntoView({ block: "center" });
  }
}

function renderSession(session) {
  var line = document.getElementById("session-line");
  line.textContent = "";
  var subject = session.subject || {};
  var counts = session.counts || {};
  var docs = counts.documents || {};
  line.appendChild(el("strong", null,
    "review session: " + (subject.given || "") + " " + (subject.surname || "")));
  line.appendChild(document.createTextNode(" — " +
    counts.people + " people, " + counts.relationships + " relationships, " +
    counts.marriages + " marriages; documents: " + docs.document + " stored, " +
    docs.snippet + " snippet, " + docs.absent + " cited without text, " +
    docs.truncated + " truncated"));
}

function renderSessionError(payload) {
  var line = document.getElementById("session-line");
  line.textContent = "";
  line.appendChild(el("span", "missing", payload && payload.error
    ? payload.error : "the review session could not be fetched"));
}

/* Open facts tab (M013 S02): a single workbench list of every
   still-unadjudicated export fact and live recall report. The pane only
   reads /api/open and drives the existing /api/verdicts and /api/recalls
   write routes; the person page surfaces stay unchanged. */

/* M016 S01: the Open facts tab's client-side filter state.  The filter
   renders from the last successful /api/open payload (openRowsCache) --
   the route gains no query API and no second fetch ever joins the
   render.  The chips expose the MECE partition pinned by T01
   (cross-pinned against tests/test_review_open_facts.py); the name
   filter is a case-insensitive substring over exactly the label
   buildOpenRow renders, so it never matches text the user cannot see.
   The two polarity states (correct / incorrect) come from the row's own
   ``verdict`` label, so facts the reviewer already labelled can be
   selected by that label -- the Verdict summary's correct/incorrect
   numbers deep-link straight to them. */
var OPEN_ROW_STATES = ["open", "recall", "correct", "incorrect", "unsure", "stale", "cleared"];
var OPEN_CHIP_LABELS = { open: "open", recall: "still-missing recall", correct: "correct", incorrect: "incorrect", unsure: "unsure", stale: "stale", cleared: "cleared" };
/* M049 S01: one-sentence meaning for each state chip, surfaced as the
   chip's hover title.  Display-only -- the state literals, openRowState
   and the /api/open payload remain the source of truth. */
var OPEN_CHIP_EXPLANATIONS = {
  open: "an export fact with no verdict yet",
  recall: "a still-missing person or vital fact a reviewer reported missing",
  correct: "a fact the reviewer labelled correct",
  incorrect: "a fact the reviewer labelled incorrect",
  unsure: "a fact the reviewer saw but could not decide from the document",
  stale: "a verdict on a fact the export no longer lists",
  cleared: "a fact or recall a reviewer cleared"
};
var openRowsCache = null;
var openNameQuery = "";
var openStateSelection = {};
/* M048 follow-up: the drifted-only boolean filter.  It is not a sixth
   state (a row can be both open and drifted); it is an additional AND
   over the cached rows, keyed on the payload's ``drifted`` flag. */
var openDriftedOnly = false;
/* Quick task 15: the shared export-type filter.  One value drives both the
   Facts tab (client-side over the cached /api/open rows) and the Verdict
   summary tab (the scope name travels as ?export_type=, so the counts are
   narrowed server-side).  '' means All.  A person-link deep link from a
   filtered summary carries the same value into the Facts tab. */
var openExportType = "";
/* M019 S01: the open-facts pane's kind filter, added for the verdict
   summary's drill-down.  A single kind may be selected at a time (radio,
   not multi-toggle): the summary's deep links set exactly one kind.  The
   filter is client-side over the cached /api/open payload, exactly like
   M016's state chips -- no second fetch, no new query API. */
var OPEN_KIND_FILTERS = ["person", "relationship", "marriage", "warning"];
var openKindSelection = {};

/* M016 S01 T01: the MECE partition over /api/open rows, keyed only on
   fields the tab already renders (store, stale, verdict, recorded_at).
   Mirrored by _row_state in tests/test_review_open_facts.py; the two must
   move together (cross-pinned).  The polarity states read the row's own
   verdict label: an adjudicated fact is selectable as exactly "correct"
   or "incorrect", which a bare judged boolean could never express. */
function openRowState(row) {
  if (row.stale === true) { return "stale"; }
  if (row.verdict === "correct") { return "correct"; }
  if (row.verdict === "incorrect") { return "incorrect"; }
  if (row.verdict === "unsure") { return "unsure"; }
  if (row.store === "recall") { return "recall"; }
  if (row.store === "verdict") { return row.recorded_at ? "cleared" : "open"; }
  return "open"; // unreachable fallback: an unknown-shaped row renders as open
}

function openPersonLabel(row) {
  return (row.person_name || row.person_id || "unanchored").toLowerCase();
}

/* M019 S01: map an open-facts row to the verdict-summary fact kind.  A
   recall report is person-domain (a missing person or a missing vital
   fact), so recall rows fold under "person" -- matching the summary's
   decision that recall/cleared live under kinds.person.  This is the
   kind the summary's deep links select. */
function openRowSummaryKind(row) {
  if (row.kind === "recall_fact" || row.kind === "recall_person") { return "person"; }
  if (row.kind === "warning") { return "warning"; }
  if (row.kind === "relationship") { return "relationship"; }
  if (row.kind === "marriage") { return "marriage"; }
  return "person";
}

function switchTab(name) {
  currentTabName = name;
  var peopleBtn = document.getElementById("tab-people");
  var openBtn = document.getElementById("tab-open");
  var documentsBtn = document.getElementById("tab-documents");
  var relationshipsBtn = document.getElementById("tab-relationships");
  var candidatesBtn = document.getElementById("tab-candidates");
  var summaryBtn = document.getElementById("tab-summary");
  var discoveryBtn = document.getElementById("tab-discovery");
  var layout = document.getElementById("layout");
  var openPane = document.getElementById("open-facts-pane");
  var documentsPane = document.getElementById("documents-pane");
  var relationshipsPane = document.getElementById("relationships-pane");
  var candidatesPane = document.getElementById("candidates-pane");
  var summaryPane = document.getElementById("summary-pane");
  var discoveryPane = document.getElementById("discovery-pane");
  peopleBtn.classList.remove("active");
  openBtn.classList.remove("active");
  documentsBtn.classList.remove("active");
  relationshipsBtn.classList.remove("active");
  candidatesBtn.classList.remove("active");
  summaryBtn.classList.remove("active");
  discoveryBtn.classList.remove("active");
  layout.classList.remove("hidden");
  openPane.classList.remove("active");
  documentsPane.classList.remove("active");
  relationshipsPane.classList.remove("active");
  candidatesPane.classList.remove("active");
  summaryPane.classList.remove("active");
  discoveryPane.classList.remove("active");
  if (name === "open") {
    openBtn.classList.add("active");
    layout.classList.add("hidden");
    openPane.classList.add("active");
    renderOpenFacts();
  } else if (name === "documents") {
    documentsBtn.classList.add("active");
    layout.classList.add("hidden");
    documentsPane.classList.add("active");
    renderDocuments();
  } else if (name === "relationships") {
    relationshipsBtn.classList.add("active");
    layout.classList.add("hidden");
    relationshipsPane.classList.add("active");
    renderRelationships();
  } else if (name === "candidates") {
    candidatesBtn.classList.add("active");
    layout.classList.add("hidden");
    candidatesPane.classList.add("active");
    renderCandidates();
  } else if (name === "summary") {
    summaryBtn.classList.add("active");
    layout.classList.add("hidden");
    summaryPane.classList.add("active");
    renderVerdictSummary();
  } else if (name === "discovery") {
    discoveryBtn.classList.add("active");
    layout.classList.add("hidden");
    discoveryPane.classList.add("active");
    renderDiscovery();
  } else {
    peopleBtn.classList.add("active");
  }
}

/* The export-type predicate shared by the Facts tab and its filter
   select.  ``peopleById`` is the compact /api/people list indexed by id;
   a person with no export_types (a pre-S06 or review-only index) belongs
   to no scope.  Any-endpoint membership matches the Verdict summary's
   server-side rule, so a scope's fact count and its facts agree. */
function personInExportScope(personId, exportType) {
  if (!exportType) { return true; }
  var person = peopleById[personId];
  return !!(person && (person.export_types || []).indexOf(exportType) !== -1);
}

function rowMatchesExportType(row) {
  if (!openExportType) { return true; }
  var ids = [row.person_id, row.person_a, row.person_b];
  for (var i = 0; i < ids.length; i += 1) {
    if (ids[i] && personInExportScope(ids[i], openExportType)) { return true; }
  }
  return false;
}

var openExportTypeSelect = document.getElementById("open-export-type-filter");
var summaryExportTypeSelect = document.getElementById("summary-export-type-filter");

/* One export-type value drives both tabs: the People tab keeps its own
   filter, while Facts and Verdict summary share this one so a drill-down
   from a filtered summary lands on exactly the facts the count covered.
   Facts re-render from the cached /api/open payload (no fetch); the
   summary re-fetches its narrowed rollup.  Every change is routed state,
   written with replaceState so a per-selection change never spams the
   back stack. */
function applyExportTypeFilter(value, route) {
  openExportType = value || "";
  [openExportTypeSelect, summaryExportTypeSelect].forEach(function (select) {
    if (select && select.value !== openExportType) { select.value = openExportType; }
  });
  renderOpenFactsList();
  if (currentTabName === "summary") { renderVerdictSummary(); }
  if (route) { history.replaceState(null, "", serializeState()); }
}

openExportTypeSelect.addEventListener("change", function () {
  applyExportTypeFilter(openExportTypeSelect.value, true);
});
summaryExportTypeSelect.addEventListener("change", function () {
  /* M066/S04: an explicit choice is recorded before the value is applied,
     so "All" on the summary select means the unscoped view instead of
     "no choice yet" (which falls back to the default closure scope). */
  summaryScopeChosen = true;
  applyExportTypeFilter(summaryExportTypeSelect.value, true);
});

/* Fetch half of the split render: the one GET /api/open this tab zone
   owns.  The header count is the full Σ(row.counted) over ALL fetched
   rows -- it never moves with the filters below (M013's count pin
   regexes this reduce shape).  On success the payload is cached and the
   list renderer applies the filters; on a non-200 or network error the
   rows element gets today's honest error paragraph, the cache is
   retained but not rendered, and the chips stay empty. */
function renderOpenFacts() {
  var rowsEl = document.getElementById("open-rows");
  var notesEl = document.getElementById("open-notes");
  var countEl = document.getElementById("open-count");
  var chipsEl = document.getElementById("open-chips");
  var shownEl = document.getElementById("open-shown");
  rowsEl.textContent = "";
  notesEl.textContent = "";
  chipsEl.textContent = "";
  shownEl.textContent = "";
  getJSON("/api/open").then(function (result) {
    if (result.status !== 200) {
      rowsEl.appendChild(el("p", "missing", "could not load facts"));
      return;
    }
    var payload = result.payload || {};
    var rows = payload.rows || [];
    var count = rows.reduce(function (sum, row) { return sum + (row.counted ? 1 : 0); }, 0);
    countEl.textContent = count + " fact" + (count === 1 ? "" : "s");
    openRowsCache = { rows: rows, notes: payload.notes || [] };
    renderOpenFactsList();
  }).catch(function () {
    rowsEl.appendChild(el("p", "missing", "could not load facts"));
  });
}

/* Render half of the split: draws only from openRowsCache,
   openNameQuery and openStateSelection -- no request, no header count
   write.  Per-chip counts are taken over the name-filtered rows (name
   first, state free), so typing a surname answers "any rows of this
   state for this name?" before a chip is toggled.  A null cache (no
   successful fetch yet) leaves the wiped containers empty and hides
   the empty hint: the fetch path owns the error paragraph. */
function renderOpenFactsList() {
  var rowsEl = document.getElementById("open-rows");
  var notesEl = document.getElementById("open-notes");
  var chipsEl = document.getElementById("open-chips");
  var kindChipsEl = document.getElementById("open-kind-chips");
  var emptyEl = document.getElementById("open-empty");
  var shownEl = document.getElementById("open-shown");
  rowsEl.textContent = "";
  notesEl.textContent = "";
  chipsEl.textContent = "";
  kindChipsEl.textContent = "";
  shownEl.textContent = "";
  if (openRowsCache === null) { return; }
  var rows = openRowsCache.rows;
  openRowsCache.notes.forEach(function (note) {
    var box = el("div", "open-note", "");
    box.appendChild(el("strong", null, note.code || "note"));
    box.appendChild(document.createTextNode(": " + (note.message || "")));
    notesEl.appendChild(box);
  });
  var nameMatches = rows.filter(function (row) {
    return openPersonLabel(row).indexOf(openNameQuery) !== -1;
  });
  /* Export-type filter (quick task 15): the same per-person
     ``export_types`` membership the People tab filters on.  A fact
     qualifies when any person it names belongs to the scope -- one
     endpoint of a relationship/marriage is enough.  Unanchored recall
     rows name no person and are excluded by a specific type. */
  var exportMatches = nameMatches.filter(rowMatchesExportType);
  /* Kind filter (M019 S01): a single-select radio over the summary's four
     fact kinds.  Counts are per-kind over the name- and export-filtered
     rows; the selected kind narrows those rows before the state chips
     count. */
  var anyKind = false;
  OPEN_KIND_FILTERS.forEach(function (kind) {
    if (openKindSelection[kind]) { anyKind = true; }
  });
  OPEN_KIND_FILTERS.forEach(function (kind) {
    var count = exportMatches.filter(function (row) {
      return openRowSummaryKind(row) === kind;
    }).length;
    var chip = actionButton(kind + " (" + count + ")", function () {
      toggleOpenKind(kind);
    }, "open-chip" + (openKindSelection[kind] ? " active" : ""));
    chip.setAttribute("aria-pressed", openKindSelection[kind] ? "true" : "false");
    kindChipsEl.appendChild(chip);
  });
  var kindMatches = exportMatches.filter(function (row) {
    return !anyKind || openKindSelection[openRowSummaryKind(row)];
  });
  var stateCounts = {};
  OPEN_ROW_STATES.forEach(function (state) { stateCounts[state] = 0; });
  kindMatches.forEach(function (row) { stateCounts[openRowState(row)] += 1; });
  OPEN_ROW_STATES.forEach(function (state) {
    var chip = actionButton(OPEN_CHIP_LABELS[state] + " (" + stateCounts[state] + ")", function () {
      toggleOpenState(state);
    }, "open-chip" + (openStateSelection[state] ? " active" : ""));
    chip.setAttribute("aria-pressed", openStateSelection[state] ? "true" : "false");
    chip.title = OPEN_CHIP_EXPLANATIONS[state];
    chipsEl.appendChild(chip);
  });
  var driftedCount = kindMatches.filter(function (row) {
    return row.drifted === true;
  }).length;
  var driftedChip = actionButton("drifted (" + driftedCount + ")", function () {
    toggleOpenDrifted();
  }, "open-chip open-chip-drifted" + (openDriftedOnly ? " active" : ""));
  driftedChip.setAttribute("aria-pressed", openDriftedOnly ? "true" : "false");
  driftedChip.title = "facts whose current identity matches a verdict record refused as drifted";
  chipsEl.appendChild(driftedChip);
  var anySelected = false;
  var selectedStates = {};
  OPEN_ROW_STATES.forEach(function (state) {
    if (openStateSelection[state]) { anySelected = true; selectedStates[state] = true; }
  });
  var shown = kindMatches.filter(function (row) {
    if (anySelected && !selectedStates[openRowState(row)]) { return false; }
    return !openDriftedOnly || row.drifted === true;
  });
  var filterActive = openNameQuery !== "" || openExportType !== "" || anyKind || anySelected || openDriftedOnly;
  if (filterActive) {
    shownEl.textContent = "showing " + shown.length + " of " + rows.length;
  }
  if (!rows.length) {
    emptyEl.textContent = "no facts";
    emptyEl.hidden = false;
    return;
  }
  if (!shown.length) {
    emptyEl.textContent = "no rows match the current filters";
    emptyEl.hidden = false;
    return;
  }
  emptyEl.hidden = true;
  var currentKey = null;
  shown.forEach(function (row) {
    var key = (row.person_id || "") + "|" + (row.person_name || "");
    if (key !== currentKey) {
      currentKey = key;
      var headingText = row.person_name
        ? row.person_name + " (" + row.person_id + ")"
        : (row.person_id || "unanchored");
      rowsEl.appendChild(el("div", "open-group", headingText));
    }
    rowsEl.appendChild(buildOpenRow(row));
  });
}

/* Cross-cycle "reviewed" badge (M022 S04 T03): a read-only hint that the
   fact was already adjudicated in a prior search cycle.  The badge text is
   the prior verdict verbatim ("correct"/"incorrect"/"missing"/"cleared")
   plus, when present, the prior comment and recorded_at -- all via el()/
   createTextNode/textContent, never markup built from data (XSS/INV-05). */
function reviewedBadge(reviewed) {
  var badge = el("span", "badge badge-reviewed", "reviewed: " + reviewed.verdict);
  if (reviewed.comment) {
    badge.appendChild(document.createTextNode(" \u2014 " + reviewed.comment));
  }
  if (reviewed.recorded_at) {
    badge.appendChild(document.createTextNode(" (" + reviewed.recorded_at + ")"));
  }
  return badge;
}

function buildOpenRow(row) {
  var box = el("div", "open-row");
  var header = el("div", "open-row-header");
  var name = row.person_name || row.person_id || "unanchored";
  if (row.person_id) {
    header.appendChild(personLink(row.person_id, name, "person-link"));
  } else {
    header.appendChild(el("span", null, name));
  }
  header.appendChild(el("span", "open-kind", row.kind || ""));
  header.appendChild(el("span", "open-fact-id", row.fact_id || ""));
  if (row.recall_id && row.recall_id !== row.fact_id) {
    header.appendChild(el("span", "open-fact-id", "recall: " + row.recall_id));
  }
  if (row.stale) { header.appendChild(el("span", "badge badge-stale", "stale")); }
  if (row.judged || row.verdict === "unsure") {
    header.appendChild(el(
      "span", "badge badge-judged",
      row.verdict ? "fact " + row.verdict : "fact judged"
    ));
  }
  if (row.reviewed) { header.appendChild(reviewedBadge(row.reviewed)); }
  box.appendChild(header);
  if (row.field || row.value !== undefined) {
    var line = el("div", "open-fact-id", "");
    if (row.field) { line.appendChild(document.createTextNode(row.field)); }
    if (row.field && row.value !== undefined) { line.appendChild(document.createTextNode(" = ")); }
    if (row.value !== undefined) { line.appendChild(document.createTextNode(String(row.value))); }
    if (line.textContent) { box.appendChild(line); }
  }
  if (row.recorded_at) { box.appendChild(el("div", "open-fact-id", row.recorded_at)); }
  if (row.comment) { box.appendChild(el("div", "verdict-comment-text", row.comment)); }
  var errSpan = el("span", "verdict-err", "");
  box.appendChild(renderOpenActions(row, errSpan));
  return box;
}

function renderOpenActions(row, errSpan) {
  var box = el("div", "open-actions");
  if (row.stale) {
    /* A stale verdict is still a stored record, so it can be retired; a
       stale recall uses the separate /api/recalls route and keeps its
       existing no-action shape here. */
    if (row.store === "verdict" && row.fact_id) {
      box.appendChild(actionButton("clear stale", function () {
        clearOpenVerdict(row, errSpan);
      }, "verdict-btn v-clear"));
    }
    return box;
  }
  if (row.store === "verdict") {
    var commentInput = document.createElement("input");
    commentInput.type = "text";
    commentInput.className = "open-comment";
    commentInput.placeholder = "comment";
    box.appendChild(commentInput);
    box.appendChild(document.createTextNode(" "));
    box.appendChild(actionButton("correct", function () {
      submitOpenVerdict(row, "correct", commentInput.value, errSpan);
    }, "verdict-btn v-correct"));
    box.appendChild(document.createTextNode(" "));
    box.appendChild(actionButton("incorrect", function () {
      submitOpenVerdict(row, "incorrect", commentInput.value, errSpan);
    }, "verdict-btn v-incorrect"));
    /* M066/S01: the reviewer saw the fact but cannot decide it from this
       document.  Recording unsure moves the row out of the open chip and
       into the unsure chip without touching any judged count. */
    box.appendChild(document.createTextNode(" "));
    box.appendChild(actionButton("unsure", function () {
      submitOpenVerdict(row, "unsure", commentInput.value, errSpan);
    }, "verdict-btn v-unsure"));
    if (row.kind === "person" && row.field) {
      var missingComment = document.createElement("input");
      missingComment.type = "text";
      missingComment.className = "open-comment";
      missingComment.placeholder = "comment";
      box.appendChild(document.createTextNode(" "));
      box.appendChild(missingComment);
      box.appendChild(actionButton("still missing", function () {
        postOpenRecallMissing(row, missingComment.value, errSpan);
      }, "verdict-btn v-clear"));
    }
    box.appendChild(document.createTextNode(" "));
    box.appendChild(actionButton("clear", function () {
      clearOpenVerdict(row, errSpan);
    }, "verdict-btn v-clear"));
  } else if (row.kind === "recall_fact" && row.export_fact_id) {
    var foldedComment = document.createElement("input");
    foldedComment.type = "text";
    foldedComment.className = "open-comment";
    foldedComment.placeholder = "comment";
    box.appendChild(foldedComment);
    box.appendChild(document.createTextNode(" "));
    box.appendChild(actionButton("correct", function () {
      submitOpenVerdictOnExportFact(row, "correct", foldedComment.value, errSpan);
    }, "verdict-btn v-correct"));
    box.appendChild(document.createTextNode(" "));
    box.appendChild(actionButton("incorrect", function () {
      submitOpenVerdictOnExportFact(row, "incorrect", foldedComment.value, errSpan);
    }, "verdict-btn v-incorrect"));
    box.appendChild(document.createTextNode(" "));
    box.appendChild(actionButton("unsure", function () {
      submitOpenVerdictOnExportFact(row, "unsure", foldedComment.value, errSpan);
    }, "verdict-btn v-unsure"));
    box.appendChild(document.createTextNode(" "));
    box.appendChild(actionButton("clear", function () {
      clearOpenRecall(row, errSpan);
    }, "verdict-btn v-clear"));
  } else if (row.store === "recall") {
    box.appendChild(actionButton("clear", function () {
      clearOpenRecall(row, errSpan);
    }, "verdict-btn v-clear"));
  }
  box.appendChild(errSpan);
  return box;
}

function openVerdictFactKind(row) {
  return (row.kind === "recall_fact") ? "person" : (row.kind || "person");
}

function submitOpenVerdict(row, verdict, comment, errSpan) {
  var body = JSON.stringify({
    fact_id: row.fact_id,
    verdict: verdict,
    comment: comment || "",
    person_id: row.person_id || "",
    fact_kind: openVerdictFactKind(row)
  });
  postJSON("/api/verdicts", body, errSpan, function () { renderOpenFacts(); });
}

function submitOpenVerdictOnExportFact(row, verdict, comment, errSpan) {
  var body = JSON.stringify({
    fact_id: row.export_fact_id,
    verdict: verdict,
    comment: comment || "",
    person_id: row.person_id || "",
    fact_kind: "person"
  });
  postJSON("/api/verdicts", body, errSpan, function () { renderOpenFacts(); });
}

function postOpenRecallMissing(row, comment, errSpan) {
  var body = JSON.stringify({
    recall_kind: "fact",
    person_id: row.person_id || "",
    field: row.field || "",
    value: row.value !== undefined ? String(row.value) : "",
    comment: comment || ""
  });
  postJSON("/api/recalls", body, errSpan, function () { renderOpenFacts(); });
}

function clearOpenVerdict(row, errSpan) {
  deleteJSON("/api/verdicts/" + encodeURIComponent(row.fact_id), errSpan, function () { renderOpenFacts(); });
}

function clearOpenRecall(row, errSpan) {
  deleteJSON("/api/recalls/" + encodeURIComponent(row.recall_id), errSpan, function () { renderOpenFacts(); });
}

function postJSON(url, body, errSpan, onOk) {
  fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: body
  }).then(function (resp) {
    return resp.json().then(function (payload) { return { status: resp.status, payload: payload }; });
  }).then(function (result) {
    if (result.status === 200) {
      errSpan.textContent = "";
      onOk();
    } else {
      errSpan.textContent = (result.payload && result.payload.error)
        ? result.payload.error : "write failed (status " + result.status + ")";
    }
  }).catch(function () {
    errSpan.textContent = "write failed: network error";
  });
}

function deleteJSON(url, errSpan, onOk) {
  fetch(url, { method: "DELETE" }).then(function (resp) {
    return resp.json().then(function (payload) { return { status: resp.status, payload: payload }; });
  }).then(function (result) {
    if (result.status === 200) {
      errSpan.textContent = "";
      onOk();
    } else {
      errSpan.textContent = (result.payload && result.payload.error)
        ? result.payload.error : "clear failed (status " + result.status + ")";
    }
  }).catch(function () {
    errSpan.textContent = "clear failed: network error";
  });
}

/* M022 S03 (R079): the tab anchors are routed.  A left-click is an SPA
   pushState through navigateTab (preventDefault stops the native href
   load); a middle-click / open-in-new-tab performs a native load of the
   minimal ?tab= URL in the anchor's href. */
document.getElementById("tab-people").addEventListener("click", function (ev) { ev.preventDefault(); navigateTab("people", "push"); });
document.getElementById("tab-open").addEventListener("click", function (ev) { ev.preventDefault(); navigateTab("open", "push"); });
document.getElementById("tab-documents").addEventListener("click", function (ev) { ev.preventDefault(); navigateTab("documents", "push"); });
document.getElementById("tab-relationships").addEventListener("click", function (ev) { ev.preventDefault(); navigateTab("relationships", "push"); });
document.getElementById("tab-summary").addEventListener("click", function (ev) { ev.preventDefault(); navigateTab("summary", "push"); });
document.getElementById("tab-discovery").addEventListener("click", function (ev) { ev.preventDefault(); navigateTab("discovery", "push"); });

/* M016 S01: the filter controls re-render from the cached payload only
   -- toggling a chip or typing in the name box never issues a request.
   The People tab debounces its search only because that search hits the
   server; this filter renders per keystroke straight from the cache. */
/* M022 S03 (R079): the Open-facts filters are routed state written via
   replaceState -- no back-stack spam for a per-keystroke or per-chip
   change.  serializeState already emits ofq/ofs/ofk for any non-default
   value, so one replace after the re-render is all the wiring needs. */
function routeOpenFacts() {
  history.replaceState(null, "", serializeState());
}

/* M022 S03 (R079): the Discovery view's zoom/scroll/expanded nodes are
   routed state written via replaceState on every mutation (wheel/button
   zoom, drag-pan, node expand/collapse) -- no back-stack spam for a
   per-gesture change.  serializeState already emits z/sx/sy/ex for any
   non-default value, so one replace after the mutation is all the
   wiring needs. */
function routeDiscovery() {
  history.replaceState(null, "", serializeState());
}

function toggleOpenState(state) {
  openStateSelection[state] = !openStateSelection[state];
  renderOpenFactsList();
  routeOpenFacts();
}

function toggleOpenDrifted() {
  openDriftedOnly = !openDriftedOnly;
  renderOpenFactsList();
  routeOpenFacts();
}

/* M019 S01: the kind filter is single-select (radio): clicking a kind
   makes it the one active kind; clicking the active kind clears it.  The
   summary's deep links set exactly one kind via openFactKindState, so
   the two surfaces share one selection object. */
function toggleOpenKind(kind) {
  if (openKindSelection[kind]) {
    openKindSelection = {};
  } else {
    openKindSelection = {};
    openKindSelection[kind] = true;
  }
  renderOpenFactsList();
  routeOpenFacts();
}

var openSearchBox = document.getElementById("open-search");
openSearchBox.addEventListener("input", function () { openNameQuery = openSearchBox.value.toLowerCase(); renderOpenFactsList(); routeOpenFacts(); });

/* Link-target contract (M008 T05), restated here: every node of an
   inlined family graph hyperlinks to the shell's person-selection URL --
   a query param on the shell root (the exporter bakes "/?person=P<n>"
   into each anchor; this module cannot import that constant -- the
   source pin -- so the param name is restated below, and the drift pin
   in the test suite holds it to the exporter's PERSON_PAGE_URL_TEMPLATE,
   the _GRAPH_NAME_RE precedent).  A node click is a native page load of
   this same shell; the boot re-opens the named person through the
   existing showPerson -- no JS graph code, no history rewriting, and
   the anchor works in a new tab exactly because it is a plain href. */
var PERSON_URL_PARAM = "person";

/* M056 S02 (R109): the stable-person URL shares the person param, prefixed
   so it is unambiguously distinct from an in-run P<n> handle.  A stable id
   is the path-independent content digest (D150) -- the durable link across
   re-crawls -- while P<n> stays the in-run alias this list addresses. */
var STABLE_PERSON_PREFIX = "sid:";

/* M022 S03 (R079): URL routing.  The URL is the reviewer's navigation
   audit trail -- every push/replace point carries a full-state snapshot,
   every tab/person entry point is a plain <a href> openable in a new tab,
   and a bad route surfaces a visible note instead of a blank screen.  The
   param names below are pinned here (the source-pin tests hold them). */
var TAB_URL_PARAM = "tab";           // active top-level tab
var OF_QUERY_PARAM = "ofq";          // Open-facts name filter (percent-encoded text)
var OF_STATE_PARAM = "ofs";          // Open-facts state filter, comma-separated subset
var OF_KIND_PARAM = "ofk";           // Open-facts kind filter, comma-separated subset
var OF_DRIFTED_PARAM = "ofd";        // Open-facts drifted-only filter ("1")
var OF_EXPORT_TYPE_PARAM = "ofe";    // Facts/summary export-type filter (one scope name)
var DISCOVERY_ZOOM_PARAM = "z";      // Discovery zoom (0.25x-3x, 2 decimals)
var DISCOVERY_SCROLL_X_PARAM = "sx"; // Discovery horizontal scroll (2 decimals)
var DISCOVERY_SCROLL_Y_PARAM = "sy"; // Discovery vertical scroll (2 decimals)
var EXPANDED_PARAM = "ex";           // Discovery expanded node ids, comma-separated

/* The canonical GEDCOM export-scope names, restated from
   review_export.EXPORT_TYPE_ORDER for URL validation (the server owns the
   authoritative tuple and the source-pin test holds them equal). */
var _EXPORT_TYPE_ORDER = [
  "full", "linked", "blood-relatives", "blood-spouse-parents",
  "blood-spouse-parents-closure", "kinship"
];
var KNOWN_TABS = ["people", "open", "documents", "relationships", "candidates", "summary", "discovery"];

/* The full routing snapshot: tab, selected person, Open-facts filters,
   Discovery orientation and expanded nodes.  Only non-default values are
   written, so a fresh tab load carries the minimal ?tab= link while a
   push/replace point writes the whole state. */
function serializeState() {
  var params = new URLSearchParams();
  if (currentTabName && currentTabName !== "people") {
    params.set(TAB_URL_PARAM, currentTabName);
  }
  if (selectedId) { params.set(PERSON_URL_PARAM, selectedId); }
  if (openNameQuery) { params.set(OF_QUERY_PARAM, openNameQuery); }
  var states = OPEN_ROW_STATES.filter(function (s) { return openStateSelection[s]; });
  if (states.length) { params.set(OF_STATE_PARAM, states.join(",")); }
  var kinds = OPEN_KIND_FILTERS.filter(function (k) { return openKindSelection[k]; });
  if (kinds.length) { params.set(OF_KIND_PARAM, kinds.join(",")); }
  if (openDriftedOnly) { params.set(OF_DRIFTED_PARAM, "1"); }
  if (openExportType) { params.set(OF_EXPORT_TYPE_PARAM, openExportType); }
  if (discoveryView.zoom !== null) {
    params.set(DISCOVERY_ZOOM_PARAM, Number(discoveryView.zoom.toFixed(2)));
    params.set(DISCOVERY_SCROLL_X_PARAM, Number(discoveryView.scrollLeft.toFixed(2)));
    params.set(DISCOVERY_SCROLL_Y_PARAM, Number(discoveryView.scrollTop.toFixed(2)));
  }
  var expanded = Object.keys(timelineExpanded).filter(function (id) { return timelineExpanded[id]; });
  if (expanded.length) { params.set(EXPANDED_PARAM, expanded.join(",")); }
  var qs = params.toString();
  return qs ? "?" + qs : "?";
}

/* Read window.location.search into a plain state object.  Values are
   left raw here -- tab/person are canonicalized in applyState, and the
   filter/discovery params are applied by T03/T04. */
function parseState() {
  var q = new URLSearchParams(window.location.search);
  var state = { tab: null, person: null };
  state.tab = q.get(TAB_URL_PARAM);
  var person = q.get(PERSON_URL_PARAM);
  if (person) { state.person = person; }
  var ofq = q.get(OF_QUERY_PARAM);
  if (ofq !== null) { state.ofq = ofq; }
  var ofs = q.get(OF_STATE_PARAM);
  if (ofs !== null) { state.ofs = ofs.split(","); }
  var ofk = q.get(OF_KIND_PARAM);
  if (ofk !== null) { state.ofk = ofk.split(","); }
  var ofd = q.get(OF_DRIFTED_PARAM);
  if (ofd !== null) { state.drifted = ofd === "1"; }
  var ofe = q.get(OF_EXPORT_TYPE_PARAM);
  if (ofe !== null) { state.ofe = ofe; }
  var z = q.get(DISCOVERY_ZOOM_PARAM);
  if (z !== null) {
    state.zoom = Number(z);
    var sx = q.get(DISCOVERY_SCROLL_X_PARAM);
    var sy = q.get(DISCOVERY_SCROLL_Y_PARAM);
    state.scrollLeft = sx === null ? 0 : Number(sx);
    state.scrollTop = sy === null ? 0 : Number(sy);
  }
  var ex = q.get(EXPANDED_PARAM);
  if (ex !== null) { state.expanded = ex.split(",").filter(function (id) { return id !== ""; }); }
  return state;
}

/* Drive the existing helpers from a parsed state.  Every routed field is
   restored from the destination snapshot, with absent params reset to their
   defaults; otherwise back/forward to a URL without a param would retain
   state from the page just left. */
function applyState(state) {
  /* Restore Discovery before switching tabs so its first render restores
     rather than fits.  An absent z/ex means the default view/expansion, not
     "keep whatever the previous history entry had". */
  if (state.zoom !== undefined && isFinite(state.zoom)) {
    discoveryView.zoom = Math.max(DISCOVERY_MIN_ZOOM, Math.min(DISCOVERY_MAX_ZOOM, state.zoom));
    discoveryZoom = discoveryView.zoom;
    discoveryView.scrollLeft = isFinite(state.scrollLeft) ? state.scrollLeft : 0;
    discoveryView.scrollTop = isFinite(state.scrollTop) ? state.scrollTop : 0;
  } else {
    discoveryView = { zoom: null, scrollLeft: 0, scrollTop: 0 };
    discoveryZoom = 1;
  }
  timelineExpanded = {};
  (state.expanded || []).forEach(function (id) { timelineExpanded[id] = true; });

  /* Restore Open facts before switchTab starts its fetch, so both the
     immediate cached render and the later response use the routed filters.
     Selection values outside the known vocabularies are ignored. */
  openNameQuery = (state.ofq || "").toLowerCase();
  var searchBox = document.getElementById("open-search");
  if (searchBox) { searchBox.value = state.ofq || ""; }
  openStateSelection = {};
  (state.ofs || []).forEach(function (s) {
    if (OPEN_ROW_STATES.indexOf(s) !== -1) { openStateSelection[s] = true; }
  });
  openKindSelection = {};
  (state.ofk || []).forEach(function (k) {
    if (OPEN_KIND_FILTERS.indexOf(k) !== -1) { openKindSelection[k] = true; }
  });
  openDriftedOnly = state.drifted === true;
  /* Export-type filter (quick task 15): an unknown value is ignored, just
     like the state/kind vocabularies above; both selects are synced so a
     restored URL shows the filter it describes. */
  openExportType = _EXPORT_TYPE_ORDER.indexOf(state.ofe) !== -1 ? state.ofe : "";
  [openExportTypeSelect, summaryExportTypeSelect].forEach(function (select) {
    if (select) { select.value = openExportType; }
  });

  var tab = (state.tab && KNOWN_TABS.indexOf(state.tab) !== -1) ? state.tab : "people";
  switchTab(tab);
  /* M056 S02 (R109): a sid:-prefixed person param is a stable-person
     lookup, any other value is the in-run P<n> handle -- the P<n> path is
     unchanged. */
  if (state.person && state.person.indexOf(STABLE_PERSON_PREFIX) === 0) {
    showStablePerson(state.person.slice(STABLE_PERSON_PREFIX.length));
  } else if (state.person) { showPerson(state.person); }
  else { clearPerson(); }
  renderOpenFactsList();
}

/* Navigate to a tab and record it in the history: switchTab stays the
   pure-DOM function (all its existing callers are unaffected), while this
   wrapper writes the full serialized snapshot to the URL via pushState or
   replaceState. */
function navigateTab(name, mode) {
  switchTab(name);
  if (mode === "replace") {
    history.replaceState(null, "", serializeState());
  } else {
    history.pushState(null, "", serializeState());
  }
}

/* A visible note for a bad route (an unknown tab), rendered under the
   header instead of a blank/error screen. */
function showRouteNote(message) {
  var note = document.getElementById("route-note");
  if (!note) { return; }
  note.textContent = message;
  note.hidden = false;
}

/* Back/forward restores the prior tab (and person once T02 lands) from
   the URL, so the history is the reviewer's navigation audit trail. */
window.addEventListener("popstate", function () {
  applyState(parseState());
});

/* Documents tab (M017 S01 T02): one URL-alphabetical row per stored
   document from /api/documents, each row expanding in place to the raw
   stored text (fetched from /api/documents/<name>) plus the reverse
   cited-by list of the people/facts/edges that cite it -- every cited
   person is a person-link that jumps back through showPerson, switching
   to the People tab first exactly like the open-facts rows.  Values
   reach the page through el()/textContent only: the stored text and the
   URLs are real site data, never markup. */

function renderDocuments() {
  var listEl = document.getElementById("documents-list");
  var countEl = document.getElementById("documents-count");
  listEl.textContent = "";
  countEl.textContent = "";
  getJSON("/api/documents").then(function (result) {
    if (result.status !== 200) {
      listEl.appendChild(el("p", "missing", "could not load documents"));
      return;
    }
    var rows = (result.payload || []).slice();
    /* URL-alphabetical: the server already sorts, but the client re-sorts
       so the tab's contract never depends on the transport order (the
       "sort" in this task's contract is pinned here). */
    rows.sort(function (a, b) {
      return a.url < b.url ? -1 : (a.url > b.url ? 1 : 0);
    });
    countEl.textContent = rows.length + " document" + (rows.length === 1 ? "" : "s");
    if (!rows.length) {
      listEl.appendChild(el("p", "hint", "no stored documents in this review session"));
      return;
    }
    rows.forEach(function (row) { listEl.appendChild(buildDocumentRow(row)); });
  }).catch(function () {
    listEl.appendChild(el("p", "missing", "could not load documents"));
  });
}

function buildDocumentRow(row) {
  var box = el("div", "doc-row");
  var header = el("div");
  header.appendChild(el("span", "doc-url", row.url));
  var meta = "stored " + (row.stored_chars == null ? "?" : row.stored_chars) +
    " / full " + (row.full_chars == null ? "?" : row.full_chars) + " chars — " +
    row.distinct_persons + " person" + (row.distinct_persons === 1 ? "" : "s") +
    " — " + row.citing_facts + " citing fact" + (row.citing_facts === 1 ? "" : "s");
  header.appendChild(el("div", "doc-meta", meta));
  header.appendChild(actionButton("stored text + cited by", function () {
    toggleDocumentDetail(box, row);
  }, "doc-btn"));
  box.appendChild(header);
  box.appendChild(el("div", "doc-detail", ""));
  return box;
}

function toggleDocumentDetail(box, row) {
  var detail = box.querySelector(".doc-detail");
  if (!detail.hidden) {
    detail.hidden = true;
    detail.textContent = "";
    return;
  }
  detail.hidden = false;
  detail.textContent = "";
  detail.appendChild(el("h4", null, "cited by"));
  detail.appendChild(renderCitedBy(row.cited_by || []));
  detail.appendChild(el("h4", null, "stored response text"));
  getJSON("/api/documents/" + encodeURIComponent(row.document)).then(function (result) {
    if (result.status !== 200) {
      detail.appendChild(el("p", "missing",
        result.payload && result.payload.error
          ? result.payload.error : "the document did not resolve"));
      return;
    }
    detail.appendChild(el("pre", null, result.payload.text || ""));
  }).catch(function () {
    detail.appendChild(el("p", "missing", "the document could not be fetched"));
  });
}

function renderCitedBy(items) {
  var list = el("ul", "doc-cited-by");
  if (!items || !items.length) {
    list.appendChild(el("li", "hint", "nothing cites this document"));
    return list;
  }
  items.forEach(function (item) { list.appendChild(citedByItem(item)); });
  return list;
}

function citedByItem(item) {
  var li = el("li");
  li.appendChild(personLink(item.person_id, item.person_name || item.person_id, "person-link"));
  if (item.kind === "person") {
    li.appendChild(document.createTextNode(
      " — " + (item.field || "fact") + (item.value !== undefined ? " = " + item.value : "")));
  } else if (item.kind === "relationship") {
    li.appendChild(document.createTextNode(" — " + (item.type || "relationship") + " with "));
    li.appendChild(personLink(item.person_b_id, item.person_b_name || item.person_b_id, "person-link"));
  } else { // marriage
    li.appendChild(document.createTextNode(" — married to "));
    li.appendChild(personLink(item.person_b_id, item.person_b_name || item.person_b_id, "person-link"));
    if (item.field || item.value !== undefined) {
      li.appendChild(document.createTextNode(
        " (" + (item.field || "") + (item.value !== undefined ? " = " + item.value : "") + ")"));
    }
  }
  if (item.fact_id) { li.appendChild(el("span", "fact-id", " — " + item.fact_id)); }
  return li;
}

/* Relationships tab (M018 S01 T02): a flat corpus of every relationship
   edge and recorded marriage couple from /api/relationships, grouped
   kind-then-pair-name, with a kind selector (parent-child / spouse /
   sibling / marriage, all four on by default) that filters the cached
   payload client-side without re-fetching, and inline correct/incorrect/
   clear controls wired to the existing /api/verdicts route.  Values reach
   the page through el()/textContent only. */

var RELATIONSHIP_KINDS = ["parent-child", "spouse", "sibling", "marriage"];
var relationshipsCache = null;
var relationshipKindSelection = {};
RELATIONSHIP_KINDS.forEach(function (kind) { relationshipKindSelection[kind] = true; });

function renderRelationships() {
  var listEl = document.getElementById("relationships-list");
  var countEl = document.getElementById("relationships-count");
  listEl.textContent = "";
  countEl.textContent = "";
  getJSON("/api/relationships").then(function (result) {
    if (result.status !== 200) {
      listEl.appendChild(el("p", "missing", "could not load relationships"));
      return;
    }
    var rows = result.payload || [];
    relationshipsCache = rows;
    countEl.textContent = rows.length + " relationship" + (rows.length === 1 ? "" : "s");
    renderRelationshipsList();
  }).catch(function () {
    listEl.appendChild(el("p", "missing", "could not load relationships"));
  });
}

function renderRelationshipsList() {
  var listEl = document.getElementById("relationships-list");
  var chipsEl = document.getElementById("relationship-chips");
  var shownEl = document.getElementById("relationships-shown");
  listEl.textContent = "";
  chipsEl.textContent = "";
  shownEl.textContent = "";
  if (relationshipsCache === null) { return; }
  var rows = relationshipsCache;
  RELATIONSHIP_KINDS.forEach(function (kind) {
    var count = rows.filter(function (r) { return r.kind === kind; }).length;
    var chip = actionButton(kind + " (" + count + ")", function () {
      toggleRelationshipKind(kind);
    }, "relationship-chip" + (relationshipKindSelection[kind] ? " active" : ""));
    chip.setAttribute("aria-pressed", relationshipKindSelection[kind] ? "true" : "false");
    chipsEl.appendChild(chip);
  });
  var shown = rows.filter(function (r) { return relationshipKindSelection[r.kind]; });
  var allOn = RELATIONSHIP_KINDS.every(function (kind) { return relationshipKindSelection[kind]; });
  if (!allOn) {
    shownEl.textContent = "showing " + shown.length + " of " + rows.length;
  }
  if (!rows.length) {
    listEl.appendChild(el("p", "hint", "no relationships in this review session"));
    return;
  }
  if (!shown.length) {
    listEl.appendChild(el("p", "hint", "no rows match the current kind filter"));
    return;
  }
  var currentKind = null;
  shown.forEach(function (row) {
    if (row.kind !== currentKind) {
      currentKind = row.kind;
      listEl.appendChild(el("div", "relationship-group", row.kind));
    }
    listEl.appendChild(buildRelationshipRow(row));
  });
}

function toggleRelationshipKind(kind) {
  relationshipKindSelection[kind] = !relationshipKindSelection[kind];
  renderRelationshipsList();
}

/* The inline verdict control for one fact: the same shared verdict
   machinery (correct/incorrect/clear wired to /api/verdicts) as the
   person page and open-facts tab, rendered in a div rather than a table
   cell. */
function relationshipVerdictControl(factId, personId, factKind) {
  var cell = el("div", "verdict-cell relationship-verdict");
  if (!factId) {
    cell.appendChild(el("span", "note", "no fact_id"));
    return cell;
  }
  fillVerdictCell(cell, factId, personId, factKind);
  return cell;
}

function relationshipPeopleLine(row, connector) {
  var line = el("div", "relationship-people");
  line.appendChild(personLink(row.person_a, row.person_a_name || row.person_a, "person-link"));
  line.appendChild(document.createTextNode(" " + connector + " "));
  line.appendChild(personLink(row.person_b, row.person_b_name || row.person_b, "person-link"));
  return line;
}

function buildRelationshipRow(row) {
  var box = el("div", "relationship-row");
  var header = el("div", "relationship-row-header");
  header.appendChild(el("span", "relationship-pair", row.pair_name || ""));
  header.appendChild(el("span", "relationship-kind", row.kind));
  if (row.reviewed) { header.appendChild(reviewedBadge(row.reviewed)); }
  box.appendChild(header);
  if (row.kind === "marriage") {
    box.appendChild(relationshipPeopleLine(row, "married to"));
    var fields = row.fields || [];
    if (!fields.length) {
      box.appendChild(el("div", "hint", "no recorded marriage facts"));
    }
    fields.forEach(function (field) { box.appendChild(buildRelationshipField(row, field)); });
  } else {
    var connector = row.kind === "parent-child" ? "parent of" : (row.kind + " of");
    box.appendChild(relationshipPeopleLine(row, connector));
    if (row.evidence) {
      box.appendChild(el("div", "relationship-evidence", row.evidence));
    } else {
      box.appendChild(el("div", "relationship-evidence hint", "no evidence text"));
    }
    if (row.fact_id) {
      box.appendChild(el("div", "fact-id", row.fact_id));
    }
    box.appendChild(relationshipVerdictControl(row.fact_id, row.person_a, "relationship"));
  }
  return box;
}

function buildRelationshipField(row, field) {
  var box = el("div", "relationship-field");
  var line = el("div", "relationship-field-line");
  line.appendChild(el("strong", null, field.field || "field"));
  if (field.value !== undefined && field.value !== null && field.value !== "") {
    line.appendChild(document.createTextNode(" = " + field.value));
  }
  if (field.evidence) {
    line.appendChild(document.createTextNode(" — " + field.evidence));
  }
  if (field.reviewed) { line.appendChild(reviewedBadge(field.reviewed)); }
  box.appendChild(line);
  if (field.fact_id) {
    box.appendChild(el("div", "fact-id", field.fact_id));
  }
  box.appendChild(relationshipVerdictControl(field.fact_id, row.person_a, "marriage"));
  return box;
}

/* Candidates tab (M055/S05): the review queue for the relationship
   candidates the non-Bessarabian parsers emit.  The payload is already
   grouped format-then-kind server-side; each row shows the role, both
   endpoints (with any stated birth/marriage data), the verbatim evidence
   snippet, a link to the stored document and the current status, plus
   accept/reject controls that POST one decision and re-render.  Every
   value reaches the page through el()/textContent -- the evidence is
   verbatim site text, never markup. */

/* The last /api/candidates payload; a successful decision updates the
   matching row in place (status + recorded_at) and re-renders from this
   cache, so the counts and the row can never disagree. */
var candidatesPayload = null;

function candidateStatusClass(status) {
  return "candidate-status candidate-status-" + status;
}

function candidateEndpointText(row) {
  var parts = [];
  if (row.subject_name) { parts.push(row.subject_name); }
  if (row.subject_birth_year !== null && row.subject_birth_year !== undefined) {
    parts.push("b. " + row.subject_birth_year);
  }
  if (row.subject_birth_place) { parts.push(row.subject_birth_place); }
  return parts.join(" ");
}

function candidateRelativeText(row) {
  var parts = [];
  if (row.relative_name) { parts.push(row.relative_name); }
  if (row.relative_birth_year !== null && row.relative_birth_year !== undefined) {
    parts.push("b. " + row.relative_birth_year);
  }
  if (row.relative_birth_place) { parts.push(row.relative_birth_place); }
  return parts.join(" ");
}

function candidateDocumentCell(row) {
  var line = el("div", "candidate-document");
  var url = row.document_url || "";
  var name = candidatesPayload && candidatesPayload.documents
    ? candidatesPayload.documents[url] : null;
  if (name) {
    var link = el("a", "doc-link", "open stored document");
    link.setAttribute("href", "/api/documents/" + encodeURIComponent(name));
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener");
    line.appendChild(link);
    line.appendChild(document.createTextNode(" — " + url));
  } else {
    line.appendChild(document.createTextNode("document: " + (url || "none")));
  }
  return line;
}

function submitCandidateDecision(row, status, errEl) {
  errEl.textContent = "";
  fetch("/api/candidates/" + encodeURIComponent(row.candidate_id), {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({status: status})
  }).then(function (resp) {
    return resp.json().then(function (payload) {
      return {status: resp.status, payload: payload};
    });
  }).then(function (result) {
    if (result.status === 200) {
      /* Re-fetch rather than patching the cached row: the server derives
         every count from the store, so one GET is what keeps the queue's
         counts and its rows from ever disagreeing. */
      renderCandidates();
    } else {
      errEl.textContent = (result.payload && result.payload.error)
        ? result.payload.error : "decision failed (status " + result.status + ")";
    }
  }).catch(function () {
    errEl.textContent = "decision failed: network error";
  });
}

function buildCandidateRow(row) {
  var box = el("div", "candidate-row");
  var header = el("div", "candidate-row-header");
  header.appendChild(el("span", "candidate-role", row.role || "(no role)"));
  header.appendChild(el(
    "span", candidateStatusClass(row.status), row.status || "unknown"
  ));
  box.appendChild(header);

  var endpoints = el("div", "candidate-endpoints");
  endpoints.appendChild(el("strong", null, candidateEndpointText(row) || "(no subject)"));
  var connector = row.kind === "parent-child" ? " parent of " : " with ";
  endpoints.appendChild(document.createTextNode(connector));
  endpoints.appendChild(el("strong", null, candidateRelativeText(row) || "(no relative)"));
  if (row.marriage_year !== null && row.marriage_year !== undefined) {
    endpoints.appendChild(document.createTextNode(" — married " + row.marriage_year));
  }
  if (row.marriage_place) {
    endpoints.appendChild(document.createTextNode(" at " + row.marriage_place));
  }
  box.appendChild(endpoints);

  if (row.evidence_snippet) {
    box.appendChild(el("div", "candidate-evidence", row.evidence_snippet));
  } else {
    box.appendChild(el("div", "candidate-evidence hint", "no evidence text"));
  }
  box.appendChild(candidateDocumentCell(row));
  if (row.row_index !== null && row.row_index !== undefined) {
    box.appendChild(el("div", "fact-id", "row " + row.row_index));
  }

  var actions = el("div", "candidate-actions");
  var errEl = el("span", "candidate-err");
  ["accepted", "rejected"].forEach(function (status) {
    var active = row.status === status ? " active" : "";
    var button = actionButton(status, function () {
      submitCandidateDecision(row, status, errEl);
    }, "candidate-decision candidate-decision-" + status + active);
    button.setAttribute("aria-pressed", row.status === status ? "true" : "false");
    actions.appendChild(button);
  });
  actions.appendChild(errEl);
  box.appendChild(actions);
  return box;
}

function renderCandidatesList() {
  var listEl = document.getElementById("candidates-list");
  var countEl = document.getElementById("candidates-count");
  var emptyEl = document.getElementById("candidates-empty");
  var shownEl = document.getElementById("candidates-shown");
  listEl.textContent = "";
  countEl.textContent = "";
  shownEl.textContent = "";
  emptyEl.hidden = true;
  if (candidatesPayload === null) { return; }
  var counts = candidatesPayload.counts || {};
  var total = counts.total || 0;
  countEl.textContent = total + " candidate" + (total === 1 ? "" : "s")
    + " — " + (counts.pending || 0) + " pending, "
    + (counts.accepted || 0) + " accepted, "
    + (counts.rejected || 0) + " rejected";
  var groups = candidatesPayload.groups || [];
  if (!groups.length) {
    emptyEl.hidden = false;
    return;
  }
  groups.forEach(function (group) {
    var formatCounts = group.counts || {};
    listEl.appendChild(el(
      "div", "candidate-format",
      (group.format || "(unknown format)") + " (" + (formatCounts.total || 0) + ")"
    ));
    (group.kinds || []).forEach(function (kindGroup) {
      var kindCounts = kindGroup.counts || {};
      listEl.appendChild(el(
        "div", "candidate-kind",
        (kindGroup.kind || "(unknown kind)") + " (" + (kindCounts.total || 0) + ")"
      ));
      (kindGroup.candidates || []).forEach(function (row) {
        listEl.appendChild(buildCandidateRow(row));
      });
    });
  });
}

function renderCandidates() {
  var listEl = document.getElementById("candidates-list");
  var countEl = document.getElementById("candidates-count");
  var emptyEl = document.getElementById("candidates-empty");
  listEl.textContent = "";
  countEl.textContent = "";
  emptyEl.hidden = true;
  getJSON("/api/candidates").then(function (result) {
    if (result.status !== 200) {
      listEl.appendChild(el("p", "missing", "could not load candidates"));
      return;
    }
    candidatesPayload = result.payload || {counts: {}, groups: [], documents: {}};
    renderCandidatesList();
  }).catch(function () {
    listEl.appendChild(el("p", "missing", "could not load candidates"));
  });
}

/* Verdict summary tab (M019 S01 T02): a read-only rollup of review
   progress per fact kind.  The tab fetches /api/verdict-summary once and
   renders the three kind rows (person / relationship / marriage) plus the
   separate warning bucket; every number is a deep link into the Open facts
   tab pre-filtered to that kind + state (reusing M016's name/state filter
   plus the new kind filter).  Values reach the page through el()/
   textContent only -- the summary is a count rollup, not trusted markup. */

var SUMMARY_KINDS = ["person", "relationship", "marriage"];

/* The summary's state vocabulary (correct / incorrect / unsure / recall /
   still_open / cleared) maps onto the Open facts tab's state partition
   (open / recall / correct / incorrect / unsure / stale / cleared).
   correct, incorrect and unsure map to their own states -- /api/open
   carries each adjudicated or unsure fact's own verdict label -- so a
   summary number can select exactly the facts it counts.  still_open ->
   "open", recall -> "recall", cleared -> "cleared".  Since M049 S03 the
   summary's own correct/incorrect columns still list the judged facts in
   place via renderSummaryDrilldown; the map keeps the full vocabulary for
   every other caller. */
var SUMMARY_STATE_MAP = {
  correct: "correct",
  incorrect: "incorrect",
  unsure: "unsure",
  recall: "recall",
  still_open: "open",
  cleared: "cleared"
};

/* The last /api/verdict-summary payload's read-only judged list (polarity
   plus person identity for every resolved correct/incorrect fact), cached
   so the drill-down renders in place without a second fetch. */
var summaryJudgedFacts = [];

/* The drill-down currently open, as {kind, verdict}; a clear re-fetches the
   summary and reopens exactly this list so the count and its rows move
   together (quick task 16). */
var lastSummaryDrilldown = null;

/* M066/S04: the progress scope the summary tab counts when the shared
   filter names none, and the payload's name for the unscoped view.  The
   tab opens on the default closure scope (D203: the corpus is not a
   finishable denominator) and the scope label it renders always names the
   exact scope the numbers were counted in. */
var SUMMARY_DEFAULT_SCOPE = "blood-spouse-parents-closure";
var ALL_FACTS_SCOPE = "all-facts";

/* True once the reviewer picks a scope on the summary select: from then on
   an "All" choice means all facts rather than "no choice yet" (which is
   the default scope). */
var summaryScopeChosen = false;

/* The scope name a summary request carries: the shared filter value when
   one is set, otherwise the milestone's default on first load and the
   explicit all-facts value once the reviewer chose "All". */
function summaryRequestScope() {
  if (openExportType) { return openExportType; }
  return summaryScopeChosen ? ALL_FACTS_SCOPE : SUMMARY_DEFAULT_SCOPE;
}

/* Adopt the scope the server actually counted, so a drill-down from a
   summary number opens exactly the rows behind it (the payload names its
   scope; a defaulted request reports the default). */
function adoptSummaryScope(scope) {
  var wanted = (!scope || scope === ALL_FACTS_SCOPE) ? "" : scope;
  if (wanted === openExportType) { return; }
  openExportType = wanted;
  [openExportTypeSelect, summaryExportTypeSelect].forEach(function (select) {
    if (select && select.value !== openExportType) { select.value = openExportType; }
  });
}

/* M066/S04: the finish line, printed above the kind table with the scope it
   was counted in -- open + unsure = 0 (D203).  Warnings are a debug metric
   and never enter this number. */
function renderSummarySignal(payload) {
  var zone = document.getElementById("summary-signal");
  if (!zone) { return; }
  zone.textContent = "";
  var totals = payload.totals || {};
  var scope = payload.scope || ALL_FACTS_SCOPE;
  var scopeLabel = scope === ALL_FACTS_SCOPE ? "all facts" : scope;
  var open = (typeof totals.open === "number") ? totals.open : (totals.still_open || 0);
  var unsure = totals.unsure || 0;
  var remaining = (typeof totals.finish_signal === "number")
    ? totals.finish_signal : (open + unsure);
  var line = "scope: " + scopeLabel + " — finish line: open " + open +
    " + unsure " + unsure + " = " + remaining +
    (remaining === 0 ? " (finished)" : " remaining");
  if (typeof totals.people_done === "number" && typeof totals.people_total === "number") {
    line += " — " + totals.people_done + " of " + totals.people_total + " people done";
  }
  zone.textContent = line;
}

function renderVerdictSummary(reopenDrilldown) {
  var listEl = document.getElementById("summary-list");
  listEl.textContent = "";
  var drillEl = document.getElementById("summary-drilldown");
  if (drillEl) { drillEl.textContent = ""; }
  var url = "/api/verdict-summary";
  if (openExportType) {
    url += "?export_type=" + encodeURIComponent(openExportType);
  } else {
    url += "?export_type=" + encodeURIComponent(summaryRequestScope());
  }
  getJSON(url).then(function (result) {
    if (result.status !== 200) {
      listEl.appendChild(el("p", "missing", "could not load the verdict summary"));
      return;
    }
    var payload = result.payload || {};
    renderSummarySignal(payload);
    adoptSummaryScope(payload.scope);
    listEl.appendChild(buildSummaryTable(payload));
    if (reopenDrilldown) {
      renderSummaryDrilldown(reopenDrilldown.kind, reopenDrilldown.verdict);
    }
  }).catch(function () {
    listEl.appendChild(el("p", "missing", "could not load the verdict summary"));
  });
}

function buildSummaryTable(payload) {
  summaryJudgedFacts = payload.judged || [];
  var table = document.createElement("table");
  table.className = "summary-table";
  var head = document.createElement("tr");
  ["kind", "correct", "incorrect", "unsure", "recall", "still open", "cleared"].forEach(function (label) {
    head.appendChild(el("th", null, label));
  });
  table.appendChild(head);
  var kinds = payload.kinds || {};
  SUMMARY_KINDS.forEach(function (kind) {
    var row = kinds[kind] || {correct: 0, incorrect: 0, unsure: 0, recall: 0, still_open: 0, cleared: 0};
    var tr = document.createElement("tr");
    tr.appendChild(el("th", null, kind));
    tr.appendChild(summaryCell(kind, "correct", row.correct));
    tr.appendChild(summaryCell(kind, "incorrect", row.incorrect));
    tr.appendChild(summaryCell(kind, "unsure", row.unsure));
    tr.appendChild(summaryCell(kind, "recall", row.recall));
    tr.appendChild(summaryCell(kind, "still_open", row.still_open));
    tr.appendChild(summaryCell(kind, "cleared", row.cleared));
    table.appendChild(tr);
  });
  /* The warning bucket has no unsure/recall/cleared: those columns stay "—". */
  var warning = payload.warning || {correct: 0, incorrect: 0, still_open: 0};
  var wtr = document.createElement("tr");
  wtr.appendChild(el("th", null, "warning"));
  wtr.appendChild(summaryCell("warning", "correct", warning.correct));
  wtr.appendChild(summaryCell("warning", "incorrect", warning.incorrect));
  wtr.appendChild(el("td", null, "—"));
  wtr.appendChild(el("td", null, "—"));
  wtr.appendChild(summaryCell("warning", "still_open", warning.still_open));
  wtr.appendChild(el("td", null, "—"));
  table.appendChild(wtr);
  return table;
}

function summaryCell(kind, state, value) {
  var td = el("td");
  var num = (value === undefined || value === null) ? "0" : String(value);
  td.appendChild(actionButton(num, function () {
    if (state === "correct" || state === "incorrect") {
      /* The adjudicated facts behind this count, listed in place; the
         Facts tab's correct/incorrect chips remain the filter path. */
      renderSummaryDrilldown(kind, state);
    } else {
      openFactKindState(kind, SUMMARY_STATE_MAP[state]);
    }
  }, "summary-link"));
  return td;
}

/* The deep link: switch to the Open facts tab and pre-filter to exactly
   one kind + one state (clearing the name box and any prior selections),
   so the summary number lands on its matching rows.  Reuses M016's filter
   state (openNameQuery / openStateSelection) plus the kind selection. */
function openFactKindState(kind, state) {
  openNameQuery = "";
  var searchBox = document.getElementById("open-search");
  if (searchBox) { searchBox.value = ""; }
  openKindSelection = {};
  openKindSelection[kind] = true;
  openStateSelection = {};
  openStateSelection[state] = true;
  /* M022 S03 (R079): the summary deep-link is a navigation (not an
     in-place filter tweak), so it pushes a history entry whose snapshot
     carries the just-set kind + state; back returns to the summary. */
  navigateTab("open", "push");
}

/* The verdict-summary drill-down: a correct/incorrect count lists exactly
   the facts it counts directly below the summary, each with its person
   link, verdict badge and (where the fact carries one) field = value.
   Data-derived strings go through el()/textContent only -- never markup. */
function renderSummaryDrilldown(kind, verdict) {
  var zone = document.getElementById("summary-drilldown");
  if (!zone) { return; }
  lastSummaryDrilldown = {kind: kind, verdict: verdict};
  zone.textContent = "";
  var matches = [];
  for (var i = 0; i < summaryJudgedFacts.length; i += 1) {
    var candidate = summaryJudgedFacts[i];
    if (candidate && candidate.kind === kind && candidate.verdict === verdict) {
      matches.push(candidate);
    }
  }
  var heading = el("div", "open-header");
  heading.appendChild(el("strong", null, matches.length + " " + verdict + " " + kind + (matches.length === 1 ? " fact" : " facts")));
  zone.appendChild(heading);
  if (!matches.length) {
    zone.appendChild(el("p", "missing", "no judged " + kind + " facts with a " + verdict + " verdict"));
    return;
  }
  for (var j = 0; j < matches.length; j += 1) {
    var fact = matches[j];
    var box = el("div", "open-row");
    var header = el("div", "open-row-header");
    header.appendChild(personLink(fact.person_id, fact.person_name || fact.person_id, "person-link"));
    if (fact.person_b_id) {
      header.appendChild(el("span", "open-kind", "\u2194"));
      header.appendChild(personLink(fact.person_b_id, fact.person_b_name || fact.person_b_id, "person-link"));
    }
    header.appendChild(el("span", "open-kind", fact.kind || ""));
    header.appendChild(el("span", "badge badge-" + fact.verdict, fact.verdict));
    /* A stale record still counts, but its fact_id is no longer a fact of
       this session: DELETE /api/verdicts would answer 400, so the row is
       read-only -- the same shape the Facts tab's stale rows use. */
    if (fact.stale) { header.appendChild(el("span", "badge badge-stale", "stale")); }
    if (fact.fact_id) { header.appendChild(el("span", "open-fact-id", fact.fact_id)); }
    box.appendChild(header);
    if (fact.field) {
      var line = el("div", "open-fact-id", "");
      line.appendChild(document.createTextNode(fact.field));
      if (fact.value !== undefined && fact.value !== null) {
        line.appendChild(document.createTextNode(" = "));
        line.appendChild(document.createTextNode(String(fact.value)));
      }
      box.appendChild(line);
    }
    if (fact.fact_id) {
      var errSpan = el("span", "verdict-err", "");
      var actions = el("div", "open-actions");
      /* A helper call, not an inline closure: the loop's ``var fact`` is
         function-scoped, so an inline closure would clear the last row.
         A stale record is clearable too (the sidecar still holds it), so
         its action says so explicitly. */
      actions.appendChild(summaryClearButton(
        fact, errSpan, fact.stale ? "clear stale" : "clear"
      ));
      box.appendChild(actions);
      box.appendChild(errSpan);
    }
    zone.appendChild(box);
  }
}

/* Clear one judged fact from the summary.  The DELETE route derives the
   record's person/kind and appends the tombstone; on success the local
   verdict cache (Discovery aggregates) is updated and the summary is
   re-fetched with the same drill-down open, so the count, the chips and
   the rows all reflect the fresh sidecar state.  The export-scope filter
   is part of serializeState/current fetch and is not disturbed. */
function clearSummaryVerdict(fact, errSpan) {
  deleteJSON("/api/verdicts/" + encodeURIComponent(fact.fact_id), errSpan, function () {
    delete verdicts[fact.fact_id];
    if (onVerdictChange) { onVerdictChange(); }
    renderVerdictSummary(lastSummaryDrilldown);
  });
}

function summaryClearButton(fact, errSpan, label) {
  return actionButton(label || "clear", function () {
    clearSummaryVerdict(fact, errSpan);
  }, "verdict-btn v-clear");
}

/* Discovery timeline graph (M020 S01 T02): the whole corpus drawn in the
   search's discovery order on a scrollable/zoomable canvas.  Nodes are
   people positioned left-to-right in discovery order (P0..Pn); edges
   join related people; each node carries a depth_discovered badge and an
   aggregate of its facts' verdicts (derived live from the verdicts map,
   never stored); expanding a node reveals its facts with inline
   correct/incorrect controls wired to /api/verdicts. */

var timelineCache = null;
var timelineExpanded = {};
var discoveryZoom = 1;
var DISCOVERY_DRAG_THRESHOLD = 4;  // px of movement before a drag becomes a pan (vs a click)
var DISCOVERY_MIN_ZOOM = 0.25;     // the zoom floor, matching the button cap
var DISCOVERY_MAX_ZOOM = 3;        // the zoom ceiling, matching the button cap
/* The reviewer's view of the graph: zoom plus scroll position, persisted
   so a tab switch away and back restores the same orientation instead of
   snapping back to a fresh fit.  zoom === null means "never fitted". */
var discoveryView = { zoom: null, scrollLeft: 0, scrollTop: 0 };
var discoveryDrag = null;          // active drag-pan state, or null when idle
var suppressDiscoveryClick = false; // swallow only the click generated by a real pan
var TIMELINE_NODE_WIDTH = 180;
var TIMELINE_NODE_GAP = 48;
var TIMELINE_TIER_GAP = 140;      // vertical spacing between adjacent generation tiers
var TIMELINE_UNPLACED_GAP = 80;   // extra separation above the unplaced bottom tier
var TIMELINE_TIER_TOP = 20;       // top padding before the highest tier

/* The vertical span is derived once per render by timelineStageHeight
   and shared with timelineGenerationY so a generation maps to a stable
   y.  Generation 0 (the subject) is the reference: ancestors (positive)
   sit above it, descendants (negative) below it, and a missing generation
   (no relationship path back to the subject) falls to a separated bottom
   tier. */
var timelineTopGeneration = 0;
var timelineBottomGeneration = 0;
var timelineHasUnplaced = false;

function timelineX(index) {
  return index * (TIMELINE_NODE_WIDTH + TIMELINE_NODE_GAP);
}

function timelineGenerationY(generation) {
  /* Map a signed generation offset to a y coordinate.  Positive
     generations are ancestors (above), 0 is the subject (vertical
     center), negative generations are descendants (below).  A
     null/undefined generation has no path back to the subject and sits
     in a separated bottom tier, below every numbered tier. */
  if (generation === null || generation === undefined) {
    var numberedRows = timelineTopGeneration - timelineBottomGeneration + 1;
    return TIMELINE_TIER_TOP + numberedRows * TIMELINE_TIER_GAP + TIMELINE_UNPLACED_GAP;
  }
  return TIMELINE_TIER_TOP + (timelineTopGeneration - generation) * TIMELINE_TIER_GAP;
}

function timelineStageHeight(people) {
  /* Compute the total stage height from the people's generations: the
     span of numbered tiers (highest ancestor down to lowest descendant)
     plus a separated unplaced tier when any person lacks a generation.
     Records the span on the module-level anchors timelineGenerationY
     reads, so node tops and the stage height always agree. */
  var gens = [];
  var hasUnplaced = false;
  (people || []).forEach(function (p) {
    var g = p.generation;
    if (g === null || g === undefined) { hasUnplaced = true; }
    else { gens.push(g); }
  });
  var topGen = gens.length ? Math.max.apply(null, gens) : 0;
  var bottomGen = gens.length ? Math.min.apply(null, gens) : 0;
  timelineTopGeneration = topGen;
  timelineBottomGeneration = bottomGen;
  timelineHasUnplaced = hasUnplaced;
  var rows = topGen - bottomGen + 1;
  var height = TIMELINE_TIER_TOP + rows * TIMELINE_TIER_GAP;
  if (hasUnplaced) { height += TIMELINE_UNPLACED_GAP + TIMELINE_TIER_GAP; }
  return height;
}

function renderDiscovery() {
  var stageEl = document.getElementById("discovery-stage");
  stageEl.textContent = "";
  getJSON("/api/timeline").then(function (result) {
    if (result.status !== 200) {
      stageEl.appendChild(el("p", "missing", "could not load the discovery timeline"));
      return;
    }
    timelineCache = result.payload || {};
    renderTimelineGraph();
  }).catch(function () {
    stageEl.appendChild(el("p", "missing", "could not load the discovery timeline"));
  });
}

function renderTimelineGraph() {
  var stageEl = document.getElementById("discovery-stage");
  var shownEl = document.getElementById("discovery-shown");
  stageEl.textContent = "";
  if (timelineCache === null) { return; }
  var people = timelineCache.people || [];
  var relationships = timelineCache.relationships || [];
  if (shownEl) { shownEl.textContent = people.length + " people"; }

  var stageWidth = Math.max(1, people.length) * (TIMELINE_NODE_WIDTH + TIMELINE_NODE_GAP);
  var stageHeight = timelineStageHeight(people);
  stageEl.style.width = stageWidth + "px";
  stageEl.style.height = stageHeight + "px";

  // Edge layer: a canvas sized to the stage and drawn behind the nodes.
  var canvas = document.createElement("canvas");
  canvas.className = "discovery-edges";
  canvas.width = stageWidth;
  canvas.height = stageHeight;
  canvas.style.width = stageWidth + "px";
  canvas.style.height = stageHeight + "px";
  stageEl.appendChild(canvas);

  var indexById = {};
  people.forEach(function (person, i) { indexById[person.id] = i; });

  var ctx = canvas.getContext("2d");
  ctx.strokeStyle = "#b9a98a";
  ctx.lineWidth = 1.5;
  relationships.forEach(function (rel) {
    var ia = indexById[rel.person_a];
    var ib = indexById[rel.person_b];
    if (ia === undefined || ib === undefined) { return; }
    var xa = timelineX(ia) + TIMELINE_NODE_WIDTH / 2;
    var xb = timelineX(ib) + TIMELINE_NODE_WIDTH / 2;
    var ya = timelineGenerationY(people[ia].generation) + 20;
    var yb = timelineGenerationY(people[ib].generation) + 20;
    ctx.beginPath();
    ctx.moveTo(xa, ya);
    if (rel.type === "parent-child") {
      // A generation change: route vertically between tiers, then across.
      ctx.lineTo(xa, yb);
      ctx.lineTo(xb, yb);
    } else {
      // Spouse/sibling stay within one generation: a horizontal join.
      ctx.lineTo(xb, yb);
    }
    ctx.stroke();
  });

  // Node layer: one node per person, in discovery order.
  people.forEach(function (person, i) {
    stageEl.appendChild(buildTimelineNode(person, i));
  });

  renderTimelineAggregates();

  // Fit the width on the first render, or restore the prior pan/zoom on a
  // re-render (a tab switch), so the reviewer's orientation survives.
  if (discoveryView.zoom === null) {
    fitDiscoveryWidth();
  } else {
    restoreDiscoveryView();
  }
}

function buildTimelineNode(person, index) {
  var node = el("div", "timeline-node");
  node.style.left = timelineX(index) + "px";
  node.style.top = timelineGenerationY(person.generation) + "px";

  var header = el("div", "timeline-node-header");
  var chevron = el("span", "timeline-chevron");
  header.appendChild(chevron);
  var name = el("a", "timeline-node-name", person.name || person.id);
  name.setAttribute("href", "?tab=people&person=" + encodeURIComponent(person.id));
  header.appendChild(name);
  var depth = (person.depth_discovered === null || person.depth_discovered === undefined)
    ? "\u2014" : person.depth_discovered;
  header.appendChild(el("span", "timeline-depth", "depth " + depth));
  node.appendChild(header);

  var agg = el("div", "timeline-aggregate", "");
  agg.setAttribute("data-person-id", person.id);
  node.appendChild(agg);

  // Inline fact expansion: clicking the node body (chip) toggles its
  // facts box in place; the name is a separate link target that navigates
  // to the full person view.  Expansion is sticky per person id, so it
  // survives re-renders (verdict re-derives and tab switches).
  var factsBox = el("div", "timeline-facts");
  (person.facts || []).forEach(function (fact) {
    factsBox.appendChild(buildTimelineFact(person, fact));
  });
  factsBox.appendChild(buildTimelineFamily(person));
  node.appendChild(factsBox);

  var expanded = !!timelineExpanded[person.id];
  factsBox.style.display = expanded ? "block" : "none";
  chevron.textContent = expanded ? "\u25be" : "\u25b8";

  name.addEventListener("click", function (ev) {
    ev.preventDefault();
    ev.stopPropagation();
    openPerson(person.id);
  });

  // The facts box holds its own verdict controls; clicks there must not
  // collapse the node, so it swallows the event before it reaches the
  // node's toggle handler.
  factsBox.addEventListener("click", function (ev) {
    ev.stopPropagation();
  });

  node.addEventListener("click", function () {
    timelineExpanded[person.id] = !timelineExpanded[person.id];
    var open = !!timelineExpanded[person.id];
    factsBox.style.display = open ? "block" : "none";
    chevron.textContent = open ? "\u25be" : "\u25b8";
    routeDiscovery();
  });

  return node;
}

function buildTimelineFact(person, fact) {
  var box = el("div", "timeline-fact");
  var line = el("div", "timeline-fact-line");
  line.appendChild(el("strong", null, fact.field || "field"));
  line.appendChild(document.createTextNode(
    ": " + (fact.value === undefined || fact.value === null ? "" : fact.value)
  ));
  if (fact.reviewed) { line.appendChild(reviewedBadge(fact.reviewed)); }
  box.appendChild(line);
  box.appendChild(timelineFactVerdictControl(person, fact));
  return box;
}

function timelineFactVerdictControl(person, fact) {
  var cell = el("div", "verdict-cell timeline-verdict");
  if (!fact.fact_id) {
    cell.appendChild(el("span", "note", "no fact_id"));
    return cell;
  }
  fillVerdictCell(cell, fact.fact_id, person.id, "person");
  return cell;
}

/* A family member's display name: the recorded name, or an honest
   "(unnamed) P<id>" fallback when the edge carries no name (INV-03 shape
   -- the gap is visible, never silent). */
function timelineFamilyDisplayName(edge) {
  return edge.name ? edge.name : "(unnamed) " + edge.id;
}

/* The four family buckets (parents / children / spouses / siblings) shown
   inside an expanded Discovery node, mirroring the person page's family
   section.  Rows are sorted by casefolded display name (so unnamed members
   sort on their P<id> suffix); each member is a clickable person-link that
   jumps to the person, plus a relationship verdict control wired to the
   edge's fact_id.  A person with no family edges in any bucket shows an
   explicit "no family discovered" note. */
function buildTimelineFamily(person) {
  var box = el("div", "timeline-family");
  var family = person.family || {};
  var buckets = ["parents", "children", "spouses", "siblings"];
  var total = 0;
  buckets.forEach(function (bucket) {
    total += (family[bucket] || []).length;
  });
  if (total === 0) {
    box.appendChild(el("div", "timeline-family-empty hint", "no family discovered"));
    return box;
  }
  buckets.forEach(function (bucket) {
    var edges = (family[bucket] || []).slice().sort(function (a, b) {
      var na = timelineFamilyDisplayName(a).toLowerCase();
      var nb = timelineFamilyDisplayName(b).toLowerCase();
      if (na < nb) { return -1; }
      if (na > nb) { return 1; }
      return 0;
    });
    var bucketBox = el("div", "timeline-family-bucket");
    bucketBox.appendChild(el("div", "timeline-family-label", bucket));
    if (!edges.length) {
      bucketBox.appendChild(el("div", "timeline-family-empty hint", "none"));
    } else {
      edges.forEach(function (edge) {
        bucketBox.appendChild(buildTimelineFamilyRow(person, edge, bucket));
      });
    }
    box.appendChild(bucketBox);
  });
  return box;
}

function buildTimelineFamilyRow(person, edge, bucket) {
  var row = el("div", "timeline-family-row");
  row.appendChild(personLink(edge.id, timelineFamilyDisplayName(edge), "person-link"));
  row.appendChild(relationshipVerdictControl(edge.fact_id, person.id, "relationship"));
  if (bucket === "spouses") {
    var marriageFacts = edge.marriage_facts || [];
    if (!marriageFacts.length) {
      row.appendChild(el("div", "timeline-family-empty hint", "no recorded marriage facts"));
    } else {
      marriageFacts.forEach(function (mf) {
        row.appendChild(buildTimelineMarriageFact(person, mf));
      });
    }
  }
  return row;
}

/* One recorded marriage field (marriage_year, marriage_place, ...) inside
   a spouse row, mirroring the Relationships tab's marriage couple rows:
   field name, value, evidence text, and a per-field marriage verdict
   control wired to the field's own fact_id. */
function buildTimelineMarriageFact(person, mf) {
  var box = el("div", "timeline-marriage-fact");
  var line = el("div", "timeline-marriage-fact-line");
  line.appendChild(el("strong", null, mf.field || "field"));
  if (mf.value !== undefined && mf.value !== null && mf.value !== "") {
    line.appendChild(document.createTextNode(" = " + mf.value));
  }
  if (mf.evidence_text) {
    line.appendChild(document.createTextNode(" \u2014 " + mf.evidence_text));
  }
  box.appendChild(line);
  box.appendChild(relationshipVerdictControl(mf.fact_id, person.id, "marriage"));
  return box;
}

/* The person-node aggregate: the correct / incorrect / open counts of its
   facts' current verdicts -- plus every family-edge and marriage-fact
   verdict across the node's four family buckets -- derived live from the
   single verdicts map, never stored, never baked into the payload. */
function timelineAggregateFor(person) {
  var correct = 0, incorrect = 0, open = 0;
  function tally(factId) {
    if (!factId) { return; }  /* a missing/absent fact_id is skipped, never counted */
    var v = verdicts[factId];
    if (!v) { open += 1; }
    else if (v.verdict === "correct") { correct += 1; }
    else if (v.verdict === "incorrect") { incorrect += 1; }
    else { open += 1; }
  }
  (person.facts || []).forEach(function (fact) { tally(fact.fact_id); });
  var family = person.family || {};
  ["parents", "children", "spouses", "siblings"].forEach(function (bucket) {
    (family[bucket] || []).forEach(function (edge) {
      tally(edge.fact_id);
      (edge.marriage_facts || []).forEach(function (mf) { tally(mf.fact_id); });
    });
  });
  return { correct: correct, incorrect: incorrect, open: open };
}

function renderTimelineAggregates() {
  if (timelineCache === null) { return; }
  (timelineCache.people || []).forEach(function (person) {
    var aggEl = document.querySelector('.timeline-aggregate[data-person-id="' + person.id + '"]');
    if (!aggEl) { return; }
    var a = timelineAggregateFor(person);
    aggEl.textContent = a.correct + " correct \u00b7 " + a.incorrect + " incorrect \u00b7 " + a.open + " open";
  });
}

/* Register the aggregate re-deriver so inline verdict writes on the
   Discovery tab refresh each node's correct/incorrect/open counts in
   place (a no-op when the timeline is not rendered). */
onVerdictChange = renderTimelineAggregates;

/* Zoom + pan: scale the whole stage (nodes + edges together) so the
   whole-corpus graph can be read at a glance or inspected in detail.
   Zoom is bounded 0.25x-3x (the button cap), anchored to the pointer on
   the wheel and left in place on the buttons, and drag-to-pan moves the
   canvas scroll position past a small movement threshold so name/chip
   clicks on a node still fire.  The view (zoom + scroll) is persisted in
   discoveryView and re-applied on every re-render. */

function setDiscoveryZoom(newZoom) {
  /* Clamp and apply an absolute zoom, then persist it.  Returns the
     clamped value.  Shared by the buttons, wheel, and fit-width so the
     label always reflects the current zoom. */
  newZoom = Math.max(DISCOVERY_MIN_ZOOM, Math.min(DISCOVERY_MAX_ZOOM, newZoom));
  discoveryZoom = newZoom;
  discoveryView.zoom = newZoom;
  document.getElementById("discovery-stage").style.transform = "scale(" + newZoom + ")";
  document.getElementById("discovery-zoom-label").textContent = Math.round(newZoom * 100) + "%";
  return newZoom;
}

function applyDiscoveryZoom(factor, anchorX, anchorY) {
  /* Zoom to a new absolute factor, keeping the content point under the
     anchor fixed: the scroll is rescaled by the zoom ratio so the cursor
     stays over the same content.  With no anchor (button zoom), the
     scroll is left in place. */
  var canvas = document.getElementById("discovery-canvas");
  var oldZoom = discoveryZoom;
  var newZoom = setDiscoveryZoom(factor);
  var ratio = newZoom / oldZoom;
  if (anchorX !== undefined && anchorY !== undefined) {
    canvas.scrollLeft = (canvas.scrollLeft + anchorX) * ratio - anchorX;
    canvas.scrollTop = (canvas.scrollTop + anchorY) * ratio - anchorY;
  }
  discoveryView.scrollLeft = canvas.scrollLeft;
  discoveryView.scrollTop = canvas.scrollTop;
}

function fitDiscoveryWidth() {
  /* Set the zoom so the stage's full horizontal extent fits the canvas
     viewport width (clamped to the zoom bounds), applied on first render. */
  var canvas = document.getElementById("discovery-canvas");
  var stage = document.getElementById("discovery-stage");
  var stageWidth = stage.offsetWidth || 1;
  applyDiscoveryZoom(canvas.clientWidth / stageWidth, 0, 0);
}

function restoreDiscoveryView() {
  /* Re-apply the persisted zoom and scroll after a re-render, so a tab
     switch away and back lands on the same pan/zoom. */
  setDiscoveryZoom(discoveryView.zoom);
  document.getElementById("discovery-canvas").scrollLeft = discoveryView.scrollLeft;
  document.getElementById("discovery-canvas").scrollTop = discoveryView.scrollTop;
}

document.getElementById("discovery-zoom-in").addEventListener("click", function () {
  applyDiscoveryZoom(discoveryZoom + 0.25);
  routeDiscovery();
});
document.getElementById("discovery-zoom-out").addEventListener("click", function () {
  applyDiscoveryZoom(discoveryZoom - 0.25);
  routeDiscovery();
});

/* Drag-to-pan: a mousedown records the start; a mousemove that travels
   past DISCOVERY_DRAG_THRESHOLD switches into pan mode and shifts the
   canvas scroll by the drag delta.  Movement under the threshold leaves
   the pointer alone, so node name/chip clicks still reach their handlers
   (S01's click handlers are untouched).  The drag ends on mouseup or
   mouseleave. */
document.getElementById("discovery-canvas").addEventListener("mousedown", function (ev) {
  if (ev.button !== 0) { return; }
  suppressDiscoveryClick = false;
  var canvas = document.getElementById("discovery-canvas");
  discoveryDrag = {
    startX: ev.clientX,
    startY: ev.clientY,
    startScrollLeft: canvas.scrollLeft,
    startScrollTop: canvas.scrollTop,
    panning: false
  };
});

document.getElementById("discovery-canvas").addEventListener("mousemove", function (ev) {
  if (!discoveryDrag) { return; }
  var canvas = document.getElementById("discovery-canvas");
  var dx = ev.clientX - discoveryDrag.startX;
  var dy = ev.clientY - discoveryDrag.startY;
  if (!discoveryDrag.panning) {
    if (Math.abs(dx) < DISCOVERY_DRAG_THRESHOLD && Math.abs(dy) < DISCOVERY_DRAG_THRESHOLD) {
      return;
    }
    discoveryDrag.panning = true;
  }
  canvas.scrollLeft = discoveryDrag.startScrollLeft - dx;
  canvas.scrollTop = discoveryDrag.startScrollTop - dy;
  discoveryView.scrollLeft = canvas.scrollLeft;
  discoveryView.scrollTop = canvas.scrollTop;
  routeDiscovery();
});

function endDiscoveryDrag() {
  if (discoveryDrag && discoveryDrag.panning) {
    suppressDiscoveryClick = true;
  }
  discoveryDrag = null;
}

document.getElementById("discovery-canvas").addEventListener("mouseup", endDiscoveryDrag);
document.getElementById("discovery-canvas").addEventListener("mouseleave", endDiscoveryDrag);

/* Browsers synthesize click after mouseup even when the pointer panned.
   Capture and consume exactly that click before a node name/chip sees it.
   The next ordinary mousedown rearms normal S01 name/chip activation. */
document.getElementById("discovery-canvas").addEventListener("click", function (ev) {
  if (!suppressDiscoveryClick) { return; }
  suppressDiscoveryClick = false;
  ev.preventDefault();
  ev.stopPropagation();
}, true);

/* Pointer-anchored wheel zoom: scroll up zooms in, down zooms out, with
   the point under the cursor held fixed.  passive:false lets us cancel
   the default page scroll so the wheel drives zoom instead. */
document.getElementById("discovery-canvas").addEventListener("wheel", function (ev) {
  ev.preventDefault();
  var canvas = document.getElementById("discovery-canvas");
  var rect = canvas.getBoundingClientRect();
  var anchorX = ev.clientX - rect.left;
  var anchorY = ev.clientY - rect.top;
  var factor = (ev.deltaY < 0) ? discoveryZoom * 1.15 : discoveryZoom / 1.15;
  applyDiscoveryZoom(factor, anchorX, anchorY);
  routeDiscovery();
}, { passive: false });

/* Boot routing (R079): parse and validate the URL snapshot up front so a
   bad tab shows its visible note before any data lands, then stash it.
   The snapshot is applied once the people list resolves (see the
   /api/people callback below) so showPerson/renderPeople run against the
   real list -- a routed person's selected-row highlight then renders in
   its first paint instead of flashing an empty "no people" list. */
var bootState = null;
(function bootTabRoute() {
  var state = parseState();
  var tab = state.tab || "people";
  if (KNOWN_TABS.indexOf(tab) === -1) {
    showRouteNote("unknown tab \"" + tab + "\" — showing People instead");
    state.tab = "people";
  } else {
    state.tab = tab;
  }
  bootState = state;
})();

/* Boot: the header from /api/session, the list from /api/people, and the
   persisted verdicts from /api/verdicts -- the three requests the shell
   makes on its own; everything after that is one request per click. */
getJSON("/api/session").then(function (result) {
  if (result.status === 200) { renderSession(result.payload); }
  else { renderSessionError(result.payload); }
}).catch(function () { renderSessionError(null); });

loadPeople(function () {
  /* Apply the routed snapshot now that the people list is in place, so a
     routed person's highlight renders on the first paint (showPerson
     re-renders the list through the same path back/forward uses).
     loadPeople already replaced a failed fetch with its honest error, and
     the routed tab/person/Discovery state still restores. */
  applyState(bootState);
});

getJSON("/api/verdicts").then(function (result) {
  if (result.status === 200) {
    verdicts = result.payload || {};
    // A Discovery tab already open before verdicts resolved gets its
    // aggregate badges re-derived now (a no-op when the graph is absent).
    renderTimelineAggregates();
  }
}).catch(function () {});

getJSON("/api/recalls").then(function (result) {
  if (result.status === 200) {
    recalls = result.payload || {};
    refreshRecallSection();
  }
}).catch(function () {});
</script>
</body>
</html>
"""