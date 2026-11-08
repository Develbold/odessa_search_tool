"""Offline battery for the ground-truth check wrapper
(``scripts/ground_truth_check.py``, M038/S02).

The wrapper's whole value is that it cannot lie: it either prints one
name-free, source-bound JSON line measured from the real reviewed corpus, or
it exits 2 with an explicit MEM079 message and no result line.  Every failure
path therefore has to be pinned offline, because on a worktree / CI worker
the corpus is absent by design (MEM079) and the operator machine is the only
place the happy path can ever execute.

Pinned here:

- **Absent corpus** (no ``odessa_results`` at all, and an empty one): exit 2,
  empty stdout, MEM079 message, and the gate is never even called.
- **Absent warm cache**: exit 2 with the MEM079 cache message -- the corpus
  alone is not enough to measure.
- **Malformed ``--output-dir``**: empty string, an existing regular file, a
  non-creatable path, and the reviewed corpus's own directory are all refused
  before the gate runs.
- **Malformed index**: invalid JSON, no ``subject`` object, and an empty
  subject name are refused rather than guessed.
- **Gate abort**: the gate's ``SystemExit`` becomes exit 2 with no stdout --
  "could not measure" never looks like a result.
- **Success and red runs**: exactly one JSON line with
  ``source_revision`` / ``floor_green`` / ``counts``; exit 0 when the floor is
  green, exit 1 when it is red, and the line is name-free either way (INV-05).
- **Discovery**: the newest index *with a live sidecar* wins; a newer export
  without verdicts cannot shadow the reviewed corpus.
- **Source binding**: the digest is stable, well-formed, index-bound (an
  unstaged edit does not move it -- the documented caveat) and a non-repo
  path is a setup failure.

INV-05: every name below is synthetic (the "Mustermann" family used by the
existing gate batteries), and the only real-repository interaction is a
read-only ``git ls-files -s`` over the tracked tree.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import ground_truth_check as check
from scripts import verdict_ground_truth_gate as gate

_SUBJECT = {"given": "Anna", "surname": "Mustermann"}


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------


def _make_corpus(
    root: Path,
    *,
    stem: str = "Mustermann_Anna",
    payload: dict | None = None,
    sidecar: bool = True,
    mtime: float | None = None,
) -> Path:
    """A synthetic reviewed corpus under ``<root>/odessa_results``.

    ``payload`` defaults to an index carrying only the subject object -- all
    the wrapper reads from the index before handing off to the gate (the gate
    itself is stubbed in these tests, since a real replay needs the gitignored
    operator cache)."""
    results = root / "odessa_results"
    results.mkdir(parents=True, exist_ok=True)
    index = results / f"{stem}_review.json"
    index.write_text(
        json.dumps(payload if payload is not None else {"subject": dict(_SUBJECT)}),
        encoding="utf-8",
    )
    if sidecar:
        (results / f"{stem}_review_verdicts.jsonl").write_text("", encoding="utf-8")
    if mtime is not None:
        os.utime(index, (mtime, mtime))
    return index


def _make_cache(root: Path) -> Path:
    cache = root / ".odessa_cache"
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def _stub_gate(monkeypatch, *, result=None, raises: BaseException | None = None) -> dict:
    """Replace the gate's two entry points; return the captured CLI argv.

    The wrapper must drive ``gate.parse_args`` + ``gate.run_and_evaluate`` --
    never a second copy of the replay logic -- so stubbing exactly those two
    both isolates the test from the operator cache and pins that contract."""
    captured: dict = {}

    def fake_parse_args(argv):
        captured["argv"] = list(argv)
        return object()

    def fake_run_and_evaluate(args):  # noqa: ARG001 - shape mirrors the gate
        if raises is not None:
            raise raises
        return result

    monkeypatch.setattr(gate, "parse_args", fake_parse_args)
    monkeypatch.setattr(gate, "run_and_evaluate", fake_run_and_evaluate)
    return captured


def _assert_setup_failure(rc: int, out: str, err: str) -> None:
    """A setup failure: exit 2, no result line, an explicit message."""
    assert rc == check.EXIT_SETUP
    assert out == "", f"setup failure must print no stdout result, got {out!r}"
    assert f"{check.PROG}:" in err


# ----------------------------------------------------------------------
# Absent corpus / absent cache (MEM079 -- never silently pass)
# ----------------------------------------------------------------------


def test_absent_corpus_dir_exits_two_and_never_calls_the_gate(
    tmp_path, capsys, monkeypatch
):
    """No ``odessa_results`` directory at all: exit 2, MEM079, no stdout, and
    the gate is not invoked (a missing corpus must not reach the replay)."""
    called: list = []
    monkeypatch.setattr(gate, "run_and_evaluate", lambda args: called.append(args))

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
        "--output-dir", str(tmp_path / "out"),
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "MEM079" in err
    assert "no reviewed corpus" in err
    assert called == []


def test_empty_results_dir_exits_two_and_never_calls_the_gate(
    tmp_path, capsys, monkeypatch
):
    """An existing but empty results dir is the same gap as a missing one."""
    results = tmp_path / "odessa_results"
    results.mkdir()
    _make_cache(tmp_path)
    called: list = []
    monkeypatch.setattr(gate, "run_and_evaluate", lambda args: called.append(args))

    rc = check.main([
        "--results-dir", str(results),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "MEM079" in err
    assert called == []


def test_index_without_sidecar_is_not_a_reviewed_corpus(
    tmp_path, capsys, monkeypatch
):
    """An export with no verdicts sidecar is not reviewed ground truth, so a
    lone ``*_review.json`` still reds as an absent corpus."""
    _make_corpus(tmp_path, sidecar=False)
    _make_cache(tmp_path)
    called: list = []
    monkeypatch.setattr(gate, "run_and_evaluate", lambda args: called.append(args))

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "MEM079" in err
    assert called == []


def test_corpus_present_but_cache_absent_exits_two(tmp_path, capsys, monkeypatch):
    """The corpus alone cannot measure: no warm cache means no zero-request
    replay, so the check must red instead of replaying cold or passing."""
    _make_corpus(tmp_path)
    called: list = []
    monkeypatch.setattr(gate, "run_and_evaluate", lambda args: called.append(args))

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "MEM079" in err
    assert "warm cache" in err
    assert called == []


# ----------------------------------------------------------------------
# Malformed / unsafe output dir
# ----------------------------------------------------------------------


def test_empty_output_dir_argument_is_refused(tmp_path, capsys, monkeypatch):
    """``--output-dir ''`` is a caller typo, not a request for a tmp dir -- a
    silent substitution would hide the mistake."""
    _make_corpus(tmp_path)
    _make_cache(tmp_path)
    called: list = []
    monkeypatch.setattr(gate, "run_and_evaluate", lambda args: called.append(args))

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
        "--output-dir", "   ",
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "--output-dir" in err and "empty" in err
    assert called == []


def test_output_dir_that_is_a_regular_file_is_refused(tmp_path, capsys, monkeypatch):
    """A file at the --output-dir path cannot hold the replayed export."""
    _make_corpus(tmp_path)
    _make_cache(tmp_path)
    blocked = tmp_path / "not-a-dir"
    blocked.write_text("x", encoding="utf-8")
    called: list = []
    monkeypatch.setattr(gate, "run_and_evaluate", lambda args: called.append(args))

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
        "--output-dir", str(blocked),
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "not a directory" in err
    assert called == []


def test_uncreatable_output_dir_is_refused(tmp_path, capsys, monkeypatch):
    """A path whose parent is a regular file cannot be created; the failure
    must surface as a setup error before the gate runs."""
    _make_corpus(tmp_path)
    _make_cache(tmp_path)
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    called: list = []
    monkeypatch.setattr(gate, "run_and_evaluate", lambda args: called.append(args))

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
        "--output-dir", str(blocker / "nested"),
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "could not be created" in err
    assert called == []


def test_corpus_dir_as_output_dir_is_refused(tmp_path, capsys, monkeypatch):
    """The replay seeds the original index into the output dir; using the
    reviewed corpus's own directory would touch reviewed operator state."""
    _make_corpus(tmp_path)
    _make_cache(tmp_path)
    called: list = []
    monkeypatch.setattr(gate, "run_and_evaluate", lambda args: called.append(args))

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
        "--output-dir", str(tmp_path / "odessa_results"),
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "refusing to use the reviewed corpus" in err
    assert called == []


