"""Unit tests for PersonGraph.split_fused_spouses() and
PersonGraph.flag_multiple_spouses() -- the M035/S01 fused-spouse split.

A fused-spouse defect (INV-02's name-only identity matching) merges two
different same-named people into one Person node, each with their own
spouse of a different generation. The spouses' birth years sit more than
CONFLICTING_YEAR_GAP_THRESHOLD apart, which is the only signal left once
the people themselves have been fused. split_fused_spouses separates the
conflicting spouse clusters into distinct identities; flag_multiple_spouses
marks the legitimate remarriage survivors for human review.

These tests build graphs through the public surface only --
get_or_create_person / merge_person_attrs / add_relationship -- never by
touching private state.
"""

from odessa_tool.graph import (
    PersonGraph,
    _cluster_spouses_by_birth,
    _spouse_years_conflict,
)
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

# Synthetic surname from scripts/scan_personal_data.py's SYNTHETIC_POOL.
# The defect is name-agnostic, so the fixture needs no real family name.
SURNAME = "Dornbrunn"

VARIANTS = load_variant_table()


def _evidence(url="https://example.invalid/a.txt", pattern="test_pattern"):
    return Evidence(
        document_url=url, search_name="", category="",
        snippet_text="evidence", pattern_name=pattern,
    )


def _spouse(graph, given, surname, birth_year):
    """Create a spouse person and record its birth year."""
    p = graph.get_or_create_person(given, surname, VARIANTS, 1)
    graph.merge_person_attrs(p.id, birth_year=birth_year)
    return p


def _marry(graph, a, b):
    graph.add_relationship(Relationship(
        type="spouse", person_a=a.id, person_b=b.id,
        confidence=0.9, evidence=_evidence(),
    ))


def _child_of(graph, parent, child, co_parent):
    """Link ``child`` to ``parent`` and ``co_parent`` via parent-child edges."""
    graph.add_relationship(Relationship(
        type="parent-child", person_a=parent.id, person_b=child.id,
        confidence=0.9, evidence=_evidence(),
    ))
    graph.add_relationship(Relationship(
        type="parent-child", person_a=co_parent.id, person_b=child.id,
        confidence=0.9, evidence=_evidence(),
    ))


def test_spouse_years_conflict_only_when_both_years_present_and_far_apart():
    # 24 years apart -> conflict (over the 18-year threshold).
    assert _spouse_years_conflict("1854", "1878") is True
    # 12 years apart -> no conflict (within threshold).
    assert _spouse_years_conflict("1868", "1880") is False
    # A missing/unparseable year conflicts with nothing -- the remarriage case.
    assert _spouse_years_conflict("1854", None) is False
    assert _spouse_years_conflict(None, "1878") is False
    assert _spouse_years_conflict(None, None) is False
    assert _spouse_years_conflict("1854", "no year recorded") is False


def test_cluster_spouses_by_birth_groups_conflicting_years():
    # [Vennhorst 1854, Zimmer 1878, Farndstift no-year] -> [[Vennhorst, Farndstift], [Zimmer]].
    g = PersonGraph()
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    zimmer = _spouse(g, "Katharina", "Zimmer", "1878")
    Farndstift = _spouse(g, "Katharina", "Farndstift", None)

    clusters = _cluster_spouses_by_birth(g, [Vennhorst.id, zimmer.id, Farndstift.id])

    assert clusters == [[Vennhorst.id, Farndstift.id], [zimmer.id]]


def test_cluster_spouses_by_birth_no_conflict_is_one_cluster():
    g = PersonGraph()
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    Farndstift = _spouse(g, "Katharina", "Farndstift", None)

    clusters = _cluster_spouses_by_birth(g, [Vennhorst.id, Farndstift.id])

    assert clusters == [[Vennhorst.id, Farndstift.id]]


