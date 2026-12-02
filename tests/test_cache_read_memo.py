"""Unit battery for the per-run cache-read memo in ``PoliteSession._cache_read``.

Contract (D084): within one PoliteSession, a repeated GET/POST of the same
cache key returns the SAME parsed ``_CachedResponse`` object and
``cache_store.read_entry`` runs exactly once per distinct key -- repeated
hits re-inflate no gzip and re-parse no JSON, while the on-disk entry
format, the v1 key formula, atomic writes, and the guarded behaviour
(refresh_cache / use_cache / cache_dir) stay untouched. A memo hit costs
neither a request-budget slot nor the inter-request delay, and
``cache_hit_count`` keeps its per-served-request meaning.

Misses (absent, corrupt, malformed entries) are NEVER memoized, so a
mid-run write self-heals, and an uncached error response (status >= 400,
never written by ``_cache_write``) re-reads disk and re-fetches live per
hit exactly as it did before the memo.

The memo is a plain dict on the session instance -- per-session like
crawl.py's ``document_texts``, not an ``lru_cache`` -- so
tests/conftest.py's autouse ``clear_memos`` fixture (which clears only
module-level lru_caches) is orthogonal by construction, and its lifetime
IS its bound: no cross-session or module-level state exists.

The second half of the module (below the Crawl-level marker) pins the same
contract through the REAL crawl: ``crawl.run_crawl`` driving the real
``site.py`` functions (discover_form/run_search/fetch_document are never
monkeypatched here) over a REAL seeded cache, with a counting proxy on
``cache_store.read_entry``. One disk read per distinct cached key per
session, the shared document fetched once (INV-01), never-cached error
document keys re-read per hit, and graph parity between the seed and the
replay run.

INV-01 orthogonality (the two per-run stores never substitute for one
another): ``document_texts`` -- crawl.py's per-run dict keyed by URL --
serves per-subject TEXT reuse (a shared document is fetched once and its
processed text is re-read in memory per subject); the memo -- a per-session
dict keyed by cache key -- serves per-key DISK-read reuse. The shared
register's second subject costs zero transport calls and zero disk reads
because ``document_texts`` holds it; a never-cached error document is
re-read per hit because neither store can hold it (its fetch fails, so it
never enters ``document_texts``, and status >= 400 is never written to the
cache). The INV-01 invariants battery (tests/test_invariants.py) and the
document-reuse tests (tests/test_crawl_document_reuse.py) must pass
UNMODIFIED -- the verify command proves it.

INV-05: no real personal data anywhere below -- names are synthetic-pool
or non-name synthetic strings, and every response body is synthetic text
(scripts/scan_personal_data.py discipline).
"""

import json
import logging
import time
from types import SimpleNamespace

import pytest
import requests

from odessa_tool import cache_store, crawl
from odessa_tool.config import ODESSA_BASE_URL, ODESSA_SEARCH_PAGE, CrawlConfig
from odessa_tool.http_client import PoliteSession, RequestBudgetExceeded, _CachedResponse
from odessa_tool.site import parse_search_form

from .conftest import load_fixture


def _session(max_requests=5, tmp_path=None, request_delay_seconds=0, **overrides):
    config = CrawlConfig(
        given_name="Test",
        surname="Person",
        contact="test@example.invalid",
        max_requests=max_requests,
        request_delay_seconds=request_delay_seconds,
        cache_dir=tmp_path,
        **overrides,
    )
    return PoliteSession(config, logging.getLogger("test_cache_read_memo"))


def _session_for(tmp_path, **overrides):
    """A session whose cache_dir is genuinely None (config-level), even
    though a caller-seeded warm entry exists on disk under tmp_path --
    proving the guard, not a missing directory, keeps the memo away."""
    return _session(tmp_path=None, **overrides)


class _StubResponse:
    """Minimal response stand-in: exactly what PoliteSession reads."""

    def __init__(self, url: str, text: str, status_code: int = 200) -> None:
        self.status_code = status_code
        self.url = url
        self.text = text
        self.headers: dict[str, str] = {"Content-Type": "text/html"}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error for url: {self.url}")


def _install_transport_stub(monkeypatch, text="synthetic response body", status_code=200):
    """Class-level requests.Session.get/post stub (D-13 pattern from
    tests/test_http_client.py): the session under test owns a real
    requests.Session, so there is no instance to patch directly. Returns
    the (method, url) call log -- the proof nothing re-fetched."""
    calls: list[tuple[str, str]] = []

    def _stub_get(self, url, **kwargs):
        calls.append(("GET", url))
        return _StubResponse(url, text, status_code)

    def _stub_post(self, url, **kwargs):
        calls.append(("POST", url))
        return _StubResponse(url, text, status_code)

    monkeypatch.setattr(requests.Session, "get", _stub_get)
    monkeypatch.setattr(requests.Session, "post", _stub_post)
    return calls


