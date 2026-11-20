"""Structural identity and integrity of the written GEDCOM (M052/S03).

``_STID`` binds a record to a person's *content*: it is derived from the
name key plus the canonicalized birth/death data, so two same-named people
with no disambiguating data hash to one value. That is correct for a
cross-crawl binding and useless as a within-file record key. The writer
therefore also emits ``_SID`` -- the graph's ``P<n>`` handle, which the
review export already uses -- immediately after ``_STID``, and it must be
unique across every INDI record of every exported scope.

These tests exercise the real writer (full, ``_linked`` and ``_kinship``
scopes) against an in-memory graph, never the network or the on-disk cache,
and then read each written file back through
:func:`odessa_tool.gedcom_validate.validate_gedcom` -- the acceptance path an
export consumer has. The graph deliberately carries an affinal spouse, that
spouse's non-kin parent, a sibling-only connected person, a disconnected
person and a split same-name pair, so the three scopes differ in the ways
the scope rules claim. All names come from the synthetic pool (INV-05).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from odessa_tool.gedcom_export import kinship_family_closure_ids, write_gedcom
from odessa_tool.gedcom_validate import validate_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.kinship import (
    CONNECTION_SIBLING,
    CONNECTION_SPOUSE_SIDE,
    connection_category,
    kinship_dot_member_ids,
    kinship_of,
)
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

# One synthetic document URL cited by a vital fact, so every export carries a
# real ``SOUR`` record and the validator's pointer check is not vacuous.
SHEET_URL = "https://example.invalid/sheet.txt"
BIRTH_ROW = "synthetic birth row"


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


def _p(graph: PersonGraph, given: str, surname: str, depth: int = 0,
       identity_suffix: str | None = None):
    return graph.get_or_create_person(
        given, surname, VARIANTS, depth, identity_suffix=identity_suffix,
    )


def _build_graph() -> tuple[PersonGraph, dict[str, object]]:
    """One origin component plus a fully disconnected person, covering every
    scope rule the writer implements.

    ``root`` and ``split`` share a name and carry no birth/death data, so
    they share one ``_STID``; the identity suffix is what keeps them two
    distinct Person nodes (the same mechanism the crawl uses to split two
    same-named people whose records never positively agree). The split
    person is a sibling of the root, which pulls them into the kinship
    file's family closure but not into the kin seed itself.

    The four non-obvious members are what make the three scopes differ:

    * ``spouse`` -- a spouse of the blood root, hence affinal kin;
    * ``spouse_father`` -- the affinal spouse's own parent: a member of a
      family that holds a kin seed, so the kinship *closure* keeps him
      even though he is not kin and is ``spouse-side-family``;
    * ``sibling_only`` -- a sibling edge and nothing else: connected to the
      root (so the linked export keeps them) but in no family, hence not
      kin and outside the kinship closure;
    * ``disconnected`` -- no edge at all, so the full export alone has them.

    ``father`` carries one birth fact with provenance, which is what makes
    the writer emit a ``SOUR`` record for the reference checks to resolve.
    """
    graph = PersonGraph()
    root = _p(graph, "Karl", "Mustermann")
    father = _p(graph, "Sterbweiderich", "Mustermann")
    mother = _p(graph, "Christine", "Mueller")
    split = _p(graph, "Karl", "Mustermann", depth=1, identity_suffix="1899")
    spouse = _p(graph, "Anna", "Weber")
    spouse_father = _p(graph, "Wilhelm", "Weber")
    sibling_only = _p(graph, "Otto", "Ahlbruch")
    disconnected = _p(graph, "Emil", "Vogt")

    # A cited vital fact, so the export carries a level-2 ``SOUR @S1@``.
    # Written through the statement funnel (M065/S03): the writer cites
    # ``person.statements_for``, so a direct ``fact_provenance`` assignment
    # would be a citation no document-backed statement supports.
    graph.merge_person_attrs(
        father.id,
        fact_sources={"birth_year": FactSource(SHEET_URL, BIRTH_ROW)},
        birth_year="1870",
    )

    graph.add_relationship(_rel("spouse", father, mother))
    graph.add_relationship(_rel("parent-child", father, root))
    graph.add_relationship(_rel("parent-child", mother, root))
    graph.add_relationship(_rel("parent-child", father, split))
    graph.add_relationship(_rel("parent-child", mother, split))
    graph.add_relationship(_rel("spouse", root, spouse))
    graph.add_relationship(_rel("parent-child", spouse_father, spouse))
    graph.add_relationship(_rel("sibling", root, sibling_only))

    # Precondition of the interesting case: distinct nodes, one stable id.
    assert root.id != split.id
    assert graph.person_stable_id(root) == graph.person_stable_id(split)
    # Preconditions of the scope fixtures: each person lands in the one
    # scope bucket the corresponding test asserts about.
    assert connection_category(graph, root.id, sibling_only.id) == CONNECTION_SIBLING
    assert connection_category(graph, root.id, spouse_father.id) == CONNECTION_SPOUSE_SIDE

    return graph, {
        "root": root,
        "father": father,
        "mother": mother,
        "split": split,
        "spouse": spouse,
        "spouse_father": spouse_father,
        "sibling_only": sibling_only,
        "disconnected": disconnected,
    }


def _indi_tag_sequences(text: str) -> list[list[str]]:
    """The level-1 tags of every INDI record, in written order."""
    sequences: list[list[str]] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("0 @") and line.endswith(" INDI"):
            current = []
            sequences.append(current)
        elif line.startswith("0 "):
            current = None
        elif current is not None and line.startswith("1 "):
            current.append(line.split(" ", 2)[1])
    return sequences


def _indi_tags(text: str) -> list[dict[str, str]]:
    """Every INDI record's level-1 tags mapped to their values (first
    occurrence wins -- sufficient for the single-valued identity tags)."""
    records: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in text.splitlines():
        if line.startswith("0 @") and line.endswith(" INDI"):
            current = {}
            records.append(current)
        elif line.startswith("0 "):
            current = None
        elif current is not None and line.startswith("1 "):
            parts = line.split(" ", 2)
            if len(parts) >= 2:
                current.setdefault(parts[1], parts[2] if len(parts) > 2 else "")
    return records


def _sid_records(text: str) -> dict[str, dict[str, str]]:
    """INDI records keyed by their ``_SID`` (the unique record handle)."""
    return {record["_SID"]: record for record in _indi_tags(text)}


def _scopes(graph: PersonGraph, root) -> dict[str, set[str] | None]:
    """The three ``only_person_ids`` scopes the CLI writes (``None`` = all)."""
    return {
        "full": None,
        "linked": graph.connected_people(root.id),
        "kinship": kinship_family_closure_ids(graph, root.id, 0.5),
    }


def _write_all(
    graph: PersonGraph, out_dir: Path, root,
) -> dict[str, Path]:
    """Write the three scopes the CLI writes, all with kinship tags on."""
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "full": out_dir / "Mustermann_Karl.ged",
        "linked": out_dir / "Mustermann_Karl_linked.ged",
        "kinship": out_dir / "Mustermann_Karl_kinship.ged",
    }
    write_gedcom(graph, paths["full"], 0.5, root_id=root.id)
    write_gedcom(
        graph, paths["linked"], 0.5,
        only_person_ids=graph.connected_people(root.id), root_id=root.id,
    )
    write_gedcom(
        graph, paths["kinship"], 0.5,
        only_person_ids=kinship_family_closure_ids(graph, root.id, 0.5),
        root_id=root.id,
    )
    return paths


def _expected_counts(
    graph: PersonGraph, scope: set[str] | None,
) -> dict[str, int]:
    """The INDI/FAM counts ``write_gedcom`` must produce for one scope.

    Mirrors the writer's own filter deliberately: the point of the assertion
    is that the validator counts the file the writer actually produced, so a
    helper that called the writer's internals would only restate it. The
    scope sets themselves come from the public helpers the CLI uses.
    """
    people = [p for p in graph.people() if scope is None or p.id in scope]
    families = graph.families(min_confidence=0.5)
    if scope is not None:
        families = [
            fam for fam in families
            if (fam.husb_id is None or fam.husb_id in scope)
            and (fam.wife_id is None or fam.wife_id in scope)
            and all(cid in scope for cid in fam.child_ids)
        ]
    return {"indi": len(people), "fam": len(families)}


# ---------------------------------------------------------------------------
# _STID stays the content binding; _SID is the unique record identity
# ---------------------------------------------------------------------------

def test_split_same_name_identities_share_stid_but_have_distinct_sid(tmp_path: Path):
    graph, people = _build_graph()
    out = tmp_path / "full.ged"
    write_gedcom(graph, out)

    records = _sid_records(out.read_text(encoding="utf-8"))
    root_record = records[people["root"].id]
    split_record = records[people["split"].id]

    assert root_record["_STID"] == split_record["_STID"]
    assert root_record["_SID"] == people["root"].id
    assert split_record["_SID"] == people["split"].id
    assert root_record["_SID"] != split_record["_SID"]


def test_sid_immediately_follows_stid_and_precedes_kinship_tags(tmp_path: Path):
    graph, people = _build_graph()
    out = tmp_path / "ordered.ged"
    write_gedcom(graph, out, root_id=people["root"].id)

    sequences = _indi_tag_sequences(out.read_text(encoding="utf-8"))
    assert sequences, "expected at least one INDI record"
    for tags in sequences:
        assert "_STID" in tags and "_SID" in tags and "_KINSHIP" in tags
        stid_at = tags.index("_STID")
        assert tags[stid_at + 1] == "_SID"
        assert stid_at < tags.index("_KINSHIP")


def test_sid_is_unique_in_full_linked_and_kinship_exports(tmp_path: Path):
    graph, people = _build_graph()
    paths = _write_all(graph, tmp_path, people["root"])

    for scope, path in paths.items():
        sids = [record["_SID"] for record in _indi_tags(path.read_text(encoding="utf-8"))]
        assert sids, f"{scope} export wrote no INDI records"
        assert len(sids) == len(set(sids)), f"duplicate _SID in {scope}: {sids}"

    full_sids = {
        record["_SID"] for record in _indi_tags(paths["full"].read_text(encoding="utf-8"))
    }
    assert full_sids == {person.id for person in graph.people()}
    # The scopes genuinely differ: the disconnected person is full-only.
    linked_sids = {
        record["_SID"] for record in _indi_tags(paths["linked"].read_text(encoding="utf-8"))
    }
    assert people["disconnected"].id not in linked_sids
    assert people["disconnected"].id in full_sids


def test_every_indi_sid_equals_its_person_id(tmp_path: Path):
    graph, people = _build_graph()
    out = tmp_path / "full.ged"
    write_gedcom(graph, out)

    records = _indi_tags(out.read_text(encoding="utf-8"))
    assert len(records) == len(graph.people())
    by_sid = {record["_SID"]: record for record in records}
    for person in graph.people():
        assert person.id in by_sid, f"missing INDI for {person.id}"
        # The record's content binding still resolves back to the person.
        assert by_sid[person.id]["_STID"] == graph.person_stable_id(person)


# ---------------------------------------------------------------------------
# The validator on the real exported scopes
# ---------------------------------------------------------------------------

_DANGLING_CODES = {
    "dangling_fam",
    "dangling_indi",
    "dangling_sour",
    "duplicate_xref",
    "empty_fam",
}


def test_validator_accepts_every_export_scope(tmp_path: Path):
    """Every scope the writer produces is structurally valid, and the
    reported counts are the writer's own scope sets."""
    graph, people = _build_graph()
    root = people["root"]
    scopes = _scopes(graph, root)
    paths = _write_all(graph, tmp_path, root)

    for scope, path in paths.items():
        report = validate_gedcom(path)
        assert report["ok"], f"{scope} export has errors: {report['errors']}"
        assert report["path"] == str(path)

        expected = _expected_counts(graph, scopes[scope])
        assert report["counts"]["indi"] == expected["indi"], (
            f"{scope}: INDI count {report['counts']['indi']} != {expected['indi']}"
        )
        assert report["counts"]["fam"] == expected["fam"], (
            f"{scope}: FAM count {report['counts']['fam']} != {expected['fam']}"
        )
        # The fixture cites exactly one document, so the pointer check is
        # exercised rather than vacuously true on an empty SOUR set.
        assert report["counts"]["sour"] == 1
        assert report["counts"]["unique_sid"] == report["counts"]["indi"]

        # The split same-name pair is in every scope: one repeated _STID is
        # a warning, never an error, and never a repeated _SID.
        assert report["counts"]["duplicate_stid_groups"] == 1
        assert [w["code"] for w in report["warnings"]] == ["duplicate_stid"]
        assert "duplicate_stid" not in {e["code"] for e in report["errors"]}
        assert not ({e["code"] for e in report["errors"]} & _DANGLING_CODES)

        sids = [
            record["_SID"]
            for record in _indi_tags(path.read_text(encoding="utf-8"))
        ]
        assert len(sids) == len(set(sids)), f"duplicate _SID in {scope}: {sids}"


