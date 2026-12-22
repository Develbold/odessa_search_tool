"""A placeholder parent cell in a register is not a name.

The corpus writes an unknown parent cell as a placeholder token -- ``?`` is
the common one, with ``no entry`` / ``unknown`` / ``none`` / ``n/a`` and
fill runs (``___``) also in use. The family-sheet parser refuses these
(``extraction._is_placeholder``); the register parser must refuse the same
set rather than mint a person per occurrence -- an unknown father column
would otherwise become an exported person whose given name is ``?`` under
the child's surname.

Same refusal class as the existing non-name father cells (a 4-digit year, a
dotted place abbreviation) in ``tests/test_registers_refusals.py``, and
refused the same way: no fabricated parent, while the child's own fact is
still emitted (INV-03 -- the cell is rejected, never the person).

Fixtures are synthetic (INV-05) and keep the exact column geometry of the
refusal-class documents, with the placeholder padded to the width of the
real cell it replaces so the column cuts are unchanged.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from odessa_tool.extraction import _is_placeholder
from odessa_tool.registers import (
    _father_cell_is_name,
    _parse_reg_p_parents,
    _parse_reg_p_rows,
    _parse_rows,
    register_candidates,
)

_URL = "https://example.invalid/synthetic-placeholder.txt"

# REG-FM: the Father column holds a placeholder on three rows and a real
# given name on two, so the same document proves both the refusal and the
# absence of over-refusal.
PLACEHOLDER_FATHER_DOC = (
    "Friedenstal Birth Records (synthetic)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother\n"
    "Quellenfeld, Georg            20 Oct 1875 Friedenstal   ?               Dornbrunn, Maria\n"
    "Quellenfeld, Wilhelm           7 Mar 1877 Friedenstal   ?               Dornbrunn, Maria\n"
    "Dornfeld, Jakob               28 Dec 1880 Arzis         no entry        Quellmoor, Eva\n"
    "Ahornbeck, Karl                3 Jun 1882 Friedenstal   Adam            Silberaue, Katharina\n"
    "Winteraue, Maria              15 Oct 1885 Arzis         Ludwig          Ehrenfels, Justine\n"
)

# REG-P: the single Parents column, placeholder on either side of the slash.
PLACEHOLDER_REG_P_DOC = (
    "Neudorf Birth Records (synthetic)\n"
    "\n"
    "Last, First                   Date   Year Place         Parents                   Film/It   Pge\n"
    "Weber, Christina              18 Oct 1883 Neudorf       ?                         2766533/1 14\n"
    "Kessler, Karolina             30 Nov 1881 Neudorf       ?/Karolina Klein          2766533/1 14\n"
    "Fischer, Johann               16 Apr 1885 Klein Neudorf Otto/?                     2766533/1 14\n"
    "Dornfeld, Heinrich             8 May 1878 Bergdorf      Friedrich/Rosina Sauer    2766533/1 14\n"
    "Vogt, Georg                   15 Jun 1881 Neudorf       Otto/Eva Sauer            2766533/1 14\n"
)

PLACEHOLDER_CELLS = ["?", "no entry", "unknown", "none", "n/a", "NO ENTRY", " ? ", "___", "----"]
REAL_NAME_CELLS = ["Adam", "Johann Georg", "Quellenfeld, Georg"]


class TestPlaceholderPredicate:
    @pytest.mark.parametrize("cell", PLACEHOLDER_CELLS)
    def test_register_father_cell_refuses_a_placeholder(self, cell):
        """The register name-shape check must refuse every placeholder the
        family-sheet parser refuses -- one shared vocabulary, so the two
        parsers cannot drift apart again."""
        assert _father_cell_is_name(cell) is False

    @pytest.mark.parametrize("cell", REAL_NAME_CELLS)
    def test_a_real_name_is_still_name_shaped(self, cell):
        assert _father_cell_is_name(cell) is True

    @pytest.mark.parametrize("cell", PLACEHOLDER_CELLS)
    def test_the_two_parsers_agree_on_what_a_placeholder_is(self, cell):
        """The drift guard: whatever the family-sheet parser calls a
        placeholder, the register parser must refuse as a name."""
        assert _is_placeholder(cell) is True
        assert _father_cell_is_name(cell) is False


class TestRegFmPlaceholderFather:
    def test_rows_still_parse(self):
        """The document is not refused wholesale -- only the cell is."""
        rows = _parse_rows(PLACEHOLDER_FATHER_DOC)
        assert len(rows) == 5

    def test_placeholder_father_names_nobody(self):
        rows = _parse_rows(PLACEHOLDER_FATHER_DOC)
        placeholder_rows = [r for r in rows if r.father.strip() in ("?", "no entry")]
        assert len(placeholder_rows) == 3, "fixture must carry placeholder father cells"
        for row in placeholder_rows:
            assert row.father_name() is None
            # INV-03: the row itself is still readable -- only the cell is refused.
            assert row.given and row.surname

    def test_a_real_father_in_the_same_document_still_names_somebody(self):
        rows = _parse_rows(PLACEHOLDER_FATHER_DOC)
        real = [r for r in rows if r.father.strip() in ("Adam", "Ludwig")]
        assert len(real) == 2
        for row in real:
            assert row.father_name() == f"{row.father.strip()} {row.surname}"

    def test_no_person_is_emitted_for_the_placeholder_cell(self):
        """End to end: no fact anywhere in the result may name a placeholder."""
        result = register_candidates(
            PLACEHOLDER_FATHER_DOC, "Georg", "Quellenfeld", _URL,
        )
        emitted = _all_emitted_names(result)
        assert emitted, "the subject's own facts must still be emitted (INV-03)"
        for name in emitted:
            assert not _is_placeholder(name.split()[0]), (
                f"a placeholder cell was emitted as a person: {name!r}"
            )

    def test_the_subject_keeps_their_own_fact(self):
        """INV-03: refusing the parent cell never refuses the child."""
        result = register_candidates(
            PLACEHOLDER_FATHER_DOC, "Georg", "Quellenfeld", _URL,
        )
        assert any("Georg" in n for n in _all_emitted_names(result))


class TestRegPPlaceholderParents:
    def test_rows_still_parse(self):
        rows = _parse_reg_p_rows(PLACEHOLDER_REG_P_DOC)
        assert len(rows) == 5

    def test_placeholder_father_side_names_nobody(self):
        rows = _parse_reg_p_rows(PLACEHOLDER_REG_P_DOC)
        placeholder = [r for r in rows if r.father.strip() in ("?",)]
        assert placeholder, "fixture must carry a placeholder father side"
        for row in placeholder:
            assert row.father_name() is None

    def test_placeholder_mother_side_names_nobody(self):
        rows = _parse_reg_p_rows(PLACEHOLDER_REG_P_DOC)
        placeholder = [r for r in rows if r.mother.strip() in ("?",)]
        assert placeholder, "fixture must carry a placeholder mother side"
        for row in placeholder:
            assert row.mother_name() is None

    def test_a_real_parent_pair_still_names_both(self):
        """No over-refusal: a Parents cell naming both sides still emits both."""
        rows = _parse_reg_p_rows(PLACEHOLDER_REG_P_DOC)
        real = [
            r for r in rows
            if r.father.strip() and not _is_placeholder(r.father)
            and r.mother.strip() and not _is_placeholder(r.mother)
        ]
        assert len(real) == 2, "fixture must carry fully-named parent pairs"
        for row in real:
            assert row.father_name() is not None
            assert row.mother_name() is not None

    def test_no_person_is_emitted_for_a_placeholder_side(self):
        result = register_candidates(
            PLACEHOLDER_REG_P_DOC, "Christina", "Weber", _URL,
        )
        for name in _all_emitted_names(result):
            assert not _is_placeholder(name.split()[0]), (
                f"a placeholder cell was emitted as a person: {name!r}"
            )


class TestPlaceholderNamePart:
    """A placeholder in only the given or the surname part of a parent name
    names nobody either -- the family sheet's ``full_name`` refuses a row
    when either part is a placeholder, and the register follows it."""

    def _fm_row(self, **cells):
        return replace(_parse_rows(PLACEHOLDER_FATHER_DOC)[3], **cells)

    def _reg_p_row(self, **cells):
        return replace(_parse_reg_p_rows(PLACEHOLDER_REG_P_DOC)[3], **cells)

    @pytest.mark.parametrize("cell", ["Silberaue, ?", "?, Katharina", "Silberaue, no entry"])
    def test_reg_fm_mother_with_a_placeholder_part(self, cell):
        assert self._fm_row(mother=cell).mother_name() is None

    @pytest.mark.parametrize("cell", ["Ahornbeck, ?", "? Ahornbeck"])
    def test_reg_fm_father_with_a_placeholder_given_part(self, cell):
        assert self._fm_row(father=cell).father_name() is None

    @pytest.mark.parametrize("cell", ["Otto/? Sauer", "Vogt, Otto, Sauer, ?"])
    def test_reg_p_mother_with_a_placeholder_given_part(self, cell):
        _father, mother = _parse_reg_p_parents(cell)
        assert self._reg_p_row(mother=mother).mother_name() is None

    def test_real_parts_still_name_somebody(self):
        assert self._fm_row(mother="Silberaue, Katharina").mother_name() == "Katharina Silberaue"
        assert self._fm_row(father="Ahornbeck, Adam").father_name() == "Adam Ahornbeck"
        assert self._reg_p_row(mother="Eva Sauer").mother_name() == "Eva Sauer"


_RESULT_FACT_FIELDS = (
    "candidates", "child_terminal_subjects", "marriages",
    "parent_child_facts", "person_facts", "sibling_facts",
)


def _all_emitted_names(result) -> list[str]:
    """Every person name the parser emitted, across all fact kinds.

    Reads any string attribute called ``raw_name`` or ending in ``_name``,
    so a new name-bearing field on a fact is covered without updating this
    helper."""
    names: list[str] = []
    for attr in _RESULT_FACT_FIELDS:
        for fact in getattr(result, attr, None) or []:
            if isinstance(fact, str):
                names.append(fact.strip())
                continue
            for field in dir(fact):
                if field.startswith("_"):
                    continue
                if field != "raw_name" and not field.endswith("_name"):
                    continue
                value = getattr(fact, field, None)
                if isinstance(value, str) and value.strip():
                    names.append(value.strip())
    return names