def _count_read_entry(monkeypatch) -> dict[str, int]:
    """Counting proxy over ``cache_store.read_entry``, per cache key.

    Patched on the cache_store module attribute: http_client resolves
    ``cache_store.read_entry`` at call time (``from . import cache_store``),
    so a module-attribute patch captures exactly the calls the memoized
    path makes. Counts through to the real reader.
    """
    counts: dict[str, int] = {}
    real = cache_store.read_entry

    def counting(cache_dir, key):
        counts[key] = counts.get(key, 0) + 1
        return real(cache_dir, key)

    monkeypatch.setattr(cache_store, "read_entry", counting)
    return counts


def _seed_entry(cache_dir, key, text):
    """Write one warm valid entry directly, the way a live fetch's
    ``_cache_write`` would leave it on disk."""
    cache_store.write_entry(
        cache_dir, key,
        {
            "status_code": 200,
            "url": "seeded://synthetic",
            "text": text,
            "headers": {"Content-Type": "text/html"},
            "request": {},
        },
    )


_CACHE_URL = "https://odessa3.org/collections/example/doc.html"
_SEARCH_URL = "https://odessa3.org/cgi-bin/search.exe"
_SEARCH_DATA = {"query": "synthetic search query"}


# ---- a/b: repeated hits of one key serve the same object, one disk read --

def test_repeated_get_serves_the_same_object_with_one_disk_read(monkeypatch, tmp_path):
    # Warm cache: the entry the repeat pass replays was written by an
    # earlier run, so within this session EVERY get is a hit and the whole
    # pass costs exactly one disk read. (The live-fetch-first shape, with
    # its miss+hit=2 total, is pinned by the miss self-heal test below.)
    calls = _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    _seed_entry(tmp_path, key, "synthetic warm body")
    session = _session(tmp_path=tmp_path)

    responses = [session.get(_CACHE_URL) for _ in range(4)]

    assert calls == []                     # nothing re-fetched: every get a hit
    assert reads[key] == 1                 # exactly one disk read for that key
    for resp in responses[1:]:
        assert resp is responses[0]        # every hit returns the IDENTICAL object
    assert responses[0].text is responses[1].text  # ...including the same .text str
    assert isinstance(responses[0], _CachedResponse)  # the parsed response, re-served
    assert session.cache_hit_count == 4
    assert session.request_count == 0
    assert len(session._read_memo) == 1


def test_repeated_post_gets_the_same_post_parity_treatment(monkeypatch, tmp_path):
    # The search keys are POSTs (both name orders of a same-named subject
    # issue byte-identical ones), so the memo must behave identically on
    # the post path. Parity pin for ``post``, same warm-entry shape as the
    # GET test above.
    calls = _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    key = cache_store.cache_key("POST", _SEARCH_URL, None, _SEARCH_DATA)
    _seed_entry(tmp_path, key, "synthetic warm search body")
    session = _session(tmp_path=tmp_path)

    responses = [
        session.post(_SEARCH_URL, data=_SEARCH_DATA) for _ in range(3)
    ]

    assert calls == []                     # nothing re-fetched: every post a hit
    assert reads[key] == 1
    for resp in responses[1:]:
        assert resp is responses[0]
        assert resp.text is responses[0].text
    assert session.cache_hit_count == 3
    assert session.request_count == 0
    assert len(session._read_memo) == 1


# ---- c: memo hits cost no budget slot and no delay -----------------------

def test_memo_hits_are_neutral_to_budget_and_delay(monkeypatch, tmp_path):
    def _no_sleep(seconds):
        raise AssertionError(f"time.sleep called with {seconds!r}")

    monkeypatch.setattr(time, "sleep", _no_sleep)
    calls = _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    _seed_entry(tmp_path, key, "synthetic warm body")
    # max_requests=0: any live attempt would raise instantly; the delay is
    # 5s so a _throttle call would try to sleep -- the memo hit takes the
    # cached-return path before _check_budget/_throttle ever run.
    session = _session(max_requests=0, tmp_path=tmp_path, request_delay_seconds=5.0)

    responses = [session.get(_CACHE_URL) for _ in range(3)]  # must not raise

    assert calls == []      # every get was a hit; nothing re-fetched
    assert reads[key] == 1  # one disk read serves the whole repeat pass
    assert session.request_count == 0
    assert session.cache_hit_count == 3
    for resp in responses[1:]:
        assert resp is responses[0]


