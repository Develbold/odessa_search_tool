"""Unit tests for PersonGraph.split_fused_spouses() and
PersonGraph.flag_multiple_spouses() -- the M035/S01 fused-spouse split.

A fused-spouse defect (INV-02's name-only identity matching) merges two
different same-named people into one Person node, each with their own
spouse of a different generation. The spouses' birth years sit more than
CONFLICTING_YEAR_GAP_THRESHOLD apart, which is the only signal left once
the people themselves have been fused. split_fused_spouses separates the
conflicting spouse clusters into distinct identities; flag_multiple_spouses
marks the legitimate remarriage survivors for human review.

M075/S01 adds the re-attribution path: when a conflicting spouse cluster is
provably foreign to the current identity (its stated birth years conflict
with the identity's own) and exactly one same-named descendant's stated birth
year positively agrees with it, the cluster's edges move onto that existing
descendant instead of minting a second node with the same stable_id. The
birth gate is positive and unique in both directions -- never a name guess --
and every refusal falls back to the pre-M075 split.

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


def _same_named_identity(graph, given, surname, birth_year, suffix):
    """A separate identity under the same name, forced apart by an
    identity suffix exactly as the crawl mints one from a conflicting
    document (M060/S05)."""
    person = graph.get_or_create_person(
        given, surname, VARIANTS, 1, identity_suffix=suffix,
    )
    graph.merge_person_attrs(person.id, birth_year=birth_year)
    return person


def _parent_of(graph, parent, child):
    graph.add_relationship(Relationship(
        type="parent-child", person_a=parent.id, person_b=child.id,
        confidence=0.9, evidence=_evidence(),
    ))


def _stable_ids(graph):
    return [graph.person_stable_id(person) for person in graph.people()]


def test_split_fused_spouses_reattributes_foreign_spouses_to_same_named_descendants():
    """docs/open_tasks.md section 86's measured shape: the fused patriarch
    holds his own wife (b. 1825) plus the son's (b. 1870) and the grandson's
    (b. 1914) wives. The son and grandson already exist as their own
    same-named nodes, so the two foreign edges belong on them -- not on two
    fresh nodes carrying the patriarch's same stable_id."""
    g = PersonGraph()
    patriarch = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    g.merge_person_attrs(patriarch.id, birth_year="1830")
    wife = _spouse(g, "Katharina", "Vennhorst", "1825")
    son_wife = _spouse(g, "Katharina", "Zimmer", "1870")
    grandson_wife = _spouse(g, "Katharina", "Farndstift", "1914")
    _marry(g, patriarch, wife)
    _marry(g, patriarch, son_wife)
    _marry(g, patriarch, grandson_wife)

    son = _same_named_identity(g, "Karl", SURNAME, "1867", "1867")
    grandson = _same_named_identity(g, "Karl", SURNAME, "1910", "1910")
    _parent_of(g, patriarch, son)
    _parent_of(g, son, grandson)
    # A child of the son's union whose father edge was fused onto the
    # patriarch: it must follow the son when the union is re-attributed.
    anna = g.get_or_create_person("Anna", SURNAME, VARIANTS, 2)
    _child_of(g, patriarch, anna, son_wife)

    people_before = len(list(g.people()))
    identity_before = g.identity_version
    topology_before = g.topology_version
    splits = g.split_fused_spouses()

    # No identity is minted: the foreign edges move onto existing nodes.
    assert splits == 0
    assert len(list(g.people())) == people_before
    assert g.spouses_of(patriarch.id) == [wife.id]
    assert g.spouses_of(son.id) == [son_wife.id]
    assert g.spouses_of(grandson.id) == [grandson_wife.id]
    # The foreign union's child followed the son; the patriarch keeps only
    # his own union's children (here: the son himself).
    assert set(g.children_of(son.id)) == {grandson.id, anna.id}
    assert anna.id not in g.children_of(patriarch.id)
    # Exactly one spouse row per surviving union: the fused copies moved, no
    # parallel evidence rows were left behind.
    spouse_rows = [
        frozenset({rel.person_a, rel.person_b})
        for rel in g.relationships()
        if rel.type == "spouse"
    ]
    assert spouse_rows.count(frozenset({son.id, son_wife.id})) == 1
    assert spouse_rows.count(frozenset({patriarch.id, son_wife.id})) == 0
    assert spouse_rows.count(frozenset({grandson.id, grandson_wife.id})) == 1
    assert spouse_rows.count(frozenset({patriarch.id, grandson_wife.id})) == 0
    # Every node still has its own stable_id: the fused-spouse residual is
    # gone rather than duplicated onto new same-stable_id nodes.
    stable_ids = _stable_ids(g)
    assert len(stable_ids) == len(set(stable_ids))
    # D085: a re-attribution mints no Person (identity counter unchanged) but
    # does move edges (topology counter bumped).
    assert g.identity_version == identity_before
    assert g.topology_version > topology_before
    # Idempotent: the re-attribution leaves no conflicting-spouse person and
    # a second call mutates nothing at all.
    topology_after_first = g.topology_version
    assert g.split_fused_spouses() == 0
    assert g.topology_version == topology_after_first


