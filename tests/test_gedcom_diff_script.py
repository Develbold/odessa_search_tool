"""CLI acceptance tests for scripts/gedcom_diff.py.

The diff module has its own unit tests (tests/test_gedcom_diff.py); these pin
the *command-line surface*: the human report, the ``--json`` shape, the
``--unified`` fallback, and the documented exit codes (0 default / 1 on
``--exit-code`` with differences / 2 on IO error). Fixtures are hand-written
with synthetic names (INV-05).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "gedcom_diff.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("gedcom_diff_cli", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
def script():
    return _load_script()


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    before = tmp_path / "before.ged"
    after = tmp_path / "after.ged"
    before.write_text(_BEFORE, encoding="utf-8")
    after.write_text(_AFTER, encoding="utf-8")
    return before, after


def test_human_report_lists_the_changed_person(script, files, capsys):
    code = script.main([str(files[0]), str(files[1])])
    out = capsys.readouterr().out

    assert code == 0
    assert "INDI: added=0 removed=0 changed=1" in out
    assert "~ Anna Weber" in out
    assert "DEAT: (added)" in out


def test_json_shape(script, files, capsys):
    code = script.main(["--json", str(files[0]), str(files[1])])
    out = capsys.readouterr().out

    import json

    data = json.loads(out)
    assert code == 0
    assert data["indis"][0]["kind"] == "changed"
    assert data["indis"][0]["fields"][0]["tag"] == "DEAT"
    assert "fams" in data


def test_exit_code_is_zero_by_default_even_with_differences(script, files):
    code = script.main([str(files[0]), str(files[1])])
    assert code == 0


def test_exit_code_flag_returns_one_on_differences(script, files):
    code = script.main(["--exit-code", str(files[0]), str(files[1])])
    assert code == 1


def test_exit_code_flag_returns_zero_when_identical(script, tmp_path):
    same = tmp_path / "same.ged"
    same.write_text(_BEFORE, encoding="utf-8")
    code = script.main(["--exit-code", str(same), str(same)])
    assert code == 0


def test_missing_file_exits_two(script, tmp_path):
    code = script.main([str(tmp_path / "nope.ged"), str(tmp_path / "also.ged")])
    assert code == 2


def test_unified_output_is_a_raw_text_diff(script, files, capsys):
    code = script.main(["--unified", str(files[0]), str(files[1])])
    out = capsys.readouterr().out

    assert code == 0
    assert "--- before.ged" in out
    assert "+1 DEAT" in out
