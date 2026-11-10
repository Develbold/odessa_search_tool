"""Tests for scripts/measure_death_only_identity_split.py (M047/S03 T03: the
death-only-discrepancy merge-vs-split census, recorded offline over a
synthetic corpus).

Uses the importlib.util pattern from tests/test_measure_marriage_death_conflicts.py
(which follows tests/test_measure_evidence_cost.py) to load the script without
adding scripts/ to sys.path permanently.

The script is OFFLINE and NETWORK-FREE: it runs the REAL crawl
(``odessa_tool.crawl.run_crawl``) over stubbed transport, constructs no
``.odessa_cache`` (``use_cache=False``), and every measured run carries
``max_requests=0`` -- the structural guard that turns any unpatched live-path
call into ``RequestBudgetExceeded`` before a byte could leave the process.
Pins below poison every socket constructor and assert the run still
completes.

INV-05: the script's corpus uses letter-coded synthetic name tokens and the
committed reviewed place vocabulary only, so this battery itself carries no
row-shaped names and the printed record is name-free.
"""

from __future__ import annotations

import importlib.util
import logging
import re
import socket
import sys
import tempfile
from pathlib import Path

_SCRIPT_PATH = (
    Path(__file__).parent.parent / "scripts" / "measure_death_only_identity_split.py"
)


def _load_script():
    spec = importlib.util.spec_from_file_location(
        "measure_death_only_identity_split", _SCRIPT_PATH,
    )
    assert spec is not None, (
        "measure_death_only_identity_split.py must stay importable from "
        "scripts/ -- the sync with tests/test_measure_death_only_identity_split.py broke"
    )
    module = importlib.util.module_from_spec(spec)
    # Registered before exec so the module's dataclass can resolve its own
    # module (the stdlib dataclasses path looks the class's module up in
    # sys.modules).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    logger.setLevel(logging.CRITICAL)
    return logger


# --- the record surface -----------------------------------------------------


def test_script_is_importable_and_main_returns_the_record():
    mod = _load_script()
    record = mod.main([])
    assert isinstance(record, dict), (
        "main() must return the count record -- the determinism and category "
        "pins are record-based, like the sibling measure batteries"
    )
    for category in (mod.MERGED_ONE_NODE_WITH_NOTE, mod.SPLIT):
        assert category in record, f"record is missing the {category!r} count"
    assert "cases" in record, "record is missing the case total"


def test_census_counts_match_the_designed_corpus():
    """The measured counts are exactly the corpus plan's: five merged cases
    (three death year, two death place) and three splits (two birth year, one
    birth place) -- and every case's observed disposition matched its
    designed category (measure() raises otherwise, so reaching here is the
    death-only gate's regression proof)."""
    mod = _load_script()
    record = mod.main([])
    assert record[mod.MERGED_ONE_NODE_WITH_NOTE] == 5
    assert record[mod.SPLIT] == 3
    assert record["cases"] == 8
    assert record["cases"] == sum(record[category] for category in mod.CATEGORIES)


def test_both_death_fields_are_represented_in_the_merged_cases():
    """The merged half of the census covers both death-only dimensions, so a
    regression that only special-cases death YEAR (leaving death place to
    split) cannot pass."""
    mod = _load_script()
    shapes = [case.shape for case in mod._build_cases()
              if case.expected == mod.MERGED_ONE_NODE_WITH_NOTE]
    assert shapes.count(mod.SHAPE_DEATH_YEAR) == 3
    assert shapes.count(mod.SHAPE_DEATH_PLACE) == 2


def test_corpus_covers_every_category_and_is_built_from_the_plan():
    mod = _load_script()
    cases = mod._build_cases()
    planned_categories: dict[str, int] = {}
    planned_shapes: dict[str, int] = {}
    for category, shape, count in mod._CASE_PLAN:
        planned_categories[category] = planned_categories.get(category, 0) + count
        planned_shapes[shape] = planned_shapes.get(shape, 0) + count
    for category in mod.CATEGORIES:
        assert planned_categories[category] > 0, f"corpus has no {category!r} case"
        assert [c.expected for c in cases].count(category) == planned_categories[category], (
            f"{category}: plan says {planned_categories[category]}, corpus built "
            f"{[c.expected for c in cases].count(category)}"
        )
    for shape, count in planned_shapes.items():
        assert [c.shape for c in cases].count(shape) == count, (
            f"{shape}: plan says {count}, corpus built "
            f"{[c.shape for c in cases].count(shape)}"
        )
    # Every case's two documents are distinct synthetic URLs.
    for case in cases:
        urls = [url for url, _text in case.hits]
        assert len(urls) == 2 and len(set(urls)) == 2, urls


