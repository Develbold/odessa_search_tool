"""End-to-end file-level regression for the kinship family-closure GEDCOM.

``kinship_family_closure_ids`` decides *who* the optional kinship export
contains; ``write_gedcom(only_person_ids=...)`` decides how the file is
shaped. These tests run both halves together against a synthetic in-memory
graph and re-read the three written files (full ``.ged``, ``_linked.ged``,
``_kinship.ged``) instead of trusting either half in isolation:

* the kinship INDI set is exactly the computed closure;
* a non-kin person enters only through a family that already holds a kin
  member (the blood child's spouse, that spouse's parent), while a family
  with no kin member and a family disconnected from the origin component
  stay out -- including a non-kin *second* household of a closure person,
  which is what makes the resolver's single pass observable in the file;
* every FAM record in the kinship file is whole: the subset filter must
  never leave a dangling HUSB/WIFE/CHIL link;
* the full file carries every person and the linked file exactly the origin
  component, so the three scopes are genuinely different files;
* asking for the kinship file leaves the default full/linked bytes
  untouched.

Records are matched by GEDCOM xref and by the additive ``_STID`` line
(written for every INDI), never by display name, so the assertions stay
count/family based. All names are SYNTHETIC_POOL names (INV-05); every
graph is in memory and nothing touches the network or the on-disk cache.
"""

from __future__ import annotations

from pathlib import Path

from odessa_tool.gedcom_export import kinship_family_closure_ids, write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.kinship import kinship_dot_member_ids, kinship_of
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

_FULL_NAME = "Mustermann_Karl.ged"
_LINKED_NAME = "Mustermann_Karl_linked.ged"
_KINSHIP_NAME = "Mustermann_Karl_kinship.ged"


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


def _pc(graph: PersonGraph, parent, child) -> None:
    graph.add_relationship(_rel("parent-child", parent, child))


def _spouse(graph: PersonGraph, a, b) -> None:
    graph.add_relationship(_rel("spouse", a, b))


def _build_graph() -> tuple[PersonGraph, dict[str, object]]:
    """One origin component plus two families that must never be exported
    as kinship.

    Origin component (the crawl subject's tree):

    * Sterbweiderich + Christine --blood parents--> Karl (root);
    * Karl + Anna --marriage-- (Anna is affinal: a blood person's spouse);
    * Wilhelm --non-kin parent--> Anna (enters the closure only because he
      shares Anna's birth family);
    * Wilhelm + Barbara --marriage--> Otto (Wilhelm's second household; no
      kin member of its own, so it stays out of the kinship scope even
      though every one of those people is in the origin component).

    Then an unrelated family that is also its own component, and a third,
    fully disconnected family. Nothing in either may appear in the kinship
    file.
    """
    graph = PersonGraph()
    karl = _p(graph, "Karl", "Mustermann")
    Sterbweiderich = _p(graph, "Sterbweiderich", "Mustermann")
    christine = _p(graph, "Christine", "Mueller")
    anna = _p(graph, "Anna", "Weber")
    wilhelm = _p(graph, "Wilhelm", "Weber")
    barbara = _p(graph, "Barbara", "Braun")
    otto = _p(graph, "Otto", "Weber")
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

    # Anna's childhood family: only Wilhelm is a recorded parent of Anna.
    _pc(graph, wilhelm, anna)

    # Wilhelm's *other* household -- the single-pass boundary.
    _spouse(graph, wilhelm, barbara)
    _pc(graph, wilhelm, otto)
    _pc(graph, barbara, otto)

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
        "unrelated": (gustav, rosine, konrad),
        "disconnected": (emil, adele, lydia),
    }


def _stid(graph: PersonGraph, person) -> str:
    return graph.person_stable_id(person)


def _stids(graph: PersonGraph, people) -> set[str]:
    return {_stid(graph, person) for person in people}


