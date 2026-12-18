"""Real-corpus battery for the verdict-ground-truth gate
(scripts/verdict_ground_truth_gate.py).

Runs the gate against the gitignored reviewed corpus where it is reachable
and loud-SKIPs elsewhere, following scripts/scan_personal_data.py's INV-05
gating precedent: the gate run only executes on the operator machine that
holds the corpus (MEM079 -- the worktree / fresh clone holds none of it), and
everywhere else it skips with an explicit message rather than silently
passing.  The corpus-independent pins (the ``corpus_id`` formula and the
golden's schema/invariants) run everywhere, so a malformed baseline or a
changed digest formula is caught even where the corpus is absent.

The corpus is discovered, never hardcoded: an ``odessa_results/*_review.json``
index with its ``*_review_verdicts.jsonl`` sidecar (the same sibling-name
derivation ``review_verdicts.store_path_for_index`` performs) plus the warm
``.odessa_cache`` the zero-request replay reads.  The subject's given/surname
are read from the index's own ``subject`` object, so this tracked file carries
no real names (INV-05): real names live only in the gitignored corpus, and the
fresh replay output lands in a tmp dir outside the tracked tree.  The contact
string is a placeholder -- the replay's raising-sentinel session issues no
live request, so no real contact is ever used.

When the corpus is present the test drives the real gate programmatically
(``parse_args`` + ``run_and_evaluate``, no CLI report) and pins the committed
name-free golden (``tests/golden/ground_truth_baseline.json``):

- **correct corpus**: the computed ``corpus_id`` digest must equal the
  golden's, so a run against a different reviewed corpus is rejected
  instead of compared;
- **floor**: ``correct_lost == 0`` -- every fact the reviewer marked correct
  is still found by the zero-request replay of the current algorithm;
- **no regression**: ``correct_found`` never drops below the golden's
  recorded baseline;
- **recall accounting**: ``recalls_found + recalls_open_work ==
  recalls_total`` -- every live missing-marked recall is accounted for.

Regenerating the golden is a deliberate operator step: run this test against
the reviewed corpus after an engine change, and only if the new counts are
reviewed as an intentional improvement update
``tests/golden/ground_truth_baseline.json`` (never lower ``correct_found`` to
make a red run pass; a lower count is a regression, not a new baseline).
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

from scripts import verdict_ground_truth_gate as gate

_REPO_ROOT = Path(__file__).resolve().parents[1]
_RESULTS_DIR = _REPO_ROOT / "odessa_results"
_CACHE_DIR = _REPO_ROOT / ".odessa_cache"
_GOLDEN_PATH = _REPO_ROOT / "tests" / "golden" / "ground_truth_baseline.json"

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


def _corpus_id(given: str, surname: str) -> str:
    """The name-free corpus identity pinned in the golden.

    ``sha1(casefold(given)|casefold(surname))[:12]`` -- the same formula the
    golden records.  This is a digest only (INV-05): the given/surname read
    from the gitignored index never enter the tracked tree, and a run against
    a different reviewed corpus produces a different id instead of being
    silently compared against another family's baseline.
    """
    payload = f"{given.casefold()}|{surname.casefold()}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _load_golden() -> dict:
    """The committed name-free golden baseline (tracked, always present)."""
    return json.loads(_GOLDEN_PATH.read_text(encoding="utf-8"))


_CORPUS_SKIP_REASON = (
    "Real reviewed corpus not reachable: no odessa_results/*_review.json "
    "with a *_review_verdicts.jsonl sidecar is present (the warm "
    ".odessa_cache is also required). This gate run is an operator owed "
    "step (MEM079) and executes only on the machine holding the gitignored "
    "corpus; a fresh clone / CI worker loud-skips here rather than "
    "silently passing."
)


def test_corpus_id_is_a_name_free_digest():
    """The corpus identity is a 12-hex digest of the casefolded
    given|surname pair -- synthetic names only (INV-05), pinned offline so a
    formula change cannot silently invalidate the golden's ``corpus_id``."""
    digest = _corpus_id("Anna", "Mustermann")
    expected = hashlib.sha1(b"anna|mustermann").hexdigest()[:12]
    assert digest == expected
    assert len(digest) == 12 and all(c in "0123456789abcdef" for c in digest)
    # Casefolding, not case-sensitivity: a differently-cased subject spells
    # the same corpus.
    assert _corpus_id("ANNA", "MUSTERMANN") == digest


