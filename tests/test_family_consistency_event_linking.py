"""Unit mechanics for the post-crawl family-consistency pass (M050/S05 T03).

The pass runs after fact ingestion and before export (``crawl.run_crawl``
calls ``PersonGraph.reconcile_family_consistency``). It fixes the states the
per-document crawl could not see once every document had been merged: a
child attached to both the father and the grandfather, a death event left on
the wrong generation, duplicate same-named identities, a child's birth and
death records on two nodes, and a parent-child edge the corrected dates make
impossible.

These tests build the states directly on a ``PersonGraph`` so each mechanic
is isolated and asserted as data: the returned ``FamilyConsistencyChange``
records (action/reason/person ids/years) plus the resulting graph. The
full two-generation crawl regression lives in
``tests/test_crawl_peter_Siedkamp_family.py``. Every name here is from the
committed synthetic pool (INV-05); no document text or URL enters a ledger
line.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence, FactSource
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_family_consistency_event_linking")
_URL = "https://example.invalid/synthetic-family.txt"
_DOC_A = "https://example.invalid/synthetic-birth-a.txt"
_DOC_B = "https://example.invalid/synthetic-birth-b.txt"
_DOC_C = "https://example.invalid/synthetic-birth-c.txt"
_DOC_DEATH = "https://example.invalid/synthetic-death.txt"


def _source(document_url: str) -> FactSource:
    return FactSource(document_url=document_url, evidence_text="synthetic row")


def _sourced_person(graph: PersonGraph, given: str, surname: str, documents, **facts):
    """A person whose facts cite the given document URLs.

    The statement-retracting pass reads each fact's winning document, so a
    test that asserts the "across independent documents" condition must
    attach the URL to the winning statement (the constructor's keyword path
    creates a source-less statement that would win an equal later value)."""
    person = _person(graph, given, surname)
    fact_sources = {
        field: _source(url) for field, url in documents.items()
    }
    graph.merge_person_attrs(person.id, fact_sources=fact_sources, **facts)
    return graph.get_person(person.id)


def _person(
    graph: PersonGraph,
    given: str,
    surname: str,
    *,
    suffix: str | None = None,
    **attrs,
):
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0, identity_suffix=suffix)
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> None:
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=_URL,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="synthetic",
        ),
    ))


def _has_edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> bool:
    return any(
        rel.type == rel_type
        and rel.person_a == a_id
        and rel.person_b == b_id
        for rel in graph.relationships()
    )


def _changes(changes, action):
    return [change for change in changes if change.action == action]


# ---------------------------------------------------------------------------
# 1. A child with two same-named fathers is re-pointed at the mother's spouse
# ---------------------------------------------------------------------------

def test_child_with_two_same_named_fathers_keeps_the_mothers_spouse():
    graph = PersonGraph()
    grandfather = _person(
        graph, "Peter", "Kienholz", suffix="1809",
        birth_year="15 May 1809", birth_place="Sarata", sex="M",
    )
    son = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis", sex="M",
    )
    mother = _person(
        graph, "Rosine", "Quellmoor",
        birth_year="1 Jan 1845", birth_place="Neu Arcis", sex="F",
    )
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="12 Mar 1868")

    _edge(graph, son.id, mother.id, "spouse")
    _edge(graph, grandfather.id, child.id, "parent-child")
    _edge(graph, son.id, child.id, "parent-child")
    _edge(graph, mother.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, grandfather.id, child.id, "parent-child")
    assert _has_edge(graph, son.id, child.id, "parent-child")
    assert _has_edge(graph, mother.id, child.id, "parent-child")
    reassigns = _changes(changes, "reassign-child")
    assert len(reassigns) == 1
    assert reassigns[0].reason == "duplicate-father"
    assert reassigns[0].person_id == child.id
    assert son.id in reassigns[0].related_ids
    assert grandfather.id in reassigns[0].related_ids


def test_grandmother_as_mother_does_not_repoint_the_father_onto_the_grandfather():
    """M094 review (item 2): the death register's mother cell names the
    father's own recorded mother (the grandmother). ``_reconcile_children_with_mothers``
    must NOT treat that grandmother as a real mother and move the child's
    father edge onto her spouse (the grandfather) -- the father edge is
    already correct, and the later grandmother gate withholds the
    grandmother edge instead."""
    graph = PersonGraph()
    grandfather = _person(graph, "Konrad", "Steinmark", suffix="1809", sex="M")
    grandmother = _person(graph, "Rosina", "Herrmann", sex="F")
    father = _person(graph, "Peter", "Steinmark", suffix="1844", sex="M")
    child = _person(graph, "Johann", "Steinmark", birth_year="23 Jan 1870")

    _edge(graph, grandfather.id, grandmother.id, "spouse")
    graph.record_marriage(grandfather.id, grandmother.id, "1826", "Poland")
    _edge(graph, grandfather.id, father.id, "parent-child")
    _edge(graph, grandmother.id, father.id, "parent-child")
    # The death register's wrong mother cell: the child's recorded parents
    # are the father plus the grandmother (not the real mother).
    _edge(graph, father.id, child.id, "parent-child")
    _edge(graph, grandmother.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    # The father edge stays on the father; the grandfather never becomes the
    # child's parent, and no wrong-generation re-point is recorded.
    assert _has_edge(graph, father.id, child.id, "parent-child")
    assert not _has_edge(graph, grandfather.id, child.id, "parent-child")
    assert _changes(changes, "reassign-child") == []


# ---------------------------------------------------------------------------
# 2. An impossible death moves to the parent whose origin the remark matches
# ---------------------------------------------------------------------------

def test_death_after_children_moves_from_son_to_father():
    graph = PersonGraph()
    father = _person(
        graph, "Peter", "Kienholz", suffix="1809",
        birth_year="15 May 1809", birth_place="Sarata", sex="M",
    )
    son = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis",
        death_year="28 Dec 1864", death_place="Sarata", sex="M",
    )
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="12 Mar 1868")
    _edge(graph, father.id, son.id, "parent-child")
    _edge(graph, son.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert son.death_year is None and son.death_place is None
    assert father.death_year == "28 Dec 1864"
    assert father.death_place == "Sarata"
    moves = _changes(changes, "reassign-death")
    assert len(moves) == 1
    assert moves[0].person_id == son.id
    assert moves[0].related_ids == (father.id,)
    # The son's own child survives: the pass must not withhold it.
    assert _has_edge(graph, son.id, child.id, "parent-child")


def test_death_with_no_matching_parent_origin_stays_put():
    graph = PersonGraph()
    father = _person(
        graph, "Peter", "Kienholz", suffix="1809",
        birth_year="15 May 1809", birth_place="Sarata", sex="M",
    )
    son = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis",
        death_year="28 Dec 1864", death_place="Neu Arcis", sex="M",
    )
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="12 Mar 1868")
    _edge(graph, father.id, son.id, "parent-child")
    _edge(graph, son.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "reassign-death") == []
    assert son.death_year == "28 Dec 1864"


# ---------------------------------------------------------------------------
# 3. Duplicate identities merge only on positive agreement
# ---------------------------------------------------------------------------

def test_hollow_duplicate_sharing_a_spouse_merges_into_the_data_bearing_node():
    graph = PersonGraph()
    keeper = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis", sex="M",
    )
    duplicate = _person(graph, "Peter", "Kienholz", suffix="duplicate")
    wife = _person(graph, "Rosine", "Quellmoor", suffix="wife", sex="F")
    _edge(graph, keeper.id, wife.id, "spouse")
    _edge(graph, duplicate.id, wife.id, "spouse")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert duplicate.id not in {person.id for person in graph.people()}
    assert keeper.id in {person.id for person in graph.people()}
    assert graph.spouses_of(keeper.id) == [wife.id]
    merges = _changes(changes, "merge-identity")
    assert len(merges) == 1
    assert merges[0].person_id == keeper.id
    assert merges[0].related_ids == (duplicate.id,)


def test_two_data_bearing_same_named_people_with_different_births_do_not_merge():
    graph = PersonGraph()
    older = _person(
        graph, "Peter", "Kienholz", suffix="1809",
        birth_year="15 May 1809", birth_place="Sarata", sex="M",
    )
    younger = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis", sex="M",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert {person.id for person in graph.people()} >= {older.id, younger.id}
    assert _changes(changes, "merge-identity") == []


# ---------------------------------------------------------------------------
# 4. A child's birth and death records link inside a plausible lifespan
# ---------------------------------------------------------------------------

def test_child_birth_and_death_records_link_into_one_node():
    graph = PersonGraph()
    father = _person(graph, "Peter", "Kienholz", suffix="1844", sex="M")
    mother = _person(graph, "Rosine", "Quellmoor", suffix="wife", sex="F")
    birth = _person(
        graph, "Christina", "Kienholz",
        birth_year="31 Aug 1866", birth_place="Neu Arcis",
    )
    death = _person(
        graph, "Christina", "Kienholz", suffix="1867",
        death_year="20 Oct 1867", death_place="Neu Arcis",
    )
    for parent in (father, mother):
        _edge(graph, parent.id, birth.id, "parent-child")
        _edge(graph, parent.id, death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    christinas = [
        person for person in graph.people()
        if person.primary_given == "Christina"
    ]
    assert len(christinas) == 1, [
        (person.id, person.birth_year, person.death_year) for person in christinas
    ]
    linked = christinas[0]
    assert linked.birth_year == "31 Aug 1866"
    assert linked.death_year == "20 Oct 1867"
    assert _changes(changes, "merge-identity")[0].reason == "child-birth-death-linked"


def test_two_distinct_death_events_for_one_name_remain_separate():
    graph = PersonGraph()
    father = _person(graph, "Peter", "Kienholz", suffix="1844", sex="M")
    mother = _person(graph, "Rosine", "Quellmoor", suffix="wife", sex="F")
    birth = _person(
        graph, "Christina", "Kienholz",
        birth_year="31 Aug 1866", birth_place="Neu Arcis",
    )
    first_death = _person(
        graph, "Christina", "Kienholz", suffix="1867",
        death_year="20 Oct 1867", death_place="Neu Arcis",
    )
    second_death = _person(
        graph, "Christina", "Kienholz", suffix="1869",
        death_year="2 Feb 1869", death_place="Neu Arcis",
    )
    for person in (birth, first_death, second_death):
        for parent in (father, mother):
            _edge(graph, parent.id, person.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    death_years = sorted(
        person.death_year for person in graph.people()
        if person.primary_given == "Christina" and person.death_year
    )
    assert len(death_years) == 2, death_years
    # The ambiguous match is never guessed: both death identities survive.
    assert _changes(changes, "merge-identity") == []


def test_same_year_infant_birth_and_death_link_into_one_node():
    """M081/S02: an infant who died days after birth in the SAME calendar
    year is one person -- the pre-S02 strict ``birth.year < death.year``
    window left the two records as separate nodes."""
    graph = PersonGraph()
    father = _person(graph, "Peter", "Kienholz", suffix="1844", sex="M")
    mother = _person(graph, "Rosine", "Quellmoor", suffix="wife", sex="F")
    birth = _person(
        graph, "Katharina", "Kienholz",
        birth_year="25 Feb 1871", birth_place="Neu Arcis",
    )
    death = _person(
        graph, "Katharina", "Kienholz", suffix="1871",
        death_year="27 Feb 1871", death_place="Neu Arcis",
    )
    for parent in (father, mother):
        _edge(graph, parent.id, birth.id, "parent-child")
        _edge(graph, parent.id, death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    katharinas = [
        person for person in graph.people()
        if person.primary_given == "Katharina"
    ]
    assert len(katharinas) == 1, [
        (person.id, person.birth_year, person.death_year)
        for person in katharinas
    ]
    linked = katharinas[0]
    assert linked.birth_year == "25 Feb 1871"
    assert linked.death_year == "27 Feb 1871"
    assert _changes(changes, "merge-identity")[0].reason == "child-birth-death-linked"


def test_same_year_death_before_birth_does_not_link():
    """A death recorded earlier in the same calendar year than the birth is
    a lifespan data error, not a merge: the two nodes stay separate and no
    ``child-birth-death-linked`` change is emitted."""
    graph = PersonGraph()
    father = _person(graph, "Peter", "Kienholz", suffix="1844", sex="M")
    mother = _person(graph, "Rosine", "Quellmoor", suffix="wife", sex="F")
    birth = _person(
        graph, "Katharina", "Kienholz",
        birth_year="25 Feb 1871", birth_place="Neu Arcis",
    )
    death = _person(
        graph, "Katharina", "Kienholz", suffix="1871",
        death_year="20 Feb 1871", death_place="Neu Arcis",
    )
    for parent in (father, mother):
        _edge(graph, parent.id, birth.id, "parent-child")
        _edge(graph, parent.id, death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    katharinas = [
        person for person in graph.people()
        if person.primary_given == "Katharina"
    ]
    assert len(katharinas) == 2, [
        (person.id, person.birth_year, person.death_year)
        for person in katharinas
    ]
    assert _changes(changes, "merge-identity") == []


# ---------------------------------------------------------------------------
# 4b. M094/S02: death-register cells fold into the corroborated birth identity
# ---------------------------------------------------------------------------

def _kienholz_couple(graph: PersonGraph):
    """The synthetic arc186bb/arc186db couple: the father and the family's
    recorded mother, both stated (INV-05 names only)."""
    father = _person(graph, "Peter", "Kienholz", suffix="1844", sex="M")
    mother = _person(graph, "Rosine", "Quellmoor", suffix="wife", sex="F")
    return father, mother


def _christinas(graph: PersonGraph):
    return [
        person for person in graph.people()
        if person.primary_given == "Christina"
    ]


def test_death_row_naming_the_grandmother_as_mother_still_folds():
    """M094/S02: the death register's mother cell names the father's own
    recorded mother, so the death identity's parent pair is {father,
    grandmother} while the birth identity's is {father, recorded mother}.
    The shared father cell is the corroboration; the contradicting cell is
    withheld and the two identities fold into ONE infant with b+death."""
    graph = PersonGraph()
    grandmother = _person(
        graph, "Rosine", _GRANDMOTHER_SURNAME_B, sex="F",
    )
    father, mother = _kienholz_couple(graph)
    birth = _person(
        graph, "Christina", "Kienholz",
        birth_year="31 Aug 1866", birth_place="Neu Arcis",
    )
    death = _person(
        graph, "Christina", "Kienholz", suffix="1867",
        death_year="20 Oct 1867", death_place="Neu Arcis",
    )
    _edge(graph, grandmother.id, father.id, "parent-child")
    _edge(graph, father.id, birth.id, "parent-child")
    _edge(graph, mother.id, birth.id, "parent-child")
    _edge(graph, father.id, death.id, "parent-child")
    _edge(graph, grandmother.id, death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    christinas = _christinas(graph)
    assert len(christinas) == 1, [
        (person.id, person.birth_year, person.death_year) for person in christinas
    ]
    linked = christinas[0]
    assert linked.birth_year == "31 Aug 1866"
    assert linked.death_year == "20 Oct 1867"
    folds = _changes(changes, "merge-identity")
    assert [change.reason for change in folds] == ["child-birth-death-linked"]
    # The contradicting grandmother cell never reaches the survivor: the
    # infant keeps the family's recorded mother and its father, exactly two
    # parents, so the export cannot pair a son with his mother.
    parent_ids = set(graph.parents_of(linked.id))
    assert parent_ids == {father.id, mother.id}
    withheld = [
        change for change in _changes(changes, "withhold-edge")
        if change.reason == "grandmother-as-mother"
    ]
    assert len(withheld) == 1, [
        (change.action, change.reason, change.person_id) for change in changes
    ]
    assert grandmother.id in withheld[0].related_ids


def test_father_only_death_identity_folds_into_the_birth_identity():
    """M094/S02: once the grandmother cell's edge is withheld at crawl time
    the death identity states the father alone. A strict parent-set SUBSET
    that shares the father is missing data, not a second family, so the
    identities fold (the exact-set check the pre-M094 code used refused
    this)."""
    graph = PersonGraph()
    father, mother = _kienholz_couple(graph)
    birth = _person(
        graph, "Christina", "Kienholz",
        birth_year="31 Aug 1866", birth_place="Neu Arcis",
    )
    death = _person(
        graph, "Christina", "Kienholz", suffix="1867",
        death_year="20 Oct 1867", death_place="Neu Arcis",
    )
    _edge(graph, father.id, birth.id, "parent-child")
    _edge(graph, mother.id, birth.id, "parent-child")
    _edge(graph, father.id, death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    christinas = _christinas(graph)
    assert len(christinas) == 1, [
        (person.id, person.birth_year, person.death_year) for person in christinas
    ]
    linked = christinas[0]
    assert linked.birth_year == "31 Aug 1866"
    assert linked.death_year == "20 Oct 1867"
    assert set(graph.parents_of(linked.id)) == {father.id, mother.id}
    assert [
        change.reason for change in _changes(changes, "merge-identity")
    ] == ["child-birth-death-linked"]


def test_origin_corroborated_disjoint_death_identity_folds_and_withholds_its_cells():
    """M094/S04: the measured wrong-family death identity -- b-less, its one
    recorded parent belongs to a DIFFERENT family (a same-surname woman of
    another household) -- still folds into the same-named birth identity when
    the death row's stated ORIGIN equals the birth identity's recorded birth
    place. Every recorded parent edge of the death identity is withheld before
    the merge, so the survivor keeps ONLY the birth record's recorded couple
    (never a third parent the terminal grandmother gate cannot see)."""
    graph = PersonGraph()
    father, mother = _kienholz_couple(graph)
    stranger_mother = _person(
        graph, "Maria", _GRANDMOTHER_SURNAME_B, suffix="stranger", sex="F",
    )
    birth = _person(
        graph, "Katharina", "Kienholz",
        birth_year="25 Feb 1871", birth_place="Neu Arcis",
    )
    death = _person(
        graph, "Katharina", "Kienholz", suffix="death-row",
        death_year="27 Feb 1871", death_place="Neu Arcis",
        death_origin_place="Neu Arcis",
    )
    _edge(graph, father.id, birth.id, "parent-child")
    _edge(graph, mother.id, birth.id, "parent-child")
    _edge(graph, stranger_mother.id, death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    katharinas = [
        person for person in graph.people()
        if person.primary_given == "Katharina"
    ]
    assert len(katharinas) == 1, [
        (person.id, person.birth_year, person.death_year) for person in katharinas
    ]
    linked = katharinas[0]
    assert linked.birth_year == "25 Feb 1871"
    assert linked.death_year == "27 Feb 1871"
    assert set(graph.parents_of(linked.id)) == {father.id, mother.id}
    assert [
        change.reason for change in _changes(changes, "merge-identity")
    ] == ["child-birth-death-linked"]
    withheld = [
        change for change in _changes(changes, "withhold-edge")
        if change.reason == "death-row-origin-corroborated"
    ]
    assert len(withheld) == 1, [
        (change.action, change.reason, change.person_id) for change in changes
    ]
    assert stranger_mother.id in withheld[0].related_ids
    # The wrong cell never reaches the survivor, and the stranger keeps her
    # node plus the INV-03 note.
    assert stranger_mother.id not in set(graph.parents_of(linked.id))
    assert any(
        "different family" in note for note in stranger_mother.notes
    ), stranger_mother.notes


def test_disjoint_death_identity_without_origin_match_does_not_fold():
    """The origin arm is a positive comparison, not a fallback: a disjoint
    parent set with a DIFFERENT stated origin refuses exactly as before."""
    graph = PersonGraph()
    father, mother = _kienholz_couple(graph)
    stranger_mother = _person(
        graph, "Maria", _GRANDMOTHER_SURNAME_B, suffix="stranger", sex="F",
    )
    birth = _person(
        graph, "Katharina", "Kienholz",
        birth_year="25 Feb 1871", birth_place="Neu Arcis",
    )
    death = _person(
        graph, "Katharina", "Kienholz", suffix="death-row",
        death_year="27 Feb 1871", death_place="Other Village",
        death_origin_place="Other Village",
    )
    _edge(graph, father.id, birth.id, "parent-child")
    _edge(graph, mother.id, birth.id, "parent-child")
    _edge(graph, stranger_mother.id, death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "merge-identity") == []
    assert len([
        person for person in graph.people()
        if person.primary_given == "Katharina"
    ]) == 2


def test_two_same_named_infant_deaths_each_fold_onto_their_own_birth(caplog):
    """M094/S02 (the two-Johann shape): each death is inside the 18-year
    window of BOTH births, so the old ``len(matches) != 1`` guard folded
    neither. Same-calendar-year disambiguation pairs each death with its own
    birth -- no death vanishes, and no birth keeps its death identity."""
    graph = PersonGraph()
    father, mother = _kienholz_couple(graph)
    first_birth = _person(
        graph, "Johann", "Kienholz", suffix="1870",
        birth_year="23 Jan 1870", birth_place="Neu Arcis",
    )
    second_birth = _person(
        graph, "Johann", "Kienholz", suffix="1874",
        birth_year="22 Jan 1874", birth_place="Neu Arcis",
    )
    first_death = _person(
        graph, "Johann", "Kienholz", suffix="death-first",
        death_year="28 Jan 1870", death_place="Neu Arcis",
    )
    second_death = _person(
        graph, "Johann", "Kienholz", suffix="death-second",
        death_year="23 Jan 1874", death_place="Neu Arcis",
    )
    for person in (first_birth, second_birth, first_death, second_death):
        _edge(graph, father.id, person.id, "parent-child")
        _edge(graph, mother.id, person.id, "parent-child")

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    johanns = sorted(
        (
            (person.birth_year, person.death_year)
            for person in graph.people()
            if person.primary_given == "Johann"
        ),
        key=lambda pair: pair[0] or "",
    )
    assert johanns == [
        ("22 Jan 1874", "23 Jan 1874"),
        ("23 Jan 1870", "28 Jan 1870"),
    ], johanns
    assert [
        change.reason for change in _changes(changes, "merge-identity")
    ] == ["child-birth-death-linked", "child-birth-death-linked"]
    # The slice's ledger contract: one name-free line per fold, ids/years only.
    ledger = [
        record.getMessage()
        for record in caplog.records
        if "[family-consistency]" in record.getMessage()
    ]
    fold_lines = [
        line for line in ledger
        if "action=merge-identity" in line
        and "reason=child-birth-death-linked" in line
    ]
    assert len(fold_lines) == 2, fold_lines
    for line in fold_lines:
        assert "person=P" in line
        assert "Johann" not in line and "Kienholz" not in line
        assert "Neu Arcis" not in line and "http" not in line.lower()


def test_cross_year_infant_folds_when_a_second_named_death_has_another_father():
    """M094/S04 cross-year arm (the measured real-corpus shape).

    The birth identity is 14 months older than its death (b. 31 Aug 1866 /
    d. 20 Oct 1867), and a SECOND same-named death three years later belongs
    to another household -- its mother cell is a different woman, which is
    why its recorded father is a different man. Both deaths sit inside the
    birth's 18-year window and both corroborate it through the origin
    channel, so the same-calendar-year disambiguation finds nothing and used
    to leave the whole pair split. The death row's own ``Father`` cell
    decides instead: exactly one admitted death names the birth's father and
    that death claims no other birth, so the pair folds and the other
    household's death stays its own person."""
    graph = PersonGraph()
    grandfather = _person(
        graph, "Peter", "Kienholz", suffix="1809", sex="M",
        birth_year="1809", birth_place="Poland",
    )
    grandmother = _person(
        graph, "Rosine", _GRANDMOTHER_SURNAME_B, suffix="1810", sex="F",
        birth_year="1810", birth_place="Poland",
    )
    father, mother = _kienholz_couple(graph)
    other_father = _person(
        graph, "Gottlieb", "Kienholz", suffix="1835", sex="M",
    )
    birth = _person(
        graph, "Christina", "Kienholz",
        birth_year="31 Aug 1866", birth_place="Neu Arcis",
    )
    # The infant's death row: its parent cells resolved to the grandparent
    # couple (the register's grandmother-as-mother cell), its origin column
    # names the village.
    death = _person(
        graph, "Christina", "Kienholz", suffix="1867",
        death_year="20 Oct 1867", death_place="Neu Arcis",
        death_origin_place="Neu Arcis",
    )
    # A same-named death of a DIFFERENT household, also origin-corroborated.
    stranger_death = _person(
        graph, "Christiana", "Kienholz", suffix="1878",
        death_year="3 Sep 1878", death_place="Neu Arcis",
        death_origin_place="Neu Arcis",
    )
    _edge(graph, grandfather.id, father.id, "parent-child")
    _edge(graph, grandmother.id, father.id, "parent-child")
    _edge(graph, father.id, birth.id, "parent-child")
    _edge(graph, mother.id, birth.id, "parent-child")
    _edge(graph, grandfather.id, death.id, "parent-child")
    _edge(graph, grandmother.id, death.id, "parent-child")
    _edge(graph, other_father.id, stranger_death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    christinas = _christinas(graph)
    assert len(christinas) == 1, [
        (person.id, person.birth_year, person.death_year) for person in christinas
    ]
    linked = christinas[0]
    assert linked.birth_year == "31 Aug 1866"
    assert linked.death_year == "20 Oct 1867"
    # The survivor keeps ONLY the birth record's couple: the grandparent
    # cells the death row carried are withheld, not grafted on.
    assert set(graph.parents_of(linked.id)) == {father.id, mother.id}
    assert [
        change.reason for change in _changes(changes, "merge-identity")
    ] == ["child-birth-death-linked"]
    # The other household's death is still its own person.
    stranger = graph.get_person(stranger_death.id)
    assert stranger is not None
    assert stranger.birth_year is None
    assert stranger.death_year == "3 Sep 1878"


def test_two_cross_year_deaths_naming_the_same_father_stay_separate():
    """The cross-year arm is an ambiguity REFUSAL, not a guess: two admitted
    deaths that both name the birth's father are exactly R099's
    two-distinct-death-events signal, so neither folds."""
    graph = PersonGraph()
    father, mother = _kienholz_couple(graph)
    birth = _person(
        graph, "Christina", "Kienholz",
        birth_year="31 Aug 1866", birth_place="Neu Arcis",
    )
    first_death = _person(
        graph, "Christina", "Kienholz", suffix="1867",
        death_year="20 Oct 1867", death_place="Neu Arcis",
        death_origin_place="Neu Arcis",
    )
    second_death = _person(
        graph, "Christina", "Kienholz", suffix="1869",
        death_year="2 Feb 1869", death_place="Neu Arcis",
        death_origin_place="Neu Arcis",
    )
    for person in (birth, first_death, second_death):
        _edge(graph, father.id, person.id, "parent-child")
        _edge(graph, mother.id, person.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    death_years = sorted(
        person.death_year for person in _christinas(graph) if person.death_year
    )
    assert len(death_years) == 2, death_years
    assert _changes(changes, "merge-identity") == []


def test_cross_year_death_claimed_by_two_births_is_not_guessed():
    """Mutuality: the cross-year death is inside the window of TWO
    same-named births, so the father cell alone cannot place it. The
    same-calendar-year birth keeps its own death; the other birth stays a
    birth-only person rather than absorbing a death it cannot be shown to
    own."""
    graph = PersonGraph()
    grandfather = _person(
        graph, "Peter", "Kienholz", suffix="1809", sex="M",
    )
    grandmother = _person(
        graph, "Rosine", _GRANDMOTHER_SURNAME_B, suffix="1810", sex="F",
    )
    father, mother = _kienholz_couple(graph)
    other_father = _person(
        graph, "Gottlieb", "Kienholz", suffix="1835", sex="M",
    )
    older_birth = _person(
        graph, "Christina", "Kienholz", suffix="1866",
        birth_year="31 Aug 1866", birth_place="Neu Arcis",
    )
    same_year_birth = _person(
        graph, "Christina", "Kienholz", suffix="1867",
        birth_year="1 Jan 1867", birth_place="Neu Arcis",
    )
    death = _person(
        graph, "Christina", "Kienholz", suffix="death",
        death_year="20 Oct 1867", death_place="Neu Arcis",
        death_origin_place="Neu Arcis",
    )
    stranger_death = _person(
        graph, "Christiana", "Kienholz", suffix="1868",
        death_year="4 Apr 1868", death_place="Neu Arcis",
        death_origin_place="Neu Arcis",
    )
    _edge(graph, grandfather.id, father.id, "parent-child")
    _edge(graph, grandmother.id, father.id, "parent-child")
    for person in (older_birth, same_year_birth):
        _edge(graph, father.id, person.id, "parent-child")
        _edge(graph, mother.id, person.id, "parent-child")
    _edge(graph, grandfather.id, death.id, "parent-child")
    _edge(graph, grandmother.id, death.id, "parent-child")
    _edge(graph, other_father.id, stranger_death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    older = graph.get_person(older_birth.id)
    same_year = graph.get_person(same_year_birth.id)
    assert older is not None and older.death_year is None, (
        older.birth_year, older.death_year,
    )
    assert same_year is not None and same_year.death_year == "20 Oct 1867"
    assert [
        change.reason for change in _changes(changes, "merge-identity")
    ] == ["child-birth-death-linked"]


def test_cross_year_death_naming_another_father_does_not_fold(caplog):
    """The cross-year arm is a POSITIVE comparison: when no admitted death
    names the birth's father, the pair stays two people -- the origin channel
    alone (the village every family shares) is not a fold decision. The
    refusal is observable: one name-free ``fold-skip`` ledger line carries the
    reason code, the person id and the candidate count only (INV-05)."""
    graph = PersonGraph()
    father, mother = _kienholz_couple(graph)
    other_father = _person(
        graph, "Gottlieb", "Kienholz", suffix="1835", sex="M",
    )
    birth = _person(
        graph, "Christina", "Kienholz",
        birth_year="31 Aug 1866", birth_place="Neu Arcis",
    )
    first_death = _person(
        graph, "Christina", "Kienholz", suffix="1867",
        death_year="20 Oct 1867", death_place="Neu Arcis",
        death_origin_place="Neu Arcis",
    )
    second_death = _person(
        graph, "Christiana", "Kienholz", suffix="1868",
        death_year="4 Apr 1868", death_place="Neu Arcis",
        death_origin_place="Neu Arcis",
    )
    _edge(graph, father.id, birth.id, "parent-child")
    _edge(graph, mother.id, birth.id, "parent-child")
    _edge(graph, other_father.id, first_death.id, "parent-child")
    _edge(graph, other_father.id, second_death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _changes(changes, "merge-identity") == []
    christinas = _christinas(graph)
    assert len(christinas) == 2, [
        (person.id, person.birth_year, person.death_year)
        for person in christinas
    ]
    survivor = graph.get_person(birth.id)
    assert survivor is not None
    assert survivor.birth_year == "31 Aug 1866"
    assert survivor.death_year is None
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph.reconcile_family_consistency(_VARIANTS, _LOG)
    skip_lines = [
        record.getMessage()
        for record in caplog.records
        if "action=fold-skip" in record.getMessage()
    ]
    assert skip_lines, [record.getMessage() for record in caplog.records]
    for line in skip_lines:
        assert "reason=cross-year-ambiguous" in line
        assert "person=P" in line
        assert "Christina" not in line and "Kienholz" not in line
        assert "Neu Arcis" not in line and "http" not in line.lower()


def test_death_identity_with_a_different_father_still_refuses():
    """The widening is name-free and parent-id keyed only: a death identity
    whose father is a genuinely different recorded person (and whose other
    cell is the shared mother) is not the birth identity's death."""
    graph = PersonGraph()
    father, mother = _kienholz_couple(graph)
    other_father = _person(graph, "Gottlieb", "Kienholz", suffix="1840", sex="M")
    birth = _person(
        graph, "Christina", "Kienholz",
        birth_year="31 Aug 1866", birth_place="Neu Arcis",
    )
    death = _person(
        graph, "Christina", "Kienholz", suffix="1867",
        death_year="20 Oct 1867", death_place="Neu Arcis",
    )
    _edge(graph, father.id, birth.id, "parent-child")
    _edge(graph, mother.id, birth.id, "parent-child")
    _edge(graph, other_father.id, death.id, "parent-child")
    _edge(graph, mother.id, death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    christinas = _christinas(graph)
    assert len(christinas) == 2, [
        (person.id, person.birth_year, person.death_year) for person in christinas
    ]
    assert _changes(changes, "merge-identity") == []


def test_father_only_death_before_the_birth_still_refuses():
    """The subset arm never overrides the M081/S02 day guard: a father-only
    death identity dated earlier in the birth's own calendar year is a
    lifespan data error, so the two nodes stay separate."""
    graph = PersonGraph()
    father, mother = _kienholz_couple(graph)
    birth = _person(
        graph, "Katharina", "Kienholz",
        birth_year="25 Feb 1871", birth_place="Neu Arcis",
    )
    death = _person(
        graph, "Katharina", "Kienholz", suffix="1871",
        death_year="20 Feb 1871", death_place="Neu Arcis",
    )
    _edge(graph, father.id, birth.id, "parent-child")
    _edge(graph, mother.id, birth.id, "parent-child")
    _edge(graph, father.id, death.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    katharinas = [
        person for person in graph.people()
        if person.primary_given == "Katharina"
    ]
    assert len(katharinas) == 2, [
        (person.id, person.birth_year, person.death_year)
        for person in katharinas
    ]
    assert _changes(changes, "merge-identity") == []


# ---------------------------------------------------------------------------
# 5. A parent death before the child's birth rejects the edge, not the person
# ---------------------------------------------------------------------------

def test_parent_death_before_child_birth_withholds_edge_and_keeps_people(caplog):
    graph = PersonGraph()
    parent = _person(
        graph, "Peter", "Kienholz", suffix="1809",
        birth_year="15 May 1809", birth_place="Sarata",
        death_year="28 Dec 1864", death_place="Sarata", sex="M",
    )
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="12 Mar 1868")
    _edge(graph, parent.id, child.id, "parent-child")

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, parent.id, child.id, "parent-child")
    assert parent.id in {person.id for person in graph.people()}
    assert child.id in {person.id for person in graph.people()}
    withheld = _changes(changes, "withhold-edge")
    assert len(withheld) == 1
    assert withheld[0].person_id == child.id
    assert any(
        note.startswith("Family consistency pass withheld the parent-child edge")
        for note in child.notes
    )


def test_contested_parent_death_keeps_the_child_edge():
    """M081/S02: when the parent's own statements record two distinct death
    years (1864 and 1973), the derived winner is an arbitrary choice and no
    edge is rejected on it -- both people and the edge survive, and the
    disagreement stays visible rather than being merged (INV-02/INV-03)."""
    graph = PersonGraph()
    parent = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis", sex="M",
        death_year="28 Dec 1864", death_place="Neu Arcis",
    )
    # A second, distinct stated death year for the same identity: the
    # plurality policy keeps the first as the derived value but records both
    # statements and the disagreement note.
    graph.merge_person_attrs(parent.id, death_year="1973")
    parent = next(p for p in graph.people() if p.id == parent.id)
    child = _person(
        graph, "Christiana", "Kienholz", birth_year="23 Jun 1879",
    )
    _edge(graph, parent.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_edge(graph, parent.id, child.id, "parent-child")
    assert parent.id in {person.id for person in graph.people()}
    assert child.id in {person.id for person in graph.people()}
    assert not any(
        change.action == "withhold-edge"
        and change.reason == "parent-death-before-child-birth"
        for change in changes
    )
    years = sorted(
        statement.value for statement in parent.statements_for("death_year")
    )
    assert years == ["1973", "28 Dec 1864"], years
    assert parent.death_year == "28 Dec 1864"
    assert any(
        note.startswith("Sources disagree on death year") for note in parent.notes
    )


def test_uncontested_early_death_still_withholds_edge():
    """The contested-death guard narrows the withhold pass, it does not
    disable it: a single, uncontested death that precedes the child's birth
    still rejects the edge (INV-03) and records the existing ledger reason."""
    graph = PersonGraph()
    parent = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis", sex="M",
        death_year="28 Dec 1864", death_place="Neu Arcis",
    )
    child = _person(
        graph, "Christiana", "Kienholz", birth_year="23 Jun 1879",
    )
    _edge(graph, parent.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, parent.id, child.id, "parent-child")
    assert parent.id in {person.id for person in graph.people()}
    assert child.id in {person.id for person in graph.people()}
    withheld = [
        change for change in _changes(changes, "withhold-edge")
        if change.reason == "parent-death-before-child-birth"
    ]
    assert len(withheld) == 1
    assert withheld[0].person_id == child.id
    assert parent.id in withheld[0].related_ids
    assert any(
        note.startswith("Family consistency pass withheld the parent-child edge")
        for note in child.notes
    )
    assert any(
        note.startswith("Family consistency pass withheld the parent-child edge")
        for note in parent.notes
    )


def test_contested_death_does_not_suppress_the_birth_gap_arm():
    """The guard is narrow: it suppresses only the parent-died-before-child-
    birth arm. A contested death year on an edge that also states an
    impossible birth gap still withholds -- the gap arithmetic does not
    depend on which death value won."""
    graph = PersonGraph()
    parent = _person(
        graph, "Peter", "Kienholz", suffix="1800",
        birth_year="15 May 1800", birth_place="Neu Arcis", sex="M",
        death_year="1901", death_place="Neu Arcis",
    )
    graph.merge_person_attrs(parent.id, death_year="1973")
    parent = next(p for p in graph.people() if p.id == parent.id)
    child = _person(
        graph, "Christiana", "Kienholz", birth_year="23 Jun 1900",
    )
    _edge(graph, parent.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, parent.id, child.id, "parent-child")
    withheld = [
        change for change in _changes(changes, "withhold-edge")
        if change.reason == "parent-death-before-child-birth"
    ]
    assert len(withheld) == 1
    assert withheld[0].person_id == child.id
    assert parent.id in {person.id for person in graph.people()}
    assert child.id in {person.id for person in graph.people()}


def test_contested_death_both_years_before_child_withholds_edge():
    """A contest that cannot flip the verdict is not a contest for this
    child: when BOTH stated death years precede the child's birth, the child
    is impossible under every reading, so the edge is withheld exactly like
    an uncontested early death (M081/S02 refinement)."""
    graph = PersonGraph()
    parent = _person(
        graph, "Peter", "Kienholz", suffix="1876",
        birth_year="22 Feb 1876", birth_place="Neu Arcis", sex="M",
        death_year="27 Sep 1934", death_place="Neu Arcis",
    )
    graph.merge_person_attrs(parent.id, death_year="9 Jan 1925")
    parent = next(p for p in graph.people() if p.id == parent.id)
    child = _person(
        graph, "Michael", "Kienholz", birth_year="21 Jun 1938",
    )
    _edge(graph, parent.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, parent.id, child.id, "parent-child")
    assert parent.id in {person.id for person in graph.people()}
    assert child.id in {person.id for person in graph.people()}
    withheld = [
        change for change in _changes(changes, "withhold-edge")
        if change.reason == "parent-death-before-child-birth"
    ]
    assert len(withheld) == 1
    assert withheld[0].person_id == child.id
    assert parent.id in withheld[0].related_ids
    # Both contested years survive (INV-02), but no longer excuse the edge.
    assert sorted(
        statement.value for statement in parent.statements_for("death_year")
    ) == ["27 Sep 1934", "9 Jan 1925"]
    assert any(
        note.startswith("Family consistency pass withheld the parent-child edge")
        for note in child.notes
    )


def test_contested_death_suppression_keeps_the_ledger_name_free(caplog):
    """The guard SUPPRESSES a withhold, so it emits no correction line --
    matching the grandmother gate's 'missing data is not a contradiction'
    silence. Anything the pass does log stays ids/years only (INV-05)."""
    graph = PersonGraph()
    parent = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis", sex="M",
        death_year="28 Dec 1864", death_place="Neu Arcis",
    )
    graph.merge_person_attrs(parent.id, death_year="1973")
    parent = next(p for p in graph.people() if p.id == parent.id)
    child = _person(
        graph, "Christiana", "Kienholz", birth_year="23 Jun 1879",
    )
    _edge(graph, parent.id, child.id, "parent-child")

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not any(
        change.reason == "parent-death-before-child-birth" for change in changes
    )
    ledger = [
        record.getMessage()
        for record in caplog.records
        if "[family-consistency]" in record.getMessage()
    ]
    assert not any(
        "reason=parent-death-before-child-birth" in line for line in ledger
    )
    for line in ledger:
        assert "Peter" not in line and "Kienholz" not in line
        assert "Christiana" not in line
        assert "Neu Arcis" not in line and "http" not in line.lower()


# ---------------------------------------------------------------------------
# 5b. A lone death contradicted by the person's own dated family (M081/S03)
# ---------------------------------------------------------------------------

def _family_with_one_death(graph: PersonGraph, child_docs: list[str]):
    """The measured shape: one stated death, N dated children, one document
    each. ``child_docs`` maps a child to the document its birth came from, so
    the caller controls the independence condition."""
    child_given_names = ["Gottlieb", "Wilhelm", "Friedrich", "Johann"]
    parent = _sourced_person(
        graph, "Peter", "Kienholz",
        documents={"death_year": _DOC_DEATH},
        birth_year="15 May 1844", death_year="28 Dec 1864",
    )
    children = []
    for index, document_url in enumerate(child_docs):
        child = _person(graph, child_given_names[index], "Kienholz")
        graph.merge_person_attrs(
            child.id,
            fact_sources={"birth_year": _source(document_url)},
            birth_year=f"1 Jan {1866 + index * 3}",
        )
        _edge(graph, parent.id, child.id, "parent-child")
        children.append(graph.get_person(child.id))
    return parent, children


def test_lone_death_contradicted_by_dated_children_across_documents_is_withdrawn():
    """A single stated death that several dated children -- each restated by a
    different document -- prove false is withheld, and the children keep their
    edges to the parent (INV-03 rejects the fact, not the people).

    The measured corpus shape: one death row says the father died in 1864,
    while nine children born 1865-1881 cite the birth registers that make that
    death impossible for this identity."""
    graph = PersonGraph()
    parent, children = _family_with_one_death(graph, [_DOC_A, _DOC_B, _DOC_C])

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert parent.death_year is None
    assert parent.statements_for("death_year") == []
    for child in children:
        assert _has_edge(graph, parent.id, child.id, "parent-child")
    withdrawn = _changes(changes, "withhold-death")
    assert len(withdrawn) == 1
    assert withdrawn[0].reason == "contradicted-by-dated-children"
    assert withdrawn[0].person_id == parent.id
    assert not _changes(changes, "withhold-edge")
    assert any(
        "stated death" in note and "1864" in note for note in parent.notes
    )


def test_single_dated_child_does_not_withdraw_the_death():
    """One child born after the death is a date error, not a contradiction:
    the existing INV-03 edge withhold still applies and the death stays."""
    graph = PersonGraph()
    parent, children = _family_with_one_death(graph, [_DOC_A])

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert parent.death_year == "28 Dec 1864"
    assert not _has_edge(graph, parent.id, children[0].id, "parent-child")
    assert not _changes(changes, "withhold-death")
    assert _changes(changes, "withhold-edge")


def test_children_from_one_document_do_not_withdraw_the_death():
    """Two children are still one document's claim; the death wins the
    contradiction until independent documents agree the father lived."""
    graph = PersonGraph()
    parent, children = _family_with_one_death(graph, [_DOC_A, _DOC_A])

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert parent.death_year == "28 Dec 1864"
    for child in children:
        assert not _has_edge(graph, parent.id, child.id, "parent-child")
    assert not _changes(changes, "withhold-death")


def test_corroborated_death_is_not_withdrawn():
    """Two documents stating the same death corroborate it; dated children
    cannot outvote a machine-verified death by count alone."""
    graph = PersonGraph()
    parent = _sourced_person(
        graph, "Peter", "Kienholz",
        documents={"death_year": _DOC_DEATH},
        birth_year="15 May 1844", death_year="28 Dec 1864",
    )
    graph.merge_person_attrs(
        parent.id,
        fact_sources={"death_year": _source(_DOC_A)},
        death_year="28 Dec 1864",
    )
    parent = graph.get_person(parent.id)
    assert len(parent.statements_for("death_year")) == 2

    child = _person(graph, "Gottlieb", "Kienholz")
    graph.merge_person_attrs(
        child.id,
        fact_sources={"birth_year": _source(_DOC_B)},
        birth_year="1 Jan 1866",
    )
    child = graph.get_person(child.id)
    _edge(graph, parent.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert parent.death_year == "28 Dec 1864"
    assert not _has_edge(graph, parent.id, child.id, "parent-child")
    assert not _changes(changes, "withhold-death")


def test_death_withdrawal_is_order_independent():
    """The decision is a fact about the final graph, not about which edge the
    pass happened to visit first: reversing the children's arrival order
    produces the same death withdrawal and the same surviving edges."""
    graphs = []
    for order in ([_DOC_A, _DOC_B, _DOC_C], [_DOC_C, _DOC_B, _DOC_A]):
        graph = PersonGraph()
        parent, children = _family_with_one_death(graph, order)
        graphs.append((graph, parent, children))

    for graph, parent, children in graphs:
        changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)
        assert parent.death_year is None
        assert len(_changes(changes, "withhold-death")) == 1
        for child in children:
            assert _has_edge(graph, parent.id, child.id, "parent-child")


def _deferred_child_claim(
    graph: PersonGraph, parent, given: str,
    document_url: str, birth_year: str,
):
    """Record one refused parent-child claim exactly as the crawl does when
    the parent's then-recorded death precedes the child's birth.

    The child carries the birth statement and the INV-03 refusal note; the
    exact edge (endpoints, document, evidence) goes into the deferred store,
    so the post-crawl pass can reconsider it without re-deriving an identity
    from the display name."""
    child = _sourced_person(
        graph, given, "Kienholz",
        documents={"birth_year": document_url}, birth_year=birth_year,
    )
    note = (
        f"Not linked as parent-child to {parent.display_name()}: parent died "
        "5y before child's birth (max plausible posthumous birth: 1y) "
        f"(pattern family_sheet_parent_child_fact, source {document_url})"
    )
    graph.merge_person_attrs(child.id, notes=[note])
    graph.defer_parent_child_claim(
        Relationship(
            type="parent-child",
            person_a=parent.id,
            person_b=child.id,
            confidence=0.85,
            evidence=Evidence(
                document_url=document_url,
                search_name="synthetic row",
                category="",
                snippet_text="synthetic row",
                pattern_name="family_sheet_parent_child_fact",
            ),
        ),
        note,
    )
    return child, note


def test_deferred_claim_is_restored_after_the_death_is_withdrawn():
    """M081/S03: a child edge the crawl refused only because the parent's
    then-recorded death preceded the birth is re-added once the retraction
    removes that death -- the order-dependence fix -- and the INV-03 refusal
    note goes with it."""
    graph = PersonGraph()
    # Two independently documented children are the evidence that proves the
    # death false; the refused child is the claim the restore re-adds.
    parent, children = _family_with_one_death(graph, [_DOC_A, _DOC_B])
    child, note = _deferred_child_claim(
        graph, parent, "Friedrich", _DOC_C, "1 Jan 1872",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert parent.death_year is None
    for recorded in (*children, child):
        assert _has_edge(graph, parent.id, recorded.id, "parent-child")
    assert note not in child.notes
    restored = _changes(changes, "restore-edge")
    assert len(restored) == 1
    assert restored[0].reason == "deferred-parent-death"
    assert restored[0].person_id == child.id
    assert restored[0].related_ids == (parent.id,)
    # Consumed: a second pass has nothing left to restore.
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []


def test_deferred_claim_survives_a_contested_death_without_retraction():
    """M081/S02's rule composes with the restore: when the parent's death is
    contested (two distinct stated years) there is nothing to retract, but a
    contested value is not a contradiction either, so the refused edge is
    still restored and no chronological withhold fires."""
    graph = PersonGraph()
    parent = _sourced_person(
        graph, "Peter", "Kienholz",
        documents={"death_year": _DOC_DEATH},
        birth_year="15 May 1844", death_year="28 Dec 1864",
    )
    graph.merge_person_attrs(
        parent.id,
        fact_sources={"death_year": _source(_DOC_A)},
        death_year="1973",
    )
    parent = graph.get_person(parent.id)
    child, note = _deferred_child_claim(
        graph, parent, "Gottlieb", _DOC_B, "1 Jan 1869",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert len(parent.statements_for("death_year")) == 2
    assert _has_edge(graph, parent.id, child.id, "parent-child")
    assert note not in child.notes
    assert len(_changes(changes, "restore-edge")) == 1
    assert not _changes(changes, "withhold-edge")
    assert not _changes(changes, "withhold-death")
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []


def test_deferred_claim_stays_refused_when_the_death_survives():
    """The restore asks the same chronology question on the final graph: an
    uncontested death the children do not contradict still rejects the edge,
    and the INV-03 note stays on the child."""
    graph = PersonGraph()
    parent = _sourced_person(
        graph, "Peter", "Kienholz",
        documents={"death_year": _DOC_DEATH},
        birth_year="15 May 1844", death_year="28 Dec 1864",
    )
    # A second document restating the same year corroborates the death, so
    # the retraction must not fire and nothing can make the edge admissible.
    graph.merge_person_attrs(
        parent.id,
        fact_sources={"death_year": _source(_DOC_A)},
        death_year="28 Dec 1864",
    )
    parent = graph.get_person(parent.id)
    child, note = _deferred_child_claim(
        graph, parent, "Gottlieb", _DOC_B, "1 Jan 1869",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert parent.death_year == "28 Dec 1864"
    assert not _has_edge(graph, parent.id, child.id, "parent-child")
    assert note in child.notes
    assert not _changes(changes, "restore-edge")
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []


def test_deferred_claim_stays_refused_when_every_contested_death_precedes_it():
    """The restore's contested-death excuse is only real when a contest could
    flip the verdict: a parent whose two stated death years BOTH precede the
    child is still refused, exactly like an uncontested early death."""
    graph = PersonGraph()
    parent = _sourced_person(
        graph, "Peter", "Kienholz",
        documents={"death_year": _DOC_DEATH},
        birth_year="22 Feb 1876", death_year="27 Sep 1934",
    )
    graph.merge_person_attrs(
        parent.id,
        fact_sources={"death_year": _source(_DOC_A)},
        death_year="9 Jan 1925",
    )
    parent = graph.get_person(parent.id)
    child, note = _deferred_child_claim(
        graph, parent, "Michael", _DOC_B, "21 Jun 1938",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert len(parent.statements_for("death_year")) == 2
    assert not _has_edge(graph, parent.id, child.id, "parent-child")
    assert note in child.notes
    assert not _changes(changes, "restore-edge")
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []


def test_deferred_claim_stays_refused_when_the_child_already_has_two_parents():
    """A death-order question is not a licence to overrule the structural
    gate: when the child already carries two distinct parents, restoring the
    refused third edge is still refused, the note stays, and the claim is
    consumed."""
    graph = PersonGraph()
    parent, children = _family_with_one_death(graph, [_DOC_A, _DOC_B])
    child, note = _deferred_child_claim(
        graph, parent, "Friedrich", _DOC_C, "1 Jan 1872",
    )
    # Two other recorded parents fill the child's parent slots.
    first = _person(graph, "Adam", "Kienholz")
    second = _person(graph, "Eva", "Kienholz")
    _edge(graph, first.id, child.id, "parent-child")
    _edge(graph, second.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    # The death is withdrawn from the independently documented children...
    assert parent.death_year is None
    assert len(_changes(changes, "withhold-death")) == 1
    # ...but this edge is not one of them: three parents stay rejected.
    assert not _has_edge(graph, parent.id, child.id, "parent-child")
    assert note in child.notes
    assert not _changes(changes, "restore-edge")
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []


# ---------------------------------------------------------------------------
# 6. The ledger is name-free and id/year only
# ---------------------------------------------------------------------------

def test_ledger_lines_carry_ids_and_years_but_no_names(caplog):
    graph = PersonGraph()
    father = _person(
        graph, "Peter", "Kienholz", suffix="1809",
        birth_year="15 May 1809", birth_place="Sarata", sex="M",
    )
    son = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis",
        death_year="28 Dec 1864", death_place="Sarata", sex="M",
    )
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="12 Mar 1868")
    _edge(graph, father.id, son.id, "parent-child")
    _edge(graph, son.id, child.id, "parent-child")

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph.reconcile_family_consistency(_VARIANTS, _LOG)

    ledger = [
        record.getMessage()
        for record in caplog.records
        if "[family-consistency]" in record.getMessage()
    ]
    assert ledger, "the pass must record its decisions"
    assert any("action=reassign-death" in line for line in ledger)
    for line in ledger:
        assert "person=P" in line
        assert "Peter" not in line and "Kienholz" not in line
        assert "Sarata" not in line and "http" not in line.lower()
        assert "1864" in line or "death=-" in line


# ---------------------------------------------------------------------------
# 7. The pass reads the shared index, never a relationship scan per person
# ---------------------------------------------------------------------------

def _family_fixture(families: int) -> PersonGraph:
    """A consistent several-generation graph: every family is a couple with
    four dated children, so the reconcile pass has real per-person family
    reads to make and nothing to repair. Synthetic names from the committed
    pool only (INV-05)."""
    graph = PersonGraph()
    for family_index in range(families):
        father = _person(
            graph, f"Given{family_index:03d}", "Kienholz",
            sex="M",
        )
        mother = _person(
            graph, f"Spouse{family_index:03d}", "Kienholz",
            sex="F",
        )
        _edge(graph, father.id, mother.id, "spouse")
        graph.record_marriage(father.id, mother.id, str(1850 + family_index % 40), None)
        for child_index in range(4):
            child = _person(
                graph, f"Child{family_index:03d}{child_index}", "Kienholz",
                birth_year=str(1875 + family_index % 30 + child_index),
            )
            _edge(graph, father.id, child.id, "parent-child")
            _edge(graph, mother.id, child.id, "parent-child")
    return graph


class _WalkCounter:
    """Counts ``relationships()`` generator walks on one graph.

    The pre-M073 shape walked every relationship once per person per helper
    (spouses_of / children_of / parents_of each full-scanned), i.e. O(people)
    or worse walks. The index-backed shape walks once per topology state, so
    the count is a small constant on a graph the pass does not mutate.
    Install it with ``monkeypatch.setattr(graph, "relationships",
    counter._counting)``."""

    def __init__(self, graph: PersonGraph) -> None:
        self.walks = 0
        self._real = graph.relationships

    def _counting(self):
        self.walks += 1
        yield from self._real()


def test_reconcile_answers_family_reads_from_the_index_not_a_scan_per_person(
    monkeypatch,
):
    """M073/S02: every per-person family read inside the reconcile sub-passes
    (spouses_of / children_of / parents_of / _has_family_structure /
    _dated_family_event_years / _edge_count) answers from the shared index,
    so the whole pass walks ``relationships()`` a small constant number of
    times -- not once per person. Measured 3 walks for 180 people; the
    pre-index shape walks 303 (one or more per per-person read), which this
    test's ratio assertion rejects.

    The read count is asserted too, so the walk bound cannot go vacuous by a
    later sub-pass simply ceasing to ask: the pass must make at least one
    family read per person AND stay far below one relationship walk per
    person."""
    graph = _family_fixture(30)
    people = len(list(graph.people()))
    assert people >= 180, people

    reads = {"count": 0}
    for helper_name in (
        "parents_of", "spouses_of", "children_of",
        "_indexed_children_of", "_indexed_spouses_of", "_has_family_structure",
    ):
        real_helper = getattr(graph, helper_name)

        def counting_helper(*args, _real=real_helper, **kwargs):
            reads["count"] += 1
            return _real(*args, **kwargs)

        monkeypatch.setattr(graph, helper_name, counting_helper)

    counter = _WalkCounter(graph)
    monkeypatch.setattr(graph, "relationships", counter._counting)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert changes == [], "the fixture must need no repair for a pure read-cost check"
    assert reads["count"] >= people, (
        f"the pass made only {reads['count']} family reads for {people} people; "
        "this guard is only meaningful while it really asks per person"
    )
    assert counter.walks * 10 < people, (
        f"the reconcile pass walked every relationship {counter.walks} times for "
        f"{people} people and {reads['count']} family reads; the per-person "
        "helpers must read the shared family index instead of scanning "
        "relationships() per person"
    )


# ---------------------------------------------------------------------------
# 8. The marriage-year projection is built once per marriage state
# ---------------------------------------------------------------------------

class _MarriageScanCounter(dict):
    """A ``_marriages`` mapping that counts how often the year projection
    iterates it (``items()`` is the only iteration the projection does)."""

    scans = 0

    def items(self):  # noqa: D401 - dict override, not a public API
        type(self).scans += 1
        return super().items()


def _count_marriage_scans(graph: PersonGraph) -> None:
    type_ = _MarriageScanCounter
    type_.scans = 0
    graph._marriages = type_(graph._marriages)
    graph._marriage_years_version = None


def test_marriage_year_projection_is_built_once_for_the_whole_pass():
    """``_recorded_marriage_years_by_person`` used to rebuild the whole
    {person: years} map on every call, and the reconcile sub-passes call the
    projections per person / per candidate -- O(candidates x marriages). The
    memo keyed on ``_marriage_version`` makes one build serve every read
    until a union actually changes."""
    graph = _family_fixture(12)
    _count_marriage_scans(graph)

    for person in list(graph.people()):
        graph._dated_family_event_years(person.id)
        graph._plausible_family_event_years(person.id, 1800)
        graph._dated_marriage_years(person.id)

    assert _MarriageScanCounter.scans == 1, (
        f"the marriage-year projection scanned _marriages "
        f"{_MarriageScanCounter.scans} times for {len(list(graph.people()))} "
        "people; it must build once per marriage state"
    )

    # A new recorded union changes the state: exactly one rebuild follows,
    # and the new year is visible. Use two people who record no union yet, so
    # the write lands on a fresh key instead of merging into an existing one.
    first = _person(graph, "Newly", "Kienholz", sex="M")
    second = _person(graph, "Betrothed", "Kienholz", sex="F")
    graph.record_marriage(first.id, second.id, "1899", None)
    assert 1899 in graph._dated_marriage_years(first.id)
    assert _MarriageScanCounter.scans == 2


def test_marriage_year_projection_follows_a_moved_union():
    """``_move_marriage`` re-keys a union without touching an edge, so the
    projection cannot be keyed on ``_topology_version``: the moved year must
    leave the old endpoint and appear on the new one immediately."""
    graph = PersonGraph()
    old = _person(graph, "Peter", "Kienholz", suffix="1844", sex="M")
    new = _person(graph, "Peter", "Kienholz", suffix="1860", sex="M")
    spouse = _person(graph, "Rosine", "Quellmoor", suffix="wife", sex="F")
    graph.record_marriage(old.id, spouse.id, "1850", None)
    # Prime the memo while the union still names the old endpoint.
    assert graph._dated_marriage_years(old.id) == [1850]

    graph._move_marriage(old.id, new.id, spouse.id)

    assert graph._dated_marriage_years(new.id) == [1850]
    assert graph._dated_marriage_years(old.id) == []


def test_marriage_year_projection_follows_a_merge():
    """A duplicate carrying a recorded union merges into its keeper; the
    projection primed before the merge must not keep the year on the removed
    identity or hide it from the keeper."""
    graph = PersonGraph()
    keeper = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis", sex="M",
    )
    duplicate = _person(graph, "Peter", "Kienholz", suffix="duplicate")
    wife = _person(graph, "Rosine", "Quellmoor", suffix="wife", sex="F")
    _edge(graph, keeper.id, wife.id, "spouse")
    _edge(graph, duplicate.id, wife.id, "spouse")
    graph.record_marriage(duplicate.id, wife.id, "1870", None)
    # Prime the memo on the duplicate's union before the pass merges it.
    assert graph._dated_marriage_years(duplicate.id) == [1870]

    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert duplicate.id not in {person.id for person in graph.people()}
    assert graph._dated_marriage_years(keeper.id) == [1870]


# ---------------------------------------------------------------------------
# 9. A death row naming the grandmother as the mother loses that edge (M081/S01)
# ---------------------------------------------------------------------------

# The curated Zebt/Sept fold (M081/S01). One literal per line, per the house
# fixture shape (INV-05): never row-shaped, never beside a given name.
_GRANDMOTHER_SURNAME_A = "Zebt"
_GRANDMOTHER_SURNAME_B = "Sept"


def test_grandmother_named_as_mother_withholds_that_edge_and_keeps_people():
    """The document-order-independent half of the register grandmother gate.

    A death register row that names the father's own mother as the child's
    mother is only recognisable once both edges exist. With the father's
    parent already recorded, the stated "mother" IS the grandmother node, so
    the pass withholds her edge to the child and keeps both people (INV-03).
    """
    graph = PersonGraph()
    grandmother = _person(
        graph, "Rosine", _GRANDMOTHER_SURNAME_B,
        birth_year="1 Jan 1820", birth_place="Neu Arcis", sex="F",
    )
    father = _person(
        graph, "Peter", "Kienholz", suffix="1844",
        birth_year="15 May 1844", birth_place="Neu Arcis", sex="M",
    )
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="12 Mar 1868")
    _edge(graph, grandmother.id, father.id, "parent-child")
    _edge(graph, father.id, child.id, "parent-child")
    _edge(graph, grandmother.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, grandmother.id, child.id, "parent-child")
    assert _has_edge(graph, father.id, child.id, "parent-child")
    ids = {person.id for person in graph.people()}
    assert grandmother.id in ids
    assert child.id in ids
    withheld = [
        change for change in _changes(changes, "withhold-edge")
        if change.reason == "grandmother-as-mother"
    ]
    assert len(withheld) == 1
    assert withheld[0].person_id == child.id
    assert grandmother.id in withheld[0].related_ids
    notes = " ".join(child.notes) + " " + " ".join(grandmother.notes)
    assert "grandmother" in notes
    assert "recorded mother" in notes


def test_grandmother_match_uses_the_curated_surname_fold_not_spelling():
    """The stated mother's surname is written one way in the family sheet and
    another in the register (the Zebt/Sept pair). The pass compares
    ``person_identity_key`` -- the curated variant table is the one sanctioned
    fold (INV-02) -- so the two spellings still match the grandmother, while a
    different given name never does.
    """
    graph = PersonGraph()
    grandmother = _person(
        graph, "Rosine", _GRANDMOTHER_SURNAME_B, sex="F",
    )
    father = _person(graph, "Peter", "Kienholz", suffix="1844", sex="M")
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="1868")
    # A separate identity for the register's spelling of the same woman: the
    # graph can hold it as an over-split (MEM119), and the variant fold is
    # what lets the pass still recognise her.
    stated_mother = _person(
        graph, "Rosine", _GRANDMOTHER_SURNAME_A, suffix="register", sex="F",
    )
    _edge(graph, grandmother.id, father.id, "parent-child")
    _edge(graph, father.id, child.id, "parent-child")
    _edge(graph, stated_mother.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, stated_mother.id, child.id, "parent-child")
    assert stated_mother.id in {person.id for person in graph.people()}
    withheld = [
        change for change in _changes(changes, "withhold-edge")
        if change.reason == "grandmother-as-mother"
    ]
    assert len(withheld) == 1
    assert withheld[0].person_id == child.id
    assert stated_mother.id in withheld[0].related_ids


def test_unrelated_wife_is_not_mistaken_for_the_grandmother():
    """A mother whose identity key differs from every recorded parent of the
    father keeps her edge: missing or different data is not a contradiction
    (the negative half of the name-keyed gate)."""
    graph = PersonGraph()
    grandmother = _person(graph, "Rosine", _GRANDMOTHER_SURNAME_B, sex="F")
    father = _person(graph, "Peter", "Kienholz", suffix="1844", sex="M")
    mother = _person(graph, "Katharina", "Quellmoor", sex="F")
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="1868")
    _edge(graph, grandmother.id, father.id, "parent-child")
    _edge(graph, father.id, child.id, "parent-child")
    _edge(graph, mother.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_edge(graph, mother.id, child.id, "parent-child")
    assert not any(
        change.reason == "grandmother-as-mother" for change in changes
    )


def test_grandmother_gate_is_idempotent_and_leaves_missing_data_alone():
    """A second reconcile call finds nothing (the survivor leaves one parent),
    and shapes outside the pass's contract -- a third recorded parent, or a
    parent of unrecorded sex -- are left to the duplicate predicate rather
    than guessed at (INV-02/INV-03)."""
    graph = PersonGraph()
    grandmother = _person(graph, "Rosine", _GRANDMOTHER_SURNAME_B, sex="F")
    father = _person(graph, "Peter", "Kienholz", suffix="1844", sex="M")
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="1868")
    _edge(graph, grandmother.id, father.id, "parent-child")
    _edge(graph, father.id, child.id, "parent-child")
    _edge(graph, grandmother.id, child.id, "parent-child")

    first = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    second = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_edge(graph, grandmother.id, child.id, "parent-child")
    assert not any(
        change.reason == "grandmother-as-mother" for change in second
    ), "a re-run must not re-record the same withhold"
    assert len([c for c in first if c.reason == "grandmother-as-mother"]) == 1
    assert grandmother.id in {person.id for person in graph.people()}

    # A third recorded parent: over MAX_PARENTS_PER_CHILD, an identity question
    # for the duplicate predicate -- the grandmother pass must not touch it.
    other = _person(graph, "Katharina", "Quellmoor", suffix="third", sex="F")
    wider_child = _person(graph, "Christina", "Kienholz", birth_year="1870")
    _edge(graph, father.id, wider_child.id, "parent-child")
    _edge(graph, other.id, wider_child.id, "parent-child")
    _edge(graph, grandmother.id, wider_child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not any(
        change.reason == "grandmother-as-mother" for change in changes
    )
    assert _has_edge(graph, grandmother.id, wider_child.id, "parent-child")


def test_grandmother_gate_skips_a_parent_with_unrecorded_sex():
    """Sex is only ever a stated row label (D-14): without one the pair is
    missing data, not the grandmother contradiction, so the edge stands."""
    graph = PersonGraph()
    grandmother = _person(graph, "Rosine", _GRANDMOTHER_SURNAME_B, sex="F")
    father = _person(graph, "Peter", "Kienholz", suffix="1844", sex="M")
    # No ``sex`` attr: the register row labelled no parent cell.
    unstated = _person(graph, "Rosine", _GRANDMOTHER_SURNAME_A, suffix="unstated")
    child = _person(graph, "Gottlieb", "Kienholz", birth_year="1868")
    _edge(graph, grandmother.id, father.id, "parent-child")
    _edge(graph, father.id, child.id, "parent-child")
    _edge(graph, unstated.id, child.id, "parent-child")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_edge(graph, unstated.id, child.id, "parent-child")
    assert not any(
        change.reason == "grandmother-as-mother" for change in changes
    )
