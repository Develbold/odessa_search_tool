"""Researcher-facing ``odessa-tool cache`` subcommands: list, invalidate,
migrate, reconstruct.

This module is the offline surface over what the on-disk cache holds
(R014): it never constructs a ``PoliteSession``, never issues a request,
never touches the network, and never needs the crawler's config at all.
It reads and rewrites only the operator's own cache directory and prints
counts, URLs and request-record fields -- never response text (INV-05:
real genealogy data stays in the operator's cache; the console shows
metadata only).

``reconstruct`` bootstraps request records for pre-audit entries fully
offline: the v1 cache key is sha256 of the request payload, so a derived
key matching a filename is cryptographic proof that payload produced the
entry. It imports only pure parsers (``site.parse_search_form`` and
``parsing.parse_results``) -- still no session is ever constructed.

Filter semantics (documented honestly):
- ``--name`` matches every whitespace-separated token casefold-contained
  in the recorded search name, order-insensitively ("Karl Stumpp" finds
  "Stumpp Karl" -- the same dual-name-order behaviour the tool itself
  searches with).
- ``--category`` matches as a case-insensitive substring of the recorded
  search category (mirroring ``--categories`` substring semantics).
- Entries without a request record (written before the provenance audit)
  match no name or category filter and are reachable only via an
  unfiltered ``list``.

Exit codes: 0 success (including a reconstruct run with zero matches --
honest zeros); 2 usage/argument errors (missing cache dir or names file,
a malformed names line, invalidate without a filter, a negative --limit);
1 when reconstruction cannot proceed against the cache as it stands
(search page not cached, or the cached search page holds no parseable
form). ``invalidate`` refuses to run with no filter unless ``--all`` is
given, and ``--dry-run`` lets the operator preview a destructive run.

The list command reads every entry file once -- seconds to a minute
offline over the real ~13k-entry cache, acceptable for an explicit
research command (documented in README).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import cache_store
from .config import ODESSA_SEARCH_PAGE
from .parsing import parse_results
from .site import parse_search_form

#: Shown for fields an entry genuinely does not have (pre-audit entries
#: carry no request record). A recorded-but-empty field (e.g. the honest
#: empty search context of a form-discovery GET) renders as an empty
#: string, so "-" and "" stay distinguishable on the line.
_MISSING = "-"


def entry_matches(entry: dict | None, name_tokens: list[str], category_sub: str) -> bool:
    """Does one parsed cache entry satisfy the list/invalidate filters?

    Reads the entry's ``request`` record (``{}`` when absent -- pre-audit
    entries). With no filters this is True for every entry. With a name
    filter, every filter token must appear casefold-contained in the
    recorded search name, so token order does not matter. With a category
    filter, the filter must appear casefold-contained in the recorded
    category. A pre-audit entry (or a recorded-but-empty field) therefore
    matches no name/category filter.
    """
    request = (entry or {}).get("request") or {}
    search_name = request.get("search_name") or ""
    search_category = request.get("search_category") or ""
    if name_tokens:
        folded_name = search_name.casefold()
        if not all(token.casefold() in folded_name for token in name_tokens):
            return False
    if category_sub and category_sub.casefold() not in search_category.casefold():
        return False
    return True


def _limit_arg(value: str) -> int:
    """--limit type: a non-negative int (0 = unlimited)."""
    try:
        limit = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid int value: {value!r}") from None
    if limit < 0:
        raise argparse.ArgumentTypeError(f"--limit must be >= 0 (0 = unlimited), got {limit}")
    return limit


def _add_cache_dir(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cache-dir", type=Path, default=argparse.SUPPRESS,
        help="Cache directory to operate on (default: the --cache-dir given before the "
             "subcommand, else .odessa_cache)",
    )


def register(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``cache`` parser (with its sub-subparsers) to the CLI.

    Each subcommand's ``--cache-dir`` defaults to ``argparse.SUPPRESS``
    so a root-level ``--cache-dir`` given before the subcommand is not
    clobbered by the subparser default -- the root parser already
    defaults to ``.odessa_cache``.
    """
    cache_parser = subparsers.add_parser(
        "cache",
        help="Offline maintenance of the on-disk response cache",
        description="Offline maintenance of the on-disk HTTP response cache: list what it "
                    "holds by name and category, invalidate entries by the same filters, "
                    "migrate plain v1 entries to compressed ones. Purely offline -- never "
                    "fetches, never sends requests",
    )
    cache_parser.set_defaults(command="cache")
    cache_sub = cache_parser.add_subparsers(dest="cache_command")

    list_parser = cache_sub.add_parser(
        "list", help="List cache entries with their request-record metadata",
        description="List cache entries as one line each (search name | category | status | "
                    "size | fetched-at | url). Reads every entry file once; prints metadata "
                    "only, never response text",
    )
    list_parser.add_argument(
        "--name", default="",
        help="Only show entries whose recorded search name contains every whitespace-separated "
             "token of this filter, case-insensitively and in any order (e.g. \"Karl Stumpp\" "
             "matches \"Stumpp Karl\"). Entries without a request record match no filter",
    )
    list_parser.add_argument(
        "--category", default="",
        help="Only show entries whose recorded search category contains this text "
             "(case-insensitive substring)",
    )
    list_parser.add_argument(
        "--limit", type=_limit_arg, default=100, metavar="N",
        help="Show at most N entries (default 100); 0 shows everything",
    )
    _add_cache_dir(list_parser)

    invalidate_parser = cache_sub.add_parser(
        "invalidate", help="Delete cache entries by name or category filter",
        description="Delete every cache entry (both the plain and the compressed file of a "
                    "matching key) selected by --name/--category, or everything with --all. "
                    "Refuses to run with no filter unless --all is given",
    )
    invalidate_parser.add_argument(
        "--name", default="",
        help="Only delete entries whose recorded search name contains every "
             "whitespace-separated token of this filter (any order, case-insensitive)",
    )
    invalidate_parser.add_argument(
        "--category", default="",
        help="Only delete entries whose recorded search category contains this text "
             "(case-insensitive substring)",
    )
    invalidate_parser.add_argument(
        "--all", action="store_true", help="Delete every entry in the cache directory",
    )
    invalidate_parser.add_argument(
        "--dry-run", action="store_true",
        help="Print exactly what would be deleted and delete nothing",
    )
    _add_cache_dir(invalidate_parser)

    migrate_parser = cache_sub.add_parser(
        "migrate", help="Convert plain v1 cache entries to compressed ones, in place",
        description="Compress every plain v1 cache entry in place (zero re-fetch: the read "
                    "path accepts both formats). Crash-safe and idempotent; corrupt entries "
                    "are left in place and warned about on stderr",
    )
    _add_cache_dir(migrate_parser)

    reconstruct_parser = cache_sub.add_parser(
        "reconstruct",
        help="Bootstrap request records for pre-audit entries, fully offline",
        description="Derive the exact request payload keys for the given names x the "
                    "categories of the cached search form x both name orders, and write "
                    "reconstructed request records into the matching entries that lack one. "
                    "A filename key match is cryptographic proof of the request that produced "
                    "the entry. Purely offline -- needs the search page already in the cache, "
                    "never fetches; never overwrites an entry that already carries a record",
    )
    reconstruct_parser.add_argument(
        "--names-file", type=Path, required=True,
        help="File with one 'Given Surname' per line ('#' comments and blank lines allowed). "
             "It holds real search names -- keep it untracked and never commit it (the same "
             "rule as scripts/compare_extraction.py's --subjects file)",
    )
    _add_cache_dir(reconstruct_parser)


