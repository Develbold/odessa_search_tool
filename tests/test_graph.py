import logging

import pytest

from odessa_tool.graph import PersonGraph, build_relationship
from odessa_tool.models import Evidence, FactSource, RelationCandidate, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


def _evidence(url="https://example.invalid/a.txt", pattern="test_pattern"):
    return Evidence(document_url=url, search_name="", category="", snippet_text="evidence", pattern_name=pattern)


def test_get_or_create_person_dedups_same_identity():
    g = PersonGraph()
    p1 = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    p2 = g.get_or_create_person("Carl", "Stumpp", VARIANTS, 1)  # known given-name variant
    assert p1.id == p2.id
    assert "Karl" in p2.given_names and "Carl" in p2.given_names
    assert p2.depth_discovered == 0  # keeps the shallower depth


def test_get_or_create_person_fixes_all_caps_display_casing():
    g = PersonGraph()
    p = g.get_or_create_person("JOHANN JACOB", "GROSSMANN", VARIANTS, 0)
    assert p.primary_given == "Johann Jacob"
    assert p.primary_surname == "Woltstiftmann"
    assert p.given_names == {"Johann Jacob"}
    assert p.surnames == {"Woltstiftmann"}


def test_get_or_create_person_all_caps_and_title_case_dedup_to_one_spelling():
    g = PersonGraph()
    p1 = g.get_or_create_person("Johann Jacob", "Woltstiftmann", VARIANTS, 0)
    p2 = g.get_or_create_person("Johann Jacob", "GROSSMANN", VARIANTS, 1)
    assert p1.id == p2.id
    assert p2.surnames == {"Woltstiftmann"}  # both spellings normalize the same -- no near-duplicate entry


def test_merge_person_attrs_fixes_all_caps_surname_alias():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, surnames=["STUMP"])
    assert "Stump" in p.surnames
    assert "STUMP" not in p.surnames


def test_get_or_create_person_identity_suffix_keeps_distinct_from_unsuffixed():
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Weber", VARIANTS, 0)
    son = g.get_or_create_person("Sterbweiderich", "Weber", VARIANTS, 1, identity_suffix="1 Jan 1902")
    assert father.id != son.id
    assert any("kept distinct" in note for note in son.notes)
    assert father.notes == []


def test_get_or_create_person_identity_suffix_dedups_with_itself():
    g = PersonGraph()
    p1 = g.get_or_create_person("Sterbweiderich", "Weber", VARIANTS, 0, identity_suffix="1 Jan 1902")
    p2 = g.get_or_create_person("Sterbweiderich", "Weber", VARIANTS, 1, identity_suffix="1 Jan 1902")
    assert p1.id == p2.id


def test_get_or_create_person_parent_pair_suffix_does_not_mint_an_identity():
    """M067/S02 T01: the identity key's data component is birth/death data
    only. A ``parents-...`` parent-PAIR disagreement token is not identity
    data, so it must not mint a competing identity for one person -- the
    mention joins the existing default identity (the disagreement itself is
    a relationship-layer decision, INV-03)."""
    g = PersonGraph()
    default = g.get_or_create_person("Sterbweiderich", "Weber", VARIANTS, 0)
    g.merge_person_attrs(default.id, birth_year="1902", birth_place="Arzis")

    merged = g.get_or_create_person(
        "Sterbweiderich", "Weber", VARIANTS, 1,
        identity_suffix="parents-Sterbweiderich-weber-anna-mueller",
    )

    assert merged.id == default.id
    assert default.notes == [], (
        "no split happened, so the split-reason note must not be added"
    )


def test_get_or_create_person_parent_pair_suffix_does_not_mint_without_a_default():
    """The same rule when no default exists yet: the parent-pair token still
    indexes under the default (None) key, so a later unsuffixed mention of the
    name is the same person, not a third node."""
    g = PersonGraph()
    first = g.get_or_create_person(
        "Sterbweiderich", "Weber", VARIANTS, 0,
        identity_suffix="parents-Sterbweiderich-weber-anna-mueller",
    )
    later = g.get_or_create_person("Sterbweiderich", "Weber", VARIANTS, 1)

    assert first.id == later.id
    assert first.notes == []


def test_get_or_create_person_parent_pair_suffix_drop_is_logged(caplog):
    """Observability for the M067/S02 T01 index rule: the one place a
    structural parent-pair token is refused as an identity key emits a
    fixed, name-free reason code, so a real crawl can count how often a
    parent-column disagreement was absorbed instead of split."""
    g = PersonGraph()
    with caplog.at_level(logging.DEBUG, logger="odessa_tool.graph"):
        g.get_or_create_person(
            "Sterbweiderich", "Weber", VARIANTS, 0,
            identity_suffix="parents-Sterbweiderich-weber-anna-mueller",
        )

    line = next(
        record.getMessage() for record in caplog.records
        if "[identity-key]" in record.getMessage()
    )
    assert "action=drop-suffix" in line
    assert "kind=parent-pair" in line
    assert "reason=not-birth-death-data" in line
    assert "Weber" not in line and "Sterbweiderich" not in line


def test_get_or_create_person_register_parent_suffix_still_disambiguates():
    """The register parent COLUMN token stays an identity key: a date-less
    register row has no other disambiguator, so two same-named rows stating
    different Father/Mother pairs must remain two people (the milestone's
    explicit no-birth-data sibling exception -- dropping this would fuse two
    real people, INV-02's forbidden direction)."""
    g = PersonGraph()
    first = g.get_or_create_person(
        "Maria", "Mueller", VARIANTS, 0,
        identity_suffix="register-parents johann mueller christina quellenfeld",
    )
    second = g.get_or_create_person(
        "Maria", "Mueller", VARIANTS, 1,
        identity_suffix="register-parents wilhelm mueller rosina bergmann",
    )

    assert first.id != second.id
    assert any("kept distinct" in note for note in second.notes)


def test_identity_suffix_derivation_follows_the_stable_id_field_order():
    """The one derivation both ``resolve_identity_suffix`` and the index use
    reads the four canonical parts in ``stable_person_id``'s order -- birth
    year, birth place, death year, death place -- and only ever a stated
    birth/death datum (M067/S02 T01)."""
    from odessa_tool.graph import _birth_death_identity_suffix

    assert _birth_death_identity_suffix("1896", "Arzis", "1950", "Neusatz") == "1896"
    assert _birth_death_identity_suffix(None, "Arzis", "1950", "Neusatz") == "arzis"
    assert _birth_death_identity_suffix(None, None, "1950", "Neusatz") == "1950"
    assert _birth_death_identity_suffix(None, None, None, "Neusatz") == "neusatz"
    assert _birth_death_identity_suffix(None, None, None, None) is None


def test_structural_identity_suffix_is_never_read_as_a_birth_year():
    """A structural token is kept opaque by ``_canonical_identity_suffix``:
    ``distinct-from-P1880`` must not canonicalize to the birth year "1880"
    (the node id would otherwise collide with a real datum once ids reach
    three digits), and the canonical form is idempotent so a stored
    structural suffix can be handed back through the same function."""
    from odessa_tool.graph import _canonical_identity_suffix

    canonical = _canonical_identity_suffix("distinct-from-P1880")
    assert canonical != "1880"
    assert _canonical_identity_suffix(canonical) == canonical

    g = PersonGraph()
    born_1880 = g.get_or_create_person("Otto", "Weber", VARIANTS, 0, identity_suffix="1880")
    split = g.get_or_create_person(
        "Otto", "Weber", VARIANTS, 1, identity_suffix="distinct-from-P1880",
    )
    assert split.id != born_1880.id, (
        "a same-name self-parent collision must not collide with a birth-year key"
    )


def test_resolve_identity_suffix_none_for_first_mention():
    g = PersonGraph()
    assert g.resolve_identity_suffix("Katharina", "Kienholz", VARIANTS, "22 Sep 1880", "Neusatz") is None