def test_budget_exceeded_still_raises_on_the_live_path_at_zero_budget(monkeypatch, tmp_path):
    # Control for the neutrality pin above: with no cache entry at all, the
    # zero budget must still bite -- the memo changes nothing about it.
    _install_transport_stub(monkeypatch)
    session = _session(max_requests=0, tmp_path=tmp_path)
    with pytest.raises(RequestBudgetExceeded):
        session.get(_CACHE_URL)


# ---- d: the guards never consult nor populate the memo -------------------

def test_use_cache_false_never_consults_nor_populates_the_memo(monkeypatch, tmp_path):
    calls = _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    _seed_entry(tmp_path, key, "synthetic warm body")
    # cache_dir left pointing at the seeded dir on purpose: the use_cache
    # guard, not a missing directory, must keep the cache-and-memo away.
    session = _session(tmp_path=tmp_path, use_cache=False)

    for _ in range(3):
        session.get(_CACHE_URL)

    assert reads == {}                 # the cache was never touched at all
    assert session._read_memo == {}    # nor was the memo populated
    assert session.cache_hit_count == 0
    assert calls == [("GET", _CACHE_URL)] * 3  # every get went live


def test_cache_dir_none_never_consults_nor_populates_the_memo(monkeypatch, tmp_path):
    calls = _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    # A warm entry exists on disk under tmp_path, but the config's
    # cache_dir is None -- only a truly disabled session must not care.
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    _seed_entry(tmp_path, key, "synthetic warm body")
    session = _session_for(tmp_path)

    for _ in range(3):
        session.get(_CACHE_URL)

    assert reads == {}
    assert session._read_memo == {}
    assert session.cache_hit_count == 0
    assert calls == [("GET", _CACHE_URL)] * 3
    # the seeded entry was the only file on disk; the None-cache run wrote nothing
    assert [p.name for p in sorted(tmp_path.iterdir())] == [f"{key}.json.gz"]


def test_refresh_cache_re_fetches_live_every_time_and_leaves_the_memo_empty(
    monkeypatch, tmp_path
):
    calls = _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    _seed_entry(tmp_path, key, "synthetic warm body")
    session = _session(tmp_path=tmp_path, refresh_cache=True)

    first = session.get(_CACHE_URL)
    second = session.get(_CACHE_URL)

    assert reads == {}                 # always-fresh: the entry is never read
    assert session._read_memo == {}    # therefore never memoized
    assert session.cache_hit_count == 0
    assert calls == [("GET", _CACHE_URL)] * 2  # the second get re-fetched too
    assert first.text == "synthetic response body"
    assert second.text == "synthetic response body"
    assert first is not second         # live responses, each its own object


# ---- e: misses are never memoized; a mid-run write self-heals ------------

def test_miss_is_never_memoized_and_self_heals_after_a_midrun_write(monkeypatch, tmp_path):
    calls = _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    session = _session(tmp_path=tmp_path)

    first = session.get(_CACHE_URL)     # absent key: live fetch writes the entry
    assert len(calls) == 1
    assert reads[key] == 1              # one miss
    assert session._read_memo == {}     # the miss was never memoized

    second = session.get(_CACHE_URL)    # one fresh disk read of the fresh bytes
    assert reads[key] == 2              # miss + one hit = 2 across three gets
    assert len(calls) == 1              # the fetch was NOT repeated
    assert isinstance(second, _CachedResponse)
    assert second.text == "synthetic response body"

    third = session.get(_CACHE_URL)     # a memo hit: the counter stays put
    assert reads[key] == 2
    assert third is second
    assert session.cache_hit_count == 2


# ---- f: a corrupt entry is a miss by contract and heals, never poisons ---

def test_corrupt_entry_is_a_miss_and_heals_via_the_live_overwrite(monkeypatch, tmp_path):
    calls = _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    (tmp_path / f"{key}.json.gz").write_bytes(b"\x1f\x8b garbage-not-gzip")
    session = _session(tmp_path=tmp_path)

    first = session.get(_CACHE_URL)     # corrupt => miss; live fetch overwrites
    assert reads[key] == 1
    assert len(calls) == 1
    assert session._read_memo == {}     # the corrupt read was never memoized

    second = session.get(_CACHE_URL)    # the healed entry, read exactly once
    assert reads[key] == 2
    assert len(calls) == 1
    assert second.text == "synthetic response body"

    third = session.get(_CACHE_URL)     # memo hit: the poisoned state is gone
    assert reads[key] == 2
    assert third is second


