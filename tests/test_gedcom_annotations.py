"""Kinship and connection annotations on every GEDCOM INDI record (M052/S02).

Every record class -- blood, affinal, each of the four unrelated connection
categories, and disconnected -- is written by :func:`write_gedcom` with
``root_id`` set, and the human-readable NOTE is checked alongside the custom
tags. The byte-identical-without-root_id contract is pinned too: an export
that passes no ``root_id`` must not carry a single annotation.

Synthetic-pool names only (INV-05). Every fixture is an in-memory graph;
nothing here touches the network or the on-disk cache.
"""

from __future__ import annotations

from pathlib import Path

from odessa_tool.gedcom_export import kinship_family_closure_ids, write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

KINSHIP_TAGS = ("_KINSHIP", "_AFFINAL", "_CONNECTION")
BLOOD_ONLY_TAGS = ("_DEGREE", "_REMOVAL", "_KINSHIP_TYPE")


def _rel(rel_type: str, person_a, person_b) -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=person_a.id,
        person_b=person_b.id,
        confidence=0.9,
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


def _pc(graph: PersonGraph, parent, child) -> None:
    """Record a parent -> child edge (the only edge that confers kinship)."""
    graph.add_relationship(_rel("parent-child", parent, child))


def _annotation_fixture() -> tuple[PersonGraph, dict[str, object]]:
    """One synthetic graph holding every annotation class.

    Blood: ``root`` (the origin), ``father``/``mother`` (parents),
    ``grandfather`` (shared MRCA) and ``cousin`` (first cousin: the
    grandfather's other grandchild through his daughter ``aunt``).

    Affinal: ``spouse`` -- the root's spouse, no blood path of her own.

    Unrelated connection categories (all reachable, none blood/affinal):

    * ``sibling`` -- a sibling edge to the root with no shared recorded
      parent, so connection without descent;
    * ``in_law`` -- the sibling's spouse (one marriage step, not first);
    * ``multi`` -- the in-law's other spouse (two marriage steps);
    * ``spouse_side`` -- the root's spouse's other spouse: the path starts
      with a spouse edge, which wins over the spouse count.

    ``disconnected`` has no relationship edge at all.
    """
    graph = PersonGraph()
    people = {
        "root": _p(graph, "Lydia", "Steinmark"),
        "father": _p(graph, "Jakob", "Steinmark"),
        "mother": _p(graph, "Anna", "Farnwald"),
        "grandfather": _p(graph, "Konrad", "Steinmark"),
        "aunt": _p(graph, "Martha", "Steinmark"),
        "cousin": _p(graph, "Emil", "Steinmark"),
        "spouse": _p(graph, "Adele", "Tannberg"),
        "spouse_parent": _p(graph, "Wendelin", "Tannberg"),
        "sibling": _p(graph, "Pauline", "Steinmark"),
        "in_law": _p(graph, "Farndbrook", "Moosbeck"),
        "multi": _p(graph, "Gerda", "Winteraue"),
        "spouse_side": _p(graph, "Klara", "Tannberg"),
        "disconnected": _p(graph, "Ida", "Winteraue"),
    }
    _pc(graph, people["grandfather"], people["father"])
    _pc(graph, people["grandfather"], people["aunt"])
    _pc(graph, people["father"], people["root"])
    _pc(graph, people["mother"], people["root"])
    _pc(graph, people["aunt"], people["cousin"])
    graph.add_relationship(_rel("spouse", people["root"], people["spouse"]))
    graph.add_relationship(_rel("sibling", people["root"], people["sibling"]))
    graph.add_relationship(_rel("spouse", people["sibling"], people["in_law"]))
    graph.add_relationship(_rel("spouse", people["in_law"], people["multi"]))
    graph.add_relationship(_rel("spouse", people["spouse"], people["spouse_side"]))
    # A family-closure-only member: the affinal spouse's own parent sits in
    # the spouse's FAM, so the kinship export pulls them in although they are
    # neither blood nor affinal themselves.
    _pc(graph, people["spouse_parent"], people["spouse"])
    return graph, people