def test_split_fused_spouses_creates_second_identity_and_reroutes():
    # Karl Dornbrunn fused with two spouses of different generations:
    # Vennhorst (b. 1854) and Zimmer (b. 1878). Each has its own child.
    g = PersonGraph()
    karl = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    zimmer = _spouse(g, "Katharina", "Zimmer", "1878")
    _marry(g, karl, Vennhorst)
    _marry(g, karl, zimmer)

    child_a = g.get_or_create_person("Anna", SURNAME, VARIANTS, 2)
    child_b = g.get_or_create_person("Bertha", SURNAME, VARIANTS, 2)
    _child_of(g, karl, child_a, Vennhorst)
    _child_of(g, karl, child_b, zimmer)

    splits = g.split_fused_spouses()

    assert splits == 1
    # The original identity keeps the first (compatible) cluster: Vennhorst.
    assert g.spouses_of(karl.id) == [Vennhorst.id]
    assert g.children_of(karl.id) == [child_a.id]
    # A fresh identity now owns Zimmer and her child.
    new_id = g.spouses_of(zimmer.id)[0]
    assert new_id != karl.id
    new_person = g.get_person(new_id)
    assert new_person.primary_given == "Karl"
    assert new_person.primary_surname == SURNAME
    assert g.children_of(new_id) == [child_b.id]
    assert any(
        "Identity kept distinct" in n and "conflicting birth data" in n
        for n in new_person.notes
    )
    # INV-03: the original person is never dropped.
    assert karl.id in g._people


def test_split_fused_spouses_no_year_spouse_is_not_split_remarriage():
    # Vennhorst (b. 1854) + Farndstift (no year): a no-year spouse conflicts with
    # nothing, so this is one conflict-free cluster and must not split.
    g = PersonGraph()
    karl = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    Farndstift = _spouse(g, "Katharina", "Farndstift", None)
    _marry(g, karl, Vennhorst)
    _marry(g, karl, Farndstift)

    assert g.split_fused_spouses() == 0
    assert sorted(g.spouses_of(karl.id)) == sorted([Vennhorst.id, Farndstift.id])


def test_split_fused_spouses_no_year_spouse_stays_with_first_cluster():
    # Vennhorst (1854) + Farndstift (no year) + Zimmer (1878): Farndstift conflicts
    # with nothing and stays with the first compatible cluster (Vennhorst),
    # while Zimmer splits off.
    g = PersonGraph()
    karl = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    Farndstift = _spouse(g, "Katharina", "Farndstift", None)
    zimmer = _spouse(g, "Katharina", "Zimmer", "1878")
    _marry(g, karl, Vennhorst)
    _marry(g, karl, Farndstift)
    _marry(g, karl, zimmer)

    assert g.split_fused_spouses() == 1
    # The no-year spouse (Farndstift) stays with Vennhorst on the original.
    assert sorted(g.spouses_of(karl.id)) == sorted([Vennhorst.id, Farndstift.id])
    # Zimmer moves to a fresh identity.
    new_id = g.spouses_of(zimmer.id)[0]
    assert new_id != karl.id
    assert g.spouses_of(new_id) == [zimmer.id]


def test_split_fused_spouses_is_idempotent():
    g = PersonGraph()
    karl = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    zimmer = _spouse(g, "Katharina", "Zimmer", "1878")
    _marry(g, karl, Vennhorst)
    _marry(g, karl, zimmer)

    assert g.split_fused_spouses() == 1
    # A second call finds no remaining conflicting-spouse person.
    assert g.split_fused_spouses() == 0


def test_split_fused_spouses_reroutes_child_co_parent_in_split_cluster():
    # A child whose co-parent sits in the split cluster follows the new
    # identity; a child whose co-parent stays on the original does not.
    g = PersonGraph()
    karl = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    zimmer = _spouse(g, "Katharina", "Zimmer", "1878")
    _marry(g, karl, Vennhorst)
    _marry(g, karl, zimmer)

    child_a = g.get_or_create_person("Anna", SURNAME, VARIANTS, 2)
    child_b = g.get_or_create_person("Bertha", SURNAME, VARIANTS, 2)
    _child_of(g, karl, child_a, Vennhorst)
    _child_of(g, karl, child_b, zimmer)

    g.split_fused_spouses()

    new_id = g.spouses_of(zimmer.id)[0]
    # child_b (co-parent Zimmer) followed the split identity.
    assert g.children_of(new_id) == [child_b.id]
    # child_a (co-parent Vennhorst) stayed with the original.
    assert g.children_of(karl.id) == [child_a.id]