# ---- g: a malformed-but-parseable entry never escapes a KeyError ----------

def test_malformed_entry_takes_the_keyerror_path_and_never_escapes(monkeypatch, tmp_path):
    calls = _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    # Parseable JSON *missing "status_code"*: read_entry hands back a dict,
    # and _CachedResponse(data) raises KeyError -- the malformed path. It
    # must surface as a miss (None), never as an escaped exception.
    (tmp_path / f"{key}.json").write_text(
        json.dumps({"url": _CACHE_URL, "text": "malformed body", "headers": {}}),
        encoding="utf-8",
    )
    session = _session(tmp_path=tmp_path)

    first = session.get(_CACHE_URL)     # must not raise; live fetch heals
    assert reads[key] == 1
    assert len(calls) == 1
    assert session._read_memo == {}     # the malformed read was never memoized

    second = session.get(_CACHE_URL)    # healed on disk: one fresh read, memoized
    assert reads[key] == 2
    assert len(calls) == 1
    assert second.text == "synthetic response body"

    third = session.get(_CACHE_URL)
    assert reads[key] == 2
    assert third is second
    assert session.cache_hit_count == 2


# ---- h: an uncached error response is re-read and re-fetched per hit -----

def test_uncached_error_response_is_never_written_and_never_memoized(monkeypatch, tmp_path):
    calls = _install_transport_stub(monkeypatch, status_code=404)
    reads = _count_read_entry(monkeypatch)
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    session = _session(tmp_path=tmp_path)  # 3 gets must fit the budget's 5

    statuses = [session.get(_CACHE_URL).status_code for _ in range(3)]

    assert statuses == [404, 404, 404]
    assert reads[key] == 3     # every get re-read disk: misses are never memoized
    assert len(calls) == 3     # every get re-fetched live, a budget slot each
    assert session.request_count == 3
    assert session.cache_hit_count == 0
    assert session._read_memo == {}     # the error response was never memoized
    assert list(tmp_path.iterdir()) == []  # status >= 400 is never written


# ---- i: keys are isolated; interleaved keys each cost one disk read ------

def test_cross_key_isolation_interleaved_gets(monkeypatch, tmp_path):
    _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    key_a = cache_store.cache_key("GET", _CACHE_URL, None, None)
    url_b = "https://odessa3.org/collections/example/other-doc.html"
    key_b = cache_store.cache_key("GET", url_b, None, None)
    _seed_entry(tmp_path, key_a, "synthetic doc a body")
    _seed_entry(tmp_path, key_b, "synthetic doc b body")
    session = _session(tmp_path=tmp_path)

    r1 = session.get(_CACHE_URL)
    r2 = session.get(url_b)
    r3 = session.get(_CACHE_URL)
    r4 = session.get(url_b)

    assert reads[key_a] == 1            # one disk read per distinct key
    assert reads[key_b] == 1
    assert r3 is r1                     # repeats within a key are the same object
    assert r4 is r2
    assert r1 is not r2                 # different keys, different objects
    assert r1.text == "synthetic doc a body"
    assert r2.text == "synthetic doc b body"
    assert len(session._read_memo) == 2
    assert session.cache_hit_count == 4


# ---- j: the memo is per-session; no cross-session or module-level state ---

def test_session_isolation_second_session_performs_its_own_first_disk_read(
    monkeypatch, tmp_path
):
    _install_transport_stub(monkeypatch)
    reads = _count_read_entry(monkeypatch)
    key = cache_store.cache_key("GET", _CACHE_URL, None, None)
    _seed_entry(tmp_path, key, "synthetic warm body")

    session1 = _session(tmp_path=tmp_path)
    first = session1.get(_CACHE_URL)
    assert reads[key] == 1              # session1's one disk read
    assert len(session1._read_memo) == 1

    session2 = _session(tmp_path=tmp_path)
    assert session2._read_memo == {}    # nothing module-level carried over
    replayed = session2.get(_CACHE_URL)
    assert reads[key] == 2              # session2's own first disk read
    assert replayed is not first        # no cross-session object sharing
    assert replayed.text == first.text

    again = session2.get(_CACHE_URL)    # session2's memo now serves its re-hit
    assert reads[key] == 2
    assert again is replayed