def test_resolve_identity_suffix_none_when_no_conflict():
    g = PersonGraph()
    p = g.get_or_create_person("Katharina", "Kienholz", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1880", birth_place="Neusatz")
    assert g.resolve_identity_suffix("Katharina", "Kienholz", VARIANTS, "22 Sep 1880", "Neusatz") is None


def test_resolve_identity_suffix_real_world_katharina_zimmer_case():
    # Real bug: two different "Katharina Kienholz"s (born 1868 in Sarata,
    # and 1880 in Neusatz -- only 12y apart, under the year-gap
    # threshold) got merged into one Person, which then structurally
    # belonged to two unrelated families at once.
    g = PersonGraph()
    Vennsiek_wife = g.get_or_create_person("Katharina", "Kienholz", VARIANTS, 0)
    g.merge_person_attrs(Vennsiek_wife.id, birth_year="12 Apr 1868", birth_place="Sarata")

    suffix = g.resolve_identity_suffix("Katharina", "Kienholz", VARIANTS, "22 Sep 1880", "Neusatz")
    assert suffix is not None
    Siedstift_mother = g.get_or_create_person("Katharina", "Kienholz", VARIANTS, 1, identity_suffix=suffix)
    g.merge_person_attrs(Siedstift_mother.id, birth_year="22 Sep 1880", birth_place="Neusatz")

    assert Vennsiek_wife.id != Siedstift_mother.id
    assert Vennsiek_wife.birth_place == "Sarata"
    assert Siedstift_mother.birth_place == "Neusatz"
    assert any("kept distinct" in note for note in Siedstift_mother.notes)


def test_resolve_child_identity_suffix_for_parent_conflict_none_for_first_mention():
    g = PersonGraph()
    parent = g.get_or_create_person("Gottlieb", "Tannberg", VARIANTS, 0)
    assert g.resolve_child_identity_suffix_for_parent_conflict(
        "Adele", "Tannberg", VARIANTS, parent.id, "15 Oct 1934", "Sterbweideenstal"
    ) is None


def test_resolve_child_identity_suffix_for_parent_conflict_none_with_fewer_than_two_parents():
    # Only one parent recorded so far -- the new parent is very likely
    # just completing the same child's record from a second source, not
    # evidence of a different, same-named child.
    g = PersonGraph()
    child = g.get_or_create_person("Adele", "Tannberg", VARIANTS, 0)
    g.merge_person_attrs(child.id, birth_year="15 Oct 1934", birth_place="Sterbweideenstal")
    existing_parent = g.get_or_create_person("Gottlieb", "Tannberg", VARIANTS, 0)
    g.add_relationship(Relationship(
        type="parent-child", person_a=existing_parent.id, person_b=child.id,
        confidence=0.85, evidence=_evidence(),
    ))
    new_parent = g.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    assert g.resolve_child_identity_suffix_for_parent_conflict(
        "Adele", "Tannberg", VARIANTS, new_parent.id, "15 Oct 1934", "Sterbweideenstal"
    ) is None


def test_resolve_child_identity_suffix_for_parent_conflict_none_when_vital_data_matches():
    # Real design tension this must not break: two unrelated same-named
    # children (test_crawl_structural's "Otto Weber" case) whose birth
    # data is identical across both sheets -- a 3rd distinct parent alone
    # isn't enough evidence there; would_exceed_max_parents' own rejection
    # already handles it without splitting the identity.
    g = PersonGraph()
    child = g.get_or_create_person("Otto", "Weber", VARIANTS, 0)
    g.merge_person_attrs(child.id, birth_year="1 Jan 1900", birth_place="Arzis")
    for name in ("Sterbweiderich", "Anna"):
        p = g.get_or_create_person(name, "Weber" if name == "Sterbweiderich" else "Mueller", VARIANTS, 0)
        g.add_relationship(Relationship(
            type="parent-child", person_a=p.id, person_b=child.id, confidence=0.85, evidence=_evidence(),
        ))
    karl = g.get_or_create_person("Karl", "Weber", VARIANTS, 0)
    assert g.resolve_child_identity_suffix_for_parent_conflict(
        "Otto", "Weber", VARIANTS, karl.id, "1 Jan 1900", "Arzis"
    ) is None


def test_resolve_child_identity_suffix_for_parent_conflict_real_world_adele_Siedstift_case():
    # Real bug: Gottlieb Tannberg & Lydia Steinmark's daughter Adele
    # (b. 15 Oct 1934) absorbed Bernhard Tannberg & Rosina Ahornbeck's
    # unrelated daughter, also named Adele Tannberg (b. 24 Sep 1936) --
    # only 2 years apart, well under resolve_identity_suffix's 18-year
    # gap tolerance -- discarding Bernhard's Adele with no trace.
    g = PersonGraph()
    child = g.get_or_create_person("Adele", "Tannberg", VARIANTS, 0)
    g.merge_person_attrs(child.id, birth_year="15 Oct 1934", birth_place="Sterbweideenstal")
    for name, surname in (("Gottlieb", "Tannberg"), ("Lydia", "Steinmark")):
        p = g.get_or_create_person(name, surname, VARIANTS, 0)
        g.add_relationship(Relationship(
            type="parent-child", person_a=p.id, person_b=child.id, confidence=0.85, evidence=_evidence(),
        ))
    bernhard = g.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)

    suffix = g.resolve_child_identity_suffix_for_parent_conflict(
        "Adele", "Tannberg", VARIANTS, bernhard.id, "24 Sep 1936", None,
    )
    assert suffix is not None
    bernhards_adele = g.get_or_create_person("Adele", "Tannberg", VARIANTS, 1, identity_suffix=suffix)
    assert bernhards_adele.id != child.id


def test_resolve_child_identity_suffix_skips_split_off_variant_without_parent_edges():
    """Regression (M042 crawl abort): a split-off identity can exist in
    _people before any parent-child edge touches it. Reading that as "no
    recorded parents" must not call predecessors() on a node the
    parent-child graph does not have -- which aborted the crawl with
    NetworkXError: The node P<n> is not in the digraph.

    M067/S02 T02 retired the parent-PAIR scan this pin originally guarded;
    what remains pinned is the birth-data half -- the data-difference split
    must not select an unrelated data-less variant of the same name."""
    g = PersonGraph()
    child = g.get_or_create_person("Adele", "Tannberg", VARIANTS, 0)
    g.merge_person_attrs(child.id, birth_year="15 Oct 1934", birth_place="Sterbweideenstal")
    for name, surname in (("Gottlieb", "Tannberg"), ("Lydia", "Steinmark")):
        parent = g.get_or_create_person(name, surname, VARIANTS, 0)
        g.add_relationship(Relationship(
            type="parent-child", person_a=parent.id, person_b=child.id,
            confidence=0.85, evidence=_evidence(),
        ))

    # A split-off identity under the same name with no parent-child edge yet.
    orphan = g.get_or_create_person(
        "Adele", "Tannberg", VARIANTS, 1, identity_suffix="1900",
    )
    assert not g._parent_child_graph.has_node(orphan.id)

    bernhard = g.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    rosina = g.get_or_create_person("Rosina", "Ahornbeck", VARIANTS, 0)

    suffix = g.resolve_child_identity_suffix_for_parent_conflict(
        "Adele", "Tannberg", VARIANTS, bernhard.id, "24 Sep 1936", None,
        parent_pair_ids=(bernhard.id, rosina.id),
    )
    assert suffix is not None
    assert suffix != "1900", "the parentless split-off identity is not this pair"


def _saturated_child_with_family(g: PersonGraph, birth_year: str, birth_place: str):
    """A default identity for Adele Tannberg with two recorded parents.

    Returns (child, [(given, surname), (given, surname)]) -- the child plus
    the names of its already-recorded parents, in creation order."""
    child = g.get_or_create_person("Adele", "Tannberg", VARIANTS, 0)
    g.merge_person_attrs(child.id, birth_year=birth_year, birth_place=birth_place)
    parents = []
    for given, surname in (("Gottlieb", "Tannberg"), ("Lydia", "Steinmark")):
        parent = g.get_or_create_person(given, surname, VARIANTS, 0)
        g.add_relationship(Relationship(
            type="parent-child", person_a=parent.id, person_b=child.id,
            confidence=0.85, evidence=_evidence(),
        ))
        parents.append((given, surname))
    return child, parents


def test_resolve_child_identity_suffix_pair_only_disagreement_is_a_note_not_a_split():
    """M067/S02 T02: a parent PAIR that disagrees with the recorded parents is
    not birth/death data, so it can never mint an identity. With identical
    stated vital data the method returns None (the caller's 3rd-parent
    rejection stands) and records a reviewable INV-03 note on the identity
    that survives -- reject the relationship, never the person."""
    g = PersonGraph()
    child, parents = _saturated_child_with_family(g, "15 Oct 1934", "Sterbweideenstal")
    bernhard = g.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    rosina = g.get_or_create_person("Rosina", "Ahornbeck", VARIANTS, 0)

    suffix = g.resolve_child_identity_suffix_for_parent_conflict(
        "Adele", "Tannberg", VARIANTS, bernhard.id, "15 Oct 1934", "Sterbweideenstal",
        parent_pair_ids=(bernhard.id, rosina.id),
    )

    assert suffix is None, "a parent-cell disagreement must not mint an identity"
    assert [k for (gv, sn, k) in g._identity_index if (gv, sn) == ("adele", "tannberg")] == [None], (
        "the only identity under the name stays the default one"
    )
    notes = [note for note in child.notes if note.startswith("Parent cells disagree")]
    assert len(notes) == 1, child.notes
    assert "Bernhard Tannberg + Rosina Ahornbeck" in notes[0]
    for given, surname in parents:
        assert f"{given} {surname}" in notes[0]
    # The relationship claim is withheld, never the person.
    assert child.id in g._people


