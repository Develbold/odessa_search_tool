"""CLI acceptance tests for the GEDCOM diff command (``odessa-diff``).

The diff module has its own unit tests (tests/test_gedcom_diff.py); these pin
the *command-line surface* -- the human report, the ``--json`` shape, the
``--unified`` fallback, and the documented exit codes (0 default / 1 on
``--exit-code`` with differences / 2 on IO error or malformed input) -- via
the installed entry
point module ``odessa_tool.gedcom_diff_cli``. Fixtures are hand-written with
synthetic names (INV-05).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odessa_tool.gedcom_diff_cli import main

_BEFORE = """\
0 HEAD
1 SOUR odessa_tool
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Anna /Weber/
1 _STID weber_anna
1 _SID P1
0 TRLR
"""

_AFTER = """\
0 HEAD
1 SOUR odessa_tool
1 GEDC
2 VERS 5.5.1
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Anna /Weber/
1 _STID weber_anna
1 _SID P1
1 DEAT
0 TRLR
"""


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    before = tmp_path / "before.ged"
    after = tmp_path / "after.ged"
    before.write_text(_BEFORE, encoding="utf-8")
    after.write_text(_AFTER, encoding="utf-8")
    return before, after


def test_human_report_lists_the_changed_person(files, capsys):
    code = main([str(files[0]), str(files[1])])
    out = capsys.readouterr().out

    assert code == 0
    assert "INDI: added=0 removed=0 changed=1" in out
    assert "~ Anna Weber" in out
    assert "DEAT: (added)" in out


def test_json_shape(files, capsys):
    code = main(["--json", str(files[0]), str(files[1])])
    out = capsys.readouterr().out

    data = json.loads(out)
    assert code == 0
    assert data["indis"][0]["kind"] == "changed"
    assert data["indis"][0]["fields"][0]["tag"] == "DEAT"
    assert "fams" in data


def test_exit_code_is_zero_by_default_even_with_differences(files):
    assert main([str(files[0]), str(files[1])]) == 0


def test_exit_code_flag_returns_one_on_differences(files):
    assert main(["--exit-code", str(files[0]), str(files[1])]) == 1


def test_exit_code_flag_returns_zero_when_identical(tmp_path):
    same = tmp_path / "same.ged"
    same.write_text(_BEFORE, encoding="utf-8")
    assert main(["--exit-code", str(same), str(same)]) == 0


def test_malformed_input_exits_two_not_a_traceback(tmp_path, capsys):
    """A file outside GEDCOM's grammar is a usage/IO error (exit 2), never an
    unhandled exception -- whose exit 1 would read as 'differences exist'
    under --exit-code."""
    malformed = tmp_path / "bad.ged"
    malformed.write_text("1 NAME Anna /Weber/\n", encoding="utf-8")
    other = tmp_path / "ok.ged"
    other.write_text(_BEFORE, encoding="utf-8")

    code = main([str(malformed), str(other)])
    err = capsys.readouterr().err

    assert code == 2
    assert "malformed GEDCOM input" in err
    assert "before any level-0 record" in err


def test_missing_file_exits_two(tmp_path):
    assert main([str(tmp_path / "nope.ged"), str(tmp_path / "also.ged")]) == 2


def test_unified_output_is_a_raw_text_diff(files, capsys):
    code = main(["--unified", str(files[0]), str(files[1])])
    out = capsys.readouterr().out

    assert code == 0
    assert "--- before.ged" in out
    assert "+1 DEAT" in out


def test_script_wrapper_delegates_to_the_module() -> None:
    """scripts/gedcom_diff.py is a thin wrapper: its ``main`` is the module's."""
    import importlib.util

    script_path = Path(__file__).parent.parent / "scripts" / "gedcom_diff.py"
    spec = importlib.util.spec_from_file_location("gedcom_diff_script", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.main is main
