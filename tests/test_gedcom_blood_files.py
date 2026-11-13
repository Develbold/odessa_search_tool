"""File-level regression for the four blood-relatives GEDCOM exports.

The resolvers in ``tests/test_gedcom_blood_exports.py`` pin *who* each scope
contains; ``write_gedcom(only_person_ids=...)`` decides how the file is
shaped. These tests write the four opt-in files the CLI produces and re-read
them, so a resolver/file-filter disagreement cannot pass:

* ``_blood_relatives.ged`` -- the blood-relatives set, no spouse parents;
* ``_kinship.ged`` -- the family closure of the blood-relatives set (the
  closure adds the spouse's parents and their other child, because Anna's
  birth family must stay whole);
* ``_blood_spouse_parents.ged`` -- the blood-relatives set plus the parents
  of an affinal spouse, still without the unrelated families;
* ``_blood_spouse_parents_closure.ged`` -- the family closure of that wider
  seed, which is the only file that reaches the spouse's grandparents.

Fixtures: the origin's birth family, the origin's marriage, the spouse's
birth family (with a sibling), the spouse's father's birth family, and two
families that must never appear in any file (one elsewhere in the origin
component, one fully disconnected). Every ``_KINSHIP``/``_AFFINAL``/
``_CONNECTION`` tag is asserted on every INDI, including the closure-only
people, one of whom must be ``_KINSHIP unrelated`` with a real (non
``disconnected``) connection category.

Records are matched by the unique ``_SID`` (the within-file ``P<n>`` handle)
and by GEDCOM xref, never by display name, so the assertions stay count/set
based. All names are SYNTHETIC_POOL names (INV-05); every graph is in memory
and nothing touches the network or the on-disk cache.
"""

from __future__ import annotations

from pathlib import Path

from odessa_tool.gedcom_export import (
    gedcom_blood_relatives_ids,
    gedcom_blood_spouse_parents_closure_ids,
    gedcom_blood_spouse_parents_ids,
    gedcom_kinship_closure_ids,
    write_gedcom,
)
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

_ROOT_GIVEN = "Karl"
_ROOT_SURNAME = "Mustermann"
_BLOOD_NAME = "Mustermann_Karl_blood_relatives.ged"
_KINSHIP_NAME = "Mustermann_Karl_kinship.ged"
_BLOOD_SPOUSE_PARENTS_NAME = "Mustermann_Karl_blood_spouse_parents.ged"
_BLOOD_SPOUSE_PARENTS_CLOSURE_NAME = (
    "Mustermann_Karl_blood_spouse_parents_closure.ged"
)

_KINSHIP_TAGS = ("_KINSHIP", "_AFFINAL", "_CONNECTION")


def _rel(rel_type: str, person_a, person_b, confidence: float = 0.9) -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=person_a.id,
        person_b=person_b.id,
        confidence=confidence,
        evidence=Evidence(
            document_url="https://example.invalid/blood_files_sheet.txt",
            search_name="test",
            category="",
            snippet_text="synthetic fixture edge",
            pattern_name="test",
        ),
    )


def _p(graph: PersonGraph, given: str, surname: str):
    return graph.get_or_create_person(given, surname, VARIANTS, 0)


def _pc(graph: PersonGraph, parent, child) -> None:
    graph.add_relationship(_rel("parent-child", parent, child))


def _spouse(graph: PersonGraph, a, b) -> None:
    graph.add_relationship(_rel("spouse", a, b))