# --------------------------------------------------------------------------
# Crawl-level replay proof (T02, D084). Per MEM164: the seed run drives
# crawl.run_crawl with a map-based fake requests.Session whose served bytes
# PoliteSession._cache_write seeds into EXACT cache keys (no key mirroring);
# the replay run drives a second real crawl over the same cache_dir with a
# Raising-sentinel transport so a live request is structurally impossible,
# while a counting proxy on cache_store.read_entry records (key) -> reads.
# The REAL site.py functions (discover_form/run_search/fetch_document) run
# unreplaced -- the search page is the committed fixture parsed by the real
# parse_search_form, and the result pages copy search_results_h3_pre.html's
# shape (an <h3> header holding the document link, a <pre> with the record).
#
# The searched pair: the root subject AND his father -- two same-named
# subjects issuing BYTE-IDENTICAL search keys in BOTH name orders. The
# fixture's family sheet names both generations identically (the son is the
# same-sheet collision split, created but not re-searched: the BFS visited
# gate is canonical, INV-02), and the sheet's prose line states the father
# surname-first ("son of Moosbeck Jakob", as register prose does), whose
# no-comma split issues the second searched name "Moosbeck Jakob" -- so both
# subjects search "Jakob Moosbeck"/"Moosbeck Jakob" and the second subject's
# search keys hit the keys the first subject wrote.
# --------------------------------------------------------------------------

_FORM_PAGE = load_fixture("search_form_page.html")
_FORM = parse_search_form(_FORM_PAGE)
_ACTION_URL = _FORM["action_url"]
_CATEGORY_VALUE = _FORM["category_map"]["Bessarabian Collection"]

_SHARED_URL = "https://odessa3.org/collections/bess/synthetic_shared_sheet.txt"
_MISSING_URL = "https://odessa3.org/collections/bess/synthetic_missing_doc.txt"

# The shared family-sheet document: the root (the husband) is the crawl
# subject for sheet emission, the son row names the identical string
# (a same-sheet collision split), the father row gives the sheet's other
# parent, and the prose line hands the crawl the father's surname-first
# mention -- the second SEARCHED same-named pair member. INV-05: every
# name token below is SYNTHETIC_POOL vocabulary, every place token is the
# committed fixture vocabulary.
_SHARED_SHEET = (
    "husband:   Moosbeck         Jakob            1 Jan 1845 Arzis\n"
    "wife:      Kessler          Rosine           2 Jun 1848 Friedenstal\n"
    "children:  Jakob                             3 Mar 1870 Arzis\n"
    "father:    Moosbeck         Peter            4 Feb 1815 Tarutino\n"
    "\n"
    "son of Moosbeck Jakob, named for his father, in the Arzis compilation.\n"
)
# The never-cached document's result-list row: the snippet the engine falls
# back to when the fetch fails, deliberately fact-free (no labels, no
# relationship prose) so the only thing it exercises is the fetch path.
_MISSING_PRE = "Jakob Moosbeck         5 Aug 1901  Arzis"
_NO_HITS_PAGE = "<html><body><p>No information found in this category</p></body></html>"


def _result_page(name, docs):
    """One ODESSA result page in search_results_h3_pre.html's shape."""
    blocks = "".join(
        f'<H3>File:&nbsp;<font size="-1">{"1,000"}</font>&nbsp; '
        f'<A HREF="{url}">Synthetic file {index}</A></H3>\n'
        f"<PRE>\n{pre}</PRE>\n"
        for index, (url, pre) in enumerate(docs)
    )
    return (
        '<html><head><title>Search Results</title></head>\n<body>\n'
        f"<i>For the query,</i> <B>{name}</B>\n{blocks}CPU Time: 0.061</BODY></html>"
    )


# Both name orders return the same two hits: the shared sheet and the
# never-cached error document, so the pair's hits collide per subject too.
_BOTH_HITS = [(_SHARED_URL, _SHARED_SHEET), (_MISSING_URL, _MISSING_PRE)]
_RESULTS_BY_NAME = {
    "Jakob Moosbeck": _result_page("Jakob Moosbeck", _BOTH_HITS),
    "Moosbeck Jakob": _result_page("Moosbeck Jakob", _BOTH_HITS),
    # The proximity query reaches the same sheet; dedup keeps the hit list
    # unchanged.  Peter's and Rosine's proximity queries deliberately fall
    # through to the no-hits page, so their extra requests add no documents.
    "Jakob w/100 Moosbeck": _result_page("Jakob w/100 Moosbeck", _BOTH_HITS),
    "Moosbeck w/100 Jakob": _result_page("Moosbeck w/100 Jakob", _BOTH_HITS),
}