def test_flag_multiple_spouses_notes_only_multi_spouse_people():
    g = PersonGraph()
    karl = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    Farndstift = _spouse(g, "Katharina", "Farndstift", None)  # remarriage -> not split
    _marry(g, karl, Vennhorst)
    _marry(g, karl, Farndstift)

    # A single-spouse person should never be flagged.
    single = g.get_or_create_person("Hans", "Weber", VARIANTS, 0)
    weber_wife = g.get_or_create_person("Maria", "Weber", VARIANTS, 1)
    _marry(g, single, weber_wife)

    g.flag_multiple_spouses()

    # Karl has 2 spouses -> flagged.
    karl_notes = g.get_person(karl.id).notes
    assert any(n.startswith("Linked to ") for n in karl_notes)
    assert any("2 spouses" in n for n in karl_notes)
    # Hans has 1 spouse -> not flagged.
    assert not any(
        n.startswith("Linked to ") for n in g.get_person(single.id).notes
    )


def test_flag_multiple_spouses_is_idempotent_no_duplicate_notes():
    g = PersonGraph()
    karl = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    Farndstift = _spouse(g, "Katharina", "Farndstift", None)
    _marry(g, karl, Vennhorst)
    _marry(g, karl, Farndstift)

    g.flag_multiple_spouses()
    g.flag_multiple_spouses()

    linked_notes = [
        n for n in g.get_person(karl.id).notes if n.startswith("Linked to ")
    ]
    assert len(linked_notes) == 1


def test_flag_multiple_spouses_returns_the_flagged_count():
    """M073/S02: the pass returns its own count so the caller (crawl.py's
    summary line) never walks every person a second time asking the same
    ``len(spouses_of(...)) >= 2`` question. The returned number must be the
    number of people that actually got a note -- notes and count come out of
    the same loop."""
    g = PersonGraph()
    karl = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    Farndstift = _spouse(g, "Katharina", "Farndstift", None)
    _marry(g, karl, Vennhorst)
    _marry(g, karl, Farndstift)

    # Two further multi-spouse people, plus single-spouse and childless
    # people that must not count.
    second = g.get_or_create_person("Otto", SURNAME, VARIANTS, 0)
    _marry(g, second, _spouse(g, "Anna", "Vennhorst", "1860"))
    _marry(g, second, _spouse(g, "Berta", "Zimmer", None))
    single = g.get_or_create_person("Hans", "Weber", VARIANTS, 0)
    _marry(g, single, g.get_or_create_person("Maria", "Weber", VARIANTS, 1))
    g.get_or_create_person("Emil", "Weber", VARIANTS, 1)

    flagged = g.flag_multiple_spouses()

    noted = [
        person.id
        for person in g.people()
        if any(n.startswith("Linked to ") for n in person.notes)
    ]
    assert flagged == 2
    assert sorted(noted) == sorted([karl.id, second.id])
    # Idempotent re-run reports the same number, not a growing one.
    assert g.flag_multiple_spouses() == flagged