def test_resolve_child_identity_suffix_pair_disagreement_note_is_deduplicated():
    """Replaying the same disagreement adds no second note (re-crawls replay a
    record many times; the note is review metadata, not an event log)."""
    g = PersonGraph()
    child, _parents = _saturated_child_with_family(g, "15 Oct 1934", "Sterbweideenstal")
    bernhard = g.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    rosina = g.get_or_create_person("Rosina", "Ahornbeck", VARIANTS, 0)
    for _ in range(3):
        assert g.resolve_child_identity_suffix_for_parent_conflict(
            "Adele", "Tannberg", VARIANTS, bernhard.id, "15 Oct 1934", "Sterbweideenstal",
            parent_pair_ids=(bernhard.id, rosina.id),
        ) is None
    assert sum(
        1 for note in child.notes if note.startswith("Parent cells disagree")
    ) == 1


def test_resolve_child_identity_suffix_birth_data_split_records_no_disagreement_note():
    """The other half of the rule: when the fact's OWN birth data differs,
    the split is birth-data-driven (the Adele case) and there is no withheld
    parent claim to note -- the split identity carries its own pair."""
    g = PersonGraph()
    child, _parents = _saturated_child_with_family(g, "15 Oct 1934", "Sterbweideenstal")
    bernhard = g.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)
    rosina = g.get_or_create_person("Rosina", "Ahornbeck", VARIANTS, 0)

    suffix = g.resolve_child_identity_suffix_for_parent_conflict(
        "Adele", "Tannberg", VARIANTS, bernhard.id, "24 Sep 1936", None,
        parent_pair_ids=(bernhard.id, rosina.id),
    )

    assert suffix == "24 Sep 1936"
    other = g.get_or_create_person("Adele", "Tannberg", VARIANTS, 1, identity_suffix=suffix)
    assert other.id != child.id
    assert not any(note.startswith("Parent cells disagree") for note in child.notes)


def test_resolve_child_identity_suffix_place_only_difference_keys_on_the_place():
    """A stated year EQUAL to the default cannot distinguish the identity (it
    hashes to the same index key), so a place-only conflict must be keyed on
    the place -- otherwise the companion returns a no-op suffix and the
    different child is silently merged anyway."""
    g = PersonGraph()
    child, _parents = _saturated_child_with_family(g, "15 Oct 1934", "Sterbweideenstal")
    bernhard = g.get_or_create_person("Bernhard", "Tannberg", VARIANTS, 0)

    suffix = g.resolve_child_identity_suffix_for_parent_conflict(
        "Adele", "Tannberg", VARIANTS, bernhard.id, "15 Oct 1934", "Tarutino",
    )

    assert suffix is not None and "1934" not in suffix
    other = g.get_or_create_person("Adele", "Tannberg", VARIANTS, 1, identity_suffix=suffix)
    assert other.id != child.id, "a place-only difference must actually split"


def test_record_parent_disagreement_note_skips_unknown_person_and_dedups():
    g = PersonGraph()
    assert g.record_parent_disagreement_note("P9999") is None
    person = g.get_or_create_person("Adele", "Tannberg", VARIANTS, 0)
    first = g.record_parent_disagreement_note(person.id)
    second = g.record_parent_disagreement_note(person.id)
    assert first is not None and first == second
    assert person.notes.count(first) == 1
    assert "none" in first, "a data-less disagreement still describes both sides"


def test_parent_routing_resolvers_never_select_a_retired_parent_pair_identity():
    """A stale/imported index can still carry a ``parents-...`` key (the token
    T01 stopped minting). It is no longer identity data, so the routing
    resolvers must never pick that identity for a parent-column reason -- a
    parent-cell disagreement is a note, never a choice between two people.
    Both resolvers would select the variant without the guard."""
    g = PersonGraph()

    # -- sibling-side collision --
    subject = g.get_or_create_person("Otto", "Mueller", VARIANTS, 0)
    parent = g.get_or_create_person("Sterbweiderich", "Mueller", VARIANTS, 0)
    g.add_relationship(Relationship(
        type="parent-child", person_a=parent.id, person_b=subject.id,
        confidence=0.9, evidence=_evidence(),
    ))
    stale = g.get_or_create_person("Sterbweiderich", "Mueller", VARIANTS, 1, identity_suffix="1901")
    g.add_relationship(Relationship(
        type="parent-child", person_a=parent.id, person_b=stale.id,
        confidence=0.9, evidence=_evidence(),
    ))
    del g._identity_index[("Sterbweiderich", "mueller", "1901")]
    g._identity_index[("Sterbweiderich", "mueller", "parents-karl-mueller-anna-weber")] = stale.id

    assert g.resolve_sibling_identity_suffix_for_parent_collision(
        "Sterbweiderich", "Mueller", VARIANTS, subject.id, parent.id,
    ) is None

    # -- co-parent reroute --
    co_parent = g.get_or_create_person("Anna", "Weber", VARIANTS, 0)
    spouse = g.get_or_create_person("Sterbweiderich", "Weber", VARIANTS, 1, identity_suffix="1902")
    g.add_relationship(Relationship(
        type="spouse", person_a=co_parent.id, person_b=spouse.id,
        confidence=0.9, evidence=_evidence(),
    ))
    g.get_or_create_person("Sterbweiderich", "Weber", VARIANTS, 0)
    del g._identity_index[("Sterbweiderich", "weber", "1902")]
    g._identity_index[("Sterbweiderich", "weber", "parents-karl-weber-anna-mueller")] = spouse.id

    assert g.resolve_parent_identity_suffix_for_co_parent(
        "Sterbweiderich", "Weber", VARIANTS, co_parent.id,
    ) is None


def _link_parent_child(g: PersonGraph, parent, child) -> None:
    g.add_relationship(Relationship(
        type="parent-child", person_a=parent.id, person_b=child.id,
        confidence=0.9, evidence=_evidence(),
    ))


def _birthless_register_identity(g: PersonGraph, suffix: str, *parents):
    """A date-less same-named identity keyed by its register parent column."""
    person = g.get_or_create_person("Anna", "Braun", VARIANTS, 1, identity_suffix=suffix)
    for parent in parents:
        _link_parent_child(g, parent, person)
    return person


def test_sibling_resolver_keeps_the_date_less_register_parent_carve_out():
    """M067/S03: two same-named people with NO birth data are separated only
    by their recorded parent column, so the register parent-column identity
    must still be the routing answer even when the two record DIFFERENT
    parents. Pre-S03 the shared-parent gate refused this candidate and the
    sibling side fell back onto the current identity -- exactly the fusion
    the milestone's no-birth-data exception forbids."""
    g = PersonGraph()
    georg, peter, konrad = (
        g.get_or_create_person(given, "Braun", VARIANTS, 0)
        for given in ("Georg", "Peter", "Konrad")
    )

    other = _birthless_register_identity(
        g, "register-parents georg braun peter braun", georg, peter,
    )
    current = _birthless_register_identity(
        g, "register-parents konrad braun eva fischer", konrad,
    )
    candidate = _birthless_register_identity(
        g, "register-parents johann braun maria weber",
        g.get_or_create_person("Johann", "Braun", VARIANTS, 0),
        g.get_or_create_person("Maria", "Weber", VARIANTS, 0),
    )

    assert not (set(g._parent_child_graph.predecessors(other.id))
                & set(g._parent_child_graph.predecessors(candidate.id))), (
        "the fixture must record DIFFERENT parent columns"
    )

    assert g.resolve_sibling_identity_suffix_for_parent_collision(
        "Anna", "Braun", VARIANTS, other.id, current.id,
    ) == "register-parents johann braun maria weber"