def _build_graph() -> tuple[PersonGraph, dict[str, object]]:
    """One origin component plus the excluded households.

    * Sterbweiderich + Christine --blood parents--> Karl (root);
    * Karl + Anna --marriage-- (Anna is affinal);
    * Wilhelm + Elisabeth --marriage--> Anna, Otto (Anna's birth family:
      Wilhelm and Elisabeth are the spouse parents, Otto is the sibling
      who enters only through a family closure);
    * Heinrich + Wilhelmine --marriage--> Wilhelm (the spouse-parent family
      that touches no blood relative: only the wider closure reaches it);
    * Gustav + Rosine --marriage--> Konrad (unrelated, same component);
    * Emil + Adele --marriage--> Lydia (fully disconnected).
    """
    graph = PersonGraph()
    karl = _p(graph, _ROOT_GIVEN, _ROOT_SURNAME)
    Sterbweiderich = _p(graph, "Sterbweiderich", "Mustermann")
    christine = _p(graph, "Christine", "Mueller")
    anna = _p(graph, "Anna", "Weber")
    wilhelm = _p(graph, "Wilhelm", "Weber")
    elisabeth = _p(graph, "Elisabeth", "Kessler")
    otto = _p(graph, "Otto", "Weber")
    heinrich = _p(graph, "Heinrich", "Weber")
    wilhelmine = _p(graph, "Wilhelmine", "Sterbdamm")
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

    # Anna's birth family: her parents and her brother Otto. Both parents
    # are in Anna's family, so the family closure of the blood-relatives
    # set keeps it whole; the strict blood-spouse-parents seed adds only
    # the parents and leaves Otto (and the whole FAM record) out.
    _spouse(graph, wilhelm, elisabeth)
    _pc(graph, wilhelm, anna)
    _pc(graph, elisabeth, anna)
    _pc(graph, wilhelm, otto)
    _pc(graph, elisabeth, otto)

    # The spouse-parent family that touches no blood relative: Wilhelm's
    # own parents. Only the wider closure reaches them.
    _spouse(graph, heinrich, wilhelmine)
    _pc(graph, heinrich, wilhelm)
    _pc(graph, wilhelmine, wilhelm)

    # An unrelated family with no kin member (same origin component).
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
        "spouse_father": wilhelm,
        "spouse_mother": elisabeth,
        "spouse_sibling": otto,
        "spouse_grandfather": heinrich,
        "spouse_grandmother": wilhelmine,
        "unrelated": (gustav, rosine, konrad),
        "disconnected": (emil, adele, lydia),
    }


def _ids(*people) -> set[str]:
    return {person.id for person in people}


def _write_all(
    graph: PersonGraph,
    out_dir: Path,
    root,
    min_confidence: float = 0.5,
) -> dict[str, Path]:
    """Write the four opt-in files exactly the way ``cli.py`` does."""
    out_dir.mkdir(parents=True, exist_ok=True)
    scopes = {
        "blood": (gedcom_blood_relatives_ids(graph, root.id), _BLOOD_NAME),
        "kinship": (
            gedcom_kinship_closure_ids(graph, root.id, min_confidence),
            _KINSHIP_NAME,
        ),
        "blood_spouse_parents": (
            gedcom_blood_spouse_parents_ids(graph, root.id, min_confidence),
            _BLOOD_SPOUSE_PARENTS_NAME,
        ),
        "blood_spouse_parents_closure": (
            gedcom_blood_spouse_parents_closure_ids(graph, root.id, min_confidence),
            _BLOOD_SPOUSE_PARENTS_CLOSURE_NAME,
        ),
    }
    paths: dict[str, Path] = {}
    for key, (person_ids, name) in scopes.items():
        path = out_dir / name
        write_gedcom(
            graph, path, min_confidence,
            only_person_ids=person_ids, root_id=root.id,
        )
        paths[key] = path
    return paths


# ---------------------------------------------------------------------------
# GEDCOM re-reading helpers
# ---------------------------------------------------------------------------


def _indi_blocks(text: str) -> list[dict[str, object]]:
    """Every INDI record as ``{xref, tags: {tag: [values]}}``."""
    blocks: list[dict[str, object]] = []
    current: dict[str, object] | None = None
    for line in text.splitlines():
        if line.startswith("0 @") and line.endswith(" INDI"):
            current = {"xref": line.split()[1], "tags": {}}
            blocks.append(current)
        elif line.startswith("0 "):
            current = None
        elif current is not None:
            parts = line.split(maxsplit=2)
            if len(parts) >= 2 and parts[0] == "1":
                tags = current["tags"]
                assert isinstance(tags, dict)
                tags.setdefault(parts[1], []).append(
                    parts[2] if len(parts) > 2 else ""
                )
    return blocks


def _indi_sids(text: str) -> set[str]:
    return {
        block["tags"]["_SID"][0]  # type: ignore[index]
        for block in _indi_blocks(text)
    }


def _indi_xrefs(text: str) -> set[str]:
    return {
        line.split()[1]
        for line in text.splitlines()
        if line.startswith("0 @") and line.endswith(" INDI")
    }


