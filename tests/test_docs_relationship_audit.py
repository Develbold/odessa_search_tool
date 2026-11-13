"""Docs guard for the M050/S05/T04 closeout record.

The closeout subsection is the durable record the milestone's success
criteria point at: it must state the measured offline result, the
before/after mechanism by shape class, the provenance exclusions, and the
fact that the live reviewed corpus is untracked operator state which was
not available in the isolated worktree.  Without a guard, the section can
silently lose its audit pointers or gain a real family name.

Style notes follow ``tests/test_docs_search_order.py`` and
``tests/test_invariants.py``:

- the section is sliced by heading level, not by "everything after the
  string", so a later section cannot mask a truncated record;
- the load-bearing phrases are asserted, never whole sentences;
- the name-free check runs the project's own scanner (``scripts/`` is not
  an importable package, so it is loaded from its repo path) plus
  structural checks that hold even on a fresh clone where the
  uncommitted watchlist is absent.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DOCS_PATH = _REPO_ROOT / "docs" / "open_tasks.md"
_SCANNER_PATH = _REPO_ROOT / "scripts" / "scan_personal_data.py"

#: The heading the closeout record must carry (the plan's wording).
_HEADING = "Relationship identity milestone closeout (M050"

#: The actionable shape classes the milestone classified in S01 and then
#: closed across S02-S05.  Kept here as data so a dropped row fails loudly.
_SHAPE_CLASSES = (
    "date-less register sibling",
    "same-name child",
    "same-name children of one family sheet",
    "parent-cell variant",
    "same-name spouse",
    "month-only date",
    "same-name person",
    "withheld-candidate warning",
    "day/month date wording",
    "family consistency / event linking",
)


def _docs() -> str:
    return _DOCS_PATH.read_text(encoding="utf-8")


def _closeout_section() -> str:
    """The closeout section body, from its heading to the next heading of
    the same or a higher level.  Raising here is the intended failure when
    the record is deleted or renamed."""
    lines = _docs().splitlines()
    start = next(
        (i for i, line in enumerate(lines) if _HEADING in line and line.startswith("#")),
        None,
    )
    assert start is not None, (
        "docs/open_tasks.md no longer has a "
        f"'Relationship identity milestone closeout (M050' heading"
    )
    heading = lines[start]
    level = len(heading) - len(heading.lstrip("#"))
    end = len(lines)
    for i in range(start + 1, len(lines)):
        match = re.match(r"^(#{1,6})\s", lines[i])
        if match and len(match.group(1)) <= level:
            end = i
            break
    section = "\n".join(lines[start:end]).strip()
    assert len(section.splitlines()) > 20, (
        "the M050 closeout section is suspiciously short -- it must carry "
        "the measurements, the shape table and the owed operator step"
    )
    return section


def _load_scanner():
    """Load the INV-05 scanner exactly as tests/test_invariants.py does."""
    spec = importlib.util.spec_from_file_location(
        "_m050_docs_scan_personal_data", _SCANNER_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Python 3.12's dataclass machinery resolves cls.__module__ through
    # sys.modules, so register the module before executing it (same
    # preamble as tests/test_invariants.py's scanner loader).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Structure and pointers
# ---------------------------------------------------------------------------


def test_closeout_section_points_at_the_audit_and_the_synthetic_corpus():
    section = _closeout_section()
    assert "scripts/audit_review_verdicts.py" in section, (
        "the closeout record must point at the audit instrument"
    )
    assert "tests/fixtures/relationship_identity/" in section, (
        "the closeout record must point at the committed synthetic corpus"
    )


def test_closeout_section_reports_the_full_suite_and_the_live_gap():
    section = _closeout_section()
    assert ".venv/bin/python -m pytest -q" in section, (
        "the exact full-suite command must be recorded"
    )
    assert re.search(r"\b\d+ passed\b", section), "no pass count recorded"
    assert re.search(r"\b\d+ skipped\b", section), "no skip count recorded"
    assert re.search(r"\b\d+ xfailed\b", section), "no xfail count recorded"
    assert "untracked operator state" in section, (
        "the record must state that the live export/sidecar are untracked"
    )
    lowered = section.lower()
    assert "not measured" in lowered or "not run" in lowered, (
        "the record must not imply a live run happened in this worktree"
    )
    assert "owed" in lowered, (
        "the record must hand the live before/after run to the operator"
    )


def test_closeout_section_keeps_before_after_by_shape_class():
    section = _closeout_section()
    for shape in _SHAPE_CLASSES:
        assert shape in section, f"closeout record dropped shape class: {shape}"
    lowered = section.lower()
    assert "before" in lowered and "after" in lowered, (
        "the shape table must keep its before/after columns"
    )
    for excluded in ("stale", "unmatched", "warning", "reanchored"):
        assert excluded in lowered, (
            f"the provenance exclusions must name {excluded!r}"
        )


# ---------------------------------------------------------------------------
# INV-05: the committed record carries no real personal data
# ---------------------------------------------------------------------------


def test_closeout_section_is_structurally_name_free():
    section = _closeout_section()
    for marker in ("http://", "https://", "www.", "@", "/home/", "document_text"):
        assert marker not in section, (
            f"closeout record must not carry {marker!r} (INV-05: no document "
            "URLs, contact addresses, absolute home paths or raw text)"
        )

    scanner = _load_scanner()
    row_names = scanner.extract_row_names(section)
    assert row_names == [], (
        "closeout record contains a name-shaped row; keep only classes, ids "
        f"and fixture paths. Found: {[str(o) for o in row_names]}"
    )


def test_closeout_section_passes_the_operator_watchlist_when_present():
    """On the machine that holds the uncommitted INV-05 watchlist, scan the
    record with it.  The watchlist is deliberately absent on a fresh clone,
    so the structural checks above are the always-on half."""
    scanner = _load_scanner()
    watchlist = scanner.load_watchlist()
    if watchlist is None or watchlist.is_empty:
        pytest.skip("no operator INV-05 watchlist present; structural half only")
    hits = scanner.scan_text(_closeout_section(), watchlist, source="docs/open_tasks.md")
    assert hits == [], (
        "closeout record hits the INV-05 watchlist "
        f"({len(hits)} hit(s)); keep the record name-free"
    )