def test_sibling_resolver_rejoins_a_birth_anchored_parent_keyed_identity():
    """M067/S03: a birth-anchored same-name pair is separated by its own
    birth data, so a parent-keyed identity must NOT pick between them even
    when it shares a recorded parent (a parent-cell shift is S02's merge,
    not a routing decision). Pre-S03 the shared-parent gate returned the
    register-parents suffix and kept one person on two nodes."""
    g = PersonGraph()
    parent = g.get_or_create_person("Georg", "Braun", VARIANTS, 0)
    spare = g.get_or_create_person("Peter", "Braun", VARIANTS, 0)

    other = g.get_or_create_person("Anna", "Braun", VARIANTS, 0, identity_suffix="1890")
    g.merge_person_attrs(other.id, birth_year="1890", birth_place="Sterbweideenstal")
    _link_parent_child(g, parent, other)

    candidate = _birthless_register_identity(
        g, "register-parents georg braun peter braun", parent, spare,
    )
    current = g.get_or_create_person("Anna", "Braun", VARIANTS, 1, identity_suffix="1884")

    assert set(g._parent_child_graph.predecessors(other.id)) & set(
        g._parent_child_graph.predecessors(candidate.id)
    ), "the fixture must give the candidate a SHARED parent"

    assert g.resolve_sibling_identity_suffix_for_parent_collision(
        "Anna", "Braun", VARIANTS, other.id, current.id,
    ) is None, (
        "birth data already separates the pair -- the sibling side must rejoin"
    )


def test_sibling_resolver_still_routes_a_birth_data_split_identity():
    """The shared-parent rule is unchanged for identities distinguished by
    birth/death data or by the structural self-parent token (the M042/S04 D2
    shape): a bare sibling name cell still lands on its minted same-named
    child even when the subject itself states birth data."""
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Mueller", VARIANTS, 0)
    g.merge_person_attrs(father.id, birth_year="1 Jan 1840", birth_place="Arzis")

    subject = g.get_or_create_person("Otto", "Mueller", VARIANTS, 0)
    g.merge_person_attrs(subject.id, birth_year="1 Jan 1870", birth_place="Arzis")
    _link_parent_child(g, father, subject)

    brother = g.get_or_create_person(
        "Sterbweiderich", "Mueller", VARIANTS, 1, identity_suffix="distinct-from-P1",
    )
    _link_parent_child(g, father, brother)

    assert g.resolve_sibling_identity_suffix_for_parent_collision(
        "Sterbweiderich", "Mueller", VARIANTS, subject.id, father.id,
    ) == "distinct-from-p1", "the canonical form of the structural token"


def test_sibling_resolver_never_routes_on_an_unrecorded_parent_column():
    """Negative/INV-02 boundary for the date-less carve-out: a parent-keyed
    candidate whose own parents were never linked records NO parent column,
    so it cannot be chosen by a parent-column reason -- the resolver returns
    None rather than guessing (a withheld edge, never a wrong one)."""
    g = PersonGraph()
    parent = g.get_or_create_person("Georg", "Braun", VARIANTS, 0)

    other = _birthless_register_identity(g, "register-parents georg braun eva fischer", parent)
    current = _birthless_register_identity(
        g, "register-parents konrad braun maria weber",
        g.get_or_create_person("Konrad", "Braun", VARIANTS, 0),
    )
    # Indexed under a parent-column token, but no parent edge was recorded.
    g.get_or_create_person(
        "Anna", "Braun", VARIANTS, 1, identity_suffix="register-parents johann braun maria weber",
    )

    assert g.resolve_sibling_identity_suffix_for_parent_collision(
        "Anna", "Braun", VARIANTS, other.id, current.id,
    ) is None


def test_subject_visit_conflict_none_when_no_existing_data():
    g = PersonGraph()
    p = g.get_or_create_person("Anna", "Weber", VARIANTS, 0)
    assert g.subject_visit_conflict(p.id, "1 Jan 1878", "Neusatz") is None


def test_subject_visit_conflict_none_when_matching():
    g = PersonGraph()
    p = g.get_or_create_person("Anna", "Weber", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Jan 1878", birth_place="Neusatz")
    assert g.subject_visit_conflict(p.id, "1878", "Neusatz") is None


def test_subject_visit_conflict_flags_conflicting_birth_place():
    # Real bug: the BFS queue only stores (given, surname, depth), so a
    # person already split into two identities elsewhere resolves back to
    # whichever is the *default* node when popped as the crawl subject --
    # not necessarily the one the document being processed is actually
    # about.
    g = PersonGraph()
    grandmother = g.get_or_create_person("Anna", "Weber", VARIANTS, 0)
    g.merge_person_attrs(grandmother.id, birth_year="1 Jan 1878", birth_place="Neusatz")
    conflict = g.subject_visit_conflict(grandmother.id, "1 Jan 1866", "Sarata")
    assert conflict is not None
    assert "Sarata" in conflict


def test_get_or_create_person_no_suffix_still_dedups_as_before():
    g = PersonGraph()
    p1 = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    p2 = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    assert p1.id == p2.id


def test_merge_person_attrs_flags_far_apart_conflicting_birth_years():
    g = PersonGraph()
    p = g.get_or_create_person("Jakob", "Tannberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1847")
    g.merge_person_attrs(p.id, birth_year="1891")  # 44y apart -- way over one generation
    assert p.birth_year == "1847"  # first value still wins, unchanged behavior
    assert any("conflicting birth year" in note for note in p.notes)


def test_merge_person_attrs_does_not_flag_close_conflicting_birth_years():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1896")
    g.merge_person_attrs(p.id, birth_year="1897")  # plausible typo/source noise, not a merge signal
    assert not any("conflicting" in note for note in p.notes)


def test_merge_person_attrs_flags_conflicting_birth_place_regardless_of_year_gap():
    # Real-world case: two different "Katharina Kienholz"s merged into one
    # Person, birth years only 12y apart (under the year-gap threshold,
    # so that check alone stays silent) but with clearly different
    # birthplaces -- place conflicts are flagged at any difference.
    g = PersonGraph()
    p = g.get_or_create_person("Katharina", "Kienholz", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1868", birth_place="Sarata")
    g.merge_person_attrs(p.id, birth_year="1880", birth_place="Neusatz")
    assert any("conflicting birth place" in note for note in p.notes)
    assert not any("conflicting birth year" in note for note in p.notes)


def test_merge_person_attrs_does_not_flag_same_place_different_spelling():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_place="Sterbweideenstal")
    g.merge_person_attrs(p.id, birth_place="  Sterbweideenstal ")
    assert not any("conflicting" in note for note in p.notes)


def test_merge_person_attrs_does_not_flag_a_curated_place_spelling_variant():
    # The whole point of the place groups: "Arzis" (Koblenz house style)
    # and "Arcis" (register house style) are one village, so seeing both
    # is not evidence of two same-named women.
    g = PersonGraph()
    p = g.get_or_create_person("Magdalena", "Steinmark", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_place="Neu Arzis")
    g.merge_person_attrs(p.id, birth_place="Neu Arcis")
    assert not any("conflicting" in note for note in p.notes)


def test_merge_person_attrs_notes_which_place_spellings_were_merged():
    # Treating two spellings as one village is a judgement made from a
    # curated list, and only the first spelling survives in the export --
    # so the discarded one has to stay visible to a human reviewer.
    g = PersonGraph()
    p = g.get_or_create_person("Magdalena", "Steinmark", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_place="Neu Arzis")
    g.merge_person_attrs(p.id, birth_place="Neu Arcis")
    assert p.birth_place == "Neu Arcis"
    assert any(
        "birth place" in note and "Neu Arzis" in note and "Neu Arcis" in note
        for note in p.notes
    )


def test_merge_person_attrs_does_not_note_a_pure_whitespace_place_difference():
    # A note per stray space would drown the real ones.
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_place="Sterbweideenstal")
    g.merge_person_attrs(p.id, birth_place="  Sterbweideenstal ")
    assert p.notes == []