def _fam_records(text: str) -> list[tuple[str, set[str]]]:
    families: list[tuple[str, set[str]]] = []
    current: set[str] | None = None
    for line in text.splitlines():
        if line.startswith("0 @") and line.endswith(" FAM"):
            current = set()
            families.append((line.split()[1], current))
        elif line.startswith("0 "):
            current = None
        elif current is not None:
            parts = line.split()
            if len(parts) >= 3 and parts[1] in ("HUSB", "WIFE", "CHIL"):
                current.add(parts[2])
    return families


def _sid_to_tags(text: str) -> dict[str, dict[str, list[str]]]:
    return {
        block["tags"]["_SID"][0]: block["tags"]  # type: ignore[index]
        for block in _indi_blocks(text)
    }


# ---------------------------------------------------------------------------
# The four files' membership
# ---------------------------------------------------------------------------


def test_blood_relatives_file_has_the_narrow_set_and_no_spouse_parents(
    tmp_path,
) -> None:
    graph, people = _build_graph()
    root_id = people["root"].id
    paths = _write_all(graph, tmp_path, people["root"])

    text = paths["blood"].read_text(encoding="utf-8")
    expected = _ids(
        people["root"], people["father"], people["mother"], people["spouse"],
    )
    assert len(expected) == 4
    assert _indi_sids(text) == expected
    assert len(_indi_sids(text)) == 4

    # Neither the spouse's parents nor her brother leaked in: the narrower
    # file is the 407-equivalent strict set, not a closure.
    for person in (
        people["spouse_father"],
        people["spouse_mother"],
        people["spouse_sibling"],
        people["spouse_grandfather"],
        people["spouse_grandmother"],
    ):
        assert person.id not in _indi_sids(text)

    # The whole blood line is present as FAM records, and no family links a
    # person outside the file.
    families = _fam_records(text)
    assert len(families) == 2
    indi_xrefs = _indi_xrefs(text)
    for fam_xref, members in families:
        assert not (members - indi_xrefs), f"{fam_xref} has a dangling member"


def test_kinship_file_is_the_family_closure_of_the_blood_relatives(
    tmp_path,
) -> None:
    graph, people = _build_graph()
    root_id = people["root"].id
    paths = _write_all(graph, tmp_path, people["root"])

    relatives = gedcom_blood_relatives_ids(graph, root_id)
    expected = gedcom_kinship_closure_ids(graph, root_id, 0.5)
    text = paths["kinship"].read_text(encoding="utf-8")

    assert _indi_sids(text) == expected
    assert expected > relatives
    # The closure adds Anna's whole birth family: both parents and her
    # brother Otto, whose only reason to appear is keeping the FAM record
    # (and therefore Anna's FAMC link) whole.
    assert expected == relatives | _ids(
        people["spouse_father"],
        people["spouse_mother"],
        people["spouse_sibling"],
    )
    # The spouse-parent family (Wilhelm's parents) is one step too far for
    # the blood-relatives closure.
    assert people["spouse_grandfather"].id not in expected
    assert people["spouse_grandmother"].id not in expected

    assert len(_fam_records(text)) == 3
    indi_xrefs = _indi_xrefs(text)
    for fam_xref, members in _fam_records(text):
        assert not (members - indi_xrefs), f"{fam_xref} has a dangling member"


def test_blood_spouse_parents_file_adds_the_parents_but_no_unrelated_family(
    tmp_path,
) -> None:
    graph, people = _build_graph()
    root_id = people["root"].id
    paths = _write_all(graph, tmp_path, people["root"])

    relatives = gedcom_blood_relatives_ids(graph, root_id)
    expected = gedcom_blood_spouse_parents_ids(graph, root_id, 0.5)
    text = paths["blood_spouse_parents"].read_text(encoding="utf-8")

    assert _indi_sids(text) == expected
    assert expected == relatives | _ids(
        people["spouse_father"], people["spouse_mother"],
    )
    assert len(expected) == 6
    # The strict seed adds parents only: Anna's brother and the spouse's
    # grandparents stay out, and no unrelated/disconnected person appears.
    assert people["spouse_sibling"].id not in expected
    assert people["spouse_grandfather"].id not in expected
    assert _ids(*people["unrelated"], *people["disconnected"]).isdisjoint(expected)

    # With Otto missing the sibling family cannot be whole, so it is
    # dropped rather than exported with a dangling CHIL link.
    indi_xrefs = _indi_xrefs(text)
    assert len(_fam_records(text)) == 2
    for fam_xref, members in _fam_records(text):
        assert not (members - indi_xrefs), f"{fam_xref} has a dangling member"


