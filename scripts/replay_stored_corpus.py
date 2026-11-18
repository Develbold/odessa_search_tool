"""Apply the current engine's post-crawl passes to a stored review corpus.

The cache-only *crawl* replay re-runs the search queue, so the identities it
builds depend on a warm cache that matches the current engine's search set
(M060/S06 measured 94 misses after the identity changes -- that export is
degraded and the family shapes it reaches are not the ones the pre-fix export
measured). This runner is the controlled alternative the review harness
already establishes (``odessa_tool/review_replay.replay_graph``): it rebuilds
the graph from the export's *stored documents* through the real extraction
seam -- no socket, no cache read, no search queue -- and then applies the
crawl's post-crawl passes (``split_fused_spouses`` and
``reconcile_family_consistency``) exactly as ``crawl.run_crawl`` does.

Because the document set is fixed by the index, two runs of this runner differ
only by the policy under test. That is what makes the before/after honest:
``--no-death-before-family-reattach`` yields the pre-M060/S06 shape and the
default yields the corrected one, on one corpus, one engine and one person-id
space.

Scope: ``--subject Given|Surname`` restricts the replayed subject set (the
subjects whose own search produced the family's documents). Omit it to replay
every identity key of the index -- the full cross product, which is the
harness's own instrument but measured at tens of minutes on the operator
corpus. The restriction never changes the *documents* read for a replayed
subject; it only drops subjects outside the family being measured, so it can
report that family's shape and nothing about the rest of the corpus.

INV-05: subject spellings arrive only as runtime arguments; this script
embeds no personal data and prints counts and ids only. Output files go to
``--output-dir``, which must be a gitignored location (the default is).

Usage:
  python3 scripts/replay_stored_corpus.py \
      --index odessa_results/MusterWoltdamm_Lydia_review.json \
      --subject <Given>|<Surname> --subject <Given>|<Surname> \
      --output-dir odessa_results/M060_S06_replay_graph \
      [--no-death-before-family-reattach]
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool import crawl  # noqa: E402
from odessa_tool.csv_export import export_csv  # noqa: E402
from odessa_tool.gedcom_export import write_gedcom  # noqa: E402
from odessa_tool.graph import PersonGraph  # noqa: E402
from odessa_tool.normalization import load_variant_table  # noqa: E402
from odessa_tool.review_harness import load_review_export  # noqa: E402


def _replay_subjects(export, subjects: list[tuple[str, str]] | None):
    """``[(given, surname, depth)]`` -- the index's own identity keys with
    their representative spelling, or the caller's requested subjects."""
    if subjects is not None:
        return [(given, surname, 0) for given, surname in subjects]
    seen: dict[tuple[str, str], tuple[str, str, int]] = {}
    for person_id in sorted(export.people_by_id):
        person = export.people_by_id[person_id]
        key = export.person_keys[person_id]
        seen.setdefault(
            (key.given, key.surname),
            (
                person.get("primary_given") or "",
                person.get("primary_surname") or "",
                person.get("depth_discovered") or 0,
            ),
        )
    return sorted(seen.values())


def replay(index_path: Path, subjects: list[tuple[str, str]] | None,
           logger: logging.Logger) -> PersonGraph:
    """Rebuild the graph from the index's stored documents, then run the
    crawl's post-crawl passes in ``crawl.run_crawl``'s order."""
    export = load_review_export(index_path)
    variant_table = export.variant_table
    urls = export.documents.stored_urls()

    graph = PersonGraph()
    for given, surname, depth in _replay_subjects(export, subjects):
        person = graph.get_or_create_person(given, surname, variant_table, depth)
        for url in urls:
            text = export.documents.text(url)
            if text is None:
                # kind=absent or a rotted store file: nothing honest to
                # replay from this document.
                continue
            crawl.process_search_hit(
                graph, person, given, surname, text, url, depth,
                config=None, variant_table=variant_table, logger=logger,
                queue=None,
            )
    return graph


def _counts(changes) -> dict[str, int]:
    counts: dict[str, int] = {}
    for change in changes:
        counts[change.action] = counts.get(change.action, 0) + 1
    return dict(sorted(counts.items()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", required=True,
                        help="the review index (*_review.json) whose store to replay")
    parser.add_argument("--subject", action="append", metavar="Given|Surname",
                        help="restrict the replayed subjects (repeatable); "
                             "omit for the full cross product")
    parser.add_argument("--output-dir", required=True,
                        help="must be a gitignored directory")
    parser.add_argument("--export-base-name", default="MusterWoltdamm_Lydia")
    parser.add_argument("--no-death-before-family-reattach", action="store_true",
                        help="roll the S06 family move back (sub-pass 7 only)")
    parser.add_argument("--min-confidence", type=float, default=0.5)
    args = parser.parse_args(argv)

    subjects = None
    if args.subject:
        subjects = []
        for spec in args.subject:
            given, _, surname = spec.partition("|")
            if not given or not surname:
                parser.error(f"--subject needs Given|Surname, got {spec!r}")
            subjects.append((given, surname))

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    logger = logging.getLogger("replay_stored_corpus")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(logging.FileHandler(
        output_dir / "replay_stored_corpus.log", encoding="utf-8",
    ))
    logger.propagate = False

    graph = replay(Path(args.index), subjects, logger)
    splits = graph.split_fused_spouses()
    changes = graph.reconcile_family_consistency(
        load_variant_table(),
        logger,
        reattach_death_before_family=not args.no_death_before_family_reattach,
    )
    graph.flag_multiple_spouses()

    base = args.export_base_name
    table = load_variant_table()
    if subjects:
        root = graph.get_or_create_person(subjects[0][0], subjects[0][1], table, 0)
    else:
        root = next(graph.people())
    write_gedcom(
        graph, output_dir / f"{base}.ged", args.min_confidence, root_id=root.id,
    )
    export_csv(
        graph,
        output_dir / f"{base}_people.csv",
        output_dir / f"{base}_relationships.csv",
        args.min_confidence,
    )

    summary = {
        "index": str(args.index),
        "subjects": [f"{given}|{surname}" for given, surname in subjects]
        if subjects else "all",
        "reattach_death_before_family": not args.no_death_before_family_reattach,
        "people": len(list(graph.people())),
        "relationships": len(list(graph.relationships())),
        "fused_spouse_splits": splits,
        "consistency_changes": len(changes),
        "changes_by_action": _counts(changes),
        "export_base_name": base,
        "root_id": root.id,
    }
    (output_dir / "replay_summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8",
    )
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
