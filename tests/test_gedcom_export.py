from pathlib import Path

from gedcom.parser import Parser

from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


def _ev(url="u1", pattern="p"):
    return Evidence(document_url=url, search_name="", category="", snippet_text="evidence text", pattern_name=pattern)


def _full_note_text(note_elem) -> str:
    # _add_text writes long values as CONT/CONC continuation records;
    # python-gedcom's get_value() only returns the first chunk.
    parts = [note_elem.get_value() or ""]
    for child in note_elem.get_child_elements():
        if child.get_tag() == "CONT":
            parts.append("\n" + (child.get_value() or ""))
        elif child.get_tag() == "CONC":
            parts.append(child.get_value() or "")
    return "".join(parts)


def _fam_note_texts(fam_elem) -> list[str]:
    return [
        _full_note_text(c) for c in fam_elem.get_child_elements() if c.get_tag() == "NOTE"
    ]


def _sample_graph() -> PersonGraph:
    g = PersonGraph()
    father = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    mother = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    spouse = g.get_or_create_person("Maria", "Mueller", VARIANTS, 2)
    sibling = g.get_or_create_person("Anna", "Stumpp", VARIANTS, 1)

    g.add_relationship(Relationship("spouse", father.id, mother.id, 0.8, _ev("u1")))
    g.add_relationship(Relationship("parent-child", father.id, child.id, 0.9, _ev("u2")))
    g.add_relationship(Relationship("parent-child", mother.id, child.id, 0.9, _ev("u3")))
    g.add_relationship(Relationship("spouse", child.id, spouse.id, 0.6, _ev("u4")))
    g.add_relationship(Relationship("sibling", child.id, sibling.id, 0.9, _ev("u5")))
    # below the structural threshold -- should end up as a NOTE, not a FAMC/CHIL link
    g.add_relationship(Relationship("parent-child", father.id, sibling.id, 0.2, _ev("u6")))
    return g


def test_write_gedcom_produces_valid_structure(tmp_path: Path):
    graph = _sample_graph()
    out_path = tmp_path / "test.ged"
    write_gedcom(graph, out_path, min_confidence_for_structural_fam=0.5)

    text = out_path.read_text(encoding="utf-8")
    assert text.startswith("0 HEAD")
    assert text.rstrip().endswith("0 TRLR")
    assert "2 VERS 5.5.1" in text
    assert "1 CHAR UTF-8" in text


def test_write_gedcom_stamps_tool_sha_when_provided(tmp_path: Path):
    graph = _sample_graph()
    out_path = tmp_path / "test.ged"
    write_gedcom(graph, out_path, min_confidence_for_structural_fam=0.5, tool_sha="0" * 40)

    text = out_path.read_text(encoding="utf-8")
    assert "1 NOTE tool-sha " + "0" * 40 in text
    # It sits in the HEAD block, after the SOUR/NAME, before SUBM.
    assert text.index("1 NOTE tool-sha") < text.index("1 SUBM @SUBM@")


def test_write_gedcom_omits_tool_sha_by_default(tmp_path: Path):
    """Default (tool_sha=None) emits no stamp, so the file stays byte-identical
    to a pre-stamp export."""
    graph = _sample_graph()
    out_path = tmp_path / "test.ged"
    write_gedcom(graph, out_path, min_confidence_for_structural_fam=0.5)

    assert "tool-sha" not in out_path.read_text(encoding="utf-8")


def test_write_gedcom_tool_sha_is_deterministic(tmp_path: Path):
    """Same graph + same sha -> byte-identical files (no clock, no ordering)."""
    graph = _sample_graph()
    a = tmp_path / "a.ged"
    b = tmp_path / "b.ged"
    write_gedcom(graph, a, min_confidence_for_structural_fam=0.5, tool_sha="c" * 40)
    write_gedcom(graph, b, min_confidence_for_structural_fam=0.5, tool_sha="c" * 40)

    assert a.read_bytes() == b.read_bytes()


def _sample_graph_with_provenance() -> PersonGraph:
    g = _sample_graph()
    # Add fact provenance to the first person so @S@ records are emitted
    father = next(p for p in g.people() if p.primary_given == "Friedrich")
    g.merge_person_attrs(
        father.id,
        fact_sources={
            "birth_year": FactSource(document_url="https://example.invalid/doc-prov.txt", evidence_text="Friedrich born 1870"),
            "birth_place": FactSource(document_url="https://example.invalid/doc-prov.txt", evidence_text="Friedrich born 1870"),
        },
        birth_year="1870",
        birth_place="Alexanderhilf",
    )
    return g