def dispatch(args: argparse.Namespace) -> int:
    """Run the selected cache subcommand. Returns the process exit code."""
    action = getattr(args, "cache_command", None)
    if action is None:
        print("error: odessa-tool cache needs a subcommand: list, invalidate, migrate or "
              "reconstruct (try: odessa-tool cache --help)", file=sys.stderr)
        return 2
    cache_dir = getattr(args, "cache_dir", None) or Path(".odessa_cache")
    if action == "list":
        return cmd_list(args, cache_dir)
    if action == "invalidate":
        return cmd_invalidate(args, cache_dir)
    if action == "migrate":
        return cmd_migrate(args, cache_dir)
    if action == "reconstruct":
        return cmd_reconstruct(args, cache_dir)
    print(f"error: unknown cache subcommand: {action}", file=sys.stderr)
    return 2


def _check_cache_dir(cache_dir: Path) -> Path | None:
    """Resolve the cache directory, or None (after an error print) if absent."""
    base = Path(cache_dir)
    if not base.is_dir():
        print(f"error: cache directory does not exist: {base}", file=sys.stderr)
        return None
    return base


def _request_fields(entry: dict | None) -> tuple[str, str, str, str]:
    """(search_name, search_category, fetched_at, url) for one entry.

    The url is the request record's url -- what was requested, which is
    also what the cache key was computed from -- falling back to the
    entry body's stored url for pre-audit entries.
    """
    entry = entry or {}
    request = entry.get("request") or {}
    name = request.get("search_name") or ""
    category = request.get("search_category") or ""
    fetched_at = request.get("at") or ""
    url = request.get("url") or entry.get("url") or ""
    return name, category, fetched_at, url