def _records_by_stid(text: str) -> dict[str, list[str]]:
    """Every INDI record's lines, keyed by its ``1 _STID`` stable id.

    The stable id is the same content id :meth:`PersonGraph.person_stable_id`
    returns, so a test can find one person's record without relying on the
    ``@I<n>@`` renumbering or on display names.
    """
    records: dict[str, list[str]] = {}
    current: list[str] | None = None
    stid: str | None = None
    for line in text.splitlines():
        if line.startswith("0 "):
            if current is not None and stid is not None:
                records[stid] = current
            if line.endswith(" INDI"):
                current = []
                stid = None
            else:
                current = None
                stid = None
            continue
        if current is None:
            continue
        current.append(line)
        if line.startswith("1 _STID "):
            stid = line.split(" ", 2)[2]
    if current is not None and stid is not None:
        records[stid] = current
    return records


def _record_for(text: str, graph: PersonGraph, person) -> list[str]:
    return _records_by_stid(text)[graph.person_stable_id(person)]


def _tags(record: list[str]) -> dict[str, str]:
    """The ``_TAG value`` map of one INDI record (level-1 lines only)."""
    tags: dict[str, str] = {}
    for line in record:
        parts = line.split(" ", 2)
        if len(parts) == 3 and parts[0] == "1" and parts[1].startswith("_"):
            tags[parts[1]] = parts[2]
    return tags


def _notes(record: list[str]) -> list[str]:
    return [line.split(" ", 2)[2] for line in record if line.startswith("1 NOTE ")]


def _write(tmp_path: Path, graph: PersonGraph, name: str = "annotated.ged", **kwargs) -> str:
    out = tmp_path / name
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5, **kwargs)
    return out.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Blood
# ---------------------------------------------------------------------------

def test_blood_record_carries_degree_removal_and_term(tmp_path: Path):
    graph, people = _annotation_fixture()
    text = _write(tmp_path, graph, root_id=people["root"].id)

    cousin_tags = _tags(_record_for(text, graph, people["cousin"]))
    assert cousin_tags["_KINSHIP"] == "blood"
    assert cousin_tags["_AFFINAL"] == "N"
    assert cousin_tags["_CONNECTION"] == "blood"
    assert cousin_tags["_DEGREE"] == "4"  # two generations up each side
    assert cousin_tags["_REMOVAL"] == "0"
    assert cousin_tags["_KINSHIP_TYPE"] == "first cousin"
    assert "Kinship: first cousin (degree 4, removal 0)" in _notes(
        _record_for(text, graph, people["cousin"])
    )

    # a parent is degree 1; removal follows kinship_of's ancestor rule
    # (up_person == 0, so removal == degree for the direct ladder)
    father_tags = _tags(_record_for(text, graph, people["father"]))
    assert father_tags["_KINSHIP"] == "blood"
    assert father_tags["_DEGREE"] == "1"
    assert father_tags["_REMOVAL"] == "1"
    assert father_tags["_KINSHIP_TYPE"] == "parent"
    assert "Kinship: parent (degree 1, removal 1)" in _notes(
        _record_for(text, graph, people["father"])
    )

    # the origin is blood at degree 0 and names itself
    root_tags = _tags(_record_for(text, graph, people["root"]))
    assert root_tags["_KINSHIP"] == "blood"
    assert root_tags["_DEGREE"] == "0"
    assert root_tags["_REMOVAL"] == "0"
    assert root_tags["_KINSHIP_TYPE"] == "self"
    assert "Kinship: self (degree 0, removal 0)" in _notes(
        _record_for(text, graph, people["root"])
    )


# ---------------------------------------------------------------------------
# Affinal
# ---------------------------------------------------------------------------

