"""Exact-first register parent-cell matching (M050/S04 T01).

A register's Father/Mother cells state no birth data, so the only thing that
can tell one spelling from another is the name itself.  The relationship index
used to key its spouse map on the variant-folded identity (``_identity``),
which meant a row whose mother is written ``Christine`` was indexed as
``Christiana``'s couple and the crawl linked the wrong woman's marriage.

These tests pin the new two-lookup shape:

* the EXACT lookup (``normalize_name`` of the resolved full parent name, no
  variant folding) is consulted first and, when it hits, the variant map is
  never consulted -- so a ``Christine`` cell cannot ride along with an
  ``Christiana`` subject who has her own exact cell;
* the VARIANT lookup (``_identity``) is only the fallback, and every candidate
  it yields is tagged ``parent_match_mode="variant"`` with the row's other
  parent in ``co_parent_name`` so crawl.py can require corroboration before
  admitting the edge (T02).

All names come from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

from odessa_tool.registers import register_candidates

from .conftest import load_fixture

_URL = "https://example.invalid/arc188ba.txt"

# The committed fixture preserves both spellings as written: rows 1 and 3
# name "Dornfeld, Christine", row 2 names "Dornfeld, Christiana" under a
# different family (Tannberg, not Steinmark).
_MIXED_DOC = load_fixture("relationship_identity/parent_cell_variant.txt")

# Only the Christine spelling appears as a mother cell, so an exact lookup
# for Christiana Dornfeld misses and the variant fallback is the only path.
_VARIANT_ONLY_DOC = """Neu Arcis Birth Records, 1880-1910 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia             18 Oct 1883 Neu Arcis     Sterbweiderich       Dornfeld, Christine     2766533/1 14
Steinmark, Magdalene         18 Jan 1908 Neu Arcis     Sterbweiderich       Dornfeld, Christine     2766533/1 16
Steinmark, Heinrich           5 Apr 1902 Neu Arcis     Sterbweiderich       Dornfeld, Christine     2766533/1 17
Kessler, Magdalene           15 Jul 1860 Arzis         Sterbweiderich       Weber, Christina        2766533/1 18
Dornfeld, Jakob              28 Dec 1861 Neu Arcis     Johann          Quellmoor, Eva          2766532/1 109
Tannberg, Alexander           9 Dec 1904 Arzis         Georg           Kienholz, Katharina     2766533/1 19
"""

# A single exact spelling throughout, so the exact path must reproduce the
# pre-change candidate set byte for byte.
_EXACT_ONLY_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann          Quellmoor, Eva           2766532/1 109
"""


def _candidates(doc, given, surname, **kwargs):
    return register_candidates(doc, given, surname, _URL, **kwargs).candidates


def _by_pattern(candidates, pattern):
    return [c for c in candidates if c.pattern_name == pattern]


def test_exact_match_wins_and_the_variant_cells_are_not_merged():
    """Christiana Dornfeld has her own exact mother cell (the Tannberg row),
    so the Christine Dornfeld rows belong to a different spelling and must
    not donate their couple -- the exact key does not match for them."""
    candidates = _candidates(_MIXED_DOC, "Christiana", "Dornfeld")

    spouses = _by_pattern(candidates, "register_spouse")
    assert [(c.raw_name, c.parent_match_mode) for c in spouses] == [
        ("Wilhelm Tannberg", "exact"),
    ], "the Christine cells must not produce a parent-cell candidate"
    # The exact match carries no corroboration payload -- it needs none.
    assert spouses[0].co_parent_name is None

    children = _by_pattern(candidates, "register_child")
    assert [(c.raw_name, c.parent_match_mode) for c in children] == [
        ("Otto Tannberg", "exact"),
    ]
    assert children[0].co_parent_name is None


def test_variant_only_parent_cell_is_tagged_with_its_co_parent():
    """No exact Christiana cell exists, so the variant fallback runs.  Every
    candidate it yields is marked 'variant' and carries the row's other
    parent, which is the corroboration handle crawl.py needs (T02)."""
    candidates = _candidates(_VARIANT_ONLY_DOC, "Christiana", "Dornfeld")

    spouses = _by_pattern(candidates, "register_spouse")
    assert [(c.raw_name, c.parent_match_mode) for c in spouses] == [
        ("Sterbweiderich Steinmark", "variant"),
    ]
    assert spouses[0].co_parent_name == "Sterbweiderich Steinmark", (
        "the opposite parent name must ride along so the edge can be corroborated"
    )

    children = _by_pattern(candidates, "register_child")
    assert [(c.raw_name, c.parent_match_mode) for c in children] == [
        ("Heinrich Steinmark", "variant"),
        ("Lydia Steinmark", "variant"),
        ("Magdalene Steinmark", "variant"),
    ]
    assert {c.co_parent_name for c in children} == {"Sterbweiderich Steinmark"}


def test_exact_match_path_yields_the_same_spouse_and_child_candidates():
    """A document whose parent cells are all the same spelling keeps today's
    derivation exactly -- one spouse candidate and one candidate per child,
    now simply tagged 'exact'."""
    candidates = _candidates(_EXACT_ONLY_DOC, "Christiana", "Quellenfeld")

    spouses = _by_pattern(candidates, "register_spouse")
    assert [(c.raw_name, c.parent_match_mode) for c in spouses] == [
        ("Sterbweiderich Steinmark", "exact"),
    ]
    assert spouses[0].register_child_birth_year in {
        "20 Oct 1904", "18 Jan 1908", "25 Oct 1909",
    }

    children = _by_pattern(candidates, "register_child")
    assert [c.raw_name for c in children] == [
        "Lydia Steinmark", "Magdalene Steinmark", "Pauline Steinmark",
    ]
    assert {c.parent_match_mode for c in children} == {"exact"}