def test_flag_multiple_spouses_costs_one_index_build_not_a_scan_per_person(
    monkeypatch,
):
    """The O(n x e) shape the pass used to pay: ``spouses_of`` full-scanned
    every relationship once per person. It now reads the shared family index,
    so the whole pass walks ``relationships()`` at most once (the lazy index
    build) no matter how many people it inspects."""
    g = PersonGraph()
    for index in range(12):
        person = g.get_or_create_person(f"Given{index}", SURNAME, VARIANTS, 0)
        _marry(g, person, _spouse(g, f"Spouse{index}", "Vennhorst", None))
        _marry(g, person, _spouse(g, f"Other{index}", "Zimmer", None))

    walks = {"count": 0}
    real = g.relationships

    def counting_relationships():
        walks["count"] += 1
        yield from real()

    monkeypatch.setattr(g, "relationships", counting_relationships)

    flagged = g.flag_multiple_spouses()

    assert flagged == 12
    assert walks["count"] <= 1, (
        f"the pass walked every relationship {walks['count']} times for "
        f"{len(list(g.people()))} people; it must read the index instead of "
        "scanning per person"
    )


def test_flag_multiple_spouses_counts_a_parallel_evidence_row_once():
    """The family index keeps one entry per relationship ROW, so the same
    spouse pair recorded from two documents appears twice in the raw index
    (MEM1192). The flagging pass reads the public helper, which dedupes at its
    own boundary: one spouse is one marriage, and a duplicated evidence row
    must not manufacture a 'Linked to 2 spouses' review note."""
    g = PersonGraph()
    karl = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    Vennhorst = _spouse(g, "Katharina", "Vennhorst", "1854")
    _marry(g, karl, Vennhorst)
    # Second document, different pattern -> a genuinely parallel evidence row.
    g.add_relationship(Relationship(
        type="spouse", person_a=karl.id, person_b=Vennhorst.id, confidence=0.9,
        evidence=_evidence("https://example.invalid/b.txt", "second_pattern"),
    ))

    assert len([
        rel for rel in g.relationships() if rel.type == "spouse"
    ]) == 2, "the fixture must carry a duplicated row, not one row"
    assert g.spouses_of(karl.id) == [Vennhorst.id]

    assert g.flag_multiple_spouses() == 0
    assert not any(
        n.startswith("Linked to ") for n in g.get_person(karl.id).notes
    )


def test_split_fused_spouses_costs_index_reads_not_a_scan_per_person(
    monkeypatch,
):
    """The O(n x e) shape the split used to pay: ``spouses_of`` full-scanned
    every relationship once per person, and ``children_of`` did the same for
    every split. It now reads the shared family index, so the pass walks
    ``relationships()`` once per topology state -- a handful of walks that
    scale with the number of SPLITS (each moves edges), never with the number
    of people inspected.

    The fixture keeps the split rare on purpose: 20 people, 3 fused, so the
    pre-index shape's >= 20 walks cannot hide behind split-driven rebuilds.
    Non-vacuity is pinned from both sides: the split must really act (splits
    > 0) and the pass must really ask per person (spouse reads >= people)."""
    g = PersonGraph()
    spouse_reads = {"count": 0}
    for index in range(20):
        person = g.get_or_create_person(f"Given{index:03d}", SURNAME, VARIANTS, 0)
        if index < 3:
            _marry(g, person, _spouse(g, f"Early{index}", "Vennhorst", "1800"))
            _marry(g, person, _spouse(g, f"Late{index}", "Zimmer", "1900"))
        else:
            _marry(g, person, _spouse(g, f"Only{index}", "Vennhorst", "1850"))

    people = len(list(g.people()))
    real_spouses_of = g.spouses_of

    def counting_spouses_of(person_id):
        spouse_reads["count"] += 1
        return real_spouses_of(person_id)

    monkeypatch.setattr(g, "spouses_of", counting_spouses_of)

    walks = {"count": 0}
    real_relationships = g.relationships

    def counting_relationships():
        walks["count"] += 1
        yield from real_relationships()

    monkeypatch.setattr(g, "relationships", counting_relationships)

    splits = g.split_fused_spouses()

    assert splits == 3, splits
    assert spouse_reads["count"] >= people, spouse_reads["count"]
    assert walks["count"] * 5 < people, (
        f"the split walked every relationship {walks['count']} times for "
        f"{people} people and {splits} splits; it must read the shared family "
        "index instead of scanning per person"
    )