def test_kinship_export_drops_non_kin_but_keeps_closure_members(tmp_path: Path):
    """The kinship scope is the kin seed plus the family closure -- no
    disconnected person, no sibling-only person, but the affinal spouse's
    non-kin parent is present."""
    graph, people = _build_graph()
    root = people["root"]
    paths = _write_all(graph, tmp_path, root)

    seed = kinship_dot_member_ids(kinship_of(graph, root.id), root.id)
    closure = kinship_family_closure_ids(graph, root.id, 0.5)
    assert closure - seed == {people["spouse_father"].id}, (
        "fixture must contribute exactly one closure-only, non-kin member"
    )

    kinship_sids = {
        record["_SID"]
        for record in _indi_tags(paths["kinship"].read_text(encoding="utf-8"))
    }
    assert kinship_sids == closure
    assert people["disconnected"].id not in kinship_sids
    assert people["sibling_only"].id not in kinship_sids
    assert people["spouse_father"].id in kinship_sids

    # The linked scope is the wider connected component: it keeps the
    # sibling-only person, and still drops the disconnected one.
    linked_sids = {
        record["_SID"]
        for record in _indi_tags(paths["linked"].read_text(encoding="utf-8"))
    }
    assert people["sibling_only"].id in linked_sids
    assert people["disconnected"].id not in linked_sids

    report = validate_gedcom(paths["kinship"])
    assert report["ok"], report["errors"]
    # The closure member's own FAM record is complete, so no dangling refs.
    assert not ({e["code"] for e in report["errors"]} & _DANGLING_CODES)