class _MapResponse:
    """_StubResponse with a per-URL content type (plain-text documents)."""

    def __init__(self, url, text, content_type="text/html", status_code=200):
        self.status_code = status_code
        self.url = url
        self.text = text
        self.headers = {"Content-Type": content_type}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error for url: {self.url}")


def _install_seed_transport(monkeypatch, live_log):
    """Class-level map-based transport stub (D-13 convention): every URL
    serves its own body; the search action URL dispatches on the searched
    query string. Returns ``live_log`` -- every (method, url) the LIVE path
    tried, the transport-level fetch counter."""

    def fake_get(self, url, **kwargs):
        live_log.append(("GET", url))
        if url == ODESSA_SEARCH_PAGE:
            return _MapResponse(url, _FORM_PAGE)
        if url == _ACTION_URL:
            page = _RESULTS_BY_NAME.get(kwargs["params"][_FORM["query_field_name"]], _NO_HITS_PAGE)
            return _MapResponse(url, page)
        if url == _SHARED_URL:
            return _MapResponse(url, _SHARED_SHEET, content_type="text/plain")
        if url == _MISSING_URL:
            return _MapResponse(url, _MISSING_PRE, content_type="text/plain", status_code=404)
        raise AssertionError(f"unexpected live GET {url}")

    def fake_post(self, url, **kwargs):
        live_log.append(("POST", url))
        raise AssertionError(f"unexpected live POST {url}")  # the fixture form is a GET form

    monkeypatch.setattr(requests.Session, "get", fake_get)
    monkeypatch.setattr(requests.Session, "post", fake_post)
    return live_log


def _forbid_transport(monkeypatch, sentinel_log):
    """The replay's transport: raising on ANY live use, recording the
    attempt first so a legitimate miss-re-failure (the never-cached error
    document) stays visible instead of silently swallowed."""

    def _raise(self, url, **kwargs):
        sentinel_log.append(("GET", url))
        raise AssertionError(f"live request forbidden on the cache-only replay: GET {url}")

    monkeypatch.setattr(requests.Session, "get", _raise)
    monkeypatch.setattr(requests.Session, "post", _raise)


def _crawl_config(tmp_path):
    return CrawlConfig(
        given_name="Jakob",
        surname="Moosbeck",
        categories=["Bessarabian Collection"],
        max_tree_search_depth=1,
        max_requests=50,
        request_delay_seconds=0,
        contact="test@example.invalid",
        cache_dir=tmp_path,
        fetch_full_documents=True,
        output_dir=tmp_path,  # hermetic: the D076 recall sidecar stays tmp-scoped
    )


_KEY_PAGE = cache_store.cache_key("GET", ODESSA_SEARCH_PAGE, None, None)
_KEY_SHARED = cache_store.cache_key("GET", _SHARED_URL, None, None)
_KEY_MISSING = cache_store.cache_key("GET", _MISSING_URL, None, None)


def _search_key(name):
    """The exact cache key PoliteSession builds for one search of ``name``
    in the one category, from the committed fixture's own form fields."""
    return cache_store.cache_key(
        "GET",
        _ACTION_URL,
        {
            _FORM["query_field_name"]: name,
            _FORM["category_field_name"]: _CATEGORY_VALUE,
        },
        None,
    )


_KEY_ROOT_GIVEN_FIRST = _search_key("Jakob Moosbeck")
_KEY_ROOT_SURNAME_FIRST = _search_key("Moosbeck Jakob")
_KEY_ROOT_PROXIMITY = _search_key("Jakob w/100 Moosbeck")
_KEY_ELDER_PROXIMITY = _search_key("Moosbeck w/100 Jakob")
_KEY_PETER_GIVEN_FIRST = _search_key("Peter Moosbeck")
_KEY_PETER_PROXIMITY = _search_key("Peter w/100 Moosbeck")
_KEY_ROSINE_GIVEN_FIRST = _search_key("Rosine Kessler")
_KEY_ROSINE_PROXIMITY = _search_key("Rosine w/100 Kessler")

_CRAWL_LOGGER = logging.getLogger("test_cache_read_memo.crawl")
_CRAWL_LOGGER.addHandler(logging.NullHandler())


def _graph_projection(graph):
    """The tests/test_crawl_replay_seam.py projection shape: people sorted
    by id, relationships sorted by (person_a, person_b, type), compared
    whole over the dataclasses."""
    people = sorted(graph.people(), key=lambda p: p.id)
    rels = sorted(graph.relationships(), key=lambda r: (r.person_a, r.person_b, r.type))
    return people, rels


