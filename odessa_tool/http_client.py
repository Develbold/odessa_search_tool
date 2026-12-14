"""Politeness/safety layer for talking to odessa3.org.

odessa3.org's robots.txt disallows ``/collections/`` -- the path where
every real document and search result lives. This tool is used anyway, on
the basis of low-volume personal genealogical research (a decision made
deliberately by the operator, not something this code re-litigates). To
keep that use honest, every request:

  * goes through a single rate-limited session (``PoliteSession``),
  * is counted against a per-run budget (``max_requests``) -- a budget
    the crawl deliberately overshoots, by up to 58 requests with the
    default settings and fewer when ``--categories`` narrows the search,
    to finish the person it is in the middle of (see
    ``allow_over_budget`` below and README.md),
  * carries a descriptive User-Agent naming the tool and the operator's
    contact info, and
  * is preceded by an explicit on-screen disclosure/confirmation
    (``confirm_robots_disclosure``) before any network call is made.

See README.md for the full rationale.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from . import cache_store
from .config import DISALLOWED_PATH_PREFIX, CrawlConfig


class RequestBudgetExceeded(RuntimeError):
    """Raised once a crawl run has used its full request budget."""


class CacheMissError(RuntimeError):
    """A cache-only replay needed a response the cache does not hold.

    Raised by the cache-only session (scripts/reexport_cache_only.py) when
    ``--on-miss abort`` is in force and a requested response is absent from
    the warm cache. It is a control-flow abort, not a per-request failure:
    ``site.run_search``/``site.fetch_document`` re-raise it rather than
    swallowing it as a generic network error, so the runner's abort handler
    fires instead of the run silently completing with per-request warnings.
    The message carries only the method and URL -- never the POST body,
    whose query fields carry the searched person's name (INV-05).
    """


class _CachedResponse:
    """A minimal stand-in for ``requests.Response``, covering only what
    site.py actually reads off a response (``status_code``, ``url``,
    ``text``, ``headers.get(...)``, ``raise_for_status()``)."""

    def __init__(self, data: dict) -> None:
        self.status_code: int = data["status_code"]
        self.url: str = data["url"]
        self.text: str = data["text"]
        self.headers: dict = data.get("headers", {})

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error for url: {self.url}")


class PoliteSession:
    """A ``requests.Session`` wrapper enforcing rate limiting and a
    request-count budget, with retry/backoff for transient errors.

    The budget is not a hard cap: crawl.py sets ``allow_over_budget`` to
    let the person currently being searched finish (see below; INV-04 in
    ``odessa_tool.invariants`` states the rule, and
    ``soft_budget_overshoot()`` is the bound it's policed against).

    Every response is cached to disk (see ``CrawlConfig.cache_dir``), so
    a cache hit costs neither a slot in the request budget nor the
    inter-request delay -- re-running the same query (e.g. after a local
    code-only change, or resuming a run that hit its budget) replays
    from disk instead of re-fetching from the live site.

    All cache format knowledge (naming, compression, atomicity) lives in
    ``cache_store``: new entries are written gzip-compressed as
    ``<key>.json.gz``, reads transparently accept both the compressed
    format and the legacy plain ``<key>.json`` one, so a pre-migration
    cache replays with zero re-fetch. Each written entry embeds a
    ``"request"`` record (method, url, params, data, search_name,
    search_category, fetched-at) -- see ``_request_record`` below.

    Producers set ``search_context`` immediately before the single
    request-issuing call they make and clear it in a ``finally``, so the
    record carries the search that issued exactly that request and no
    later, unrelated request can inherit it. When nothing is set -- e.g.
    the search-page GET in ``site.discover_form`` -- the record honestly
    carries empty name/category strings: visible absence, never a guess.
    """

    def __init__(self, config: CrawlConfig, logger: logging.Logger):
        self.config = config
        self.logger = logger
        self.request_count = 0
        self.cache_hit_count = 0
        # Per-run per-category search telemetry (R143 / FR-04):
        # ``search_outcomes`` receives one ``{category, the caller's search
        # orders, counts, outcome}`` record per category searched (see
        # site.search_all_categories) and ``search_error_kinds`` receives the
        # exception type name for every swallowed per-request network/HTTP
        # failure, so a category whose orders all failed is distinguishable
        # from a genuinely empty one.  ``search_outcomes`` names the searched
        # subjects: a name-bearing personal-data artefact in the gitignored
        # output directory, never a tracked fixture (INV-05).
        self.search_outcomes: list[dict] = []
        self.search_error_kinds: list[str] = []
        # Per-document fetch telemetry (R144 / FR-05): ``fetch_outcomes``
        # receives one counts-only record per document fetch attempted by
        # ``site.fetch_document``, so a failed fetch (otherwise only a
        # WARNING and a None return) is distinguishable from a document
        # that was never linked.  Record shape is
        # ``{"url", "outcome"}`` on success and
        # ``{"url", "outcome", "error_kind"}`` on failure.  INV-05: the
        # URL, an outcome enum ("ok"/"failed") and the exception type
        # name only -- never any person text or exception message.
        self.fetch_outcomes: list[dict] = []
        self._last_request_at: float | None = None
        # Optional provenance for the request record written into cache
        # entries: producers (site.py's search path, crawl.py's document
        # fetches) set it immediately before the single request-issuing
        # call and clear it in a finally, so no request is ever attributed
        # to the wrong search. Empty strings are recorded when nothing is
        # set (e.g. form discovery) -- visible absence, never a guess.
        self.search_context: dict | None = None
        # Set by crawl.py once it decides to finish the person currently
        # being processed rather than abort mid-person: further requests
        # are allowed past max_requests (still counted, just not blocked),
        # so a search/document-fetch pass already underway can complete
        # instead of leaving that one person's data partial. crawl.py
        # restarts that pass from the beginning, so this costs some
        # requests over budget -- see odessa_tool.invariants.INV_04 and
        # soft_budget_overshoot() for the soft-policed bound and exactly
        # how it's computed. With the cache enabled, the restarted
        # requests already issued this run replay from disk; with
        # use_cache off, all of them are re-issued live.
        self.allow_over_budget = False

        # Per-run cache-read memo (D084): a re-hit of an already-read cache
        # key returns the SAME parsed _CachedResponse, so repeated hits of
        # the same response (same-named subjects' byte-identical search POST
        # keys, uncached error-document re-hits, over-budget search restart
        # re-reads) re-inflate no gzip and re-parse no JSON. Deliberately a
        # plain dict on the session instance -- the same per-run-store shape
        # as crawl.py's document_texts (INV-01's free re-read store) -- and
        # deliberately NOT an lru_cache: its lifetime is its bound, it dies
        # with the session and so can never leak across runs or processes,
        # and tests/conftest.py's autouse clear_memos fixture clears only
        # module-level lru_caches, so it is orthogonal by construction.
        self._read_memo: dict[str, _CachedResponse] = {}

        self.session = requests.Session()
        self.session.headers["User-Agent"] = config.user_agent

        retry = Retry(
            total=3,
            backoff_factor=1.5,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET", "POST"],
        )
        adapter = HTTPAdapter(max_retries=retry)
        self.session.mount("https://", adapter)
        self.session.mount("http://", adapter)

    def _throttle(self) -> None:
        if self._last_request_at is not None:
            elapsed = time.monotonic() - self._last_request_at
            remaining = self.config.request_delay_seconds - elapsed
            if remaining > 0:
                time.sleep(remaining)
        self._last_request_at = time.monotonic()

    def _check_budget(self, url: str) -> None:
        if self.request_count >= self.config.max_requests:
            if self.allow_over_budget:
                self.logger.debug(
                    "Over budget (%d/%d) but finishing the current person: %s",
                    self.request_count, self.config.max_requests, url,
                )
            else:
                raise RequestBudgetExceeded(
                    f"Request budget of {self.config.max_requests} exhausted "
                    f"before fetching {url!r}."
                )
        path = urlparse(url).path
        if path.startswith(DISALLOWED_PATH_PREFIX):
            self.logger.debug(
                "Fetching %s under robots.txt-disallowed path %s "
                "(personal-research use, per operator confirmation).",
                url,
                DISALLOWED_PATH_PREFIX,
            )

    def _cache_key(self, method: str, url: str, params: dict | None, data: dict | None) -> str:
        # Delegates to cache_store, which owns the key formula verbatim;
        # golden-digest tests pin it byte-identical to v1.
        return cache_store.cache_key(method, url, params, data)

    def _cache_read(self, key: str) -> _CachedResponse | None:
        """Read one cache entry, through the per-run read memo (D084).

        A re-hit of a key already read this session returns the SAME
        parsed ``_CachedResponse`` object -- re-inflating no gzip and
        re-parsing no JSON. Callers must not mutate a returned response:
        site.py and crawl.py only read ``status_code``/``url``/``text``,
        ``headers.get(...)`` and call ``raise_for_status()`` -- a
        mutation would leak across hits within the run exactly as a
        mutation of a ``document_texts`` entry would.

        Misses (absent, corrupt, malformed entries) are never memoized,
        so a mid-run write self-heals: a key absent or unreadable now may
        be written later this run by ``_cache_write`` (a live fetch), and
        the next hit must serve the fresh bytes with exactly one fresh
        disk read -- never a stale miss.

        The memo is a plain dict on this session instance -- per-session
        like crawl.py's ``document_texts``, not an ``lru_cache`` -- so
        tests/conftest.py's autouse clear_memos fixture (which clears
        only module-level lru_caches) is orthogonal by construction, and
        its lifetime IS its bound: it dies with the session, so it can
        never leak across runs or processes.

        The three guards stay before any memo or ``cache_store`` call:
        with ``refresh_cache`` set or ``use_cache``/``cache_dir`` off the
        session never touches the cache at all (the INV-04 guards in
        tests/test_invariants.py rely on that) -- a guard-disabled
        session never consults NOR populates the memo.
        """
        if self.config.refresh_cache or not self.config.use_cache or not self.config.cache_dir:
            return None
        if key in self._read_memo:
            return self._read_memo[key]
        data = cache_store.read_entry(self.config.cache_dir, key)
        if data is None:
            # Never memoized: the miss stays live for the rest of the run
            # so a mid-run write (a live fetch) is served next hit.
            return None
        try:
            parsed = _CachedResponse(data)
        except (KeyError, TypeError):
            # Malformed entries are a miss by contract -- never memoized.
            return None
        # Memoize only a successfully parsed response; re-hits then return
        # the same object (D084) without another disk read.
        self._read_memo[key] = parsed
        return parsed

    def _request_record(
        self, method: str, url: str, params: dict | None, data: dict | None
    ) -> dict:
        """The provenance record embedded in every written entry.

        ``params``/``data`` are recorded as None when absent (the cache
        *key* payload normalises them to {} instead -- that difference is
        part of the key formula). Name/category come from
        ``search_context`` when a producer set one, else empty strings.
        """
        context = self.search_context or {}
        return {
            "method": method,
            "url": url,
            "params": params or None,
            "data": data or None,
            "search_name": context.get("search_name", ""),
            "search_category": context.get("search_category", ""),
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    def _cache_write(
        self, key: str, resp: requests.Response, *,
        method: str, url: str, params: dict | None = None, data: dict | None = None,
    ) -> None:
        if not self.config.use_cache or not self.config.cache_dir or resp.status_code >= 400:
            return
        entry = {
            "status_code": resp.status_code,
            "url": resp.url,
            "text": resp.text,
            "headers": {"Content-Type": resp.headers.get("Content-Type", "")},
            "request": self._request_record(method, url, params, data),
        }
        cache_store.write_entry(self.config.cache_dir, key, entry)

    def get(self, url: str, **kwargs) -> requests.Response:
        params = kwargs.get("params")
        cache_key = self._cache_key("GET", url, params, None)
        cached = self._cache_read(cache_key)
        if cached is not None:
            self.cache_hit_count += 1
            self.logger.debug("GET  (cached) %s", url)
            return cached

        self._check_budget(url)
        self._throttle()
        self.request_count += 1
        self.logger.debug("GET  #%d %s", self.request_count, url)
        resp = self.session.get(url, timeout=kwargs.pop("timeout", 20), **kwargs)
        self._cache_write(cache_key, resp, method="GET", url=url, params=params)
        return resp

    def post(self, url: str, **kwargs) -> requests.Response:
        params = kwargs.get("params")
        data = kwargs.get("data")
        cache_key = self._cache_key("POST", url, params, data)
        cached = self._cache_read(cache_key)
        if cached is not None:
            self.cache_hit_count += 1
            self.logger.debug("POST (cached) %s", url)
            return cached

        self._check_budget(url)
        self._throttle()
        self.request_count += 1
        self.logger.debug("POST #%d %s", self.request_count, url)
        resp = self.session.post(url, timeout=kwargs.pop("timeout", 20), **kwargs)
        self._cache_write(cache_key, resp, method="POST", url=url, params=params, data=data)
        return resp


_DISCLOSURE_TEXT = f"""
================================================================================
 odessa3.org robots.txt disclosure
