"""Name-free regression fixtures for the 18 operator review verdicts (M042/S02).

Each operator verdict names a real family.  The verdict sidecar is
gitignored personal data, so nothing from it -- names, stable_keys,
comments, URLs -- may enter this file (INV-05).  Instead every verdict is
translated into a synthetic-pool reproduction keyed by a neutral mechanism
id (A1, A2, B1, C1, D1, D2, E1) plus one expected-behaviour pin (X0).

The fixtures drive the REAL engine seam, ``crawl.process_search_hit``
queue-less (the ``_replay`` pattern from ``tests/test_crawl_register_child.py``
and ``tests/test_crawl_same_name_cross_link.py``): extraction -> identity
resolution -> the sanity/structural gates -> graph mutations are all
production code.  Only the transport is absent (there is none).  Every name
is drawn from ``SYNTHETIC_POOL`` (scripts/scan_personal_data.py).

Mechanisms whose fix lands in a later M042 slice are pinned with
``pytest.mark.xfail(strict=True)`` so the current defect is red now and the
marker must be removed by the slice that fixes it:

- B1    -> S05 (same-name spouse/marriage attribution), fixed below

D1 and D2 were fixed by S04 (parent-pair-aware identity resolution) and are
asserted as plain PASS tests below: the fact's own parent pair picks the
right same-named father instead of rejecting him for the wrong node's death
date, and a sibling whose bare name collapsed onto a same-named parent is
re-resolved to the distinct child instead of being swallowed.

A1 and A2 were fixed by S03 (cross-family sibling derivation and
subject-routing scoping) and are asserted as plain PASS tests below: a
two-family register with no subject birth data withholds the ambiguous
sibling pairs (logging the refusal), and a conflict-routed identity receives
only its own parent pair's candidates. C1, E1 and X0 already hold on this
source and are asserted as plain PASS tests, so a future change cannot
silently regress them; B1 is fixed by S05 and is now asserted as a plain
PASS test (the later-marriage edge is withheld, the other parent's stays).
A strict xfail is only used where the pre-fix shape really is still present;
marking a passing mechanism xfail would turn the suite red (XPASS).

Every assertion is an edge/fact SHAPE (a set of endpoints or a fact value),
never a person-node count: identity resolution is asymmetric between
directions, so a count says nothing about a cross-link (the precedent set by
tests/test_crawl_same_name_cross_link.py). Each xfail test also asserts the
fixture's pre-fix shape first (both families/parent pairs/identities exist),
so the marker cannot go stale vacuously.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.extraction import extract_relatives
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Person, Relationship
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_review_verdict_regressions")
_VARIANTS = load_variant_table()


def _evidence() -> Evidence:
    return Evidence(
        document_url="https://example.invalid/verdict-regression-helper.txt",
        search_name="Otto Mueller",
        category="",
        snippet_text="helper",
        pattern_name="helper",
    )


# ---------------------------------------------------------------------------
# Engine seam helper
# ---------------------------------------------------------------------------

def _replay(
    graph: PersonGraph,
    given: str,
    surname: str,
    text: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    url: str = "https://example.invalid/verdict-regression.txt",
) -> Person:
    """Replay one (subject, document) pair through ``process_search_hit``.

    A resolved birth/death value is merged onto the subject node BEFORE the
    seam call, exactly as a live crawl has it on the node when a document
    arrives.  ``process_search_hit`` reads it for subject-relative scoping
    and identity routing.  Returns the subject Person.
    """
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    attrs = {}
    if birth_year is not None:
        attrs["birth_year"] = birth_year
    if birth_place is not None:
        attrs["birth_place"] = birth_place
    if death_year is not None:
        attrs["death_year"] = death_year
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    crawl.process_search_hit(
        graph, person, given, surname, text, url, 0,
        config=None, variant_table=_VARIANTS, logger=_LOG, queue=None,
    )
    return person


# ---------------------------------------------------------------------------
# Shape helpers -- endpoints/values, never counts
# ---------------------------------------------------------------------------

def _partners(graph: PersonGraph, person: Person, rel_type: str) -> list[Person]:
    """Every Person on the OTHER end of a ``rel_type`` edge incident to
    ``person`` (both storage directions tolerated)."""
    by_id = {p.id: p for p in graph.people()}
    out: list[Person] = []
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
            out.append(other)
    return out


def _parent_ids(graph: PersonGraph, child: Person) -> set[str]:
    """The set of person ids recorded as parent of ``child`` (directed
    parent -> child, the way ``graph.build_relationship`` stores it)."""
    return {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == child.id
    }


def _named(graph: PersonGraph, given: str, surname: str) -> list[Person]:
    return [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]


def _by_birth_year(graph: PersonGraph, given: str, surname: str, year: str | None) -> Person | None:
    """The same-named person carrying exactly this stated birth year.

    Lookup by a stated fact value, not by node count: the same name may
    legitimately cover more than one identity, so identities are always
    selected by the data they state."""
    for p in _named(graph, given, surname):
        if p.birth_year == year:
            return p
    return None


def _require(graph: PersonGraph, given: str, surname: str) -> Person:
    """The (first) person with this name -- a precondition that the fixture
    minted the person, never a node-count assertion."""
    people = _named(graph, given, surname)
    assert people, f"expected at least one {given} {surname}"
    return people[0]


# ---------------------------------------------------------------------------
# Fixed-width REG-FM geometry (verbatim from
# tests/test_crawl_same_name_cross_link.py, itself from tests/test_registers.py
# via tests/test_register_same_name_derivation.py).  Columns, in order:
# 0 (Last, First), 30 (Date), 37 (Year), 42 (Place), 56 (Father),
# 72 (Mother), 97 (Film/It + Pge).
# ---------------------------------------------------------------------------

_REG_HEADER = (
    "Last, First                   Date   Year Place         "
    "Father          Mother                   Film/It   Pge"
)
_REG_COLUMNS = ((0, 30), (30, 7), (37, 5), (42, 14), (56, 16), (72, 25), (97, 12))
_REG_FILLER = (
    "Achterberg, Jakob", "7 May", "1835", "Neu Arcis",
    "Jakob", "Ehrenfels, Justine", "2766532/1 8",
)


def _reg_row(name, day_month, year, place, father, mother, film_page="2766533/1 14"):
    """One REG-FM data row, left-aligned to the header's own column starts."""
    cells = (name, day_month, year, place, father, mother, film_page)
    out = ""
    for (start, width), cell in zip(_REG_COLUMNS, cells):
        assert len(out) == start, (out, start)
        out += cell.ljust(width)
    return out.rstrip()


