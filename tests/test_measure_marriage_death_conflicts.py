"""Tests for scripts/measure_marriage_death_conflicts.py (M047/S01 T05: the
gate's name-free kept-vs-rejected census, recorded offline over a synthetic
corpus).

Uses the importlib.util pattern from tests/test_measure_cache_read_cost.py
(which follows tests/test_measure_evidence_cost.py) to load the script
without adding scripts/ to sys.path permanently.

The script is OFFLINE and NETWORK-FREE: it runs the REAL crawl
(``odessa_tool.crawl.run_crawl``) over stubbed transport, constructs no
``.odessa_cache`` (``use_cache=False``), and every measured run carries
``max_requests=0`` -- the structural guard that turns any unpatched
live-path call into ``RequestBudgetExceeded`` before a byte could leave the
process. Pins below poison every socket constructor and assert the run still
completes.

INV-05: the script's corpus uses letter-coded synthetic name tokens and the
committed reviewed place vocabulary only, so this battery itself carries no
row-shaped names and the printed record is name-free.
"""

from __future__ import annotations

import importlib.util
import re
import socket
import sys
import tempfile
from pathlib import Path

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "measure_marriage_death_conflicts.py"


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "measure_marriage_death_conflicts", _SCRIPT_PATH,
    )
    assert spec is not None, (
        "measure_marriage_death_conflicts.py must stay importable from scripts/ "
        "-- the sync with tests/test_measure_marriage_death_conflicts.py broke"
    )
    module = importlib.util.module_from_spec(spec)
    # Registered before exec so the module's dataclass can resolve its own
    # module (the stdlib dataclasses path looks the class's module up in
    # sys.modules).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# --- the record surface -----------------------------------------------------


def test_script_is_importable_and_main_returns_the_record():
    mod = _load_script()
    record = mod.main([])
    assert isinstance(record, dict), (
        "main() must return the count record -- the determinism and category "
        "pins are record-based, like the sibling measure batteries"
    )
    for category in (
        mod.KEPT_WITH_CONFLICT,
        mod.REJECTED_TOO_YOUNG,
        mod.REJECTED_SAME_DOCUMENT,
        mod.REJECTED_NO_PROVENANCE,
    ):
        assert category in record, f"record is missing the {category!r} count"
    assert "cases" in record, "record is missing the case total"


def test_census_counts_match_the_designed_corpus():
    """The measured counts are exactly the corpus plan's: four kept cases,
    three too-young, two same-document, three no-provenance -- and every
    case's observed disposition matched its designed category (measure()
    raises otherwise, so reaching here is the gate-regression proof)."""
    mod = _load_script()
    record = mod.main([])
    assert record[mod.KEPT_WITH_CONFLICT] == 4
    assert record[mod.REJECTED_TOO_YOUNG] == 3
    assert record[mod.REJECTED_SAME_DOCUMENT] == 2
    assert record[mod.REJECTED_NO_PROVENANCE] == 3
    assert record["cases"] == 12
    assert record["cases"] == sum(
        record[category] for category in mod.CATEGORIES
    )


def test_corpus_covers_every_category_and_is_built_from_the_plan():
    mod = _load_script()
    cases = mod._build_cases()
    observed = [case.expected for case in cases]
    for category in mod.CATEGORIES:
        assert observed.count(category) > 0, f"corpus has no {category!r} case"
    planned = {
        category: count for category, count in mod._CASE_PLAN
    }
    for category, count in planned.items():
        assert observed.count(category) == count, (
            f"{category}: plan says {count}, corpus built {observed.count(category)}"
        )
    # Every case's documents are distinct synthetic URLs except the
    # no-provenance case's deliberate snippet-only (empty-URL) document.
    for case in cases:
        assert case.marriage_url, "every case must name the document carrying its marriage"
        assert any(url == case.marriage_url for url, _text in case.hits)


def test_printed_record_is_name_free_and_carries_the_counts(capsys):
    mod = _load_script()
    record = mod.main([])
    out = capsys.readouterr().out

    assert "marriage chronology gate census" in out, out
    assert "D047" in out, out
    assert "odessa_tool.crawl.run_crawl" in out, (
        f"the record must name the real crawl surface it measured:\n{out}"
    )
    assert f"cases: {record['cases']}" in out, out
    for category in mod.CATEGORIES:
        assert f"{category}: {record[category]}" in out, out
    assert "rejected_total: 8" in out, out
    assert "kept_with_conflict_total: 4" in out, out
    assert "observed disposition matched its designed category" in out, out

    # Name-free: no synthetic person token, no corpus URL, no filesystem
    # path, and no name-shaped text reaches the printed record.
    assert "Given" not in out and "Surname" not in out, out
    assert "example.invalid" not in out, out
    assert "/tmp" not in out and "Temp" not in out, out


def test_two_runs_print_identical_records():
    """Determinism: no RNG, no date, and no environment read beyond argv, so
    the printed record and the count dict are identical run to run."""
    mod = _load_script()
    first = mod.render_record(mod.measure())
    second = mod.render_record(mod.measure())
    assert first == second, "the printed record is not deterministic"


# --- offline / real-cache-free structural pins ------------------------------


