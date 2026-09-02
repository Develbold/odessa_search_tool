"""Politeness/safety layer for talking to odessa3.org.

odessa3.org's robots.txt disallows ``/collections/`` -- the path where
every real document and search result lives. This tool is used anyway, on
the basis of low-volume personal genealogical research (a decision made
deliberately by the operator, not something this code re-litigates). To
keep that use honest, every request:

  * goes through a single rate-limited session (``PoliteSession``),
  * is counted against a hard per-run budget (``max_requests``),
  * carries a descriptive User-Agent naming the tool and the operator's
    contact info, and
  * is preceded by an explicit on-screen disclosure/confirmation
    (``confirm_robots_disclosure``) before any network call is made.

See README.md for the full rationale.
"""

from __future__ import annotations

import logging
import time
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from .config import CrawlConfig, DISALLOWED_PATH_PREFIX


class RequestBudgetExceeded(RuntimeError):
    """Raised once a crawl run has used its full request budget."""


class PoliteSession:
    """A ``requests.Session`` wrapper enforcing rate limiting and a hard
    request-count budget, with retry/backoff for transient errors."""

    def __init__(self, config: CrawlConfig, logger: logging.Logger):
        self.config = config
        self.logger = logger
        self.request_count = 0
        self._last_request_at: float | None = None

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

    def get(self, url: str, **kwargs) -> requests.Response:
        self._check_budget(url)
        self._throttle()
        self.request_count += 1
        self.logger.debug("GET  #%d %s", self.request_count, url)
        return self.session.get(url, timeout=kwargs.pop("timeout", 20), **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        self._check_budget(url)
        self._throttle()
        self.request_count += 1
        self.logger.debug("POST #%d %s", self.request_count, url)
        return self.session.post(url, timeout=kwargs.pop("timeout", 20), **kwargs)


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
redistribution. To keep that true, this tool enforces a hard request
budget and a delay between requests, and identifies itself with a
descriptive User-Agent naming a real contact:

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