def test_printed_record_is_name_free_and_carries_the_counts(capsys):
    mod = _load_script()
    record = mod.main([])
    out = capsys.readouterr().out

    assert "death-only identity disposition census" in out, out
    assert "M047/S03" in out, out
    assert "odessa_tool.crawl.run_crawl" in out, (
        f"the record must name the real crawl surface it measured:\n{out}"
    )
    assert f"cases: {record['cases']}" in out, out
    for category in mod.CATEGORIES:
        assert f"{category}: {record[category]}" in out, out
    assert "merged_one_node_with_note: 5" in out, out
    assert "split: 3" in out, out
    assert "observed disposition matched its designed category" in out, out

    # Per-case dispositions are listed with their fixed shape names.
    for case in mod._build_cases():
        assert f"case {case.index}: {case.expected} [{case.shape}]" in out, out

    # Name-free: no synthetic person token, no corpus URL, no filesystem
    # path, and no place name reaches the printed record.
    assert "Given" not in out and "Surname" not in out, out
    assert "example.invalid" not in out, out
    assert "/tmp" not in out and "Temp" not in out, out
    assert "Wittenberg" not in out and "Tarutino" not in out, out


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
        raise AssertionError("measure_death_only_identity_split must never open a socket")

    monkeypatch.setattr(socket, "socket", _poison)
    monkeypatch.setattr(socket, "create_connection", _poison)
    monkeypatch.chdir(tmp_path)

    mod = _load_script()
    record = mod.main([])
    capsys.readouterr()

    assert record["cases"] == 8, "the poisoned-socket run must still measure every case"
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
            f"measure_death_only_identity_split must not import {banned!r} "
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


# --- observed-disposition classification (the death-only matrix) -----------


def test_each_category_is_classified_from_the_real_crawl_graph():
    """Per-category proof that `_observed_disposition` reads the graph, not
    the corpus label: one case of each shape is run and classified."""
    mod = _load_script()
    cases = mod._build_cases()
    with tempfile.TemporaryDirectory() as tmpdir:
        for category in mod.CATEGORIES:
            case = next(c for c in cases if c.expected == category)
            graph = mod._run_case(case, Path(tmpdir), _logger(
                "test_measure_death_only_identity_split_category"
            ))
            observed = mod._observed_disposition(graph, case)
            assert observed == category, (
                f"case {case.index}: expected {category!r}, classified {observed!r}"
            )


def test_a_mismatched_designed_category_fails_loudly(monkeypatch, capsys):
    """Negative test: if the crawl's observed disposition ever stops matching
    the corpus label (a gate regression, e.g. a death-only discrepancy
    splitting an identity again), measure() raises instead of printing a
    plausible count."""
    mod = _load_script()

    original = mod._build_cases()

    def _relabelled():
        # Claim a death-only (merged) case is supposed to split.
        return [
            mod.Case(
                case.index,
                mod.SPLIT if case.expected == mod.MERGED_ONE_NODE_WITH_NOTE
                else case.expected,
                case.shape, case.root, case.hits,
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


def test_a_merged_case_losing_its_death_note_fails_loudly():
    """Negative test: the merged disposition is proven by the death
    disagreement note, so a one-node graph without it is a hard failure, not
    a silent 'merged'."""
    mod = _load_script()
    case = next(
        c for c in mod._build_cases()
        if c.expected == mod.MERGED_ONE_NODE_WITH_NOTE
    )
    with tempfile.TemporaryDirectory() as tmpdir:
        graph = mod._run_case(case, Path(tmpdir), _logger(
            "test_measure_death_only_identity_split_note"
        ))
        for person in graph.people():
            person.notes = [
                note for note in person.notes
                if not note.startswith(mod._DEATH_NOTE_PREFIX)
            ]
        try:
            mod._observed_disposition(graph, case)
        except AssertionError as error:
            assert "death-disagreement note" in str(error), str(error)
        else:  # pragma: no cover - the failure path is the point
            raise AssertionError("a merged case without its note must not classify as merged")


def test_a_split_case_without_its_split_note_fails_loudly():
    """Negative test: a split is only accepted when a node carries the
    split-identity note, so the classifier cannot mistake an unrelated
    second node for the M032 split."""
    mod = _load_script()
    case = next(c for c in mod._build_cases() if c.expected == mod.SPLIT)
    with tempfile.TemporaryDirectory() as tmpdir:
        graph = mod._run_case(case, Path(tmpdir), _logger(
            "test_measure_death_only_identity_split_split_note"
        ))
        for person in graph.people():
            person.notes = [
                note for note in person.notes
                if not note.startswith(mod._SPLIT_NOTE_MARKER)
            ]
        try:
            mod._observed_disposition(graph, case)
        except AssertionError as error:
            assert "split-identity note" in str(error), str(error)
        else:  # pragma: no cover - the failure path is the point
            raise AssertionError("two nodes without the split note must not classify as a split")


def test_docstring_carries_the_measured_record():
    """The script's docstring is the census record's durable home (the
    M032/M042 measured-numbers pattern): corpus counts, not timings."""
    docstring = _load_script().__doc__ or ""
    normalized = re.sub(r"\s+", " ", docstring)
    assert "Measured record" in normalized, (
        "docstring must carry the measured record block"
    )
    for pin in (
        "8 cases",
        "5 merged_one_node_with_note",
        "3 split",
        "3 death year",
        "2 death place",
    ):
        assert pin in normalized, f"docstring record must pin {pin!r}"