def test_write_gedcom_round_trips_with_no_dangling_pointers(tmp_path: Path):
    graph = _sample_graph_with_provenance()
    out_path = tmp_path / "test.ged"
    write_gedcom(graph, out_path, min_confidence_for_structural_fam=0.5)

    parser = Parser()
    parser.parse_file(str(out_path), strict=False)
    root = parser.get_root_child_elements()

    indis = [e for e in root if e.get_tag() == "INDI"]
    fams = [e for e in root if e.get_tag() == "FAM"]
    assert len(indis) == 5
    assert len(fams) == 2  # the low-confidence sibling relationship never becomes a FAM

    pointers = {e.get_pointer() for e in root}
    for fam in fams:
        for child in fam.get_child_elements():
            if child.get_tag() in ("HUSB", "WIFE", "CHIL"):
                assert child.get_value() in pointers
    for indi in indis:
        for child in indi.get_child_elements():
            if child.get_tag() in ("FAMC", "FAMS"):
                assert child.get_value() in pointers

    # Every 2 SOUR xref must resolve to a defined 0 @Sx@ SOUR record
    import re
    text = out_path.read_text(encoding="utf-8")
    cited_sour = set(re.findall(r"2 SOUR (@S\d+@)", text))
    defined_sour = set(re.findall(r"0 (@S\d+@) SOUR", text))
    assert cited_sour == defined_sour, f"dangling SOUR pointers: cited={cited_sour} defined={defined_sour}"


def test_low_confidence_relationship_is_note_only_not_structural(tmp_path: Path):
    graph = _sample_graph()
    out_path = tmp_path / "test.ged"
    write_gedcom(graph, out_path, min_confidence_for_structural_fam=0.5)
    text = out_path.read_text(encoding="utf-8")

    # the 0.2-confidence father->sibling relationship must appear only as
    # a NOTE, never promote "Anna" into father's FAM as a CHIL
    parser = Parser()
    parser.parse_file(str(out_path), strict=False)
    root = parser.get_root_child_elements()
    fam1 = next(e for e in root if e.get_tag() == "FAM")
    child_pointers = [
        c.get_value() for c in fam1.get_child_elements() if c.get_tag() == "CHIL"
    ]
    anna = next(e for e in root if e.get_tag() == "INDI" and "Anna" in e.get_name()[0])
    assert anna.get_pointer() not in child_pointers
    assert "Unverified/unstructured relationship candidate" in text


def test_write_gedcom_empty_graph(tmp_path: Path):
    graph = PersonGraph()
    out_path = tmp_path / "empty.ged"
    write_gedcom(graph, out_path)
    text = out_path.read_text(encoding="utf-8")
    assert "0 HEAD" in text and "0 TRLR" in text


def test_write_gedcom_only_person_ids_drops_unconnected_people_and_their_family(tmp_path: Path):
    graph = _sample_graph()
    father = next(p for p in graph.people() if p.primary_given == "Friedrich")
    # a same-named person's unrelated document, and a couple only married
    # to each other -- neither reachable from `father`'s own component
    stray = graph.get_or_create_person("Elwire", "Ahlbrook", VARIANTS, 3)
    stray_spouse = graph.get_or_create_person("Andreas", "Ahlkuhle", VARIANTS, 3)
    graph.add_relationship(Relationship("spouse", stray.id, stray_spouse.id, 0.9, _ev("u7")))

    linked = graph.connected_people(father.id)
    assert stray.id not in linked and stray_spouse.id not in linked

    out_path = tmp_path / "linked.ged"
    write_gedcom(graph, out_path, min_confidence_for_structural_fam=0.5, only_person_ids=linked)
    text = out_path.read_text(encoding="utf-8")

    parser = Parser()
    parser.parse_file(str(out_path), strict=False)
    root = parser.get_root_child_elements()
    indis = [e for e in root if e.get_tag() == "INDI"]
    fams = [e for e in root if e.get_tag() == "FAM"]

    assert len(indis) == 5  # the 5 people from _sample_graph, not the 2 strays
    assert "Elwire" not in text and "Ahlkuhle" not in text
    assert len(fams) == 2  # no new FAM for the excluded stray couple


# ---------------------------------------------------------------------------
# R006: an unresolvable (both-unknown-sex) parent pair exports its review
# note on the FAM record, and the file still round-trips.
# ---------------------------------------------------------------------------