def test_relationship_index_keeps_exact_and_variant_lookups_separate():
    """The index itself carries two maps: the exact normalized name only
    reaches the same spelling, while the variant map reaches the
    variant-folded identity.  That separation is what makes exact-first
    possible without losing the corroborated fallback."""
    from odessa_tool.normalization import normalize_name, person_identity_key
    from odessa_tool.normalization import load_variant_table
    from odessa_tool.registers import _relationship_index

    _siblings, exact, variant = _relationship_index(_VARIANT_ONLY_DOC)
    assert "christiana dornfeld" not in exact, "the exact key must not fold"
    assert "christine dornfeld" in exact
    assert person_identity_key(
        "Christiana", "Dornfeld", load_variant_table()
    ) in variant, "the variant key still reaches the Christine cells"
    assert normalize_name("Christine") != normalize_name("Christiana")


def test_non_parent_cell_candidates_carry_no_match_mode():
    """Only register parent-cell couples are tagged; the default stays None
    so no other emission path is silently treated as uncorroborated."""
    candidates = _candidates(_EXACT_ONLY_DOC, "Christiana", "Quellenfeld")
    assert all(
        c.parent_match_mode is None
        for c in candidates
        if c.pattern_name not in {"register_spouse", "register_child"}
    )


def test_absent_subject_derives_no_parent_cell_candidates():
    """Negative pin: a subject the document never names derives no couple,
    so no candidate is tagged and nothing is fabricated from a near name."""
    candidates = _candidates(_EXACT_ONLY_DOC, "Gustav", "Rehberg")
    assert [c for c in candidates if c.parent_match_mode is not None] == []
    assert _by_pattern(candidates, "register_spouse") == []
    assert _by_pattern(candidates, "register_child") == []


# A mother cell that is not in surname-then-given order names nobody
# (INV-02): no couple can be formed, so neither lookup may key anything.
_MALFORMED_PARENT_CELL_DOC = """Neu Arcis Birth Records, 1880-1910 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia             18 Oct 1883 Neu Arcis     Sterbweiderich       Christiana              2766533/1 14
Steinmark, Magdalene         18 Jan 1908 Neu Arcis     Sterbweiderich       Christiana              2766533/1 16
Kessler, Magdalene           15 Jul 1860 Arzis         Sterbweiderich       Christina               2766533/1 17
Dornfeld, Jakob              28 Dec 1861 Neu Arcis     Johann          Eva                     2766532/1 109
Tannberg, Alexander           9 Dec 1904 Arzis         Georg           Katharina               2766533/1 18
Moorfeld, Otto                2 Mar 1880 Neu Arcis     Wilhelm         Barbara                 2766533/1 19
"""


def test_malformed_parent_cell_cannot_form_a_couple():
    """A bare given name in the Mother column is not a person: no exact or
    variant couple is keyed from it, and nothing is emitted (INV-02)."""
    from odessa_tool.registers import _relationship_index

    _siblings, exact, variant = _relationship_index(_MALFORMED_PARENT_CELL_DOC)
    assert exact == {} and variant == {}
    candidates = _candidates(_MALFORMED_PARENT_CELL_DOC, "Christiana", "Dornfeld")
    assert _by_pattern(candidates, "register_spouse") == []
    assert _by_pattern(candidates, "register_child") == []


# Father and Mother columns that resolve to the same person do not state a
# couple; the malformed pair is withheld instead of manufacturing a spouse.
_SELF_PAIR_DOC = """Neu Arcis Birth Records, 1880-1910 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Dornfeld, Lydia              18 Oct 1883 Neu Arcis     Christiana      Dornfeld, Christiana    2766533/1 14
Dornfeld, Magdalene          18 Jan 1908 Neu Arcis     Christiana      Dornfeld, Christiana    2766533/1 16
Dornfeld, Heinrich            5 Apr 1902 Neu Arcis     Christiana      Dornfeld, Christiana    2766533/1 17
Dornfeld, Jakob              28 Dec 1861 Neu Arcis     Johann          Quellmoor, Eva          2766532/1 109
Dornfeld, Otto                2 Mar 1880 Neu Arcis     Wilhelm         Kienholz, Barbara       2766533/1 18
"""


def test_a_self_pair_parent_cell_manufactures_no_spouse():
    """The same person on both sides of the row is not a couple -- neither
    lookup may key a spouse candidate from it."""
    from odessa_tool.normalization import load_variant_table, person_identity_key
    from odessa_tool.registers import _relationship_index

    _siblings, exact, variant = _relationship_index(_SELF_PAIR_DOC)
    assert "christiana dornfeld" not in exact
    assert person_identity_key(
        "Christiana", "Dornfeld", load_variant_table()
    ) not in variant
    candidates = _candidates(_SELF_PAIR_DOC, "Christiana", "Dornfeld")
    assert _by_pattern(candidates, "register_spouse") == []