def _write_all(
    graph: PersonGraph,
    out_dir: Path,
    root,
    *,
    with_kinship: bool,
) -> tuple[Path, Path, Path | None]:
    """Write the full and linked GEDCOMs the way ``cli.py`` does, plus the
    kinship file when requested (same ``only_person_ids`` scope)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    full_path = out_dir / _FULL_NAME
    linked_path = out_dir / _LINKED_NAME
    write_gedcom(graph, full_path, 0.5)
    linked_ids = graph.connected_people(root.id)
    write_gedcom(graph, linked_path, 0.5, only_person_ids=linked_ids)
    kinship_path = None
    if with_kinship:
        closure = kinship_family_closure_ids(graph, root.id, 0.5)
        kinship_path = out_dir / _KINSHIP_NAME
        write_gedcom(graph, kinship_path, 0.5, only_person_ids=closure)
    return full_path, linked_path, kinship_path


def _indi_xrefs(text: str) -> set[str]:
    return {
        line.split()[1]
        for line in text.splitlines()
        if line.startswith("0 @") and line.endswith(" INDI")
    }


def _indi_stids(text: str) -> set[str]:
    """The ``_STID`` of every INDI record -- a name-independent identity."""
    stids: set[str] = set()
    in_indi = False
    for line in text.splitlines():
        if line.startswith("0 @") and line.endswith(" INDI"):
            in_indi = True
        elif line.startswith("0 "):
            in_indi = False
        elif in_indi and line.startswith("1 _STID "):
            stids.add(line[len("1 _STID "):])
    return stids


def _fam_records(text: str) -> list[tuple[str, set[str]]]:
    """Every FAM record with the xrefs of its HUSB/WIFE/CHIL members."""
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


def test_kinship_file_indi_set_is_exactly_the_closure(tmp_path) -> None:
    graph, people = _build_graph()
    closure = kinship_family_closure_ids(graph, people["root"].id, 0.5)

    _, _, kinship_path = _write_all(
        graph, tmp_path, people["root"], with_kinship=True,
    )
    assert kinship_path is not None

    assert _indi_stids(kinship_path.read_text(encoding="utf-8")) == _stids(
        graph, [graph.get_person(pid) for pid in closure]
    )
    # Five kin-closure people across the three whole families their kin
    # touch: the root's birth family, the root's marriage, and the spouse's
    # birth family.
    assert len(_indi_xrefs(kinship_path.read_text(encoding="utf-8"))) == 5
    assert len(_fam_records(kinship_path.read_text(encoding="utf-8"))) == 3


def test_kinship_file_carries_non_kin_family_members_but_not_unrelated_families(
    tmp_path,
) -> None:
    graph, people = _build_graph()
    kin = kinship_dot_member_ids(kinship_of(graph, people["root"].id), people["root"].id)
    closure = kinship_family_closure_ids(graph, people["root"].id, 0.5)

    # The spouse and her parent are NOT kin by the census ...
    assert people["spouse"].id in kin  # affinal step from the blood root
    assert people["spouse_parent"].id not in kin
    assert people["step_parent"].id not in kin
    assert people["step_child"].id not in kin
    # ... but the spouse's parent joins through Anna's family, while the
    # second household joins nothing.
    assert people["spouse_parent"].id in closure
    assert people["step_parent"].id not in closure
    assert people["step_child"].id not in closure

    _, _, kinship_path = _write_all(
        graph, tmp_path, people["root"], with_kinship=True,
    )
    assert kinship_path is not None
    kins = _indi_stids(kinship_path.read_text(encoding="utf-8"))

    assert _stid(graph, people["spouse"]) in kins
    assert _stid(graph, people["spouse_parent"]) in kins
    # The unrelated family and the disconnected family never enter.
    assert _stids(graph, people["unrelated"]).isdisjoint(kins)
    assert _stids(graph, people["disconnected"]).isdisjoint(kins)
    # Nor does the closure person's other (all non-kin) household.
    assert _stid(graph, people["step_parent"]) not in kins
    assert _stid(graph, people["step_child"]) not in kins


def test_full_and_linked_files_keep_their_own_scope(tmp_path) -> None:
    graph, people = _build_graph()
    all_people = list(graph.people())
    origin_component = graph.connected_people(people["root"].id)

    full_path, linked_path, _ = _write_all(
        graph, tmp_path, people["root"], with_kinship=False,
    )

    full_text = full_path.read_text(encoding="utf-8")
    linked_text = linked_path.read_text(encoding="utf-8")

    # The full file is everything: 13 people, 6 derived families.
    assert _indi_stids(full_text) == _stids(graph, all_people)
    assert len(_indi_xrefs(full_text)) == 13
    assert len(_fam_records(full_text)) == 6

    # The linked file is the origin component: the two non-kin households
    # of Wilhelm are in it, the unrelated and disconnected families are not.
    assert _indi_stids(linked_text) == _stids(
        graph, [graph.get_person(pid) for pid in origin_component]
    )
    assert len(_indi_xrefs(linked_text)) == 7
    assert len(_fam_records(linked_text)) == 4
    assert _stid(graph, people["step_parent"]) in _indi_stids(linked_text)
    assert _stids(graph, people["unrelated"]).isdisjoint(_indi_stids(linked_text))
    assert _stids(graph, people["disconnected"]).isdisjoint(_indi_stids(linked_text))


def test_every_family_in_the_kinship_file_is_whole(tmp_path) -> None:
    graph, people = _build_graph()
    _, _, kinship_path = _write_all(
        graph, tmp_path, people["root"], with_kinship=True,
    )
    assert kinship_path is not None
    text = kinship_path.read_text(encoding="utf-8")

    indi_xrefs = _indi_xrefs(text)
    families = _fam_records(text)
    assert families, "the kinship file must contain the kin families"
    for fam_xref, members in families:
        missing = members - indi_xrefs
        assert not missing, (
            f"{fam_xref} links to INDI xrefs absent from the kinship file: "
            f"{sorted(missing)}"
        )


def test_kinship_file_leaves_the_default_full_and_linked_bytes_untouched(
    tmp_path,
) -> None:
    """Opting in to the third GEDCOM must not perturb the other two."""
    graph, people = _build_graph()
    default_dir = tmp_path / "default"
    kinship_dir = tmp_path / "kinship"

    default_full, default_linked, default_kinship = _write_all(
        graph, default_dir, people["root"], with_kinship=False,
    )
    kinship_full, kinship_linked, kinship_path = _write_all(
        graph, kinship_dir, people["root"], with_kinship=True,
    )

    # No kinship file is written when the scope is not requested ...
    assert default_kinship is None
    assert not (default_dir / _KINSHIP_NAME).exists()
    # ... and requesting it does not touch the default outputs.
    assert kinship_path is not None and kinship_path.is_file()
    for default_path, kinship_requested_path in (
        (default_full, kinship_full),
        (default_linked, kinship_linked),
    ):
        assert default_path.read_bytes() == kinship_requested_path.read_bytes(), (
            f"{default_path.name} changed when the kinship file was also written"
        )
