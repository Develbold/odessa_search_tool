"""M073/S03: the post-crawl repair passes are cost-only, pinned by bytes.

The refactor moved ``spouses_of`` / ``children_of`` / ``parents_of`` and
``_edge_count`` off full relationship scans onto one shared adjacency index.
A performance change to the REPAIR passes is only acceptable if not one repair
decision moved: same merges, same splits, same withheld edges, same notes, same
GEDCOM.

Two pins, because either alone is too weak:
Two pins over two fixtures, because either pin or either fixture alone is
too weak:
Two pins, because either alone is too weak:

1. **Differential**: run the whole post-crawl tail twice over two identically
   built graphs -- once with the indexed helpers, once with the pre-M073
   full-scan implementations monkeypatched back onto the class -- and compare
   GEDCOM bytes, CSV bytes and a canonical in-memory dump. Identical bytes
   there is the proof the refactor changed cost and nothing else, independent
   of what the "correct" answer happens to be.
2. **Absolute**: pin a digest of the export bytes. A future change that
   alters a repair decision while keeping the two implementations consistent
   with each other still trips this, so the pass cannot drift silently.

The two fixtures are complementary. ``_build_graph`` ("repair-tail", also
imported by ``tests/test_graph_adjacency_index.py``) exercises the splits, the
withheld impossible edge and the duplicate-merge REFUSALS. ``_build_merge_graph``
("duplicate-merge") exercises the one thing that fixture cannot: a duplicate
that is actually COLLAPSED, with the keeper chosen by the ``_edge_count``
row-count tie-break. Without it the dominant sub-pass was only ever pinned
through its refusals.

Two guards keep the pins honest: the differential asserts every patched scan
helper its fixture claims to cover was genuinely called (a helper nobody calls
pins nothing), and a decisiveness test proves a distinct-relative edge count
flips the merge survivor -- i.e. the byte pin can actually see a broken index.

Everything here is offline and synthetic (``tests/fixtures`` discipline): no
network, no cache, no real personal data -- names come from the generated
synthetic pool, and every URL is ``example.invalid``.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import pytest

from odessa_tool.csv_export import export_csv
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_post_crawl_output_stability")

_SHEET = "https://example.invalid/synthetic-sheet.txt"
_REGISTER = "https://example.invalid/synthetic-register.txt"
_DUPLICATE = "https://example.invalid/synthetic-duplicate.txt"


# --- the pre-M073 helper implementations, used as the differential oracle --

def _scan_spouses_of(graph: PersonGraph, person_id: str) -> list[str]:
#: How often each patched scan helper ran during a differential leg. A helper
#: the fixture never calls pins nothing, and the differential would then look
#: green while covering less than its docstring claims -- so each fixture
#: declares the helpers it must reach (``_FIXTURES[...]["requires"]``) and the
#: test asserts those counters moved.
_SCAN_CALLS: dict[str, int] = {
    "spouses_of": 0, "children_of": 0, "parents_of": 0, "_edge_count": 0,
}


def _scan_spouses_of(graph: PersonGraph, person_id: str) -> list[str]:
    _SCAN_CALLS["spouses_of"] += 1
def _scan_spouses_of(graph: PersonGraph, person_id: str) -> list[str]:
    spouse_ids: set[str] = set()
    for rel in graph.relationships():
        if rel.type != "spouse":
            continue
        if rel.person_a == person_id:
            spouse_ids.add(rel.person_b)
        elif rel.person_b == person_id:
            spouse_ids.add(rel.person_a)
    return sorted(spouse_ids, key=lambda pid: int(pid[1:]))


def _scan_children_of(graph: PersonGraph, person_id: str) -> list[str]:
    _SCAN_CALLS["children_of"] += 1
    child_ids: set[str] = set()
    for rel in graph.relationships():
        if rel.type == "parent-child" and rel.person_a == person_id:
            child_ids.add(rel.person_b)
    return sorted(child_ids, key=lambda pid: int(pid[1:]))


def _scan_parents_of(graph: PersonGraph, person_id: str) -> list[str]:
    _SCAN_CALLS["parents_of"] += 1
    return sorted(graph._recorded_parents(person_id), key=lambda pid: int(pid[1:]))


def _scan_edge_count(graph: PersonGraph, person_id: str) -> int:
    _SCAN_CALLS["_edge_count"] += 1
    return sum(
        1 for rel in graph.relationships()
        if rel.person_a == person_id or rel.person_b == person_id
    )


def _distinct_neighbour_edge_count(graph: PersonGraph, person_id: str) -> int:
    """A deliberately WRONG ``_edge_count``: distinct relatives, not rows.

    Used only by the decisiveness test. The shipped index counts relationship
    ROWS because the duplicate-merge keeper tie-break compares evidence
    volume; this variant collapses parallel evidence rows and therefore
    picks the other keeper for the fixture's mergeable pair.
    """
    ids = (
        set(graph.spouses_of(person_id))
        | set(graph.children_of(person_id))
        | set(graph.parents_of(person_id))
    )
    return len(ids)


def _install_scan_helpers(monkeypatch) -> None:
    """Put the pre-M073 helpers back on the class.

    Patching the CLASS (not one instance) is what makes this a real
    differential: every sub-pass, every nested call and every export helper
    sees the scanning implementation, exactly as before the refactor.
    """
    for name in _SCAN_CALLS:
        _SCAN_CALLS[name] = 0
    monkeypatch.setattr(PersonGraph, "spouses_of", _scan_spouses_of)
    monkeypatch.setattr(PersonGraph, "children_of", _scan_children_of)
    monkeypatch.setattr(PersonGraph, "parents_of", _scan_parents_of)
    monkeypatch.setattr(PersonGraph, "_edge_count", _scan_edge_count)


# --- the fixture graph ----------------------------------------------------
# --- the fixture graphs ---------------------------------------------------
# --- the fixture graph ----------------------------------------------------

def _evidence(url: str) -> Evidence:
    return Evidence(
        document_url=url,
        search_name="",
        category="",
        snippet_text="synthetic evidence",
        pattern_name="synthetic_post_crawl",
    )


def _connect(graph: PersonGraph, kind: str, first, second, url: str) -> None:
    if kind in ("spouse", "sibling"):
        a, b = sorted((first.id, second.id), key=lambda pid: int(pid[1:]))
    else:
        a, b = first.id, second.id
    graph.add_relationship(
        Relationship(
            type=kind, person_a=a, person_b=b, confidence=0.9,
            evidence=_evidence(url),
        )
    )


def _build_graph() -> PersonGraph:
    """A graph that gives every repair sub-pass real work to do.

    Shapes, all synthetic:
    - a father with two unions (the concurrent-union father split),
    - one child stated by two documents (parallel evidence rows),
    - a same-named duplicate of one child carrying its own parent edge
      (the duplicate merge and the withheld-restatement note),
    - a child whose stated birth predates the father's second union
      (the impossible-parent-child withhold).
    """
    graph = PersonGraph()
    father = graph.get_or_create_person("Given0001", "Synthetic01", _VARIANTS, 0)
    first_wife = graph.get_or_create_person("Spouse0001", "Synthetic02", _VARIANTS, 0)
    second_wife = graph.get_or_create_person("Spouse0002", "Synthetic03", _VARIANTS, 0)
    graph.merge_person_attrs(father.id, birth_year="1820", death_year="1890")
    graph.merge_person_attrs(first_wife.id, birth_year="1825")
    graph.merge_person_attrs(second_wife.id, birth_year="1855")

    _connect(graph, "spouse", father, first_wife, _SHEET)
    graph.record_marriage(father.id, first_wife.id, "1850", None)
    _connect(graph, "spouse", father, second_wife, _REGISTER)
    graph.record_marriage(father.id, second_wife.id, "1875", None)

    union_one = []
    for index in range(3):
        child = graph.get_or_create_person(
            f"Child000{index}", "Synthetic01", _VARIANTS, 1,
        )
        graph.merge_person_attrs(child.id, birth_year=str(1852 + index * 3))
        _connect(graph, "parent-child", father, child, _SHEET)
        _connect(graph, "parent-child", first_wife, child, _SHEET)
        union_one.append(child)

    # The same child stated again by a second document: a parallel ROW, which
    # the index keeps and the public helpers collapse.
    _connect(graph, "parent-child", father, union_one[0], _REGISTER)

    # The second union's children -- one of them stated by two documents.
    for index in range(3):
        child = graph.get_or_create_person(
            f"Child100{index}", "Synthetic01", _VARIANTS, 1,
        )
        graph.merge_person_attrs(child.id, birth_year=str(1878 + index * 2))
        _connect(graph, "parent-child", father, child, _REGISTER)
        _connect(graph, "parent-child", second_wife, child, _REGISTER)
        if index == 0:
            _connect(graph, "parent-child", father, child, _SHEET)

    # A same-named duplicate of the first union's youngest child, with its own
    # parent edge -- a merge candidate (its birth data conflicts, so the
    # conservative predicate may refuse; either way the decision is pinned).
    duplicate = graph.get_or_create_person(
        "Child0002", "Synthetic01", _VARIANTS, 2, identity_suffix="1881",
    )
    graph.merge_person_attrs(duplicate.id, birth_year="1881")
    _connect(graph, "parent-child", father, duplicate, _DUPLICATE)

    # An impossible child: born before the second union could exist, attached
    # to the second wife. The withhold pass has to reject the edge (INV-03).
    impossible = graph.get_or_create_person("Child2000", "Synthetic01", _VARIANTS, 2)
    graph.merge_person_attrs(impossible.id, birth_year="1830")
    _connect(graph, "parent-child", second_wife, impossible, _REGISTER)

    # A person with no edges at all: the repair tail must leave them alone and
    # every per-person helper must answer empty for them (the absent case).
    graph.get_or_create_person("Loner0001", "Synthetic99", _VARIANTS, 3)
    return graph


def _build_merge_graph() -> PersonGraph:
    """A graph the duplicate merge must actually COLLAPSE, not just refuse.

    Every shape in ``_build_graph`` makes the merge predicate say no, so a
    cost-only regression in its collapse path (the dominant post-crawl
    sub-pass) would slip through those pins. Here two same-named identities
    state no vital facts -- equal fact score -- hold the same parent pair and
    share one child, so the predicate allows the merge and the keeper falls to
    the ``_edge_count`` tie-break: the node created SECOND carries two parallel
    evidence rows to the shared child (4 incident rows vs 3). Rows pick that
    node; a distinct-relative count would tie and fall through to the id
    tie-break, keeping the FIRST node instead. The survivor's id lands in the
    GEDCOM and the CSV, so both the differential and the digest see a flipped
    decision.
    """
    graph = PersonGraph()
    father = graph.get_or_create_person("Given0002", "Synthetic05", _VARIANTS, 0)
    mother = graph.get_or_create_person("Spouse0004", "Synthetic06", _VARIANTS, 0)
    graph.merge_person_attrs(father.id, birth_year="1830")
    graph.merge_person_attrs(mother.id, birth_year="1835")
    _connect(graph, "spouse", father, mother, _SHEET)
    graph.record_marriage(father.id, mother.id, "1855", None)

    # Distinct non-year identity suffixes keep the two nodes apart at creation
    # (the suffix is an index disambiguator only, never exported).
    first_twin = graph.get_or_create_person(
        "Child3000", "Synthetic05", _VARIANTS, 1, identity_suffix="Alpha",
    )
    second_twin = graph.get_or_create_person(
        "Child3000", "Synthetic05", _VARIANTS, 1, identity_suffix="Beta",
    )
    shared_child = graph.get_or_create_person("Child4000", "Synthetic05", _VARIANTS, 2)
    for twin in (first_twin, second_twin):
        _connect(graph, "parent-child", father, twin, _SHEET)
        _connect(graph, "parent-child", mother, twin, _SHEET)
    _connect(graph, "parent-child", first_twin, shared_child, _SHEET)
    # Two documents state the second twin's link to the shared child: parallel
    # evidence ROWS on one identity, which is what makes the keeper tie-break
    # row-count sensitive rather than a no-op.
    _connect(graph, "parent-child", second_twin, shared_child, _REGISTER)
    _connect(graph, "parent-child", second_twin, shared_child, _DUPLICATE)
    return graph


def _twin_ids(graph: PersonGraph) -> list[str]:
    """The mergeable pair's ids, in creation (id) order."""
    return sorted(
        (p.id for p in graph.people() if p.primary_given == "Child3000"),
        key=lambda pid: int(pid[1:]),
    )


