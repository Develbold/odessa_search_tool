"""Negative and positive coverage for the S01 replay verification script.

The verification script itself replays the reviewed corpus; these tests pin
its pass/refuse logic on synthetic GEDCOM exports (INV-05: all names are
from the committed synthetic pool) plus the fresh-clone loud skip. The S04
T01 pins cover SC2: the four-infant fold, the b-less death-only phantom
class and the father-only-family shape (all anchored on dates and GEDCOM
structure, never on a name or an xref ordinal).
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


# The four sibling infants, anchored on the register's own dates (M094/S02).
_INFANTS = (
    ("@I10@", "31 AUG 1866", "20 OCT 1867"),
    ("@I11@", "23 JAN 1870", "28 JAN 1870"),
    ("@I12@", "25 FEB 1871", "27 FEB 1871"),
    ("@I13@", "22 JAN 1874", "23 JAN 1874"),
)


def _fam(xref: str, husband: str | None = None, wife: str | None = None,
         children: tuple[str, ...] = ()) -> str:
    lines = [f"0 {xref} FAM"]
    if husband:
        lines.append(f"1 HUSB {husband}")
    if wife:
        lines.append(f"1 WIFE {wife}")
    for child in children:
        lines.append(f"1 CHIL {child}")
    return "\n".join(lines) + "\n"


def _death_only(xref: str, death_date: str, *, given: str = "Christina",
                place: str = "Neu Arcis") -> str:
    """A b-less death-only identity.

    With a name/place matching an exported infant birth inside the fold's
    window it is the @I4@/@I116@ phantom class; with no such birth it is a
    legitimate death-only person.
    """
    return (
        f"0 {xref} INDI\n"
        f"1 NAME {given} /Kienholz/\n"
        "1 DEAT\n"
        f"2 DATE {death_date}\n"
        f"2 PLAC {place}\n"
    )


def _infant_blocks() -> list[str]:
    return [
        _indi(xref, birth, "Neu Arcis", death_date=death, death_place="Neu Arcis")
        for xref, birth, death in _INFANTS
    ]


def _infant_export(*, wife: str | None = "@I9@",
                   children: tuple[str, ...] | None = None) -> str:
    fam = _fam(
        "@F1@", husband="@I1@", wife=wife,
        children=tuple(x for x, _b, _d in _INFANTS) if children is None else children,
    )
    return _export(*_infant_blocks(), fam)


def _combined_export() -> str:
    """SC1's two same-named identities plus the folded infants and family."""
    elder = _indi(
        "@I1@", "1809", "Poland",
        death_date="28 DEC 1864", death_place="Neu Arcis",
        notes=_CORROBORATION,
    )
    younger = _indi("@I2@", "15 MAY 1844", "Neu Arcis")
    fam = _fam(
        "@F1@", husband="@I1@", wife="@I2@",
        children=tuple(x for x, _b, _d in _INFANTS),
    )
    return _export(elder, younger, *_infant_blocks(), fam)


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


def test_fam_blocks_split_on_independent_records():
    text = _export(
        _fam("@F1@", husband="@I1@", wife="@I2@", children=("@I3@",)),
        _fam("@F2@", husband="@I4@", wife="@I5@"),
    )
    blocks = verify._fam_blocks(text)
    assert set(blocks) == {"@F1@", "@F2@"}
    assert verify._tag_values(blocks["@F1@"], "CHIL") == ["@I3@"]


# ---------------------------------------------------------------------------
# SC2 -- each infant exports once with birth+death, no phantom class
# ---------------------------------------------------------------------------

def test_four_infant_fold_shape_passes(tmp_path):
    result = verify.verify_infant_fold(_write(tmp_path, _infant_export()))
    assert result["verdict"] == "pass"
    assert result["infants"] == 4
    assert result["infant_deat"] == 4
    assert result["infant_xrefs"] == [x for x, _b, _d in _INFANTS]
    assert result["b_less_deat"] == 0
    assert result["father_only_infant_fams"] == 0
    assert result["families"] == 1


