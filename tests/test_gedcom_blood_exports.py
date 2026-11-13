"""Population resolvers for the blood-relatives and blood-spouse-parents
GEDCOM exports (M052/S05).

Four scopes are resolved from one in-memory graph and two of them are
family closures of the other two:

* ``blood`` -- the origin plus every person with an MRCA path
  (``Kinship.degree is not None``);
* ``blood_relatives`` -- ``blood`` plus affinal spouses
  (:func:`gedcom_blood_relatives_ids`);
* ``blood_spouse_parents`` -- ``blood_relatives`` plus every parent of an
  affinal spouse (:func:`gedcom_blood_spouse_parents_ids`);
* ``_kinship.ged``'s scope -- the family closure of ``blood_relatives``
  (:func:`gedcom_kinship_closure_ids`, still reachable under its old name
  :func:`kinship_family_closure_ids`);
* ``blood_spouse_parents_closure`` -- the family closure of
  ``blood_spouse_parents`` (:func:`gedcom_blood_spouse_parents_closure_ids`).

The tests pin the set relations the file-level exports depend on, the
single-pass family-closure boundary, and the fact that the resolvers are
read-only. They assert on ids/sets, never on display names, and every name
used is drawn from the committed SYNTHETIC_POOL lexicon (INV-05). Nothing
touches the network, the on-disk cache, or an output directory.
"""

from __future__ import annotations

from odessa_tool.gedcom_export import (
    gedcom_blood_relatives_ids,
    gedcom_blood_spouse_parents_closure_ids,
    gedcom_blood_spouse_parents_ids,
    gedcom_kinship_closure_ids,
    kinship_family_closure_ids,
)
from odessa_tool.graph import PersonGraph
from odessa_tool.kinship import kinship_of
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


def _family_closure(graph: PersonGraph, seed: set[str], min_confidence: float) -> set[str]:
    """An independent re-derivation of the family closure, written from the
    documented rule instead of calling the production helper, so the tests
    would catch a wrong closure rather than echo it."""
    closure = set(seed)
    for family in graph.families(min_confidence=min_confidence):
        members = {pid for pid in (family.husb_id, family.wife_id) if pid}
        members.update(family.child_ids)
        if members & seed:
            closure |= members
    return closure


def _ids(*people) -> set[str]:
    return {person.id for person in people}


def _build_graph() -> tuple[PersonGraph, dict[str, object]]:
    """The origin's tree, a spouse's childhood family, that parent's second
    marriage, and two families that must never join any scope.

    * Sterbweiderich + Christine --blood parents--> Karl (root);
    * Karl + Anna --marriage-- (Anna is affinal);
    * Wilhelm --single recorded parent--> Anna (Wilhelm is not kin);
    * Wilhelm + Barbara --marriage--> Otto (Wilhelm's second household);
    * Barbara + Ludwig --marriage--> Georg (Barbara's *other*, non-kin
      household -- reachable from the wider closure's Barbara but only in a
      fixed-point closure, so it pins the single pass);
    * Gustav + Rosine --marriage--> Konrad (unrelated family, own component);
    * Emil + Adele --marriage--> Lydia (fully disconnected family).
    """
    graph = PersonGraph()
    karl = _p(graph, "Karl", "Mustermann")
    Sterbweiderich = _p(graph, "Sterbweiderich", "Mustermann")
    christine = _p(graph, "Christine", "Mueller")
    anna = _p(graph, "Anna", "Weber")
    wilhelm = _p(graph, "Wilhelm", "Weber")
    barbara = _p(graph, "Barbara", "Braun")
    otto = _p(graph, "Otto", "Weber")
    ludwig = _p(graph, "Ludwig", "Adler")
    georg = _p(graph, "Georg", "Adler")
    gustav = _p(graph, "Gustav", "Fischer")
    rosine = _p(graph, "Rosine", "Fischer")
    konrad = _p(graph, "Konrad", "Fischer")
    emil = _p(graph, "Emil", "Vogt")
    adele = _p(graph, "Adele", "Vogt")
    lydia = _p(graph, "Lydia", "Vogt")

    # The blood line: Sterbweiderich + Christine are Karl's parents.
    _spouse(graph, Sterbweiderich, christine)
    _pc(graph, Sterbweiderich, karl)
    _pc(graph, christine, karl)

    # Karl's marriage: Anna is kin by marriage, not by blood.
    _spouse(graph, karl, anna)

    # Anna's childhood family: Wilhelm is her only recorded parent.
    _pc(graph, wilhelm, anna)

    # Wilhelm's *other* household.
    _spouse(graph, wilhelm, barbara)
    _pc(graph, wilhelm, otto)
    _pc(graph, barbara, otto)

    # Barbara's earlier household: her own family, not the kin set's.
    _spouse(graph, barbara, ludwig)
    _pc(graph, barbara, georg)
    _pc(graph, ludwig, georg)

    # An unrelated family with no kin member (its own component).
    _spouse(graph, gustav, rosine)
    _pc(graph, gustav, konrad)
    _pc(graph, rosine, konrad)

    # A family disconnected from the origin component entirely.
    _spouse(graph, emil, adele)
    _pc(graph, emil, lydia)
    _pc(graph, adele, lydia)

    return graph, {
        "root": karl,
        "father": Sterbweiderich,
        "mother": christine,
        "spouse": anna,
        "spouse_parent": wilhelm,
        "step_parent": barbara,
        "step_child": otto,
        "other_spouse": ludwig,
        "other_child": georg,
        "unrelated": (gustav, rosine, konrad),
        "disconnected": (emil, adele, lydia),
    }


