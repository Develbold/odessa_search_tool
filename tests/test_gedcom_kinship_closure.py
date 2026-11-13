"""The kinship family-closure scope used by the optional kinship GEDCOM.

``kinship_family_closure_ids`` takes the blood+affinal kin census and then
adds every member of any family one of those kin belongs to, so a kinship
GEDCOM never carries a FAM record with a dangling HUSB/WIFE/CHIL link. These
tests pin the membership rule, its single-pass boundary (a non-kin person
pulled in as a family member does not drag in *their* other families), the
``min_confidence`` gate, and the degenerate cases.

All names are SYNTHETIC_POOL names (INV-05); every graph is in memory and
nothing touches the network or the on-disk cache.
"""

from __future__ import annotations

from odessa_tool.gedcom_export import kinship_family_closure_ids
from odessa_tool.graph import PersonGraph
from odessa_tool.kinship import kinship_dot_member_ids, kinship_of
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


def _rel(rel_type: str, person_a, person_b, confidence: float = 0.9) -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=person_a.id,
        person_b=person_b.id,
        confidence=confidence,
        evidence=Evidence(
            document_url="https://example.invalid/sheet.txt",
            search_name="test",
            category="",
            snippet_text="synthetic fixture edge",
            pattern_name="test",
        ),
    )


def _p(graph: PersonGraph, given: str, surname: str):
    return graph.get_or_create_person(given, surname, VARIANTS, 0)


def _pc(graph: PersonGraph, parent, child, confidence: float = 0.9) -> None:
    graph.add_relationship(_rel("parent-child", parent, child, confidence))


def _spouse(graph: PersonGraph, a, b, confidence: float = 0.9) -> None:
    graph.add_relationship(_rel("spouse", a, b, confidence))


def _ids(*people) -> set[str]:
    return {person.id for person in people}


def _graph_with_spouse_family() -> tuple[PersonGraph, dict[str, object]]:
    """Root + parents, root's non-kin spouse, the spouse's own parents, and a
    sibling of the spouse; plus an unrelated family and a disconnected
    family that must never enter the scope.

    The spouse is affinal (one recorded spouse step from a blood person), so
    her *childhood* family -- her parents and her sibling -- is the closure
    increment: those three are not kin themselves.
    """
    graph = PersonGraph()
    karl = _p(graph, "Karl", "Mustermann")
    Sterbweiderich = _p(graph, "Sterbweiderich", "Mustermann")
    christine = _p(graph, "Christine", "Mueller")
    anna = _p(graph, "Anna", "Weber")
    maria = _p(graph, "Maria", "Weber")
    wilhelm = _p(graph, "Wilhelm", "Weber")
    elisabeth = _p(graph, "Elisabeth", "Kessler")
    gustav = _p(graph, "Gustav", "Fischer")
    rosine = _p(graph, "Rosine", "Fischer")
    konrad = _p(graph, "Konrad", "Fischer")
    emil = _p(graph, "Emil", "Vogt")
    adele = _p(graph, "Adele", "Vogt")
    lydia = _p(graph, "Lydia", "Vogt")

    _spouse(graph, Sterbweiderich, christine)
    _pc(graph, Sterbweiderich, karl)
    _pc(graph, christine, karl)

    _spouse(graph, karl, anna)

    _spouse(graph, wilhelm, elisabeth)
    _pc(graph, wilhelm, anna)
    _pc(graph, elisabeth, anna)
    _pc(graph, wilhelm, maria)
    _pc(graph, elisabeth, maria)

    # An unrelated family (no kin member) ...
    _spouse(graph, gustav, rosine)
    _pc(graph, gustav, konrad)
    _pc(graph, rosine, konrad)

    # ... and a family disconnected from the root's component entirely.
    _spouse(graph, emil, adele)
    _pc(graph, emil, lydia)
    _pc(graph, adele, lydia)

    return graph, {
        "root": karl,
        "father": Sterbweiderich,
        "mother": christine,
        "spouse": anna,
        "spouse_sibling": maria,
        "spouse_father": wilhelm,
        "spouse_mother": elisabeth,
        "unrelated": (gustav, rosine, konrad),
        "disconnected": (emil, adele, lydia),
    }