def test_blood_spouse_parents_closure_file_is_the_family_closure_of_the_wider_set(
    tmp_path,
) -> None:
    graph, people = _build_graph()
    root_id = people["root"].id
    paths = _write_all(graph, tmp_path, people["root"])

    spouse_parents = gedcom_blood_spouse_parents_ids(graph, root_id, 0.5)
    expected = gedcom_blood_spouse_parents_closure_ids(graph, root_id, 0.5)
    text = paths["blood_spouse_parents_closure"].read_text(encoding="utf-8")

    assert _indi_sids(text) == expected
    assert expected == spouse_parents | _ids(
        people["spouse_sibling"],
        people["spouse_grandfather"],
        people["spouse_grandmother"],
    )
    assert len(expected) == 9
    # The wider closure is the only file that reaches the spouse-parent
    # family that touches no blood relative.
    assert people["spouse_grandfather"].id in _indi_sids(text)
    assert people["spouse_grandmother"].id in _indi_sids(text)
    # Neither excluded household ever enters, even as a whole-family sweep.
    assert _ids(*people["unrelated"], *people["disconnected"]).isdisjoint(expected)

    assert len(_fam_records(text)) == 4
    indi_xrefs = _indi_xrefs(text)
    for fam_xref, members in _fam_records(text):
        assert not (members - indi_xrefs), f"{fam_xref} has a dangling member"


# ---------------------------------------------------------------------------
# S02 kinship tags on every INDI
# ---------------------------------------------------------------------------


def test_every_indi_in_every_blood_file_carries_the_s02_tags(tmp_path) -> None:
    graph, people = _build_graph()
    paths = _write_all(graph, tmp_path, people["root"])

    for key, path in paths.items():
        text = path.read_text(encoding="utf-8")
        blocks = _indi_blocks(text)
        assert blocks, f"{key} must contain INDI records"
        for block in blocks:
            tags = block["tags"]
            assert isinstance(tags, dict)
            for tag in _KINSHIP_TAGS:
                assert tags.get(tag), (
                    f"{key}: INDI {block['xref']} is missing the {tag} tag"
                )


def test_closure_only_people_are_unrelated_with_a_connection_category(
    tmp_path,
) -> None:
    graph, people = _build_graph()
    paths = _write_all(graph, tmp_path, people["root"])

    # Otto is in the blood-relatives closure only: not blood, not affinal.
    kinship_tags = _sid_to_tags(paths["kinship"].read_text(encoding="utf-8"))
    sibling_tags = kinship_tags[people["spouse_sibling"].id]
    assert sibling_tags["_KINSHIP"] == ["unrelated"]
    assert sibling_tags["_CONNECTION"] != ["disconnected"]
    assert sibling_tags["_CONNECTION"], (
        "a closure-only person must name a connection category"
    )

    # The spouse's grandparents are closure-only in the wider file and are
    # likewise classified as unrelated-with-a-category, not disconnected.
    wider_tags = _sid_to_tags(
        paths["blood_spouse_parents_closure"].read_text(encoding="utf-8")
    )
    for person in (people["spouse_grandfather"], people["spouse_grandmother"]):
        tags = wider_tags[person.id]
        assert tags["_KINSHIP"] == ["unrelated"]
        assert tags["_CONNECTION"] != ["disconnected"]
        assert tags["_CONNECTION"]

    # A person who is blood keeps the blood tags; the affinal spouse keeps
    # the affinal tags. Pin both ends so the closure-only case above cannot
    # be satisfied by tagging everyone "unrelated".
    blood_tags = _sid_to_tags(paths["blood"].read_text(encoding="utf-8"))
    assert blood_tags[people["father"].id]["_KINSHIP"] == ["blood"]
    assert blood_tags[people["father"].id]["_CONNECTION"] == ["blood"]
    assert blood_tags[people["spouse"].id]["_KINSHIP"] == ["affinal"]
    assert blood_tags[people["spouse"].id]["_CONNECTION"] == ["affinal"]
