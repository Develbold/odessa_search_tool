"""Parser yield census for the non-Bessarabian formats -- name-free, read-only.

``scripts/non_bessarabian_coverage.py`` answers "how many (blood relative,
document) records has the crawl covered".  That is a *crawl-reach* metric: a
pair is covered only when the document happened to be parsed while that person
was the searched subject.  This census answers the complementary question --
what can the registered parsers attribute on the corpus stored here, per
format -- by running the production parse and projection over every stored
non-Bessarabian document against every person the graph knows.

Definitions (fixed, so two runs on one corpus print identical numbers):

* **Document in scope** -- a URL in the export's documents store with stored
  text whose cache categories are not Bessarabian-only (the coverage audit's
  own scoping rule: a URL under any other category counts once, under the
  first category in sorted order).
* **Attributable pair** -- a ``(person, document)`` pair whose document has a
  parsed record naming that person in any name cell the record states (the
  row's own person, a stated spouse/relative, a stated child, a stated father
  or mother), compared through the production identity function, so the
  subject-relative projection would emit at least one person fact **or one
  review candidate** for them (INV-01: only the subject's own statement
  emits).  The name cells are the grouping filter, never the decision:
  ``project_parsed_document`` still decides, so a couple format whose record
  names both partners (Sterbhagen) attributes the partner the parser filed second,
  and a parent-child row (``OTHERH``/glueckbm) attributes the father and the
  mother as well as the child, exactly as the projection does.
* **Facts** -- the facts the production projection emits for those pairs.
  The projection has three fact lists, so the census counts all three
  separately: ``facts`` (person facts), ``parent_child_facts`` and
  ``marriages``.  The last two stay zero for every registered format today
  (EWZ/GEDLIST/CEM state no relationship, and the relationship formats are
  candidates-only), but the counters exist so a future relationship fact
  parser is measurable instead of silently invisible.  The census calls
  ``project_parsed_document``, the same function the crawl's seam uses, so
  it cannot drift from the parser.
* **Candidates** -- the review-gate candidates the same projection emits.  A
  candidates-only format (``SPOUSE`` M055/S02, ``Sterbhagen`` M055/S03, ``OTHERH``
  M055/S04) emits no facts by design: its rows are relationship statements
  awaiting review, so its yield is counted here and never folded into the
  fact totals.  ``candidate_pairs`` counts the distinct ``(person, document)``
  pairs that produced at least one candidate, and ``candidate_kinds`` counts
  the candidates per kind (``spouse``, ``parent-child``, ``marriage``), which
  is the reviewer queue's actual shape.
* **Blood subset** -- strict blood relatives from the sibling kinship CSV,
  with the coverage audit's definition (non-empty ``degree``,
  ``kinship_type != self``).  Facts and candidates are split separately.

Precision gate (schema 3)
-------------------------
The census also prints the per-format **precision table** over the reviewed
sample: the accept/reject decisions in the review explorer's candidate
sidecar (``<base>_review_candidates.jsonl``, the sibling of the index -- or
``--candidate-store``).  Precision is ``accepted / (accepted + rejected)``;
pending rows are counted but are not evidence either way.

A format may **auto-enable** (apply its candidates without per-candidate
review) only when the reviewed sample holds at least
``AUTO_ENABLE_MIN_DECIDED`` decided candidates and its precision is at least
``AUTO_ENABLE_MIN_PRECISION``.  The numbers are deliberately strict and
stated here so the decision is auditable rather than implicit: a review gate
exists to keep unverified relationship edges out of the graph, so one
rejection in thirty (96.7 %) is already below the bar.  A format below the
decision count is **owed** a reviewed sample -- never auto-enabled by
default -- and a format that emitted no candidates anywhere is
**not applicable** rather than passing or failing.

A missing candidate sidecar is an empty reviewed sample (every
candidate-bearing format is owed one), not an error; a present but
unreadable store raises ``OSError`` and exits 2 like every other unreadable
input.

The **export contrast** block separates what the export cites from what the
census can attribute.  A fact's ``document_url`` is provenance only; the
export does not record which seam produced it, so a document can be cited
without being parser-attributable (the prose path cites the same documents).

INV-05 is binding on the output: counts, format names and refusal codes only
-- never a person name, row text, export filename or local path.  Names are
read only to run the projection.  The census parses without a parsed-document
cache and writes nothing: no graph, no cache entry, no export file, no
network request.  A missing corpus exits 0 with an explicit message rather
than printing a fabricated census; a present but unreadable input exits 2.

Usage::

    python3 scripts/non_bessarabian_yield_census.py
    python3 scripts/non_bessarabian_yield_census.py \\
        --index odessa_results/<base>_review.json \\
        --kinship-csv odessa_results/<base>_kinship.csv \\
        --cache-dir .odessa_cache
    python3 scripts/non_bessarabian_yield_census.py --json \\
        > odessa_results/nb_yield.json
    python3 scripts/non_bessarabian_yield_census.py \\
        --candidate-store odessa_results/<base>_review_candidates.jsonl
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

# Ensure this worktree's source is found before an editable install that may
# point at another checkout (same preamble as the sibling scripts).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.non_bessarabian_coverage import (  # noqa: E402
    CATEGORY_UNMAPPED,
    DEFAULT_REVIEW,
    EXIT_INPUT_ERROR,
    EXIT_OK,
    CorpusAbsent,
    classify_category,
    load_blood_relative_ids,
    load_category_map,
    sibling_kinship_csv,
)

#: The JSON record's schema.  Bump it only for a breaking key/shape change.
#: 1 -- person facts and attributable pairs only.
#: 2 -- M055/S02 adds the candidate counters (a candidates-only format must
#:      be measurable); a schema-1 record has no ``candidates`` keys.
#: 3 -- M055/S05 adds the parent-child/marriage fact counters, the per-kind
#:      candidate counters and the per-format precision gate; a schema-2
#:      record has none of ``parent_child_facts``, ``marriages``,
#:      ``candidate_kinds`` or ``precision``.
SCHEMA_VERSION = 3

#: The reviewed-sample size a format needs before the precision gate can
#: decide it.  Thirty is the point where the sample is worth speaking about;
#: a smaller sample is owed more review, never assumed good.
AUTO_ENABLE_MIN_DECIDED = 30

#: The precision (accepted / decided) a format must reach to auto-enable.
#: 0.98 allows at most one rejection in fifty decisions -- a review gate that
#: auto-enabled on a weaker sample would be guessing, not measuring.
AUTO_ENABLE_MIN_PRECISION = 0.98

#: The candidate kinds in the store's vocabulary order, used for a stable
#: text/JSON shape.  An unknown kind is listed after these, never dropped.
CANDIDATE_KIND_ORDER = ("spouse", "parent-child", "marriage")

#: The status vocabulary of the candidate store (S01).  Mirrors
#: ``candidate_facts.CANDIDATE_STATUSES``; restated so the census can default
#: a missing status without importing the store at module import time.
CANDIDATE_STATUS_VALUES = ("pending", "accepted", "rejected")

#: The census's own line prefix, distinct from the coverage audit's, so an
#: operator scanning a log can tell which instrument spoke.
CENSUS_PREFIX = "non_bessarabian_yield_census:"


def _empty_format_bucket() -> dict:
    """One format's counters.  Sets hold pair/person ids; they become counts
    in the JSON and text report and never appear themselves."""
    return {
        "documents": 0,
        "parsed_documents": 0,
        "refused_documents": 0,
        "refusals": Counter(),
        "rows": 0,
        "pairs": set(),
        "persons": set(),
        "facts": 0,
        "parent_child_facts": 0,
        "marriages": 0,
        "candidate_pairs": set(),
        "candidates": 0,
        "candidate_kinds": Counter(),
        "blood_pairs": set(),
        "blood_persons": set(),
        "blood_facts": 0,
        "blood_parent_child_facts": 0,
        "blood_marriages": 0,
        "blood_candidate_pairs": set(),
        "blood_candidates": 0,
        "blood_candidate_kinds": Counter(),
        "export_pairs": set(),
    }


def _candidate_kind(candidate) -> str:
    """A candidate's kind as a plain string.

    ``CandidateFact.kind`` is already a plain string (its ``__post_init__``
    canonicalizes a ``str`` enum), but reading ``.value`` tolerates a caller
    that hands the projection an enum-like object -- ``str(member)`` would
    be ``"Class.MEMBER"`` and split one kind across two counters.
    """
    kind = getattr(candidate, "kind", "")
    return str(getattr(kind, "value", kind))


def _kind_counts(counter: Counter) -> dict[str, int]:
    """Every known kind (zeros included) plus any unknown one, stable order.

    A fixed shape means a format that emits no candidate of a kind still
    prints ``parent-child=0``; an unrecognised kind is listed after the
    vocabulary rather than dropped, matching the explorer's fail-open
    listing rule.
    """
    kinds = list(CANDIDATE_KIND_ORDER)
    kinds.extend(sorted(kind for kind in counter if kind not in kinds))
    return {kind: int(counter.get(kind, 0)) for kind in kinds}


def _document_texts(export, mapping) -> tuple[dict[str, str | None], dict]:
    """The in-scope documents and the corpus counts that explain the scope.

    A ``None`` value is a document the export lists but cannot replay; it
    stays in ``documents`` (it is in scope) and is counted, never guessed.
    """
    documents: dict[str, str | None] = {}
    excluded = unmapped = without_text = 0
    for entry in export.index.get("documents") or []:
        url = entry.get("url")
        if not url or url in documents:
            continue
        category = classify_category(url, mapping)
        if category is None:
            excluded += 1
            continue
        if category == CATEGORY_UNMAPPED:
            unmapped += 1
        text = export.documents.text(url)
        if text is None:
            without_text += 1
        documents[url] = text
    corpus = {
        "documents_in_scope": len(documents),
        "excluded_as_bessarabian": excluded,
        "documents_without_cache_category": unmapped,
        "documents_without_stored_text": without_text,
    }
    return documents, corpus


def _person_index(export) -> tuple[dict[str, tuple[str, str]], dict]:
    """Map each named person id to its name pair and each identity to its ids.

    A person missing either name part is skipped: the projection's identity
    key needs both parts (D-08), so such a person can never be attributed.
    """
    from odessa_tool.non_bessarabian import _identity

    names: dict[str, tuple[str, str]] = {}
    by_identity: dict[str, list[str]] = defaultdict(list)
    for person_id, person in export.people_by_id.items():
        given = person.get("primary_given") or ""
        surname = person.get("primary_surname") or ""
        if not given or not surname:
            continue
        names[person_id] = (given, surname)
        by_identity[_identity(given, surname)].append(person_id)
    return names, by_identity


def build_census(
    index_path: Path | str,
    *,
    kinship_csv: Path | str | None = None,
    cache_dir: Path | str | None = None,
    candidate_store: Path | str | None = None,
) -> dict:
    """Measure the corpus and return the name-free census dict.

    Raises :class:`CorpusAbsent` when the index, kinship CSV or response cache
    is absent (``main`` prints one explicit line and exits 0); raises
    ``OSError``/``ValueError`` for a present-but-unreadable input (exit 2).
    ``candidate_store`` defaults to the review index's sibling candidate
    sidecar; a missing sidecar is an empty reviewed sample, not an error.
    """
    from odessa_tool.non_bessarabian import (
        _identity,
        _split_full_name,
        parse_document,
        project_parsed_document,
        record_name_cells,
        registered_formats,
    )
    from odessa_tool.review_harness import load_review_export

    index_path = Path(index_path)
    if not index_path.exists():
        raise CorpusAbsent(
            "review export not found; no corpus, nothing measured "
            "(pass --index from the crawl's --output-dir)"
        )
    kinship_path = (
        Path(kinship_csv) if kinship_csv is not None else sibling_kinship_csv(index_path)
    )
    if not kinship_path.exists():
        raise CorpusAbsent(
            "kinship classification not found; pass --kinship-csv from the same crawl run"
        )
    cache_path = Path(cache_dir) if cache_dir is not None else None
    if cache_path is None or not cache_path.is_dir():
        raise CorpusAbsent(
            "response cache not found; it is required to scope the non-Bessarabian corpus"
        )

    export = load_review_export(index_path)
    blood_ids, kinship_rows = load_blood_relative_ids(kinship_path)
    known_blood = {pid for pid in blood_ids if pid in export.people_by_id}
    if blood_ids and not known_blood:
        raise ValueError(
            "the kinship CSV and the review export share no person ids "
            "(stale classification?); regenerate both from the same crawl run"
        )

    mapping = load_category_map(cache_path)
    documents, corpus = _document_texts(export, mapping)
    person_names, identities = _person_index(export)

    registered = tuple(registered_formats())
    registered_values = [fmt.value for fmt in registered]
    per_format: dict[str, dict] = {value: _empty_format_bucket() for value in registered_values}
    unparsed: Counter = Counter()
    format_by_url: dict[str, str] = {}

    for url, text in documents.items():
        if text is None:
            continue
        parsed = parse_document(text, url)
        format_value = parsed.format.value
        format_by_url[url] = format_value
        if parsed.format not in registered:
            unparsed[format_value] += 1
            continue

        bucket = per_format[format_value]
        bucket["documents"] += 1
        if parsed.refusal_reason:
            bucket["refused_documents"] += 1
            bucket["refusals"][parsed.refusal_reason] += 1
            continue
        bucket["parsed_documents"] += 1
        bucket["rows"] += len(parsed.records)

        groups: dict[str, list] = defaultdict(list)
        for record in parsed.records:
            # Every name the record states (``record_name_cells``: the row's
            # own person, a stated spouse/relative, child, father or mother,
            # plus the glueckbm child's implied surname), so a symmetric
            # couple row (Sterbhagen) and a parent-child row whose parent cells name
            # the person (the glueckbm index) are both eligible for grouping.
            # The projection still decides whether anything is emitted -- this
            # is only the linearity filter (INV-01).
            for raw in record_name_cells(record):
                if not raw:
                    continue
                given, surname = _split_full_name(raw)
                key = _identity(given, surname)
                if key in identities:
                    groups[key].append(record)

        for key, records in groups.items():
            # Handing the projection only the records whose identity matches
            # is equivalent to handing it the whole document for this subject
            # (INV-01) and keeps the census linear in the document's rows.
            subset = replace(parsed, records=tuple(records))
            for person_id in identities[key]:
                given, surname = person_names[person_id]
                result = project_parsed_document(subset, given, surname)
                emitted_person_facts = len(result.person_facts)
                emitted_parent_child_facts = len(result.parent_child_facts)
                emitted_marriages = len(result.marriages)
                emitted_candidates = len(result.candidates)
                if not (
                    emitted_person_facts
                    or emitted_parent_child_facts
                    or emitted_marriages
                    or emitted_candidates
                ):
                    continue
                bucket["pairs"].add((person_id, url))
                bucket["persons"].add(person_id)
                bucket["facts"] += emitted_person_facts
                bucket["parent_child_facts"] += emitted_parent_child_facts
                bucket["marriages"] += emitted_marriages
                if emitted_candidates:
                    bucket["candidate_pairs"].add((person_id, url))
                    bucket["candidates"] += emitted_candidates
                    for candidate in result.candidates:
                        bucket["candidate_kinds"][_candidate_kind(candidate)] += 1
                if person_id in known_blood:
                    bucket["blood_pairs"].add((person_id, url))
                    bucket["blood_persons"].add(person_id)
                    bucket["blood_facts"] += emitted_person_facts
                    bucket["blood_parent_child_facts"] += emitted_parent_child_facts
                    bucket["blood_marriages"] += emitted_marriages
                    if emitted_candidates:
                        bucket["blood_candidate_pairs"].add((person_id, url))
                        bucket["blood_candidates"] += emitted_candidates
                        for candidate in result.candidates:
                            bucket["blood_candidate_kinds"][
                                _candidate_kind(candidate)
                            ] += 1

    # The export's own citations, attributed to a format by the document the
    # fact names -- provenance only, never a claim about which seam wrote it.
    for person_id, person in export.people_by_id.items():
        seen: set[tuple[str, str]] = set()
        for fact in person.get("facts") or []:
            url = fact.get("document_url")
            if not url or (person_id, url) in seen:
                continue
            seen.add((person_id, url))
            format_value = format_by_url.get(url)
            if format_value in per_format:
                per_format[format_value]["export_pairs"].add((person_id, url))

    record: dict[str, dict] = {}
    for format_value, bucket in per_format.items():
        pairs = bucket["pairs"]
        export_pairs = bucket["export_pairs"]
        record[format_value] = {
            "documents": bucket["documents"],
            "parsed_documents": bucket["parsed_documents"],
            "refused_documents": bucket["refused_documents"],
            "refusals": dict(sorted(bucket["refusals"].items())),
            "rows": bucket["rows"],
            "attributable_pairs": len(pairs),
            "attributable_persons": len(bucket["persons"]),
            "facts": bucket["facts"],
            "parent_child_facts": bucket["parent_child_facts"],
            "marriages": bucket["marriages"],
            "candidate_pairs": len(bucket["candidate_pairs"]),
            "candidates": bucket["candidates"],
            "candidate_kinds": _kind_counts(bucket["candidate_kinds"]),
            "blood_pairs": len(bucket["blood_pairs"]),
            "blood_persons": len(bucket["blood_persons"]),
            "blood_facts": bucket["blood_facts"],
            "blood_parent_child_facts": bucket["blood_parent_child_facts"],
            "blood_marriages": bucket["blood_marriages"],
            "blood_candidate_pairs": len(bucket["blood_candidate_pairs"]),
            "blood_candidates": bucket["blood_candidates"],
            "blood_candidate_kinds": _kind_counts(bucket["blood_candidate_kinds"]),
            "export_pairs": len(export_pairs),
            "export_attributable_pairs": len(export_pairs & pairs),
            "export_only_pairs": len(export_pairs - pairs),
            "census_only_pairs": len(pairs - export_pairs),
        }

    corpus.update(
        {
            "registered_formats": sorted(registered_values),
            "persons_with_a_name_key": len(person_names),
            "blood_relatives": len(known_blood),
            "kinship_rows": kinship_rows,
        }
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "corpus": corpus,
        "per_format": record,
        "unparsed_formats": dict(sorted(unparsed.items())),
        "precision": build_precision_block(index_path, candidate_store, record),
    }


def _precision_entry(census_candidates: int, counts: dict[str, int]) -> dict:
    """One format's precision-gate row (counts only; never a name).

    ``precision`` is ``None`` until at least one candidate is decided.
    ``verdict`` is ``yes`` only when the sample is large enough AND the
    precision clears the threshold; a small sample is ``owed`` (more
    review), and a format with no candidates anywhere is
    ``not-applicable`` rather than silently "passing".
    """
    accepted = counts["accepted"]
    rejected = counts["rejected"]
    pending = counts["pending"]
    decided = accepted + rejected
    precision = (accepted / decided) if decided else None
    if census_candidates == 0 and counts["candidates"] == 0:
        verdict, reason = "not-applicable", "no-candidates"
    elif decided == 0:
        verdict, reason = "owed", "no-reviewed-sample"
    elif decided < AUTO_ENABLE_MIN_DECIDED:
        verdict, reason = "owed", "too-few-decisions"
    elif precision >= AUTO_ENABLE_MIN_PRECISION:
        verdict, reason = "yes", "meets-threshold"
    else:
        verdict, reason = "no", "below-threshold"
    return {
        "candidates": counts["candidates"],
        "accepted": accepted,
        "rejected": rejected,
        "pending": pending,
        "decided": decided,
        "precision": precision,
        "verdict": verdict,
        "reason": reason,
    }


def build_precision_block(
    index_path: Path | str,
    candidate_store: Path | str | None,
    per_format: dict[str, dict],
) -> dict:
    """The per-format precision table over the reviewed candidate sample.

    The sample is the candidate sidecar beside the review index (or the
    explicit ``--candidate-store`` path): one row per stored candidate with
    its newest status.  A missing file is an empty sample (a fresh corpus
    has had no review yet), never an error; the file is read, never
    written, so the census stays read-only.

    ``pending`` rows are counted but excluded from precision -- a decision
    not yet made is not evidence either way.  A store row whose ``format``
    is not a registered parser format is counted in
    ``sample.unrecognised_format_candidates`` and decides nothing.
    """
    from odessa_tool.candidate_facts import (
        CandidateStore,
        candidate_store_path_for_index,
    )

    store_path = (
        Path(candidate_store)
        if candidate_store is not None
        else candidate_store_path_for_index(Path(index_path))
    )
    rows = CandidateStore(store_path).projection()
    counts_by_format = {
        value: {"candidates": 0, "accepted": 0, "rejected": 0, "pending": 0}
        for value in per_format
    }
    sample = {"candidates": 0, "accepted": 0, "rejected": 0, "pending": 0}
    unrecognised = 0
    for row in rows:
        status = row.get("status")
        if status not in CANDIDATE_STATUS_VALUES:
            # The store's loader already rejects an out-of-vocabulary status;
            # treating a stray one as pending is the store's own default for
            # a candidate no reviewer has decided, never a silent accept.
            status = "pending"
        sample["candidates"] += 1
        sample[status] += 1
        counts = counts_by_format.get(row.get("format"))
        if counts is None:
            unrecognised += 1
            continue
        counts["candidates"] += 1
        counts[status] += 1

    entries = {
        value: _precision_entry(per_format[value]["candidates"], counts)
        for value, counts in counts_by_format.items()
    }
    sample["decided"] = sample["accepted"] + sample["rejected"]
    sample["unrecognised_format_candidates"] = unrecognised
    sample["store_present"] = store_path.exists()

    def _formats(verdict: str) -> list[str]:
        return sorted(value for value, entry in entries.items() if entry["verdict"] == verdict)

    return {
        "threshold": {
            "min_precision": AUTO_ENABLE_MIN_PRECISION,
            "min_decided_candidates": AUTO_ENABLE_MIN_DECIDED,
        },
        "sample": sample,
        "per_format": entries,
        "auto_enabled_formats": _formats("yes"),
        "blocked_formats": _formats("no"),
        "owed_formats": _formats("owed"),
        "inapplicable_formats": _formats("not-applicable"),
    }


def render_text(report: dict) -> str:
    """The name-free text report; deterministic for one corpus."""
    corpus = report["corpus"]
    lines = [f"Non-Bessarabian parser yield census (name-free; schema {report['schema_version']})", ""]
    lines.append("Corpus")
    lines.append(f"  stored documents in scope: {corpus['documents_in_scope']}")
    lines.append(f"  documents excluded as Bessarabian: {corpus['excluded_as_bessarabian']}")
    lines.append(f"  documents with no cache category: {corpus['documents_without_cache_category']}")
    lines.append(f"  documents without stored text: {corpus['documents_without_stored_text']}")
    lines.append(f"  registered parser formats: {', '.join(corpus['registered_formats']) or '(none)'}")
    lines.append(f"  graph persons with a name key: {corpus['persons_with_a_name_key']}")
    lines.append(f"  strict blood relatives: {corpus['blood_relatives']}")
    lines.append("")
    lines.append("Per format")
    for format_value, group in report["per_format"].items():
        lines.append(
            f"  {format_value}: documents={group['documents']} "
            f"parsed={group['parsed_documents']} refused={group['refused_documents']} "
            f"rows={group['rows']} pairs={group['attributable_pairs']} "
            f"persons={group['attributable_persons']} facts={group['facts']} "
            f"pc_facts={group['parent_child_facts']} marriages={group['marriages']} "
            f"candidate_pairs={group['candidate_pairs']} "
            f"candidates={group['candidates']} "
            f"blood_pairs={group['blood_pairs']} blood_persons={group['blood_persons']} "
            f"blood_facts={group['blood_facts']} "
            f"blood_pc_facts={group['blood_parent_child_facts']} "
            f"blood_marriages={group['blood_marriages']} "
            f"blood_candidates={group['blood_candidates']}"
        )
    lines.append("")
    lines.append("Candidates by format and kind (numbers only)")
    for format_value, group in report["per_format"].items():
        kinds = group["candidate_kinds"]
        blood = group["blood_candidate_kinds"]
        lines.append(
            f"  {format_value}: "
            + " ".join(f"{kind}={count}" for kind, count in kinds.items())
            + " (blood: "
            + " ".join(f"{kind}={count}" for kind, count in blood.items())
            + ")"
        )
    lines.append("")
    lines.append("Refusals by format")
    refused = False
    for format_value, group in report["per_format"].items():
        for reason, count in group["refusals"].items():
            refused = True
            lines.append(f"  {format_value}: {reason}={count}")
    if not refused:
        lines.append("  (none)")
    lines.append("")
    lines.append("Formats without a registered parser")
    if report["unparsed_formats"]:
        for format_value, count in report["unparsed_formats"].items():
            lines.append(f"  {format_value}: documents={count}")
    else:
        lines.append("  (none)")
    lines.append("")
    lines.append("Export contrast (facts citing a parser-format document)")
    for format_value, group in report["per_format"].items():
        lines.append(
            f"  {format_value}: export_pairs={group['export_pairs']} "
            f"attributable={group['export_attributable_pairs']} "
            f"export_only={group['export_only_pairs']} "
            f"census_only={group['census_only_pairs']}"
        )
    lines.append("")
    lines.extend(_render_precision(report["precision"]))
    return "\n".join(lines)


def _render_precision(precision: dict) -> list[str]:
    """The precision-gate table: counts, ratios and verdicts only.

    Nothing here can carry a name, a row, a path or a document URL -- the
    reviewed sample is summarised by its decisions, never reproduced.
    """
    threshold = precision["threshold"]
    sample = precision["sample"]
    lines = [
        "Precision gate (reviewed sample; counts only)",
        (
            "  auto-enable threshold: precision >= "
            f"{threshold['min_precision']:.2%} over >= "
            f"{threshold['min_decided_candidates']} decided candidates"
        ),
        (
            f"  reviewed candidates: {sample['candidates']} "
            f"(accepted={sample['accepted']} rejected={sample['rejected']} "
            f"pending={sample['pending']} decided={sample['decided']})"
        ),
        (
            "  candidate sidecar: "
            + ("present" if sample["store_present"] else "absent (no reviewed sample)")
        ),
    ]
    for format_value, entry in precision["per_format"].items():
        ratio = "n/a" if entry["precision"] is None else f"{entry['precision']:.4f}"
        lines.append(
            f"  {format_value}: candidates={entry['candidates']} "
            f"accepted={entry['accepted']} rejected={entry['rejected']} "
            f"pending={entry['pending']} decided={entry['decided']} "
            f"precision={ratio} verdict={entry['verdict']} reason={entry['reason']}"
        )

    def _listing(key: str) -> str:
        values = precision[key]
        return ", ".join(values) if values else "(none)"

    lines.append(f"  auto-enabled: {_listing('auto_enabled_formats')}")
    lines.append(f"  blocked by measured precision: {_listing('blocked_formats')}")
    lines.append(f"  owed a reviewed sample: {_listing('owed_formats')}")
    lines.append(f"  not applicable (no candidates): {_listing('inapplicable_formats')}")
    return lines


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only, name-free census of what the registered non-Bessarabian "
            "parsers can attribute per format on the stored corpus. Prints counts, "
            "format names and refusal codes only (INV-05)."
        )
    )
    parser.add_argument(
        "--index",
        default=str(DEFAULT_REVIEW),
        help=f"review export index JSON (default: {DEFAULT_REVIEW})",
    )
    parser.add_argument(
        "--kinship-csv",
        default=None,
        help="kinship CSV from the same crawl run (default: the index's sibling)",
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="response cache directory (default: $ODESSA_CACHE_DIR or .odessa_cache)",
    )
    parser.add_argument(
        "--candidate-store",
        default=None,
        help=(
            "reviewed candidate sidecar (JSONL) for the precision gate "
            "(default: the review index's sibling <base>_review_candidates.jsonl; "
            "a missing file is an empty reviewed sample)"
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="emit the name-free census record as JSON instead of the text table",
    )
    return parser.parse_args(argv)


def _one_line(exc: BaseException) -> str:
    """Collapse an exception message to one line -- a diagnostic must not be
    split by a nested loader's newline."""
    return " ".join(str(exc).split())


def main(argv: list[str] | None = None) -> int:
    """Run the census and print the report; returns the process exit code."""
    args = _parse_args(argv)
    cache_dir = Path(args.cache_dir) if args.cache_dir else Path(
        os.environ.get("ODESSA_CACHE_DIR", ".odessa_cache")
    )
    try:
        report = build_census(
            args.index,
            kinship_csv=args.kinship_csv,
            cache_dir=cache_dir,
            candidate_store=args.candidate_store,
        )
    except CorpusAbsent as exc:
        print(f"{CENSUS_PREFIX} {_one_line(exc)}")
        return EXIT_OK
    except (OSError, ValueError) as exc:
        print(f"{CENSUS_PREFIX} cannot read review inputs: {_one_line(exc)}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    if args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(render_text(report))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