def _run_post_crawl(graph: PersonGraph) -> None:
    """The export tail in run order: reconcile, split, flag."""
    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    graph.split_fused_spouses()
    graph.flag_multiple_spouses()


def _canonical_dump(graph: PersonGraph) -> bytes:
    """The whole repair outcome as canonical text: every person's data and
    notes, then every relationship row. Notes are part of the answer -- an
    INV-03 note is a repair decision a reviewer acts on -- so they are in the
    digest, not just the edges."""
    lines: list[str] = []
    for person in sorted(graph.people(), key=lambda p: p.id):
        lines.append(
            "|".join([
                person.id,
                person.primary_given,
                person.primary_surname,
                person.sex or "",
                person.birth_year or "",
                person.birth_place or "",
                person.death_year or "",
                person.death_place or "",
                ";".join(sorted(person.notes)),
            ])
        )
    for rel in sorted(
        graph.relationships(),
        key=lambda r: (r.person_a, r.person_b, r.type, r.evidence.document_url),
    ):
        lines.append(
            "|".join([
                rel.type, rel.person_a, rel.person_b,
                f"{rel.confidence:.6f}", rel.evidence.document_url,
                rel.evidence.pattern_name,
            ])
        )
    return "\n".join(lines).encode("utf-8")


def _export_bytes(graph: PersonGraph, directory: Path) -> tuple[bytes, bytes, bytes]:
    directory.mkdir(parents=True, exist_ok=True)
    gedcom_path = directory / "tree.ged"
    people_path = directory / "people.csv"
    relationships_path = directory / "relationships.csv"
    write_gedcom(graph, gedcom_path)
    export_csv(graph, people_path, relationships_path)
    return (
        gedcom_path.read_bytes(),
        people_path.read_bytes(),
        relationships_path.read_bytes(),
    )


