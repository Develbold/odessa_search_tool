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
    assert p.primary_surname == "Grossmann"
    assert p.given_names == {"Johann Jacob"}
    assert p.surnames == {"Grossmann"}


def test_get_or_create_person_all_caps_and_title_case_dedup_to_one_spelling():
    g = PersonGraph()
    p1 = g.get_or_create_person("Johann Jacob", "Grossmann", VARIANTS, 0)
    p2 = g.get_or_create_person("Johann Jacob", "GROSSMANN", VARIANTS, 1)
    assert p1.id == p2.id
    assert p2.surnames == {"Grossmann"}  # both spellings normalize the same -- no near-duplicate entry


def test_merge_person_attrs_fixes_all_caps_surname_alias():
    g = PersonGraph()
    p = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(p.id, surnames=["STUMP"])
    assert "Stump" in p.surnames
    assert "STUMP" not in p.surnames


def test_get_or_create_person_identity_suffix_keeps_distinct_from_unsuffixed():
    g = PersonGraph()
    father = g.get_or_create_person("Friedrich", "Weber", VARIANTS, 0)
    son = g.get_or_create_person("Friedrich", "Weber", VARIANTS, 1, identity_suffix="1 Jan 1902")
    assert father.id != son.id
    assert any("kept distinct" in note for note in son.notes)
    assert father.notes == []


def test_get_or_create_person_identity_suffix_dedups_with_itself():
    g = PersonGraph()
    p1 = g.get_or_create_person("Friedrich", "Weber", VARIANTS, 0, identity_suffix="1 Jan 1902")
    p2 = g.get_or_create_person("Friedrich", "Weber", VARIANTS, 1, identity_suffix="1 Jan 1902")
    assert p1.id == p2.id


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
        "Adele", "Tannberg", VARIANTS, parent.id, "15 Oct 1934", "Friedenstal"
    ) is None