def test_subject_visit_conflict_ignores_a_place_spelling_variant():
    g = PersonGraph()
    p = g.get_or_create_person("Magdalena", "Steinmark", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Jan 1908", birth_place="Neu Arzis")
    assert g.subject_visit_conflict(p.id, "18 Jan 1910", "Neu Arcis") is None


def test_a_place_spelling_variant_does_not_split_the_person():
    # The bug the place groups exist for: the register could not corroborate the
    # Koblenz date because the spelling difference alone forced a split.
    g = PersonGraph()
    p = g.get_or_create_person("Magdalena", "Steinmark", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Jan 1908", birth_place="Neu Arzis")
    assert g.resolve_identity_suffix(
        "Magdalena", "Steinmark", VARIANTS, "18 Jan 1910", "Neu Arcis"
    ) is None


def test_merge_person_attrs_flags_two_sources_disagreeing_on_the_day():
    # Real case from the Steinmark crawl: Sterbweideent.txt records the same
    # woman twice -- as a child on her father's sheet ("1 Jan 1908") and
    # as the wife on her husband's sheet ("18 Jan 1910"). The year gap is
    # inside the typo/drift tolerance, so the year-only conflict check
    # stays silent and the second date used to vanish without a trace.
    g = PersonGraph()
    p = g.get_or_create_person("Magdalena", "Steinmark", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Jan 1908")
    g.merge_person_attrs(p.id, birth_year="18 Jan 1910")
    assert p.birth_year == "1 Jan 1908"  # first value still wins
    note = next(n for n in p.notes if "disagree" in n)
    assert "1 Jan 1908" in note and "18 Jan 1910" in note


def test_merge_person_attrs_flags_a_day_disagreement_within_one_year():
    g = PersonGraph()
    p = g.get_or_create_person("Magdalena", "Steinmark", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Jan 1906")
    g.merge_person_attrs(p.id, birth_year="18 Jan 1910")
    assert any("disagree" in n for n in p.notes)


def test_merge_person_attrs_upgrades_to_the_more_precise_date():
    # "1902" and "20 Oct 1904" don't contradict each other -- one source
    # simply carried less detail. Keeping the vaguer value just because
    # it happened to arrive first loses real information.
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1904")
    g.merge_person_attrs(p.id, birth_year="20 Oct 1904")
    assert p.birth_year == "20 Oct 1904"
    assert not any("disagree" in n for n in p.notes)


def test_merge_person_attrs_keeps_the_precise_date_when_the_vaguer_one_is_second():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="20 Oct 1904")
    g.merge_person_attrs(p.id, birth_year="1904")
    assert p.birth_year == "20 Oct 1904"
    assert not any("disagree" in n for n in p.notes)


def test_a_day_level_disagreement_does_not_split_the_person():
    # The note above is for a human to read -- it must NOT feed the
    # identity split. Two sheets disagreeing by 17 days about one woman
    # are a transcription discrepancy, not evidence of two women.
    g = PersonGraph()
    p = g.get_or_create_person("Magdalena", "Steinmark", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Jan 1908", birth_place="Neu Arzis")
    assert g.resolve_identity_suffix(
        "Magdalena", "Steinmark", VARIANTS, "18 Jan 1910", "Neu Arzis"
    ) is None
    assert g.subject_visit_conflict(p.id, "18 Jan 1910", "Neu Arzis") is None


def test_would_create_cycle_detects_direct_cycle():
    g = PersonGraph()
    a = g.get_or_create_person("Jakob", "Tannberg", VARIANTS, 0)
    b = g.get_or_create_person("Karl", "Tannberg", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.7, _evidence("u1")))
    assert g.would_create_cycle(b.id, a.id) is True  # b as parent of a would cycle back


def test_would_create_cycle_detects_multi_hop_cycle():
    g = PersonGraph()
    a = g.get_or_create_person("A", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("B", "Stumpp", VARIANTS, 1)
    c = g.get_or_create_person("C", "Stumpp", VARIANTS, 2)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.7, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", b.id, c.id, 0.7, _evidence("u2")))
    assert g.would_create_cycle(c.id, a.id) is True  # c as parent of a closes a 3-node cycle


def test_would_create_cycle_false_for_unrelated_people():
    g = PersonGraph()
    a = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Anna", "Mueller", VARIANTS, 0)
    assert g.would_create_cycle(a.id, b.id) is False


def test_would_create_cycle_false_for_new_unlinked_people():
    g = PersonGraph()
    a = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Anna", "Mueller", VARIANTS, 0)
    c = g.get_or_create_person("Otto", "Weber", VARIANTS, 0)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.7, _evidence("u1")))
    assert g.would_create_cycle(a.id, c.id) is False  # c isn't in the parent-child graph at all yet


def test_add_relationship_still_links_normal_parent_child_edges():
    g = PersonGraph()
    a = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.9, _evidence("u1")))
    rels = list(g.relationships())
    assert len(rels) == 1
    assert rels[0].person_a == a.id and rels[0].person_b == b.id


def test_would_exceed_max_parents_false_for_first_two_parents():
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    assert g.would_exceed_max_parents(child.id, father.id) is False
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u1")))
    assert g.would_exceed_max_parents(child.id, mother.id) is False


def test_would_exceed_max_parents_true_for_a_third_distinct_parent():
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    stepfather = g.get_or_create_person("Otto", "Weber", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u2")))
    assert g.would_exceed_max_parents(child.id, stepfather.id) is True


def test_would_exceed_max_parents_false_for_an_already_recorded_parent():
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u2")))
    # re-linking an already-recorded parent (e.g. a 2nd piece of evidence
    # for the same pair) is not a *new distinct* parent
    assert g.would_exceed_max_parents(child.id, father.id) is False


def test_relation_types_between_checks_both_directions():
    g = PersonGraph()
    a = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.9, _evidence("u1")))
    assert g.relation_types_between(a.id, b.id) == {"parent-child"}
    assert g.relation_types_between(b.id, a.id) == {"parent-child"}


def test_check_structural_integrity_rejects_spouse_when_already_parent_child():
    g = PersonGraph()
    a = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.9, _evidence("u1")))
    reason = g.check_structural_integrity(a.id, b.id, "spouse")
    assert reason is not None
    assert "parent-child" in reason


def test_check_structural_integrity_rejects_parent_child_when_already_sibling():
    g = PersonGraph()
    a = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Anna", "Stumpp", VARIANTS, 0)
    g.add_relationship(Relationship("sibling", a.id, b.id, 0.9, _evidence("u1")))
    reason = g.check_structural_integrity(a.id, b.id, "parent-child")
    assert reason is not None
    assert "sibling" in reason


def test_check_structural_integrity_allows_more_evidence_of_the_same_type():
    g = PersonGraph()
    a = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.9, _evidence("u1")))
    assert g.check_structural_integrity(a.id, b.id, "parent-child") is None


def test_check_structural_integrity_rejects_a_third_distinct_parent():
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    stepfather = g.get_or_create_person("Otto", "Weber", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u2")))
    reason = g.check_structural_integrity(stepfather.id, child.id, "parent-child")
    assert reason is not None
    assert "2" in reason


def test_check_structural_integrity_rejects_a_cycle():
    g = PersonGraph()
    a = g.get_or_create_person("Jakob", "Tannberg", VARIANTS, 0)
    b = g.get_or_create_person("Karl", "Tannberg", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.7, _evidence("u1")))
    reason = g.check_structural_integrity(b.id, a.id, "parent-child")
    assert reason is not None
    assert "ancestor" in reason


def test_get_or_create_person_distinguishes_different_people():
    g = PersonGraph()
    p1 = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    p2 = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 1)
    assert p1.id != p2.id


def test_build_relationship_subject_is_child_role_makes_relative_the_parent():
    g = PersonGraph()
    subject = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    relative = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 1)
    candidate = RelationCandidate(
        raw_name="Sterbweiderich Stumpp", relation_type="parent-child", role="subject-is-child",
        confidence=0.7, pattern_name="en_son_of", evidence_snippet="son of Sterbweiderich Stumpp",
        document_url="https://example.invalid/a.txt",
    )
    rel = build_relationship(subject, relative, candidate)
    assert rel.type == "parent-child"
    assert rel.person_a == relative.id  # parent
    assert rel.person_b == subject.id  # child


def test_build_relationship_subject_is_parent_list_role_makes_subject_the_parent():
    g = PersonGraph()
    subject = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    child = g.get_or_create_person("Hans", "Stumpp", VARIANTS, 1)
    candidate = RelationCandidate(
        raw_name="Hans Stumpp", relation_type="parent-child", role="subject-is-parent-list",
        confidence=0.85, pattern_name="label_children", evidence_snippet="CHILDREN: Hans Stumpp",
        document_url="https://example.invalid/a.txt",
    )
    rel = build_relationship(subject, child, candidate)
    assert rel.person_a == subject.id  # parent
    assert rel.person_b == child.id  # child


def test_build_relationship_sibling_keeps_lower_id_as_person_a():
    g = PersonGraph()
    subject = g.get_or_create_person("Lydia", "Mueller", VARIANTS, 0)  # P1
    relative = g.get_or_create_person("Emma", "Mueller", VARIANTS, 1)  # P2
    candidate = RelationCandidate(
        raw_name="Emma Mueller", relation_type="sibling", role="subject-is-sibling",
        confidence=0.65, pattern_name="family_sheet_sibling",
        evidence_snippet="children: Lydia ... Emma", document_url="https://example.invalid/a.txt",
    )
    rel = build_relationship(subject, relative, candidate)
    assert rel.type == "sibling"
    assert rel.person_a == subject.id  # P1 < P2, so subject stays person_a
    assert rel.person_b == relative.id