def test_b_less_death_only_phantom_is_refused(tmp_path):
    fam = _fam(
        "@F1@", husband="@I1@", wife="@I9@",
        children=tuple(x for x, _b, _d in _INFANTS),
    )
    # Same name and place as the b.1866 infant, inside the fold's window, but
    # a date the pinned-infant anchors do not claim.
    text = _export(*_infant_blocks(), _death_only("@I20@", "1 JAN 1868", given="Peter"), fam)
    with pytest.raises(SystemExit, match="DEAT but no BIRT"):
        verify.verify_infant_fold(_write(tmp_path, text))


def test_legitimate_death_only_person_is_not_a_phantom(tmp_path):
    """A death-only individual with no same-named birth identity inside the
    fold's window at the same place is a legitimate export shape, not the
    phantom class the SC2 pin targets."""
    text = _export(
        *_infant_blocks(),
        _death_only("@I20@", "2 JAN 1930", given="Erasmus"),
        _fam(
            "@F1@", husband="@I1@", wife="@I9@",
            children=tuple(x for x, _b, _d in _INFANTS),
        ),
    )
    result = verify.verify_infant_fold(_write(tmp_path, text))
    assert result["verdict"] == "pass"
    assert result["b_less_deat"] == 1
    assert result["phantom_b_less"] == 0


def _linked_indi(
    xref: str, given: str, *, birth: str | None = None,
    birth_place: str | None = None, death: str | None = None,
    death_place: str | None = None, famc: str | None = None,
) -> str:
    lines = [f"0 {xref} INDI", f"1 NAME {given} /Kienholz/"]
    if birth or birth_place:
        lines.append("1 BIRT")
        if birth:
            lines.append(f"2 DATE {birth}")
        if birth_place:
            lines.append(f"2 PLAC {birth_place}")
    if death or death_place:
        lines.append("1 DEAT")
        if death:
            lines.append(f"2 DATE {death}")
        if death_place:
            lines.append(f"2 PLAC {death_place}")
    if famc:
        lines.append(f"1 FAMC {famc}")
    return "\n".join(lines) + "\n"


def test_b_less_death_of_a_different_household_is_not_a_phantom(tmp_path):
    """A same-named death-only individual inside the window at the same place
    is NOT a missed fold when its own parent cells name another father than
    the birth's recorded parent: that pair is two families, and the engine's
    INV-03 shape keeps the person rather than grafting the edge on."""
    text = _export(
        *_infant_blocks(),
        _linked_indi("@I30@", "Peter", birth="1844"),
        _linked_indi("@I31@", "Peter", birth="1850"),
        _linked_indi("@I32@", "Gottlieb"),
        _linked_indi(
            "@I33@", "Christina", birth="2 MAR 1862",
            birth_place="Neu Arcis", famc="@F7@",
        ),
        # The death row's parent cells name Gottlieb, a different father.
        _linked_indi(
            "@I34@", "Christina", death="9 SEP 1863",
            death_place="Neu Arcis", famc="@F8@",
        ),
        _fam(
            "@F1@", husband="@I1@", wife="@I9@",
            children=tuple(x for x, _b, _d in _INFANTS),
        ),
        _fam("@F7@", husband="@I30@", wife="@I31@", children=("@I33@",)),
        _fam("@F8@", husband="@I32@", children=("@I34@",)),
    )
    result = verify.verify_infant_fold(_write(tmp_path, text))
    assert result["verdict"] == "pass"
    assert result["b_less_deat"] == 1
    assert result["phantom_b_less"] == 0


def test_b_less_death_with_a_matching_father_cell_is_still_a_phantom(tmp_path):
    """The parent-cell exception is a POSITIVE comparison: when the death's
    recorded father is the birth's own father (a different xref for the same
    man, the register's grandmother-cell shape), the standing split is the
    phantom class and is refused."""
    text = _export(
        *_infant_blocks(),
        _linked_indi("@I30@", "Peter", birth="1844"),
        _linked_indi("@I31@", "Rosine"),
        _linked_indi("@I32@", "Peter", birth="1809"),
        _linked_indi("@I33@", "Rosine"),
        _linked_indi(
            "@I34@", "Christina", birth="2 MAR 1862",
            birth_place="Neu Arcis", famc="@F7@",
        ),
        _linked_indi(
            "@I35@", "Christina", death="9 SEP 1863",
            death_place="Neu Arcis", famc="@F8@",
        ),
        _fam(
            "@F1@", husband="@I1@", wife="@I9@",
            children=tuple(x for x, _b, _d in _INFANTS),
        ),
        _fam("@F7@", husband="@I30@", wife="@I31@", children=("@I34@",)),
        _fam("@F8@", husband="@I32@", wife="@I33@", children=("@I35@",)),
    )
    with pytest.raises(SystemExit, match="DEAT but no BIRT"):
        verify.verify_infant_fold(_write(tmp_path, text))