def _blood_ids(graph: PersonGraph, root_id: str) -> set[str]:
    """The ``blood`` class alone: ``degree is not None`` (origin included as
    ``self``), without the affinal spouses."""
    return {
        person_id
        for person_id, kinship in kinship_of(graph, root_id).items()
        if kinship.degree is not None
    }


# ---------------------------------------------------------------------------
# Set relations between the four scopes
# ---------------------------------------------------------------------------


def test_blood_relatives_is_blood_plus_affinal_spouses() -> None:
    graph, people = _build_graph()
    root_id = people["root"].id

    blood = _blood_ids(graph, root_id)
    affinal = {
        person_id
        for person_id, kinship in kinship_of(graph, root_id).items()
        if kinship.affinal
    }
    relatives = gedcom_blood_relatives_ids(graph, root_id)

    # Strictly more than blood (the affinal spouse is the difference), and
    # exactly the union -- no other class leaks in.
    assert affinal, "the fixture must contain an affinal spouse"
    assert blood < relatives
    assert relatives == blood | affinal
    assert relatives == _ids(
        people["root"], people["father"], people["mother"], people["spouse"],
    )
    # The spouse's parent is *not* a blood relative.
    assert people["spouse_parent"].id not in relatives


def test_scopes_nest_strictly() -> None:
    graph, people = _build_graph()
    root_id = people["root"].id

    blood = _blood_ids(graph, root_id)
    relatives = gedcom_blood_relatives_ids(graph, root_id)
    spouse_parents = gedcom_blood_spouse_parents_ids(graph, root_id)

    assert blood < relatives < spouse_parents
    assert spouse_parents - relatives == _ids(people["spouse_parent"])
    assert len(blood) == 3
    assert len(relatives) == 4
    assert len(spouse_parents) == 5


def test_kinship_closure_is_the_family_closure_of_blood_relatives() -> None:
    graph, people = _build_graph()
    root_id = people["root"].id

    relatives = gedcom_blood_relatives_ids(graph, root_id)
    closure = gedcom_kinship_closure_ids(graph, root_id, 0.5)

    assert closure == _family_closure(graph, relatives, 0.5)
    # The spouse's single-parent family is the one addition: Wilhelm joins
    # only to keep Anna's FAMC record whole.
    assert closure == relatives | _ids(people["spouse_parent"])
    # _kinship.ged keeps its historical entry point, delegating to the same
    # rule so the two names cannot drift.
    assert kinship_family_closure_ids(graph, root_id, 0.5) == closure


def test_blood_spouse_parents_closure_is_the_family_closure_of_the_wider_set() -> None:
    graph, people = _build_graph()
    root_id = people["root"].id

    spouse_parents = gedcom_blood_spouse_parents_ids(graph, root_id)
    closure = gedcom_blood_spouse_parents_closure_ids(graph, root_id, 0.5)

    assert closure == _family_closure(graph, spouse_parents, 0.5)
    # Wilhelm's second household joins because Wilhelm is now a seed member,
    # but Barbara's *other* household does not: the closure is a single pass
    # over the seed, so Barbara (a closure addition) cannot pull her own
    # family in.
    assert closure == spouse_parents | _ids(people["step_parent"], people["step_child"])
    assert people["other_spouse"].id not in closure
    assert people["other_child"].id not in closure


# ---------------------------------------------------------------------------
# Who the extra spouse parents are, and who they are not
# ---------------------------------------------------------------------------