def _seed_and_replay(monkeypatch, tmp_path):
    """Seed a real cache through a real crawl (map transport), then replay
    it through a second real crawl with a cache-only sentinel transport and
    a counting proxy over cache_store.read_entry. Returns the seed and the
    replay run's graphs, live/sentinel call logs, document stores, read
    counts, and the real run PoliteSessions (for the '+N from cache' and
    budget counters run_crawl prints its summary from)."""
    sessions = []
    real_cls = crawl.PoliteSession

    def _recording(config, logger):
        session = real_cls(config, logger)  # the real session, untouched
        sessions.append(session)
        return session

    monkeypatch.setattr(crawl, "PoliteSession", _recording)
    all_reads = _count_read_entry(monkeypatch)
    seed_live = _install_seed_transport(monkeypatch, [])
    seed_store = {}
    seed_cfg = _crawl_config(tmp_path)
    seed_graph = crawl.run_crawl(seed_cfg, _CRAWL_LOGGER, document_texts=seed_store)
    seed_reads = dict(all_reads)  # the seed run's own counts, frozen

    replay_reads = _count_read_entry(monkeypatch)
    sentinel_log = []
    _forbid_transport(monkeypatch, sentinel_log)
    replay_store = {}
    replay_cfg = _crawl_config(tmp_path)
    replay_graph = crawl.run_crawl(replay_cfg, _CRAWL_LOGGER, document_texts=replay_store)

    return SimpleNamespace(
        seed_cfg=seed_cfg,
        seed_graph=seed_graph,
        seed_live=seed_live,
        seed_reads=seed_reads,
        seed_store=seed_store,
        seed_session=sessions[0],
        replay_graph=replay_graph,
        replay_reads=replay_reads,
        replay_store=replay_store,
        sentinel_log=sentinel_log,
        replay_session=sessions[1],
    )


def test_replay_reads_each_cached_key_exactly_once_despite_identical_search_keys(
    monkeypatch, tmp_path
):
    # (a) The replay is a cache-only crawl over a real seeded cache: every
    # written key is read from disk EXACTLY ONCE -- although the same-named
    # pair issues byte-identical search keys in both name orders, and both
    # subjects are searched (non-vacuity pinned below).
    r = _seed_and_replay(monkeypatch, tmp_path)

    entry_keys = {
        p.name[:-len(".json.gz")]
        for p in tmp_path.iterdir()
        if p.name.endswith(".json.gz")
    }
    assert entry_keys == {
        _KEY_PAGE,
        _KEY_ROOT_GIVEN_FIRST,
        _KEY_ROOT_SURNAME_FIRST,
        _KEY_ROOT_PROXIMITY,
        _KEY_ELDER_PROXIMITY,
        _search_key("Peter Moosbeck"),
        _search_key("Moosbeck Peter"),
        _KEY_PETER_PROXIMITY,
        _KEY_ROSINE_GIVEN_FIRST,
        _search_key("Kessler Rosine"),
        _KEY_ROSINE_PROXIMITY,
        _KEY_SHARED,
    }
    for key in sorted(entry_keys):
        assert r.replay_reads[key] == 1, f"key {key[:8]} read more than once"
    # Touched nothing it did not read once per key, plus the never-cached
    # error document's one read per hit (asserted by the (c) test).
    assert set(r.replay_reads) - set(entry_keys) == {_KEY_MISSING}
    assert sum(r.replay_reads.values()) == len(entry_keys) + 2


def test_seed_run_shows_the_within_run_repeat_of_identical_search_keys(
    monkeypatch, tmp_path
):
    # The seed run exercises the mechanism live: the elder subject pops
    # after the root and issues the byte-identical both-name-order search
    # keys the root just wrote -- both served as cache hits (read once,
    # then memoized), so each identical search key is read from disk
    # exactly twice in the whole run: one miss (live fetch + write) + one
    # hit (T01 test e's live-first arithmetic, now at crawl level).
    r = _seed_and_replay(monkeypatch, tmp_path)
    assert r.seed_reads[_KEY_ROOT_GIVEN_FIRST] == 2
    assert r.seed_reads[_KEY_ROOT_SURNAME_FIRST] == 2
    # The never-cached error document is re-read per hit in the seed too.
    assert r.seed_reads[_KEY_MISSING] == 2
    # The INV-01 pin at transport level: the shared document was fetched
    # exactly once no matter how many subjects' hit lists reached it.
    assert [u for _m, u in r.seed_live].count(_SHARED_URL) == 1