def test_resolve_child_identity_suffix_for_parent_conflict_none_with_fewer_than_two_parents():
    # Only one parent recorded so far -- the new parent is very likely
    # just completing the same child's record from a second source, not
    # evidence of a different, same-named child.
    g = PersonGraph()
    child = g.get_or_create_person("Adele", "Tannberg", VARIANTS, 0)
    g.merge_person_attrs(child.id, birth_year="15 Oct 1934", birth_place="Friedenstal")
    existing_parent = g.get_or_create_person("Gottlieb", "Tannberg", VARIANTS, 0)
    g.add_relationship(Relationship(
        type="parent-child", person_a=existing_parent.id, person_b=child.id,
        confidence=0.85, evidence=_evidence(),
    ))
    new_parent = g.get_or_create_person("Lydia", "Steinmark", VARIANTS, 0)
    assert g.resolve_child_identity_suffix_for_parent_conflict(
        "Adele", "Tannberg", VARIANTS, new_parent.id, "15 Oct 1934", "Friedenstal"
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
    for name in ("Friedrich", "Anna"):
        p = g.get_or_create_person(name, "Weber" if name == "Friedrich" else "Mueller", VARIANTS, 0)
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
    g.merge_person_attrs(child.id, birth_year="15 Oct 1934", birth_place="Friedenstal")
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
    _people before any parent-child edge touches it. The parent-pair scan
    must read that as "no recorded parents", not call predecessors() on a
    node the parent-child graph does not have -- which aborted the crawl
    with NetworkXError: The node P<n> is not in the digraph."""
    g = PersonGraph()
    child = g.get_or_create_person("Adele", "Tannberg", VARIANTS, 0)
    g.merge_person_attrs(child.id, birth_year="15 Oct 1934", birth_place="Friedenstal")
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
    g.merge_person_attrs(p.id, birth_place="Friedenstal")
    g.merge_person_attrs(p.id, birth_place="  Friedenstal ")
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
    g.merge_person_attrs(p.id, birth_place="Friedenstal")
    g.merge_person_attrs(p.id, birth_place="  Friedenstal ")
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
    # Real case from the Steinmark crawl: friedent.txt records the same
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
    a = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.9, _evidence("u1")))
    rels = list(g.relationships())
    assert len(rels) == 1
    assert rels[0].person_a == a.id and rels[0].person_b == b.id


def test_would_exceed_max_parents_false_for_first_two_parents():
    g = PersonGraph()
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    assert g.would_exceed_max_parents(child.id, father.id) is False
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u1")))
    assert g.would_exceed_max_parents(child.id, mother.id) is False


def test_would_exceed_max_parents_true_for_a_third_distinct_parent():
    g = PersonGraph()
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    stepfather = g.get_or_create_person("Otto", "Weber", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u2")))
    assert g.would_exceed_max_parents(child.id, stepfather.id) is True


def test_would_exceed_max_parents_false_for_an_already_recorded_parent():
    g = PersonGraph()
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u2")))
    # re-linking an already-recorded parent (e.g. a 2nd piece of evidence
    # for the same pair) is not a *new distinct* parent
    assert g.would_exceed_max_parents(child.id, father.id) is False


def test_relation_types_between_checks_both_directions():
    g = PersonGraph()
    a = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.9, _evidence("u1")))
    assert g.relation_types_between(a.id, b.id) == {"parent-child"}
    assert g.relation_types_between(b.id, a.id) == {"parent-child"}


def test_check_structural_integrity_rejects_spouse_when_already_parent_child():
    g = PersonGraph()
    a = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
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
    a = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, b.id, 0.9, _evidence("u1")))
    assert g.check_structural_integrity(a.id, b.id, "parent-child") is None


def test_check_structural_integrity_rejects_a_third_distinct_parent():
    g = PersonGraph()
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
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


def test_reconcile_withholds_a_second_same_sex_parent():
    """Two positively recorded same-sex parents are a linking conflict, not
    a family shape: sex is only ever set from an explicit row label, so one
    edge is wrong. The post-crawl withhold pass drops the later edge and
    keeps both people.

    Deliberately NOT decided by ``check_structural_integrity``: the same
    signature is produced by a shifted parent cell (M076/S02), which the
    whole-graph repair can distinguish only after both edges are recorded."""
    for sex in ("M", "F"):
        g = PersonGraph()
        first = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
        second = g.get_or_create_person("Otto", "Weber", VARIANTS, 0)
        child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
        g.merge_person_attrs(first.id, sex=sex)
        g.merge_person_attrs(second.id, sex=sex)
        g.add_relationship(
            Relationship("parent-child", first.id, child.id, 0.9, _evidence("u1"))
        )
        g.add_relationship(
            Relationship("parent-child", second.id, child.id, 0.9, _evidence("u2"))
        )

        changes = g.reconcile_family_consistency(VARIANTS)

        assert g.get_person(first.id) is not None
        assert g.get_person(second.id) is not None
        assert g.get_person(child.id) is not None
        withdrawn = [
            change for change in changes
            if change.action == "withhold-edge"
            and change.reason == "same-sex-parent-pair"
        ]
        assert len(withdrawn) == 1
        assert withdrawn[0].person_id == child.id
        assert withdrawn[0].related_ids == (second.id,)
        assert any("same-sex parent pair" in note for note in child.notes)
        # The earlier parent (discovery order) keeps the child; the later
        # one is the rejected edge, matching the former add-time outcome.
        assert "parent-child" in g.relation_types_between(first.id, child.id)
        assert g.relation_types_between(second.id, child.id) == set()


def test_reconcile_keeps_opposite_or_unknown_sex_parents():
    """Only two positively recorded same-sex parents are withheld. Missing
    sex is the ordinary missing-data case, not evidence of a conflict."""
    cases = (("M", "F"), ("M", None), (None, "F"), (None, None))
    for first_sex, second_sex in cases:
        g = PersonGraph()
        first = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
        second = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
        child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
        if first_sex:
            g.merge_person_attrs(first.id, sex=first_sex)
        if second_sex:
            g.merge_person_attrs(second.id, sex=second_sex)
        g.add_relationship(
            Relationship("parent-child", first.id, child.id, 0.9, _evidence("u1"))
        )

        # The topology gate no longer looks at sex; the post-crawl pass
        # decides from the whole graph.
        assert g.check_structural_integrity(
            second.id, child.id, "parent-child"
        ) is None
        g.add_relationship(
            Relationship("parent-child", second.id, child.id, 0.9, _evidence("u2"))
        )

        changes = g.reconcile_family_consistency(VARIANTS)

        assert not [
            change for change in changes
            if change.action == "withhold-edge"
            and change.reason == "same-sex-parent-pair"
        ]
        assert "parent-child" in g.relation_types_between(first.id, child.id)
        assert "parent-child" in g.relation_types_between(second.id, child.id)


def test_get_or_create_person_distinguishes_different_people():
    g = PersonGraph()
    p1 = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    p2 = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 1)
    assert p1.id != p2.id


def test_build_relationship_subject_is_child_role_makes_relative_the_parent():
    g = PersonGraph()
    subject = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    relative = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 1)
    candidate = RelationCandidate(
        raw_name="Friedrich Stumpp", relation_type="parent-child", role="subject-is-child",
        confidence=0.7, pattern_name="en_son_of", evidence_snippet="son of Friedrich Stumpp",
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
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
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
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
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
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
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


def test_families_slots_a_known_sex_parent_when_the_other_is_unknown():
    # A known-sex parent must never land in the wrong slot just because the
    # other parent's sex is unrecorded: a recorded M is always HUSB and a
    # recorded F is always WIFE, regardless of which person id sorts lower.
    g = PersonGraph()
    unknown = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    known_m = g.get_or_create_person("Otto", "Weber", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.merge_person_attrs(known_m.id, sex="M")
    g.add_relationship(Relationship("parent-child", unknown.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", known_m.id, child.id, 0.9, _evidence("u2")))

    fam = g.families(min_confidence=0.5)[0]
    assert fam.husb_id == known_m.id
    assert fam.wife_id == unknown.id


def test_families_slots_a_known_female_parent_when_the_other_is_unknown():
    g = PersonGraph()
    known_f = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    unknown = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.merge_person_attrs(known_f.id, sex="F")
    g.add_relationship(Relationship("parent-child", known_f.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", unknown.id, child.id, 0.9, _evidence("u2")))

    fam = g.families(min_confidence=0.5)[0]
    assert fam.wife_id == known_f.id
    assert fam.husb_id == unknown.id


@pytest.mark.parametrize("known_sex", ["M", "F"])
@pytest.mark.parametrize("known_parent_created_first", [True, False])
def test_families_a_known_sex_parent_always_owns_its_slot_whatever_the_id_order(
    known_sex, known_parent_created_first
):
    # Exhaustive boundary over the one-known-sex branch: a recorded M is
    # HUSB and a recorded F is WIFE in BOTH person-id orders, so the slot
    # can never depend on which parent id happens to sort lower.
    g = PersonGraph()
    if known_parent_created_first:
        known = g.get_or_create_person("Otto", "Weber", VARIANTS, 0)
        unknown = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    else:
        unknown = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
        known = g.get_or_create_person("Otto", "Weber", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.merge_person_attrs(known.id, sex=known_sex)

    g.add_relationship(Relationship("parent-child", known.id, child.id, 0.9, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", unknown.id, child.id, 0.9, _evidence("u2")))

    fam = g.families(min_confidence=0.5)[0]
    if known_sex == "M":
        assert fam.husb_id == known.id
        assert fam.wife_id == unknown.id
    else:
        assert fam.wife_id == known.id
        assert fam.husb_id == unknown.id
    # one-known-sex is neither same-sex nor both-unknown: the narrow fix
    # must leave the keep-and-flag notes off this branch entirely
    assert not any("same recorded sex" in n for n in fam.notes)
    assert not any("Neither recorded parent" in n for n in fam.notes)
    # neither person nor edge is dropped (INV-03)
    assert fam.child_ids == [child.id]


def test_families_two_parents_with_unknown_sex_are_kept_slotted_by_id_and_flagged():
    g = PersonGraph()
    a = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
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
    unknown = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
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
    unknown2 = g2.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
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
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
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
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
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
    parent = g.get_or_create_person("Friedrich", "Steinmark", VARIANTS, 1)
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
        a.id, b.id, "1932", "Friedenstal",
        fact_sources={"marriage_year": src, "marriage_place": src},
    )
    ((a_id, b_id, year, place, prov),) = g.recorded_marriages()
    assert (a_id, b_id) == (a.id, b.id)
    assert (year, place) == ("1932", "Friedenstal")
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
        a.id, b.id, "1872", "Friedenstal",
        fact_sources={"marriage_year": incumbent, "marriage_place": incumbent},
    )
    # A later document disagrees on the year: first-set wins -- neither
    # the value nor the incumbent's provenance may move.
    g.record_marriage(
        a.id, b.id, "1880", "Friedenstal",
        fact_sources={"marriage_year": loser, "marriage_place": loser},
    )
    ((_, _, year, place, prov),) = g.recorded_marriages()
    assert (year, place) == ("1872", "Friedenstal")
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
    g.record_marriage(a.id, b.id, "1932", "Friedenstal")
    g.record_marriage(a.id, b.id, "1932", None)  # repeat, still no provenance
    ((_, _, year, place, prov),) = g.recorded_marriages()
    assert (year, place) == ("1932", "Friedenstal")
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
    c2 = g.get_or_create_person("Friedrich", "Bergholz", VARIANTS, 1)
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
    g.record_marriage(a.id, b.id, "1932", "Friedenstal", fact_sources={"marriage_year": src, "marriage_place": src})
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
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)

    g.add_relationship(Relationship("spouse", father.id, mother.id, 0.8, _evidence("u1")))
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _evidence("u2")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _evidence("u3")))

    year_src = FactSource("https://example.invalid/s1.txt", "husband row: married 1932")
    place_src = FactSource("https://example.invalid/s2.txt", "wife row: Friedenstal")
    g.record_marriage(
        father.id, mother.id, "1932", "Friedenstal",
        fact_sources={"marriage_year": year_src, "marriage_place": place_src},
    )

    fam = g.families(min_confidence=0.5)[0]
    assert (fam.marriage_year, fam.marriage_place) == ("1932", "Friedenstal")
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
        a.id, b.id, "1932", "Friedenstal",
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


# ---------------------------------------------------------------------------
# M069/S02: the spouse-generation-consistency withhold predicate. A bride
# recorded as married to a father AND to his son within one year is one
# marriage register event whose groom resolved to the wrong generation --
# structural evidence, never a name-similarity guess (INV-02).
# ---------------------------------------------------------------------------

def _bride_with_father_and_son(son_year="27 Jan 1902"):
    """A bride already married to the son of a same-surname father."""
    g = PersonGraph()
    bride = g.get_or_create_person("Maria", "Dornbrunn", VARIANTS, 0)
    father = g.get_or_create_person("Georg", "Quellenfeld", VARIANTS, 0)
    son = g.get_or_create_person("Friedrich", "Quellenfeld", VARIANTS, 1)
    g.add_relationship(Relationship("spouse", bride.id, son.id, 0.8, _evidence("sheet")))
    g.add_relationship(Relationship("parent-child", father.id, son.id, 0.9, _evidence("father-son")))
    g.record_marriage(bride.id, son.id, son_year, "Arcis")
    return g, bride, father, son


def test_spouse_generation_conflict_fires_for_father_son_same_surname_within_a_year():
    g, bride, father, _son = _bride_with_father_and_son()
    reason = g.spouse_generation_conflict(bride.id, father.id, "24 Jan 1902")
    assert reason is not None
    # Reviewable wording: names both grooms, states the structural signals.
    assert "Georg Quellenfeld" in reason and "Friedrich Quellenfeld" in reason
    assert "ancestor and descendant" in reason
    assert "1902" in reason
    assert "wrong generation" in reason
    assert "not a second marriage" in reason


def test_spouse_generation_conflict_is_read_only():
    """The predicate answers a question: no note, edge, node or marriage
    changes -- INV-03's withhold lives in the caller."""
    g, bride, father, son = _bride_with_father_and_son()
    marriages_before = dict(g._marriages)
    notes_before = {p.id: tuple(p.notes) for p in g.people()}
    edges_before = g.g.number_of_edges()
    people_before = len(list(g.people()))

    assert g.spouse_generation_conflict(bride.id, father.id, "1902") is not None
    assert (
        g.spouse_generation_conflict_spouse(bride.id, father.id, "1902")
        == son.id
    )

    assert dict(g._marriages) == marriages_before
    assert {p.id: tuple(p.notes) for p in g.people()} == notes_before
    assert g.g.number_of_edges() == edges_before
    assert len(list(g.people())) == people_before


def test_spouse_generation_conflict_fires_when_the_existing_spouse_is_the_ancestor():
    """Order-independent: the father may be the already recorded spouse and
    the son the candidate -- the same event with the register read second."""
    g = PersonGraph()
    bride = g.get_or_create_person("Maria", "Dornbrunn", VARIANTS, 0)
    father = g.get_or_create_person("Georg", "Quellenfeld", VARIANTS, 0)
    son = g.get_or_create_person("Friedrich", "Quellenfeld", VARIANTS, 1)
    g.add_relationship(Relationship("spouse", bride.id, father.id, 0.8, _evidence("register")))
    g.add_relationship(Relationship("parent-child", father.id, son.id, 0.9, _evidence("father-son")))
    g.record_marriage(bride.id, father.id, "24 Jan 1902", "Arcis")
    assert g.spouse_generation_conflict(bride.id, son.id, "1902") is not None
    assert g.spouse_generation_conflict_spouse(bride.id, son.id, "1902") == father.id


def test_spouse_generation_conflict_silent_for_serial_remarriage():
    """Years more than one apart is the legitimate widow-remarries-the-son
    case (or any second marriage into the same family), never withheld."""
    g, bride, father, _son = _bride_with_father_and_son(son_year="1902")
    assert g.spouse_generation_conflict(bride.id, father.id, "1925") is None


def test_spouse_generation_conflict_boundary_one_year_fires_two_years_does_not():
    g, bride, father, _son = _bride_with_father_and_son(son_year="1902")
    assert g.spouse_generation_conflict(bride.id, father.id, "1903") is not None
    assert g.spouse_generation_conflict(bride.id, father.id, "1904") is None


def test_spouse_generation_conflict_silent_when_the_candidate_year_is_missing():
    """A missing stated year is a refusal, not a conflict: the date that
    would decide it is absent (absence is not evidence)."""
    g, bride, father, _son = _bride_with_father_and_son(son_year="1902")
    assert g.spouse_generation_conflict(bride.id, father.id) is None


def test_spouse_generation_conflict_silent_when_the_existing_year_is_missing():
    g = PersonGraph()
    bride = g.get_or_create_person("Maria", "Dornbrunn", VARIANTS, 0)
    father = g.get_or_create_person("Georg", "Quellenfeld", VARIANTS, 0)
    son = g.get_or_create_person("Friedrich", "Quellenfeld", VARIANTS, 1)
    g.add_relationship(Relationship("spouse", bride.id, son.id, 0.8, _evidence("sheet")))
    g.add_relationship(Relationship("parent-child", father.id, son.id, 0.9, _evidence("father-son")))
    g.record_marriage(bride.id, son.id, None, "Arcis")  # recorded but undated
    assert g.spouse_generation_conflict(bride.id, father.id, "1902") is None


def test_spouse_generation_conflict_falls_back_to_the_recorded_candidate_year():
    """The review-apply path records the marriage first: with no explicit
    year argument the pair's own recorded year is the candidate year."""
    g, bride, father, _son = _bride_with_father_and_son(son_year="27 Jan 1902")
    g.record_marriage(bride.id, father.id, "24 Jan 1902", "Arcis")
    assert g.spouse_generation_conflict(bride.id, father.id) is not None


def test_spouse_generation_conflict_silent_for_unrelated_same_surname_pair():
    """Two Quellenfelds who are not ancestor/descendant -- brothers, cousins,
    or unrelated -- carry no generation collision."""
    g = PersonGraph()
    bride = g.get_or_create_person("Maria", "Dornbrunn", VARIANTS, 0)
    first = g.get_or_create_person("Georg", "Quellenfeld", VARIANTS, 0)
    second = g.get_or_create_person("Friedrich", "Quellenfeld", VARIANTS, 1)
    g.add_relationship(Relationship("spouse", bride.id, first.id, 0.8, _evidence("a")))
    g.add_relationship(Relationship("spouse", bride.id, second.id, 0.8, _evidence("b")))
    g.record_marriage(bride.id, first.id, "1902", "Arcis")
    assert g.spouse_generation_conflict(bride.id, second.id, "1902") is None


def test_spouse_generation_conflict_silent_for_different_surnames():
    """Ancestor/descendant spouses of the bride are not a collision when the
    two grooms do not share a surname (the son may carry his mother's)."""
    g = PersonGraph()
    bride = g.get_or_create_person("Maria", "Dornbrunn", VARIANTS, 0)
    father = g.get_or_create_person("Georg", "Quellenfeld", VARIANTS, 0)
    son = g.get_or_create_person("Friedrich", "Weber", VARIANTS, 1)
    g.add_relationship(Relationship("spouse", bride.id, son.id, 0.8, _evidence("sheet")))
    g.add_relationship(Relationship("parent-child", father.id, son.id, 0.9, _evidence("father-son")))
    g.record_marriage(bride.id, son.id, "1902", "Arcis")
    assert g.spouse_generation_conflict(bride.id, father.id, "1902") is None


def test_spouse_generation_conflict_never_uses_name_similarity():
    """INV-02: a near-miss surname spelling is not a shared surname -- only
    the canonical (casefolded/punctuation-folded) form can match."""
    g = PersonGraph()
    bride = g.get_or_create_person("Maria", "Dornbrunn", VARIANTS, 0)
    father = g.get_or_create_person("Georg", "Quellenveldt", VARIANTS, 0)
    son = g.get_or_create_person("Friedrich", "Quellenfeld", VARIANTS, 1)
    g.add_relationship(Relationship("spouse", bride.id, son.id, 0.8, _evidence("sheet")))
    g.add_relationship(Relationship("parent-child", father.id, son.id, 0.9, _evidence("father-son")))
    g.record_marriage(bride.id, son.id, "1902", "Arcis")
    assert g.spouse_generation_conflict(bride.id, father.id, "1902") is None


def test_spouse_generation_conflict_ignores_case_and_punctuation_in_the_surname():
    """The canonical surname comparison folds case and punctuation, so a
    register's ``QUELLENFELD,`` is the family-sheet's ``Quellenfeld``."""
    g = PersonGraph()
    bride = g.get_or_create_person("Maria", "Dornbrunn", VARIANTS, 0)
    father = g.get_or_create_person("Georg", "QUELLENFELD,", VARIANTS, 0)
    son = g.get_or_create_person("Friedrich", "Quellenfeld", VARIANTS, 1)
    assert g.get_person(father.id).primary_surname == "QUELLENFELD,"  # display text kept
    g.add_relationship(Relationship("spouse", bride.id, son.id, 0.8, _evidence("sheet")))
    g.add_relationship(Relationship("parent-child", father.id, son.id, 0.9, _evidence("father-son")))
    g.record_marriage(bride.id, son.id, "1902", "Arcis")
    assert g.spouse_generation_conflict(bride.id, father.id, "1902") is not None


def test_spouse_generation_conflict_silent_for_unknown_people_or_the_same_pair():
    g, bride, father, son = _bride_with_father_and_son()
    assert g.spouse_generation_conflict(bride.id, "P9999", "1902") is None
    assert g.spouse_generation_conflict("P9999", father.id, "1902") is None
    assert g.spouse_generation_conflict(bride.id, son.id, "1902") is None


def test_spouse_generation_conflict_spouse_names_the_already_recorded_groom():
    """The companion predicate hands the crawl the id of the union whose
    marriage already stands, so its INV-03 note can land on all three
    records (the withheld couple plus that groom)."""
    g, bride, father, son = _bride_with_father_and_son()
    assert g.spouse_generation_conflict_spouse(bride.id, father.id, "1902") == son.id
    assert g.spouse_generation_conflict_spouse(bride.id, father.id, "1925") is None
    assert g.spouse_generation_conflict_spouse(bride.id, "P9999", "1902") is None


def test_withhold_spouse_generation_collisions_removes_the_phantom_marriage():
    """The record-time guard misses a collision whose parent edge is only
    finalized later (pair-specific identity routing): the phantom marriage
    fact is recorded but its spouse edge is never added. The post-crawl pass
    re-checks the finished graph and removes the phantom marriage -- the one
    whose groom is the candidate, not the standing spouse edge -- while
    keeping the correct marriage and both person nodes (INV-03)."""
    g, bride, father, son = _bride_with_father_and_son()
    # The phantom: the bride is also recorded married to the father, same
    # year, but no spouse edge was ever added for it (the register row
    # produced only a marriage fact -- the real-corpus collision shape).
    g.record_marriage(bride.id, father.id, "24 Jan 1902", "Arcis")

    withheld = g.withhold_spouse_generation_collisions()

    assert len(withheld) == 1
    bride_id, phantom_id, standing_id, reason = withheld[0]
    assert bride_id == bride.id
    assert phantom_id == father.id  # the father is the wrong generation
    assert standing_id == son.id
    assert "wrong generation" in reason
    # The phantom marriage is gone; the correct one remains.
    marriage_keys = {
        frozenset((a, b)) for a, b, _y, _p, _s in g.recorded_marriages()
    }
    assert frozenset((bride.id, father.id)) not in marriage_keys
    assert frozenset((bride.id, son.id)) in marriage_keys
    # Both person nodes survive.
    people_ids = {p.id for p in g.people()}
    assert bride.id in people_ids
    assert father.id in people_ids


def test_withhold_spouse_generation_collisions_rolls_back_with_the_guard_flag():
    """--no-spouse-generation-conflict sets the graph flag False, so the
    post-crawl pass returns [] and the phantom marriage stays (the pre-M069
    export shape is restored byte-for-byte)."""
    g, bride, father, _son = _bride_with_father_and_son()
    g.record_marriage(bride.id, father.id, "24 Jan 1902", "Arcis")
    g.spouse_generation_conflict_guard = False

    assert g.withhold_spouse_generation_collisions() == []
    marriage_keys = {
        frozenset((a, b)) for a, b, _y, _p, _s in g.recorded_marriages()
    }
    assert frozenset((bride.id, father.id)) in marriage_keys