def test_affinal_record_is_tagged_without_blood_fields(tmp_path: Path):
    graph, people = _annotation_fixture()
    text = _write(tmp_path, graph, root_id=people["root"].id)

    record = _record_for(text, graph, people["spouse"])
    tags = _tags(record)
    assert tags["_KINSHIP"] == "affinal"
    assert tags["_AFFINAL"] == "Y"
    assert tags["_CONNECTION"] == "affinal"
    assert not any(tag in tags for tag in BLOOD_ONLY_TAGS)
    assert _notes(record) == ["Kinship: affinal"]


# ---------------------------------------------------------------------------
# Unrelated connection categories
# ---------------------------------------------------------------------------

def test_every_unrelated_connection_category_is_tagged_and_noted(tmp_path: Path):
    graph, people = _annotation_fixture()
    text = _write(tmp_path, graph, root_id=people["root"].id)

    expected = {
        "sibling": "sibling-connected",
        "in_law": "in-law-of-relative",
        "multi": "multi-marriage-chain",
        "spouse_side": "spouse-side-family",
    }
    for role, category in expected.items():
        record = _record_for(text, graph, people[role])
        tags = _tags(record)
        assert tags["_KINSHIP"] == "unrelated", role
        assert tags["_AFFINAL"] == "N", role
        assert tags["_CONNECTION"] == category, role
        assert not any(tag in tags for tag in BLOOD_ONLY_TAGS), role
        assert f"Connection: {category}" in _notes(record), role


# ---------------------------------------------------------------------------
# Disconnected
# ---------------------------------------------------------------------------

def test_disconnected_person_is_tagged_in_the_full_export(tmp_path: Path):
    graph, people = _annotation_fixture()
    text = _write(tmp_path, graph, root_id=people["root"].id)

    record = _record_for(text, graph, people["disconnected"])
    tags = _tags(record)
    assert tags["_KINSHIP"] == "disconnected"
    assert tags["_AFFINAL"] == "N"
    assert tags["_CONNECTION"] == "disconnected"
    assert not any(tag in tags for tag in BLOOD_ONLY_TAGS)
    assert "Connection: disconnected" in _notes(record)


def test_disconnected_person_is_absent_from_the_kinship_export(tmp_path: Path):
    graph, people = _annotation_fixture()
    root_id = people["root"].id
    kinship_ids = kinship_family_closure_ids(graph, root_id, 0.5)
    assert people["disconnected"].id not in kinship_ids

    full_text = _write(tmp_path, graph, "full.ged", root_id=root_id)
    kinship_text = _write(
        tmp_path, graph, "kinship.ged", root_id=root_id,
        only_person_ids=kinship_ids,
    )

    assert "_KINSHIP disconnected" in full_text
    assert graph.person_stable_id(people["disconnected"]) not in _records_by_stid(kinship_text)
    assert "Ida" not in kinship_text
    # a family-closure-only member (the affinal spouse's parent) is present
    # and marked unrelated with a connection category, not left unannotated
    closure_record = _record_for(kinship_text, graph, people["spouse_parent"])
    assert _tags(closure_record)["_KINSHIP"] == "unrelated"
    assert _tags(closure_record)["_CONNECTION"] == "spouse-side-family"


# ---------------------------------------------------------------------------
# No root_id: byte-identical, unannotated records
# ---------------------------------------------------------------------------

def test_root_id_none_emits_no_tags_or_notes(tmp_path: Path):
    graph, _people = _annotation_fixture()
    text = _write(tmp_path, graph, "plain.ged")

    assert "_KINSHIP" not in text
    assert "_AFFINAL" not in text
    assert "_CONNECTION" not in text
    assert "_DEGREE" not in text
    assert "_REMOVAL" not in text
    assert "_KINSHIP_TYPE" not in text
    assert "Kinship:" not in text
    assert "Connection:" not in text