def test_shared_document_key_read_exactly_once_and_second_subject_reuses_the_store(
    monkeypatch, tmp_path
):
    # (b) The shared document is reachable from BOTH searched subjects' hit
    # lists; document_texts serves the second subject (zero transport, zero
    # disk reads), and the memo never re-parses the entry either.
    r = _seed_and_replay(monkeypatch, tmp_path)

    assert r.replay_reads[_KEY_SHARED] == 1  # one disk read; nothing re-parses it
    assert [u for _m, u in r.sentinel_log].count(_SHARED_URL) == 0  # no re-fetch attempt
    assert _SHARED_URL in r.seed_store  # the fetched text entered document_texts
    assert _SHARED_URL in r.replay_store  # ...re-entered it on the replay run
    # ...and the replay processed the same register from a second subject:
    # the sheet's other-side family still links (INV-01's per-subject shape).
    names = [p.display_name() for p in r.replay_graph.people()]
    assert names.count("Jakob Moosbeck") == 2  # the split same-named pair


def test_never_cached_error_document_key_is_read_once_per_hit(
    monkeypatch, tmp_path, caplog
):
    # (c) The 404 document is never written (status >= 400) and its failed
    # fetch never enters document_texts, so EVERY hit re-reads its key and
    # re-attempts the fetch, which fails gracefully: site.fetch_document
    # catches, logs a warning, returns None -- nothing raises.
    r = _seed_and_replay(monkeypatch, tmp_path)

    assert r.replay_reads[_KEY_MISSING] == 2  # read once PER HIT (root + father)
    assert r.sentinel_log == [("GET", _MISSING_URL)] * 2  # nothing else went live
    assert _MISSING_URL not in r.replay_store  # the failed fetch was never stored
    assert not (
        tmp_path / f"{_KEY_MISSING}.json.gz"
    ).exists() and not (tmp_path / f"{_KEY_MISSING}.json").exists()  # never written


def test_cache_hit_count_counts_every_served_hit_including_the_memo_served_repeats(
    monkeypatch, tmp_path
):
    # (d) '+N from cache' keeps its per-served-request meaning: cache_hit_count
    # counts every SERVED hit (memo-served re-hits included) and never a disk
    # read. The replay serves 14 requests: the search page, the three queries
    # issued by BOTH same-named subjects (6), Peter's and Rosine's three
    # queries each (6), and the shared document (1) -- over only 12 distinct
    # cached keys, so exactly the 2 byte-identical exact-name re-hits cost
    # zero extra disk reads; the 2 error-document attempts are neither hits
    # nor memoized.
    r = _seed_and_replay(monkeypatch, tmp_path)

    assert r.replay_session.cache_hit_count == 14  # 14 served hits
    assert r.replay_session.request_count == 2  # only the error-document attempts cost slots
    # The seed's 2: the father's byte-identical both-name-order search keys,
    # already written by the root, served as hits within the same run.
    assert r.seed_session.cache_hit_count == 2
    assert r.seed_session.request_count == 14  # every live request a slot


def test_replay_graph_equals_seed_graph(monkeypatch, tmp_path):
    # (e) Parity: the memo changes no output. The replay's people and
    # relationships equal the seed run's under the sorted dataclass
    # projection (names, vital facts, notes, sources, evidence -- compared
    # whole), from tests/test_crawl_replay_seam.py's shape.
    r = _seed_and_replay(monkeypatch, tmp_path)

    seed_people, seed_rels = _graph_projection(r.seed_graph)
    replay_people, replay_rels = _graph_projection(r.replay_graph)
    assert replay_people == seed_people
    assert replay_rels == seed_rels

    # Non-vacuity: the fixture really built the same-named pair as searched
    # subjects, the split son (INV-02), and the shared document's two-side
    # families.
    assert len(seed_people) == 5
    displays = sorted(p.display_name() for p in seed_people)
    assert displays == ["Jakob Moosbeck", "Jakob Moosbeck", "Moosbeck Jakob",
                        "Peter Moosbeck", "Rosine Kessler"]
    edge_types = sorted(
        (r_.type, r_.person_a, r_.person_b) for r_ in seed_rels
    )
    # The father AND the prose-named same-named father both linked as the
    # subject's parents, the son split beneath the couple, the spouse edge
    # across the couple: the family really was mined from the one document.
    assert len(edge_types) == 5
    ids = {p.display_name(): p.id for p in seed_people}
    parent_edges = {(a, b) for t, a, b in edge_types if t == "parent-child"}
    root_id = "P1"
    assert (ids["Peter Moosbeck"], root_id) in parent_edges
    assert (ids["Moosbeck Jakob"], root_id) in parent_edges