@pytest.mark.parametrize(
    "pattern,replacement,expected_code",
    [
        (r"^1 FAMC @F\d+@", "1 FAMC @F9@", "dangling_fam"),
        (r"^1 HUSB @I\d+@", "1 HUSB @I99@", "dangling_indi"),
        (r"^2 SOUR @S\d+@", "2 SOUR @S9@", "dangling_sour"),
    ],
)
def test_validator_reports_a_corrupted_xref(
    tmp_path: Path, pattern: str, replacement: str, expected_code: str,
):
    """Corrupting one xref in a temp copy is reported as a dangling
    reference, and validation leaves the bytes alone."""
    graph, people = _build_graph()
    full = tmp_path / "full.ged"
    write_gedcom(graph, full, 0.5, root_id=people["root"].id)

    text = full.read_text(encoding="utf-8")
    corrupted_text, replacements = re.subn(
        pattern, replacement, text, count=1, flags=re.MULTILINE,
    )
    assert replacements == 1, f"fixture no longer writes a line matching {pattern!r}"
    corrupted = tmp_path / "corrupted.ged"
    corrupted.write_text(corrupted_text, encoding="utf-8")
    before = corrupted.read_bytes()

    report = validate_gedcom(corrupted)

    assert report["ok"] is False
    codes = {error["code"] for error in report["errors"]}
    assert expected_code in codes, report["errors"]
    # The message names the offending pointer, not just the record.
    new_xref = replacement.split()[-1]
    assert any(new_xref in error["message"] for error in report["errors"]), report["errors"]
    # Read-only contract: the file is exactly what was on disk before.
    assert corrupted.read_bytes() == before
    # The untouched original still validates clean.
    assert validate_gedcom(full)["ok"] is True
