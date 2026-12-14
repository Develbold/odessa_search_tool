"""Talking to odessa3.org: form discovery, search execution, document fetch."""

from __future__ import annotations

import json
import logging

from bs4 import BeautifulSoup

from .config import ODESSA_BASE_URL, ODESSA_SEARCH_PAGE
from .http_client import CacheMissError, PoliteSession, RequestBudgetExceeded
from .models import SearchHit
from .parsing import parse_results, passes_village_filter
from .tui import CrawlState, Phase


def parse_search_form(html: str) -> dict:
    """Extract the search form's action URL, method, field names, and
    category display-name -> value map from the ODESSA search page HTML.

    Split out of ``discover_form`` so the offline ``odessa-tool cache
    reconstruct`` command can parse the *cached* search page: this
    function is pure HTML-in, config-dict-out -- no fetch, no session,
    no logging. Raises RuntimeError when no form is present (the same
    error ``discover_form`` has always raised for a formless page).
    """
    soup = BeautifulSoup(html, "lxml")

    form = None
    for f in soup.find_all("form"):
        if f.find("input", {"type": "text"}):
            form = f
            break
    if form is None:
        form = soup.find("form")
    if form is None:
        raise RuntimeError("Could not find a search form on the ODESSA search page.")

    action = form.get("action", "")
    method = form.get("method", "get").lower()

    if action.startswith("http"):
        action_url = action
    elif action.startswith("/"):
        action_url = ODESSA_BASE_URL + action
    else:
        action_url = ODESSA_BASE_URL + "/" + action

    query_input = form.find("input", {"type": "text"})
    query_field_name = query_input.get("name", "query") if query_input else "query"

    select_el = form.find("select")
    category_field_name = select_el.get("name", "db") if select_el else "db"

    category_map: dict[str, str] = {}
    if select_el:
        for opt in select_el.find_all("option"):
            display = opt.get_text(strip=True)
            value = opt.get("value", display)
            category_map[display] = value

    return {
        "action_url": action_url,
        "method": method,
        "query_field_name": query_field_name,
        "category_field_name": category_field_name,
        "category_map": category_map,
    }


def discover_form(session: PoliteSession, logger: logging.Logger) -> dict:
    """Fetch the ODESSA search page and extract the search form's action
    URL, method, field names, and category display-name -> value map.

    Done dynamically (rather than hardcoded) so the tool keeps working if
    the site's HTML changes shape. The parsing itself lives in
    ``parse_search_form``, shared with the offline ``cache reconstruct``
    command, which parses the cached search page instead of fetching.
    """
    logger.info("Fetching ODESSA search page to discover form parameters...")
    resp = session.get(ODESSA_SEARCH_PAGE)
    resp.raise_for_status()

    form_config = parse_search_form(resp.text)

    logger.info("  Form action    : %s", form_config["action_url"])
    logger.info("  Method         : %s", form_config["method"].upper())
    logger.info("  Query field    : %s", form_config["query_field_name"])
    logger.info("  Category field : %s", form_config["category_field_name"])
    logger.info("  Categories found: %d", len(form_config["category_map"]))
    logger.debug("  Category map: %s", json.dumps(form_config["category_map"], indent=2))

    return form_config


def run_search(
    session: PoliteSession,
    form_config: dict,
    name: str,
    category_display: str,
    category_value: str,
    logger: logging.Logger,
) -> list[SearchHit]:
    """Submit one name x category search and return the parsed hits."""
    params = {
        form_config["query_field_name"]: name,
        form_config["category_field_name"]: category_value,
    }

    try:
        # Provenance (R013): this window contains exactly one request, so
        # the record written into its cache entry names the search that
        # produced it. The finally clears the context no matter how the
        # request ends (success, network error, budget exceeded), so no
        # later, unrelated request can inherit it.
        session.search_context = {"search_name": name, "search_category": category_display}
        if form_config["method"] == "post":
            resp = session.post(form_config["action_url"], data=params)
        else:
            resp = session.get(form_config["action_url"], params=params)
        resp.raise_for_status()
        logger.debug("    -> %s (%s)", resp.url, resp.status_code)
    except RequestBudgetExceeded:
        raise
    except CacheMissError:
        # A cache-only replay abort (scripts/reexport_cache_only.py) is a
        # control-flow stop, not a per-request failure: re-raise so the
        # runner's abort handler fires instead of swallowing it as a
        # generic network error and finishing with empty results.
        raise
    except Exception as exc:  # network/HTTP errors shouldn't kill the whole crawl
        logger.warning("    Request failed for %r / %s: %s", name, category_display, exc)
        # Record the failure kind (never the message -- it may quote the
        # query) so the per-category outcome can distinguish "an order
        # errored" from "the category genuinely has no hits": any errored
        # order marks the category "error" even when other orders returned
        # hits (pinned by test_an_errored_order_records_error_even_when_
        # other_orders_hit), so a kept>0 "error" record is readable from
        # its own kept/hits counts.
        error_kinds = getattr(session, "search_error_kinds", None)
        if error_kinds is not None:
            error_kinds.append(type(exc).__name__)
        return []
    finally:
        session.search_context = None

    return parse_results(resp.text, name, category_display, resp.url)