# ----------------------------------------------------------------------
# Malformed index
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param("{not json", id="invalid-json"),
        pytest.param({"no_subject": True}, id="no-subject-object"),
        pytest.param({"subject": "Anna Mustermann"}, id="subject-not-an-object"),
        pytest.param({"subject": {"given": "", "surname": "Mustermann"}}, id="empty-given"),
        pytest.param({"subject": {"given": "Anna", "surname": "   "}}, id="blank-surname"),
        pytest.param({"subject": {"given": "Anna"}}, id="missing-surname"),
    ],
)
def test_unusable_index_is_refused_rather_than_guessed(
    tmp_path, capsys, monkeypatch, payload
):
    """A subject the wrapper cannot read means it cannot know whose crawl to
    replay; guessing could replay another family and look green by accident."""
    results = tmp_path / "odessa_results"
    results.mkdir(parents=True)
    index = results / "Mystery_review.json"
    index.write_text(
        payload if isinstance(payload, str) else json.dumps(payload),
        encoding="utf-8",
    )
    (results / "Mystery_review_verdicts.jsonl").write_text("", encoding="utf-8")
    _make_cache(tmp_path)
    called: list = []
    monkeypatch.setattr(gate, "run_and_evaluate", lambda args: called.append(args))

    rc = check.main([
        "--results-dir", str(results),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
        "--output-dir", str(tmp_path / "out"),
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "reviewed subject" in err
    assert called == []


# ----------------------------------------------------------------------
# Gate abort and the two real outcomes
# ----------------------------------------------------------------------


def test_gate_abort_becomes_exit_two_with_no_result_line(
    tmp_path, capsys, monkeypatch
):
    """The gate raises ``SystemExit(2)`` when the replay cannot run cleanly
    (cache miss, live request).  The wrapper must translate that into "could
    not measure" -- exit 2 and no JSON -- never into a pass or a red."""
    _make_corpus(tmp_path)
    _make_cache(tmp_path)
    _stub_gate(monkeypatch, raises=SystemExit(2))

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
        "--output-dir", str(tmp_path / "out"),
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "MEM079" in err
    assert "could not produce a result" in err


def test_gate_load_error_becomes_exit_two_with_no_result_line(
    tmp_path, capsys, monkeypatch
):
    """A load/IO error inside the gate is also "could not measure"."""
    _make_corpus(tmp_path)
    _make_cache(tmp_path)
    _stub_gate(monkeypatch, raises=OSError("boom"))

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
        "--output-dir", str(tmp_path / "out"),
    ])

    out, err = capsys.readouterr()
    _assert_setup_failure(rc, out, err)
    assert "MEM079" in err