def _run_fixture(tmp_path: Path) -> tuple[bytes, bytes, bytes, bytes]:
    graph = _build_graph()
def _run_fixture(tmp_path: Path, build=_build_graph) -> tuple[bytes, bytes, bytes, bytes]:
    graph = build()
def _run_fixture(tmp_path: Path) -> tuple[bytes, bytes, bytes, bytes]:
    graph = _build_graph()
    _run_post_crawl(graph)
    gedcom, people, relationships = _export_bytes(graph, tmp_path)
    return gedcom, people, relationships, _canonical_dump(graph)


# --- the pins -------------------------------------------------------------

def test_indexed_helpers_produce_byte_identical_post_crawl_output(tmp_path, monkeypatch):
    """Differential pin: with the index vs with the pre-M073 scans, the whole
    post-crawl tail plus GEDCOM/CSV export must be byte-identical."""
    indexed = _run_fixture(tmp_path / "indexed")

    _install_scan_helpers(monkeypatch)
    scanned = _run_fixture(tmp_path / "scanned")
#: The two fixtures, with the helpers each one must drive (a fixture that never
#: calls a patched helper pins nothing for it) and its pinned digest.
#: ``repair-tail`` is the shared fixture ``tests/test_graph_adjacency_index.py``
#: also imports, so its build function and digest are left untouched;
#: ``duplicate-merge`` adds the one shape it lacked -- an allowed collapse whose
#: keeper depends on the edge-count tie-break.
_FIXTURES = {
    "repair-tail": {
        "build": _build_graph,
        "requires": ("spouses_of", "children_of", "parents_of"),
        "min_people": 11,
        "min_edges": 11,
        "digest": "9732b54c00f05c0208ffbfdc7600f3f2cf34d52730bfc0b19eedaf0b9f7c674a",
    },
    "duplicate-merge": {
        "build": _build_merge_graph,
        "requires": ("spouses_of", "children_of", "parents_of", "_edge_count"),
        "min_people": 4,
        "min_edges": 4,
        "digest": "3702676605637f32e25930660383fec81813aa5e01c0ba65a89e82ae4ef5add6",
    },
}
_CASES = list(_FIXTURES)