def select_categories(
    category_map: dict[str, str], requested: list[str], logger: logging.Logger
) -> dict[str, str]:
    """Narrow the discovered category map down to the requested names.

    An empty ``requested`` means no restriction. Otherwise each name is
    matched **case-insensitively as a substring** of the display names
    the search form actually offers, so "bessarabian" finds "Bessarabian
    Collection" -- demanding the exact string with the exact casing for
    something the operator can only have read off a web page is hostile.

    A name matching no category, or more than one, raises rather than
    guessing: silently searching fewer categories than asked for (or
    none at all) would surface as an inexplicably empty crawl hours
    later, with nothing in the output pointing at the typo that caused
    it.
    """
    if not requested:
        return dict(category_map)

    valid = ", ".join(repr(display) for display in category_map)
    selected: dict[str, str] = {}
    for name in requested:
        needle = name.strip().casefold()
        matches = [display for display in category_map if needle in display.casefold()]
        if not matches:
            raise ValueError(
                f"No search category matches {name!r}. Categories offered by the site: {valid}."
            )
        if len(matches) > 1:
            ambiguous = ", ".join(repr(display) for display in matches)
            raise ValueError(
                f"Search category {name!r} is ambiguous -- it matches {ambiguous}. "
                "Give enough of the name to pick exactly one."
            )
        selected[matches[0]] = category_map[matches[0]]

    logger.info("Searching %d of %d categories: %s",
                len(selected), len(category_map), ", ".join(selected))
    return selected


#: How far, in query terms, the proximity search looks for the two name
#: parts.  ODESSA's query language measures distance in terms (punctuation
#: and whitespace are ignored), and ``w/n`` looks in either order.  A child
#: listed on a family-group sheet carries only a given name; the family
#: surname sits on the parents' rows, often dozens of terms away (a long
#: children list pushes it further).  Measured over 113,499 bare child rows
#: in the reviewed corpus (``.gsd/spikes/001/``), the maximum child-to-
#: family-surname distance is 157 terms, and live queries confirm ``w/100``
#: misses those sheets while the engine returns them exactly at their
#: measured distance.  175 covers that maximum with 18 terms of margin,
#: without widening so far that incidental near-matches dominate.
PROXIMITY_SEARCH_WINDOW = 175


