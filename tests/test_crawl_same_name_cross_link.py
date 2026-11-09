"""M037/S02's crawl-level cross-link regression battery: the register
sibling/spouse scoping reaches the ENGINE, not just the parser.

S01 fixed the two register derivations at the ``registers
.register_candidates`` boundary: with two same-named people in one
given-name variant group, the sibling derivation is scoped to the subject's
own parent pair (by its already-resolved birth data) and the spouse
derivation is withheld outright (a Father/Mother cell states no birth data,
so the couple cannot be attributed -- INV-02's withheld edge, never a wrong
one; INV-03 keeps the person). ``tests/test_register_same_name_derivation.py``
proves that at the extraction layer, calling ``register_candidates``
directly.

This suite proves the consequence end-to-end: a real two-same-named-people
crawl produces no cross-family sibling or spouse EDGES in the graph. It
drives the real engine seam ``crawl.process_search_hit`` queue-less -- the
``_replay`` pattern from ``tests/test_crawl_register_child.py``, the same
cross-product shape ``review_replay.replay_graph`` uses -- so extraction,
identity resolution, the sanity/structural gates and the graph mutations are
all the production code paths.

The subject's already-resolved birth data is merged onto the node BEFORE the
seam call: ``process_search_hit`` threads ``person.birth_year``/
``person.birth_place`` into ``extract_relatives`` (crawl.py), and the sibling
scoping reads that value at extract time -- before the register's own
"20 Oct 1892" row fact refines the attribute later in the same visit.

Assertions are on the SET of edge endpoint names, never on person-node
counts: identity resolution is asymmetric between the two directions (the
subject's own node carries the pre-set birth year, a same-named row mints its
own by suffix), so node counts say nothing about the cross-link.

The fixed-width REG-FM geometry (``_HEADER``/``_COLUMNS``/``_row``/``_doc``)
is reused verbatim from ``tests/test_register_same_name_derivation.py``,
which took it from ``tests/test_registers.py``'s ``_DOC``. Every name is drawn
from ``SYNTHETIC_POOL`` (scripts/scan_personal_data.py) and carries no real
personal data (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_same_name_cross_link")

_URL = "https://example.invalid/reg-same-name-cross-link.txt"

# Verbatim from tests/test_register_same_name_derivation.py (itself verbatim
# from tests/test_registers.py::_DOC). Column starts, in order:
# 0 (Last, First), 30 (Date), 37 (Year), 42 (Place), 56 (Father),
# 72 (Mother), 97 (Film/It + Pge).
_HEADER = (
    "Last, First                   Date   Year Place         "
    "Father          Mother                   Film/It   Pge"
)
_COLUMNS = ((0, 30), (30, 7), (37, 5), (42, 14), (56, 16), (72, 25), (97, 12))

_ANNA = ("Anna", "Weber")


def _row(name, day_month, year, place, father, mother, film_page="2766533/1 14"):
    """One REG-FM data row, left-aligned to the header's own column starts."""
    cells = (name, day_month, year, place, father, mother, film_page)
    out = ""
    for (start, width), cell in zip(_COLUMNS, cells):
        assert len(out) == start, (out, start)
        out += cell.ljust(width)
    return out.rstrip()


def _doc(*rows):
    """A parseable REG-FM birth register over the given data rows."""
    return (
        "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n\n"
        + _HEADER + "\n" + "\n".join(rows) + "\n"
    )


_FILLER = _row(
    "Achterberg, Jakob", "7 May", "1835", "Neu Arcis",
    "Jakob", "Ehrenfels, Justine", "2766532/1 8",
)

