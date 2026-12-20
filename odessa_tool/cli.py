"""Command-line entry point."""

from __future__ import annotations

import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

from . import cache_cli, review_death_context, review_explorer, review_harness, search_order
from .config import CrawlConfig
from .crawl import EligibilityRefusalError, run_crawl
from .csv_export import export_csv
from .extraction import split_full_name
from .gedcom_export import (
    gedcom_blood_relatives_ids,
    gedcom_blood_spouse_parents_closure_ids,
    gedcom_blood_spouse_parents_ids,
    kinship_family_closure_ids,
    write_gedcom,
)
from .graph_export import export_dot, export_graphml, render_png
from .http_client import confirm_robots_disclosure
from .logging_setup import setup_logging
from .normalization import load_variant_table
from .review_export import export_review
from .review_verdicts import VerdictMigrationReport, migrate_verdicts, store_path_for_index
from .tui import CrawlState, TuiUnavailable, tui_display
from .version import tool_sha as resolve_tool_sha

# The pinned default export formats (tests/test_cli.py,
# test_formats_default_includes_review). One constant so the parser's
# default and --review-only's conflict check cannot drift apart.
_DEFAULT_EXPORT_FORMATS = ["gedcom", "graphml", "csv", "review"]


def _search_subject(value: str) -> tuple[str, str]:
    """Parse one ``--search-subject`` value into ``(given, surname)``.

    Accepts "Given Surname" or "Surname, Given" -- the split the parsers use --
    and refuses a one-part name: an explicit subject needs both parts to be
    matchable (D-08), and a surname-only phrase search would spend a request on
    something no identity can be keyed to.
    """
    given, surname = split_full_name(value)
    if not given or not surname:
        raise argparse.ArgumentTypeError(
            f"{value!r} is not a full name; use 'Given Surname' or 'Surname, Given'"
        )
    return given, surname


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
        "--no-exact-suffix-identity-route", action="store_false",
        dest="exact_suffix_identity_route", default=True,
        help="Do not route an own-birth-data fact to an existing exact-suffix same-name "
             "identity (default: route). The rule only rejoins an identity key an earlier "
             "split already minted and never changes the matching tolerance; turning it off "
             "restores the pre-M060 default routing exactly",
    )
    parser.add_argument(
        "--no-death-before-family-reattach", action="store_false",
        dest="reattach_death_before_family", default=True,
        help="Do not move a family off a death-correct same-name identity onto "
             "the source-named adult identity (default: move). The pass only "
             "moves a family when the stated death puts the person under the "
             "minimum marriage age AND every dated family event follows that "
             "death; turning it off restores the pre-M060/S06 shape exactly -- "
             "impossible edges are withheld, never moved, and the adult "
             "fragment stays split",
    )
    parser.add_argument(
        "--no-concurrent-union-father-split", action="store_false",
        dest="split_concurrent_union_fathers", default=True,
        help="Do not split a father with two recorded unions whose childbearing "
             "windows overlap (default: split). The split needs two unions of "
             "at least two dated children each and refuses a serial remarriage "
             "(adjacent or touching windows); turning it off leaves the single "
             "fused father with both unions exactly as the crawl resolved it",
    )
    parser.add_argument(
        "--no-cross-document-row-merge", action="store_false",
        dest="merge_cross_document_rows", default=True,
        help="Do not merge two differently-named nodes that are one "
             "family-sheet row transcribed by two documents (default: merge). "
             "The merge needs an identical fully-dated birth, an identical "
             "recorded parent set, at least two other shared children and no "
             "document asserting both people; turning it off leaves both "
             "transcriptions as separate nodes exactly as the crawl resolved "
             "them",
    )
    parser.add_argument(
        "--no-childlist-row-provenance", action="store_false",
        dest="childlist_row_provenance", default=True,
        help="Do not withhold a fact cited by a bare child-list row when it "
             "lands on an identity already holding a spouse edge from another "
             "document (default: withhold). A bare child-list row is an empty "
             "surname cell followed by two or more names -- a sibling list from "
             "some other family's sheet, which names nobody, so its birth data "
             "must never fuse onto a spouse identity whose own row states none. "
             "The person node is kept with an explanatory note; turning this "
             "off restores the pre-M063 pass-through exactly",
    )
    parser.add_argument(
        "--no-surname-harvest-guard", action="store_false",
        dest="surname_harvest_guard", default=True,
        help="Do not restrict a person's surname set to the own-cell surname "
             "and a recorded marriage partner's surname (default: restrict). "
             "The accumulator reads 'geb. X'/'verh. X' markers anywhere in a "
             "document, so surnames from remarks and neighbouring families' "
             "rows can land on the node; the guard removes those and keeps an "
             "explanatory note. Turning this off restores today's full harvest "
             "exactly",
    )
    parser.add_argument(
        "--no-source-less-mint-guard", action="store_false",
        dest="source_less_mint_guard", default=True,
        help="Do not withhold the identity split a source-less birth fact would "
             "mint (default: withhold). A fact that carries no source document "
             "of its own has nothing in the record evidencing its datapoint, so "
             "it must not create a competing same-name node: it stays on the "
             "existing default identity with an explanatory note (INV-03). "
             "Turning this off restores today's minting exactly -- the "
             "source-less fact splits off its own identity",
    )
    parser.add_argument(
        "--no-parent-statement-identity-guard", action="store_false",
        dest="parent_statement_identity_guard", default=True,
        help="Do not compare parent STATEMENTS before splitting a child onto a "
             "pair-specific identity (default: compare). The M042 third-parent "
             "split otherwise compares resolved node ids, so the same parent "
             "names with the same stated birth data can read as a different "
             "family merely because a duplicate node answered the lookup. The "
             "guard compares the row's own parent cells (canonical name + stated "
             "birth year/place) against the statements persisted on the child's "
             "parent edges: equal statements mint nothing and keep an "
             "explanatory note. Turning this off restores today's node-id "
             "comparison exactly",
    )
    parser.add_argument(
        "--no-agreeing-suffix-rejoin", action="store_false",
        dest="agreeing_suffix_rejoin", default=True,
        help="Do not rejoin an extraction-derived identity suffix to an "
             "unsuffixed default identity that already states agreeing birth "
             "data (default: rejoin). A document-local same-name suffix exists "
             "to keep two same-named rows of one document apart; when the "
             "document is re-parsed under another subject and the graph "
             "already holds that person as its default, the suffix otherwise "
             "mints a duplicate node. Turning this off restores today's "
             "routing exactly, including the exact-suffix rejoin shadowing "
             "an agreeing default",
    )
    parser.add_argument(
        "--no-parent-edge-rederivation", action="store_false",
        dest="rederive_missing_parent_edges", default=True,
        help="Do not re-derive a dropped parent edge from a same-stable_id "
             "sibling node (default: re-derive). Two nodes that share one "
             "content stable id (same name, birth and death) and a recorded "
             "spouse can carry different parent cells when one parent edge "
             "was dropped on the split-off node; the pass copies the fuller "
             "node's missing-cell edge (its evidence and row statement) onto "
             "the partial node so the ordinary duplicate merge can collapse "
             "the pair. It only acts on a strict name-key subset of at least "
             "one stated parent, never on a parentless node, a differently "
             "stated parent, or a pair with no shared spouse. Turning this "
             "off leaves the empty cell exactly as the crawl resolved it",
    )
    parser.add_argument(
        "--no-residual-same-statement-merge", action="store_false",
        dest="residual_same_statement_merge", default=True,
        help="Do not merge duplicate identities whose parent STATEMENTS agree "
             "while their parent nodes differ (default: merge). The "
             "duplicate-merge predicate compares parent sets by resolved node "
             "ids, so two same-named children whose parents are the same "
             "people with the same stated birth data stay split forever once "
             "those parents duplicated into two nodes. The relaxation lets the "
             "pair fall through to the vital/anchor/redundancy checks instead "
             "of refusing on the node difference, and the concurrent-union and "
             "fused-spouse markers still refuse it. Turning this off restores "
             "today's node-id refusal exactly",
    )
    parser.add_argument(
        "--no-parent-cell-reattribution", action="store_false",
        dest="reattribute_shifted_parent_cells", default=True,
        help="Do not re-attribute a shifted parent cell (default: "
             "re-attribute). A parent cell's role is the sex its labelled "
             "column states, and sex is a statement-backed field, so a name "
             "recorded in the wrong cell (the mother in the father cell, or "
             "the father in the mother cell) leaves its node holding both "
             "sexes while only the merge winner decides the exported "
             "HUSB/WIFE slot. When exactly one stated value is corroborated "
             "by a document that also places the child's other parent in "
             "the complementary cell, the winner moves to it; the pass never "
             "adds, removes or re-points an edge and leaves an ambiguous or "
             "differently stated parent untouched. Turning this off keeps "
             "whichever cell the crawl recorded first",
    )
    parser.add_argument(
        "--no-same-content-duplicate-merge", action="store_false",
        dest="same_content_duplicate_merge", default=True,
        help="Do not collapse same-name identities that the same-content "
             "evidence proves are one person (default: collapse). The "
             "evidence is identical complete birth data (exact content), a "
             "family-less fragment whose recorded parent names are a subset "
             "of the fuller node's (a dropped cell, not a different "
             "statement), or two family-bearing nodes whose recorded "
             "families are the two halves of one union. Direct edges, the "
             "concurrent-union and fused-spouse markers, a differing "
             "year/place/sex/parent name and a third competing account all "
             "still refuse. Turning this off restores the legacy duplicate "
             "predicate and skips the final post-withhold merge run",
    )
    parser.add_argument(
        "--no-spouse-generation-conflict", action="store_false",
        dest="spouse_generation_conflict_guard", default=True,
        help="Do not withhold a marriage whose two same-surname grooms are "
             "ancestor and descendant of each other and whose two marriages are "
             "dated within one year (default: withhold). Name-only matching can "
             "resolve a register groom to his own father, so one marriage event "
             "reads as a bride married to both a father and his son; the guard "
             "withholds the later union with an INV-03 note on the bride and both "
             "grooms, keeping every Person node. Turning this off restores the "
             "pre-M069 recording exactly",
    )
    parser.add_argument(
        "--no-ambiguous-parent-spouse-guard", action="store_false",
        dest="ambiguous_parent_spouse_guard", default=True,
        help="Do not withhold a parent-child or spouse edge whose parent/spouse "
             "cell names a recorded identity only by shared name while the "
             "row's own stated child data contradicts that identity's recorded "
             "birth/death data (default: withhold). Such a cell names some "
             "other, unrecorded person; the guard records no parent-child edge "
             "and no spouse edge between the row's two cells, keeps both Person "
             "nodes with an INV-03 note, and logs one name-free ledger line. A "
             "cell that states its own birth data, or a row that states no "
             "child birth year, is untouched. Turning this off restores the "
             "pre-M097 linking exactly",
    )
    parser.add_argument(
        "--no-cross-row-family-guard", action="store_false",
        dest="cross_row_family_guard", default=True,
        help="Do not refuse a cross-row father/mother pairing in the exported "
             "families (default: refuse). A family may connect a father cell "
             "and a mother cell only when they co-occur in the same register "
             "row or family-sheet block, or the graph already records their "
             "marriage. Two parents reached through different rows are never "
             "paired merely because one child carries an edge from each; each "
             "row's own parent keeps its own family, both Person nodes and both "
             "edges surviving. Turning this off restores the pre-M097 union of "
             "every recorded parent exactly",
    )
    parser.add_argument(
        "--no-atomic-row-attribution", action="store_false",
        dest="atomic_row_attribution", default=True,
        help="Do not refuse a parent-child edge whose row states no birth data "
             "for the child while the child identity is dated by a different "
             "row and the row names its parent only by name (default: refuse). "
             "Such a row cannot prove its parents belong to the person the "
             "other row dated, so it would parent one row's child from "
             "another row's cells; the guard records no edge, keeps both "
             "Person nodes with an INV-03 note, and leaves the child's date "
             "intact. A row that states the child's own birth data, and a "
             "child no other row dated, are untouched. Turning this off "
             "restores the pre-M097 linking of the mixed-row shape exactly",
    )
    parser.add_argument(
        "--no-register-variant-dedup", action="store_false",
        dest="register_variant_dedup", default=True,
        help="Do not rejoin two register volumes' transcriptions of one child "
             "(default: rejoin). When a row states the same name, the same full "
             "birth date, the same birth place and the same two parent names as "
             "a child identity already minted in this run, the mention joins "
             "that identity instead of minting a second one under its own "
             "document-local suffix -- so a child transcribed twice keeps ONE "
             "family instead of a full family plus a mother-only half family. "
             "Exact canonical equality only: a differing day, a differing "
             "place, a year-only date or a different parent pair never merge. "
             "Turning this off restores the pre-M097 routing exactly",
    )
    parser.add_argument(
        "--no-impossible-fact-withholding", action="store_false",
        dest="impossible_fact_withholding", default=True,
        help="Do not withhold an impossible stated fact (default: withhold). "
             "A death DATE before the birth DATE and a birth year later than "
             "the person's own dated children cannot belong to that person; "
             "the pass withholds the FACT while keeping the person, the other "
             "facts and the surviving edges (INV-03). A withheld parent-child "
             "edge never suppresses an otherwise-supported death fact: the "
             "death-before-family pass reads a withheld child's stated birth, "
             "and a death-before-birth decision defers when the BIRTH is the "
             "side the children prove false. Turning this off restores the "
             "pre-M097 behaviour exactly (year-only death withhold only)",
    )
    parser.add_argument(
        "--no-day-level-birth-tolerance", action="store_false",
        dest="day_level_birth_tolerance", default=True,
        help="Do not tolerate a same-year day/month birth difference when "
             "merging duplicate identities (default: tolerate). Two sheets "
             "transcribing one person can disagree by a day or a month; the "
             "predicate otherwise compares year, month AND day, so the pair "
             "reads as incompatible and stays split. The tolerance compares the "
             "dates on year alone, so a same-year pair merges; a different "
             "year or a place conflict still refuses, and the fused-spouse and "
             "concurrent-union markers outrank it. Turning this off restores "
             "today's year+month+day comparison exactly",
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
    parser.add_argument("--max-requests", type=int, default=100, help="Request budget for this run (default 100). Not a hard cap: finishing the person being searched when the budget runs out can cost up to 3 requests per searched category plus --max-docs-per-person more -- 58 with the defaults, 13 with a single --categories")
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
             "error. Each category costs 3 requests per person, so narrowing this makes a run "
             "dramatically cheaper",
    )
    parser.add_argument(
        "--no-proximity-search", action="store_false",
        dest="proximity_search", default=True,
        help="Do not add ODESSA's proximity query (Given w/175 Surname) to the two exact name "
             "orders (default: add). The proximity query is what reaches a person named only by "
             "a given name on someone else's record -- a bare child row on their parents' "
             "family-group sheet -- because the family surname appears on the parents' rows but "
             "never next to the child. Turning it off restores the two-query search exactly",
    )
    parser.add_argument(
        "--search-subject", action="append", default=None, type=_search_subject,
        metavar="NAME",
        help="Also search this person by name as a terminal direct subject (repeatable); "
             "accepts 'Given Surname' or 'Surname, Given'. The search runs like a review "
             "recall seed: the person's own documents are read, their relatives are never "
             "enqueued, so the run's traversal is unchanged. The person may already be in the "
             "graph; unlike a recall seed this list is never suppressed for being already known",
    )
    parser.add_argument(
        "--no-blood-eligibility-gate", action="store_false",
        dest="blood_eligibility_gate", default=True,
        help="Search every discovered relative again (default: only the root's blood "
             "relatives, their spouses and those spouses' parents). This is the field "
             "rollback for the blood-affinal traversal gate: it restores the pre-gate "
             "eligibility exactly, so an entry outside the ring is searched instead of "
             "refused and retained. The counts-only scope artefact is still written",
    )
    parser.add_argument(
        "--allow-out-of-scope-subject", action="store_true",
        dest="allow_out_of_scope_subject", default=False,
        help="Admit an explicit --search-subject whose person is outside the blood-affinal "
             "ring as a terminal direct search instead of refusing the run pre-flight. "
             "The subject's own facts are searched; relatives its documents name are "
             "recorded but never enqueued, and the scope artefact records 'gated-override'",
    )
    parser.add_argument(
        "--ambiguity-fallback-max-requests", type=int, default=96,
        help="Request cap for the bounded one-hop affinal ambiguity fallback "
             "(default 96; 0 disables it)",
    )
    parser.add_argument(
        "--no-derive-child-search-subjects", action="store_false",
        dest="derive_child_search_subjects", default=True,
        help="Do not derive a surname-less family-sheet child's own name pair and "
             "search it as a terminal direct subject (default: derive). A bare child "
             "row names no surname, so the family sheet is the only place the pair can "
             "be derived; the child is then searched for its own facts exactly like an "
             "explicit --search-subject or recall seed. The derivation is subject-relative "
             "and placeholder-guarded. Turning this off skips the derived searches; the "
             "one pre-existing change this milestone also carries -- placeholder-aware "
             "family-surname recovery in extraction -- stays unconditional, so a sheet "
             "whose husband surname cell is a placeholder derives the wife's surname "
             "either way",
    )
    parser.add_argument(
        "--no-alternate-surname-search", action="store_false",
        dest="alternate_surname_search", default=True,
        help="Do not search a person's recorded alternate surname(s) as terminal direct "
             "subjects (default: search). A searched person's recorded geb. (maiden) or "
             "verh. (married) alternate surname is searched again for its own facts exactly "
             "like an explicit --search-subject or recall seed -- its relatives are never "
             "enqueued, so the run's traversal is otherwise unchanged. Names are compared "
             "exactly (canonical spelling), never by similarity. Turning this off restores "
             "the pre-M088 crawl exactly",
    )
    parser.add_argument("--village-filter", action="append", default=[], help="Only keep hits mentioning this place (repeatable)")
    parser.add_argument("--output-dir", type=Path, default=Path("odessa_results"), help="Directory for output files")
    parser.add_argument("--contact", help="Contact info to identify yourself in the User-Agent (e.g. an email address); required for crawl runs")
    parser.add_argument("--yes", action="store_true", help="Skip the interactive robots.txt confirmation prompt")
    parser.add_argument("--no-fetch-documents", action="store_true", help="Only use search-result snippets, never fetch full documents")
    parser.add_argument(
        "--no-verdict-migration", action="store_false",
        dest="verdict_migration", default=True,
        help="Do not re-anchor this run's review-verdict sidecar onto the fresh "
             "export's fact ids (default: re-anchor). After the review export is "
             "written, a sidecar that exists is migrated by appending one record "
             "per judgment whose stored fact id has shifted -- never rewriting or "
             "deleting a line -- and the checked/appended/skipped/unmatched counts "
             "are logged. Turning this off restores the pre-M066 behaviour exactly: "
             "the sidecar is left untouched and stays re-anchored only by the "
             "offline scripts",
    )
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
        "--no-place-enrichment", action="store_false",
        dest="place_enrichment", default=True,
        help="Write every GEDCOM PLAC value as the bare historic name only -- no "
             "MAP/LATI/LONG coordinates and no 'current name:' note from the curated "
             "place-enrichment dataset. Enrichment is on by default; this restores the "
             "pre-enrichment writer byte-for-byte",
    )
    parser.add_argument(
        "--gedcom-kinship", action="store_true",
        help="When GEDCOM is exported, also write <base>_kinship.ged: the blood and "
             "affinal kin plus the family closure needed to keep their FAM records whole. "
             "A third file next to the full and linked GEDCOMs; off by default",
    )
    parser.add_argument(
        "--gedcom-blood-relatives", action="store_true",
        help="When GEDCOM is exported, also write <base>_blood_relatives.ged: only the "
             "origin, blood relatives and their spouses -- no family closure, so a "
             "spouse's own parents stay out. Off by default; combines freely with the "
             "other GEDCOM flags",
    )
    parser.add_argument(
        "--gedcom-blood-spouse-parents", action="store_true",
        help="When GEDCOM is exported, also write <base>_blood_spouse_parents.ged: the "
             "blood-relatives set plus every parent of a spouse. Off by default",
    )
    parser.add_argument(
        "--gedcom-blood-spouse-parents-closure", action="store_true",
        help="When GEDCOM is exported, also write "
             "<base>_blood_spouse_parents_closure.ged: the family closure of the "
             "blood-spouse-parents set, so every FAM record stays whole. Off by default",
    )
    parser.add_argument(
        "--gedcom-export-all", action="store_true",
        help="When GEDCOM is exported, write every opt-in GEDCOM scope at once: "
             "equivalent to passing --gedcom-kinship, --gedcom-blood-relatives, "
             "--gedcom-blood-spouse-parents and "
             "--gedcom-blood-spouse-parents-closure together. The full and linked "
             "GEDCOMs are written as usual. Off by default",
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
    _register_review_migrate(subparsers)
    return parser


def _register_review_migrate(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``review-migrate`` parser (M066/S03/T03).

    The offline, zero-request projection of the export hook: it loads the
    same :class:`review_explorer.ReviewSession` the hook builds and calls
    the same ``migrate_verdicts`` with the same resolver, so an operator
    can print the dry-run report -- ``checked``/``appended``/``skipped``/
    ``unmatched`` -- against the real sidecar without spending a request
    and without writing a byte.  Registered with the cache / review-serve /
    review-harness / review-death-context pattern (``set_defaults(
    command=...)``, dispatched in :func:`main` before any crawl-argument
    validation).
    """
    parser = subparsers.add_parser(
        "review-migrate",
        help="Print the verdict-migration report for an export (dry run by default)",
        description="Re-anchor a <base>_review_verdicts.jsonl sidecar onto a "
                    "<base>_review.json export's current fact ids: one idempotent, "
                    "append-only pass. The default is a name-free dry run that "
                    "prints the checked/appended/skipped/unmatched counts and writes "
                    "nothing; --apply performs the append. The four scripts under "
                    "scripts/ remain available for the narrower per-identity "
                    "migrations; this command is the one the pipeline runs.",
    )
    parser.set_defaults(command="review-migrate")
    parser.add_argument(
        "--index", type=Path, required=True,
        help="Path to the <base>_review.json review index the sidecar belongs to "
             "(the same export the crawl writes)",
    )
    parser.add_argument(
        "--sidecar", type=Path, default=None,
        help="Path to the JSONL sidecar (default: derived from --index, i.e. the "
             "sibling <base>_review_verdicts.jsonl)",
    )
    parser.add_argument(
        "--apply", action="store_true",
        help="Append the re-anchored records; without it the run is a dry run that "
             "writes nothing",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Explicitly request the default: report the counts and write nothing. "
             "Conflicts with --apply",
    )


def _run_review_migrate(args: argparse.Namespace) -> int:
    """Run ``review-migrate``: one migration pass, counts to stdout.

    Exit codes mirror the offline scripts: 0 for a completed dry or applied
    pass, 2 for an unreadable/corrupt index, an unwritable sidecar, or the
    ``--apply``/``--dry-run`` conflict.  The printed line is exactly
    ``VerdictMigrationReport.summary_line()`` -- numbers only (INV-05), and
    the same shape the pipeline logs, so a run log and this report are
    directly comparable.  A missing sidecar is an empty pass
    (``checked=0``), the same as the hook's no-sidecar case.
    """
    if args.apply and args.dry_run:
        print(
            "review-migrate: error: --apply and --dry-run are mutually exclusive",
            file=sys.stderr,
        )
        return 2
    sidecar = args.sidecar if args.sidecar is not None else store_path_for_index(args.index)
    try:
        session = review_explorer.ReviewSession.load(args.index)
        report = migrate_verdicts(
            sidecar, session.resolve_fact_target, dry_run=not args.apply,
        )
    except (OSError, ValueError) as exc:
        # Name-free: the message carries a path or a parse reason, never a
        # record's key or comment (INV-05).
        print(f"review-migrate: error: {exc}", file=sys.stderr)
        return 2
    print(report.summary_line())
    return 0


def _gedcom_record_counts(path: Path) -> tuple[int, int]:
    """Count the INDI and FAM records in a written GEDCOM file.

    ``write_gedcom`` returns nothing and its only other consumer is the file
    itself, so the kinship log line reads the counts back from what was
    actually written rather than re-deriving the family filter -- a second
    copy of the scope rule would be free to drift from the writer's.
    """
    indi = fam = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("0 @"):
            continue
        if line.endswith(" INDI"):
            indi += 1
        elif line.endswith(" FAM"):
            fam += 1
    return indi, fam


def _history_snapshot_name(stem: str, timestamp: str, tool_sha: str) -> str:
    """The dated, sha-tagged filename for a history snapshot.

    ``timestamp`` is the run's wall clock (``YYYY-MM-DD-HHMM``), computed once
    per run so every variant snapshot shares it; ``tool_sha`` is the full git
    id, shortened to 12 chars for the filename. The date lives here (in the
    name), never in the file body, so the export's byte-identical re-run
    invariant is untouched.
    """
    return f"{stem}_{timestamp}_{tool_sha[:12]}.ged"


def _write_history_snapshot(output_dir: Path, source: Path, snapshot_name: str) -> Path:
    """Copy a just-written GEDCOM into ``<output_dir>/history/``.

    The copy is byte-for-byte, so it inherits the ``tool-sha`` header note
    the source already carries. Returns the snapshot path.
    """
    history_dir = output_dir / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    dest = history_dir / snapshot_name
    shutil.copy2(source, dest)
    return dest


def _review_export_type_ids(
    graph, root_id: str, config: CrawlConfig,
) -> dict[str, frozenset[str]]:
    """The six export-type memberships the review index stamps per person
    (M052/S06): ``full`` (every person), ``linked`` (the subject's
    connected component, the same membership the linked GEDCOM gets) and
    the four GEDCOM scope resolvers.

    Computed for EVERY review export, not only when the GEDCOM files are
    written -- the review index must be able to report the scopes even on
    a ``--formats review`` run.  The resolvers are read-only and the
    crawler already created the subject, so resolving the root here mints
    nobody on a real crawl.  Returned in canonical export-type order, the
    order the index serializes per person.
    """
    min_confidence = config.min_confidence_for_structural_fam
    return {
        "full": frozenset(person.id for person in graph.people()),
        "linked": frozenset(graph.connected_people(root_id)),
        "blood-relatives": frozenset(gedcom_blood_relatives_ids(graph, root_id)),
        "blood-spouse-parents": frozenset(
            gedcom_blood_spouse_parents_ids(graph, root_id, min_confidence)
        ),
        "blood-spouse-parents-closure": frozenset(
            gedcom_blood_spouse_parents_closure_ids(graph, root_id, min_confidence)
        ),
        "kinship": frozenset(
            kinship_family_closure_ids(graph, root_id, min_confidence)
        ),
    }


def _migrate_review_verdicts(
    config: CrawlConfig, review_index_path: Path, logger,
) -> VerdictMigrationReport | None:
    """M066/S03/T02: re-anchor this run's review-verdict sidecar, if any.

    Called from the export leg right after the review index is written, so
    the resolver is built from the export the reviewer Siedkamp actually open:
    ``ReviewSession.resolve_fact_target`` is the same three-tier order the
    explorer's read path applies, so the pipeline and the UI can never
    disagree about which fact a stored judgment names.  The pass itself is
    ``review_verdicts.migrate_verdicts`` (append-only, idempotent, dry-run
    capable) and its report carries counts only (INV-05).

    Returns the report, or ``None`` when the hook did nothing: the rollback
    flag (``--no-verdict-migration``) is set, no sidecar exists for this
    export base (a fresh run has no reviewer judgments yet), or the index /
    sidecar could not be read.  A failure here is logged name-free and never
    fails the run: the export is already written and complete, and the
    migration is additive repair that the next run (or an offline script)
    re-attempts -- swallowing it silently is what is forbidden, not the
    failure itself.
    """
    if not config.verdict_migration:
        return None
    sidecar = store_path_for_index(review_index_path)
    if not sidecar.exists():
        return None

    try:
        session = review_explorer.ReviewSession.load(review_index_path)
        report = migrate_verdicts(sidecar, session.resolve_fact_target)
    except (OSError, ValueError) as exc:
        # Name-free: the message can only carry the path/parse reason, never
        # a record's key or comment (INV-05).
        logger.warning(
            "Verdict migration skipped: %s. The sidecar is unchanged; the "
            "offline migration scripts can re-run it.",
            exc,
        )
        return None

    logger.info(report.summary_line())
    return report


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

    # --gedcom-export-all is a spelling convenience only: it selects every
    # opt-in GEDCOM scope at once. Resolving the alias onto the four
    # individual flags here (rather than teaching the export leg a second
    # concept) keeps one source of truth: the same four flags still gate
    # each write, and the alias is inert without the gedcom format exactly
    # like them.
    if args.gedcom_export_all:
        args.gedcom_kinship = True
        args.gedcom_blood_relatives = True
        args.gedcom_blood_spouse_parents = True
        args.gedcom_blood_spouse_parents_closure = True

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

    # The verdict-migration report (M066/S03/T03) dispatches on the same
    # pre-crawl terms: it reads an existing export and its sidecar, so it
    # never needs --given/--surname/--contact, never creates an
    # odessa_results dir, never prompts about robots.txt, and never fetches.
    if getattr(args, "command", None) == "review-migrate":
        return _run_review_migrate(args)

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
        exact_suffix_identity_route=args.exact_suffix_identity_route,
        reattach_death_before_family=args.reattach_death_before_family,
        split_concurrent_union_fathers=args.split_concurrent_union_fathers,
        merge_cross_document_rows=args.merge_cross_document_rows,
        rederive_missing_parent_edges=args.rederive_missing_parent_edges,
        reattribute_shifted_parent_cells=args.reattribute_shifted_parent_cells,
        same_content_duplicate_merge=args.same_content_duplicate_merge,
        childlist_row_provenance=args.childlist_row_provenance,
        surname_harvest_guard=args.surname_harvest_guard,
        source_less_mint_guard=args.source_less_mint_guard,
        parent_statement_identity_guard=args.parent_statement_identity_guard,
        agreeing_suffix_rejoin=args.agreeing_suffix_rejoin,
        spouse_generation_conflict_guard=args.spouse_generation_conflict_guard,
        ambiguous_parent_spouse_guard=args.ambiguous_parent_spouse_guard,
        cross_row_family_guard=args.cross_row_family_guard,
        atomic_row_attribution=args.atomic_row_attribution,
        register_variant_dedup=args.register_variant_dedup,
        impossible_fact_withholding=args.impossible_fact_withholding,
        residual_same_statement_merge=args.residual_same_statement_merge,
        day_level_birth_tolerance=args.day_level_birth_tolerance,
        verdict_migration=args.verdict_migration,
        max_requests=args.max_requests,
        search_strategy=args.strategy,
        request_delay_seconds=args.delay,
        max_docs_per_person=args.max_docs_per_person,
        search_subjects=tuple(args.search_subject or ()),
        blood_eligibility_gate=args.blood_eligibility_gate,
        allow_out_of_scope_subject=args.allow_out_of_scope_subject,
        ambiguity_fallback_max_requests=args.ambiguity_fallback_max_requests,
        derive_child_search_subjects=args.derive_child_search_subjects,
        alternate_surname_search=args.alternate_surname_search,
        categories=args.categories,
        proximity_search=args.proximity_search,
        village_filter=args.village_filter,
        output_dir=args.output_dir,
        contact=args.contact,
        fetch_full_documents=not args.no_fetch_documents,
        kinship_detail=args.kinship_detail,
        kinship_graph=not args.no_kinship_graph,
        place_enrichment=args.place_enrichment,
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
        try:
            graph = run_crawl(
                config, logger,
                document_texts=document_texts, snippet_texts=snippet_texts,
                inherited_document_urls=inherited_document_urls,
            )
        except EligibilityRefusalError as exc:
            # M093/S02 (SCOPE-01, admission case 2): the pre-flight refusal
            # fires before discover_form spends a request, so both call
            # sites report it loudly and exit non-zero rather than exporting
            # a silently incomplete run.
            print(f"error: {exc}", file=sys.stderr)
            return 2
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
        except EligibilityRefusalError as exc:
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
    # for an export that writes no GEDCOM and the review step sees
    # linked_ids=None -- the index stamps no badge field and stays
    # byte-identical to the pre-S03 shape. (The review step resolves the
    # subject itself below for the S06 export-type memberships; run_crawl
    # already created that Person, so the lookup adds nobody.)
    linked_ids: frozenset[str] | None = None
    if "gedcom" in config.export_formats:
        # The producing tool's SHA, resolved once and stamped into every
        # GEDCOM this run writes (deterministic -- the header is clock-free).
        # The run's wall clock is resolved once too and carried only in the
        # history snapshot *filenames*, never the file bodies.
        tool_sha = resolve_tool_sha()
        history_timestamp = datetime.now().strftime("%Y-%m-%d-%H%M")
        # The census origin, resolved once before the first write so all
        # three GEDCOMs annotate every INDI against the same person (S02
        # T03). The lookup is idempotent -- get_or_create_person with the
        # same (given, surname, variant_table, suffix=None) resolves back to
        # the exact Person run_crawl already created as the crawl subject,
        # and crawl.py resolves the root the same way -- so a real run adds
        # nobody. Resolving before the full write rather than after is what
        # keeps that file annotatable: the origin has to be in the graph
        # when it is written.
        variant_table = load_variant_table()
        root_person = graph.get_or_create_person(config.given_name, config.surname, variant_table, 0)
        ged_path = config.output_dir / f"{base_name}.ged"
        write_gedcom(
            graph, ged_path, config.min_confidence_for_structural_fam,
            root_id=root_person.id, tool_sha=tool_sha,
            enrich_places=config.place_enrichment,
        )
        logger.info("Wrote GEDCOM: %s", ged_path)
        _write_history_snapshot(
            config.output_dir, ged_path,
            _history_snapshot_name(base_name, history_timestamp, tool_sha),
        )

        # A second, additional GEDCOM restricted to the search subject's
        # own family-tree component -- drops same-named people whose
        # documents never actually linked back (e.g. a rejected conflicting
        # document, or an unrelated same-named family elsewhere), which
        # otherwise clutter the full export as disconnected people.
        linked_ids = frozenset(graph.connected_people(root_person.id))
        linked_ged_path = config.output_dir / f"{base_name}_linked.ged"
        write_gedcom(
            graph, linked_ged_path, config.min_confidence_for_structural_fam,
            only_person_ids=linked_ids, root_id=root_person.id, tool_sha=tool_sha,
            enrich_places=config.place_enrichment,
        )
        logger.info("Wrote GEDCOM (subject's linked relatives only): %s", linked_ged_path)
        _write_history_snapshot(
            config.output_dir, linked_ged_path,
            _history_snapshot_name(f"{base_name}_linked", history_timestamp, tool_sha),
        )

        # An optional third GEDCOM: the blood+affinal kin plus the family
        # closure that keeps every one of their FAM records whole. The
        # full and linked files above are written exactly as before -- this
        # flag never changes them.
        if args.gedcom_kinship:
            kinship_ids = kinship_family_closure_ids(
                graph, root_person.id, config.min_confidence_for_structural_fam,
            )
            kinship_ged_path = config.output_dir / f"{base_name}_kinship.ged"
            write_gedcom(
                graph, kinship_ged_path, config.min_confidence_for_structural_fam,
                only_person_ids=kinship_ids, root_id=root_person.id, tool_sha=tool_sha,
                enrich_places=config.place_enrichment,
            )
            indi_count, fam_count = _gedcom_record_counts(kinship_ged_path)
            logger.info(
                "Wrote GEDCOM (kinship family closure): %s (%d individuals, %d families)",
                kinship_ged_path, indi_count, fam_count,
            )
            _write_history_snapshot(
                config.output_dir, kinship_ged_path,
                _history_snapshot_name(f"{base_name}_kinship", history_timestamp, tool_sha),
            )

        # Three narrower, independently opt-in scopes. Each flag is
        # additive: the full, linked and kinship files above are written
        # exactly as before, and the flags combine freely. The scope
        # resolvers are shared with the graph/census exports (T01), so
        # these files cannot disagree with _kinship.ged about who is kin.
        blood_ged_path = config.output_dir / f"{base_name}_blood_relatives.ged"
        if args.gedcom_blood_relatives:
            blood_ids = gedcom_blood_relatives_ids(graph, root_person.id)
            write_gedcom(
                graph, blood_ged_path, config.min_confidence_for_structural_fam,
                only_person_ids=blood_ids, root_id=root_person.id, tool_sha=tool_sha,
                enrich_places=config.place_enrichment,
            )
            indi_count, fam_count = _gedcom_record_counts(blood_ged_path)
            logger.info(
                "Wrote GEDCOM (blood relatives): %s (%d individuals, %d families)",
                blood_ged_path, indi_count, fam_count,
            )
            _write_history_snapshot(
                config.output_dir, blood_ged_path,
                _history_snapshot_name(f"{base_name}_blood_relatives", history_timestamp, tool_sha),
            )

        blood_spouse_parents_ged_path = (
            config.output_dir / f"{base_name}_blood_spouse_parents.ged"
        )
        if args.gedcom_blood_spouse_parents:
            blood_spouse_parents_ids = gedcom_blood_spouse_parents_ids(
                graph, root_person.id, config.min_confidence_for_structural_fam,
            )
            write_gedcom(
                graph, blood_spouse_parents_ged_path,
                config.min_confidence_for_structural_fam,
                only_person_ids=blood_spouse_parents_ids, root_id=root_person.id, tool_sha=tool_sha,
                enrich_places=config.place_enrichment,
            )
            indi_count, fam_count = _gedcom_record_counts(blood_spouse_parents_ged_path)
            logger.info(
                "Wrote GEDCOM (blood relatives and spouse parents): %s "
                "(%d individuals, %d families)",
                blood_spouse_parents_ged_path, indi_count, fam_count,
            )
            _write_history_snapshot(
                config.output_dir, blood_spouse_parents_ged_path,
                _history_snapshot_name(
                    f"{base_name}_blood_spouse_parents", history_timestamp, tool_sha,
                ),
            )

        blood_spouse_parents_closure_ged_path = (
            config.output_dir / f"{base_name}_blood_spouse_parents_closure.ged"
        )
        if args.gedcom_blood_spouse_parents_closure:
            blood_spouse_parents_closure_ids = gedcom_blood_spouse_parents_closure_ids(
                graph, root_person.id, config.min_confidence_for_structural_fam,
            )
            write_gedcom(
                graph, blood_spouse_parents_closure_ged_path,
                config.min_confidence_for_structural_fam,
                only_person_ids=blood_spouse_parents_closure_ids,
                root_id=root_person.id, tool_sha=tool_sha,
                enrich_places=config.place_enrichment,
            )
            indi_count, fam_count = _gedcom_record_counts(
                blood_spouse_parents_closure_ged_path,
            )
            logger.info(
                "Wrote GEDCOM (blood-spouse-parents family closure): %s "
                "(%d individuals, %d families)",
                blood_spouse_parents_closure_ged_path, indi_count, fam_count,
            )
            _write_history_snapshot(
                config.output_dir, blood_spouse_parents_closure_ged_path,
                _history_snapshot_name(
                    f"{base_name}_blood_spouse_parents_closure", history_timestamp, tool_sha,
                ),
            )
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
        # Export-type membership (M052/S06): resolve the subject and all
        # six scopes for every review export, whether or not any GEDCOM
        # file is written.  run_crawl already created the subject, so this
        # get_or_create_person call returns that same Person and mints
        # nobody; the resolvers are read-only.
        review_root = graph.get_or_create_person(
            config.given_name, config.surname, load_variant_table(), 0,
        )
        export_type_ids = _review_export_type_ids(graph, review_root.id, config)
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
            export_type_ids=export_type_ids,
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
        # M066/S03/T02: the export above is this run's authoritative fact
        # ids, so the sidecar's stranded judgments are re-anchored right
        # here -- only when a sidecar exists, and append-only (the export
        # files themselves are never touched).  ``--no-verdict-migration``
        # restores the pre-M066 behaviour exactly.
        _migrate_review_verdicts(config, review_index_path, logger)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