@pytest.mark.parametrize("case", _CASES, ids=_CASES)
def test_indexed_helpers_produce_byte_identical_post_crawl_output(
    case, tmp_path, monkeypatch,
):
    """Differential pin: with the index vs with the pre-M073 scans, the whole
    post-crawl tail plus GEDCOM/CSV export must be byte-identical."""
    build = _FIXTURES[case]["build"]
    indexed = _run_fixture(tmp_path / "indexed", build)

    _install_scan_helpers(monkeypatch)
    scanned = _run_fixture(tmp_path / "scanned", build)
def test_indexed_helpers_produce_byte_identical_post_crawl_output(tmp_path, monkeypatch):
    """Differential pin: with the index vs with the pre-M073 scans, the whole
    post-crawl tail plus GEDCOM/CSV export must be byte-identical."""
    indexed = _run_fixture(tmp_path / "indexed")

    _install_scan_helpers(monkeypatch)
    scanned = _run_fixture(tmp_path / "scanned")

    labels = ("GEDCOM", "people CSV", "relationships CSV", "canonical dump")
    for label, indexed_bytes, scanned_bytes in zip(labels, indexed, scanned):
        assert indexed_bytes == scanned_bytes, (
            f"{label} differs between the indexed helpers and the pre-M073 "
            "full-scan implementation -- the refactor changed a repair "
            "decision, not just its cost"
        )