def test_green_run_prints_one_name_free_source_bound_json_line(
    tmp_path, capsys, monkeypatch
):
    """The happy path: exactly one JSON line carrying the three contract keys,
    the gate's own counts, and no names anywhere in stdout (INV-05)."""
    _make_corpus(tmp_path)
    _make_cache(tmp_path)
    result = gate.GateResult(
        correct_total=2,
        correct_found=2,
        incorrect_reported=1,
        recalls_total=1,
        recalls_found=1,
    )
    captured = _stub_gate(monkeypatch, result=result)

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
        "--output-dir", str(tmp_path / "out"),
    ])

    out, err = capsys.readouterr()
    assert rc == check.EXIT_OK
    assert err == ""

    lines = out.strip().splitlines()
    assert len(lines) == 1, f"expected one JSON line, got {lines!r}"
    payload = json.loads(lines[0])
    assert set(payload) == {"source_revision", "floor_green", "counts"}
    assert payload["floor_green"] is True
    assert payload["counts"] == result.as_counts()
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", payload["source_revision"])

    # INV-05: name-free stdout -- neither the synthetic subject's names nor
    # its export base name may appear in the result line.
    for name in ("Anna", "Mustermann", "Mustermann_Anna"):
        assert name not in out

    # The wrapper drove the gate's own CLI surface with the discovered corpus.
    argv = captured["argv"]
    assert str(tmp_path / "odessa_results" / "Mustermann_Anna_review.json") in argv
    assert "--on-miss" in argv and argv[argv.index("--on-miss") + 1] == "abort"
    assert argv[argv.index("--given") + 1] == "Anna"
    assert argv[argv.index("--surname") + 1] == "Mustermann"
    # Operator crawl shape (docs/open_tasks.md section 32) by default.
    assert argv[argv.index("--max-tree-search-depth") + 1] == "1"
    assert argv[argv.index("--max-generations") + 1] == "5"
    assert argv[argv.index("--max-requests") + 1] == "5000"


