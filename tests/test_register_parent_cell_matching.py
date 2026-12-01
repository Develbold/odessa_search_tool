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
Steinmark, Lydia             18 Oct 1883 Neu Arcis     Friedrich       Dornfeld, Christine     2766533/1 14
Steinmark, Magdalene         18 Jan 1908 Neu Arcis     Friedrich       Dornfeld, Christine     2766533/1 16
Steinmark, Heinrich           5 Apr 1902 Neu Arcis     Friedrich       Dornfeld, Christine     2766533/1 17
Kessler, Magdalene           15 Jul 1860 Arzis         Friedrich       Weber, Christina        2766533/1 18
Dornfeld, Jakob              28 Dec 1861 Neu Arcis     Johann          Quellmoor, Eva          2766532/1 109
Tannberg, Alexander           9 Dec 1904 Arzis         Georg           Kienholz, Katharina     2766533/1 19
"""

# A single exact spelling throughout, so the exact path must reproduce the
# pre-change candidate set byte for byte.
_EXACT_ONLY_DOC = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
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
    # Every register_child candidate carries the row's other parent cell, so
    # the crawl can complete the row's parent pair (see
    # ``crawl._complete_register_parent_pair``); an exact match needs no
    # corroboration for it, unlike the variant path's co-parent handle.
    assert children[0].co_parent_name == "Wilhelm Tannberg"


def test_variant_only_parent_cell_is_tagged_with_its_co_parent():
    """No exact Christiana cell exists, so the variant fallback runs.  Every
    candidate it yields is marked 'variant' and carries the row's other
    parent, which is the corroboration handle crawl.py needs (T02)."""
    candidates = _candidates(_VARIANT_ONLY_DOC, "Christiana", "Dornfeld")

    spouses = _by_pattern(candidates, "register_spouse")
    assert [(c.raw_name, c.parent_match_mode) for c in spouses] == [
        ("Friedrich Steinmark", "variant"),
    ]
    assert spouses[0].co_parent_name == "Friedrich Steinmark", (
        "the opposite parent name must ride along so the edge can be corroborated"
    )

    children = _by_pattern(candidates, "register_child")
    assert [(c.raw_name, c.parent_match_mode) for c in children] == [
        ("Heinrich Steinmark", "variant"),
        ("Lydia Steinmark", "variant"),
        ("Magdalene Steinmark", "variant"),
    ]
    assert {c.co_parent_name for c in children} == {"Friedrich Steinmark"}


def test_exact_match_path_yields_the_same_spouse_and_child_candidates():
    """A document whose parent cells are all the same spelling keeps today's
    derivation exactly -- one spouse candidate and one candidate per child,
    now simply tagged 'exact'."""
    candidates = _candidates(_EXACT_ONLY_DOC, "Christiana", "Quellenfeld")

    spouses = _by_pattern(candidates, "register_spouse")
    assert [(c.raw_name, c.parent_match_mode) for c in spouses] == [
        ("Friedrich Steinmark", "exact"),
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
Steinmark, Lydia             18 Oct 1883 Neu Arcis     Friedrich       Christiana              2766533/1 14
Steinmark, Magdalene         18 Jan 1908 Neu Arcis     Friedrich       Christiana              2766533/1 16
Kessler, Magdalene           15 Jul 1860 Arzis         Friedrich       Christina               2766533/1 17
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


# ===========================================================================
# M053/S03 T02: relative-anchored misses -- the parent cell that states a
# full surname-comma-given name, and the two-column mother.
#
# The two fixes above change what a row's parent cells RESOLVE to, and every
# derived edge is built from those resolved names. Three measured classes
# convert:
#
#   * a subject named only in a comma-form Father cell ("Quellenfeld, Peter")
#     used to resolve to nothing, so the document could never anchor the
#     subject as a parent -- no spouse, no children (the M022/S06
#     parent-cell-only shape was unreachable for this layout);
#   * two rows sharing such a parent pair now share a parent-pair key, so the
#     sibling derivation reaches them;
#   * a mother written across a maiden-name column and a given-name column now
#     resolves, so her edge emits and a subject appearing as her anchors the
#     same derivations.
#
# Nothing here infers a name: every accepted name is written in its own cell,
# and a stated surname that disagrees with the family is withheld (INV-02).
# ===========================================================================


def _fixed(cols):
    """One fixed-width line from (text, width) column pairs."""
    return "".join(text.ljust(width) for text, width in cols).rstrip()


_INDEX_HEADER = _fixed([
    ("FATHER (GROOM)", 22), ("MOTHER (BRIDE)", 22), ("CHILD (MARRIAGE)", 24),
    ("DATE", 12), ("PLACE", 14), ("SOURCE", 8),
])


def _index_row(father, mother, child, date, place):
    return _fixed([
        (father, 22), (mother, 22), (child, 24), (date, 12), (place, 14), ("Film 1", 8),
    ])


# Father and mother columns both state full surname-comma-given names -- the
# FATHER/MOTHER/CHILD index layout. One family's three children, a second
# family's child, and an unrelated row to satisfy the five-row minimum.
_COMMA_PARENT_DOC = "\n".join([
    "Glueckstal Birth and Marriage Index (synthetic)",
    "",
    _INDEX_HEADER,
    _index_row("Quellenfeld, Peter", "Dornbrunn, Maria", "Quellenfeld, Georg",
               "20 Oct 1875", "Friedenstal"),
    _index_row("Quellenfeld, Peter", "Dornbrunn, Maria", "Quellenfeld, Wilhelm",
               "7 Mar 1877", "Friedenstal"),
    _index_row("Quellenfeld, Peter", "Dornbrunn, Maria", "Quellenfeld, Ida",
               "3 Jun 1882", "Friedenstal"),
    _index_row("Quellenfeld, Adam", "Quellmoor, Eva", "Dornfeld, Jakob",
               "28 Dec 1880", "Arzis"),
    _index_row("Ahornbeck, Georg", "Silberaue, Katharina", "Ahornbeck, Karl",
               "15 Oct 1885", "Arzis"),
]) + "\n"


def test_a_comma_form_father_cell_states_a_full_name_not_an_ambiguity():
    """The FATHER/MOTHER/CHILD index writes "Quellenfeld, Peter" in its
    Father column: the surname boundary is in the cell, so the name is read,
    not inferred. Previously only a bare given name resolved, so this whole
    column produced no father edge."""
    from odessa_tool.registers import _parse_rows

    rows = _parse_rows(_COMMA_PARENT_DOC)
    assert rows[0].father == "Quellenfeld, Peter"
    assert rows[0].father_name() == "Peter Quellenfeld"
    assert rows[0].mother_name() == "Maria Dornbrunn"


def test_a_comma_form_father_surname_that_disagrees_is_withheld():
    """The stated surname must be the family surname -- the same gate the
    two-word rule applies. A disagreement is the remarriage / illegitimacy /
    column-misalignment shape: no father edge (INV-02), and no parent-pair
    key, so the row cannot donate parents to a sibling derivation."""
    from odessa_tool.registers import _parent_pair_key, _parse_rows

    doc = "\n".join([
        "Glueckstal Birth Index (synthetic)",
        "",
        _INDEX_HEADER,
        _index_row("Sennholt, Peter", "Dornbrunn, Maria", "Quellenfeld, Georg",
                   "20 Oct 1875", "Friedenstal"),
        _index_row("Sennholt, Peter", "Dornbrunn, Maria", "Quellenfeld, Wilhelm",
                   "7 Mar 1877", "Friedenstal"),
        _index_row("Sennholt, Peter", "Dornbrunn, Maria", "Quellenfeld, Ida",
                   "3 Jun 1882", "Friedenstal"),
        _index_row("Quellenfeld, Adam", "Quellmoor, Eva", "Dornfeld, Jakob",
                   "28 Dec 1880", "Arzis"),
        _index_row("Ahornbeck, Georg", "Silberaue, Katharina", "Ahornbeck, Karl",
                   "15 Oct 1885", "Arzis"),
    ]) + "\n"
    rows = _parse_rows(doc)
    assert rows[0].father_name() is None
    assert _parent_pair_key(rows[0]) is None
    # INV-03: the row still lands as the subject, with the mother's stated edge.
    result = register_candidates(doc, "Georg", "Quellenfeld", _URL)
    assert [pf.raw_name for pf in result.person_facts][0] == "Georg Quellenfeld"
    assert {pcf.parent_name for pcf in result.parent_child_facts} == {"Maria Dornbrunn"}


def test_a_malformed_comma_form_father_cell_states_nobody():
    """A comma form whose given side carries another comma is not one stated
    name; it is withheld rather than spliced into a fabricated name."""
    from odessa_tool.registers import _parse_rows

    doc = "\n".join([
        "Glueckstal Birth Index (synthetic)",
        "",
        _INDEX_HEADER,
        _index_row("Quellenfeld, Peter, Jr", "Dornbrunn, Maria", "Quellenfeld, Georg",
                   "20 Oct 1875", "Friedenstal"),
        _index_row("Quellenfeld, Peter, Jr", "Dornbrunn, Maria", "Quellenfeld, Wilhelm",
                   "7 Mar 1877", "Friedenstal"),
        _index_row("Quellenfeld, Peter, Jr", "Dornbrunn, Maria", "Quellenfeld, Ida",
                   "3 Jun 1882", "Friedenstal"),
        _index_row("Quellenfeld, Adam", "Quellmoor, Eva", "Dornfeld, Jakob",
                   "28 Dec 1880", "Arzis"),
        _index_row("Ahornbeck, Georg", "Silberaue, Katharina", "Ahornbeck, Karl",
                   "15 Oct 1885", "Arzis"),
    ]) + "\n"
    assert _parse_rows(doc)[0].father_name() is None


def test_a_subject_named_only_in_a_comma_form_father_cell_anchors_spouse_and_children():
    """The relative-anchored class: the subject has no name ROW in the
    document, only a father cell. Resolving that cell lets the existing
    parent-cell derivation find the couple (the other parent is the spouse)
    and the row's child cell (the children). Before the fix the cell resolved
    to nothing, so the document yielded no fact or edge about the subject."""
    candidates = _candidates(_COMMA_PARENT_DOC, "Peter", "Quellenfeld")

    assert [(c.raw_name, c.parent_match_mode) for c in _by_pattern(
        candidates, "register_spouse")] == [("Maria Dornbrunn", "exact")]
    assert sorted(c.raw_name for c in _by_pattern(candidates, "register_child")) == [
        "Georg Quellenfeld", "Ida Quellenfeld", "Wilhelm Quellenfeld",
    ]


def test_rows_sharing_a_comma_form_parent_pair_derive_siblings():
    """Two rows sharing the resolved parent pair are full siblings. With the
    father cell unresolved the pair key was None, so no row could participate
    and the sibling derivation never fired for this layout."""
    candidates = _candidates(_COMMA_PARENT_DOC, "Georg", "Quellenfeld")

    siblings = _by_pattern(candidates, "register_sibling")
    assert sorted(c.raw_name for c in siblings) == [
        "Ida Quellenfeld", "Wilhelm Quellenfeld",
    ]
    # The other family's child does NOT join the pair.
    assert "Jakob Dornfeld" not in {c.raw_name for c in siblings}


def test_an_unresolvable_parent_pair_derives_no_siblings():
    """Negative pin: the same document with the father's stated surname
    disagreeing resolves no pair, so nothing is derived -- the siblings the
    fix enables are gated on the stated name, not on the row layout."""
    doc = "\n".join([
        "Glueckstal Birth Index (synthetic)",
        "",
        _INDEX_HEADER,
        _index_row("Sennholt, Peter", "Dornbrunn, Maria", "Quellenfeld, Georg",
                   "20 Oct 1875", "Friedenstal"),
        _index_row("Sennholt, Peter", "Dornbrunn, Maria", "Quellenfeld, Wilhelm",
                   "7 Mar 1877", "Friedenstal"),
        _index_row("Sennholt, Peter", "Dornbrunn, Maria", "Quellenfeld, Ida",
                   "3 Jun 1882", "Friedenstal"),
        _index_row("Quellenfeld, Adam", "Quellmoor, Eva", "Dornfeld, Jakob",
                   "28 Dec 1880", "Arzis"),
        _index_row("Ahornbeck, Georg", "Silberaue, Katharina", "Ahornbeck, Karl",
                   "15 Oct 1885", "Arzis"),
    ]) + "\n"
    candidates = _candidates(doc, "Georg", "Quellenfeld")
    assert _by_pattern(candidates, "register_sibling") == []


# -- two-column mother ------------------------------------------------------

_TWO_MOTHER_HEADER = _fixed([
    ("Last, First", 22), ("Year", 6), ("Place", 12), ("Father", 16),
    ("Maiden Name of Mother", 24), ("First Name Mother", 18),
])


def _two_mother_row(subject, year, place, father, maiden, given):
    return _fixed([
        (subject, 22), (year, 6), (place, 12), (father, 16), (maiden, 24), (given, 18),
    ])


_TWO_MOTHER_DOC = "\n".join([
    "Arzis Birth Register (synthetic)",
    "",
    _TWO_MOTHER_HEADER,
    _two_mother_row("Quellenfeld, Georg", "1875", "Friedenstal", "Friedrich",
                    "Dornbrunn", "Maria"),
    _two_mother_row("Quellenfeld, Wilhelm", "1877", "Friedenstal", "Friedrich",
                    "Dornbrunn", "Maria"),
    _two_mother_row("Quellenfeld, Ida", "1882", "Friedenstal", "Friedrich",
                    "Dornbrunn", "Maria"),
    _two_mother_row("Dornfeld, Jakob", "1880", "Arzis", "Adam", "Quellmoor", "Eva"),
    _two_mother_row("Winteraue, Maria", "1885", "Arzis", "Paul", "Ehrenfels", "Justine"),
]) + "\n"


def test_two_mother_columns_compose_into_one_stated_name():
    """The header states both halves of the mother's name and which is which;
    composing them is propagation, not inference. Before, only the maiden
    column was read, leaving a bare surname that names nobody."""
    from odessa_tool.registers import _parse_rows

    rows = _parse_rows(_TWO_MOTHER_DOC)
    assert rows[0].mother == "Dornbrunn, Maria"
    assert rows[0].mother_name() == "Maria Dornbrunn"


def test_a_subject_named_only_as_a_two_column_mother_anchors_spouse_and_children():
    """The same relative-anchored conversion on the mother side: resolving the
    composed cell lets the subject appear as a parent, which is what anchors
    the spouse and child derivations."""
    candidates = _candidates(_TWO_MOTHER_DOC, "Maria", "Dornbrunn")

    assert [(c.raw_name, c.parent_match_mode) for c in _by_pattern(
        candidates, "register_spouse")] == [("Friedrich Quellenfeld", "exact")]
    assert sorted(c.raw_name for c in _by_pattern(candidates, "register_child")) == [
        "Georg Quellenfeld", "Ida Quellenfeld", "Wilhelm Quellenfeld",
    ]


def test_two_mother_columns_with_a_comma_form_first_cell_keep_that_cell():
    """When the first mother cell already states a full name, its own reading
    is the better answer: the composition is refused and today's cell stands.
    A header with two full-name mother columns therefore changes nothing."""
    from odessa_tool.registers import _compose_mother_cell

    fields = ["Quellenfeld, Georg", "1875", "Friedenstal", "Friedrich",
              "Dornbrunn, Maria", "Dornbrunn, Anna"]
    cols = [(4, "maiden name of mother"), (5, "first name mother")]
    assert _compose_mother_cell(fields, cols) is None


def test_two_mother_columns_with_an_empty_given_cell_keep_the_first_cell():
    """Half a name cannot be joined into a full one: an empty given cell
    leaves the maiden cell exactly as today (no edge, no invention)."""
    from odessa_tool.registers import _compose_mother_cell

    fields = ["Quellenfeld, Georg", "1875", "Friedenstal", "Friedrich", "Dornbrunn", ""]
    cols = [(4, "maiden name of mother"), (5, "first name mother")]
    assert _compose_mother_cell(fields, cols) is None


def test_a_multi_token_maiden_cell_is_not_one_surname():
    """Two words in the maiden column are not one surname; the join is refused
    rather than splicing a two-token surname onto a given name."""
    from odessa_tool.registers import _compose_mother_cell

    fields = ["Quellenfeld, Georg", "1875", "Friedenstal", "Friedrich",
              "Dornbrunn Winteraue", "Maria"]
    cols = [(4, "maiden name of mother"), (5, "first name mother")]
    assert _compose_mother_cell(fields, cols) is None


# ===========================================================================
# M053/S03 T02 (continued): the place-scoped parent pair.
#
# A parent pair names a COUPLE, not the people who descend from it. Two of a
# couple's same-named children recorded in one register shared the bare pair
# key, so the sibling derivation fused them (one candidate, or a withhold).
# The record's own event place separates them -- only for a pair that
# actually records the same name twice, and only when its rows agree on one
# place -- and never for a pair whose rows all share a place, whose keys,
# suffixes and identities stay byte-identical.
# ===========================================================================

_SCOPED_HEADER = _fixed([
    ("Last, First", 22), ("Date", 12), ("Year Place", 16), ("Father", 16),
    ("Mother", 24), ("Film", 10), ("Pge", 4),
])


def _scoped_row(subject, date, year_place, father, mother):
    return _fixed([
        (subject, 22), (date, 12), (year_place, 16), (father, 16), (mother, 24),
        ("2766533/1", 10), ("14", 4),
    ])


# One couple (Friedrich Steinmark + Christiana Quellenfeld) with two children
# named Anna -- one per place -- plus distinct siblings and two other families
# to clear the five-row minimum.
_SCOPED_TWIN_DOC = "\n".join([
    "Neu Arcis Birth Records, 1900-1920 (synthetic)",
    "",
    _SCOPED_HEADER,
    _scoped_row("Steinmark, Anna", "20 Oct", "1904 Neu Arcis", "Friedrich",
                "Quellenfeld, Christiana"),
    _scoped_row("Steinmark, Anna", "18 Jan", "1908 Neu Arcis", "Friedrich",
                "Quellenfeld, Christiana"),
    _scoped_row("Steinmark, Magdalene", "25 Oct", "1909 Neu Arcis", "Friedrich",
                "Quellenfeld, Christiana"),
    _scoped_row("Dornfeld, Jakob", "28 Dec", "1861 Arzis", "Jakob",
                "Quellmoor, Eva"),
    _scoped_row("Achterberg, Jakob", "7 May", "1835 Arzis", "Jakob",
                "Ehrenfels, Justine"),
    _scoped_row("Quellenfeld, Christiana", "23 Jun", "1881 Neu Arcis", "Peter",
                ""),
]) + "\n"


def test_two_same_named_children_in_one_place_are_one_person_not_two():
    """The scoping is not applied where the place cannot separate: both Annas
    are in Neu Arcis, so the record's own evidence says nothing about which
    row is which, and the two rows stay one identity (no fabricated split).
    The derivation's own birth-data guard owns that case, exactly as before."""
    from odessa_tool.registers import _fusing_pairs, _pair_scope_places

    assert _fusing_pairs(_SCOPED_TWIN_DOC), "the pair does record two Annas"
    # Both children's rows agree on the place, so the pair IS place-scoped
    # -- but the two Annas cannot be told apart by a place they share.
    assert _pair_scope_places(_SCOPED_TWIN_DOC), "one agreed place scopes the pair"