def test_post_crawl_repairs_have_a_stable_pinned_shape(tmp_path):
            f"{case}: {label} differs between the indexed helpers and the "
            "pre-M073 full-scan implementation -- the refactor changed a "
            "repair decision, not just its cost"
        )

    # A patched helper the fixture never calls pins nothing: assert each oracle
    # implementation this case claims was genuinely exercised on the scanned
    # leg, so the byte equality above is a comparison of live code paths.
    for name in _FIXTURES[case]["requires"]:
        assert _SCAN_CALLS[name] > 0, (
            f"{case}: the pre-M073 {name} oracle was never called -- the "
            "differential leg is vacuous for it; extend the fixture until the "
            "repair passes reach that helper"
        )


def test_fixture_really_merges_a_duplicate():
    """Guard the fixture itself: the merge pass must execute a collapse.

    Without this, a future fixture edit could turn the merge path back into
    refusals-only and every byte pin above would still pass while covering
    nothing of the dominant sub-pass.
    """
    graph = _build_merge_graph()
    twins = _twin_ids(graph)
    assert len(twins) == 2, "fixture no longer mints two same-named twins"
    keeper_candidates = {pid: graph._edge_count(pid) for pid in twins}
    assert len(set(keeper_candidates.values())) == 2, (
        "the twin pair must differ in incident ROW count, or the keeper "
        "tie-break cannot be the deciding term"
    )

    _run_post_crawl(graph)
    survivors = [pid for pid in twins if pid in {p.id for p in graph.people()}]
    assert len(survivors) == 1, (
        f"expected one twin to survive the duplicate merge, got {survivors}"
    )
    expected = max(keeper_candidates, key=lambda pid: (keeper_candidates[pid], -int(pid[1:])))
    assert survivors == [expected], (
        "the keeper must be the twin with more evidence rows (the shipped "
        "_edge_count semantics), not the id tie-break fallback"
    )


def test_differential_pin_is_decisive_for_the_edge_count_tie_break(tmp_path, monkeypatch):
    """Prove the differential can actually see a broken edge count.

    The shipped ``_edge_count`` counts relationship ROWS. Swapping it for a
    distinct-relative count must flip the survivor of the fixture's mergeable
    pair -- otherwise the keeper tie-break is not exercised and the byte pin
    would be green no matter what the index counted.
    """
    shipped = _build_merge_graph()
    twins = _twin_ids(shipped)
    _run_post_crawl(shipped)
    shipped_survivors = [pid for pid in twins if pid in {p.id for p in shipped.people()}]
    assert len(shipped_survivors) == 1

    monkeypatch.setattr(PersonGraph, "_edge_count", _distinct_neighbour_edge_count)
    broken = _build_merge_graph()
    assert _twin_ids(broken) == twins
    _run_post_crawl(broken)
    broken_survivors = [pid for pid in twins if pid in {p.id for p in broken.people()}]

    assert broken_survivors != shipped_survivors, (
        "a distinct-relative edge count produced the same merge survivor as "
        "the shipped row count -- the fixture no longer exercises the keeper "
        "tie-break, so the differential pin cannot detect a broken index"
    )