def test_build_relationship_spouse_flips_to_lower_id_when_relative_is_lower():
    g = PersonGraph()
    relative = g.get_or_create_person("Gottlieb", "Weber", VARIANTS, 0)  # P1
    subject = g.get_or_create_person("Lydia", "Mueller", VARIANTS, 1)  # P2
    candidate = RelationCandidate(
        raw_name="Gottlieb Weber", relation_type="spouse", role="subject-is-spouse",
        confidence=0.85, pattern_name="family_sheet_spouse",
        evidence_snippet="wife: Lydia Mueller", document_url="https://example.invalid/a.txt",
    )
    rel = build_relationship(subject, relative, candidate)
    assert rel.type == "spouse"
    assert rel.person_a == relative.id  # P1 < P2: canonical order puts relative first
    assert rel.person_b == subject.id


def test_symmetric_pair_discovered_both_directions_yields_one_edge():
    g = PersonGraph()
    a = g.get_or_create_person("Lydia", "Mueller", VARIANTS, 0)  # P1
    b = g.get_or_create_person("Pauline", "Mueller", VARIANTS, 1)  # P2
    candidate = RelationCandidate(
        raw_name="Pauline Mueller", relation_type="sibling", role="subject-is-sibling",
        confidence=0.85, pattern_name="register_sibling",
        evidence_snippet="Mueller, Pauline", document_url="https://example.invalid/reg.txt",
    )
    rel_ab = build_relationship(a, b, candidate)  # a discovers b
    rel_ba = build_relationship(b, a, candidate)  # b discovers a (same source)
    assert (rel_ab.person_a, rel_ab.person_b) == (a.id, b.id)
    assert (rel_ba.person_a, rel_ba.person_b) == (a.id, b.id)
    g.add_relationship(rel_ab)
    g.add_relationship(rel_ba)
    assert len(list(g.relationships())) == 1


def test_add_relationship_dedups_identical_evidence():
    g = PersonGraph()
    a = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Maria", "Mueller", VARIANTS, 1)
    rel = Relationship(type="spouse", person_a=a.id, person_b=b.id, confidence=0.7, evidence=_evidence())
    g.add_relationship(rel)
    g.add_relationship(rel)  # same evidence again -- should not duplicate
    assert len(list(g.relationships())) == 1


def test_families_two_parent_group_with_spouse_evidence():
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)

    g.add_relationship(Relationship("spouse", father.id, mother.id, 0.8, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u2")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u3")))

    families = g.families(min_confidence=0.5)
    assert len(families) == 1
    fam = families[0]
    assert {fam.husb_id, fam.wife_id} == {father.id, mother.id}
    assert fam.child_ids == [child.id]
    assert not any("inferred" in n for n in fam.notes)


def test_families_infers_grouping_without_direct_spouse_evidence():
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)

    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u2")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u3")))

    families = g.families(min_confidence=0.5)
    assert len(families) == 1
    assert any("inferred" in n for n in families[0].notes)


def test_families_normal_two_parent_slots_follow_recorded_sex():
    g = PersonGraph()
    # mother created first, so she'd win the husband slot on person-id
    # order alone -- the recorded sex has to be what decides the slots
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    father = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.merge_person_attrs(mother.id, sex="F")
    g.merge_person_attrs(father.id, sex="M")

    g.add_relationship(Relationship("spouse", father.id, mother.id, 0.8, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u2")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u3")))

    fam = g.families(min_confidence=0.5)[0]
    assert fam.husb_id == father.id
    assert fam.wife_id == mother.id
    assert not any("same recorded sex" in n for n in fam.notes)


