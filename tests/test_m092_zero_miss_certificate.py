"""Zero-miss certificate contract (M092/S03).

The certificate is the final ``--on-miss abort`` replay of the sentinel
replay-cache protocol (README, *Replay-cache verification: record, warm,
replay*): when the warm cache covers the whole traversal, the replay issues
zero live requests, records zero misses and exits 0.  Its name-free report
(``--report-json``) is pinned at the operator-state path

    odessa_results/M092_certificate/replay_report.json

and this module asserts the contract on it.  Following
``tests/test_verdict_ground_truth_gate_real.py``'s corpus-state guard, the
certificate contract test loud-SKIPs when that report is absent (fresh clone,
worktree, CI worker: the pinned certificate is gitignored operator state) and
executes only on the machine that ran the warm pass.

The contract itself -- and its failure branches -- is pinned offline, so a
changed producer schema, a nonzero counter or a name-bearing field is caught
even where the certificate is unreachable.  ``_assert_certificate`` is the one
shared checker: the guarded test and the teeth test both call it, so the
offline battery cannot drift from what the real certificate is held to.

INV-05: the certificate is name-free by construction -- counts, booleans and
one search-log filename.  ``_assert_certificate`` enforces that shape, so a
producer that starts carrying URLs, contacts, query bodies or person names
fails here rather than leaking operator data into a tracked test's failure
output.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CERTIFICATE_PATH = (
    _REPO_ROOT / "odessa_results" / "M092_certificate" / "replay_report.json"
)

# The certificate field set produced by
# ``scripts/reexport_cache_only.py::_build_report``.  An unknown key is a
# contract change: it must be reviewed (and, if it carries text, kept out of
# the name-free certificate) rather than read through silently.
_ALLOWED_FIELDS = frozenset({
    "exit",
    "cache_hits",
    "cache_misses",
    "misses_recorded",
    "live_requests",
    "search_log_live_request_lines",
    "search_log",
    "missed_samples",
    "on_miss",
    "aborted",
    "misses_served",
    "degraded",
})

# The only two string fields the certificate may carry, and the only shapes
# they may take: ``on_miss`` is one of two policy names; ``search_log`` is the
# runner's own ``search_log_<digits>.txt`` filename.  Neither can spell a
# person, a place, a URL or a contact.
_ON_MISS_VALUES = frozenset({"abort", "empty404"})
_SEARCH_LOG_RE = re.compile(r"^search_log_[A-Za-z0-9_]+\.txt$")

_CERTIFICATE_SKIP_REASON = (
    "Pinned zero-miss certificate not reachable at "
    "odessa_results/M092_certificate/replay_report.json: it is gitignored "
    "operator state (INV-05), produced by the operator's consented warm pass "
    "and the final --on-miss abort replay of the README record/warm/replay "
    "protocol. A fresh clone / CI worker loud-skips here rather than "
    "silently passing. The offline certificate-contract battery still runs."
)


def _assert_certificate(report: object) -> None:
    """The zero-miss certificate contract, shared by the guarded test and its
    offline teeth.

    Green means: exit 0, no live request was issued (neither by the session
    nor by the crawl's search log), nothing aborted, no cache miss was
    reached, nothing was recorded for the warmer, and nothing degraded. The
    report is name-free by shape (see module docstring).
    """
    assert isinstance(report, dict), "certificate report must be one JSON object"

    unknown = set(report) - _ALLOWED_FIELDS
    assert not unknown, (
        f"certificate report carries unknown field(s) {sorted(unknown)}; "
        "a producer schema change needs review -- the certificate is a "
        "name-free counts-only contract."
    )
    missing = {"exit", "cache_misses", "misses_recorded", "live_requests",
               "search_log_live_request_lines", "aborted"} - set(report)
    assert not missing, (
        f"certificate report lost contract field(s) {sorted(missing)}."
    )

    # (a) A green certificate exits 0.
    assert report["exit"] == 0, (
        f"certificate replay exited {report['exit']}, not 0: the replay was "
        "not a clean certificate run."
    )

    # (b) Zero live requests, read two independent ways: the sentinel
    # session's own counter and the crawl's search log.
    assert report["live_requests"] == 0, (
        f"certificate replay issued {report['live_requests']} live request(s); "
        "a certificate replay must be served entirely by the warm cache."
    )
    assert report["search_log_live_request_lines"] == 0, (
        "certificate replay's search log notes "
        f"{report['search_log_live_request_lines']} live-request line(s); "
        "the warm cache does not cover the traversal."
    )

    # (c) No miss was reached, so nothing aborted and nothing was recorded
    # for the warmer.
    assert report["aborted"] is False, (
        "certificate replay aborted on a cache miss: the warm cache does not "
        "cover this traversal shape."
    )
    assert report["cache_misses"] == 0, (
        f"certificate replay reached {report['cache_misses']} cache miss(es); "
        "run another record -> warm -> replay round."
    )
    assert report["misses_recorded"] == 0, (
        f"certificate replay recorded {report['misses_recorded']} miss(es); "
        "the round loop is not converged yet."
    )

    # (d) Producer-side reading must agree with the raw counts.
    if "misses_served" in report:
        assert report["misses_served"] == 0, (
            "certificate served misses despite --on-miss abort: counts "
            "contradict the abort policy."
        )
    if "degraded" in report:
        assert report["degraded"] is False, (
            "certificate report marks the replay degraded although it "
            "reached no cache miss."
        )

    # (e) Name-free by shape (INV-05): every value is a count/bool/None, and
    # the two permitted strings are a policy name and the runner's own log
    # filename.  This is what forbids a URL, a contact or a person name from
    # ever entering the certificate.
    for key, value in report.items():
        if key in {"on_miss", "search_log"}:
            assert isinstance(value, str), f"{key} must be a string"
            if key == "on_miss":
                assert value in _ON_MISS_VALUES, (
                    f"{key}={value!r} is not a replay miss policy"
                )
            else:
                assert _SEARCH_LOG_RE.match(value), (
                    f"{key}={value!r} is not a search_log_<digits>.txt filename"
                )
            continue
        assert value is None or isinstance(value, bool) or isinstance(value, int), (
            f"certificate field {key!r} is {type(value).__name__}; the "
            "certificate may carry counts, booleans and None only -- free "
            "text is where a name or URL would leak (INV-05)."
        )


def test_certificate_contract_fails_on_every_broken_counter():
    """The guarded test's own teeth, pinned offline: a nonzero exit, a live
    request seen by either reader, an abort, a reached miss, a recorded miss,
    or a producer reading that contradicts the counts must each fail the
    shared checker.  Without this the contract's failure branches would only
    ever execute on the operator machine holding the certificate."""
    green = {
        "exit": 0,
        "cache_hits": 12345,
        "cache_misses": 0,
        "misses_recorded": 0,
        "live_requests": 0,
        "search_log_live_request_lines": 0,
        "search_log": "search_log_20261212_120000.txt",
        "missed_samples": 0,
        "on_miss": "abort",
        "aborted": False,
        "misses_served": 0,
        "degraded": False,
    }
    _assert_certificate(dict(green))

    for field, bad in [
        ("exit", 1),
        ("live_requests", 1),
        ("search_log_live_request_lines", 1),
        ("aborted", True),
        ("cache_misses", 1),
        ("misses_recorded", 1),
        ("misses_served", 1),
        ("degraded", True),
    ]:
        broken = dict(green)
        broken[field] = bad
        with pytest.raises(AssertionError):
            _assert_certificate(broken)

    # A dropped contract field is a failure, not an implicit pass.
    for field in ("exit", "cache_misses", "misses_recorded", "live_requests",
                  "search_log_live_request_lines", "aborted"):
        broken = dict(green)
        del broken[field]
        with pytest.raises(AssertionError):
            _assert_certificate(broken)

    # A name-free violation: free text (where a URL/contact/name would live)
    # and an unexpected field both fail, so the certificate cannot grow a
    # leaking field unnoticed.
    leaked = dict(green)
    leaked["search_log"] = "https://example.invalid/search?name=Anna"
    with pytest.raises(AssertionError):
        _assert_certificate(leaked)

    leaked = dict(green)
    leaked["on_miss"] = "Anna Mustermann"
    with pytest.raises(AssertionError):
        _assert_certificate(leaked)

    leaked = dict(green)
    leaked["subject"] = "Anna Mustermann"
    with pytest.raises(AssertionError):
        _assert_certificate(leaked)

    with pytest.raises(AssertionError):
        _assert_certificate([green])


@pytest.mark.skipif(
    not _CERTIFICATE_PATH.is_file(), reason=_CERTIFICATE_SKIP_REASON
)
def test_pinned_zero_miss_certificate_is_green_and_name_free():
    """Assert the pinned certificate: exit 0, zero live requests by both
    readers, no abort, zero misses reached and recorded, and a name-free
    counts-only payload."""
    raw = _CERTIFICATE_PATH.read_text(encoding="utf-8")
    # A coarse belt-and-braces check on the raw bytes: no URL scheme and no
    # contact-shaped token may appear anywhere in the certificate file.
    assert "http://" not in raw and "https://" not in raw, (
        "certificate report carries a URL; it must be counts-only (INV-05)."
    )
    assert "@" not in raw, (
        "certificate report carries an '@'-shaped token (a contact address?); "
        "the contact is a runtime argument only and never tracked (INV-05)."
    )

    _assert_certificate(json.loads(raw))
