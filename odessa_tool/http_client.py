"""Politeness/safety layer for talking to odessa3.org.

odessa3.org's robots.txt disallows ``/collections/`` -- the path where
every real document and search result lives. This tool is used anyway, on
the basis of low-volume personal genealogical research (a decision made
deliberately by the operator, not something this code re-litigates). To
keep that use honest, every request:

  * goes through a single rate-limited session (``PoliteSession``),
  * is counted against a per-run budget (``max_requests``) -- a budget
    the crawl deliberately overshoots, by up to 42 requests with the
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

import hashlib
import json
import logging
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from .config import CrawlConfig, DISALLOWED_PATH_PREFIX


class RequestBudgetExceeded(RuntimeError):
    """Raised once a crawl run has used its full request budget."""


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
    """

    def __init__(self, config: CrawlConfig, logger: logging.Logger):
        self.config = config
        self.logger = logger
        self.request_count = 0
        self.cache_hit_count = 0
        self._last_request_at: float | None = None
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
        payload = json.dumps(
            {"method": method, "url": url, "params": params or {}, "data": data or {}},
            sort_keys=True, default=str,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _cache_path(self, key: str) -> Path | None:
        if not self.config.use_cache or not self.config.cache_dir:
            return None
        return self.config.cache_dir / f"{key}.json"

    def _cache_read(self, key: str) -> _CachedResponse | None:
        if self.config.refresh_cache:
            return None
        path = self._cache_path(key)
        if path is None or not path.exists():
            return None
        try:
            return _CachedResponse(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, KeyError):
            return None

    def _cache_write(self, key: str, resp: requests.Response) -> None:
        path = self._cache_path(key)
        if path is None or resp.status_code >= 400:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "status_code": resp.status_code,
            "url": resp.url,
            "text": resp.text,
            "headers": {"Content-Type": resp.headers.get("Content-Type", "")},
        }
        path.write_text(json.dumps(data), encoding="utf-8")

    def get(self, url: str, **kwargs) -> requests.Response:
        cache_key = self._cache_key("GET", url, kwargs.get("params"), None)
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
        self._cache_write(cache_key, resp)
        return resp

    def post(self, url: str, **kwargs) -> requests.Response:
        cache_key = self._cache_key("POST", url, kwargs.get("params"), kwargs.get("data"))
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
        self._cache_write(cache_key, resp)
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
budget runs out, by 2 requests per searched category plus
--max-docs-per-person: up to 42 with the default settings, 12 when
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
