from pathlib import Path

from gedcom.parser import Parser

from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


def _ev(url="u1", pattern="p"):
    return Evidence(document_url=url, search_name="", category="", snippet_text="evidence text", pattern_name=pattern)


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

    def _full_note_text(note_elem) -> str:
        # _add_text writes long values as CONT/CONC continuation records;
        # python-gedcom's get_value() only returns the first chunk
        parts = [note_elem.get_value() or ""]
        for child in note_elem.get_child_elements():
            if child.get_tag() == "CONT":
                parts.append("\n" + (child.get_value() or ""))
            elif child.get_tag() == "CONC":
                parts.append(child.get_value() or "")
        return "".join(parts)

    note_texts = [
        _full_note_text(c) for c in fams[0].get_child_elements() if c.get_tag() == "NOTE"
    ]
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

    def _full_note_texts(fam_elem) -> list[str]:
        # _add_text writes long values as CONT/CONC continuation records;
        # python-gedcom's get_value() only returns the first chunk
        texts = []
        for child in fam_elem.get_child_elements():
            if child.get_tag() != "NOTE":
                continue
            parts = [child.get_value() or ""]
            for sub in child.get_child_elements():
                if sub.get_tag() == "CONT":
                    parts.append("\n" + (sub.get_value() or ""))
                elif sub.get_tag() == "CONC":
                    parts.append(sub.get_value() or "")
            texts.append("".join(parts))
        return texts

    notes = _full_note_texts(fams[0])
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