def _both_unknown_sex_parent_graph() -> PersonGraph:
    g = PersonGraph()
    # created in this order so a.id < b.id: the note claims "lower person id
    # first", so the written file must agree with that claim
    a = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, child.id, 0.9, _ev("u1")))
    g.add_relationship(Relationship("parent-child", b.id, child.id, 0.9, _ev("u2")))
    return g


def test_gedcom_both_unknown_sex_pair_writes_review_note_on_fam_record(tmp_path: Path):
    graph = _both_unknown_sex_parent_graph()
    out = tmp_path / "unknown_sex.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")

    # the note reaches the written .ged with its D-11 wording
    assert "Neither recorded parent has a recorded sex" in text
    assert "arbitrary (lower person id first)" in text
    # and it is NOT the same-sex note's wording (D-11 distinguishability)
    assert "same recorded sex" not in text

    # the note lives on the FAM record (a 1 NOTE under FAM), not on an INDI
    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()
    fams = [e for e in root if e.get_tag() == "FAM"]
    assert len(fams) == 1

    note_texts = _fam_note_texts(fams[0])
    assert any("Neither recorded parent has a recorded sex" in n for n in note_texts)


def test_gedcom_both_unknown_sex_pair_round_trips_with_no_dangling_pointers(tmp_path: Path):
    graph = _both_unknown_sex_parent_graph()
    out = tmp_path / "unknown_sex_rt.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)

    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()

    indis = [e for e in root if e.get_tag() == "INDI"]
    fams = [e for e in root if e.get_tag() == "FAM"]
    assert len(indis) == 3
    assert len(fams) == 1

    pointers = {e.get_pointer() for e in root}
    # both parents kept: the FAM carries exactly one HUSB and one WIFE, both resolvable
    fam_children = fams[0].get_child_elements()
    assert len([c for c in fam_children if c.get_tag() == "HUSB"]) == 1
    assert len([c for c in fam_children if c.get_tag() == "WIFE"]) == 1
    for fam in fams:
        for child in fam_children:
            if child.get_tag() in ("HUSB", "WIFE", "CHIL"):
                assert child.get_value() in pointers
    for indi in indis:
        for child in indi.get_child_elements():
            if child.get_tag() in ("FAMC", "FAMS"):
                assert child.get_value() in pointers


# ---------------------------------------------------------------------------
# D-10 GEDCOM name forms for partially-named persons (R005)
# ---------------------------------------------------------------------------

def _partial_graph_given_only(given: str, surname: str = "") -> PersonGraph:
    g = PersonGraph()
    g.get_or_create_person(given, surname, VARIANTS, 0)
    return g


def test_gedcom_name_line_full_name(tmp_path: Path):
    graph = _partial_graph_given_only("Katharina", "Sterbstift")
    out = tmp_path / "full.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")
    assert "1 NAME Katharina /Sterbstift/" in text


def test_gedcom_name_line_given_only(tmp_path: Path):
    # D-10: empty surname → "Given //"
    graph = _partial_graph_given_only("Katharina", "")
    out = tmp_path / "given_only.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")
    assert "1 NAME Katharina //" in text


def test_gedcom_name_line_surname_only(tmp_path: Path):
    # D-10: empty given → "/Surname/" with no leading space
    g = PersonGraph()
    g.get_or_create_person("", "Kessler", VARIANTS, 0)
    out = tmp_path / "surname_only.ged"
    write_gedcom(g, out)
    text = out.read_text(encoding="utf-8")
    assert "1 NAME /Kessler/" in text
    # Must NOT have a leading space before the opening slash
    assert "1 NAME  /Kessler/" not in text


def test_gedcom_name_line_given_only_round_trips(tmp_path: Path):
    graph = _partial_graph_given_only("Gertrude", "")
    out = tmp_path / "rt.ged"
    write_gedcom(graph, out)
    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()
    indis = [e for e in root if e.get_tag() == "INDI"]
    assert len(indis) == 1
    # parser parses back the given name
    name_elem = next(
        c for c in indis[0].get_child_elements() if c.get_tag() == "NAME"
    )
    assert "Gertrude" in name_elem.get_value()


def test_gedcom_name_line_surname_only_round_trips(tmp_path: Path):
    g = PersonGraph()
    g.get_or_create_person("", "Waldmann", VARIANTS, 0)
    out = tmp_path / "rt2.ged"
    write_gedcom(g, out)
    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()
    indis = [e for e in root if e.get_tag() == "INDI"]
    assert len(indis) == 1
    name_elem = next(
        c for c in indis[0].get_child_elements() if c.get_tag() == "NAME"
    )
    assert "Waldmann" in name_elem.get_value()