def test_script_never_opens_a_socket_or_touches_the_real_cache(monkeypatch, tmp_path, capsys):
    """Behavioural pins: with every socket constructor poisoned, main still
    runs to completion; run from an empty cwd, nothing materializes there
    (no ``.odessa_cache``, no workdir leakage)."""
    def _poison(*_args, **_kwargs):
        raise AssertionError("measure_marriage_death_conflicts must never open a socket")

    monkeypatch.setattr(socket, "socket", _poison)
    monkeypatch.setattr(socket, "create_connection", _poison)
    monkeypatch.chdir(tmp_path)

    mod = _load_script()
    record = mod.main([])
    capsys.readouterr()

    assert record["cases"] == 12, "the poisoned-socket run must still measure every case"
    assert list(tmp_path.iterdir()) == [], (
        f"the script wrote outside its own TemporaryDirectory: "
        f"{[p.name for p in tmp_path.iterdir()]}"
    )
    assert not Path(".odessa_cache").exists(), (
        "the measured runs must not construct the real cache"
    )
    assert Path(tempfile.gettempdir()).is_dir(), "platform temp dir sanity"


def test_source_is_offline_and_carries_no_live_site_constants():
    """The script's source imports no live-site modules or nondeterminism
    sources, references no live-site constant, and reads no environment
    state."""
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    for banned in ("socket", "urllib", "requests", "random", "datetime", "os", "time"):
        pattern = re.compile(
            rf"^[ \t]*(?:import|from)\s+(?:[a-z_]+\.)?{banned}\b", re.MULTILINE,
        )
        assert not pattern.search(source), (
            f"measure_marriage_death_conflicts must not import {banned!r} "
            f"(banned: live-site modules, the transport stack, and "
            f"nondeterminism sources)"
        )
    assert "ODESSA_" not in source, (
        "the script must not reference the live-site constants"
    )
    assert "os.environ" not in source and "getenv" not in source, (
        "the script must read no environment state beyond argv"
    )


def test_runs_carry_the_max_requests_zero_guard_and_cache_off():
    """The structural offline guard is in the source: each measured crawl
    runs with ``max_requests=0`` (any unpatched live-path call raises
    ``RequestBudgetExceeded`` before a request leaves) and cache writing off
    (no ``.odessa_cache``)."""
    source = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "max_requests=0" in source, "the max_requests=0 guard must stay in the source"
    assert "use_cache=False" in source, "the real cache must stay off"
    docstring = (_load_script().__doc__ or "").lower()
    for marker in ("offline", "socket", "max_requests=0", "inv-05", "name-free"):
        assert marker in docstring, f"docstring must state {marker!r}"


# --- observed-disposition classification (the gate matrix) ------------------


def test_each_category_is_classified_from_the_real_crawl_graph():
    """Per-category proof that `_observed_disposition` reads the graph, not
    the corpus label: one case of each shape is run and classified."""
    mod = _load_script()
    import logging

    logger = logging.getLogger("test_measure_marriage_death_conflicts")
    logger.addHandler(logging.NullHandler())
    logger.propagate = False

    cases = mod._build_cases()
    with tempfile.TemporaryDirectory() as tmpdir:
        for category in mod.CATEGORIES:
            case = next(c for c in cases if c.expected == category)
            graph = mod._run_case(case, Path(tmpdir), logger)
            observed = mod._observed_disposition(graph, case.marriage_url)
            assert observed == category, (
                f"case {case.index}: expected {category!r}, classified {observed!r}"
            )


def test_a_mismatched_designed_category_fails_loudly(monkeypatch):
    """Negative test: if the crawl's observed disposition ever stops matching
    the corpus label (a gate regression, e.g. a same-document death silently
    kept), measure() raises instead of printing a plausible count."""
    mod = _load_script()

    original = mod._build_cases()

    def _relabelled():
        # Claim the same-document case is supposed to be kept-with-conflict.
        return [
            mod.Case(
                case.index,
                mod.KEPT_WITH_CONFLICT if case.expected == mod.REJECTED_SAME_DOCUMENT
                else case.expected,
                case.root, case.hits, case.marriage_url,
            )
            for case in original
        ]

    monkeypatch.setattr(mod, "_build_cases", _relabelled)
    try:
        mod.measure()
    except AssertionError as error:
        assert "designed" in str(error) and "observed" in str(error), str(error)
    else:  # pragma: no cover - the failure path is the point
        raise AssertionError("a designed-vs-observed mismatch must raise")


def test_docstring_carries_the_measured_record():
    """The script's docstring is the census record's durable home (the
    M032/M042 measured-numbers pattern): corpus counts, not timings."""
    docstring = _load_script().__doc__ or ""
    normalized = re.sub(r"\s+", " ", docstring)
    assert "Measured record" in normalized, (
        "docstring must carry the measured record block"
    )
    for pin in (
        "12 cases",
        "4 kept_with_conflict",
        "3 rejected_too_young",
        "2 rejected_same_document",
        "3 rejected_no_provenance",
    ):
        assert pin in normalized, f"docstring record must pin {pin!r}"


def test_kept_note_is_required_on_both_spouses():
    """Negative test: the kept disposition is proven by the conflict note on
    BOTH spouses, so a graph with the marriage recorded but the note missing
    is a hard failure, not a silent 'kept'."""
    mod = _load_script()
    import logging

    logger = logging.getLogger("test_measure_marriage_death_conflicts_note")
    logger.addHandler(logging.NullHandler())
    logger.propagate = False

    case = next(c for c in mod._build_cases() if c.expected == mod.KEPT_WITH_CONFLICT)
    with tempfile.TemporaryDirectory() as tmpdir:
        graph = mod._run_case(case, Path(tmpdir), logger)
        # Strip both conflict notes: the classification must now refuse.
        for person in graph.people():
            person.notes.clear()
        try:
            mod._observed_disposition(graph, case.marriage_url)
        except AssertionError as error:
            assert "conflict note" in str(error), str(error)
        else:  # pragma: no cover - the failure path is the point
            raise AssertionError("a kept marriage without the note must not classify as kept")