def test_spouse_parents_enter_the_wider_seed_and_both_closures() -> None:
    """Only the *seed* sets differ: the spouse's parent is not a blood
    relative, so it is absent from ``blood_relatives``, yet both family
    closures include it because Anna's FAMC record has to stay whole.
    That is exactly why the 632-person ``_kinship.ged`` is not a subset of
    the 463-person ``_blood_spouse_parents.ged``."""
    graph, people = _build_graph()
    root_id = people["root"].id
    parent_id = people["spouse_parent"].id

    relatives = gedcom_blood_relatives_ids(graph, root_id)
    spouse_parents = gedcom_blood_spouse_parents_ids(graph, root_id)
    kinship_closure = gedcom_kinship_closure_ids(graph, root_id, 0.5)
    wider_closure = gedcom_blood_spouse_parents_closure_ids(graph, root_id, 0.5)

    assert parent_id not in relatives
    assert parent_id in spouse_parents
    assert parent_id in kinship_closure
    assert parent_id in wider_closure

    # The two closures are ordered the way the file counts are: the wider
    # seed's closure is a superset of the blood-relatives closure.
    assert relatives < spouse_parents
    assert kinship_closure <= wider_closure
    assert spouse_parents <= wider_closure


def test_every_parent_of_an_affinal_spouse_is_included() -> None:
    """Both recorded parents, even when no spouse edge joins them -- the
    resolver keys off the parent-child edge, not a marriage record."""
    graph = PersonGraph()
    karl = _p(graph, "Karl", "Mustermann")
    anna = _p(graph, "Anna", "Weber")
    wilhelm = _p(graph, "Wilhelm", "Weber")
    johanna = _p(graph, "Johanna", "Steinmark")

    _spouse(graph, karl, anna)
    _pc(graph, wilhelm, anna)
    _pc(graph, johanna, anna)

    assert gedcom_blood_spouse_parents_ids(graph, karl.id) == _ids(
        karl, anna, wilhelm, johanna,
    )


def test_non_kin_families_are_excluded_from_every_scope() -> None:
    graph, people = _build_graph()
    root_id = people["root"].id

    scopes = (
        gedcom_blood_relatives_ids(graph, root_id),
        gedcom_blood_spouse_parents_ids(graph, root_id),
        gedcom_kinship_closure_ids(graph, root_id, 0.5),
        gedcom_blood_spouse_parents_closure_ids(graph, root_id, 0.5),
    )
    excluded = _ids(*people["unrelated"], *people["disconnected"])
    for scope in scopes:
        assert excluded.isdisjoint(scope)


def test_a_below_threshold_parent_edge_adds_nobody() -> None:
    """A parent-child edge weaker than the structural threshold would not
    become a FAM record, so promoting its parent would export a lone INDI
    linked only by an edge the writer refuses to assert."""
    graph = PersonGraph()
    karl = _p(graph, "Karl", "Mustermann")
    anna = _p(graph, "Anna", "Weber")
    wilhelm = _p(graph, "Wilhelm", "Weber")

    _spouse(graph, karl, anna)
    _pc(graph, wilhelm, anna, confidence=0.2)

    assert gedcom_blood_spouse_parents_ids(graph, karl.id) == _ids(karl, anna)
    # At the edge's own confidence the parent is included: the exclusion is
    # the threshold, not a gap in the rule.
    assert wilhelm.id in gedcom_blood_spouse_parents_ids(graph, karl.id, 0.2)


# ---------------------------------------------------------------------------
# Read-only contract and boundary inputs
# ---------------------------------------------------------------------------


def test_resolvers_do_not_mutate_the_graph() -> None:
    graph, people = _build_graph()
    root_id = people["root"].id
    before = (
        graph.topology_version,
        graph.identity_version,
        len(list(graph.people())),
        len(list(graph.relationships())),
    )

    gedcom_blood_relatives_ids(graph, root_id)
    gedcom_blood_spouse_parents_ids(graph, root_id)
    gedcom_kinship_closure_ids(graph, root_id, 0.5)
    gedcom_blood_spouse_parents_closure_ids(graph, root_id, 0.5)

    after = (
        graph.topology_version,
        graph.identity_version,
        len(list(graph.people())),
        len(list(graph.relationships())),
    )
    assert after == before


def test_absent_root_degenerates_to_the_root_alone() -> None:
    graph, _ = _build_graph()

    assert gedcom_blood_relatives_ids(graph, "P999999") == {"P999999"}
    assert gedcom_blood_spouse_parents_ids(graph, "P999999") == {"P999999"}
    assert gedcom_kinship_closure_ids(graph, "P999999", 0.5) == {"P999999"}
    assert gedcom_blood_spouse_parents_closure_ids(
        graph, "P999999", 0.5,
    ) == {"P999999"}


def test_empty_graph_yields_only_the_root() -> None:
    graph = PersonGraph()
    assert gedcom_blood_relatives_ids(graph, "P1") == {"P1"}
    assert gedcom_blood_spouse_parents_ids(graph, "P1") == {"P1"}
    assert gedcom_blood_spouse_parents_closure_ids(graph, "P1", 0.5) == {"P1"}
