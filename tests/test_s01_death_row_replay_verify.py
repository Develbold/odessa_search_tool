"""Negative and positive coverage for the S01 replay verification script.

The verification script itself replays the reviewed corpus; these tests pin
its pass/refuse logic on synthetic GEDCOM exports (INV-05: all names are
from the committed synthetic pool) plus the fresh-clone loud skip.
"""

from __future__ import annotations

import pytest

from scripts import s01_death_row_replay_verify as verify

_CORROBORATION = (
    "Death attributed from a same-named identity: the death record's stated "
    "origin, birth data or parent cells corroborate this identity "
    "(pattern person_fact, source http://example.invalid/register)"
)


def _indi(xref: str, birth_date: str, birth_place: str,
          death_date: str | None = None, death_place: str | None = None,
          notes: str | None = None) -> str:
    lines = [
        f"0 {xref} INDI",
        "1 NAME Peter /Kienholz/",
        "1 BIRT",
        f"2 DATE {birth_date}",
        f"2 PLAC {birth_place}",
    ]
    if death_date or death_place:
        lines.append("1 DEAT")
        if death_date:
            lines.append(f"2 DATE {death_date}")
        if death_place:
            lines.append(f"2 PLAC {death_place}")
    if notes:
        lines.extend(["1 NOTE " + notes])
    return "\n".join(lines) + "\n"


def _export(*blocks: str) -> str:
    return "0 HEAD\n" + "".join(blocks) + "0 TRLR\n"


def _corrected(**overrides: object) -> str:
    elder = _indi(
        "@I1@", "1809", "Poland",
        death_date=overrides.get("elder_death_date", "28 DEC 1864"),
        death_place=overrides.get("elder_death_place", "Neu Arcis"),
        notes=overrides.get("elder_notes", _CORROBORATION),
    )
    younger = _indi(
        "@I2@", "15 MAY 1844", "Neu Arcis",
        death_date=overrides.get("younger_death_date"),
        death_place=overrides.get("younger_death_place"),
    )
    return _export(elder, younger)


def _write(tmp_path, text: str):
    path = tmp_path / "Kienholz_Peter_blood_relatives.ged"
    path.write_text(text, encoding="utf-8")
    return path


def test_corrected_shape_passes(tmp_path):
    result = verify.verify_gedcom(_write(tmp_path, _corrected()))
    assert result["verdict"] == "pass"
    assert result["younger_xref"] == "@I2@"
    assert result["elder_xref"] == "@I1@"
    assert result["younger_death_lines"] == 0
    assert result["individuals"] == 2


def test_younger_carrying_the_1864_row_is_refused(tmp_path):
    text = _corrected(younger_death_date="28 DEC 1864", younger_death_place="Neu Arcis")
    with pytest.raises(SystemExit, match="still carries a withheld death row"):
        verify.verify_gedcom(_write(tmp_path, text))


def test_younger_carrying_the_1973_portland_row_is_refused(tmp_path):
    text = _corrected(younger_death_date="23 FEB 1973", younger_death_place="Portland")
    with pytest.raises(SystemExit, match="still carries a withheld death row"):
        verify.verify_gedcom(_write(tmp_path, text))


def test_elder_without_the_corroboration_note_is_refused(tmp_path):
    text = _corrected(elder_notes="no corroboration recorded")
    with pytest.raises(SystemExit, match="no name-free corroboration note"):
        verify.verify_gedcom(_write(tmp_path, text))


def test_elder_without_the_1864_death_is_refused(tmp_path):
    text = _corrected(elder_death_date="28 DEC 1863")
    with pytest.raises(SystemExit, match="does not carry the expected dated death"):
        verify.verify_gedcom(_write(tmp_path, text))


def test_missing_elder_identity_is_refused(tmp_path):
    younger = _indi("@I2@", "15 MAY 1844", "Neu Arcis")
    with pytest.raises(SystemExit, match="no identity born 1809"):
        verify.verify_gedcom(_write(tmp_path, _export(younger)))


def test_malformed_export_without_indi_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="contains no INDI records"):
        verify.verify_gedcom(_write(tmp_path, "0 HEAD\n0 TRLR\n"))


def test_indi_blocks_split_on_independent_records():
    blocks = verify._indi_blocks(_corrected())
    assert set(blocks) == {"@I1@", "@I2@"}


def test_missing_cache_is_a_loud_skip_exit_zero(tmp_path, capsys):
    rc = verify.main([
        "--given", "Peter", "--surname", "Kienholz",
        "--contact", "test@example.invalid",
        "--cache-dir", str(tmp_path / "absent-cache"),
    ])
    assert rc == 0
    out = capsys.readouterr().out
    assert "SKIPPED" in out and "Nothing was verified" in out


def test_fresh_output_dir_reuses_empty_but_never_a_verdicts_dir(tmp_path):
    empty = tmp_path / "replay"
    empty.mkdir()
    assert verify._fresh_output_dir(empty) == empty

    used = tmp_path / "used"
    used.mkdir()
    (used / "Kienholz_Peter_review_verdicts.jsonl").write_text("", encoding="utf-8")
    fresh = verify._fresh_output_dir(used)
    assert fresh != used
    assert fresh.parent == used
    assert not list(fresh.glob("*_review_verdicts.jsonl"))