def test_families_two_parents_with_unknown_sex_are_kept_slotted_by_id_and_flagged():
    g = PersonGraph()
    a = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)

    g.add_relationship(Relationship("parent-child", a.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", b.id, child.id, 0.9, _evidence("u2")))

    fam = g.families(min_confidence=0.5)[0]
    # no recorded sex at all is ordinary missing data, not evidence of an
    # upstream mis-parse -- but GEDCOM has exactly one HUSB and one WIFE
    # slot, so the arbitrary slotting is at least flagged for review
    assert {fam.husb_id, fam.wife_id} == {a.id, b.id}
    # D-13: deterministic sorted person-id order, so the same graph always
    # exports identically and the note's "lower person id first" is true
    assert fam.husb_id == a.id and fam.wife_id == b.id
    # D-11: the note must be findable by its own wording AND provably not
    # confusable with the same-sex note
    assert any(
        "Neither recorded parent has a recorded sex" in n
        and "arbitrary (lower person id first)" in n
        for n in fam.notes
    )
    assert not any("same recorded sex" in n for n in fam.notes)
    # neither person nor edge is dropped (INV-03)
    assert fam.child_ids == [child.id]


def test_families_exactly_one_recorded_sex_parent_is_not_flagged_and_keeps_existing_slotting():
    # boundary: the new both-unknown branch must not swallow the case where
    # one parent DOES carry a recorded sex -- such a pair keeps following the
    # existing recorded-sex branches silently, in both id positions.
    # (1) known-F parent has the LOWER id: the sex branch slots her as wife.
    g = PersonGraph()
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    unknown = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.merge_person_attrs(mother.id, sex="F")
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", unknown.id, child.id, 0.9, _evidence("u2")))

    fam = g.families(min_confidence=0.5)[0]
    assert fam.wife_id == mother.id and fam.husb_id == unknown.id
    assert not any(
        "Neither recorded parent has a recorded sex" in n for n in fam.notes
    )
    assert not any("same recorded sex" in n for n in fam.notes)

    # (2) known-F parent has the HIGHER id: falls through to the existing
    # catch-all, which slots by sorted person-id order, silently.
    g2 = PersonGraph()
    unknown2 = g2.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    mother2 = g2.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child2 = g2.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g2.merge_person_attrs(mother2.id, sex="F")
    g2.add_relationship(Relationship("parent-child", mother2.id, child2.id, 0.9, _evidence("u1")))
    g2.add_relationship(Relationship("parent-child", unknown2.id, child2.id, 0.9, _evidence("u2")))

    fam2 = g2.families(min_confidence=0.5)[0]
    assert fam2.husb_id == unknown2.id and fam2.wife_id == mother2.id
    assert not any(
        "Neither recorded parent has a recorded sex" in n for n in fam2.notes
    )
    assert not any("same recorded sex" in n for n in fam2.notes)


@pytest.mark.parametrize("recorded_sex", ["F", "M", None])
def test_families_single_parent_group_is_not_flagged_whatever_the_recorded_sex(recorded_sex):
    # boundary: the both-unknown note is a two-parent judgement; a
    # single-parent group must never carry it, whatever that one parent's
    # recorded sex is (including no sex at all).
    g = PersonGraph()
    parent = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    if recorded_sex is not None:
        g.merge_person_attrs(parent.id, sex=recorded_sex)
    g.add_relationship(Relationship("parent-child", parent.id, child.id, 0.9, _evidence("u1")))

    fam = g.families(min_confidence=0.5)[0]
    assert (fam.husb_id is None) != (fam.wife_id is None)
    assert fam.notes == []


def test_families_two_parents_both_recorded_female_are_kept_and_flagged():
    g = PersonGraph()
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    other_mother = g.get_or_create_person("Maria", "Weber", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.merge_person_attrs(mother.id, sex="F")
    g.merge_person_attrs(other_mother.id, sex="F")

    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", other_mother.id, child.id, 0.9, _evidence("u2")))

    fam = g.families(min_confidence=0.5)[0]
    # neither parent is dropped -- both keep a slot, and the note says the
    # slotting is arbitrary so a reviewer goes looking for the real cause
    assert {fam.husb_id, fam.wife_id} == {mother.id, other_mother.id}
    assert fam.child_ids == [child.id]
    assert any("same recorded sex (F)" in n for n in fam.notes)


def test_families_two_parents_both_recorded_male_are_kept_and_flagged():
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    other_father = g.get_or_create_person("Johann", "Weber", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.merge_person_attrs(father.id, sex="M")
    g.merge_person_attrs(other_father.id, sex="M")

    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", other_father.id, child.id, 0.9, _evidence("u2")))

    fam = g.families(min_confidence=0.5)[0]
    assert {fam.husb_id, fam.wife_id} == {father.id, other_father.id}
    assert any("same recorded sex (M)" in n for n in fam.notes)


def test_families_same_sex_parent_slots_are_stable_across_calls():
    g = PersonGraph()
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    other_mother = g.get_or_create_person("Maria", "Weber", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.merge_person_attrs(mother.id, sex="F")
    g.merge_person_attrs(other_mother.id, sex="F")

    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", other_mother.id, child.id, 0.9, _evidence("u2")))

    first = g.families(min_confidence=0.5)[0]
    second = g.families(min_confidence=0.5)[0]
    assert (first.husb_id, first.wife_id) == (second.husb_id, second.wife_id)
    assert first.notes == second.notes  # flagged once, not once per call


def test_families_single_parent_group():
    g = PersonGraph()
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u1")))

    families = g.families(min_confidence=0.5)
    assert len(families) == 1
    assert families[0].child_ids == [child.id]
    # exactly one parent slot filled -- which one is a naming convention
    # detail (sex was unknown), not something worth asserting on
    assert (families[0].husb_id is None) != (families[0].wife_id is None)


def test_families_excludes_relationships_below_confidence_threshold():
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.3, _evidence("u1")))

    families = g.families(min_confidence=0.5)
    assert families == []


def test_families_sibling_only_relationship_never_becomes_a_family():
    g = PersonGraph()
    a = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Anna", "Stumpp", VARIANTS, 0)
    g.add_relationship(Relationship("sibling", a.id, b.id, 0.9, _evidence("u1")))

    families = g.families(min_confidence=0.5)
    assert families == []


def test_connected_people_excludes_a_person_with_no_relationship_edges():
    g = PersonGraph()
    root = g.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    spouse = g.get_or_create_person("Gottlieb", "Tannberg", VARIANTS, 1)
    g.add_relationship(Relationship("spouse", root.id, spouse.id, 0.9, _evidence("u1")))
    # a same-named person from an unrelated/rejected document -- created
    # as its own Person node (e.g. via the BFS queue or a conflict check)
    # but never linked to anyone
    stray = g.get_or_create_person("Elwire", "Moorfeld", VARIANTS, 2)

    linked = g.connected_people(root.id)
    assert linked == {root.id, spouse.id}
    assert stray.id not in linked


def test_connected_people_follows_multi_hop_chain_regardless_of_relation_type():
    g = PersonGraph()
    root = g.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    parent = g.get_or_create_person("Sterbweiderich", "Steinmark", VARIANTS, 1)
    grandparent = g.get_or_create_person("Karl", "Steinmark", VARIANTS, 2)
    sibling = g.get_or_create_person("Emma", "Steinmark", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", parent.id, root.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", grandparent.id, parent.id, 0.9, _evidence("u2")))
    g.add_relationship(Relationship("sibling", root.id, sibling.id, 0.9, _evidence("u3")))

    linked = g.connected_people(root.id)
    assert linked == {root.id, parent.id, grandparent.id, sibling.id}


def test_connected_people_root_with_no_edges_is_just_itself():
    g = PersonGraph()
    root = g.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    assert g.connected_people(root.id) == {root.id}


# ---------------------------------------------------------------------------
# record_marriage provenance (R016/R031): winner-record semantics, mirroring
# merge_person_attrs -- recorded exactly when the call's value wins the
# merge, never for a losing value, never fabricated.
# ---------------------------------------------------------------------------

def test_record_marriage_records_provenance_for_fields_that_won():
    g = PersonGraph()
    a = g.get_or_create_person("Otto", "Brenner", VARIANTS, 0)
    b = g.get_or_create_person("Anna", "Weber", VARIANTS, 1)
    src = FactSource("https://example.invalid/sheet.txt", "wife row with the m. remark")
    g.record_marriage(
        a.id, b.id, "1932", "Sterbweideenstal",
        fact_sources={"marriage_year": src, "marriage_place": src},
    )
    ((a_id, b_id, year, place, prov),) = g.recorded_marriages()
    assert (a_id, b_id) == (a.id, b.id)
    assert (year, place) == ("1932", "Sterbweideenstal")
    assert prov["marriage_year"] == src
    assert prov["marriage_place"] == src


def test_record_marriage_second_call_supplying_the_missing_place_records_only_place_provenance():
    g = PersonGraph()
    a = g.get_or_create_person("Otto", "Brenner", VARIANTS, 0)
    b = g.get_or_create_person("Anna", "Weber", VARIANTS, 1)
    year_src = FactSource("https://example.invalid/s1.txt", "husband row")
    place_src = FactSource("https://example.invalid/s2.txt", "wife row")
    g.record_marriage(a.id, b.id, "1932", None, fact_sources={"marriage_year": year_src})
    # The second call's year loses (incumbent present; equal value keeps
    # the incumbent's citation), while its place wins the empty slot and
    # records its own provenance alongside it.
    g.record_marriage(a.id, b.id, "1932", "Neu Arzis", fact_sources={"marriage_place": place_src})
    ((_, _, year, place, prov),) = g.recorded_marriages()
    assert (year, place) == ("1932", "Neu Arcis")
    assert prov == {"marriage_year": year_src, "marriage_place": place_src}


def test_record_marriage_losing_year_never_overwrites_value_or_provenance():
    g = PersonGraph()
    a = g.get_or_create_person("Georg", "Quellenfeld", VARIANTS, 0)
    b = g.get_or_create_person("Maria", "Dornbrunn", VARIANTS, 1)
    incumbent = FactSource("https://example.invalid/first.txt", "first block")
    loser = FactSource("https://example.invalid/second.txt", "second block")
    g.record_marriage(
        a.id, b.id, "1872", "Sterbweideenstal",
        fact_sources={"marriage_year": incumbent, "marriage_place": incumbent},
    )
    # A later document disagrees on the year: first-set wins -- neither
    # the value nor the incumbent's provenance may move.
    g.record_marriage(
        a.id, b.id, "1880", "Sterbweideenstal",
        fact_sources={"marriage_year": loser, "marriage_place": loser},
    )
    ((_, _, year, place, prov),) = g.recorded_marriages()
    assert (year, place) == ("1872", "Sterbweideenstal")
    assert prov == {"marriage_year": incumbent, "marriage_place": incumbent}


def test_a_drifted_duplicate_marriage_row_never_mints_a_node_or_a_fact():
    # Quick task 18, the collapse proof: some registers re-state one couple
    # as separate rows with one-letter given-name drift and contradictory
    # dates. After the curated typo group both rows resolve to ONE groom
    # node, and record_marriage's first-set rule keeps one marriage row
    # carrying the incumbent's date -- the drifted row's date can never
    # arrive as a competing fact.
    g = PersonGraph()
    clean = g.get_or_create_person("Wilhelm", "Mustermann", VARIANTS, 1)
    drifted = g.get_or_create_person("Wilehelm", "Mustermann", VARIANTS, 1)
    assert drifted.id == clean.id
    bride = g.get_or_create_person("Anna", "Klein", VARIANTS, 1)
    incumbent = FactSource("https://example.invalid/reg1.txt", "row one")
    drifted_row = FactSource("https://example.invalid/reg2.txt", "row two")
    g.record_marriage(
        clean.id, bride.id, "1 Mar 1850", "Alt Arcis",
        fact_sources={"marriage_year": incumbent, "marriage_place": incumbent},
    )
    g.record_marriage(
        drifted.id, bride.id, "16 Aug 1875", None,
        fact_sources={"marriage_year": drifted_row},
    )
    rows = g.recorded_marriages()
    assert len(rows) == 1
    _, _, year, place, prov = rows[0]
    assert (year, place) == ("1 Mar 1850", "Alt Arcis")
    assert prov["marriage_year"] == incumbent
    assert prov.get("marriage_place") == incumbent


def test_record_marriage_without_fact_sources_records_nothing():
    """Provenance is never fabricated: a call with no fact_sources leaves
    the marriage recorded but its provenance honestly empty."""
    g = PersonGraph()
    a = g.get_or_create_person("Otto", "Brenner", VARIANTS, 0)
    b = g.get_or_create_person("Anna", "Weber", VARIANTS, 1)
    g.record_marriage(a.id, b.id, "1932", "Sterbweideenstal")
    g.record_marriage(a.id, b.id, "1932", None)  # repeat, still no provenance
    ((_, _, year, place, prov),) = g.recorded_marriages()
    assert (year, place) == ("1932", "Sterbweideenstal")
    assert prov == {}


def test_record_marriage_empty_evidence_text_stays_empty_honest_gap():
    """A FactSource carrying no text (an empty block snippet from the
    extraction layer) is recorded as-is: '' stays '' -- the honest-gap
    case, never a guessed row."""
    g = PersonGraph()
    a = g.get_or_create_person("Otto", "Brenner", VARIANTS, 0)
    b = g.get_or_create_person("Anna", "Weber", VARIANTS, 1)
    empty_src = FactSource("https://example.invalid/sheet.txt", "")
    g.record_marriage(a.id, b.id, "1932", None, fact_sources={"marriage_year": empty_src})
    ((_, _, year, _, prov),) = g.recorded_marriages()
    assert year == "1932"
    assert prov["marriage_year"] == FactSource("https://example.invalid/sheet.txt", "")


def test_recorded_marriages_is_deterministically_sorted_regardless_of_call_order():
    g = PersonGraph()
    # Two couples, recorded in reverse pair order, the first one with its
    # id arguments swapped -- the accessor must still emit a canonical
    # order: the pair sorted within itself, the list sorted, so a
    # downstream export stays byte-deterministic.
    c1 = g.get_or_create_person("Georg", "Quellenfeld", VARIANTS, 0)
    d1 = g.get_or_create_person("Maria", "Dornbrunn", VARIANTS, 1)
    c2 = g.get_or_create_person("Sterbweiderich", "Woltdammholz", VARIANTS, 1)
    d2 = g.get_or_create_person("Anna", "Tannberg", VARIANTS, 2)
    g.record_marriage(c2.id, d2.id, "1880", None)
    g.record_marriage(d1.id, c1.id, "1872", None)  # same couple, id args swapped
    rows = g.recorded_marriages()
    assert [(r[0], r[1]) for r in rows] == [(c1.id, d1.id), (c2.id, d2.id)]
    assert [r[2] for r in rows] == ["1872", "1880"]


def test_recorded_marriages_returns_a_copy_of_the_provenance():
    """Mutating a returned provenance dict must not corrupt the graph."""
    g = PersonGraph()
    a = g.get_or_create_person("Otto", "Brenner", VARIANTS, 0)
    b = g.get_or_create_person("Anna", "Weber", VARIANTS, 1)
    src = FactSource("https://example.invalid/sheet.txt", "wife row")
    g.record_marriage(a.id, b.id, "1932", "Sterbweideenstal", fact_sources={"marriage_year": src, "marriage_place": src})
    ((_, _, _, _, prov),) = g.recorded_marriages()
    prov["marriage_year"] = FactSource("https://example.invalid/forged.txt", "forged")
    prov["marriage_place"] = None
    ((_, _, _, _, prov_again),) = g.recorded_marriages()
    assert prov_again["marriage_year"] == src
    assert prov_again["marriage_place"] == src


def test_families_carries_marriage_provenance_onto_family_group():
    """T01: the marriage provenance recorded via record_marriage is
    carried onto the derived FamilyGroup (the family-level analogue of
    Person.fact_provenance), so the GEDCOM MARR path can cite it."""
    g = PersonGraph()
    father = g.get_or_create_person("Sterbweiderich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)

    g.add_relationship(Relationship("spouse", father.id, mother.id, 0.8, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u2")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u3")))

    year_src = FactSource("https://example.invalid/s1.txt", "husband row: married 1932")
    place_src = FactSource("https://example.invalid/s2.txt", "wife row: Sterbweideenstal")
    g.record_marriage(
        father.id, mother.id, "1932", "Sterbweideenstal",
        fact_sources={"marriage_year": year_src, "marriage_place": place_src},
    )

    fam = g.families(min_confidence=0.5)[0]
    assert (fam.marriage_year, fam.marriage_place) == ("1932", "Sterbweideenstal")
    assert fam.marriage_provenance["marriage_year"] == year_src
    assert fam.marriage_provenance["marriage_place"] == place_src


def test_families_marriage_provenance_is_a_copy_not_a_live_reference():
    """Mutating the carried provenance must not corrupt the graph's own
    _marriage_provenance, and a re-derivation returns the pristine copy."""
    g = PersonGraph()
    a = g.get_or_create_person("Otto", "Brenner", VARIANTS, 0)
    b = g.get_or_create_person("Anna", "Weber", VARIANTS, 1)
    g.add_relationship(Relationship("spouse", a.id, b.id, 0.8, _evidence("u1")))
    src = FactSource("https://example.invalid/sheet.txt", "wife row")
    g.record_marriage(
        a.id, b.id, "1932", "Sterbweideenstal",
        fact_sources={"marriage_year": src, "marriage_place": src},
    )
    fam = g.families(min_confidence=0.5)[0]
    fam.marriage_provenance["marriage_year"] = FactSource("https://example.invalid/forged.txt", "forged")
    ((_, _, _, _, prov),) = g.recorded_marriages()
    assert prov["marriage_year"] == src


# ---------------------------------------------------------------------------
# Plurality citation policy (T04): day/month or within-threshold year
# disagreements use majority-citation value instead of first-seen.
# ---------------------------------------------------------------------------

_SRC_A = FactSource("https://example.invalid/plur_a.txt", "row a")
_SRC_B = FactSource("https://example.invalid/plur_b.txt", "row b")
_SRC_C = FactSource("https://example.invalid/plur_c.txt", "row c")


def test_plurality_swap_majority_value_wins():
    """1 citation for incumbent, 2 for challenger: challenger wins the swap."""
    g = PersonGraph()
    p = g.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Mar 1862", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_B})
    assert p.birth_year == "1 Mar 1862"  # 1 vs 1, tie -- keep first
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_C})
    assert p.birth_year == "18 Mar 1862", "2 citations must beat 1"