def search_all_categories(
    session: PoliteSession,
    form_config: dict,
    given: str,
    surname: str,
    logger: logging.Logger,
    village_filter: list[str],
    max_hits_per_category: int,
    state: CrawlState | None = None,
) -> list[SearchHit]:
    """Search each selected category for the person, applying the village
    filter, and returning at most ``max_hits_per_category`` hits per
    category. Stops (re-raising) if the request budget runs out.

    Which categories those are comes from ``session.config.categories``
    (empty = all of them). It is read off the session rather than passed
    in because it is a property of the whole run, like the request
    budget the same session enforces, not of this one search -- and it
    can only be resolved here, against the display names discovered from
    the live form.

    ODESSA's search matches a query as a literal word-order-sensitive
    phrase, not a word-order-independent match. Structured vital-record
    tables (birth/marriage/cemetery/family-group listings -- most of the
    site) store names surname-first ("Kessler, Lydia" / "Kessler
    Lydia"), while prose (bibliography, narrative history) tends to use
    given-name-first order. Searching only one order silently misses
    whichever kind of source uses the other, so both orders are tried and
    merged here.

    The third query is ODESSA's documented proximity form
    (``Given w/175 Surname``), which finds the two name parts within a
    window in either order.  This is what reaches a person named only by a
    given name on someone else's record -- classically a bare child row on
    their parents' family-group sheet, where the family surname appears on
    the parents' rows but never next to the child.  The exact-phrase
    queries above cannot match that shape.  ``--no-proximity-search``
    turns the third query off and restores the two-query behaviour
    exactly.

    ``state``, when given, is told which category is in flight. This is
    the only place that knows: one call spends minutes here (every
    category, three queries each, every request throttled by --delay), so
    a display without it would sit blank for the bulk of every person.
    """
    given_first = f"{given} {surname}"
    surname_first = f"{surname} {given}"
    queries = [given_first]
    if surname_first != given_first:
        queries.append(surname_first)
    if session.config.proximity_search:
        # ``w/n`` is symmetric in ODESSA's grammar, so one proximity query
        # covers both name orders; the window is a constant, not a guess
        # made at the call site (see PROXIMITY_SEARCH_WINDOW).
        queries.append(f"{given} w/{PROXIMITY_SEARCH_WINDOW} {surname}")
    all_hits: list[SearchHit] = []
    outcomes = getattr(session, "search_outcomes", None)
    error_kinds = getattr(session, "search_error_kinds", None)
    categories = select_categories(form_config["category_map"], session.config.categories, logger)
    for index, (category_display, category_value) in enumerate(categories.items(), start=1):
        if state is not None:
            state.phase = Phase("searching", index, len(categories), category_display)
        before = len(error_kinds) if error_kinds is not None else 0
        seen_doc_urls: set[str] = set()
        kept: list[SearchHit] = []
        total_hits = 0
        for name in queries:
            hits = run_search(session, form_config, name, category_display, category_value, logger)
            total_hits += len(hits)
            for hit in hits:
                dedup_key = hit.document_url or f"{hit.title}|{hit.snippet[:200]}"
                if dedup_key in seen_doc_urls:
                    continue
                seen_doc_urls.add(dedup_key)
                if passes_village_filter(hit, village_filter):
                    kept.append(hit)
        if outcomes is not None:
            category_errors = error_kinds[before:] if error_kinds is not None else []
            outcome = "error" if category_errors else ("kept" if kept else "empty")
            # The orders are the search subjects the caller passed for this category
            # -- in a multi-person crawl these include relatives the crawl itself
            # discovered -- never a hit title, snippet or row text. The record is a
            # name-bearing personal-data artefact in the gitignored output directory,
            # never a tracked fixture (INV-05). ``orders`` is a list either way,
            # never ``None``.
            outcomes.append({
                "category": category_display,
                "orders": list(queries),
                "orders_attempted": len(queries),
                "hits": total_hits,
                "kept": len(kept),
                "outcome": outcome,
            })
        all_hits.extend(kept[:max_hits_per_category])
    return all_hits


def fetch_document(session: PoliteSession, url: str, logger: logging.Logger) -> str | None:
    """Fetch the full text of a linked document (snippets are too short
    for reliable relative extraction). Returns None on any failure."""
    if not url:
        return None
    # Read the accumulator once (R144 / FR-05); a session without telemetry
    # -- e.g. scripts/audit_missing_people.py's bare _StubSession -- is
    # tolerated, mirroring the search_outcomes getattr guard above.
    outcomes = getattr(session, "fetch_outcomes", None)
    try:
        resp = session.get(url)
        resp.raise_for_status()
    except RequestBudgetExceeded:
        raise
    except CacheMissError:
        raise
    except Exception as exc:
        if outcomes is not None:
            outcomes.append({
                "url": url,
                "outcome": "failed",
                "error_kind": type(exc).__name__,
            })
        logger.warning("    Failed to fetch document %s: %s", url, exc)
        return None

    if outcomes is not None:
        outcomes.append({"url": url, "outcome": "ok"})

    content_type = resp.headers.get("Content-Type", "")
    if "html" in content_type or resp.text.lstrip().startswith("<"):
        return BeautifulSoup(resp.text, "lxml").get_text(separator="\n")
    return resp.text
