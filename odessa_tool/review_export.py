"""Self-contained review export (R036): a machine-readable index of every
derived fact with its provenance, plus the raw response text of every
document the crawl processed, written under --output-dir as
``<base>_review.json`` plus one stdlib-JSON file per document in
``<base>_review_documents/``, and (when review_graphs_dir is supplied)
one per-person immediate-family SVG in ``<base>_review_graphs/``.

The export is a pure function of (graph, document_texts, snippet_texts,
paths, config): it reads no cache, touches no network, holds no module
state -- so a fresh checkout with zero .odessa_cache access and zero
network can serve the complete review session from the output directory
alone. That self-containment is deliberate (R036): .odessa_cache is
gitignored, absent in worktrees, and cache_store's on-disk format is
versioned and free to change -- the review session must not depend on any
of it. The serialized index carries no cache paths (pinned by test), and
the only paths it names are relative to the index's own directory (the
documents dir by name, the graphs dir by bare name, each document by its
store filename, each graph by its person-id filename).

Graphs store (when review_graphs_dir is not None):

- review_graphs_dir.mkdir(parents=True, exist_ok=True): an unwritable dir
  raises loudly, mirroring documents_dir.
- Every person in sorted order gets an honest entry in its index person
  object ("graph": {"file": "<id>.svg", "reason": null} on success, or
  {"file": null, "reason": "no-family-edges"/"render-failed"} on absence).
- render_person_svg is called only for people who appear in at least one
  relationship; unlinked people get reason "no-family-edges" without a
  render call or a file.
- A render failure degrades to reason "render-failed" and never aborts the
  export; the renderer already logged the warning.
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
from .graph_export import render_person_svg
from .models import FactSource

SCHEMA_VERSION = 1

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
    vital-fact provenance, relationship evidence, and recorded marriage
    provenance.

    The empty string is not a URL: a FactSource with no document_url
    means "no document known", never "a document at ''" -- cited-url
    collection skips it, and the index exports the empty url as-is."""
    urls: set[str] = set()
    for person in graph.people():
        for source in person.fact_provenance.values():
            if source.document_url:
                urls.add(source.document_url)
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
) -> tuple[list[dict], dict[str, str], dict[str, int]]:
    """Assemble and write the documents store; return the index entries,
    the url -> filename map, and the summary counts."""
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
        payload = {
            "url": url,
            "kind": kind,
            "text": text,
            "truncated": False,
            "stored_chars": full_chars,
            "full_chars": full_chars,
        }
        (documents_dir / filename).write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8"
        )
        entries.append({
            "url": url,
            "kind": kind,
            "document": filename,
            "truncated": False,
            "stored_chars": full_chars,
            "full_chars": full_chars,
        })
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


def _warning_entries(person, filename_by_url: dict[str, str]) -> list[dict]:
    """The person's INV-03 notes as reviewable warning items.

    Every sanity/identity note the crawler recorded for a person (a
    withheld edge, a refused merge, an inferred grouping) becomes a
    stable, verdict-able item: ``warn/<person id>/<sha1>`` keyed on the
    note text, with the cited source document parsed out of the note's
    own "... (pattern ..., source <url>)" tail when it carries one. The
    text is never rewritten, so the reviewer reads exactly what the
    crawler logged."""
    warnings: list[dict] = []
    for note in (person.notes or []):
        if not note:
            continue
        digest = hashlib.sha1(
            f"{person.id}\x00{note}".encode("utf-8")
        ).hexdigest()[:12]
        match = re.search(r"source (\S+)\)", note)
        document_url = match.group(1) if match else None
        warnings.append({
            "fact_id": f"warn/{person.id}/{digest}",
            "text": note,
            "document_url": document_url,
            "document": _document_ref(document_url, filename_by_url),
        })
    return warnings


def _person_entry(
    graph: PersonGraph, person, filename_by_url: dict[str, str]
) -> dict:
    facts = []
    for field_name in _VITAL_FIELDS:
        value = getattr(person, field_name)
        if not value:
            continue
        facts.append({
            "field": field_name,
            "fact_id": f"{person.id}/{field_name}",
            "value": value,
            **_provenance_fields(person.fact_provenance.get(field_name), filename_by_url),
        })
    return {
        "id": person.id,
        "primary_given": person.primary_given,
        "primary_surname": person.primary_surname,
        "given_names": sorted(person.given_names),
        "surnames": sorted(person.surnames),
        "depth_discovered": person.depth_discovered,
        "generation": graph.generation(person.id),
        "notes": list(person.notes),
        "warnings": _warning_entries(person, filename_by_url),
        "sources": list(person.sources),
        "facts": facts,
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
    return {
        "fact_id": _relationship_fact_id(rel),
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
    the index stays byte-identical to the pre-S03 shape. SCHEMA_VERSION
    stays 1: additive-only, exactly like the S01 graphs fields.

    Returns {"documents", "snippet", "absent", "people",
    "relationships", "marriages", "graphs"}: the document counts describe
    the documents store (files written / kind=snippet / kind=absent), "graphs" is always {"present": n, "absent": n}
    (0/0 when skipped or empty), the rest count index items. An unwritable
    output dir raises loudly (mkdir parents first, like every other
    exporter); a serialization error is loud, never a silent mangle --
    every value handed to json is a str, int, float, bool or None.
    """
    documents_dir.mkdir(parents=True, exist_ok=True)

    _logger = logger or logging.getLogger(__name__)

    cited_urls = _cited_urls(graph)
    document_entries, filename_by_url, document_counts = _write_documents(
        cited_urls, document_texts, snippet_texts, documents_dir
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

    # Graphs step: per-person immediate-family SVGs with honest absence
    # entries (the clickable M008 store; see the module docstring).
    graphs_present = 0
    graphs_absent = 0
    if review_graphs_dir is not None:
        review_graphs_dir.mkdir(parents=True, exist_ok=True)
        # Build the endpoint set: all person ids appearing in any relationship.
        endpoint_ids: set[str] = set()
        for rel in graph.relationships():
            endpoint_ids.add(rel.person_a)
            endpoint_ids.add(rel.person_b)
        person_entry_by_id = {pe["id"]: pe for pe in people}
        for person in sorted(graph.people(), key=lambda p: p.id):
            pe = person_entry_by_id[person.id]
            if person.id not in endpoint_ids:
                pe["graph"] = {"file": None, "reason": "no-family-edges"}
                graphs_absent += 1
            else:
                svg_path = review_graphs_dir / f"{person.id}.svg"
                ok = render_person_svg(graph, person.id, svg_path, _logger)
                if ok:
                    pe["graph"] = {"file": f"{person.id}.svg", "reason": None}
                    graphs_present += 1
                else:
                    pe["graph"] = {"file": None, "reason": "render-failed"}
                    graphs_absent += 1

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
    }