"""Command-line entry point."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import cache_cli
from . import review_death_context
from . import review_explorer
from . import review_harness
from .config import CrawlConfig
from .crawl import run_crawl
from . import search_order
from .csv_export import export_csv
from .gedcom_export import write_gedcom
from .graph_export import export_dot, export_graphml, render_png
from .http_client import confirm_robots_disclosure
from .logging_setup import setup_logging
from .normalization import load_variant_table
from .review_export import export_review
from .tui import CrawlState, TuiUnavailable, tui_display

# The pinned default export formats (tests/test_cli.py,
# test_formats_default_includes_review). One constant so the parser's
# default and --review-only's conflict check cannot drift apart.
_DEFAULT_EXPORT_FORMATS = ["gedcom", "graphml", "csv", "review"]


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="odessa-tool",
        description="Search odessa3.org for a person, follow relatives, export GEDCOM + graph.",
    )
    # required=False on the parser so `odessa-tool cache ...` can omit
    # them; main() enforces them by hand on the crawl path with the same
    # argparse-style exit 2 + usage output (see below).
    parser.add_argument("--given", help="Given name of the starting person (required for crawl runs)")
    parser.add_argument("--surname", help="Surname of the starting person (required for crawl runs)")
    parser.add_argument(
        "--max-tree-search-depth", type=int, default=2,
        help="How many relationship hops to follow out from the starting person (default 2). "
             "This is what bounds sideways spread: a spouse or sibling link costs no generations "
             "at all, so a chain of marriages would otherwise walk the whole village",
    )
    parser.add_argument(
        "--max-generations", type=int, default=5,
        help="How many generations above the starting person to search (default 5). An ancestor "
             "further up than this is still recorded when a searched relative's document names "
             "them, but is not searched in their own right. Descendants are not bounded by this "
             "-- following a line forward is limited only by --max-tree-search-depth",
    )
    parser.add_argument(
        "--search-discovered-parents", type=int, default=1, metavar="N",
        help="Extra relationship hops granted to a person discovered through a parent cell "
             "(a family-sheet father:/mother: row or a register Father/Mother column) so their "
             "own family sheet is searched and its children are not silently lost (default 1: "
             "one hop beyond --max-tree-search-depth). Still bounded by --max-generations. "
             "0 restores the pre-M042/S06 behaviour exactly",
    )
    parser.add_argument(
        "--strategy", choices=search_order.STRATEGIES, default="ancestors-first",
        help="Search order strategy (default: ancestors-first). ancestors-first is a "
             "two-phase crawl: it climbs the direct ancestor line oldest-first up to "
             "--max-generations, then searches the descendants of those oldest ancestors "
             "within the remaining request budget -- so it searches more people than the "
             "rollbacks. direct-first searches the direct line before collateral relatives "
             "-- ancestors first, then descendants, then siblings, spouses, and cousins; "
             "bfs is the plain breadth-first hop order the tool used before. direct-first "
             "and bfs search exactly the same people as each other; both crawl bounds "
             "still apply.",
    )
    parser.add_argument("--max-requests", type=int, default=100, help="Request budget for this run (default 100). Not a hard cap: finishing the person being searched when the budget runs out can cost up to 2 requests per searched category plus --max-docs-per-person more -- 42 with the defaults, 12 with a single --categories")
    parser.add_argument("--delay", type=float, default=1.0, help="Minimum seconds between requests (default 1)")
    parser.add_argument(
        "--max-docs-per-person", type=int, default=10,
        help="How many not-yet-fetched documents to open per person (default 10). A document already "
             "fetched for someone else is re-read for free and doesn't count against this",
    )
    parser.add_argument(
        "--categories", nargs="+", default=[], metavar="NAME",
        help="Only search these search categories, by name as shown on the site's search page "
             "(default: all of them). Matched case-insensitively against any part of the name, "
             "e.g. --categories bessarabian; a name matching no category or more than one is an "
             "error. Each category costs 2 requests per person, so narrowing this makes a run "
             "dramatically cheaper",
    )
    parser.add_argument("--village-filter", action="append", default=[], help="Only keep hits mentioning this place (repeatable)")
    parser.add_argument("--output-dir", type=Path, default=Path("odessa_results"), help="Directory for output files")
    parser.add_argument("--contact", help="Contact info to identify yourself in the User-Agent (e.g. an email address); required for crawl runs")
    parser.add_argument("--yes", action="store_true", help="Skip the interactive robots.txt confirmation prompt")
    parser.add_argument("--no-fetch-documents", action="store_true", help="Only use search-result snippets, never fetch full documents")
    parser.add_argument(
        "--kinship-detail", action="store_true",
        help="After the crawl-end kinship census (which always logs counts), log one line per "
             "person with their kinship degree, term, and name. Off by default because those "
             "lines carry names",
    )
    parser.add_argument(
        "--no-kinship-graph", action="store_true",
        help="Do not write the two kinship graph files every crawl otherwise writes "
             "(<base>_kinship.csv and <base>_kinship.dot). Both carry real names, so suppress "
             "them for a run whose output leaves the machine. The census log is unaffected",
    )
    parser.add_argument(
        "--cache-dir", type=Path, default=Path(".odessa_cache"),
        help="Directory for the on-disk HTTP response cache, shared across runs/output dirs (default .odessa_cache)",
    )
    parser.add_argument(
        "--tui", action="store_true",
        help="Show a live status block (current person, search progress, request budget, people "
             "found, queue) instead of scrolling console log lines. Needs the 'rich' package: "
             "pip install 'odessa-tool[tui]'. The full log is written to the log file either way",
    )
    parser.add_argument("--no-cache", action="store_true", help="Disable the HTTP response cache entirely (always fetch live, never read or write it)")
    parser.add_argument("--refresh-cache", action="store_true", help="Ignore cached responses (always fetch live), but still overwrite the cache with fresh results")
    parser.add_argument(
        "--formats", nargs="+", default=list(_DEFAULT_EXPORT_FORMATS),
        choices=["gedcom", "graphml", "dot", "png", "csv", "review"],
        help="Which output formats to write. 'review' adds the machine-readable review index "
             "(<base>_review.json) plus the documents store (<base>_review_documents/) that "
             "form a self-contained review session; family graphs are rendered on demand "
             "by the review explorer, so no graph directory is written. It is a default "
             "member; pass --formats explicitly without it to skip",
    )
    parser.add_argument(
        "--review-only", action="store_true",
        help="Write only the review export -- equivalent to --formats review. Skips GEDCOM, "
             "GraphML, CSV, DOT, and PNG. An explicit --formats list other than the default "
             "or review itself conflicts with it and is refused with a usage error (exit 2), "
             "never silently overridden",
    )
    subparsers = parser.add_subparsers(dest="command")
    cache_cli.register(subparsers)
    review_explorer.register(subparsers)
    review_harness.register(subparsers)
    review_death_context.register(subparsers)
    return parser


def _missing_crawl_args(args: argparse.Namespace) -> list[str]:
    """The crawl-path arguments the user omitted (or left empty)."""
    return [
        flag for flag, value in (
            ("--given", args.given), ("--surname", args.surname), ("--contact", args.contact),
        ) if not value
    ]


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    # Cache commands are dispatched before anything crawl-shaped happens:
    # they must never create an odessa_results dir (setup_logging), never
    # prompt about robots.txt, and never need --given/--surname/--contact.
    if getattr(args, "command", None) == "cache":
        return cache_cli.dispatch(args)

    # The review explorer (S02 T03) dispatches before anything crawl-shaped
    # happens, exactly like the cache commands: it reads an existing export
    # and so never needs --given/--surname/--contact, never creates an
    # odessa_results dir, never prompts about robots.txt, never fetches.
    if getattr(args, "command", None) == "review-serve":
        return review_explorer.serve(args)

    # The review harness (S04 T02) dispatches on the same pre-crawl terms
    # as review-serve (D040): it replays the current extraction engine
    # over an existing export's stored text, so it never needs
    # --given/--surname/--contact, never creates an odessa_results dir,
    # never prompts about robots.txt, and never fetches.
    if getattr(args, "command", None) == "review-harness":
        return review_harness.run(args)

    # The measured war-death record (M045/S03 T03) dispatches on the same
    # pre-crawl terms: it counts an existing export's death_context facts,
    # so it never needs --given/--surname/--contact, never creates an
    # odessa_results dir, never prompts about robots.txt, and never fetches.
    if getattr(args, "command", None) == "review-death-context":
        return review_death_context.run(args)

    missing = _missing_crawl_args(args)
    if missing:
        parser.error("the following arguments are required: " + ", ".join(missing))

    # R089: the discovered-parents bound is a non-negative hop allowance;
    # 0 is the documented rollback switch, a negative value has no meaning
    # (and must never silently tighten the ordinary hop gate).
    if args.search_discovered_parents < 0:
        parser.error("--search-discovered-parents must be >= 0")

    # --review-only (D082, M011 S01 T04) resolves BEFORE CrawlConfig is
    # built, so the export leg reads the resolved formats -- a flag that
    # never reaches CrawlConfig is worse than no flag at all, and this
    # flag never does anything on its own. Conflict rule: an explicitly
    # typed default list is indistinguishable from the omitted flag
    # (argparse reports only the resulting value) and resolves to the same
    # review-only outcome, so the usage error fires on a genuinely
    # conflicting list alone -- e.g. --formats gedcom --review-only.
    if args.review_only:
        if args.formats not in (_DEFAULT_EXPORT_FORMATS, ["review"]):
            parser.error(
                "--review-only and --formats %s conflict: --review-only writes only "
                "the review export, so it may combine with no --formats list other "
                "than the default or review itself" % " ".join(args.formats)
            )
        args.formats = ["review"]

    config = CrawlConfig(
        given_name=args.given,
        surname=args.surname,
        max_tree_search_depth=args.max_tree_search_depth,
        max_generations=args.max_generations,
        search_discovered_parents=args.search_discovered_parents,
        max_requests=args.max_requests,
        search_strategy=args.strategy,
        request_delay_seconds=args.delay,
        max_docs_per_person=args.max_docs_per_person,
        categories=args.categories,
        village_filter=args.village_filter,
        output_dir=args.output_dir,
        contact=args.contact,
        fetch_full_documents=not args.no_fetch_documents,
        kinship_detail=args.kinship_detail,
        kinship_graph=not args.no_kinship_graph,
        export_formats=args.formats,
        cache_dir=args.cache_dir,
        use_cache=not args.no_cache,
        refresh_cache=args.refresh_cache,
    )

    logger = setup_logging(config.output_dir)
    confirm_robots_disclosure(config, logger, assume_yes=args.yes)

    # The review export (R036) consumes the crawl's own working stores:
    # pass dicts in, read them after -- the same populate pattern the
    # CrawlState observer uses. When "review" is not among the export
    # formats the dicts are still filled (the crawl owns them for the
    # run either way); the export step below simply never reads them.
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}
    # T03: the held-text recovery pass's inherited full-text document
    # urls, collected into this set by run_crawl and handed to the review
    # export so it can stamp them ``replayed_not_fetched``.  A cold run
    # leaves it empty and the export is byte-identical to today.
    inherited_document_urls: set[str] = set()
    state = CrawlState() if args.tui else None
    if state is None:
        graph = run_crawl(
            config, logger,
            document_texts=document_texts, snippet_texts=snippet_texts,
            inherited_document_urls=inherited_document_urls,
        )
    else:
        try:
            with tui_display(logger, state):
                graph = run_crawl(
                    config, logger, state=state, document_texts=document_texts, snippet_texts=snippet_texts,
                    inherited_document_urls=inherited_document_urls,
                )
        except TuiUnavailable as exc:
            # Before any request is spent: a run started for its display
            # is not worth the site's bandwidth without one.
            print(f"error: {exc}", file=sys.stderr)
            return 2

    # The export stem lives on the config (CrawlConfig.export_base_name) as
    # the one canonical derivation every export filename -- and the review
    # verdicts sidecar path -- is built from, so the CLI and crawl.py cannot
    # drift apart on it.
    base_name = config.export_base_name
    # Linked-GEDCOM membership shared with the review export below (S03):
    # the set write_gedcom receives as only_person_ids is exactly the set
    # the review index stamps per person. Computed once per export run,
    # kept inside the gedcom gate: a review-only run ("review" without
    # "gedcom") never enters the gate, so get_or_create_person never runs
    # for an export that writes no GEDCOM (preserved review-only behavior)
    # and the review step sees linked_ids=None -- the index stamps no
    # badge field and stays byte-identical to the pre-S03 shape.
    linked_ids: frozenset[str] | None = None
    if "gedcom" in config.export_formats:
        ged_path = config.output_dir / f"{base_name}.ged"
        write_gedcom(graph, ged_path, config.min_confidence_for_structural_fam)
        logger.info("Wrote GEDCOM: %s", ged_path)

        # A second, additional GEDCOM restricted to the search subject's
        # own family-tree component -- drops same-named people whose
        # documents never actually linked back (e.g. a rejected conflicting
        # document, or an unrelated same-named family elsewhere), which
        # otherwise clutter the full export as disconnected people. The
        # root lookup is idempotent -- get_or_create_person with the same
        # (given, surname, variant_table, suffix=None) resolves back to the
        # exact Person run_crawl already created as the crawl subject.
        variant_table = load_variant_table()
        root_person = graph.get_or_create_person(config.given_name, config.surname, variant_table, 0)
        linked_ids = frozenset(graph.connected_people(root_person.id))
        linked_ged_path = config.output_dir / f"{base_name}_linked.ged"
        write_gedcom(
            graph, linked_ged_path, config.min_confidence_for_structural_fam,
            only_person_ids=linked_ids,
        )
        logger.info("Wrote GEDCOM (subject's linked relatives only): %s", linked_ged_path)
    if "graphml" in config.export_formats:
        graphml_path = config.output_dir / f"{base_name}.graphml"
        export_graphml(graph, graphml_path)
        logger.info("Wrote GraphML: %s", graphml_path)
    if "dot" in config.export_formats:
        dot_path = config.output_dir / f"{base_name}.dot"
        export_dot(graph, dot_path)
        logger.info("Wrote DOT: %s", dot_path)
    if "png" in config.export_formats:
        png_path = config.output_dir / f"{base_name}.png"
        if render_png(graph, png_path, logger):
            logger.info("Wrote PNG: %s", png_path)
    if "csv" in config.export_formats:
        people_path = config.output_dir / f"{base_name}_people.csv"
        rel_path = config.output_dir / f"{base_name}_relationships.csv"
        export_csv(graph, people_path, rel_path, config.min_confidence_for_structural_fam)
        logger.info("Wrote CSV: %s", people_path)
        logger.info("Wrote CSV: %s", rel_path)
    if "review" in config.export_formats:
        # The review export deliberately covers ALL people -- there is no
        # _linked variant: reviewing rejected/unlinked same-named people
        # and identity splits is part of the session, and their notes
        # explain why they are unlinked.
        review_index_path = config.output_dir / f"{base_name}_review.json"
        review_documents_dir = config.output_dir / f"{base_name}_review_documents"
        counts = export_review(
            graph, document_texts, snippet_texts, review_index_path, review_documents_dir,
            subject_given=config.given_name, subject_surname=config.surname,
            # No export-time graph store: family SVGs are rendered on demand
            # by the review explorer when a person page is opened, so a run
            # never pays for hundreds of matplotlib pages nobody views.
            review_graphs_dir=None,
            logger=logger,
            linked_ids=linked_ids,
            replayed_not_fetched_urls=frozenset(inherited_document_urls),
        )
        logger.info("Wrote review index: %s", review_index_path)
        logger.info(
            "Wrote review documents store: %s (%d stored, %d snippet, %d absent)",
            review_documents_dir, counts["documents"],
            counts["snippet"], counts["absent"],
        )
        logger.info(
            "Review family graphs render on demand in the review explorer "
            "(no SVG store written)."
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