# ---------------------------------------------------------------------------
# D150: the additive cross-crawl identity tag
# ---------------------------------------------------------------------------

def test_gedcom_each_indi_carries_the_stable_id_custom_tag(tmp_path: Path):
    """Every INDI record emits ``1 _STID <stable_id>`` beside its NAME:
    additive, unknown-tag-ignoring, and content-derived rather than the
    renumbered P<n> xref."""
    import re

    graph = _sample_graph()
    graph.merge_person_attrs(
        next(p for p in graph.people() if p.primary_given == "Karl").id,
        birth_year="1896",
        birth_place="Alexanderhilf",
    )
    out_path = tmp_path / "stable.ged"
    write_gedcom(graph, out_path, min_confidence_for_structural_fam=0.5)

    text = out_path.read_text(encoding="utf-8")
    stids = re.findall(r"^1 _STID ([0-9a-f]{40})$", text, flags=re.M)
    assert len(stids) == len(graph.people())
    assert set(stids) == {graph.person_stable_id(p) for p in graph.people()}

    # Still a structurally valid GEDCOM: the custom tag does not disturb
    # the INDI records or their pointers.
    parser = Parser()
    parser.parse_file(str(out_path), strict=False)
    root = parser.get_root_child_elements()
    indis = [e for e in root if e.get_tag() == "INDI"]
    assert len(indis) == len(graph.people())
    for indi in indis:
        assert any(c.get_tag() == "_STID" for c in indi.get_child_elements())


# ---------------------------------------------------------------------------
# R006 guard pair: the other two review-flag notes that family_groups()
# attaches to FAM records must also reach the written .ged, so a refactor
# of the note plumbing cannot silently drop the flags while the facts sail
# through. Same shape as the unknown-sex seam test above; the wording
# asserts are the D-11 distinguishability contract.
# ---------------------------------------------------------------------------

def _inferred_grouping_graph() -> PersonGraph:
    g = PersonGraph()
    # two parents, no spouse edge anywhere -- the family grouping is
    # inferred from the shared child alone
    a = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Christine", "Krieger", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, child.id, 0.9, _ev("u1")))
    g.add_relationship(Relationship("parent-child", b.id, child.id, 0.9, _ev("u2")))
    g.merge_person_attrs(a.id, sex="M")
    g.merge_person_attrs(b.id, sex="F")
    return g


def test_gedcom_inferred_grouping_writes_review_note_on_fam_record(tmp_path: Path):
    graph = _inferred_grouping_graph()
    out = tmp_path / "inferred.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)

    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()
    fams = [e for e in root if e.get_tag() == "FAM"]
    assert len(fams) == 1

    notes = _fam_note_texts(fams[0])
    assert any("inferred family grouping" in n for n in notes), notes


def _both_same_recorded_sex_graph() -> PersonGraph:
    g = PersonGraph()
    a = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    b = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    child = g.get_or_create_person("Otto", "Weber", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", a.id, child.id, 0.9, _ev("u1")))
    g.add_relationship(Relationship("parent-child", b.id, child.id, 0.9, _ev("u2")))
    g.merge_person_attrs(a.id, sex="M")
    g.merge_person_attrs(b.id, sex="M")
    return g


def test_gedcom_both_same_recorded_sex_pair_writes_review_note_on_fam_record(tmp_path: Path):
    graph = _both_same_recorded_sex_graph()
    out = tmp_path / "same_sex.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")

    # the note reaches the written .ged with its D-11 wording
    assert "same recorded sex" in text
    assert "Both recorded parents have the same recorded sex" in text
    # and it is NOT the other note's wording (D-11 distinguishability)
    assert "Neither recorded parent" not in text

# ---------------------------------------------------------------------------
# Sex provenance: a SEX value whose winning statement carries no document
# (merged across identity surgery via the provenance-less scalar path)
# must not export as a bare 1 SEX with its provenance silently absent --
# the same visible-gap discipline the note writers use elsewhere.
# ---------------------------------------------------------------------------