# Two "Anna Weber" rows -- one given-name variant group, two different
# Father/Mother couples -- plus each couple's own co-child. Each Anna then
# ALSO appears as a Mother cell in a different child row, so the spouse map
# holds one couple per same-named identity (Georg/Weber and Wilhelm/Weber).
_TWO_PEOPLE_DOC = _doc(
    _row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 14"),
    _row("Weber, Anna", "18 Jan", "1906", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 15"),
    _row("Weber, Pauline", "5 Apr", "1895", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 16"),
    _row("Weber, Emma", "9 Sep", "1909", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 17"),
    _row("Weber, Otto", "12 Mar", "1920", "Neu Arcis", "Georg", "Weber, Anna", "2766533/2 20"),
    _row("Weber, Ida", "3 Jun", "1922", "Neu Arcis", "Wilhelm", "Weber, Anna", "2766533/2 21"),
    _FILLER,
)

# One Anna row only: her identity is unambiguous, so neither derivation may
# over-withhold. Pauline shares her Johann + Mueller pair (a sibling) and she
# is the Mother cell of two rows whose father cell is the same Georg Weber
# (one deduped spouse) -- the same fixture as S01's single-person test.
_SINGLE_PERSON_DOC = _doc(
    _row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 14"),
    _row("Weber, Pauline", "5 Apr", "1895", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 16"),
    _row("Weber, Otto", "12 Mar", "1920", "Neu Arcis", "Georg", "Weber, Anna", "2766533/2 20"),
    _row("Weber, Ida", "3 Jun", "1922", "Neu Arcis", "Georg", "Weber, Anna", "2766533/2 21"),
    _FILLER,
)


def _replay(birth_year=None, text=_TWO_PEOPLE_DOC):
    """Rebuild the graph through the real engine seam
    (``crawl.process_search_hit``, queue-less) for one "Anna Weber" subject.

    ``birth_year`` is merged as the subject's ALREADY-RESOLVED birth data
    before the seam call -- exactly what a live crawl has on the node when
    a register hit is processed -- so ``process_search_hit`` threads it into
    ``extract_relatives``. Returns ``(graph, person)``."""
    graph = PersonGraph()
    variant_table = load_variant_table()
    given, surname = _ANNA
    person = graph.get_or_create_person(given, surname, variant_table, 0)
    if birth_year is not None:
        graph.merge_person_attrs(person.id, birth_year=birth_year)
    crawl.process_search_hit(
        graph, person, given, surname, text, _URL, 0,
        config=None, variant_table=variant_table, logger=_LOG, queue=None,
    )
    return graph, person


def _endpoint_name(person) -> tuple[str, str]:
    return (person.primary_given, person.primary_surname)


def _partner_names(graph, person, rel_type: str) -> set[tuple[str, str]]:
    """The set of ``(given, surname)`` names on the OTHER end of every edge
    of ``rel_type`` incident to ``person``.

    Sibling and spouse edges are stored once per pair with the subject as
    ``person_a`` (``graph.build_relationship``), but both directions are
    tolerated here so the assertion is about the LINK, not its storage
    order -- and so a spurious cross-family edge is caught either way."""
    by_id = {p.id: p for p in graph.people()}
    out: set[tuple[str, str]] = set()
    for rel in graph.relationships():
        if rel.type != rel_type:
            continue
        if rel.person_a == person.id:
            other = by_id.get(rel.person_b)
        elif rel.person_b == person.id:
            other = by_id.get(rel.person_a)
        else:
            continue
        if other is not None:
            out.add(_endpoint_name(other))
    return out


def _all_names(graph) -> set[tuple[str, str]]:
    return {_endpoint_name(p) for p in graph.people()}


# ---------------------------------------------------------------------------
# 1-2. The cross-family sibling edge is scoped away, in both directions.
# ---------------------------------------------------------------------------

def test_1892_subject_derives_only_its_own_co_child_as_sibling():
    # The 1892 Anna's row names Johann + Mueller, Maria, so her only full
    # sibling is the 1895 co-child Pauline -- never Emma, the co-child of the
    # 1906 Anna's different couple (the cross-family link this milestone
    # removes). Both Annas are in the graph; only the EDGE is absent.
    graph, person = _replay(birth_year="1892")

    assert _partner_names(graph, person, "sibling") == {("Pauline", "Weber")}
    assert ("Emma", "Weber") not in _partner_names(graph, person, "sibling")

    # Non-vacuity, two ways. The derivation is not empty (her own co-child is
    # linked, so the scoping NARROWED it rather than suppressing it), and the
    # other couple's rows really are in the document -- both Anna rows' parent
    # pairs mint nodes, so the fixture is not a one-family register.
    assert _partner_names(graph, person, "sibling")
    assert {
        ("Johann", "Weber"), ("Maria", "Mueller"),
        ("Peter", "Weber"), ("Eva", "Kessler"),
    } <= _all_names(graph)
    # The cross-link itself is proven potent by the symmetric 1906 test just
    # below (the SAME fixture links Emma to the 1906 subject) and at the
    # register layer in tests/test_register_same_name_derivation.py.


def test_1906_subject_derives_only_its_own_co_child_as_sibling():
    # The symmetric direction: the 1906 Anna derives only her own co-child.
    graph, person = _replay(birth_year="1906")

    assert _partner_names(graph, person, "sibling") == {("Emma", "Weber")}
    assert ("Pauline", "Weber") not in _partner_names(graph, person, "sibling")

    # Non-vacuity, mirroring the 1892 case: the derivation emitted her own
    # co-child, and both couples' parent pairs are present in the graph.
    assert _partner_names(graph, person, "sibling")
    assert {
        ("Johann", "Weber"), ("Maria", "Mueller"),
        ("Peter", "Weber"), ("Eva", "Kessler"),
    } <= _all_names(graph)


# ---------------------------------------------------------------------------
# 3. The cross-family spouse edge is withheld for two same-named identities.
# ---------------------------------------------------------------------------

def test_no_spouse_edge_is_derived_for_two_distinct_same_named_identities():
    # Each Anna is a Mother cell in one child row, so the spouse map holds two
    # couples under the one variant-conflated name (Georg/Weber and
    # Wilhelm/Weber). A Father/Mother cell states no birth data, so neither
    # couple can be attributed to the 1892 or the 1906 Anna: the derivation is
    # withheld rather than linking the subject to the other person's husband.
    # (The DEBUG withhold log added in S01 is exercised transitively here; this
    # is the crawl-level consequence it announces.)
    for birth_year in ("1892", "1906"):
        graph, person = _replay(birth_year=birth_year)
        assert _partner_names(graph, person, "spouse") == set(), (
            f"no cross-family spouse edge may be built for the {birth_year} Anna"
        )

        # Non-vacuity: BOTH couples really are in this document -- the child
        # derivation (outside the spouse guard's scope) still reads both child
        # rows from the same spouse map, so only the spouse edge was withheld.
        # INV-03: both children are kept as people and linked as children.
        child_names = _partner_names(graph, person, "parent-child")
        assert {("Otto", "Weber"), ("Ida", "Weber")} <= child_names, (
            "the child derivation still names both couples' children"
        )
        # Both Anna rows' parent pairs are nodes too, so the document really
        # is the two-couple register the spouse map is ambiguous over.
        assert {
            ("Johann", "Weber"), ("Maria", "Mueller"),
            ("Peter", "Weber"), ("Eva", "Kessler"),
        } <= _all_names(graph)


# ---------------------------------------------------------------------------
# 4. Ambiguity refusal: without birth data the one name covers two parent
#    pairs, so the derivation is withheld rather than unioned.
# ---------------------------------------------------------------------------

def test_no_subject_birth_data_withholds_the_ambiguous_sibling_pairs():
    # M042/S03 (A1): with no threaded subject birth data the register's two
    # same-named rows still name TWO different parent pairs, so neither pair
    # can be attributed to the subject. The pre-S03 derivation unioned them
    # (both couples' co-children as siblings); the fix withholds the pairs
    # rather than guessing (INV-02: a withheld edge, never a wrong one), so
    # the cross-family edge is impossible by construction.
    graph, person = _replay(birth_year=None)

    assert _partner_names(graph, person, "sibling") == set()

    # Non-vacuity: the document really does hold both families -- both
    # couples' parent pairs mint nodes -- so the empty sibling set is a
    # deliberate refusal over a two-family register, not an empty fixture.
    assert {
        ("Johann", "Weber"), ("Maria", "Mueller"),
        ("Peter", "Weber"), ("Eva", "Kessler"),
    } <= _all_names(graph)


# ---------------------------------------------------------------------------
# 5. No over-withholding: one same-named row keeps both derivations.
# ---------------------------------------------------------------------------

def test_single_person_register_keeps_the_sibling_and_spouse_derivation():
    graph, person = _replay(birth_year="1892", text=_SINGLE_PERSON_DOC)

    # One Anna row only: her identity is unambiguous, so the guard must not
    # over-withhold. Pauline shares her parent pair; Georg is her deduped
    # spouse across the two child rows.
    assert _partner_names(graph, person, "sibling") == {("Pauline", "Weber")}
    assert _partner_names(graph, person, "spouse") == {("Georg", "Weber")}