def test_golden_baseline_is_well_formed_and_name_free():
    """The committed golden carries the schema metadata and the count
    invariants the real gate relies on -- checked offline so a malformed or
    hand-edited baseline cannot quietly weaken the contract."""
    golden = _load_golden()
    assert golden["schema_version"] == 1
    assert golden["recorded_at"]
    assert golden["note"].strip()

    corpus_id = golden["corpus_id"]
    assert len(corpus_id) == 12
    assert all(c in "0123456789abcdef" for c in corpus_id)

    counts = golden["counts"]
    # Every pinned counter is an int, and the structural invariants hold.
    assert all(isinstance(value, int) for value in counts.values())
    assert counts["correct_lost"] == 0
    assert counts["correct_total"] == (
        counts["correct_found"]
        + counts["correct_lost"]
        + counts["correct_not_evaluable"]
    )
    assert (
        counts["recalls_found"] + counts["recalls_open_work"]
        == counts["recalls_total"]
    )
    # Deliberate duplication of the recorded real-corpus total: the golden
    # may be raised after a reviewed improvement, but lowering it (or a
    # hand-edit that weakens the baseline) fails here even where the corpus
    # itself is unreachable. 7721 is the 2026-12-16 M094/S04 raise total
    # (history: 141 on 2026-11-04, 751 on 2026-11-23, 6996 measured
    # 2026-12-11 without a re-pin, 7721 measured and re-pinned here).
    assert counts["correct_found"] >= 7721


def test_corpus_gate_teeth_fail_on_a_broken_contract(monkeypatch, tmp_path):
    """The corpus-gated test's own teeth, pinned offline: with the replay and
    evaluation result stubbed (and a synthetic corpus id), the real test still
    fails on a floor loss, a ``correct_found`` regression, a recall-accounting
    gap, a foreign corpus, and a replay abort.  Without this, the contract's
    failure branches would only ever execute on the operator machine holding
    the gitignored corpus."""
    golden = _load_golden()
    baseline = dict(golden["counts"])
    synthetic_id = _corpus_id("Anna", "Mustermann")
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()

    def run(result_counts, *, golden_counts=None, corpus_id=synthetic_id, replay_exc=None):
        payload = dict(golden)
        payload["corpus_id"] = corpus_id
        payload["counts"] = dict(golden_counts or baseline)
        golden_path = tmp_path / "golden.json"
        golden_path.write_text(json.dumps(payload), encoding="utf-8")

        def fake_evaluate(args):
            if replay_exc is not None:
                raise replay_exc
            return gate.GateResult(**result_counts)

        module = sys.modules[__name__]
        monkeypatch.setattr(module, "_GOLDEN_PATH", golden_path)
        monkeypatch.setattr(module, "_CORPUS_INDEX", tmp_path / "x_review.json")
        monkeypatch.setattr(module, "_CACHE_DIR", cache_dir)
        monkeypatch.setattr(
            module, "_read_subject", lambda index: ("Anna", "Mustermann")
        )
        monkeypatch.setattr(gate, "parse_args", lambda argv: object())
        monkeypatch.setattr(gate, "run_and_evaluate", fake_evaluate)
        test_real_corpus_gate_pins_floor_and_baseline(tmp_path / "out")

    # The recorded baseline itself passes.
    run(dict(baseline))

    lost = dict(baseline)
    lost["correct_lost"] = 1
    lost["correct_found"] = baseline["correct_found"] - 1
    with pytest.raises(AssertionError):
        run(lost)

    regressed = dict(baseline)
    regressed["correct_found"] = baseline["correct_found"] - 1
    regressed["correct_total"] = regressed["correct_found"]
    with pytest.raises(AssertionError):
        run(regressed)

    recall_gap = dict(baseline)
    recall_gap["recalls_found"] = baseline["recalls_found"] - 1
    recall_gap["recalls_failed"] = baseline["recalls_failed"] + 1
    with pytest.raises(AssertionError):
        run(recall_gap)

    wrong_growth = dict(baseline)
    wrong_growth["incorrect_reported"] = baseline["incorrect_reported"] + 1
    with pytest.raises(AssertionError):
        run(wrong_growth)

    with pytest.raises(AssertionError):
        run(dict(baseline), corpus_id="deadbeef0000")

    with pytest.raises(pytest.fail.Exception):
        run(dict(baseline), replay_exc=SystemExit(2))