def _format_line(path: Path, entry: dict | None) -> str:
    """One output line: search_name | category | status | size | fetched-at | url."""
    name, category, fetched_at, url = _request_fields(entry)
    status = (entry or {}).get("status_code", _MISSING)
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return (f"{name or _MISSING} | {category or _MISSING} | {status} | {size} "
            f"| {fetched_at or _MISSING} | {url or _MISSING}")


def _sort_key(pair: tuple[Path, dict | None]) -> tuple[str, str, str, str]:
    """Deterministic order: (search_name, category, url, filename).

    Pre-audit entries (empty name/category) sort first; the empty-string
    key is what keeps them grouped together ahead of recorded entries.
    """
    path, entry = pair
    name, category, _fetched_at, url = _request_fields(entry)
    return (name, category, url, path.name)


def _collect(cache_dir: Path, name_tokens: list[str], category_sub: str,
             match_unreadable: bool) -> tuple[list[tuple[Path, dict | None]], int, int]:
    """Scan the cache once: matching (path, entry) pairs, total files, total bytes.

    Unreadable (corrupt) entries never match a filter and produce no
    line; with ``match_unreadable`` (--all) they still contribute their
    file to the deletion set via their filename.
    """
    pairs: list[tuple[Path, dict | None]] = []
    total_entries = 0
    total_bytes = 0
    for path, entry in cache_store.iter_entries(cache_dir):
        total_entries += 1
        try:
            total_bytes += path.stat().st_size
        except OSError:
            pass
        if entry is None:
            if match_unreadable:
                pairs.append((path, None))
            continue
        if entry_matches(entry, name_tokens, category_sub):
            pairs.append((path, entry))
    pairs.sort(key=_sort_key)
    return pairs, total_entries, total_bytes


def cmd_list(args: argparse.Namespace, cache_dir: Path) -> int:
    base = _check_cache_dir(cache_dir)
    if base is None:
        return 2
    pairs, total_entries, total_bytes = _collect(
        base, (args.name or "").split(), args.category or "", match_unreadable=False,
    )
    limit = args.limit
    shown = pairs if limit == 0 else pairs[:limit]
    for path, entry in shown:
        print(_format_line(path, entry))
    print(f"{len(shown)} shown of {len(pairs)} matching "
          f"({total_entries} total entries, {total_bytes} bytes on disk)")
    if limit > 0 and len(pairs) > limit:
        print(f"... and {len(pairs) - limit} more (use --limit 0)")
    return 0


def _key_from_path(path: Path) -> str:
    """The cache key encoded in an entry filename (either format)."""
    name = path.name
    if name.endswith(cache_store.GZ_SUFFIX):
        return name[: -len(cache_store.GZ_SUFFIX)]
    return name[: -len(cache_store.PLAIN_SUFFIX)]


def _files_for_keys(cache_dir: Path, keys: set[str]) -> list[Path]:
    """Every entry file (plain and compressed) that exists for these keys."""
    files: list[Path] = []
    for key in sorted(keys):
        for path in cache_store.entry_paths(cache_dir, key):
            if path.exists():
                files.append(path)
    return files


def cmd_invalidate(args: argparse.Namespace, cache_dir: Path) -> int:
    base = _check_cache_dir(cache_dir)
    if base is None:
        return 2
    name_tokens = (args.name or "").split()
    category_sub = args.category or ""
    if not (args.all or name_tokens or category_sub):
        print("error: cache invalidate needs a filter (--name and/or --category) or --all; "
              "refusing to delete the whole cache by accident", file=sys.stderr)
        return 2

    pairs, _total_entries, _total_bytes = _collect(
        base, name_tokens, category_sub, match_unreadable=args.all,
    )
    keys = {_key_from_path(path) for path, _entry in pairs}
    files = _files_for_keys(base, keys)
    bytes_reclaimed = sum(_safe_size(path) for path in files)

    for path, entry in pairs:
        if entry is not None:
            print(_format_line(path, entry))
    if args.dry_run:
        print(f"dry run: would remove {len(files)} files ({bytes_reclaimed} bytes); "
              "nothing deleted")
        return 0

    for path in files:
        path.unlink()
    print(f"removed {len(files)} files ({bytes_reclaimed} bytes reclaimed)")
    return 0


