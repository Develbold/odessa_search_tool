"""Docs guard for the M052 GEDCOM export scopes and their validation record.

Two artefacts are pinned here:

* ``docs/open_tasks.md`` section 49 -- the name-free overview and validator
  record the milestone's closeout points at;
* ``README.md`` -- the user-facing flag table, the export overview table,
  ``_SID`` vs ``_STID``, the kinship tag contract, and the People-tab
  export-type filter.

The flag list is built from ``odessa_tool.cli``'s parser, never hardcoded,
so adding a ``--gedcom-*`` flag without documenting it fails this suite
loudly (the same docs-vs-code pattern as ``tests/test_docs_search_order.py``).

Style notes:
- assert the load-bearing short phrases and the overview counts, never whole
  sentences, so ordinary wording edits do not break the suite;
- slice sections by heading level, so a later section cannot mask a
  truncated record;
- the name-free check runs the project's own INV-05 scanner plus structural
  checks that hold on a fresh clone where the operator watchlist is absent.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

from odessa_tool import cli

_REPO_ROOT = Path(__file__).resolve().parent.parent
_DOCS_PATH = _REPO_ROOT / "docs" / "open_tasks.md"
_README_PATH = _REPO_ROOT / "README.md"
_SCANNER_PATH = _REPO_ROOT / "scripts" / "scan_personal_data.py"

_DOCS_HEADING = "GEDCOM export overview and validation (M052"

#: The six files and their planning-census people counts, in the order the
#: docs table lists them.  Kept as data so a dropped or renumbered row
#: fails loudly instead of passing on a loose phrase match.
_EXPORTS = (
    ("full", 6154, "<base>.ged"),
    ("linked", 4344, "<base>_linked.ged"),
    ("blood-relatives", 407, "<base>_blood_relatives.ged"),
    ("kinship", 632, "<base>_kinship.ged"),
    ("blood-spouse-parents", 463, "<base>_blood_spouse_parents.ged"),
    ("blood-spouse-parents closure", 749, "<base>_blood_spouse_parents_closure.ged"),
)


def _docs() -> str:
    return _DOCS_PATH.read_text(encoding="utf-8")


def _readme() -> str:
    return _README_PATH.read_text(encoding="utf-8")


def _section(text: str, heading_fragment: str) -> str:
    """The section body from its heading to the next heading of the same or
    a higher level.  Raising here is the intended failure when the record is
    deleted or renamed."""
    lines = text.splitlines()
    start = next(
        (
            i
            for i, line in enumerate(lines)
            if heading_fragment in line and line.startswith("#")
        ),
        None,
    )
    assert start is not None, (
        f"no section heading containing {heading_fragment!r} -- the record "
        "was deleted or renamed"
    )
    heading = lines[start]
    level = len(heading) - len(heading.lstrip("#"))
    end = len(lines)
    for i in range(start + 1, len(lines)):
        match = re.match(r"^(#{1,6})\s", lines[i])
        if match and len(match.group(1)) <= level:
            end = i
            break
    return "\n".join(lines[start:end]).strip()


def _open_tasks_section() -> str:
    section = _section(_docs(), _DOCS_HEADING)
    assert len(section.splitlines()) > 40, (
        "the M052 GEDCOM record is suspiciously short -- it must carry the "
        "overview table, the per-file validation record and the owed step"
    )
    return section


def _key_options_table() -> str:
    """README.md's Key options table block (same slicer as
    tests/test_docs_search_order.py)."""
    lines = _readme().splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.strip() == "Key options:"),
        None,
    )
    assert start is not None, "README.md no longer has a 'Key options:' table header"
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("###")),
        len(lines),
    )
    table = "\n".join(lines[start + 1 : end])
    assert "|" in table, "README.md's Key options block no longer holds a table"
    return table


def _readme_scope_section() -> str:
    return _section(_readme(), "### GEDCOM export scopes")


def _gedcom_flags() -> list[str]:
    """Every ``--gedcom-*`` flag the CLI parser defines, in declaration
    order.  Built from the parser, never hardcoded, so a new scope flag
    without a README row fails ``test_readme_documents_every_gedcom_flag``."""
    flags: list[str] = []
    for action in cli.build_arg_parser()._actions:
        for option in action.option_strings:
            if option.startswith("--gedcom-"):
                flags.append(option)
    return flags


def _load_scanner():
    """Load the INV-05 scanner exactly as tests/test_invariants.py does."""
    spec = importlib.util.spec_from_file_location(
        "_m052_docs_scan_personal_data", _SCANNER_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# 1. docs/open_tasks.md section 49: the overview and the owed record
# ---------------------------------------------------------------------------


def test_docs_section_lists_all_six_exports_with_their_counts():
    section = _open_tasks_section()
    for name, people, filename in _EXPORTS:
        assert name in section, f"M052 record dropped the {name!r} export row"
        assert filename in section, (
            f"M052 record dropped the {name!r} file name {filename!r}"
        )
        assert f"{people:,}" in section, (
            f"M052 record dropped the {name!r} planning count {people:,}"
        )


def test_docs_section_records_the_default_and_opt_in_flags():
    section = _open_tasks_section()
    for flag in _gedcom_flags():
        assert flag in section, (
            f"M052 record does not name the shipped flag {flag!r}"
        )
    lowered = section.lower()
    assert "default" in lowered, (
        "M052 record must state which files are written by default"
    )


def test_docs_section_pins_the_expected_validation_values():
    section = _open_tasks_section()
    # duplicate _SID is an error and must stay 0; dangling refs must stay 0;
    # duplicate _STID groups are expected and must be explained, not zeroed.
    assert "duplicate `_SID`" in section or "duplicate_sid" in section
    assert re.search(r"duplicate `_SID`[^\n]*= 0", section), (
        "M052 record must state that duplicate _SID is expected to be 0"
    )
    assert "duplicate `_STID`" in section
    assert re.search(r"duplicate `_STID` groups > 0", section), (
        "M052 record must state that duplicate _STID groups are expected > 0"
    )
    assert "dangling refs = 0" in section, (
        "M052 record must state that dangling refs are expected to be 0"
    )
    assert "INV-02" in section, (
        "M052 record must explain the duplicate _STID group as INV-02's "
        "deliberate leave-the-duplicate residual"
    )


def test_docs_section_records_that_the_live_run_is_owed():
    section = _open_tasks_section()
    lowered = section.lower()
    assert "owed" in lowered, (
        "M052 record must hand the live per-file validation to the operator"
    )
    assert "absent" in lowered, (
        "M052 record must state that the live files are absent in the "
        "isolated worktree rather than implying a live run happened"
    )
    assert "scripts/validate_gedcom.py" in section, (
        "M052 record must name the validator command the owed run uses"
    )
    assert re.search(r"\b6,154\b", section) and re.search(r"\b4,344\b", section), (
        "M052 record must keep the full/linked planning counts it validates against"
    )


def test_docs_section_records_the_offline_mechanism_proof():
    section = _open_tasks_section()
    assert "scripts/validate_gedcom.py" in section
    assert "tests/test_gedcom_integrity.py" in section, (
        "M052 record must point at the committed synthetic proof battery"
    )
    assert re.search(r"\b8\b", section), (
        "M052 record must keep the synthetic per-file counts, not just prose"
    )


def test_docs_section_records_tag_coverage():
    section = _open_tasks_section()
    for tag in ("_STID", "_SID", "_KINSHIP", "_AFFINAL", "_CONNECTION", "_DEGREE"):
        assert tag in section, f"M052 record dropped the {tag!r} tag coverage"
    assert "root_id" in section, (
        "M052 record must explain why every file carries the kinship tags"
    )


# ---------------------------------------------------------------------------
# 2. README: every shipped flag, the defaults, the overview and the tags
# ---------------------------------------------------------------------------


def test_readme_documents_every_gedcom_flag():
    table = _key_options_table()
    flags = _gedcom_flags()
    assert len(flags) == 5, (
        "expected the four opt-in GEDCOM scope flags plus the "
        f"--gedcom-export-all convenience alias, parser has {flags!r}"
    )
    for flag in flags:
        assert f"`{flag}`" in table, (
            f"README.md's Key options table has no row for {flag!r}"
        )


def test_readme_states_the_default_full_and_linked_output():
    section = _readme_scope_section()
    assert "default" in section.lower(), (
        "README.md's GEDCOM export scopes section must name the default output"
    )
    for phrase in ("full", "linked"):
        assert phrase in section.lower(), (
            f"README.md's scope section no longer names the {phrase!r} default"
        )
    assert "<base>.ged" in section and "<base>_linked.ged" in section, (
        "README.md's scope section must name the two default files"
    )


def test_readme_has_the_export_overview_table():
    section = _readme_scope_section()
    assert "export-content overview" in section.lower(), (
        "README.md no longer introduces the export-content overview"
    )
    for name, people, _ in _EXPORTS:
        assert name in section, f"README.md overview dropped {name!r}"
        assert f"{people:,}" in section, (
            f"README.md overview dropped the {name!r} count {people:,}"
        )


def test_readme_distinguishes_sid_from_stid():
    section = _readme_scope_section()
    assert "`_SID` vs `_STID`" in section, (
        "README.md must keep the '_SID vs _STID' explanation heading"
    )
    assert "unique" in section.lower(), (
        "README.md must state that _SID is the unique within-file handle"
    )
    assert "content" in section.lower(), (
        "README.md must state that _STID is the content binding"
    )


def test_readme_documents_the_kinship_tags():
    section = _readme_scope_section()
    for tag in ("`_KINSHIP`", "`_AFFINAL`", "`_CONNECTION`", "`_DEGREE`"):
        assert tag in section, f"README.md no longer documents {tag}"
    for value in ("blood", "affinal", "unrelated", "disconnected"):
        assert value in section, (
            f"README.md no longer names the {value!r} kinship class"
        )


def test_readme_documents_the_people_tab_export_type_filter():
    section = _section(_readme(), "### The review explorer")
    assert "filter by export type" in section, (
        "README.md's review explorer section no longer documents the "
        "People-tab export-type filter"
    )
    for export_type in (
        "full",
        "linked",
        "blood-relatives",
        "blood-spouse-parents",
        "blood-spouse-parents-closure",
        "kinship",
    ):
        assert export_type in section, (
            f"README.md's export-type filter bullet dropped {export_type!r}"
        )
    assert "All" in section, (
        "README.md must keep the All (unfiltered) option documented"
    )


def test_readme_points_at_the_docs_record():
    section = _readme_scope_section()
    assert "docs/open_tasks.md" in section and "section 49" in section, (
        "README.md's scope section must point at the docs validation record"
    )


# ---------------------------------------------------------------------------
# 3. INV-05: the committed record carries no real personal data
# ---------------------------------------------------------------------------


def test_docs_section_is_structurally_name_free():
    section = _open_tasks_section()
    for marker in ("http://", "https://", "www.", "@", "/home/", "document_text"):
        assert marker not in section, (
            f"M052 record must not carry {marker!r} (INV-05: no document "
            "URLs, contact addresses, absolute home paths or raw text)"
        )

    scanner = _load_scanner()
    row_names = scanner.extract_row_names(section)
    assert row_names == [], (
        "M052 record contains a name-shaped row; keep only file names, "
        f"counts and tags. Found: {[str(o) for o in row_names]}"
    )


def test_readme_scope_section_is_structurally_name_free():
    # README as a whole legitimately carries links; the export-scope section
    # added for M052 must not introduce record-identifying data of its own.
    section = _readme_scope_section()
    for marker in ("http://", "https://", "@"):
        assert marker not in section, (
            f"README.md's GEDCOM export scopes section must not carry {marker!r}"
        )
    scanner = _load_scanner()
    assert scanner.extract_row_names(section) == []


def test_docs_section_passes_the_operator_watchlist_when_present():
    """On the machine that holds the uncommitted INV-05 watchlist, scan the
    record with it.  The watchlist is deliberately absent on a fresh clone,
    so the structural checks above are the always-on half."""
    scanner = _load_scanner()
    watchlist = scanner.load_watchlist()
    if watchlist is None or watchlist.is_empty:
        pytest.skip("no operator INV-05 watchlist present; structural half only")
    hits = scanner.scan_text(_open_tasks_section(), watchlist, source="docs/open_tasks.md")
    assert hits == [], (
        "M052 record hits the INV-05 watchlist "
        f"({len(hits)} hit(s)); keep the record name-free"
    )