================================================================================
odessa3.org/robots.txt contains:

    User-agent: *
    Disallow: {DISALLOWED_PATH_PREFIX}
    Disallow: /img
    Disallow: /journal
    Disallow: /stoplist

Every real document and search result on the site lives under
{DISALLOWED_PATH_PREFIX!r}, which this tool needs to read in order to work.

This run proceeds anyway, on the basis that it is low-volume, manually
directed, personal genealogical research -- not indexing, mirroring, or
redistribution. To keep that true, this tool enforces a request budget
(which it can overshoot to finish the person it is searching when the
budget runs out, by 3 requests per searched category plus
--max-docs-per-person: up to 58 with the default settings, 13 when
--categories restricts the run to a single category) and a delay between
requests, and identifies itself with a descriptive User-Agent naming a
real contact:

    {{user_agent}}

By continuing you are taking responsibility for this use being consistent
with that description. If you are not comfortable with that, answer 'n'
below, or ask the site maintainers for permission first.
================================================================================
"""


def confirm_robots_disclosure(
    config: CrawlConfig, logger: logging.Logger, assume_yes: bool = False
) -> None:
    """Print the robots.txt conflict and rationale, and require the
    operator to confirm before any network activity starts.

    Raises SystemExit if the operator declines.
    """
    message = _DISCLOSURE_TEXT.format(user_agent=config.user_agent)
    for line in message.strip("\n").splitlines():
        logger.warning(line)

    if assume_yes:
        logger.info("--yes passed: proceeding without interactive confirmation.")
        return

    try:
        answer = input("Proceed under these terms? [y/N] ").strip().lower()
    except EOFError:
        answer = ""

    if answer not in ("y", "yes"):
        logger.error("Declined at robots.txt disclosure prompt; aborting.")
        raise SystemExit(1)
