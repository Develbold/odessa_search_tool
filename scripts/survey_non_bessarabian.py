"""Survey the non-Bessarabian cached search responses, name-free.

Every cache entry written by ``http_client.PoliteSession`` carries a
``request`` provenance record whose ``search_category`` names the ODESSA
category a search was submitted under (``odessa_tool.config.ODESSA_CATEGORIES``).
This script enumerates those entries, drops the "Bessarabian Collection"
category (the one the live runs already cover), and classifies each
remaining search response as *empty* or *non-empty* on the literal banner
the ODESSA CGI emits when a category search finds nothing:

    "No information found in this category"

It then prints, per category, how many distinct names were searched and
how many responses came back empty vs non-empty, and lists the document
titles and URLs of every non-empty response. That is the whole point:
an offline answer to "which non-Bessarabian categories actually returned
data, and which documents exist in the cache".

INV-05 is binding on the output: what this script *prints* is name-free
(category names, counts, document titles and URLs only). With ``--index``
it additionally writes a name-match report -- per source category and per
known person, which documents reference them, with a snippet window -- but
that report carries names and snippets, so it is written *only* under the
gitignored ``--output-dir`` (default ``odessa_results/``) and never to
stdout or tracked files. Real genealogy data stays in the operator's
cache; this script measures and detects, it does not extract or mutate
the graph.

Usage:
  python scripts/survey_non_bessarabian.py
  python scripts/survey_non_bessarabian.py --cache-dir /path/to/.odessa_cache
  python scripts/survey_non_bessarabian.py --index /path/to/review/index.json
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import defaultdict
from pathlib import Path

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as scripts/compare_search_order.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

#: The category excluded from this survey (the live runs cover it).
BESSARABIAN_CATEGORY = "Bessarabian Collection"
#: The literal banner the ODESSA CGI emits when a category search has no
#: hits (see tests/fixtures/search_results_no_hits.html).
EMPTY_MARKER = "No information found in this category"


def _request_field(entry: dict | None, field: str) -> str:
    """Read one field of an entry's ``request`` record, ``""`` when absent.

    A pre-audit entry (no ``request`` record) or a recorded-but-empty
    field renders as the empty string, so a form-discovery GET (which
    carries no search context) is indistinguishable from a missing
    record here -- which is correct: neither is a category search.
    """
    request = (entry or {}).get("request") or {}
    return request.get(field) or ""


def search_category(entry: dict | None) -> str:
    """The ``search_category`` an entry was submitted under, ``""`` if none."""
    return _request_field(entry, "search_category")


def search_name(entry: dict | None) -> str:
    """The ``search_name`` an entry was submitted for, ``""`` if none."""
    return _request_field(entry, "search_name")


def is_non_bessarabian_search(entry: dict | None) -> bool:
    """Is ``entry`` a category search *outside* the Bessarabian Collection?

    A search response has a non-empty recorded ``search_category``; a
    form-discovery GET (or any entry with no search context) is not a
    search and is excluded, along with every Bessarabian search.
    """
    category = search_category(entry)
    return bool(category) and category != BESSARABIAN_CATEGORY


def classify_empty(text: str | None) -> bool:
    """Is a search response's text the ODESSA no-hits banner?

    A category search that found nothing returns the literal banner; any
    text that contains it is classified empty. A response carrying real
    document text (or anything else) is non-empty.
    """
    return EMPTY_MARKER in (text or "")


def matches_known_person(
    text: str | None,
    given: str,
    surname: str,
    variant_table: object | None = None,
) -> bool:
    """Name-only presence check (INV-02): does ``text`` reference a
    person named ``given`` ``surname``?

    Normalizes the document text and each name part through
    ``odessa_tool.normalization.normalize_name``, then reports a match
    when the normalized text contains the normalized given *and* surname
    as substrings (either order) *or* the variant-resolved canonical forms
    from ``odessa_tool.normalization.person_identity_key``.  A person
    whose spelling is a variant of a canonical form therefore matches a
    document carrying the canonical spelling.

    No edit distance, no graph mutation -- a pure predicate.  Two people
    who happen to share a name are each matched independently against a
    document and are never merged: the function holds no identity
    registry, it only tests one (given, surname) pair against one text.

    Returns ``False`` for blank text or a person missing either name part
    (D-08: a name-only key needs both parts to be matchable).
    """
    from odessa_tool.normalization import (
        _default_variant_table,
        normalize_name,
        person_identity_key,
    )

    normalized_text = normalize_name(text or "")
    if not normalized_text:
        return False

    table = variant_table if variant_table is not None else _default_variant_table()
    key = person_identity_key(given or "", surname or "", table)

    # A name whose raw spelling differs from its variant-resolved canonical
    # form matches a document carrying either spelling.  A blank part stays
    # out of the candidate set so a name missing a part can never match
    # (D-08).
    given_candidates = {normalize_name(given or ""), key.given}
    surname_candidates = {normalize_name(surname or ""), key.surname}

    def present(candidates) -> bool:
        return any(c and c in normalized_text for c in candidates)

    return present(given_candidates) and present(surname_candidates)


def survey(cache_dir: Path) -> dict[str, dict[str, int]]:
    """Classify every non-Bessarabian cached search, grouped by category.

    Returns ``{category: {"names": N, "empty": E, "non_empty": D}}`` where
    ``names`` counts the *distinct* searched names in that category and
    ``empty``/``non_empty`` count responses classified on the marker.
    Corrupt entries (``None``) and non-search entries are skipped.
    """
    from odessa_tool.cache_store import iter_entries

    names_by_category: dict[str, set[str]] = defaultdict(set)
    empty_by_category: dict[str, int] = defaultdict(int)
    non_empty_by_category: dict[str, int] = defaultdict(int)

    for _path, entry in iter_entries(cache_dir):
        if not is_non_bessarabian_search(entry):
            continue
        category = search_category(entry)
        name = search_name(entry)
        if name:
            names_by_category[category].add(name)
        if classify_empty(entry.get("text")):
            empty_by_category[category] += 1
        else:
            non_empty_by_category[category] += 1

    summary: dict[str, dict[str, int]] = {}
    for category in sorted(set(names_by_category) | set(empty_by_category)
                           | set(non_empty_by_category)):
        summary[category] = {
            "names": len(names_by_category[category]),
            "empty": empty_by_category[category],
            "non_empty": non_empty_by_category[category],
        }
    return summary


def extract_document_identities(text: str | None) -> list[tuple[str, str]]:
    """Return ``(title, document_url)`` pairs for every document a
    non-empty search response references.

    Reuses ``odessa_tool.parsing.parse_results`` so the survey measures
    exactly the selectors the real pipeline uses (``<h3>``/``<pre>``,
    ``<dt>``, ``<li.result>``, and the ``<p>`` fallback), and so the URLs
    come out absolutised the same way ``site.py`` would hand them to the
    fetch step.  A no-hits banner parses to no hits, so an empty response
    yields ``[]`` here as well.

    Titles and URLs are public source metadata, not personal data; the
    caller is responsible for keeping names and row text out of the output
    (INV-05).
    """
    from odessa_tool.parsing import parse_results

    hits = parse_results(text or "", search_name="", category_display="",
                         source_url="")
    return [(hit.title, hit.document_url) for hit in hits]


def document_inventory(
    cache_dir: Path,
) -> dict[str, list[tuple[str, str]]]:
    """Group the document identities referenced by every non-empty,
    non-Bessarabian search response, by category.

    Returns ``{category: [(title, document_url), ...]}`` for the documents
    that actually returned data.  Empty responses and Bessarabian/non-search
    entries contribute nothing.
    """
    from odessa_tool.cache_store import iter_entries

    by_category: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for _path, entry in iter_entries(cache_dir):
        if not is_non_bessarabian_search(entry):
            continue
        if classify_empty(entry.get("text")):
            continue
        category = search_category(entry)
        for title, url in extract_document_identities(entry.get("text")):
            by_category[category].append((title, url))
    return dict(by_category)


#: Default character radius on each side of a surname occurrence for the
#: report snippet window.  A snippet is a *short* context window, never the
#: full record (INV-05: the human report carries a window, not row text).
SNIPPET_RADIUS = 80

#: Gitignored output directory the name-bearing report is written under
#: (``odessa_results/`` -- INV-05: names and snippets only ever land there,
#: never in tracked files).
DEFAULT_REPORT_DIR = "odessa_results"
#: The report filename -- name-free, like the script source (INV-05).
REPORT_FILENAME = "non_bessarabian_name_match_report.md"


def extract_snippet(
    text: str | None,
    surname: str,
    given: str = "",
    radius: int = SNIPPET_RADIUS,
) -> str:
    """Return a short human-readable window from ``text`` around the first
    occurrence of ``surname`` (falling back to ``given``, then to the head
    of the text when neither appears verbatim).

    The search is case-insensitive on the raw text; a person whose spelling
    differs from the document's (variant resolved only for the *match*,
    never the snippet) still yields a representative window from the head
    of the record.  ``radius`` bounds the characters on each side.
    """
    text = text or ""
    if not text:
        return ""
    lowered = text.lower()
    needle = (surname or "").lower()
    idx = lowered.find(needle) if needle else -1
    if idx == -1:
        needle = (given or "").lower()
        idx = lowered.find(needle) if needle else -1
    if idx == -1:
        idx = 0
        needle = ""
    start = max(0, idx - radius)
    end = min(len(text), idx + max(len(needle), 0) + radius)
    return text[start:end]


def build_name_match_report(
    cache_dir: Path,
    export: object,
) -> dict:
    """Name-match every non-empty, non-Bessarabian cached search response
    against the known-person population of ``export`` (a ``ReviewExport``
    from ``review_harness.load_review_export``) and return a report.

    Returns ``{"matches": {category: {person_id: {...}}}, "unmatched":
    {category: [(title, url), ...]}}``.  Each matched person carries
    ``given``/``surname`` plus ``records`` -- one row per (person,
    document) with a ``title``, ``source_url`` and a ``snippet`` window
    around the surname occurrence.  Documents that returned data but
    matched *no* known person land in ``unmatched`` (unknown names are
    dropped from the per-person lists with this note rather than attached
    to a wrong person -- INV-02's no-guess rule).

    Matching reuses ``parse_results`` (the real selectors and URL
    absolutization) and ``matches_known_person`` (name-only, variant
    table), and never mutates the graph.
    """
    from odessa_tool.cache_store import iter_entries
    from odessa_tool.parsing import parse_results

    matches: dict[str, dict[str, dict]] = {}
    unmatched: dict[str, list[dict]] = {}

    people = export.people_by_id
    variant_table = export.variant_table

    for _path, entry in iter_entries(cache_dir):
        if not is_non_bessarabian_search(entry):
            continue
        if classify_empty(entry.get("text")):
            continue
        category = search_category(entry)
        hits = parse_results(entry.get("text") or "", search_name="",
                             category_display="", source_url="")
        for hit in hits:
            record = {
                "title": hit.title,
                "source_url": hit.document_url,
            }
            matched: list[tuple[str, str, str]] = []
            for person_id, person in people.items():
                given = person.get("primary_given") or ""
                surname = person.get("primary_surname") or ""
                if matches_known_person(hit.snippet, given, surname,
                                        variant_table):
                    matched.append((person_id, given, surname))
            if matched:
                for person_id, given, surname in matched:
                    entry_by_id = matches.setdefault(category, {})
                    person_entry = entry_by_id.setdefault(person_id, {
                        "given": given,
                        "surname": surname,
                        "records": [],
                    })
                    person_entry["records"].append({
                        **record,
                        "snippet": extract_snippet(hit.snippet, surname, given),
                    })
            else:
                unmatched.setdefault(category, []).append(record)

    return {"matches": matches, "unmatched": unmatched}


def render_name_match_report(report: dict) -> str:
    """Render a ``build_name_match_report`` result as markdown.

    Output is deterministic: categories, people (by surname then given)
    and records (by title) are sorted.  Names and snippets appear only in
    this rendered string, which callers write to the gitignored output
    dir (INV-05) -- never to stdout or tracked files.
    """
    lines: list[str] = ["# Non-Bessarabian name-match report", ""]

    matches = report.get("matches", {})
    if matches:
        lines.append("## Matches")
        lines.append("")
        for category in sorted(matches):
            lines.append(f"### {category}")
            lines.append("")
            people_by_id = matches[category]
            for person_id in sorted(
                people_by_id,
                key=lambda pid: (
                    people_by_id[pid]["surname"].lower(),
                    people_by_id[pid]["given"].lower(),
                ),
            ):
                person = people_by_id[person_id]
                lines.append(
                    f"#### {person['given']} {person['surname']}".strip()
                )
                lines.append("")
                for record in sorted(
                    person["records"], key=lambda r: r["title"]
                ):
                    lines.append(
                        f"- `{record['title']}` -- {record['source_url']}"
                    )
                    snippet = record["snippet"].replace("\n", " ")
                    lines.append(f"  snippet: `{snippet}`")
                lines.append("")

    unmatched = report.get("unmatched", {})
    if unmatched:
        lines.append("## Unmatched documents")
        lines.append("")
        lines.append(
            "The following documents returned data but referenced no known "
            "person (unknown names are dropped, not guessed)."
        )
        lines.append("")
        for category in sorted(unmatched):
            lines.append(f"### {category}")
            lines.append("")
            for record in sorted(
                unmatched[category], key=lambda r: r["title"]
            ):
                lines.append(
                    f"- `{record['title']}` -- {record['source_url']}"
                )
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def write_name_match_report(report: dict, output_dir: Path) -> Path:
    """Render ``report`` and write it under ``output_dir`` (created if
    missing).  Returns the written path.  The directory is gitignored
    (``odessa_results/``), so names and snippets never enter tracked files.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / REPORT_FILENAME
    report_path.write_text(render_name_match_report(report), encoding="utf-8")
    return report_path


def _print_inventory(inventory: dict[str, list[tuple[str, str]]]) -> None:
    if not inventory:
        print("\nNo document references in non-empty responses.")
        return
    print("\nPer-category document inventory (title -- URL):")
    for category in sorted(inventory):
        docs = inventory[category]
        print(f"  {category}: {len(docs)} document(s)")
        for title, url in docs:
            print(f"    - {title} -- {url}")


def _print_summary(summary: dict[str, dict[str, int]]) -> None:
    if not summary:
        print("No non-Bessarabian search responses in the cache.")
        return
    print("Per-category non-Bessarabian search summary "
          "(names searched / empty / non-empty):")
    for category in sorted(summary):
        row = summary[category]
        print(f"  {category}: names={row['names']} empty={row['empty']} "
              f"non-empty={row['non_empty']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Classify the non-Bessarabian cached search responses as empty "
            "or non-empty, per category, and lists the document titles and "
            "URLs of every non-empty response. Prints category names, "
            "counts, document titles and URLs only -- never a searched "
            "name or document text (INV-05)."
        )
    )
    parser.add_argument(
        "--cache-dir",
        default=None,
        help="Path to .odessa_cache directory "
             "(default: $ODESSA_CACHE_DIR or .odessa_cache)",
    )
    parser.add_argument(
        "--index",
        default=None,
        help="Path to the review-export index (review_harness.load_review_export) "
             "whose known-person population the name-match report is built "
             "against; when omitted, no name-match report is written",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Directory to write the name-match report under "
             "(default: odessa_results/, gitignored)",
    )
    args = parser.parse_args(argv)

    cache_dir = Path(args.cache_dir) if args.cache_dir else Path(
        os.environ.get("ODESSA_CACHE_DIR", ".odessa_cache")
    )
    if not cache_dir.is_dir():
        print(f"Cache directory not found: {cache_dir}", file=sys.stderr)
        print("No cache reachable from this worktree -- nothing to survey.",
              file=sys.stderr)
        return 0

    _print_summary(survey(cache_dir))
    _print_inventory(document_inventory(cache_dir))

    if args.index:
        from odessa_tool.review_harness import load_review_export

        export = load_review_export(args.index)
        output_dir = Path(args.output_dir) if args.output_dir else Path(
            DEFAULT_REPORT_DIR
        )
        report_path = write_name_match_report(
            build_name_match_report(cache_dir, export), output_dir
        )
        # Only the path is printed (name-free); names/snippets live in the
        # gitignored report file (INV-05).
        print(f"\nName-match report written to: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