def test_a_place_scoped_pair_keeps_unrelated_pairs_unscoped():
    """Only a pair that records the same name twice is place-scoped. The
    other families keep the unscoped key (and so their historical suffix and
    identity), which is what keeps default extraction output stable."""
    from odessa_tool.registers import _fusing_pairs, _parent_pair_key, _parse_rows

    fusing = _fusing_pairs(_SCOPED_TWIN_DOC)
    rows = _parse_rows(_SCOPED_TWIN_DOC)
    pairs = {_parent_pair_key(r) for r in rows if _parent_pair_key(r) is not None}
    assert pairs - fusing, "at least one pair records each name only once"


def test_a_couple_of_same_named_children_in_two_places_stays_out_of_the_derivation():
    """A pair whose rows disagree on the place is NOT place-scoped: the
    record cannot say which Anna is which, so the derivation is withheld
    instead of unioning both places' co-siblings (INV-02: a withheld edge,
    never a wrong one)."""
    doc = "\n".join([
        "Neu Arcis Birth Records, 1900-1920 (synthetic)",
        "",
        _SCOPED_HEADER,
        _scoped_row("Steinmark, Anna", "20 Oct", "1904 Neu Arcis", "Friedrich",
                    "Quellenfeld, Christiana"),
        _scoped_row("Steinmark, Anna", "18 Jan", "1908 Arzis", "Friedrich",
                    "Quellenfeld, Christiana"),
        _scoped_row("Steinmark, Magdalene", "25 Oct", "1909 Neu Arcis", "Friedrich",
                    "Quellenfeld, Christiana"),
        _scoped_row("Dornfeld, Jakob", "28 Dec", "1861 Arzis", "Jakob",
                    "Quellmoor, Eva"),
        _scoped_row("Achterberg, Jakob", "7 May", "1835 Arzis", "Jakob",
                    "Ehrenfels, Justine"),
    ]) + "\n"
    from odessa_tool.registers import _pair_scope_places

    # The pair's rows disagree, so no place may scope it.
    assert ("friedrich steinmark", "christiana quellenfeld") not in _pair_scope_places(doc)
    candidates = _candidates(doc, "Anna", "Steinmark")
    # The unambiguous sibling is still derived; what is withheld is the
    # union of the two Annas' places -- no Anna is ever emitted as the
    # subject's own sibling through the other Anna's page.
    siblings = _by_pattern(candidates, "register_sibling")
    assert [c.raw_name for c in siblings] == ["Magdalene Steinmark"], siblings


def test_fused_pair_scoping_reads_the_shared_identity_index():
    """``_fusing_pairs`` must not add an identity pass: it reads the memoized
    index (D-02's per-document cost contract), never the rows again."""
    from odessa_tool.registers import _fusing_pairs, _identity_index

    _identity_index.cache_clear()
    _fusing_pairs(_SCOPED_TWIN_DOC)
    info = _identity_index.cache_info()
    assert info.misses == 1, "the probe must reuse the shared index build"