@pytest.mark.skipif(_CORPUS_INDEX is None, reason=_CORPUS_SKIP_REASON)
def test_real_corpus_gate_pins_floor_and_baseline(tmp_path):
    """Drive the real gate programmatically and pin the golden contract:
    correct corpus, floor at zero loss, ``correct_found`` at or above the
    recorded baseline, and every live recall accounted for."""
    if not _CACHE_DIR.is_dir():
        pytest.skip(
            "Real reviewed corpus index/sidecar are present but the warm "
            ".odessa_cache is missing -- a zero-request replay cannot run "
            "without it. Restore the operator cache to run this gate."
        )

    golden = _load_golden()
    given, surname = _read_subject(_CORPUS_INDEX)

    # (a) Correct corpus: the pinned baseline belongs to THIS reviewed family.
    # The digest is the only name-bearing-adjacent datum and it never leaves
    # the computed form, so a mismatch is reported by id, never by name.
    actual_corpus_id = _corpus_id(given, surname)
    assert actual_corpus_id == golden["corpus_id"], (
        f"reviewed corpus id {actual_corpus_id} does not match the golden's "
        f"{golden['corpus_id']}: this baseline was recorded against a "
        "different reviewed corpus -- refusing to compare across families."
    )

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
        # The warm cache was warmed by the pre-M088 crawl shape.  Both
        # default-on search features append search queries that cache does
        # not hold, so the zero-request replay must pin BOTH field
        # rollbacks (R142) and reproduce exactly the pre-feature traversal
        # the golden baseline was measured on: the M088 alternate-surname
        # search, the M085 surname-less child derivation, and the M093
        # blood-affinal traversal gate.  The gate is default-on since
        # M093/S02, so the warm cache holds the pre-gate shape; the rollback
        # replays exactly the traversal the baseline was measured on, not a
        # new baseline.
        "--no-alternate-surname-search",
        "--no-derive-child-search-subjects",
        "--no-blood-eligibility-gate",
        "--on-miss", "abort",
    ]

    try:
        args = gate.parse_args(argv)
        result = gate.run_and_evaluate(args)
    except SystemExit as exc:
        pytest.fail(
            f"verdict-ground-truth gate replay failed (SystemExit {exc.code}): "
            "the warm cache does not cover the replay or a live request was "
            "attempted -- a zero-request replay is required for a green gate."
        )

    counts = result.as_counts()

    # The programmatic surface must still carry every counter the golden pins
    # (T01's as_counts() shape contract; a renamed/dropped key here would let
    # the baseline comparisons below silently pass on a missing counter).
    missing_keys = set(golden["counts"]) - set(counts)
    assert not missing_keys, (
        f"GateResult.as_counts() lost golden counter(s) {sorted(missing_keys)}; "
        "the pinned baseline cannot be compared against a partial count dict."
    )
    baseline = golden["counts"]

    # (b) Floor: a correct-marked fact lost is a red gate, by contract.
    assert result.floor_green is True
    assert counts["correct_lost"] == 0, (
        f"verdict-ground-truth gate red: {counts['correct_lost']} correct-marked "
        "fact(s) lost by the zero-request replay (see the gate's name-free "
        "console counts / gitignored report for the per-kind breakdown)."
    )
    assert counts["correct_total"] == (
        counts["correct_found"]
        + counts["correct_lost"]
        + counts["correct_not_evaluable"]
    ), "correct_total must equal found + lost + not-evaluable (GateResult invariant)."

    # (c) No regression: the pinned correct_found total is a floor, never a
    # ceiling.
    assert counts["correct_found"] >= baseline["correct_found"], (
        f"verdict-ground-truth gate regressed: correct_found={counts['correct_found']} "
        f"is below the pinned baseline {baseline['correct_found']} -- an engine "
        "change lost ground the reviewer had confirmed."
    )

    # (d) Recall accounting: every live missing-marked recall is either found
    # or explicitly open work; a failed record is a partial-name/malformed
    # record, never a silent skip.
    assert counts["recalls_found"] + counts["recalls_open_work"] == counts["recalls_total"], (
        "verdict-ground-truth gate recall accounting broken: "
        f"recalls_found={counts['recalls_found']} + "
        f"recalls_open_work={counts['recalls_open_work']} != "
        f"recalls_total={counts['recalls_total']} (recalls_failed="
        f"{counts['recalls_failed']})."
    )

    # (e) No wrong-fact growth: reviewed-wrong facts the export still reports
    # must not grow past the pinned baseline. The 2026-12-16 M094 raise moved
    # ``incorrect_reported`` 1 -> 20 un-accounted, so it is pinned as a
    # CEILING (M094 review required change 5): a growth is a regression, not
    # a silent drift the attribution changes could have caused. It was
    # re-pinned 21 -> 22 on 2026-12-18 only after the 2026-12-17 pinning tree
    # itself (a7831dc) measured 22 against the operator corpus: the reviewed
    # sidecar was rewritten after that pin, all 22 are relationship edges (13
    # parent-child, 9 sibling), and no engine regression is implied (M097/S01
    # measured identically with and without its guard). A future growth is
    # still red, and the gate's name-free ``incorrects`` list keeps it
    # auditable.
    assert counts["incorrect_reported"] <= baseline["incorrect_reported"], (
        "verdict-ground-truth gate regressed: "
        f"incorrect_reported={counts['incorrect_reported']} grew past the "
        f"pinned baseline {baseline['incorrect_reported']} -- the export now "
        "reports more reviewed-wrong facts."
    )