def test_gedcom_sex_without_linked_statement_writes_visibility_note(tmp_path: Path):
    g = PersonGraph()
    someone = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    # No fact_sources: the value lands on the provenance-less scalar path
    # (models.py _assign_scalar), exactly the shape identity-surgery merges
    # produce when they copy a derived scalar without stating a document.
    g.merge_person_attrs(someone.id, sex="M")
    g.add_relationship(Relationship("parent-child", someone.id, child.id, 0.9, _ev("u1")))
    out = tmp_path / "sex_no_source.ged"
    write_gedcom(g, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")

    assert "1 SEX M" in text
    assert "Sex recorded without a linked source row" in text
    # the linked path's wording (and no fabricated citation) is absent
    assert "Sex stated as" not in text

    # the healthy path is untouched: a sex merged WITH a fact source keeps
    # its "Sex stated as ..." note and gains no gap note
    g2 = PersonGraph()
    sourced = g2.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    g2.merge_person_attrs(
        sourced.id,
        sex="M",
        fact_sources={"sex": FactSource(_ev("u9").document_url, "M stated")},
    )
    out2 = tmp_path / "sex_with_source.ged"
    write_gedcom(g2, out2, min_confidence_for_structural_fam=0.5)
    text2 = out2.read_text(encoding="utf-8")
    assert 'Sex stated as M. Source: ' in text2
    assert "Sex recorded without a linked source row" not in text2


def test_gedcom_sex_source_less_winner_suppresses_conflicting_citation(tmp_path: Path):
    # The mixed store: a document-backed statement lost when identity
    # surgery overwrote the winner with a provenance-less scalar (the sex
    # property setter). The exported 1 SEX follows the source-less winner,
    # so a linked citation of a DIFFERENT value would contradict it and is
    # suppressed; the gap note flags the surviving value's missing source.
    g = PersonGraph()
    someone = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", someone.id, child.id, 0.9, _ev("u1")))
    g.merge_person_attrs(
        someone.id,
        sex="F",
        fact_sources={"sex": FactSource(_ev("u9").document_url, "F stated")},
    )
    someone.sex = "M"
    out = tmp_path / "sex_conflict.ged"
    write_gedcom(g, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")

    assert "1 SEX M" in text
    assert "Sex recorded without a linked source row" in text
    # the conflicting linked citation (F) is gone, not presented beside M
    assert "Sex stated as F" not in text


def test_gedcom_sex_source_less_winner_keeps_a_matching_citation(tmp_path: Path):
    # A source-less winner whose value a document still corroborates keeps
    # that same-value citation beside the gap note.
    g = PersonGraph()
    someone = g.get_or_create_person("Friedrich", "Stumpp", VARIANTS, 0)
    child = g.get_or_create_person("Karl", "Stumpp", VARIANTS, 1)
    g.add_relationship(Relationship("parent-child", someone.id, child.id, 0.9, _ev("u1")))
    g.merge_person_attrs(
        someone.id,
        sex="M",
        fact_sources={"sex": FactSource(_ev("u9").document_url, "M stated")},
    )
    # overwrite with a same-valued source-less winner
    someone.sex = "M"
    out = tmp_path / "sex_same_value.ged"
    write_gedcom(g, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")

    assert "1 SEX M" in text
    assert 'Sex stated as M. Source: ' in text
    assert "Sex recorded without a linked source row" in text


# ---------------------------------------------------------------------------
# Place enrichment (MAP/LATI/LONG + current-name NOTE), default-on
# ---------------------------------------------------------------------------

def _enriched_person_graph() -> PersonGraph:
    g = PersonGraph()
    person = g.get_or_create_person("Lydia", "Stumpp", VARIANTS, 0)
    g.merge_person_attrs(
        person.id,
        birth_year="1902",
        birth_place="Neu Arcis",
        death_year="1980",
        death_place="Friedenstal",
    )
    return g


def test_gedcom_place_enrichment_emits_coordinates_and_current_name(tmp_path: Path):
    graph = _enriched_person_graph()
    out = tmp_path / "enriched.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")

    assert "2 PLAC Neu Arcis\n3 MAP\n4 LATI N46.07722222\n4 LONG E29.50055556" in text
    assert "3 NOTE current name: Vyshniaky" in text
    assert "2 PLAC Friedenstal\n3 MAP\n4 LATI N46.05833333\n4 LONG E29.39444444" in text
    assert "3 NOTE current name: Myrnopillia" in text


def test_gedcom_place_enrichment_can_be_switched_off(tmp_path: Path):
    graph = _enriched_person_graph()
    out = tmp_path / "bare.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5, enrich_places=False)
    text = out.read_text(encoding="utf-8")

    assert "2 PLAC Neu Arcis" in text
    assert "2 PLAC Friedenstal" in text
    assert " MAP\n" not in text
    assert "LATI" not in text
    assert "LONG" not in text
    assert "current name:" not in text