def test_closure_is_kin_plus_the_family_of_the_affinal_spouse() -> None:
    graph, people = _graph_with_spouse_family()

    closure = kinship_family_closure_ids(graph, people["root"].id, 0.5)

    expected = _ids(
        people["root"],
        people["father"],
        people["mother"],
        people["spouse"],
        people["spouse_father"],
        people["spouse_mother"],
        people["spouse_sibling"],
    )
    assert closure == expected
    # The blood parents and the root are kin; the spouse is the affinal step.
    assert _ids(people["father"], people["mother"]).issubset(closure)
    assert people["spouse"].id in closure
    # The spouse's parents and sibling are not kin -- they are in scope only
    # because they share the spouse's family.
    assert people["spouse_father"].id in closure
    assert people["spouse_mother"].id in closure
    assert people["spouse_sibling"].id in closure
    # Families with no kin member contribute nothing.
    assert _ids(*people["unrelated"]).isdisjoint(closure)
    assert _ids(*people["disconnected"]).isdisjoint(closure)


def test_closure_keeps_every_family_it_touches_whole() -> None:
    graph, people = _graph_with_spouse_family()

    closure = kinship_family_closure_ids(graph, people["root"].id, 0.5)

    touched = []
    for family in graph.families(min_confidence=0.5):
        members = {pid for pid in (family.husb_id, family.wife_id) if pid}
        members.update(family.child_ids)
        if members & closure:
            touched.append((family.id, members))
    assert touched  # the root's and the spouse's families, at minimum
    for family_id, members in touched:
        assert members.issubset(closure), (
            f"family {family_id} is partially in scope: "
            f"{sorted(members - closure)}"
        )


def test_closure_equals_kin_when_no_kin_shares_a_family_with_a_non_kin() -> None:
    graph = PersonGraph()
    karl = _p(graph, "Karl", "Mustermann")
    Sterbweiderich = _p(graph, "Sterbweiderich", "Mustermann")
    christine = _p(graph, "Christine", "Mueller")
    anna = _p(graph, "Anna", "Mustermann")

    _spouse(graph, Sterbweiderich, christine)
    _pc(graph, Sterbweiderich, karl)
    _pc(graph, christine, karl)
    _pc(graph, Sterbweiderich, anna)
    _pc(graph, christine, anna)

    closure = kinship_family_closure_ids(graph, karl.id, 0.5)
    kin = kinship_dot_member_ids(kinship_of(graph, karl.id), karl.id)

    assert closure == kin == _ids(karl, Sterbweiderich, christine, anna)


def test_closure_is_a_single_pass_and_does_not_follow_non_kin_outwards() -> None:
    graph, people = _graph_with_spouse_family()
    # The spouse's father has a second family. He enters the scope only as a
    # member of the spouse's family, so this second household -- wife and
    # child, neither of them kin -- must stay out: closure is not transitive.
    barbara = _p(graph, "Barbara", "Braun")
    otto = _p(graph, "Otto", "Weber")
    _spouse(graph, people["spouse_father"], barbara)
    _pc(graph, people["spouse_father"], otto)
    _pc(graph, barbara, otto)

    closure = kinship_family_closure_ids(graph, people["root"].id, 0.5)

    assert people["spouse_father"].id in closure
    assert barbara.id not in closure
    assert otto.id not in closure


def test_closure_respects_min_confidence_for_the_family_pass() -> None:
    graph = PersonGraph()
    karl = _p(graph, "Karl", "Mustermann")
    Sterbweiderich = _p(graph, "Sterbweiderich", "Mustermann")
    christine = _p(graph, "Christine", "Mueller")
    anna = _p(graph, "Anna", "Weber")
    wilhelm = _p(graph, "Wilhelm", "Weber")
    elisabeth = _p(graph, "Elisabeth", "Kessler")

    _spouse(graph, Sterbweiderich, christine)
    _pc(graph, Sterbweiderich, karl)
    _pc(graph, christine, karl)
    _spouse(graph, karl, anna)

    # The spouse's childhood family sits below the structural threshold.
    _spouse(graph, wilhelm, elisabeth, confidence=0.2)
    _pc(graph, wilhelm, anna, confidence=0.2)
    _pc(graph, elisabeth, anna, confidence=0.2)

    seed = _ids(karl, Sterbweiderich, christine, anna)

    assert kinship_family_closure_ids(graph, karl.id, 0.5) == seed
    assert kinship_family_closure_ids(graph, karl.id, 0.0) == seed | _ids(
        wilhelm, elisabeth
    )


def test_closure_with_unknown_root_is_an_empty_scope() -> None:
    graph, people = _graph_with_spouse_family()

    assert kinship_family_closure_ids(graph, "P999999", 0.5) == {"P999999"}