def _safe_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _warn_corrupt_remaining(cache_dir: Path) -> list[str]:
    """Filenames of plain entries still unreadable after migrate.

    ``cache_store.migrate`` compresses every parseable plain entry and
    leaves corrupt ones untouched, so whatever plain file still fails to
    parse afterwards is exactly a corrupt entry. The filenames are
    opaque sha256 hashes -- no personal data (INV-05).
    """
    names: list[str] = []
    for path in sorted(Path(cache_dir).iterdir()):
        if not (path.is_file() and path.name.endswith(cache_store.PLAIN_SUFFIX)):
            continue
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            names.append(path.name)
    return names


def cmd_migrate(args: argparse.Namespace, cache_dir: Path) -> int:
    try:
        counts = cache_store.migrate(cache_dir)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"migrate counts: {counts}")
    delta = counts["bytes_before"] - counts["bytes_after"]
    print(f"cache size: {counts['bytes_before']} -> {counts['bytes_after']} bytes "
          f"(delta {delta:+d})")
    for name in _warn_corrupt_remaining(cache_dir):
        print(f"warning: corrupt cache entry left in place: {name}", file=sys.stderr)
    return 0


def _load_names(path: Path) -> list[tuple[str, str]]:
    """Read one 'Given Surname' pair per line from ``path``; blank lines
    and lines starting with '#' are skipped. A line with fewer than two
    whitespace-separated words is a loud error naming the file and line.

    Mirrors scripts/compare_extraction.py's ``load_subjects`` loader (the
    D-09 untracked-inputs convention: the file holds the researcher's
    real search names and must never be committed). One deliberate
    difference: the offending line's text is *not* echoed into the error
    -- the console output of this command is metadata-only by contract,
    and a malformed line may itself be a real name fragment (INV-05).
    """
    names: list[tuple[str, str]] = []
    for line_number, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            raise ValueError(
                f"{path}:{line_number}: expected 'Given Surname', got a line with "
                "fewer than two words (line text withheld -- INV-05)"
            )
        names.append((parts[0], " ".join(parts[1:])))
    return names


def _swap_scheme(url: str) -> str | None:
    """The other scheme of an http(s) URL, or None for anything else.

    docs/open_tasks.md section 8: the site's result pages link http://
    URLs, the v1 cache key was computed on that requested URL, and the
    stored final URL is https:// (requests followed the redirect).
    Document entries are therefore looked up under both keys.
    """
    if url.startswith("https://"):
        return "http://" + url[len("https://"):]
    if url.startswith("http://"):
        return "https://" + url[len("http://"):]
    return None


def _reconstructed_record(method: str, url: str, params: dict | None, data: dict | None,
                          search_name: str, search_category: str) -> dict:
    """The request record shape ``PoliteSession._request_record`` writes,
    marked as reconstructed -- and with no ``at`` field: the fetch time
    is genuinely unknown and must not be fabricated."""
    return {
        "method": method,
        "url": url,
        "params": params,
        "data": data,
        "search_name": search_name,
        "search_category": search_category,
        "reconstructed": True,
    }


