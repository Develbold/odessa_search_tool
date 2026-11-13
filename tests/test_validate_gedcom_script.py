"""CLI acceptance tests for scripts/validate_gedcom.py (M052/S04 T01).

The validator module has its own rule tests (tests/test_gedcom_validate.py);
these tests pin the *command-line surface* only: the per-file human report,
the ``--json`` shape, the three documented exit codes (0 ok / 1 errors /
2 usage or IO) and the read-only guarantee. Every fixture is hand-written
so the counts are independent of the exporter, and every name comes from
the synthetic pool (INV-05); no network or cache is involved.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

_SCRIPT_PATH = Path(__file__).parent.parent / "scripts" / "validate_gedcom.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("validate_gedcom", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None, (
        "scripts/validate_gedcom.py must stay importable -- the CLI is the "
        "only read-back check for exported files"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# 3 INDI, 1 FAM, 1 SOUR -- the same independent shape as the module tests.
_VALID = """\
0 HEAD
1 SOUR odessa_tool
2 NAME odessa_tool
1 GEDC
2 VERS 5.5.1
2 FORM LINEAGE-LINKED
1 CHAR UTF-8
0 @I1@ INDI
1 NAME Sterbweiderich /Mustermann/
1 _STID stid-father
1 _SID P1
1 SEX M
1 FAMS @F1@
0 @I2@ INDI
1 NAME Christine /Mueller/
1 _STID stid-mother
1 _SID P2
1 SEX F
1 FAMS @F1@
0 @I3@ INDI
1 NAME Karl /Mustermann/
1 _STID stid-child
1 _SID P3
1 SEX M
1 FAMC @F1@
0 @F1@ FAM
1 HUSB @I1@
1 WIFE @I2@
1 CHIL @I3@
1 MARR
2 DATE 1 JAN 1900
2 SOUR @S1@
0 @S1@ SOUR
1 TITL https://example.invalid/sheet.txt
0 TRLR
"""

# P2 repeats P1 -> duplicate_sid (an error), plus two same-name people
# sharing one content binding -> a duplicate_stid warning group.
_DUPLICATE_SID = _VALID.replace("1 _SID P2\n", "1 _SID P1\n")
_SHARED_STID = _VALID.replace("1 _STID stid-child\n", "1 _STID stid-father\n")
# A FAM pointer with no target record -> dangling_fam (an error).
_DANGLING = _VALID.replace("1 FAMC @F1@", "1 FAMC @F9@")
# One line outside the level/tag grammar -> malformed_line (an error).
_MALFORMED = _VALID.replace("1 SEX M\n1 FAMC @F1@", "not a gedcom line\n1 FAMC @F1@")


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "tree.ged"
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_file_exits_0_and_reports_indi_fam_counts(tmp_path, capsys):
    module = _load_script()
    path = _write(tmp_path, _VALID)

    assert module.main([str(path)]) == 0

    out = capsys.readouterr().out
    assert str(path) in out
    assert "ok" in out
    assert "INDI=3" in out
    assert "FAM=1" in out
    assert "SOUR=1" in out
    assert "error:" not in out


def test_duplicate_sid_exits_1_and_names_the_error(tmp_path, capsys):
    module = _load_script()
    path = _write(tmp_path, _DUPLICATE_SID)

    assert module.main([str(path)]) == 1

    out = capsys.readouterr().out
    assert "FAIL" in out
    assert "duplicate_sid" in out
    assert "P1" in out


def test_duplicate_stid_is_a_warning_not_an_error(tmp_path, capsys):
    module = _load_script()
    path = _write(tmp_path, _SHARED_STID)

    assert module.main([str(path)]) == 0

    out = capsys.readouterr().out
    assert "ok" in out
    assert "duplicate _STID groups=1" in out
    assert "warning: duplicate_stid" in out
    assert "error:" not in out


def test_dangling_reference_exits_1(tmp_path, capsys):
    module = _load_script()
    path = _write(tmp_path, _DANGLING)

    assert module.main([str(path)]) == 1

    out = capsys.readouterr().out
    assert "dangling_fam" in out
    assert "@F9@" in out


def test_malformed_line_exits_1(tmp_path, capsys):
    module = _load_script()
    path = _write(tmp_path, _MALFORMED)

    assert module.main([str(path)]) == 1

    out = capsys.readouterr().out
    assert "malformed_line" in out


def test_missing_path_exits_2_and_reports_on_stderr(tmp_path, capsys):
    module = _load_script()
    missing = tmp_path / "does-not-exist.ged"

    assert module.main([str(missing)]) == 2

    captured = capsys.readouterr()
    assert "cannot read" in captured.err
    assert captured.out == ""


def test_no_paths_is_a_usage_error(capsys):
    module = _load_script()

    with pytest.raises(SystemExit) as excinfo:
        module.main([])

    assert excinfo.value.code == 2


def test_json_emits_parseable_reports(tmp_path, capsys):
    module = _load_script()
    good = _write(tmp_path, _VALID)
    bad = tmp_path / "bad.ged"
    bad.write_text(_DUPLICATE_SID, encoding="utf-8")

    assert module.main(["--json", str(good), str(bad)]) == 1

    payload = json.loads(capsys.readouterr().out)
    assert isinstance(payload, list)
    assert [entry["path"] for entry in payload] == [str(good), str(bad)]
    assert payload[0]["ok"] is True
    assert payload[0]["counts"]["indi"] == 3
    assert payload[1]["ok"] is False
    assert "duplicate_sid" in {issue["code"] for issue in payload[1]["errors"]}


def test_json_is_clean_on_a_single_valid_file(tmp_path, capsys):
    module = _load_script()
    path = _write(tmp_path, _VALID)

    assert module.main(["--json", str(path)]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 1
    assert payload[0]["ok"] is True
    assert payload[0]["counts"] == {
        "indi": 3,
        "fam": 1,
        "sour": 1,
        "unique_sid": 3,
        "duplicate_stid_groups": 0,
    }


def test_validation_never_modifies_the_input_file(tmp_path, capsys):
    module = _load_script()
    path = _write(tmp_path, _DUPLICATE_SID)
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    assert module.main([str(path)]) == 1
    assert module.main(["--json", str(path)]) == 1

    assert hashlib.sha256(path.read_bytes()).hexdigest() == before