def test_split_fused_spouses_still_mints_when_no_same_named_descendant_agrees():
    """Control: the re-attribution gate is not a name guess. With no
    same-named descendant at all, the pre-M075 split remains -- a fresh
    identity carrying the SAME stable_id (the residual a human merges)."""
    g = PersonGraph()
    patriarch = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    g.merge_person_attrs(patriarch.id, birth_year="1830")
    _marry(g, patriarch, _spouse(g, "Katharina", "Vennhorst", "1825"))
    foreign_wife = _spouse(g, "Katharina", "Zimmer", "1870")
    _marry(g, patriarch, foreign_wife)

    splits = g.split_fused_spouses()

    assert splits == 1
    new_id = g.spouses_of(foreign_wife.id)[0]
    assert new_id != patriarch.id
    # The residual this slice collapses only when evidence allows it: the
    # minted identity shares the patriarch's stable_id.
    assert g.person_stable_id(g.get_person(new_id)) == g.person_stable_id(patriarch)


def test_split_fused_spouses_refuses_two_agreeing_descendants():
    """Two same-named descendants whose stated years both agree with the
    foreign spouse are an ambiguous choice. INV-02: fall back to the split
    rather than silently pick one."""
    g = PersonGraph()
    patriarch = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    g.merge_person_attrs(patriarch.id, birth_year="1830")
    _marry(g, patriarch, _spouse(g, "Katharina", "Vennhorst", "1825"))
    foreign_wife = _spouse(g, "Katharina", "Zimmer", "1870")
    _marry(g, patriarch, foreign_wife)

    older = _same_named_identity(g, "Karl", SURNAME, "1865", "1865")
    younger = _same_named_identity(g, "Karl", SURNAME, "1875", "1875")
    _parent_of(g, patriarch, older)
    _parent_of(g, patriarch, younger)

    assert g.split_fused_spouses() == 1
    assert g.spouses_of(foreign_wife.id)[0] not in (older.id, younger.id)


def test_split_fused_spouses_refuses_descendant_without_birth_year():
    """A same-named descendant that states no birth year is silence, never
    agreement: the edge must not move on the name alone."""
    g = PersonGraph()
    patriarch = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    g.merge_person_attrs(patriarch.id, birth_year="1830")
    _marry(g, patriarch, _spouse(g, "Katharina", "Vennhorst", "1825"))
    foreign_wife = _spouse(g, "Katharina", "Zimmer", "1870")
    _marry(g, patriarch, foreign_wife)

    son = g.get_or_create_person("Karl", SURNAME, VARIANTS, 1, identity_suffix="son")
    _parent_of(g, patriarch, son)

    assert g.split_fused_spouses() == 1
    assert g.spouses_of(foreign_wife.id)[0] != son.id