def test_phantom_father_only_family_is_refused(tmp_path):
    # The @F20@ shape: a father-only family holding the infant children.
    fam = _fam(
        "@F1@", husband="@I1@", wife=None,
        children=tuple(x for x, _b, _d in _INFANTS),
    )
    text = _export(*_infant_blocks(), fam)
    with pytest.raises(SystemExit, match="father-only family"):
        verify.verify_infant_fold(_write(tmp_path, text))


def test_infant_outside_a_mother_bearing_family_is_refused(tmp_path):
    text = _export(*_infant_blocks())
    with pytest.raises(SystemExit, match="mother-bearing family"):
        verify.verify_infant_fold(_write(tmp_path, text))


def test_duplicate_infant_birth_identity_is_refused(tmp_path):
    duplicate = _indi(
        "@I21@", "23 JAN 1870", "Neu Arcis",
        death_date="28 JAN 1870", death_place="Neu Arcis",
    )
    fam = _fam(
        "@F1@", husband="@I1@", wife="@I9@",
        children=tuple(x for x, _b, _d in _INFANTS),
    )
    text = _export(*_infant_blocks(), duplicate, fam)
    with pytest.raises(SystemExit, match="exports 2 time"):
        verify.verify_infant_fold(_write(tmp_path, text))


def test_split_birth_and_death_identities_are_refused(tmp_path):
    # A birth identity without its death, and a same-named death identity
    # anchored on a different birth date -- the pre-fold split shape.
    split = _indi(
        "@I21@", "30 JAN 1870", "Neu Arcis",
        death_date="28 JAN 1870", death_place="Neu Arcis",
    )
    blocks = []
    for xref, birth, death in _INFANTS:
        if birth == "23 JAN 1870":
            blocks.append(_indi(xref, birth, "Neu Arcis"))
            blocks.append(split)
        else:
            blocks.append(
                _indi(xref, birth, "Neu Arcis", death_date=death,
                      death_place="Neu Arcis")
            )
    fam = _fam(
        "@F1@", husband="@I1@", wife="@I9@",
        children=tuple(x for x, _b, _d in _INFANTS),
    )
    with pytest.raises(SystemExit, match="different identities"):
        verify.verify_infant_fold(_write(tmp_path, _export(*blocks, fam)))


def test_infant_missing_its_pinned_death_is_refused(tmp_path):
    blocks = []
    for xref, birth, death in _INFANTS:
        if birth == "31 AUG 1866":
            blocks.append(_indi(xref, birth, "Neu Arcis"))
        else:
            blocks.append(
                _indi(xref, birth, "Neu Arcis", death_date=death,
                      death_place="Neu Arcis")
            )
    fam = _fam(
        "@F1@", husband="@I1@", wife="@I9@",
        children=tuple(x for x, _b, _d in _INFANTS),
    )
    with pytest.raises(SystemExit, match="pinned death date"):
        verify.verify_infant_fold(_write(tmp_path, _export(*blocks, fam)))


def test_missing_export_path_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="does not exist"):
        verify.verify_infant_fold(tmp_path / "absent.ged")


def test_verify_export_covers_sc1_and_sc2(tmp_path):
    result = verify.verify_export(_write(tmp_path, _combined_export()))
    assert result["verdict"] == "pass"
    assert result["younger_xref"] == "@I2@"
    assert result["elder_xref"] == "@I1@"
    assert result["infants"] == 4
    assert result["b_less_deat"] == 0
    assert result["father_only_infant_fams"] == 0


def test_verify_export_refuses_when_only_sc1_holds(tmp_path):
    with pytest.raises(SystemExit, match="infant birth anchor"):
        verify.verify_export(_write(tmp_path, _corrected()))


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
