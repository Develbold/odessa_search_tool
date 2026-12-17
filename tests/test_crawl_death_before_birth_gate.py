"""Crawl-level acceptance pins for the death-before-birth chronology gate
(M094/S03 T02, R167).

The review-path pins live in ``tests/test_candidate_application.py`` (T01);
this file pins the PRIMARY document path. The F5 shape (R167) is a
death-register row that states a father's death in 1864 while family-sheet
/ register rows give him children born 1865-1881. Those children link to
their father through the crawl's parent-child admission, which runs
``sanity.check_parent_child`` and -- for the death arm specifically -- keeps
the refused claim via ``graph.defer_parent_child_claim`` so a later document
that disproves the death can retract it (M081/S03).

Every test drives the real engine seam -- ``crawl.process_search_hit`` with
``queue=None``, the same queue-less replay pattern as
``tests/test_crawl_impossible_parent_child.py`` -- so extraction, identity
resolution, the sanity gate and the graph mutations are the production
code, not a mock. Names come only from the committed synthetic pool
(INV-05).

Pinned shapes:

* (1) a parent carrying a dated death whose children state later births:
  each child's father edge is withheld with the death-before-birth reason,
  the INV-03 note names the measured posthumous gap on the child, and the
  mother's edge (no dated death) is unaffected -- the F5 shape;
* (2) the deferred claim is NOT restored when no later document disproves
  the death (the death survives reconciliation and the refused edges stay
  refused, with the claims consumed);
* (3) a correctly-attributed dated death on a DIFFERENT same-named identity
  (the S01 elder/younger split) does not withhold the younger father's
  children -- the gate fires only when the dated death lands on the parent;
* (4) a missing death year stays silent (edges kept);
* (5) a context-only death remark (K001: ``death_context`` is never merged
  into ``death_year``) stays silent (edges kept).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl, sanity
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_death_before_birth_gate")
_VARIANTS = load_variant_table()

_URL_BASE = "https://example.invalid/"

# Synthetic-pool names only (INV-05).
_SURNAME = "Steinmark"
_FATHER = "Peter"
_MOTHER = "Anna"
_MOTHER_SURNAME = "Quellmoor"
_YOUNGER_MOTHER = "Rosine"
_CHILDREN = (
    ("Gottlieb", "1 Jan 1866"),
    ("Friedrich", "1 Jan 1870"),
    ("Jakob", "1 Jan 1874"),
)


def _replay(
    graph: PersonGraph, given: str, surname: str, text: str, url: str,
) -> None:
    """Drive the real engine seam queue-less (the project's ``_replay``
    pattern): extraction -> identity resolution -> gates -> graph."""
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    crawl.process_search_hit(
        graph, person, given, surname, text, url, 0,
        config=None, variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


def _family_sheet(husband: str, wife: str, children=()) -> str:
    lines = ["Family Sheet\n\n", f"husband:  {husband}\n", f"wife:     {wife}\n"]
    for index, child in enumerate(children):
        label = "children:" if index == 0 else "         "
        lines.append(f"{label}              {child}\n")
    return "".join(lines)


def _husband(birth: str, death_remark: str = "") -> str:
    return f"{_SURNAME}   {_FATHER}   {birth} Arzis{death_remark}"


def _children_rows() -> list[str]:
    return [f"{given}  {birth} Neu Arcis" for given, birth in _CHILDREN]


def _parents(graph: PersonGraph, child) -> set[str]:
    return {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == child.id
    }


def _named(graph: PersonGraph, given: str, surname: str):
    return [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]


def _one(graph: PersonGraph, given: str, surname: str):
    matches = _named(graph, given, surname)
    assert len(matches) == 1, [
        (person.id, person.birth_year) for person in matches
    ]
    return matches[0]


def _children(graph: PersonGraph) -> dict[str, object]:
    return {
        given: _one(graph, given, _SURNAME) for given, _ in _CHILDREN
    }


def _build_single_father_graph() -> PersonGraph:
    """One Peter: birth 1809, dated death 1864 (from a second sheet), then a
    children sheet stating births 1866-1874 -- every child is born more than
    one year after the recorded death."""
    graph = PersonGraph()
    _replay(
        graph, _FATHER, _SURNAME,
        _family_sheet(
            _husband("1 Jan 1809"),
            f"{_MOTHER_SURNAME}  {_MOTHER}   1 Jan 1840 Arzis",
        ),
        f"{_URL_BASE}dbb-birth-sheet.txt",
    )
    _replay(
        graph, _FATHER, _SURNAME,
        _family_sheet(
            _husband("1 Jan 1809", "   d. 1864 in Neu Arcis"),
            f"{_MOTHER_SURNAME}  {_MOTHER}   1 Jan 1840 Arzis",
        ),
        f"{_URL_BASE}dbb-death-sheet.txt",
    )
    _replay(
        graph, _FATHER, _SURNAME,
        _family_sheet(
            _husband("1 Jan 1809"),
            f"{_MOTHER_SURNAME}  {_MOTHER}   1 Jan 1840 Arzis",
            _children_rows(),
        ),
        f"{_URL_BASE}dbb-children-sheet.txt",
    )
    return graph


def _build_split_father_graph() -> PersonGraph:
    """The S01 elder/younger shape: the elder Peter (b.1809) carries the
    dated 1864 death, while the children belong to a DIFFERENT same-named
    Peter (b.1844). The gate must read the death on the identity that
    actually received it."""
    graph = PersonGraph()
    _replay(
        graph, _FATHER, _SURNAME,
        _family_sheet(
            _husband("1 Jan 1809", "   d. 1864 in Neu Arcis"),
            f"{_MOTHER_SURNAME}  {_MOTHER}   1 Jan 1840 Arzis",
        ),
        f"{_URL_BASE}dbb-elder-sheet.txt",
    )
    _replay(
        graph, _FATHER, _SURNAME,
        _family_sheet(
            _husband("1 Jan 1844"),
            f"{_MOTHER_SURNAME}  {_YOUNGER_MOTHER}   1 Jan 1848 Neu Arcis",
            _children_rows(),
        ),
        f"{_URL_BASE}dbb-younger-sheet.txt",
    )
    return graph


def _build_parent_graph(death_remark: str) -> PersonGraph:
    """One Peter with the supplied death remark (or none), then the
    children sheet."""
    graph = PersonGraph()
    _replay(
        graph, _FATHER, _SURNAME,
        _family_sheet(
            _husband("1 Jan 1809", death_remark),
            f"{_MOTHER_SURNAME}  {_MOTHER}   1 Jan 1840 Arzis",
        ),
        f"{_URL_BASE}dbb-parent-sheet.txt",
    )
    _replay(
        graph, _FATHER, _SURNAME,
        _family_sheet(
            _husband("1 Jan 1809"),
            f"{_MOTHER_SURNAME}  {_MOTHER}   1 Jan 1840 Arzis",
            _children_rows(),
        ),
        f"{_URL_BASE}dbb-children-sheet.txt",
    )
    return graph


# ---------------------------------------------------------------------------
# (1) the F5 shape: the dated death withholds each child's father edge
# ---------------------------------------------------------------------------


def test_dated_parent_death_before_each_childs_birth_withholds_the_father_edges(
    caplog,
):
    with caplog.at_level(logging.WARNING, logger=_LOG.name):
        graph = _build_single_father_graph()

    father = _one(graph, _FATHER, _SURNAME)
    mother = _one(graph, _MOTHER, _MOTHER_SURNAME)
    children = _children(graph)

    # The death landed on the father (the sheet's own stated year).
    assert father.death_year is not None and "1864" in father.death_year

    # Non-vacuity: the death arm of the shared sanity check WOULD reject
    # every one of these pairs, so the withheld edges are not accidental.
    expected_gaps = {"Gottlieb": 2, "Friedrich": 6, "Jakob": 10}
    for given, child in children.items():
        violation = sanity.check_parent_child(father, child)
        assert violation is not None
        expected = (
            f"parent died {expected_gaps[given]}y before child's birth "
            "(max plausible posthumous birth: 1y)"
        )
        assert violation.reason == expected

        # INV-03: the edge is rejected, the person is kept.
        assert child.birth_year is not None
        assert father.id not in _parents(graph, child), (
            f"{given}'s father edge must be withheld"
        )
        # The mother carries no dated death, so her edge is untouched --
        # the gate fires only on the endpoint whose death precedes the birth.
        assert mother.id in _parents(graph, child)

        # The refusal note names the measured posthumous gap on the
        # withheld endpoint (the child).
        assert any(
            "Not linked as parent-child" in note
            and expected in note
            for note in child.notes
        ), f"{given} must carry the INV-03 refusal note naming {expected}"

        # The primary-path WARNING is unchanged (slice verification).
        assert any(
            "Not linking" in record.getMessage()
            and expected in record.getMessage()
            for record in caplog.records
        ), f"the withhold for {given} must be logged as a warning"

    # One deferred claim per refused edge: the M081/S03 retraction input.
    assert len(graph._deferred_parent_child_claims) == len(_CHILDREN)


# ---------------------------------------------------------------------------
# (2) no later document disproves the death -> the claim is not restored
# ---------------------------------------------------------------------------


def test_deferred_claims_stay_refused_when_no_document_disproves_the_death():
    graph = _build_single_father_graph()
    father = _one(graph, _FATHER, _SURNAME)
    children = _children(graph)

    assert len(graph._deferred_parent_child_claims) == len(_CHILDREN)

    # The children's birth statements all cite ONE document, so the
    # retraction's two-independent-documents condition is not met: the
    # death survives.
    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert father.death_year is not None and "1864" in father.death_year
    assert not any(change.action == "restore-edge" for change in changes)
    assert not any(change.action == "withhold-death" for change in changes)
    for given, child in children.items():
        assert father.id not in _parents(graph, child), (
            f"{given}'s refused edge must not be re-added"
        )
        assert any("Not linked as parent-child" in note for note in child.notes)
    # The claims were consumed, not left to re-run forever.
    assert graph._deferred_parent_child_claims == []
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []


# ---------------------------------------------------------------------------
# (3) the dated death lives on a DIFFERENT same-named identity
# ---------------------------------------------------------------------------


def test_dated_death_on_a_different_same_named_identity_keeps_the_children():
    graph = _build_split_father_graph()

    peters = _named(graph, _FATHER, _SURNAME)
    assert len(peters) == 2, [
        (person.id, person.birth_year, person.death_year) for person in peters
    ]
    elder = next(p for p in peters if p.birth_year == "1 Jan 1809")
    younger = next(p for p in peters if p.birth_year == "1 Jan 1844")
    assert elder.death_year is not None and "1864" in elder.death_year
    assert younger.death_year is None

    children = _children(graph)
    for given, child in children.items():
        # The gate is not blind: the death arithmetic would reject this
        # child against the ELDER, which is exactly why attribution matters.
        violation = sanity.check_parent_child(elder, child)
        assert violation is not None
        assert "before child's birth" in violation.reason

        assert sanity.check_parent_child(younger, child) is None
        assert younger.id in _parents(graph, child), (
            f"{given}'s edge must stay on the correctly-attributed father"
        )
        assert elder.id not in _parents(graph, child)
        assert not any(
            "Not linked as parent-child" in note for note in child.notes
        )
    assert graph._deferred_parent_child_claims == []


# ---------------------------------------------------------------------------
# (4) missing death year -> silence
# ---------------------------------------------------------------------------


def test_missing_parent_death_year_keeps_the_edges():
    graph = _build_parent_graph("")
    father = _one(graph, _FATHER, _SURNAME)
    assert father.death_year is None

    children = _children(graph)
    for given, child in children.items():
        assert father.id in _parents(graph, child), (
            f"absence of a death is not a contradiction ({given})"
        )
        assert not any(
            "Not linked as parent-child" in note for note in child.notes
        )
    assert graph._deferred_parent_child_claims == []


# ---------------------------------------------------------------------------
# (5) context-only death remark (K001) -> silence
# ---------------------------------------------------------------------------


def test_context_only_death_remark_never_becomes_a_death_year():
    graph = _build_parent_graph("   d. in WW")
    father = _one(graph, _FATHER, _SURNAME)

    # K001: the war-death remark is context, never merged into death_year.
    assert father.death_year is None
    assert father.death_context is not None

    children = _children(graph)
    for given, child in children.items():
        assert father.id in _parents(graph, child), (
            f"a context-only death must not withhold the edge ({given})"
        )
        assert not any(
            "Not linked as parent-child" in note for note in child.notes
        )
    assert graph._deferred_parent_child_claims == []
