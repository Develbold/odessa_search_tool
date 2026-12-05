"""Self-contained review export (R036): a machine-readable index of every
derived fact with its provenance, plus the raw response text of every
document the crawl processed, written under --output-dir as
``<base>_review.json`` plus one stdlib-JSON file per document in
``<base>_review_documents/``, and (when review_graphs_dir is supplied)
one per-person immediate-family SVG in ``<base>_review_graphs/``.  The CLI
passes ``None``: a normal run writes no graph store and the review explorer
renders each family on demand from the index.  The explicit store path
remains for tools/tests that want static SVGs ahead of time.

The export is a pure function of (graph, document_texts, snippet_texts,
paths, config): it reads no cache, touches no network, holds no module
state, so a fresh checkout with zero .odessa_cache access and zero
network can serve the complete review session from the output directory
alone. That self-containment is deliberate (R036): .odessa_cache is
gitignored, absent in worktrees, and cache_store's on-disk format is
versioned and free to change -- the review session must not depend on any
of it. The serialized index carries no cache paths (pinned by test), and
the only paths it names are relative to the index's own directory (the
documents dir by name, the graphs dir by bare name, each document by its
store filename, each graph by its person-id filename).

The one state it touches is its OWN store: the graphs step reads and
rewrites the content-hash sidecar M011/S01 T03 added inside the
review_graphs_dir the export already owns (_content_hashes.json), which
makes a warm re-export render only families whose content changed. The
sidecar is part of the store, not a cache -- R036 self-containment holds
unchanged (.odessa_cache is still never touched, and the sidecar names
no path at all). The sidecar's hashes record family CONTENT, not the
renderer version: the byte-deterministic renderer makes
hash(family content) determine the SVG bytes, so an unchanged hash plus
the file it was recorded for means a re-render would be byte-identical
and skipping it is observationally silent. When the renderer's output
bytes change for the same content, the sidecar's schema must be bumped
(every recorded hash is then treated as stale and every store
re-renders). Person ids are per-run sequential, and a mismatched hash
only ever causes a re-render, never a stale serve: the skip is sound
across id shifts because hash(family content) determines the SVG bytes.

Graphs store (when review_graphs_dir is not None):

- review_graphs_dir.mkdir(parents=True, exist_ok=True): an unwritable dir
  raises loudly, mirroring documents_dir.
- Every person in sorted order gets an honest entry in its index person
  object ("graph": {"file": "<id>.svg", "reason": null} on success, or
  {"file": null, "reason": "no-family-edges"/"render-failed"} on absence).
- One shared incident pass over the relationships (_ImmediateFamilyIndex,
  M011 T02) builds every per-person family and the endpoint set -- the
  graph is never walked per rendered person; the render seam
  (_render_person_svg_from_flat) is called only for people who appear in
  at least one relationship, and unlinked people get reason
  "no-family-edges" without a render call or a file.
- A content-hash render skip (M011 T03, D082) covers the warm re-run:
  each family-edged person's family content is hashed and compared
  against the store's own sidecar (_content_hashes.json, written only
  when at least one person rendered); a matching hash plus the matching
  file on disk skips the render and writes exactly the index entry a
  successful render does (counted as "unchanged" in the summary's
  additive top-level graphs_rendered/graphs_unchanged keys). A
  missing, unparsable, or wrong-schema sidecar degrades to a full
  render with exactly one INFO log line, never an exception. A render
  failure still degrades to reason "render-failed" and never aborts
  the export; the renderer already logged the warning, and the sidecar
  keeps the person's previous entry (if any).
- Each SVG is the deterministic generational layout (parents top, the
  subject centered with siblings flanking, the spouse heading the
  children's row) with every node a live hyperlink to the explorer's
  person page -- the clickable M008 store; the pre-M008 PNG renderer is
  retired from this step (see graph_export.render_person_svg).
- When review_graphs_dir is None (step skipped), the index carries NO
  graphs_dir key and NO per-person graph keys -- byte-shape identical to
  pre-M007 exports.
- Graph filenames follow PERSON_GRAPH_FILENAME_RE (P<n>.svg), the shared
  write/serve contract handed to the explorer's serve route (pre-M008
  stores wrote P<n>.png and keep serving through the same route).

R036 self-containment: graphs_dir in the index is the bare directory name
(no absolute path), matching the documents_dir convention.

Linked-GEDCOM membership (S03): when the run also wrote the linked GEDCOM
(graph.connected_people of the subject), every person entry carries
``linked_gedcom``: <bool> -- True and False alike, so the reviewer sees
who the linked export drops, never silence. A review-only export (no
linked GEDCOM was written) stamps nothing: the field is absent and the
index stays byte-identical to the pre-S03 shape.

Honesty rules, mirroring the GEDCOM exporter's R017 handling:

- provenance is never fabricated: a fact whose winning value arrived
  without a FactSource exports null document_url/evidence_text/document
  (honest absence);
- empty evidence text exports as "" (a visible gap, the same rule as the
  GEDCOM exporter's empty TEXT line), never a guessed row;
- a cited URL with no held text is a visible kind=absent index entry with
  no file, never a silent omission;
- whole-response storage is honest: both the index and each document file
  carry truncated / stored_chars / full_chars, and the writer always
  stores the complete response -- truncated: false with
  stored_chars == full_chars, the document's true length. Old capped
  exports (written before the truncation mechanism was removed) keep
  their honest truncated: true markers, which every reader tolerates.

fact-id contract (S03 verdicts and S04 replay key on these; ids are
stable within one export, which is what S02/S03 need -- cross-export
replay matching is S04's concern):

- person fact:    "{person_id}/{field}"                  e.g. "P3/birth_year"
- relationship:   "rel/{type}/{person_a}/{person_b}/" + first 12 hex chars of
                  sha1(document_url + "|" + pattern_name)
- marriage field: "marriage/{a}/{b}/{field}", with a, b the sorted pair
- warning:        "warn/{person_id}/" + first 12 hex chars of
                  sha1(person_id + "\\0" + note text) -- one per INV-03
                  note the crawler recorded for the person (a withheld
                  or flagged judgment), labelable correct/incorrect in
                  the explorer like any derived fact

M048/S04 (D151) adds an additive ``stable_fact_id`` beside every one of
those facts, identical in shape but with every embedded person id
replaced by the path-independent ``stable_id`` and (for warnings) the
digest re-keyed on that stable id.  ``fact_id`` keeps embedding P<n> and
stays the in-run handle (D150); consumers that need a cross-crawl
identity read ``stable_fact_id`` and treat ``fact_id`` as before.

Schema 2 -- fact-level statement provenance (M065/S02, D193): the index
keeps ``facts`` exactly as it was (one derived WINNING value per field,
with that winner's citation) and adds a per-person ``statements`` list
beside it.  One entry per distinct ``(field, value, document_url)``
claim the crawl read, in arrival order, carrying the raw stated text
(never a normalized scalar), the documents-store filename for the citing
document (or None -- honest absence, the same rule facts use), the
in-run ``statement_id`` and cross-crawl ``stable_id``, a ``winner`` bool
naming the one statement whose value supplied that field's derived
scalar, and the matched evidence rows (``evidence_text``/``note``).  The
list is always present, empty for a person with no statements, so a
reader never has to distinguish "absent key" from "no claims".  Nothing
else moves: ``_VITAL_FIELDS``, the facts assembly, ``_cited_urls``, the
documents store and the marriage/relationship entries are untouched, so
the only differences from a schema-1 export are ``schema_version`` and
the additive ``statements`` key.

M062/S02 keeps that same derived-winner shape and uses it for emigration:
a person with a children-row migration remark carries an
``emigration_destination`` fact beside the vital rows (one derived value,
its verbatim row as evidence), plus the claim itself in ``statements``.
The field is emitted outside ``_VITAL_FIELDS`` -- that tuple mirrors the
recall vocabulary -- exactly like ``death_context``, and the fact's
``fact_id`` / ``stable_fact_id`` put it on the same verdict path as every
other fact.  ``_cited_urls`` now also collects each statement's citing
document, so a LOOSING claim still resolves its document-link: only the
winner's citation reaches ``fact_provenance``.

Documents store assembly: every URL in document_texts (kind="document",
whether or not any fact cites it) UNION every cited URL found in
snippet_texts (kind="snippet" -- the text the engine actually processed
when the full document was never fetched) UNION every remaining cited URL
(kind="absent" -- index entry only, no file). Fetched full text always
wins over a snippet for the same URL. One file per document keyed by
sha1(url), always holding the complete response -- the write-side
truncation mechanism is gone, so every cited snippet is
verbatim-matchable in the stored text.

Determinism: no timestamps, sorted iteration or json sort_keys
everywhere; the index is pretty-printed (indent=2) so a human can grep it
by document URL and fact id, while per-document files stay compact.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path

from .graph import PersonGraph
from .graph_export import (
    _family_content_hash,
    _ImmediateFamilyIndex,
    _render_person_svg_from_flat,
)
from .models import FactSource

#: Review index schema.  Version 2 (M065/S02, D193) is ADDITIVE: ``facts``
#: keeps its derived-winner shape and meaning, and every person entry gains
#: a ``statements`` list carrying each document's own claim (field, raw
#: stated text, document, evidence rows, winner flag).  Readers that only
#: want the derived values read ``facts`` exactly as before; the two
#: loaders that gate on this number (review_harness.load_review_export and
#: review_explorer.ReviewSession.load) accept 1 and 2 alike.
SCHEMA_VERSION = 2

#: Canonical order of the per-person ``export_types`` list (M052/S06).
#: The six GEDCOM scope memberships the review index can stamp: ``full``
#: is every person, ``linked`` the subject's connected component, and the
#: rest are the GEDCOM scope resolvers.  The list is emitted in THIS order
#: (never alphabetical) so two exports that agree on membership serialize
#: byte-identically.
EXPORT_TYPE_ORDER = (
    "full",
    "linked",
    "blood-relatives",
    "blood-spouse-parents",
    "blood-spouse-parents-closure",
    "kinship",
)

#: The graphs store's content-hash sidecar (M011 T03, D082): one JSON
#: file {"schema": <CONTENT_HASH_SIDECAR_SCHEMA>, "hashes": {pid: hex}}
#: inside review_graphs_dir, recording each family-edged person's
#: family-content hash from the last export. The skip key is CONTENT,
#: not renderer version: when the renderer's output bytes change for the
#: same content, THE SCHEMA MUST BE BUMPED -- every recorded hash is
#: then treated as stale and every store re-renders, never serving old
#: bytes under new ones.
CONTENT_HASH_SIDECAR_SCHEMA = 1
CONTENT_HASH_SIDECAR_NAME = "_content_hashes.json"

# Shared write/serve contract for the graphs store, handed to the
# explorer's serve route: the exporter writes one P<n>.svg per
# family-edged person (M008 T03).  The explorer restates the shape
# locally -- its stdlib-only source pin forbids importing this module --
# and its restatement also accepts the pre-M008 P<n>.png stores it keeps
# serving (the _GRAPH_NAME_RE precedent).
PERSON_GRAPH_FILENAME_RE = re.compile(r"^P\d+\.svg$")

# Person vital fields: one index fact object per field with a value. The
# same field set the GEDCOM exporter emits SOUR citations for and
# Person.fact_provenance is keyed on (R015/R016).
_VITAL_FIELDS = ("birth_year", "birth_place", "death_year", "death_place", "sex")

# Marriage fields: one index fact object per field with a value, keyed
# the same way Person.fact_provenance keys them.
_MARRIAGE_FIELDS = ("marriage_year", "marriage_place")


def _document_filename(url: str) -> str:
    """The documents-store file key: sha1(url).hexdigest() + ".json".

    sha1 because the store must be byte-deterministic and
    filesystem-safe whatever characters a URL carries -- not because the
    content is secret (INV-05: review exports hold real family data, live
    only under gitignored odessa_results/, and are never committed)."""
    return f"{hashlib.sha1(url.encode('utf-8')).hexdigest()}.json"


def _cited_urls(graph: PersonGraph) -> set[str]:
    """Every document URL any exported item attributes a value to: person
    vital-fact provenance, relationship evidence, recorded marriage
    provenance, and every statement's own citing document.

    The statement leg matters for a claim that LOST the merge: only the
    winner's citation reaches ``fact_provenance``, so a conflicting second
    document is named by its statement alone (M062/S02 renders that loser
    row with its document link, so its URL must enter the store rather
    than be dropped as uncited).

    The empty string is not a URL: a FactSource with no document_url
    means "no document known", never "a document at ''" -- cited-url
    collection skips it, and the index exports the empty url as-is."""
    urls: set[str] = set()
    for person in graph.people():
        for source in person.fact_provenance.values():
            if source.document_url:
                urls.add(source.document_url)
        for statement in person.statements.values():
            if statement.document_url:
                urls.add(statement.document_url)
    for rel in graph.relationships():
        if rel.evidence.document_url:
            urls.add(rel.evidence.document_url)
    for _a, _b, _year, _place, sources in graph.recorded_marriages():
        for source in sources.values():
            if source.document_url:
                urls.add(source.document_url)
    return urls


def _document_ref(url: str, filename_by_url: dict[str, str]) -> str | None:
    """The documents-store filename a citation resolves to, or None when
    the URL is unknown (no provenance at all), empty (no document known),
    or held no text (kind=absent)."""
    if not url:
        return None
    return filename_by_url.get(url)


def _write_documents(
    cited_urls: set[str],
    document_texts: dict[str, str],
    snippet_texts: dict[str, str],
    documents_dir: Path,
    replayed_not_fetched_urls: frozenset[str] | None = None,
) -> tuple[list[dict], dict[str, str], dict[str, int]]:
    """Assemble and write the documents store; return the index entries,
    the url -> filename map, and the summary counts.

    ``replayed_not_fetched_urls`` (T03) names the held full-text
    documents the held-text recovery pass inherited from the previous
    export rather than fetched this run.  A stored document whose URL is
    in that set is stamped ``replayed_not_fetched: True`` in BOTH the
    index ``documents`` entry and the per-document JSON payload -- an
    additive flag that never changes the stored ``text``,
    ``stored_chars``, ``full_chars`` or ``kind``, so a fetched document
    and a cold run (empty set) stay byte-identical."""
    entries: list[dict] = []
    filename_by_url: dict[str, str] = {}
    counts = {"documents": 0, "snippet": 0, "absent": 0}

    # Every fetched URL is stored whether or not a fact cites it (the
    # store is "every document the crawl processed"); snippet and absent
    # kinds exist only for cited URLs -- an uncited snippet cites nothing.
    for url in sorted(set(document_texts) | cited_urls):
        if url in document_texts:
            kind, text = "document", document_texts[url]
        elif url in snippet_texts and url in cited_urls:
            kind, text = "snippet", snippet_texts[url]
        elif url in cited_urls:
            kind, text = "absent", None
        else:
            continue  # in snippet_texts only, and nothing cites it

        if kind == "absent":
            # No held text at all: an index entry so the gap is visible,
            # and no file -- there is nothing honest to put in one.
            entries.append({
                "url": url,
                "kind": kind,
                "document": None,
                "truncated": None,
                "stored_chars": None,
                "full_chars": None,
            })
            counts["absent"] += 1
            continue

        # Always-full storage (the truncation mechanism is gone): the
        # stored text is the whole response, so every cited snippet is
        # verbatim-matchable in it -- truncated is honestly false.
        full_chars = len(text)
        filename = _document_filename(url)
        replayed = replayed_not_fetched_urls is not None and url in replayed_not_fetched_urls
        payload = {
            "url": url,
            "kind": kind,
            "text": text,
            "truncated": False,
            "stored_chars": full_chars,
            "full_chars": full_chars,
        }
        if replayed:
            payload["replayed_not_fetched"] = True
        (documents_dir / filename).write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8"
        )
        entry = {
            "url": url,
            "kind": kind,
            "document": filename,
            "truncated": False,
            "stored_chars": full_chars,
            "full_chars": full_chars,
        }
        if replayed:
            entry["replayed_not_fetched"] = True
        entries.append(entry)
        filename_by_url[url] = filename
        counts["documents"] += 1
        if kind == "snippet":
            counts["snippet"] += 1

    return entries, filename_by_url, counts


def _provenance_fields(
    source: FactSource | None, filename_by_url: dict[str, str]
) -> dict[str, str | None]:
    """The three provenance fields shared by person facts, relationship
    evidence, and marriage facts. A source that exists but holds no
    document URL exports document_url "" and document None (nothing was
    cited); one whose URL held no text still names the URL honestly while
    document stays None (kind=absent, no file to open)."""
    if source is None:
        return {"document_url": None, "evidence_text": None, "document": None,
                "evidence_note": None}
    return {
        "document_url": source.document_url,
        "evidence_text": source.evidence_text,  # "" stays "" -- a visible gap
        "document": _document_ref(source.document_url, filename_by_url),
        # Display-only parser annotation (e.g. a surname-inference
        # marker): never part of the matched snippet. None when absent.
        "evidence_note": source.note if source.note else None,
    }


def _statement_entry(
    person, statement, filename_by_url: dict[str, str]
) -> dict:
    """One document's claim about one vital field, as index JSON (D193).

    ``value`` is the raw STATED text (:meth:`FactStatement.value_text`),
    never a normalized scalar -- a death_context statement therefore reads
    exactly like the ``death_context`` fact's ``display_value()`` string,
    and a birth year stays whatever the document wrote.  ``winner`` is the
    only link to the derived ``facts`` row: True for the one statement
    whose value supplies that field's scalar, False for every loser, so a
    reviewer can see the disagreement the merge resolved without a second
    lookup.  ``document`` is the documents-store filename or None (honest
    absence, the same rule facts use) and ``evidence`` lists the matched
    rows this claim was read from (empty for a source-less copy)."""
    return {
        "field": statement.field,
        "value": statement.value_text(),
        "document_url": statement.document_url,
        "document": _document_ref(statement.document_url, filename_by_url),
        "statement_id": statement.statement_id,
        "stable_id": statement.stable_id,
        "winner": person.winner.get(statement.field) == statement.statement_id,
        "evidence": [
            {"evidence_text": source.evidence_text, "note": source.note}
            for source in statement.evidence
        ],
    }


def _warning_entries(
    person, filename_by_url: dict[str, str], stable_id: str
) -> list[dict]:
    """The person's INV-03 notes as reviewable warning items.

    Every sanity/identity note the crawler recorded for a person (a
    withheld edge, a refused merge, an inferred grouping) becomes a
    stable, verdict-able item: ``warn/<person id>/<sha1>`` keyed on the
    note text, with the cited source document parsed out of the note's
    own "... (pattern ..., source <url>)" tail when it carries one. The
    text is never rewritten, so the reviewer reads exactly what the
    crawler logged.

    ``stable_fact_id`` (M048/S04, D151) repeats the shape with the
    cross-crawl ``stable_id`` in both the person-id slot and the digest
    input, so the id survives a re-crawl that renumbers P<n>; the legacy
    ``fact_id`` digest deliberately keeps hashing ``person.id`` unchanged
    (the in-run handle, D150)."""
    warnings: list[dict] = []
    for note in (person.notes or []):
        if not note:
            continue
        digest = hashlib.sha1(
            f"{person.id}\x00{note}".encode("utf-8")
        ).hexdigest()[:12]
        stable_digest = hashlib.sha1(
            f"{stable_id}\x00{note}".encode("utf-8")
        ).hexdigest()[:12]
        match = re.search(r"source (\S+)\)", note)
        document_url = match.group(1) if match else None
        warnings.append({
            "fact_id": f"warn/{person.id}/{digest}",
            "stable_fact_id": f"warn/{stable_id}/{stable_digest}",
            "text": note,
            "document_url": document_url,
            "document": _document_ref(document_url, filename_by_url),
        })
    return warnings


def _person_entry(
    graph: PersonGraph, person, filename_by_url: dict[str, str]
) -> dict:
    stable_id = graph.person_stable_id(person)
    facts = []
    for field_name in _VITAL_FIELDS:
        value = getattr(person, field_name)
        if not value:
            continue
        facts.append({
            "field": field_name,
            "fact_id": f"{person.id}/{field_name}",
            "stable_fact_id": f"{stable_id}/{field_name}",
            "value": value,
            **_provenance_fields(person.fact_provenance.get(field_name), filename_by_url),
        })
    # M045/S03: a war-death reading is a compound object (war, kind, year),
    # not a scalar vital field, so it is emitted here rather than through
    # _VITAL_FIELDS -- that tuple mirrors the recall/vital vocabulary
    # (review_verdicts.RECALL_FACT_FIELDS, review_explorer._RECALL_FACT_FIELDS
    # and the shell's RECALL_FIELDS) and must not drift.  The value is the
    # canonical DeathContext.display_value() string: name-free, and the
    # exact string the review harness derives when replaying.
    if person.death_context is not None:
        facts.append({
            "field": "death_context",
            "value": person.death_context.display_value(),
            "fact_id": f"{person.id}/death_context",
            "stable_fact_id": f"{stable_id}/death_context",
            **_provenance_fields(
                person.fact_provenance.get("death_context"), filename_by_url
            ),
        })
    # M062/S02: an emigration remark is a statement-backed derived value,
    # so it gets a fact row of its own -- with a fact_id, the same verdict
    # path the vital facts use.  Like death_context it is emitted here and
    # deliberately NOT added to _VITAL_FIELDS, which mirrors the recall/
    # vital vocabulary.  The value is the winning destination as the
    # document wrote it; the citation is the verbatim children-row line.
    if person.emigration_destination:
        facts.append({
            "field": "emigration_destination",
            "value": person.emigration_destination,
            "fact_id": f"{person.id}/emigration_destination",
            "stable_fact_id": f"{stable_id}/emigration_destination",
            **_provenance_fields(
                person.fact_provenance.get("emigration_destination"),
                filename_by_url,
            ),
        })
    # The year of a dated emigration fragment rides beside the destination
    # as its own fact row (a whole-cell "to Canada" shape has none).
    if person.emigration_year:
        facts.append({
            "field": "emigration_year",
            "value": person.emigration_year,
            "fact_id": f"{person.id}/emigration_year",
            "stable_fact_id": f"{stable_id}/emigration_year",
            **_provenance_fields(
                person.fact_provenance.get("emigration_year"),
                filename_by_url,
            ),
        })
    return {
        "id": person.id,
        "stable_id": stable_id,
        "primary_given": person.primary_given,
        "primary_surname": person.primary_surname,
        "given_names": sorted(person.given_names),
        "surnames": sorted(person.surnames),
        "depth_discovered": person.depth_discovered,
        "generation": graph.generation(person.id),
        "notes": list(person.notes),
        "warnings": _warning_entries(person, filename_by_url, stable_id),
        "sources": list(person.sources),
        "facts": facts,
        # Additive (D193): every person entry carries the per-document
        # claims in arrival order -- always present, empty list included,
        # exactly like ``facts`` itself.  ``facts`` above is untouched.
        "statements": [
            _statement_entry(person, statement, filename_by_url)
            for statement in person.statements.values()
        ],
    }


def _relationship_fact_id(rel) -> str:
    digest = hashlib.sha1(
        f"{rel.evidence.document_url}|{rel.evidence.pattern_name}".encode("utf-8")
    ).hexdigest()
    return f"rel/{rel.type}/{rel.person_a}/{rel.person_b}/{digest[:12]}"


def _relationship_entry(
    graph: PersonGraph, rel, filename_by_url: dict[str, str]
) -> dict:
    person_a = graph.get_person(rel.person_a)
    person_b = graph.get_person(rel.person_b)
    # The evidence digest is endpoint-independent, so the stable fact id
    # reuses it verbatim; only the two endpoint slots become stable ids
    # (M048/S04, D151).  The legacy fact_id keeps the P<n> endpoints.
    digest = hashlib.sha1(
        f"{rel.evidence.document_url}|{rel.evidence.pattern_name}".encode("utf-8")
    ).hexdigest()[:12]
    return {
        "fact_id": _relationship_fact_id(rel),
        "stable_fact_id": (
            f"rel/{rel.type}/"
            f"{graph.person_stable_id(person_a)}/"
            f"{graph.person_stable_id(person_b)}/{digest}"
        ),
        "type": rel.type,
        "person_a": rel.person_a,
        "person_a_name": person_a.display_name(),
        "person_b": rel.person_b,
        "person_b_name": person_b.display_name(),
        "confidence": rel.confidence,
        "evidence": {
            "document_url": rel.evidence.document_url,
            "evidence_text": rel.evidence.snippet_text,
            "pattern_name": rel.evidence.pattern_name,
            "search_name": rel.evidence.search_name,
            "category": rel.evidence.category,
            "document": _document_ref(rel.evidence.document_url, filename_by_url),
            "evidence_note": rel.evidence.note if rel.evidence.note else None,
        },
    }


def _marriage_entries(graph: PersonGraph, filename_by_url: dict[str, str]) -> list[dict]:
    entries = []
    # recorded_marriages() is already deterministic: the pair ids are
    # sorted within themselves and the list is sorted, whatever order
    # record_marriage was called in.
    for person_a, person_b, year, place, sources in graph.recorded_marriages():
        # Symmetric-endpoint ordering on the STABLE ids (D150/D151): the
        # recorded pair is sorted by P<n>, which a re-crawl renumbers, so
        # sorting the stable ids independently keeps one marriage one
        # cross-crawl id whichever in-run handle either endpoint gets.
        stable_a, stable_b = sorted((
            graph.person_stable_id(graph.get_person(person_a)),
            graph.person_stable_id(graph.get_person(person_b)),
        ))
        facts = []
        for field_name, value in (
            ("marriage_year", year),
            ("marriage_place", place),
        ):
            if not value:
                continue  # a field with no value has no fact to review
            facts.append({
                "field": field_name,
                "fact_id": f"marriage/{person_a}/{person_b}/{field_name}",
                "stable_fact_id": f"marriage/{stable_a}/{stable_b}/{field_name}",
                "value": value,
                **_provenance_fields(sources.get(field_name), filename_by_url),
            })
        entries.append({
            "person_a": person_a,
            "person_a_name": graph.get_person(person_a).display_name(),
            "person_b": person_b,
            "person_b_name": graph.get_person(person_b).display_name(),
            "facts": facts,
        })
    return entries


def _read_content_hashes(review_graphs_dir: Path, logger: logging.Logger) -> dict[str, str]:
    """Read the graphs store's content-hash sidecar, M011 T03 (D082):
    every pid -> the family-content hash recorded when that pid's SVG
    was last rendered into this store.

    MISSING, UNPARSABLE or WRONG-SCHEMA (not the supported
    {"schema": 1, "hashes": {str: str}} shape) all degrade to an empty
    mapping with exactly ONE INFO log line, and never to an exception:
    pre-M011 stores carry no sidecar and their first re-export renders
    everything byte-identically to the pre-skip code, and a corrupted
    file costs only the renders it forfeits. The sidecar lives INSIDE
    the review_graphs_dir the export already owns, so this read is the
    store's own state, not a cache -- R036 self-containment holds.
    """
    sidecar = review_graphs_dir / CONTENT_HASH_SIDECAR_NAME
    try:
        parsed = json.loads(sidecar.read_text(encoding="utf-8"))
    except FileNotFoundError:
        logger.info(
            "No content-hash sidecar at %s (%s); rendering every family graph.",
            CONTENT_HASH_SIDECAR_NAME, review_graphs_dir.name,
        )
        return {}
    except OSError as exc:  # unreadable where we can write: still never fatal
        logger.info(
            "Content-hash sidecar %s unreadable (%s); rendering every family graph.",
            CONTENT_HASH_SIDECAR_NAME, exc,
        )
        return {}
    except ValueError:  # json.JSONDecodeError: unparsable
        logger.info(
            "Content-hash sidecar %s is unparsable; ignoring it and rendering every family graph.",
            CONTENT_HASH_SIDECAR_NAME,
        )
        return {}
    hashes = parsed.get("hashes") if isinstance(parsed, dict) else None
    if (
        not isinstance(parsed, dict)
        or parsed.get("schema") != CONTENT_HASH_SIDECAR_SCHEMA
        or not isinstance(hashes, dict)
        or not all(isinstance(pid, str) and isinstance(h, str) for pid, h in hashes.items())
    ):
        logger.info(
            "Content-hash sidecar %s has an unsupported schema; ignoring it and rendering every family graph.",
            CONTENT_HASH_SIDECAR_NAME,
        )
        return {}
    return dict(hashes)


def _write_content_hashes(
    sidecar_path: Path, hashes: dict[str, str], logger: logging.Logger,
) -> None:
    """Write the content-hash sidecar when the export rendered at least
    one person with family edges (hashes non-empty). The caller checks
    the non-emptiness, keeping the pinned store shapes exact: an empty
    graph writes an EMPTY graphs dir (no sidecar file, iterdir() == [])
    and review_graphs_dir=None writes no sidecar anywhere. An unwritable
    sidecar only costs the next re-export its skip (a warning here, the
    SVGs and index are already written): it must never abort the export.
    """
    payload = {"schema": CONTENT_HASH_SIDECAR_SCHEMA, "hashes": hashes}
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    try:
        sidecar_path.write_text(text, encoding="utf-8")
    except OSError as exc:
        logger.warning(
            "Content-hash sidecar %s unwritable (%s); the next re-export re-renders this store.",
            sidecar_path, exc,
        )


def export_review(
    graph: PersonGraph,
    document_texts: dict[str, str],
    snippet_texts: dict[str, str],
    index_path: Path,
    documents_dir: Path,
    *,
    subject_given: str,
    subject_surname: str,
    linked_ids: frozenset[str] | None,
    review_graphs_dir: Path | None,
    logger: logging.Logger | None = None,
    replayed_not_fetched_urls: frozenset[str] | None = None,
    export_type_ids: dict[str, frozenset[str]] | None = None,
) -> dict:
    """Write the review index, documents store, and (optionally) per-person
    graphs store; return summary counts for the CLI log lines.

    ``document_texts`` is the crawl's fetched full-text store (url ->
    response text); ``snippet_texts`` holds the snippet the engine
    actually processed for cited URLs that were never fetched. Both are
    read, never mutated. Every document is stored whole: the writer has
    no truncation budget, so each stored text is the complete response
    with truncated: false and stored_chars == full_chars in both the
    index and each document file. Readers keep tolerating old capped
    exports, whose honest truncated: true markers still mean exactly
    what they say.

    ``review_graphs_dir`` is REQUIRED (no default). A Path value enables the
    per-person graphs step; None skips it entirely, leaving the index
    byte-identical to pre-M007 exports (no graphs_dir key, no per-person
    graph keys). An unwritable graphs dir raises loudly (mkdir parents
    first), mirroring documents_dir. ``logger`` defaults to the module
    logger when None; the CLI passes its run logger so per-person render
    warnings land in the search log.

    ``linked_ids`` is REQUIRED too (no default; every call site states the
    fact loudly): when the run also wrote the linked GEDCOM, the frozenset
    write_gedcom received as only_person_ids -- graph.connected_people of
    the subject, root included; None when the run wrote no linked GEDCOM
    (a review-only export). When set, every person entry -- linked and
    unlinked alike -- is stamped with "linked_gedcom": <bool> (True and
    False, not only True). When None, the field is written nowhere and
    the index stays byte-identical to the pre-S03 shape.  The field is
    additive in exactly the way the S01 graphs fields are.

    ``replayed_not_fetched_urls`` (T03) names the held full-text
    documents inherited from the previous export by the held-text
    recovery pass (``crawl.run_crawl``'s ``inherited_document_urls``
    output).  Each stored document whose URL is in the set is stamped
    ``replayed_not_fetched: true`` in its index ``documents`` entry and
    per-document payload; None or an empty set stamps nothing and the
    export stays byte-identical to today (a fetched-only or cold run).

    ``export_type_ids`` (S06) maps each export-type name to the frozenset
    of person ids it contains: the six GEDCOM scopes the CLI's review step
    now resolves (``full``, ``linked``, ``blood-relatives``,
    ``blood-spouse-parents``, ``blood-spouse-parents-closure``,
    ``kinship``).  When provided, every person entry carries an
    ``export_types`` list in :data:`EXPORT_TYPE_ORDER` naming exactly the
    scopes that contain the person (``full`` therefore appears on every
    person, a disconnected one carries only ``full``); when None the field
    is written nowhere and the index stays byte-identical to the pre-S06
    shape.  Additive on top of the schema-2 shape.

    Every person entry ALWAYS carries ``statements`` (D193, schema 2):
    one entry per ``(field, value, document_url)`` claim in arrival order,
    with the raw stated text, the documents-store filename (or None), the
    statement/stable ids, a ``winner`` bool linking it to the derived
    ``facts`` row, and its evidence rows.  ``facts`` is unchanged -- still
    the derived winning value per field with its winning citation.

    Returns {"documents", "snippet", "absent", "people",
    "relationships", "marriages", "graphs", "graphs_rendered",
    "graphs_unchanged"}: the document counts describe
    the documents store (files written / kind=snippet / kind=absent), "graphs" is always {"present": n, "absent": n}
    (0/0 when skipped or empty), the rest count index items; the two
    additive M011 keys report how the present count was produced
    (present == rendered + unchanged; 0/0 when skipped or for a fresh
    store). An unwritable
    output dir raises loudly (mkdir parents first, like every other
    exporter); a serialization error is loud, never a silent mangle --
    every value handed to json is a str, int, float, bool or None.
    """
    documents_dir.mkdir(parents=True, exist_ok=True)

    _logger = logger or logging.getLogger(__name__)

    cited_urls = _cited_urls(graph)
    document_entries, filename_by_url, document_counts = _write_documents(
        cited_urls, document_texts, snippet_texts, documents_dir,
        replayed_not_fetched_urls,
    )

    people = [
        _person_entry(graph, person, filename_by_url)
        for person in sorted(graph.people(), key=lambda p: p.id)
    ]

    # Linked-GEDCOM membership (S03): when the run also wrote a linked
    # GEDCOM, every person entry -- linked and unlinked alike, True and
    # False alike -- carries the membership bool the explorer badges the
    # people-selection bar with (S03 T03). A review-only run
    # (linked_ids=None) wrote no linked GEDCOM: the field is stamped
    # nowhere and the index stays byte-identical to the pre-S03 shape --
    # honest absence, no silent feature loss, no silent staleness.
    if linked_ids is not None:
        for pe in people:
            pe["linked_gedcom"] = pe["id"] in linked_ids

    # Export-type membership (S06): every person entry names the scopes
    # whose set contains it, in canonical order.  None writes no field at
    # all (honest absence: an old index reader never sees a fabricated
    # list), keeping review-only consumers byte-compatible.
    if export_type_ids is not None:
        for pe in people:
            pe["export_types"] = [
                type_name for type_name in EXPORT_TYPE_ORDER
                if pe["id"] in export_type_ids.get(type_name, frozenset())
            ]

    # Graphs step: per-person immediate-family SVGs with honest absence
    # entries (the clickable M008 store; see the module docstring).
    graphs_present = 0
    graphs_absent = 0
    graphs_rendered = 0
    graphs_unchanged = 0
    if review_graphs_dir is not None:
        review_graphs_dir.mkdir(parents=True, exist_ok=True)
        # One shared incident pass (M011 T02): the endpoint set AND every
        # per-person family come out of a single walk over
        # relationships(). This replaces the step's own endpoint_ids loop
        # and the two whole-graph walks the old per-render
        # immediate_family(graph, ...) call paid (O(people x edges) ->
        # O(people + edges)); the index-built families render
        # byte-identically, pinned over the fixture battery.
        family_index = _ImmediateFamilyIndex.build(graph)
        # Content-hash render skip (M011 T03, D082): the renderer is
        # byte-deterministic, so hash(family content) determines the SVG
        # bytes -- a recorded hash that still matches the person's
        # current family content, alongside the file it was recorded
        # for, means a re-render would write the identical bytes; skip
        # it and count the person unchanged. A family-edged person is
        # never left without an entry: the skip path writes exactly the
        # index entry a successful render writes.
        recorded_hashes = _read_content_hashes(review_graphs_dir, _logger)
        sidecar_path = review_graphs_dir / CONTENT_HASH_SIDECAR_NAME
        person_entry_by_id = {pe["id"]: pe for pe in people}
        for person in sorted(graph.people(), key=lambda p: p.id):
            pe = person_entry_by_id[person.id]
            if person.id not in family_index.endpoint_ids:
                pe["graph"] = {"file": None, "reason": "no-family-edges"}
                graphs_absent += 1
            else:
                svg_path = review_graphs_dir / f"{person.id}.svg"
                flat = family_index.immediate_family(person.id)
                content_hash = _family_content_hash(flat, person.id)
                if recorded_hashes.get(person.id) == content_hash and svg_path.exists():
                    pe["graph"] = {"file": f"{person.id}.svg", "reason": None}
                    graphs_present += 1
                    graphs_unchanged += 1
                else:
                    ok = _render_person_svg_from_flat(flat, person.id, svg_path, _logger)
                    if ok:
                        pe["graph"] = {"file": f"{person.id}.svg", "reason": None}
                        graphs_present += 1
                        graphs_rendered += 1
                        recorded_hashes[person.id] = content_hash
                    else:
                        # Never fatal: reason "render-failed", and the
                        # sidecar keeps whatever entry this person had
                        # (it is corrected on the next successful
                        # render; a deleted-sidecar case degrades to
                        # render-all anyway).
                        pe["graph"] = {"file": None, "reason": "render-failed"}
                        graphs_absent += 1
        # Write the sidecar only when it has entries: a personless or
        # all-unconnected graph must keep the pinned empty-store shape
        # (list(graphs_dir.iterdir()) == []), and review_graphs_dir=None
        # never reaches this write at all.
        if recorded_hashes:
            _write_content_hashes(sidecar_path, recorded_hashes, _logger)

    relationships = sorted(
        (_relationship_entry(graph, rel, filename_by_url) for rel in graph.relationships()),
        key=lambda entry: (
            entry["person_a"],
            entry["person_b"],
            entry["type"],
            entry["evidence"]["document_url"],
            entry["evidence"]["pattern_name"],
        ),
    )
    marriages = _marriage_entries(graph, filename_by_url)

    index = {
        "schema_version": SCHEMA_VERSION,
        "subject": {"given": subject_given, "surname": subject_surname},
        "documents_dir": documents_dir.name,
        "people": people,
        "relationships": relationships,
        "marriages": marriages,
        "documents": document_entries,
    }
    if review_graphs_dir is not None:
        index["graphs_dir"] = review_graphs_dir.name
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(
        json.dumps(index, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )

    return {
        **document_counts,
        "people": len(people),
        "relationships": len(relationships),
        "marriages": len(marriages),
        "graphs": {"present": graphs_present, "absent": graphs_absent},
        # Additive top-level keys (M011 T03): how the present count was
        # produced. present == rendered + unchanged; absent collects both
        # no-family-edges and render-failed. Never inside "graphs": the
        # pinned graphs dict shape stays exactly {"present", "absent"}.
        "graphs_rendered": graphs_rendered,
        "graphs_unchanged": graphs_unchanged,
    }