def cmd_reconstruct(args: argparse.Namespace, cache_dir: Path) -> int:
    """Bootstrap request records for pre-audit entries, fully offline.

    Every entry written before the provenance audit carries no request
    record, so day-one ``cache list --name X`` over a fully migrated
    cache would return nothing. The v1 keys make the request payload
    recoverable in one direction: sha256(json payload) matches a
    filename, so a key match is cryptographic proof the payload produced
    that entry. For each name in the names file (file order) x each
    category of the cached search form (form option order) x both name
    orders, the exact request payload key ``PoliteSession`` computes is
    derived and looked up; hits whose entry lacks a record gain one
    marked ``"reconstructed": true``. Entries already carrying a record
    are never touched.

    Each reconstructed search response is then parsed (with the same
    ``parse_results`` the crawl uses) and its hit document URLs are
    looked up under both the parsed-URL key and the scheme-swapped key
    (the site links http://, the key was computed on that, the stored
    final URL is https://), bootstrapping the document entries' records
    from the hit's search name/category. The search-page entry itself
    gets a reconstructed record with an honestly empty name/category.

    Reports counts only -- never a name (INV-05). Zero matches is a
    valid outcome, not an error.
    """
    base = _check_cache_dir(cache_dir)
    if base is None:
        return 2
    names_path = args.names_file
    if not names_path.is_file():
        print(f"error: names file does not exist: {names_path}", file=sys.stderr)
        return 2
    try:
        names = _load_names(names_path)
    except ValueError as exc:
        # UnicodeDecodeError (a binary names file) is a ValueError
        # subclass -- a malformed file is a usage error, not a traceback.
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        # Exists but unreadable (permissions): same usage-error path.
        print(f"error: cannot read names file {names_path}: {exc}", file=sys.stderr)
        return 2

    page_key = cache_store.cache_key("GET", ODESSA_SEARCH_PAGE)
    page_entry = cache_store.read_entry(base, page_key)
    if page_entry is None:
        print("error: search page not in cache -- reconstruction needs it to discover "
              "the search form offline (run a crawl once, or fetch the search page)",
              file=sys.stderr)
        return 1
    try:
        form = parse_search_form(page_entry.get("text") or "")
    except RuntimeError as exc:
        print(f"error: the cached search page holds no parseable search form ({exc}); "
              "reconstruction cannot proceed offline", file=sys.stderr)
        return 1

    # The candidate search keys, in the deterministic order the names
    # file and the form's option order define. ``candidates.setdefault``
    # deduplicates repeated names (duplicate lines, identical name
    # orders) and identical (name, category) derivations.
    candidates: dict[str, dict] = {}
    for given, surname in names:
        for category_display, category_value in form["category_map"].items():
            given_first = f"{given} {surname}"
            surname_first = f"{surname} {given}"
            orders = ([given_first] if given_first == surname_first
                      else [given_first, surname_first])
            for name in orders:
                payload = {
                    form["query_field_name"]: name,
                    form["category_field_name"]: category_value,
                }
                if form["method"] == "post":
                    key = cache_store.cache_key("POST", form["action_url"], None, payload)
                    params, data = None, payload
                else:
                    key = cache_store.cache_key("GET", form["action_url"], payload, None)
                    params, data = payload, None
                candidates.setdefault(key, {
                    # Uppercase, the way PoliteSession's request records
                    # spell it (the key itself is computed with the
                    # uppercase literal above -- cache_key is
                    # case-sensitive, and PoliteSession always passes
                    # "GET"/"POST").
                    "method": form["method"].upper(),
                    "url": form["action_url"],
                    "params": params,
                    "data": data,
                    "search_name": name,
                    "search_category": category_display,
                })

    counts = {
        "names": len(names),
        "keys_tried": len(candidates),
        "matches": 0,
        "searches_reconstructed": 0,
        "documents_reconstructed": 0,
        "search_page_reconstructed": 0,
        "skipped_already_recorded": 0,
    }
    # (entry, candidate) for every search entry reconstructed just now,
    # in candidate order -- the doc pass walks them deterministically.
    reconstructed: list[tuple[dict, dict]] = []
    for key, candidate in candidates.items():
        entry = cache_store.read_entry(base, key)
        if entry is None:
            continue
        counts["matches"] += 1
        if entry.get("request"):
            counts["skipped_already_recorded"] += 1
            continue
        entry["request"] = _reconstructed_record(
            candidate["method"], candidate["url"], candidate["params"], candidate["data"],
            candidate["search_name"], candidate["search_category"],
        )
        cache_store.write_entry(base, key, entry)
        counts["searches_reconstructed"] += 1
        reconstructed.append((entry, candidate))

    # Document entries: keyed on the hit's URL the way the crawl fetched
    # it (plain GET, no params). Tried under both schemes; first
    # deterministic match wins. The record's url stays the entry's own
    # stored (final) URL -- the one URL this response vouches for; the
    # requested (key) URL is the fallback when the entry carries none.
    # Both are verifiable from the entry itself; nothing is invented.
    for entry, candidate in reconstructed:
        hits = parse_results(
            entry.get("text") or "",
            candidate["search_name"],
            candidate["search_category"],
            candidate["url"],
        )
        for hit in hits:
            doc_url = hit.document_url
            if not doc_url:
                continue
            for lookup_url in filter(None, (doc_url, _swap_scheme(doc_url))):
                doc_key = cache_store.cache_key("GET", lookup_url)
                doc_entry = cache_store.read_entry(base, doc_key)
                if doc_entry is None:
                    continue
                if doc_entry.get("request"):
                    counts["skipped_already_recorded"] += 1
                    break
                doc_entry["request"] = _reconstructed_record(
                    "GET", doc_entry.get("url") or lookup_url, None, None,
                    hit.search_name, hit.category,
                )
                cache_store.write_entry(base, doc_key, doc_entry)
                counts["documents_reconstructed"] += 1
                break

    # The search-page entry itself: provable offline (its key derives
    # from a constant URL) and honestly empty of name/category, exactly
    # like the live form-discovery GET's record.
    if page_entry.get("request"):
        counts["skipped_already_recorded"] += 1
    else:
        page_entry["request"] = _reconstructed_record(
            "GET", ODESSA_SEARCH_PAGE, None, None, "", ""
        )
        cache_store.write_entry(base, page_key, page_entry)
        counts["search_page_reconstructed"] += 1

    print(f"reconstruct counts: {counts}")
    return 0