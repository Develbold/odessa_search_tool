"""Tests for scripts/measure_review_export_cost.py (R036, D022).

Uses the importlib.util pattern from tests/test_measure_evidence_cost.py
(which follows tests/test_registers_refusals.py) to load the script
without adding scripts/ to sys.path permanently.
"""

from __future__ import annotations

import importlib.util
import re
import socket
from pathlib import Path

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "measure_review_export_cost.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("measure_review_export_cost", _SCRIPT_PATH)
    assert spec is not None, (
        "measure_review_export_cost.py must stay importable from scripts/ "
        "-- the sync with tests/test_measure_review_export_cost.py broke"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_is_importable_and_exposes_main():
    mod = _load_script()
    assert hasattr(mod, "main"), "measure_review_export_cost.py must expose a main() function"


def test_all_candidate_caps_and_recommendation_printed(capsys):
    """main(["--documents", "8"]) runs fast and prints every candidate cap
    plus the recommendation line naming the chosen default."""
    mod = _load_script()
    mod.main(["--documents", "8"])
    out = capsys.readouterr().out

    # Every candidate cap appears as a table row label.
    for cap in ("50,000", "100,000", "200,000", "400,000", "0 (unlimited)"):
        assert cap in out, f"candidate cap {cap!r} must appear in the printed table"

    match = re.search(r"chosen default --review-max-document-chars = ([\d,]+)", out)
    assert match, f"recommendation line missing from output:\n{out}"
    assert match.group(1) == "200,000"


def test_two_runs_are_identical(capsys):
    """Determinism: two runs with the same arguments print identical output."""
    mod = _load_script()
    mod.main(["--documents", "8"])
    out1 = capsys.readouterr().out
    mod.main(["--documents", "8"])
    out2 = capsys.readouterr().out
    assert out1 == out2, "measure_review_export_cost is not deterministic"


def test_chosen_default_matches_crawl_config(capsys):
    """Mechanical sync pin: the default the script recommends must equal
    CrawlConfig.review_document_max_chars -- update both together."""
    mod = _load_script()
    mod.main(["--documents", "8"])
    out = capsys.readouterr().out

    match = re.search(r"chosen default --review-max-document-chars = ([\d,]+)", out)
    assert match, f"recommendation line missing from output:\n{out}"

    from odessa_tool.config import CrawlConfig
    assert int(match.group(1).replace(",", "")) == CrawlConfig.review_document_max_chars, (
        "the measured recommendation and CrawlConfig.review_document_max_chars "
        "have drifted -- update both together (docs/open_tasks.md section 15)"
    )


def test_unlimited_cap_truncates_nothing_and_costs_most(capsys):
    """The 0 (unlimited) row must show zero truncated documents and the
    largest documents-store bytes -- the honest baseline row."""
    mod = _load_script()
    mod.main(["--documents", "8"])
    out = capsys.readouterr().out

    rows = {}
    for line in out.splitlines():
        match = re.match(r"\s*(50,000|100,000|200,000|400,000|0 \(unlimited\))\s+([\d,]+)\s+([\d,]+)\s+", line)
        if match:
            rows[match.group(1)] = (int(match.group(2).replace(",", "")),
                                    int(match.group(3).replace(",", "")))
    assert set(rows) == {"50,000", "100,000", "200,000", "400,000", "0 (unlimited)"}, (
        f"expected one table row per candidate cap; parsed: {rows}"
    )

    unlimited_bytes, unlimited_truncated = rows["0 (unlimited)"]
    assert unlimited_truncated == 0, "cap 0 must truncate nothing"
    assert unlimited_bytes == max(bytes_ for bytes_, _ in rows.values()), (
        "cap 0 (unlimited) must produce the largest documents store"
    )
    capped_bytes, capped_truncated = rows["200,000"]
    assert 0 < capped_bytes < unlimited_bytes, "a finite cap must shrink the store"
    assert 0 < capped_truncated < 8, "at --documents 8 some but not all documents truncate"


def test_docstring_states_offline_and_cache_free():
    """The script's own contract: never touches .odessa_cache, no network.
    The docstring states it; test_docstring... pins that the statement
    survives refactors."""
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert ".odessa_cache" in source, "docstring must state the cache-free contract"
    docstring = _load_script().__doc__ or ""
    lowered = docstring.lower()
    assert "offline" in lowered and "network" in lowered, (
        "docstring must state the offline/no-network contract"
    )


def test_script_never_touches_network_or_cache(monkeypatch, capsys):
    """Behavioural pin: with every socket constructor poisoned, main still
    runs to completion -- and the source imports no cache/http module."""
    def _poison(*_args, **_kwargs):
        raise AssertionError("measure_review_export_cost must never open a socket")

    monkeypatch.setattr(socket, "socket", _poison)
    monkeypatch.setattr(socket, "create_connection", _poison)

    mod = _load_script()
    mod.main(["--documents", "8"])  # would raise on any network attempt
    capsys.readouterr()

    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    for banned in ("http_client", "cache_store", "urllib", "requests", "socket", "http"):
        assert f"import {banned}" not in source and f"from {banned}" not in source, (
            f"measure_review_export_cost must not import {banned!r}"
        )


def test_writes_only_to_a_temp_dir(tmp_path, monkeypatch, capsys):
    """Run from an empty cwd: no stray file may appear outside the script's
    tempfile.TemporaryDirectory."""
    monkeypatch.chdir(tmp_path)
    mod = _load_script()
    mod.main(["--documents", "8"])
    capsys.readouterr()
    assert list(tmp_path.iterdir()) == [], (
        f"measure_review_export_cost wrote outside its temp dir: "
        f"{[p.name for p in tmp_path.iterdir()]}"
    )