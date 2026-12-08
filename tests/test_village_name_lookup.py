"""Tests for scripts/village_name_lookup.py — the multilingual village-name lookup.

The helper searches `docs/village_names_review.md` (the 2026-12-08 research
table over the place groups) and returns matching rows **with the German name
first**. Matching is exact-string only (INV-02: a lookup, never a similarity
match): a query resolves when its casefolded form equals the row's canonical,
one of its documented German spellings, or any name candidate inside its
ru/ro/uk/pl cells (parenthetical glosses, slash-separated renames, noise
prefixed like "ex-"/"later" stripped). Curated place-group spellings the doc's
display columns do not repeat fall back to `canonical_place`.

INV-05: every name below is a toponym from the reviewed table; no person names.
"""

from __future__ import annotations

import sys
from pathlib import Path

import scripts.village_name_lookup as vnl

REPO_ROOT = Path(__file__).resolve().parent.parent


def _canonicals(*names: str) -> set[str]:
    out: set[str] = set()
    for name in names:
        out.update(row["canonical"] for row in vnl.lookup(name))
    return out


def test_the_table_parses_at_its_documented_row_count():
    """Drift guard on the real doc, mirroring the place-groups sync gate."""
    rows = vnl.load_rows()
    assert len(rows) == 373  # the research table's documented row count
    assert all(row["canonical"] and row["german"] for row in rows)


def test_cyrillic_resolves_to_the_german_row():
    # "Арциз" is the Russian form of both Alt-Arcis and the spell-shared Arzis;
    # both rows return, German-first by construction.
    assert _canonicals("Арциз") >= {"Alt Arcis", "Arzis"}
    # Neu-Arcis' Soviet-era? no: modern Ukrainian name Вишняки (PR #33's
    # corrected GRHC prefill typo Вешняки).
    assert _canonicals("Вишняки") == {"Neu Arcis"}


def test_latin_glosses_inside_language_cells_match():
    # The post-2024 Ukrainian rename and its pre-2024 form both resolve to
    # Alt-Posttal — including the "ex-" prefixed continuation the cell carries.
    assert _canonicals("Ярославове") >= {"Alt Posttal"}
    assert _canonicals("Малоярославець Другий") >= {"Alt Posttal"}
    # The parenthetical Latin gloss of the Russian cell matches too.
    assert _canonicals("Vishnjaki") == {"Neu Arcis"}


def test_the_interwar_romanian_form_matches():
    # Naslavcea is Naslautscha's 1924-official / modern Romanian form.
    assert _canonicals("Naslavcea") == {"Naslautscha"}


def test_sofievca_resolves_to_sofiewka_only():
    # The 1892 Kahul colony's 1938 Romanian form is Sofievca/Sofieni -- NOT
    # Sofiental, which the cluster-7 evidence pass (§102) confirmed is a
    # different village. The anti-merge must hold through the lookup.
    assert _canonicals("Sofievca") == {"Sofiewka"}


def test_sofiewka_returns_only_its_own_row():
    # The Sophiewka/Sofiefka spelling pair was reverted to a separate group
    # by the §102 evidence pass; the stale table row that spelled its cell
    # "Sofiewka" must not leak through the lookup (review finding, PR #27).
    assert _canonicals("Sofiewka") == {"Sofiewka"}
    assert _canonicals("Sophiefka") == {"Sophiefka"}


def test_sofievka_resolves_to_sofiental_only():
    # Sofiental's current Russian name literally is Софиевка/Sofievka (its
    # documented gloss) -- the lookup must return Sofiental and never the
    # same-named-in-Russian Sofiewka colony. This is the trap the NDSU GRHC
    # "Sofiental -> Carpenko/Sofiewka" row recreated; §102 names it wrong.
    assert _canonicals("Sofievka") == {"Sofiental"}


def test_the_two_sofie_colonies_never_return_each_other():
    sofiental = vnl.lookup("Sofiental")
    sofiewka = vnl.lookup("Sofievca")
    assert _canonicals("Sofiental") == {"Sofiental"}
    assert {r["canonical"] for r in sofiental}.isdisjoint(
        {r["canonical"] for r in sofiewka}
    )


def test_curated_spellings_fall_back_through_canonical_place():
    # "Altposttal" is a pre-merge spelling row's canonical in the doc; the
    # surviving canonical row comes FIRST, followed by the historical row.
    found = [row["canonical"] for row in vnl.lookup("Altposttal")]
    assert found == ["Alt Posttal", "Altposttal"]


def test_documentation_tokens_never_match():
    # "unclear" and "n/a" are cell states, not names: a curator querying a
    # word that appears as a value marker gets no false table dump.
    assert vnl.lookup("unclear") == ()
    assert vnl.lookup("n/a") == ()
    assert vnl.lookup("unclear (defunct)") == ()


def test_the_corrected_verdict_rows_match_only_themselves():
    # The three rows rewritten by the PR #27 review: no cross-village leaks.
    assert _canonicals("Elinow Bereske") == {"Elinow Bereske"}
    assert _canonicals("Neu Dubitsche") == {"Neu Dubitsch"}


def test_an_unknown_place_returns_no_rows():
    # Exact-string only: nothing fuzzy rescues an undocumented spelling.
    assert vnl.lookup("Falschendorf") == ()
    assert vnl.lookup("Sofjenka") == ()


def test_cli_exit_contract(capsys):
    assert vnl.main(["NoSuchPlatsdorf"]) == 1
    assert vnl.main(["Naslavcea"]) == 0
    # multiple queries: a single miss fails the whole run
    assert vnl.main(["Naslavcea", "NoSuchPlatsdorf"]) == 1
    capsys.readouterr()  # keep the CLI output out of the test log


def test_cli_json_output_is_the_rows(capsys):
    assert vnl.main(["--json", "Naslavcea"]) == 0
    import json

    rows = json.loads(capsys.readouterr().out)
    assert [r["canonical"] for r in rows] == ["Naslautscha"]
