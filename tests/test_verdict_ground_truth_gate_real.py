"""Real-corpus battery for the verdict-ground-truth gate
(scripts/verdict_ground_truth_gate.py).

Runs the gate against the gitignored reviewed corpus where it is reachable
and loud-SKIPs elsewhere, following scripts/scan_personal_data.py's INV-05
gating precedent: the gate run only executes on the operator machine that
holds the corpus (MEM079 -- the worktree / fresh clone holds none of it), and
everywhere else it skips with an explicit message rather than silently
passing.

The corpus is discovered, never hardcoded: an ``odessa_results/*_review.json``
index with its ``*_review_verdicts.jsonl`` sidecar (the same sibling-name
derivation ``review_verdicts.store_path_for_index`` performs) plus the warm
``.odessa_cache`` the zero-request replay reads.  The subject's given/surname
are read from the index's own ``subject`` object, so this tracked file carries
no real names (INV-05): real names live only in the gitignored corpus, and the
gate's report JSON plus the fresh replay output land in a tmp dir outside the
tracked tree.  The contact string is a placeholder -- the replay's
raising-sentinel session issues no live request, so no real contact is ever
used.

When the corpus is present the test drives the real gate to completion and
asserts the floor gate is green (exit 0): every fact the reviewer marked
correct is found by a zero-request replay of the current algorithm, and every
live missing-marked recall is found.  This is the operator owed green run; the
name-free counts it prints are what T05 records as the S02/S03 baseline.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import verdict_ground_truth_gate as gate

_REPO_ROOT = Path(__file__).resolve().parents[1]
_RESULTS_DIR = _REPO_ROOT / "odessa_results"
_CACHE_DIR = _REPO_ROOT / ".odessa_cache"

# The operator's exact crawl shape (docs/open_tasks.md §31, name-free): the
# replay must use the same flags that warmed the cache, or a deeper/other
# crawl would request URLs the cache does not hold and the honest
# ``--on-miss abort`` would red the replay as a cache miss rather than a gate
# failure.
_OPERATOR_TREE_DEPTH = 1
_OPERATOR_MAX_GENERATIONS = 5
_OPERATOR_MAX_REQUESTS = 5000

# A placeholder contact: the replay's sentinel session issues no live request,
# so no real contact is ever used (INV-05).
_PLACEHOLDER_CONTACT = "verdict-gate@example.invalid"


def _sidecar_for(index: Path) -> Path:
    """The verdicts sidecar sibling of a ``*_review.json`` index -- the exact
    derivation ``review_verdicts.store_path_for_index`` performs."""
    name = index.name
    if name.endswith("_review.json"):
        stem = name[: -len("_review.json")]
        return index.parent / f"{stem}_review_verdicts.jsonl"
    return index.parent / f"{index.stem}_verdicts.jsonl"


def _discover_corpus() -> Path | None:
    """The reviewed corpus's review index, or None when it is not reachable.

    Reachable means an ``odessa_results/*_review.json`` index with a live
    verdicts sidecar exists.  The warm ``.odessa_cache`` the zero-request
    replay reads is part of the same operator state; its absence is checked at
    run time so the replay aborts loudly (a cache miss) rather than silently
    passing, exactly as ``reexport_cache_only.py``'s ``--on-miss abort``
    policy specifies.
    """
    if not _RESULTS_DIR.is_dir():
        return None
    candidates = [
        path
        for path in _RESULTS_DIR.glob("*_review.json")
        if _sidecar_for(path).exists()
    ]
    if not candidates:
        return None
    # The operator may hold several re-exports; the reviewed corpus is the
    # newest one with a live sidecar (the same newest-index rule the presence
    # checklist protocol records in docs/open_tasks.md §31).
    return max(candidates, key=lambda p: p.stat().st_mtime)


_CORPUS_INDEX = _discover_corpus()


def _read_subject(index: Path) -> tuple[str, str]:
    """The subject's given/surname from the index's own ``subject`` object."""
    data = json.loads(index.read_text(encoding="utf-8"))
    subject = data["subject"]
    return subject["given"], subject["surname"]


pytestmark = pytest.mark.skipif(
    _CORPUS_INDEX is None,
    reason=(
        "Real reviewed corpus not reachable: no odessa_results/*_review.json "
        "with a *_review_verdicts.jsonl sidecar is present (the warm "
        ".odessa_cache is also required). This gate run is an operator owed "
        "step (MEM079) and executes only on the machine holding the gitignored "
        "corpus; a fresh clone / CI worker loud-skips here rather than "
        "silently passing."
    ),
)


def test_real_corpus_gate_runs_green(tmp_path):
    """Drive the real gate against the reviewed corpus and assert the floor
    gate is green (exit 0): every correct-marked fact is found and every live
    missing-marked recall is found by a zero-request replay."""
    if not _CACHE_DIR.is_dir():
        pytest.skip(
            "Real reviewed corpus index/sidecar are present but the warm "
            ".odessa_cache is missing -- a zero-request replay cannot run "
            "without it. Restore the operator cache to run this gate."
        )

    given, surname = _read_subject(_CORPUS_INDEX)

    argv = [
        "--index", str(_CORPUS_INDEX),
        "--given", given,
        "--surname", surname,
        "--contact", _PLACEHOLDER_CONTACT,
        "--output-dir", str(tmp_path),
        "--cache-dir", str(_CACHE_DIR),
        "--max-tree-search-depth", str(_OPERATOR_TREE_DEPTH),
        "--max-generations", str(_OPERATOR_MAX_GENERATIONS),
        "--max-requests", str(_OPERATOR_MAX_REQUESTS),
        "--on-miss", "abort",
    ]

    try:
        rc = gate.main(argv)
    except SystemExit as exc:
        pytest.fail(
            f"verdict-ground-truth gate replay failed (SystemExit {exc.code}): "
            "the warm cache does not cover the replay or a live request was "
            "attempted -- a zero-request replay is required for a green gate."
        )

    assert rc == 0, (
        "verdict-ground-truth gate red: a correct-marked fact was lost or a "
        "live missing-marked recall was not found by the zero-request replay "
        "(see the gate's name-free console counts and the gitignored report "
        "JSON for the per-kind breakdown)."
    )