def test_split_fused_spouses_refuses_cluster_compatible_with_the_identity():
    """The foreign cluster must CONFLICT with the identity's own stated
    year. Two wives 34 years apart (1834/1868) around a man born 1850 are
    an ordinary remarriage: both are within the tolerance of his own year,
    so neither is re-attributed to a same-named descendant."""
    g = PersonGraph()
    patriarch = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    g.merge_person_attrs(patriarch.id, birth_year="1850")
    first_wife = _spouse(g, "Katharina", "Vennhorst", "1834")
    second_wife = _spouse(g, "Katharina", "Zimmer", "1868")
    _marry(g, patriarch, first_wife)
    _marry(g, patriarch, second_wife)

    # A same-named son whose stated year would otherwise positively agree
    # with the second wife (1866 vs 1868) -- the identity-conflict gate must
    # still refuse the move.
    son = _same_named_identity(g, "Karl", SURNAME, "1866", "1866")
    _parent_of(g, patriarch, son)

    assert g.split_fused_spouses() == 1
    assert g.spouses_of(second_wife.id)[0] != son.id


def test_split_fused_spouses_variant_table_widens_the_same_name_gate():
    """The optional variant table is the INV-02-sanctioned same-name route:
    a curated group link (Karl/Carl, Tannberg/Tannenberg) counts as the
    same name, and the identical birth-agreement gate still decides. Without
    the table the exact normalized-name comparison leaves the cluster a
    split instead."""

    def build():
        g = PersonGraph()
        patriarch = g.get_or_create_person("Karl", "Tannenberg", VARIANTS, 0)
        g.merge_person_attrs(patriarch.id, birth_year="1830")
        _marry(g, patriarch, _spouse(g, "Katharina", "Vennhorst", "1825"))
        foreign_wife = _spouse(g, "Katharina", "Zimmer", "1870")
        _marry(g, patriarch, foreign_wife)
        son = g.get_or_create_person(
            "Carl", "Tannberg", VARIANTS, 1, identity_suffix="1867",
        )
        g.merge_person_attrs(son.id, birth_year="1867")
        _parent_of(g, patriarch, son)
        return g, patriarch, foreign_wife, son

    exact, _, foreign_wife, son = build()
    assert exact.split_fused_spouses() == 1
    assert exact.spouses_of(foreign_wife.id)[0] != son.id

    widened, patriarch, foreign_wife, son = build()
    assert widened.split_fused_spouses(VARIANTS) == 0
    assert widened.spouses_of(son.id) == [foreign_wife.id]
    assert widened.spouses_of(patriarch.id) != [foreign_wife.id]


def test_split_fused_spouses_drops_duplicate_rows_when_the_descendant_already_has_them():
    """The destination may already record the union and the child (from its
    own sheet). The re-attribution must then drop the fused identity's
    stale rows, never add a parallel evidence row -- and still bump the
    topology counter because edges were removed."""
    g = PersonGraph()
    patriarch = g.get_or_create_person("Karl", SURNAME, VARIANTS, 0)
    g.merge_person_attrs(patriarch.id, birth_year="1830")
    _marry(g, patriarch, _spouse(g, "Katharina", "Vennhorst", "1825"))
    foreign_wife = _spouse(g, "Katharina", "Zimmer", "1870")
    _marry(g, patriarch, foreign_wife)

    son = _same_named_identity(g, "Karl", SURNAME, "1867", "1867")
    _parent_of(g, patriarch, son)
    _marry(g, son, foreign_wife)
    anna = g.get_or_create_person("Anna", SURNAME, VARIANTS, 2)
    _child_of(g, patriarch, anna, foreign_wife)
    _child_of(g, son, anna, foreign_wife)

    topology_before = g.topology_version
    splits = g.split_fused_spouses()

    assert splits == 0
    spouse_rows = [
        frozenset({rel.person_a, rel.person_b})
        for rel in g.relationships()
        if rel.type == "spouse"
    ]
    assert spouse_rows.count(frozenset({son.id, foreign_wife.id})) == 1
    assert spouse_rows.count(frozenset({patriarch.id, foreign_wife.id})) == 0
    child_rows = [
        (rel.person_a, rel.person_b)
        for rel in g.relationships()
        if rel.type == "parent-child"
    ]
    assert child_rows.count((son.id, anna.id)) == 1
    assert child_rows.count((patriarch.id, anna.id)) == 0
    assert g.topology_version > topology_before


def test_split_fused_spouses_no_year_spouse_is_not_split_remarriage():    # Vennhorst (b. 1854) + Farndstift (no year): a no-year spouse conflicts with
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