def test_plurality_provenance_follows_winner():
    """After a swap the recorded provenance is the winner's FactSource (R016)."""
    g = PersonGraph()
    p = g.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Mar 1862", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_C})
    assert p.fact_provenance["birth_year"] == _SRC_C


def test_plurality_note_lists_all_values_and_states_swap():
    """The note after a swap lists every cited value and names the verdict."""
    g = PersonGraph()
    p = g.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Mar 1862", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_C})
    note = next(n for n in p.notes if n.startswith("Sources disagree on birth date"))
    assert "1 Mar 1862" in note and "18 Mar 1862" in note
    assert "2 sources" in note
    assert "swapped to plurality value" in note
    assert "Verify against the source documents" in note
    # Only one note per field -- the old note is replaced, not accumulated.
    assert sum(1 for n in p.notes if n.startswith("Sources disagree on birth date")) == 1


def test_plurality_tie_keeps_incumbent():
    """Equal citation counts keep the incumbent; note says 'keeping the first'."""
    g = PersonGraph()
    p = g.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Mar 1862", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_B})
    assert p.birth_year == "1 Mar 1862"
    note = next(n for n in p.notes if n.startswith("Sources disagree on birth date"))
    assert "keeping the first" in note


def test_plurality_single_citation_unchanged_note():
    """Without FactSource both counts are anonymous-1, tie always holds."""
    g = PersonGraph()
    p = g.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Mar 1862")
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862")
    assert p.birth_year == "1 Mar 1862"
    note = next(n for n in p.notes if n.startswith("Sources disagree on birth date"))
    assert "1 Mar 1862" in note and "18 Mar 1862" in note
    assert "keeping the first" in note


def test_plurality_swap_never_splits_identity():
    """A plurality swap must not create a second person node (INV-02)."""
    g = PersonGraph()
    p = g.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Mar 1862", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_C})
    assert len(list(g.people())) == 1
    assert not any("Identity kept distinct" in n for n in p.notes)


def test_plurality_swap_does_not_disturb_threshold_split_rule():
    """Far-year differences still produce the 'conflicting' note, not a swap."""
    g = PersonGraph()
    p = g.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1847", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="1891", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="1891", fact_sources={"birth_year": _SRC_C})
    assert p.birth_year == "1847"  # far-year: no swap ever
    assert any("conflicting birth year" in n for n in p.notes)
    assert not any("Sources disagree" in n for n in p.notes)


def test_plurality_same_url_counts_only_once():
    """Duplicate citations from the same document_url count as one source."""
    g = PersonGraph()
    p = g.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Mar 1862", fact_sources={"birth_year": _SRC_A})
    # Two calls with the same URL for the challenger -- should still be 1 source.
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_B})
    # Incumbent: 1 distinct URL, challenger: 1 distinct URL -- tie, no swap.
    assert p.birth_year == "1 Mar 1862"