def test_root_id_none_is_byte_identical_to_the_legacy_call(tmp_path: Path):
    """The default argument is the old signature: an explicit
    ``root_id=None`` must produce exactly the pre-annotation bytes."""
    graph, _people = _annotation_fixture()
    legacy = tmp_path / "legacy.ged"
    explicit = tmp_path / "explicit_none.ged"
    write_gedcom(graph, legacy, min_confidence_for_structural_fam=0.5)
    write_gedcom(graph, explicit, min_confidence_for_structural_fam=0.5, root_id=None)
    assert legacy.read_bytes() == explicit.read_bytes()


# ---------------------------------------------------------------------------
# Shape / placement
# ---------------------------------------------------------------------------

def test_tags_sit_after_stid_and_sid_and_before_sex(tmp_path: Path):
    """Order: ``_STID`` (content binding), ``_SID`` (unique record id),
    then the kinship annotation block, then SEX (M052/S03 added ``_SID``
    between the two)."""
    graph, people = _annotation_fixture()
    text = _write(tmp_path, graph, root_id=people["root"].id)

    for record in _records_by_stid(text).values():
        stid_index = next(
            i for i, line in enumerate(record) if line.startswith("1 _STID ")
        )
        sid_index = next(
            i for i, line in enumerate(record) if line.startswith("1 _SID ")
        )
        kinship_index = next(
            i for i, line in enumerate(record) if line.startswith("1 _KINSHIP ")
        )
        assert sid_index == stid_index + 1
        assert kinship_index == sid_index + 1
        sex_indexes = [i for i, line in enumerate(record) if line.startswith("1 SEX ")]
        if sex_indexes:
            assert kinship_index < sex_indexes[0]


def test_annotations_use_ascii_tag_names_and_values(tmp_path: Path):
    graph, people = _annotation_fixture()
    text = _write(tmp_path, graph, root_id=people["root"].id)

    annotation_lines = [
        line for line in text.splitlines()
        if any(f" {tag} " in line for tag in KINSHIP_TAGS + BLOOD_ONLY_TAGS)
    ]
    assert len(annotation_lines) >= len(graph.people()) * 3
    assert all(line.isascii() for line in annotation_lines)


# ---------------------------------------------------------------------------
# Negative / boundary surface
# ---------------------------------------------------------------------------

def test_unknown_root_id_tags_every_person_disconnected(tmp_path: Path):
    """A stale root id must not raise and must not invent a relationship:
    no edge reaches an id that is not in the graph."""
    graph, _people = _annotation_fixture()
    text = _write(tmp_path, graph, "stale_root.ged", root_id="P999")

    for person in graph.people():
        tags = _tags(_record_for(text, graph, person))
        assert tags["_KINSHIP"] == "disconnected"
        assert tags["_AFFINAL"] == "N"
        assert tags["_CONNECTION"] == "disconnected"
        assert not any(tag in tags for tag in BLOOD_ONLY_TAGS)


def test_empty_graph_with_root_id_writes_no_annotation(tmp_path: Path):
    graph = PersonGraph()
    text = _write(tmp_path, graph, "empty.ged", root_id="P1")
    assert "_KINSHIP" not in text
    assert text.startswith("0 HEAD") and text.rstrip().endswith("0 TRLR")


def test_kinship_map_is_computed_once_per_file(tmp_path: Path, monkeypatch):
    """The whole-file pass is one kinship computation, not one per INDI."""
    import odessa_tool.gedcom_export as gedcom_export

    graph, people = _annotation_fixture()
    calls: list[str] = []
    real_kinship_of = gedcom_export.kinship_of

    def counting_kinship_of(g, root_id):
        calls.append(root_id)
        return real_kinship_of(g, root_id)

    monkeypatch.setattr(gedcom_export, "kinship_of", counting_kinship_of)
    _write(tmp_path, graph, "once.ged", root_id=people["root"].id)
    assert calls == [people["root"].id]
