"""Guards for the M073/S03 post-crawl sub-pass profiler
(``scripts/profile_post_crawl_passes.py``).

The profiler is the measurement that names WHICH
``reconcile_family_consistency`` sub-pass still owns the export tail, so its
two load-bearing properties need a pin of their own:

* the sub-pass list comes from the orchestrator's OWN source
  (``inspect.getsource`` + a ``self._x(`` regex), not from a hardcoded list
  that could drift -- and a private helper a sub-pass calls internally is not
  reported as a sub-pass (that would double-count its time);
* a run that measures nothing, or that loses a sub-pass the orchestrator
  calls, FAILS instead of printing an empty/partial table and exiting 0.

Offline and synthetic only: the profiler imports no network module, writes no
file unless ``--csv`` is given, and builds its graph from generated names.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import inspect
import re
from pathlib import Path

import pytest

from odessa_tool.graph import PersonGraph

_SCRIPT = (
    Path(__file__).resolve().parents[1] / "scripts" / "profile_post_crawl_passes.py"
)


def _load_profiler():
    spec = importlib.util.spec_from_file_location(
        "profile_post_crawl_passes", _SCRIPT,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def profiler():
    return _load_profiler()


def test_source_has_no_network_imports() -> None:
    """Offline by construction: nothing in the script can open a socket."""
    tree = ast.parse(_SCRIPT.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    forbidden = {
        "socket", "ssl", "http", "urllib", "requests", "httpx", "aiohttp",
    }
    assert not (imported & forbidden), sorted(imported & forbidden)


def test_sub_pass_list_is_derived_from_the_orchestrator_source(profiler) -> None:
    source = inspect.getsource(PersonGraph.reconcile_family_consistency)
    direct_calls = re.findall(r"self\.(_[a-z][a-z0-9_]*)\(", source)
    derived = profiler.orchestrated_sub_passes()

    assert derived, "profiler found no sub-pass in the orchestrator source"
    assert derived == tuple(sorted(set(direct_calls)))
    assert all(callable(getattr(PersonGraph, name, None)) for name in derived)


def test_internal_helper_is_not_reported_as_a_sub_pass(profiler) -> None:
    """``_merge_identity`` is reached from inside sub-passes; counting it as a
    sub-pass would double-count its cumulative time."""
    derived = set(profiler.orchestrated_sub_passes())
    assert "_merge_identity" not in derived
    bodies = "\n".join(
        inspect.getsource(getattr(PersonGraph, name)) for name in derived
    )
    assert "self._merge_identity(" in bodies


def test_profile_records_every_orchestrated_sub_pass(profiler) -> None:
    table = profiler.load_variant_table()
    graph = profiler.build_synthetic_graph(3)
    sub_passes, wall = profiler.profile_pass(graph, table)

    assert wall > 0.0
    assert set(sub_passes) == set(profiler.orchestrated_sub_passes())
    assert all(cumtime >= 0.0 for cumtime in sub_passes.values())


def test_main_names_the_dominant_sub_pass(profiler, capsys) -> None:
    exit_code = profiler.main(["--families", "3"])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "dominant sub-pass: " in out
    # Count is derived from the orchestrator source, so assert the measured
    # count equals the expected count rather than pinning 11.
    assert re.search(r"sub-passes measured: (\d+) of \1\b", out), out


def test_empty_profile_fails_instead_of_reporting_nothing(
    profiler, monkeypatch, capsys,
) -> None:
    monkeypatch.setattr(
        profiler, "profile_pass", lambda graph, table: ({}, 0.0),
    )

    assert profiler.main(["--families", "2"]) == 1
    out = capsys.readouterr().out
    assert "error: no sub-pass frames" in out
    assert "dominant sub-pass" not in out


def test_missing_sub_pass_frame_fails_instead_of_partial_measurement(
    profiler, monkeypatch, capsys,
) -> None:
    real_profile_pass = profiler.profile_pass

    def _drop_one(graph, table):
        sub_passes, wall = real_profile_pass(graph, table)
        sub_passes.pop(sorted(sub_passes)[0])
        return sub_passes, wall

    monkeypatch.setattr(profiler, "profile_pass", _drop_one)

    assert profiler.main(["--families", "2"]) == 1
    out = capsys.readouterr().out
    assert "missing profile frames:" in out
    assert "error: the orchestrator calls sub-pass methods" in out


@pytest.mark.parametrize(
    "argv",
    [["--families", "0"], ["--families", "-3"], ["--top", "-1"]],
)
def test_malformed_cli_arguments_are_rejected(profiler, argv) -> None:
    with pytest.raises(SystemExit) as excinfo:
        profiler.main(argv)
    assert excinfo.value.code == 2


def test_default_run_writes_no_files(profiler, monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.chdir(tmp_path)

    assert profiler.main(["--families", "2"]) == 0
    assert list(tmp_path.iterdir()) == []


def test_csv_option_writes_the_table(profiler, tmp_path) -> None:
    target = tmp_path / "passes.csv"

    assert profiler.main(["--families", "2", "--csv", str(target)]) == 0
    lines = target.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "sub_pass,cumulative_seconds,share_of_wall"
    assert len(lines) == 1 + len(profiler.orchestrated_sub_passes())


def test_bounded_int_rejects_non_numeric(profiler) -> None:
    parse = profiler._bounded_int(1, "--families")
    with pytest.raises(argparse.ArgumentTypeError):
        parse("many")