@pytest.mark.parametrize("case", _CASES, ids=_CASES)
def test_post_crawl_repairs_have_a_stable_pinned_shape(case, tmp_path):
            f"{label} differs between the indexed helpers and the pre-M073 "
            "full-scan implementation -- the refactor changed a repair "
            "decision, not just its cost"
        )


def test_post_crawl_repairs_have_a_stable_pinned_shape(tmp_path):
    """Absolute pin: the digest of the repaired graph and its exports.

    The differential above proves the two implementations agree; this proves
    the agreed answer is the one the project has been shipping. If a future
    change legitimately alters a repair decision, this digest moves WITH it
    and the diff is the review artifact -- which is exactly the point.
    """
    graph = _build_graph()
    spec = _FIXTURES[case]
    graph = spec["build"]()
    graph = _build_graph()
    people_before = sum(1 for _ in graph.people())
    edges_before = sum(1 for _ in graph.relationships())

    _run_post_crawl(graph)
    gedcom, people_csv, relationships_csv = _export_bytes(graph, tmp_path)
    dump = _canonical_dump(graph)

    # The fixture must actually exercise the passes: a graph the repair tail
    # leaves untouched would make every byte assertion vacuous.
    assert people_before > 10 and edges_before > 10
    notes_after = sum(len(p.notes) for p in graph.people())
    assert notes_after > 0, "the fixture produced no INV-03 notes -- the passes did nothing"

    combined = gedcom + b"\0" + people_csv + b"\0" + relationships_csv + b"\0" + dump
    digest = hashlib.sha256(combined).hexdigest()
    # Pinned 2026-11-25 (M073/S03). Moving this digest means a repair decision
    # changed -- same people, relationships, notes and export bytes, or not.
    assert digest == (
        "9732b54c00f05c0208ffbfdc7600f3f2cf34d52730bfc0b19eedaf0b9f7c674a"
    ), (
        "the post-crawl repair outcome moved; if that was deliberate, update "
        "the pin below and describe the decision change in the commit"
    )
    # Determinism: rebuilding and re-running reproduces the same bytes.
    assert _run_fixture(tmp_path / "again") == (gedcom, people_csv, relationships_csv, dump)
    assert people_before >= spec["min_people"] and edges_before >= spec["min_edges"], (
        f"{case}: fixture shrank below the shape its pin assumes "
        f"({people_before} people / {edges_before} edges)"
    )
    notes_after = sum(len(p.notes) for p in graph.people())
    assert notes_after > 0, (
        f"{case}: the fixture produced no repair notes -- the passes did nothing"
    )

    combined = gedcom + b"\0" + people_csv + b"\0" + relationships_csv + b"\0" + dump
    digest = hashlib.sha256(combined).hexdigest()
    # Pinned 2026-11-25 (M073/S03). Moving a digest means a repair decision
    # changed -- same people, relationships, notes and export bytes, or not.
    assert digest == spec["digest"], (
        f"{case}: the post-crawl repair outcome moved; if that was deliberate, "
        "update the pinned digest and describe the decision change in the commit"
    )
    # Determinism: rebuilding and re-running reproduces the same bytes.
    assert _run_fixture(tmp_path / "again", spec["build"]) == (
        gedcom, people_csv, relationships_csv, dump
    )
    assert people_before > 10 and edges_before > 10
    notes_after = sum(len(p.notes) for p in graph.people())
    assert notes_after > 0, "the fixture produced no INV-03 notes -- the passes did nothing"

    combined = gedcom + b"\0" + people_csv + b"\0" + relationships_csv + b"\0" + dump
    digest = hashlib.sha256(combined).hexdigest()
    # Pinned 2026-11-25 (M073/S03). Moving this digest means a repair decision
    # changed -- same people, relationships, notes and export bytes, or not.
    assert digest == (
        "9732b54c00f05c0208ffbfdc7600f3f2cf34d52730bfc0b19eedaf0b9f7c674a"
    ), (
        "the post-crawl repair outcome moved; if that was deliberate, update "
        "the pin below and describe the decision change in the commit"
    )
    # Determinism: rebuilding and re-running reproduces the same bytes.
    assert _run_fixture(tmp_path / "again") == (gedcom, people_csv, relationships_csv, dump)