def _reg_doc(*rows):
    """A parseable REG-FM birth register over the given data rows."""
    return (
        "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n\n"
        + _REG_HEADER + "\n" + "\n".join(rows) + "\n"
    )


# ===========================================================================
# A1 -- cross-family sibling via variant conflation
# ===========================================================================
# One register, two "Anna Weber" families in one variant-merged given-name
# group, one Anna row per family and one co-child per family.  The subject
# node carries NO already-resolved birth data (the pre-fix residual in
# docs/open_tasks.md section 40), so the sibling derivation unions both
# parent pairs and links the subject to the OTHER family's co-child.
_A1_TWO_FAMILY = _reg_doc(
    _reg_row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 14"),
    _reg_row("Weber, Anna", "18 Jan", "1906", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 15"),
    _reg_row("Weber, Pauline", "5 Apr", "1895", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 16"),
    _reg_row("Weber, Emma", "9 Sep", "1909", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 17"),
    _reg_row(*_REG_FILLER),
)

# One Anna only: the derivation is unambiguous, so it must not over-withhold.
# The extra fillers satisfy the register parser's five-row minimum without
# sharing Anna's parent pair (so they never enter her sibling set).
_A1_SINGLE_FAMILY = _reg_doc(
    _reg_row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 14"),
    _reg_row("Weber, Pauline", "5 Apr", "1895", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 16"),
    _reg_row(*_REG_FILLER),
    _reg_row("Achterberg, Jakob", "7 May", "1840", "Neu Arcis", "Jakob", "Ehrenfels, Justine", "2766532/1 9"),
    _reg_row("Achterberg, Jakob", "7 May", "1845", "Neu Arcis", "Jakob", "Ehrenfels, Justine", "2766532/1 10"),
)

# The SAME two-family register with the family-2 Anna row FIRST, so a crawl
# about the 1906 Anna matches the document's leading subject row and does not
# conflict-route (the directional family-2 half of the A1 fixture).
_A1_TWO_FAMILY_F2_FIRST = _reg_doc(
    _reg_row("Weber, Anna", "18 Jan", "1906", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 15"),
    _reg_row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 14"),
    _reg_row("Weber, Pauline", "5 Apr", "1895", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 16"),
    _reg_row("Weber, Emma", "9 Sep", "1909", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 17"),
    _reg_row(*_REG_FILLER),
)


def _a1_subject(graph: PersonGraph) -> Person:
    """The subject is the 1892 Anna row (family 1); no birth data is merged,
    because the verdict case is the crawl reaching the register before that
    data is resolved."""
    return _replay(graph, "Anna", "Weber", _A1_TWO_FAMILY)


def _sibling_names(graph: PersonGraph, person: Person) -> set[tuple[str, str]]:
    """The endpoint NAME set of ``person``'s sibling edges (never a count)."""
    return {(p.primary_given, p.primary_surname) for p in _partners(graph, person, "sibling")}


def test_a1_two_family_register_does_not_link_the_other_familys_co_child(caplog):
    graph = PersonGraph()
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        subject = _a1_subject(graph)

    # M042/S03 (A1): with no resolved subject birth data the one name covers
    # TWO parent pairs, so neither can be attributed. The pre-S03 derivation
    # unioned them and linked the subject to the OTHER family's co-child; the
    # fix withholds the pairs (INV-02) and logs the refusal, so the
    # cross-family edge is impossible by construction.
    assert _sibling_names(graph, subject) == set()
    withheld = [
        record for record in caplog.records
        if "ambiguous-same-name-sibling" in record.getMessage()
    ]
    assert withheld, "the withheld sibling derivation must be logged"

    # Non-vacuity: BOTH families' parent pairs are in the document and mint
    # nodes, so this really is a two-family register, not an empty fixture.
    names = {(p.primary_given, p.primary_surname) for p in graph.people()}
    assert {("Johann", "Weber"), ("Maria", "Mueller")} <= names
    assert {("Peter", "Weber"), ("Eva", "Kessler")} <= names


def test_a1_birth_data_scopes_each_family_to_its_own_co_child():
    """Directional non-vacuity for A1: with the subject's own resolved birth
    data, each family in the SAME two-family document receives only its own
    co-child -- and both co-children are thus real, derivable candidates."""
    graph1 = PersonGraph()
    subject1 = _replay(
        graph1, "Anna", "Weber", _A1_TWO_FAMILY,
        birth_year="20 Oct 1892", birth_place="Neu Arcis",
    )
    assert _sibling_names(graph1, subject1) == {("Pauline", "Weber")}

    graph2 = PersonGraph()
    subject2 = _replay(
        graph2, "Anna", "Weber", _A1_TWO_FAMILY_F2_FIRST,
        birth_year="18 Jan 1906", birth_place="Neu Arcis",
    )
    assert _sibling_names(graph2, subject2) == {("Emma", "Weber")}


def test_a1_control_single_family_register_keeps_the_co_child_sibling():
    """Non-vacuity control: a single-family register still derives its own
    co-child, so the A1 fix is a narrowing, never a global suppression."""
    graph = PersonGraph()
    subject = _replay(graph, "Anna", "Weber", _A1_SINGLE_FAMILY)

    assert _require(graph, "Pauline", "Weber") in _partners(graph, subject, "sibling")


# ===========================================================================
# A2 -- conflict-routing re-target
# ===========================================================================
# The searched person already has 1892 family-1 data.  The register's FIRST
# subject row is a same-named Anna whose stated 1830 data positively
# conflicts (far beyond the 18-year tolerance), so the emission gate routes
# the document's relatives to the split-off identity.  The sibling
# derivation, however, ran with the SEARCHED person's 1892 data, so it
# emitted family 1's co-child -- which the gate then attached to the routed
# identity.  Post-fix the routed identity must receive only its own parent
# pair's candidates.
_A2_REGISTER = _reg_doc(
    _reg_row("Weber, Anna", "18 Jan", "1830", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 15"),
    _reg_row("Weber, Anna", "20 Oct", "1892", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 14"),
    _reg_row("Weber, Pauline", "5 Apr", "1895", "Neu Arcis", "Johann", "Mueller, Maria", "2766533/1 16"),
    _reg_row("Weber, Emma", "9 Sep", "1909", "Neu Arcis", "Peter", "Kessler, Eva", "2766533/1 17"),
    _reg_row(*_REG_FILLER),
)


def test_a2_conflict_routed_identity_gets_only_its_own_family_candidate():
    graph = PersonGraph()
    _replay(
        graph, "Anna", "Weber", _A2_REGISTER,
        birth_year="20 Oct 1892", birth_place="Neu Arcis",
    )

    # Non-vacuity / pre-fix shape: the split-off routed identity exists (the
    # conflicting 1830 row) alongside the searched 1892 identity, and both
    # families' parent pairs minted nodes.
    routed = _by_birth_year(graph, "Anna", "Weber", "18 Jan 1830")
    assert routed is not None, "the conflict gate must have minted the routed identity"
    assert _by_birth_year(graph, "Anna", "Weber", "20 Oct 1892") is not None
    names = {(p.primary_given, p.primary_surname) for p in graph.people()}
    assert {("Johann", "Weber"), ("Maria", "Mueller")} <= names
    assert {("Peter", "Weber"), ("Eva", "Kessler")} <= names

    # M042/S03 (A2): extraction ran with the SEARCHED person's 1892 data, so
    # the register sibling derivation selected family 1's parent pair
    # (Johann + Mueller) and the gate attached that candidate to the routed
    # 1830 identity. Re-scoping the pass with the routed identity's own data
    # selects family 2's pair (Peter + Kessler), so the routed identity gets
    # only its own co-child Emma -- never the other family's Pauline.
    assert _sibling_names(graph, routed) == {("Emma", "Weber")}

    # Control proving the pre-fix pass really does produce the cross-family
    # candidate: extraction with the searched person's data (what the
    # un-re-scoped visit used) yields family 1's co-child, while the routed
    # identity's own data yields its own co-child. The two directions are
    # exactly the candidate sets the conflict gate chooses between.
    searched_pass = {
        c.raw_name for c in extract_relatives(
            _A2_REGISTER, "Anna", "Weber", "https://example.invalid/a2.txt",
            subject_birth_year="20 Oct 1892", subject_birth_place="Neu Arcis",
        ).relatives
        if c.pattern_name == "register_sibling"
    }
    routed_pass = {
        c.raw_name for c in extract_relatives(
            _A2_REGISTER, "Anna", "Weber", "https://example.invalid/a2.txt",
            subject_birth_year="18 Jan 1830", subject_birth_place="Neu Arcis",
        ).relatives
        if c.pattern_name == "register_sibling"
    }
    assert searched_pass == {"Pauline Weber"}
    assert routed_pass == {"Emma Weber"}


# ===========================================================================
# B1 -- same-name woman across marriages
# ===========================================================================
# One woman name, two marriages.  The earlier marriage (1878, to Sterbweiderich)
# is recorded first; the LATER marriage (1900, to Karl) follows.  The child
# sheet then names a child born 1885 -- 15 years BEFORE the later marriage --
# with the later-marriage husband as its other recorded parent.  The child
# belongs to the earlier marriage, never to the later-marriage identity.
_B1_EARLIER_MARRIAGE = (
    "husband:  Fischer      Sterbweiderich  1 Jan 1860 Arzis   m. 5 May 1878 in Arzis\n"
    "wife:     Weber        Anna       1 Jan 1865 Arzis\n"
)
_B1_LATER_MARRIAGE = (
    "husband:  Mueller      Karl   1 Jan 1870 Sterbweideenstal   m. 5 May 1900 in Arzis\n"
    "wife:     Weber        Anna   1 Jan 1865 Arzis\n"
)
_B1_CHILD_SHEET = (
    "husband:  Mueller      Karl   1 Jan 1870 Sterbweideenstal\n"
    "wife:     Weber        Anna\n"
    "children:                  Otto   1 Jan 1885 Arzis\n"
)


def test_b1_child_born_before_the_later_marriage_is_not_attached():
    graph = PersonGraph()
    _replay(
        graph, "Anna", "Weber", _B1_EARLIER_MARRIAGE,
        birth_year="1 Jan 1865", birth_place="Arzis", url="https://example.invalid/b1_a0.txt",
    )
    _replay(
        graph, "Anna", "Weber", _B1_LATER_MARRIAGE,
        url="https://example.invalid/b1_a.txt",
    )
    _replay(
        graph, "Anna", "Weber", _B1_CHILD_SHEET,
        url="https://example.invalid/b1_b.txt",
    )

    anna = _by_birth_year(graph, "Anna", "Weber", "1 Jan 1865")
    otto = _by_birth_year(graph, "Otto", "Mueller", "1 Jan 1885")
    karl = _require(graph, "Karl", "Mueller")
    assert anna is not None and otto is not None

    # Non-vacuity / pre-fix shape: BOTH marriages are genuinely recorded
    # (1878 and the later 1900) and the child exists, so the contradiction
    # the fix acts on is in the fixture.
    marriage_years = {y for _a, _b, y, _p, _f in graph.recorded_marriages()}
    assert "5 May 1878" in marriage_years and "5 May 1900" in marriage_years

    assert otto.id not in {p.id for p in _partners(graph, anna, "parent-child")}, (
        "a child born years before the later marriage must not be attached to "
        "the later-marriage woman identity"
    )
    assert any(
        "after Otto Mueller's birth" in note and "earlier recorded marriage" in note
        for note in otto.notes
    ), "the withheld edge must carry its measured reason as a note"
    # The husband of that later marriage is the child's other recorded
    # parent, which is exactly the pair the B1 chronology check reads.
    assert karl.id in _parent_ids(graph, otto)


def test_b1_child_born_before_the_only_recorded_marriage_keeps_the_edge():
    """Non-vacuity boundary: a child born before its parents' ONLY recorded
    wedding is a real, everyday shape -- no earlier union of that parent
    exists to explain the birth, so the edge must stay. This is the narrow
    arm that keeps B1 from withholding every pre-marital birth."""
    graph = PersonGraph()
    _replay(
        graph, "Anna", "Weber",
        "husband:  Mueller      Karl   1 Jan 1870 Sterbweideenstal   m. 5 May 1900 in Arzis\n"
        "wife:     Weber        Anna   1 Jan 1865 Arzis\n",
        birth_year="1 Jan 1865", birth_place="Arzis", url="https://example.invalid/b1_d_a.txt",
    )
    _replay(
        graph, "Anna", "Weber",
        _B1_CHILD_SHEET, url="https://example.invalid/b1_d_b.txt",
    )

    anna = _by_birth_year(graph, "Anna", "Weber", "1 Jan 1865")
    otto = _by_birth_year(graph, "Otto", "Mueller", "1 Jan 1885")
    karl = _require(graph, "Karl", "Mueller")
    assert anna is not None and otto is not None
    # No earlier marriage exists for either parent, so the recorded 1900
    # wedding is not evidence of a fused same-name woman: both edges stay.
    assert otto.id in {p.id for p in _partners(graph, anna, "parent-child")}
    assert karl.id in _parent_ids(graph, otto)


def test_b1_check_is_silent_without_both_years_and_an_earlier_union():
    """Direct boundary checks for the sanity rule (absence of evidence is
    not evidence of absence): a missing marriage year, a missing birth year,
    or no earlier union all return None."""
    from odessa_tool import sanity

    anna = Person("P1", "Anna", "Weber")
    otto = Person("P2", "Otto", "Mueller", birth_year="1 Jan 1885")
    assert sanity.check_marriage_before_child_birth(anna, otto, "5 May 1900", ("5 May 1878",))
    assert sanity.check_marriage_before_child_birth(anna, otto, None, ("5 May 1878",)) is None
    assert sanity.check_marriage_before_child_birth(anna, otto, "5 May 1900", ()) is None
    undated = Person("P3", "Otto", "Mueller")
    assert sanity.check_marriage_before_child_birth(anna, undated, "5 May 1900", ("5 May 1878",)) is None
    # A marriage only ~1 year after the birth is the tolerated shape.
    assert sanity.check_marriage_before_child_birth(anna, otto, "1 Jan 1886", ("5 May 1878",)) is None


def test_b1_control_a_marriage_before_the_birth_keeps_the_edge():
    """Non-vacuity control: a genuine marriage before the child's birth keeps
    the parent-child edge (the check is narrow, not a blanket withhold)."""
    graph = PersonGraph()
    _replay(
        graph, "Anna", "Weber",
        "husband:  Mueller      Karl   1 Jan 1860 Sterbweideenstal   m. 5 May 1870 in Arzis\n"
        "wife:     Weber        Anna   1 Jan 1865 Arzis\n",
        birth_year="1 Jan 1865", birth_place="Arzis", url="https://example.invalid/b1_c_a.txt",
    )
    _replay(
        graph, "Anna", "Weber",
        "husband:  Mueller      Karl   1 Jan 1860 Sterbweideenstal\n"
        "wife:     Weber        Anna\n"
        "children:                  Otto   1 Jan 1885 Arzis\n",
        url="https://example.invalid/b1_c_b.txt",
    )

    anna = _by_birth_year(graph, "Anna", "Weber", "1 Jan 1865")
    otto = _by_birth_year(graph, "Otto", "Mueller", "1 Jan 1885")
    assert anna is not None and otto is not None
    assert otto.id in {p.id for p in _partners(graph, anna, "parent-child")}


# ===========================================================================
# C1 -- person-fact birth place across identities
# ===========================================================================
# Two same-named women stated with different birth places.  The birth-place
# conflict splits them, and each keeps its OWN place (the split identity's
# place is never replaced by the other document's).
_C1_A = (
    "husband:  Mueller      Karl   1 Jan 1860 Arzis\n"
    "wife:     Weber        Anna   1 Jan 1865 Arzis\n"
)
_C1_B = (
    "husband:  Fischer      Sterbweiderich  1 Jan 1862 Sarata\n"
    "wife:     Weber        Anna   1 Jan 1865 Sarata\n"
)


def test_c1_two_same_named_women_keep_their_own_birth_place():
    graph = PersonGraph()
    _replay(
        graph, "Anna", "Weber", _C1_A,
        birth_year="1 Jan 1865", birth_place="Arzis", url="https://example.invalid/c1_a.txt",
    )
    _replay(
        graph, "Anna", "Weber", _C1_B,
        url="https://example.invalid/c1_b.txt",
    )

    arzis = _by_birth_year(graph, "Anna", "Weber", "1 Jan 1865")
    assert arzis is not None and arzis.birth_place == "Arzis"
    places = {p.birth_place for p in _named(graph, "Anna", "Weber")}
    assert {"Arzis", "Sarata"} <= places, (
        "the birth-place split must keep BOTH identities, each with its own place"
    )
    # The split identity's own place wins; the other document's place does
    # not overwrite it (each identity states one of the two source places,
    # selected by the stated value rather than by node count).
    assert all(
        anna.birth_place in ("Arzis", "Sarata")
        for anna in _named(graph, "Anna", "Weber")
    )


def test_c1_split_identity_records_the_losing_place_as_a_note():
    """The C1 merge guard is explicit: an indexed split identity keeps the
    birth place that established the split, and the value a later document
    would have replaced it with stays visible as an evidence note."""
    graph = PersonGraph()
    graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0)  # the default identity
    split = graph.get_or_create_person(
        "Anna", "Weber", _VARIANTS, 0, identity_suffix="1865-Arzis",
    )
    graph.merge_person_attrs(
        split.id, birth_place="Arzis",
        fact_sources={"birth_place": FactSource("https://example.invalid/c1_e.txt", "row")},
    )
    graph.merge_person_attrs(
        split.id, birth_place="Sarata",
        fact_sources={"birth_place": FactSource("https://example.invalid/c1_f.txt", "row")},
    )

    assert split.birth_place == "Arzis", "the split identity's own place wins"
    assert any(
        "Split identity keeps its own birth place" in note
        and "Sarata" in note
        and "https://example.invalid/c1_f.txt" in note
        for note in split.notes
    ), "the losing value is recorded as an evidence note"


def test_c1_control_unsplit_conflict_keeps_the_first_place_with_a_note():
    """Non-vacuity control: an UNSPLIT same-name node keeps the first place
    and records the honest conflict note (C1's split-identity rule does not
    silence the ordinary same-node conflict)."""
    graph = PersonGraph()
    person = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0)
    graph.merge_person_attrs(
        person.id, birth_place="Arzis",
        fact_sources={"birth_place": FactSource("https://example.invalid/c1_c.txt", "row")},
    )
    graph.merge_person_attrs(
        person.id, birth_place="Sarata",
        fact_sources={"birth_place": FactSource("https://example.invalid/c1_d.txt", "row")},
    )
    assert person.birth_place == "Arzis"
    assert any(
        "conflicting birth place" in note and "Sarata" in note
        for note in person.notes
    ), "the losing place stays visible as an honest-conflict note"


# ===========================================================================
# D1 -- wrong parent + rejected right parent
# ===========================================================================
# Two same-named fathers.  The graph's DEFAULT Sterbweiderich is the wrong one: a
# young man who died in 1878.  A second document establishes the RIGHT
# Sterbweiderich (b. 1820) married to Anna.  The child sheet then names a
# BARE "Sterbweiderich" father + Anna, with Otto born 1885.  Today the bare father
# resolves to the default wrong Sterbweiderich, whose 1878 death contradicts the
# 1885 birth, so the right parent is rejected.  Post-fix the fact's own
# parent pair (Sterbweiderich + Anna) picks the right identity.
_D1_RIGHT_SHEET = (
    "husband:  Mueller      Sterbweiderich  1 Jan 1820 Arzis\n"
    "wife:     Weber        Anna       1 Jan 1850 Arzis   m. 5 May 1875 in Arzis\n"
    "children:                  Wilhelm    1 Jan 1880 Arzis\n"
)
_D1_CHILD_SHEET = (
    "husband:  Mueller      Sterbweiderich\n"
    "wife:     Weber        Anna       1 Jan 1850 Arzis\n"
    "children:                  Otto       1 Jan 1885 Arzis\n"
)


def test_d1_parent_pair_picks_the_right_same_named_father():
    graph = PersonGraph()
    # The wrong, default Sterbweiderich: born 1860, died 1878 (the recorded death
    # that makes him impossible as Otto's father).
    wrong = graph.get_or_create_person("Sterbweiderich", "Mueller", _VARIANTS, 0)
    graph.merge_person_attrs(wrong.id, birth_year="1 Jan 1860", death_year="1 Jan 1878")

    _replay(graph, "Sterbweiderich", "Mueller", _D1_RIGHT_SHEET, url="https://example.invalid/d1_a.txt")
    _replay(
        graph, "Anna", "Weber", _D1_CHILD_SHEET,
        birth_year="1 Jan 1850", birth_place="Arzis", url="https://example.invalid/d1_b.txt",
    )

    right = _by_birth_year(graph, "Sterbweiderich", "Mueller", "1 Jan 1820")
    otto = _by_birth_year(graph, "Otto", "Mueller", "1 Jan 1885")
    anna = _by_birth_year(graph, "Anna", "Weber", "1 Jan 1850")

    # Non-vacuity / pre-fix shape: the right identity exists and is the one
    # married to Anna; the wrong identity really carries the contradicting
    # death date; and Anna's own edge to Otto is built.
    assert right is not None, "the right Sterbweiderich identity must exist in the fixture"
    assert otto is not None and anna is not None
    assert right.id in {p.id for p in _partners(graph, anna, "spouse")}
    assert wrong.death_year == "1 Jan 1878"
    assert otto.id in {p.id for p in _partners(graph, anna, "parent-child")}

    assert right.id in _parent_ids(graph, otto), (
        "the fact's own parent pair (Sterbweiderich + Anna) must pick the right "
        "same-named father, not reject him for the wrong node's death date"
    )
    assert wrong.id not in _parent_ids(graph, otto)


# ===========================================================================
# D2 -- sibling merged into parent
# ===========================================================================
# Two same-named men: Sterbweiderich the father (b. 1840) and Sterbweiderich the
# subject's brother (a bare name cell, no birth data).  The sibling fact's
# bare name resolves to the DEFAULT identity -- the father -- so the sibling
# edge is proposed across the already-recorded parent-child edge and loses.
# Post-fix the sibling edge must land on the distinct brother, never be
# turned into (or swallowed by) the parent-child relation.
_D2_SHEET = (
    "husband:  Mueller      Sterbweiderich  1 Jan 1840 Arzis\n"
    "wife:     Weber        Anna       1 Jan 1845 Arzis\n"
    "children:                  Otto       1 Jan 1870 Arzis\n"
    "                           Sterbweiderich\n"
)


def test_d2_sibling_edge_is_not_swallowed_by_the_same_named_parent():
    graph = PersonGraph()
    subject = _replay(
        graph, "Otto", "Mueller", _D2_SHEET,
        birth_year="1 Jan 1870", birth_place="Arzis",
    )

    father = _by_birth_year(graph, "Sterbweiderich", "Mueller", "1 Jan 1840")
    assert father is not None, "the father identity must exist"
    assert father.id in _parent_ids(graph, subject)

    # Non-vacuity / pre-fix shape: a SECOND Sterbweiderich node exists (the
    # brother, minted by the same-name child split), distinct from the
    # father -- so the fixture really holds two same-named men.
    brothers = [p for p in _named(graph, "Sterbweiderich", "Mueller") if p.id != father.id]
    assert brothers, "the fixture must contain the distinct same-named brother"

    siblings = _partners(graph, subject, "sibling")
    assert any(p.id in {b.id for b in brothers} for p in siblings), (
        "the sibling edge must land on the distinct same-named brother, not be "
        "swallowed by the parent-child relation to the same-named father"
    )
    assert father not in siblings, "the father is never also a sibling"


# ===========================================================================
# S04 additions -- parent-pair identity, bounded identity, and the
# sibling-vs-parent contradiction disposition
# ===========================================================================
# Two families name the SAME child name + birth data under different parent
# pairs.  M042/S04 split the second sheet's child onto its own identity so
# both parent pairs survived.  M067/S02 reverses that for same-stated-data
# pairs: an identity key is birth/death data only, so a parent-column
# disagreement no longer mints a node -- the second family's parent edges are
# rejected on the surviving identity with the existing INV-03 notes, and one
# person is never split into two duplicate nodes (the fusion-risk direction
# M067's census measures).  Same stated birth data in both sheets, so no
# birth/death datum distinguishes them.
_D1_PAIR_SHEET_A = (
    "husband:  Mueller      Sterbweiderich  1 Jan 1850 Arzis\n"
    "wife:     Weber        Anna       1 Jan 1853 Arzis\n"
    "children:                  Otto       1 Jan 1880 Arzis\n"
)
_D1_PAIR_SHEET_B = (
    "husband:  Mueller      Karl       1 Jan 1848 Teplitz\n"
    "wife:     Schmidt      Berta      1 Jan 1851 Teplitz\n"
    "children:                  Otto       1 Jan 1880 Arzis\n"
)


def _parent_names(graph: PersonGraph, child: Person) -> set[tuple[str, str]]:
    """The endpoint NAME set of ``child``'s recorded parents."""
    by_id = {p.id: p for p in graph.people()}
    return {
        (by_id[pid].primary_given, by_id[pid].primary_surname)
        for pid in _parent_ids(graph, child) if pid in by_id
    }


def test_d1_a_child_under_two_parent_pairs_keeps_one_identity_with_notes(caplog):
    """The identity key is birth/death data only (M067/S02): the same-named
    child of two families with IDENTICAL stated birth data is one person, not
    two duplicate nodes.  The record's own second parent pair cannot become a
    third parent, so those edges are rejected and the surviving identity
    carries the machinery's INV-03 rejection notes -- the relationship is
    rejected, never the person.  Assertions are endpoint SETS and note
    content, never node counts for their own sake."""
    graph = PersonGraph()
    _replay(
        graph, "Otto", "Mueller", _D1_PAIR_SHEET_A,
        birth_year="1 Jan 1880", birth_place="Arzis", url="https://example.invalid/s04_a.txt",
    )
    with caplog.at_level(logging.INFO, logger="test_review_verdict_regressions"):
        _replay(
            graph, "Otto", "Mueller", _D1_PAIR_SHEET_B,
            birth_year="1 Jan 1880", birth_place="Arzis", url="https://example.invalid/s04_b.txt",
        )

    otti = _named(graph, "Otto", "Mueller")
    pair_sets = {frozenset(_parent_names(graph, child)) for child in otti}
    assert frozenset({("Sterbweiderich", "Mueller"), ("Anna", "Weber")}) in pair_sets
    assert frozenset({("Karl", "Mueller"), ("Berta", "Schmidt")}) not in pair_sets, (
        "a parent-column disagreement must not mint a second same-data identity"
    )
    survivor = next(
        child for child in otti
        if _parent_names(graph, child) == {("Sterbweiderich", "Mueller"), ("Anna", "Weber")}
    )
    assert any("child already has 2 recorded parents" in note for note in survivor.notes), (
        "the rejected parent edges must leave an INV-03 note on the person that stays"
    )
    assert not any(
        "splits child" in record.getMessage() and "parent pair" in record.getMessage()
        for record in caplog.records
    ), "a parent-pair disagreement no longer mints an identity (M067/S02)"


def test_d1_a_replayed_second_family_never_mints_a_duplicate_identity():
    """Replaying the second family (with its different parent pair) does not
    mint any identity for the same name + identical birth data: the key is
    birth/death data only, so every replay lands on the one identity, and the
    rejected parent edges stay notes rather than splits."""
    graph = PersonGraph()
    _replay(
        graph, "Otto", "Mueller", _D1_PAIR_SHEET_A,
        birth_year="1 Jan 1880", birth_place="Arzis", url="https://example.invalid/s04_c.txt",
    )
    _replay(
        graph, "Otto", "Mueller", _D1_PAIR_SHEET_B,
        birth_year="1 Jan 1880", birth_place="Arzis", url="https://example.invalid/s04_d.txt",
    )
    first_pair = [
        child for child in _named(graph, "Otto", "Mueller")
        if _parent_names(graph, child) == {("Sterbweiderich", "Mueller"), ("Anna", "Weber")}
    ]
    assert len(first_pair) == 1, "the surviving identity carries the first pair"
    survivor_id = first_pair[0].id

    _replay(
        graph, "Otto", "Mueller", _D1_PAIR_SHEET_B,
        birth_year="1 Jan 1880", birth_place="Arzis", url="https://example.invalid/s04_e.txt",
    )
    same_name = _named(graph, "Otto", "Mueller")
    assert [child.id for child in same_name] == [survivor_id], (
        "identical name + birth data is one identity, however many parent "
        "pairs the replay states"
    )
    assert all(
        any("child already has 2 recorded parents" in note for note in child.notes)
        for child in same_name
    ), "each rejected parent pair leaves its INV-03 note on the surviving identity"


def test_d2_parent_child_across_a_sibling_pair_is_withheld_with_a_note():
    """A stated parent-cell claim between two people already recorded as
    siblings who share a recorded parent is contradictory: the sibling edge
    (supported by the shared parent set) stands, the parent-child proposal is
    withheld, and the child carries an explicit note -- never a silent drop."""
    graph = PersonGraph()
    otto = graph.get_or_create_person("Otto", "Mueller", _VARIANTS, 0)
    Sterbweiderich = graph.get_or_create_person("Sterbweiderich", "Mueller", _VARIANTS, 0)
    karl = graph.get_or_create_person("Karl", "Mueller", _VARIANTS, 0)
    for child in (otto, Sterbweiderich):
        graph.add_relationship(Relationship(
            type="parent-child", person_a=karl.id, person_b=child.id,
            confidence=0.9, evidence=_evidence(),
        ))
    a_id, b_id = sorted((otto.id, Sterbweiderich.id), key=lambda pid: int(pid[1:]))
    graph.add_relationship(Relationship(
        type="sibling", person_a=a_id, person_b=b_id, confidence=0.9, evidence=_evidence(),
    ))

    _replay(
        graph, "Otto", "Mueller",
        "husband:  Mueller      Otto       1 Jan 1850 Arzis\n"
        "wife:     Weber        Anna       1 Jan 1853 Arzis\n"
        "children:                  Sterbweiderich  1 Jan 1880 Arzis\n",
        url="https://example.invalid/s04_f.txt",
    )

    assert otto.id not in _parent_ids(graph, Sterbweiderich), (
        "the parent-cell claim is withheld: a shared parent set supports the sibling reading"
    )
    assert Sterbweiderich in _partners(graph, otto, "sibling"), (
        "the stated sibling edge stands"
    )
    assert any(
        "share a recorded parent" in note and "withheld" in note
        for note in Sterbweiderich.notes
    ), "the losing parent-child claim must carry an explicit note"


def test_d2_a_stated_parent_cell_beats_a_name_derived_sibling_edge_with_a_note():
    """The other side of the disposition: when the sibling edge shares no
    recorded parent (so nothing in the parent-pair data supports it), the
    stated parent-cell record wins, the sibling edge is withheld, and both
    people carry an explicit note -- still never a silent drop."""
    graph = PersonGraph()
    otto = graph.get_or_create_person("Otto", "Mueller", _VARIANTS, 0)
    Sterbweiderich = graph.get_or_create_person("Sterbweiderich", "Mueller", _VARIANTS, 0)
    a_id, b_id = sorted((otto.id, Sterbweiderich.id), key=lambda pid: int(pid[1:]))
    graph.add_relationship(Relationship(
        type="sibling", person_a=a_id, person_b=b_id, confidence=0.6, evidence=_evidence(),
    ))

    _replay(
        graph, "Otto", "Mueller",
        "husband:  Mueller      Otto       1 Jan 1850 Arzis\n"
        "wife:     Weber        Anna       1 Jan 1853 Arzis\n"
        "children:                  Sterbweiderich  1 Jan 1880 Arzis\n",
        url="https://example.invalid/s04_g.txt",
    )

    assert otto.id in _parent_ids(graph, Sterbweiderich), (
        "the stated parent-child record wins when no shared parent supports the sibling edge"
    )
    assert Sterbweiderich not in _partners(graph, otto, "sibling"), (
        "the contradicted sibling edge is withheld"
    )
    for person in (otto, Sterbweiderich):
        assert any("withheld as contradictory" in note for note in person.notes), (
            "the losing sibling edge must carry an explicit note on both endpoints"
        )


# ===========================================================================
# E1 -- family-sheet spouse on the wrong same-named person
# ===========================================================================
# Two same-named husbands distinguished by their stated birth data.  A
# family-sheet row names the husband with 1850 data; the spouse edge must
# land on the 1850 identity, not the default 1870 one.
_E1_KARL_DEFAULT = (
    "husband:  Mueller      Karl   1 Jan 1870 Sterbweideenstal\n"
    "wife:     Braun        Emma   1 Jan 1872 Sterbweideenstal\n"
)
_E1_KARL_SPLIT = (
    "husband:  Mueller      Karl   1 Jan 1850 Arzis\n"
    "wife:     Quellenfeld  Anna   1 Jan 1852 Arzis\n"
)
_E1_WIFE_SHEET = (
    "husband:  Mueller      Karl   1 Jan 1850 Arzis\n"
    "wife:     Weber        Anna   1 Jan 1855 Arzis\n"
)


def test_e1_family_sheet_spouse_lands_on_the_matching_same_named_person():
    graph = PersonGraph()
    _replay(
        graph, "Karl", "Mueller", _E1_KARL_DEFAULT,
        birth_year="1 Jan 1870", birth_place="Sterbweideenstal", url="https://example.invalid/e1_a.txt",
    )
    _replay(graph, "Karl", "Mueller", _E1_KARL_SPLIT, url="https://example.invalid/e1_b.txt")
    anna = _replay(
        graph, "Anna", "Weber", _E1_WIFE_SHEET,
        birth_year="1 Jan 1855", birth_place="Arzis", url="https://example.invalid/e1_c.txt",
    )

    default_karl = _by_birth_year(graph, "Karl", "Mueller", "1 Jan 1870")
    matching_karl = _by_birth_year(graph, "Karl", "Mueller", "1 Jan 1850")
    # Non-vacuity: BOTH same-named people really are in the graph.
    assert default_karl is not None and matching_karl is not None

    spouses = _partners(graph, anna, "spouse")
    assert matching_karl in spouses, (
        "the family-sheet spouse edge must land on the identity whose stated "
        "birth data matches the row"
    )
    assert default_karl not in spouses


def test_e1_control_data_less_spouse_row_still_attaches():
    """Non-vacuity control (S05's 'a spouse row with no birth data'): a
    data-less husband row has no identity signal, so it still attaches to
    the default identity rather than being over-withheld."""
    graph = PersonGraph()
    _replay(
        graph, "Karl", "Mueller", _E1_KARL_DEFAULT,
        birth_year="1 Jan 1870", birth_place="Sterbweideenstal", url="https://example.invalid/e1_d.txt",
    )
    _replay(graph, "Karl", "Mueller", _E1_KARL_SPLIT, url="https://example.invalid/e1_e.txt")
    anna = _replay(
        graph, "Anna", "Weber",
        "husband:  Mueller      Karl\n"
        "wife:     Weber        Anna   1 Jan 1855 Arzis\n",
        birth_year="1 Jan 1855", birth_place="Arzis", url="https://example.invalid/e1_f.txt",
    )

    default_karl = _by_birth_year(graph, "Karl", "Mueller", "1 Jan 1870")
    assert default_karl in _partners(graph, anna, "spouse")


def test_e1_subject_rows_own_birth_data_anchors_the_relatives():
    """M060/S03: the E1 defect's remaining half -- the *visited* subject's
    relatives.

    The queue resolves the subject back to the default identity under the
    name, and 1882 vs 1888 is inside CONFLICTING_YEAR_GAP_THRESHOLD, so
    ``subject_visit_conflict`` reports nothing. But the visited default has
    no recorded birth data conflict to report against, so this is not the
    conflict-routing case: the subject row's OWN stated 1888 data names an
    already-existing same-named identity, and the spouse candidate the
    sheet names alongside it belongs to that identity, not to the default
    the crawl happened to visit."""
    graph = PersonGraph()
    split_off = graph.get_or_create_person(
        "Johann", "Dornbrunn", _VARIANTS, 1, identity_suffix="1888",
    )
    graph.merge_person_attrs(split_off.id, birth_year="1888", birth_place="Arzis")

    _replay(
        graph, "Johann", "Dornbrunn",
        "husband:  Dornbrunn   Johann      1 Jan 1888 Arzis\n"
        "wife:     Tannenberg  Elisabetha  1 Jan 1890 Arzis\n",
        birth_year="3 May 1882", url="https://example.invalid/e1_g.txt",
    )

    default_johann = _by_birth_year(graph, "Johann", "Dornbrunn", "3 May 1882")
    # Non-vacuity: both same-named identities really are in the graph, and
    # the node the subject row's data resolved to is the pre-existing 1888
    # identity -- selected by id, because the sheet's own fuller date wins
    # the recorded-value plurality ("1888" -> "1 Jan 1888").
    johanns = _named(graph, "Johann", "Dornbrunn")
    assert len(johanns) == 2
    assert split_off.id in {p.id for p in johanns}
    assert default_johann is not None and default_johann.id != split_off.id

    elisabetha = _require(graph, "Elisabetha", "Tannenberg")
    spouses = {p.id for p in _partners(graph, elisabetha, "spouse")}
    assert split_off.id in spouses, (
        "the spouse edge must follow the subject row's own birth data onto "
        "the identity that states it"
    )
    assert default_johann.id not in spouses, (
        "the visited default must not collect the 1888 identity's spouse"
    )
    assert len(_named(graph, "Johann", "Dornbrunn")) == 2, (
        "re-anchoring must not mint a third same-named identity"
    )


# ===========================================================================
# X0 -- expected behaviour (asserted PASS, so a future "fix" cannot move it)
# ===========================================================================
# Disagreeing birth-year sources keep the plurality value and emit the
# explicit disagreement warning.  This is the reviewed, deliberate policy --
# the verdict marked it correct -- so it is pinned as expected, not as a bug.
def test_x0_disagreeing_birth_years_keep_the_plurality_and_warn():
    graph = PersonGraph()
    person = graph.get_or_create_person("Magdalene", "Steinmark", _VARIANTS, 0)
    graph.merge_person_attrs(
        person.id, birth_year="1900",
        fact_sources={"birth_year": FactSource("https://example.invalid/x0_a.txt", "row a")},
    )
    graph.merge_person_attrs(
        person.id, birth_year="1901",
        fact_sources={"birth_year": FactSource("https://example.invalid/x0_b.txt", "row b")},
    )
    graph.merge_person_attrs(
        person.id, birth_year="1901",
        fact_sources={"birth_year": FactSource("https://example.invalid/x0_c.txt", "row c")},
    )

    assert person.birth_year == "1901", "the value stated by the most sources wins"
    note = next(
        (n for n in person.notes if n.startswith("Sources disagree on birth year")),
        None,
    )
    assert note is not None, "the explicit disagreement warning must be emitted"
    assert "plurality" in note