def test_red_floor_exits_one_but_still_prints_the_evidence_line(
    tmp_path, capsys, monkeypatch
):
    """A red floor is a measurement, not a failure to measure: exit 1 *and*
    the JSON line, so the red run leaves comparable evidence."""
    _make_corpus(tmp_path)
    _make_cache(tmp_path)
    result = gate.GateResult(correct_total=1, correct_lost=1)
    _stub_gate(monkeypatch, result=result)

    rc = check.main([
        "--results-dir", str(tmp_path / "odessa_results"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
        "--output-dir", str(tmp_path / "out"),
    ])

    out, err = capsys.readouterr()
    assert rc == check.EXIT_RED
    assert err == ""
    payload = json.loads(out.strip())
    assert payload["floor_green"] is False
    assert payload["counts"]["correct_lost"] == 1


# ----------------------------------------------------------------------
# Discovery
# ----------------------------------------------------------------------


def test_discovery_picks_the_newest_index_that_has_a_sidecar(tmp_path):
    """A newer re-export without a verdicts sidecar must not shadow the
    reviewed corpus: only sidecar-bearing indexes are candidates."""
    reviewed = _make_corpus(
        tmp_path, stem="Mustermann_Anna", sidecar=True, mtime=1_000.0
    )
    _make_corpus(
        tmp_path, stem="Stray_Export", sidecar=False, mtime=9_000.0
    )

    discovered = check.discover_corpus(tmp_path / "odessa_results")

    assert discovered == reviewed


def test_discovery_returns_none_without_a_results_dir(tmp_path):
    assert check.discover_corpus(tmp_path / "missing") is None


def test_discovery_picks_the_newest_of_two_reviewed_corpora(tmp_path):
    older = _make_corpus(tmp_path, stem="Older_One", sidecar=True, mtime=1_000.0)
    newer = _make_corpus(tmp_path, stem="Newer_One", sidecar=True, mtime=5_000.0)

    discovered = check.discover_corpus(tmp_path / "odessa_results")

    assert discovered == newer
    assert discovered != older


# ----------------------------------------------------------------------
# Source binding
# ----------------------------------------------------------------------


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
    )


def test_source_revision_is_well_formed_and_stable():
    """The revision is a ``sha256:<hex>`` digest over the real checkout's
    tracked index, deterministic across calls (no timestamps, no locale)."""
    first = check.source_revision(check._REPO_ROOT)
    second = check.source_revision(check._REPO_ROOT)

    assert first == second
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", first)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")
def test_source_revision_is_index_bound(tmp_path):
    """The digest follows the *tracked index*: a staged content change moves
    it, an unstaged working-tree edit does not.  The second half documents the
    honest limitation called out in the module docstring (the milestone
    validator's own content-hashed revision wins when they disagree)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    module = repo / "module.py"
    module.write_text("VALUE = 1\n", encoding="utf-8")
    _git(repo, "add", "module.py")

    staged_rev = check.source_revision(repo)
    assert re.fullmatch(r"sha256:[0-9a-f]{64}", staged_rev)

    module.write_text("VALUE = 2\n", encoding="utf-8")
    assert check.source_revision(repo) == staged_rev, (
        "an unstaged edit must not move the index digest (documented caveat)"
    )

    _git(repo, "add", "module.py")
    assert check.source_revision(repo) != staged_rev


def test_source_revision_refuses_a_non_repository_path(tmp_path):
    """No source binding means no evidence: a non-repo path is a setup error,
    never an empty or made-up digest."""
    with pytest.raises(check.SetupError):
        check.source_revision(tmp_path / "not-a-repository")


def test_source_revision_refuses_when_git_cannot_run(monkeypatch, tmp_path):
    """A missing/unrunnable git binary must red as a setup error rather than
    silently emitting a digest for an unbound tree."""

    def fake_run(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(check.subprocess, "run", fake_run)

    with pytest.raises(check.SetupError) as excinfo:
        check.source_revision(tmp_path)
    assert "git could not be run" in str(excinfo.value)
