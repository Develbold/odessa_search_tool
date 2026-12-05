"""The two kinship graph files written at crawl end (M043/S02 T01).

Every crawl writes ``<base>_kinship.csv`` (every person, one row) and
``<base>_kinship.dot`` (the origin plus blood and affinal relatives only)
next to the other exports. These tests pin the file shapes, the sorting,
the membership difference between the two files, determinism, the
crawl-level wiring and its failure/suppression paths, and that adding the
files changes none of the pre-existing exports.

All names are SYNTHETIC_POOL names (INV-05).
"""

from __future__ import annotations

import csv
import hashlib
import logging
import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from odessa_tool import cli, crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.kinship import (
    kinship_dot_member_ids,
    kinship_dot_positions,
    kinship_of,
    write_kinship_csv,
    write_kinship_dot,
)
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

CSV_HEADER = [
    "id", "display_name", "given_name", "surname", "degree", "removal",
    "kinship_type", "affinal", "in_origin_component", "path_count",
]

_NODE_RE = re.compile(
    r'^  "(?P<id>[^"]+)" \[label="(?P<label>.*)", '
    r'kinship_type="(?P<type>[^"]*)", '
    r'pos="(?P<x>-?[0-9.]+),(?P<y>-?[0-9.]+)!", pin=true\];$'
)
_GRAPH_ATTR_RE = re.compile(r"^  [a-z]+=.+;$")
_EDGE_RE = re.compile(
    r'^  "(?P<a>[^"]+)" -> "(?P<b>[^"]+)" \[dir=none, constraint=false\];$'
)


def _p(graph: PersonGraph, given: str, surname: str):
    return graph.get_or_create_person(given, surname, VARIANTS, 0)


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


def _pc(graph: PersonGraph, parent, child) -> None:
    graph.add_relationship(_rel("parent-child", parent, child))


def _graph() -> tuple[PersonGraph, dict[str, object]]:
    """A small synthetic family covering every file rule.

    ``Otto`` is a half-sibling of ``Lydia`` (shared father ``Jakob``) whose
    mother's line reaches the same ``Adam`` as Lydia's mother's line, so
    Otto is reachable at sibling depth (2, 0) *and* at (4, 0): the
    two-distinct-path case the CSV ``path_count`` column reports.
    ``Adele`` is Lydia's spouse (affinal), ``Gustav`` is Adele's other
    spouse (connected, not affinal) and ``Ida`` is isolated.
    """
    graph = PersonGraph()
    people = {
        "root": _p(graph, "Lydia", "Steinmark"),
        "sibling": _p(graph, "Otto", "Steinmark"),
        "father": _p(graph, "Jakob", "Steinmark"),
        "mother": _p(graph, "Anna", "Farnwald"),
        "other_mother": _p(graph, "Rosina", "Tannberg"),
        "shared": _p(graph, "Adam", "Kienholz"),
        "spouse": _p(graph, "Adele", "Tannberg"),
        "in_law": _p(graph, "Gustav", "Moosbeck"),
        "isolated": _p(graph, "Ida", "Winteraue"),
    }
    # Sibling path: shared father -> (2, 0).
    _pc(graph, people["father"], people["root"])
    _pc(graph, people["father"], people["sibling"])
    # Second, deeper sibling path through the two mothers' shared father
    # -> (4, 0). Distinct degree, so two recorded paths.
    _pc(graph, people["mother"], people["root"])
    _pc(graph, people["shared"], people["mother"])
    _pc(graph, people["other_mother"], people["sibling"])
    _pc(graph, people["shared"], people["other_mother"])
    graph.add_relationship(_rel("spouse", people["root"], people["spouse"]))
    graph.add_relationship(_rel("spouse", people["spouse"], people["in_law"]))
    return graph, people


def _write(graph: PersonGraph, root_id: str, directory: Path):
    kinship = kinship_of(graph, root_id)
    csv_path = directory / "Weber_Otto_kinship.csv"
    dot_path = directory / "Weber_Otto_kinship.dot"
    write_kinship_csv(graph, kinship, csv_path, root_id)
    write_kinship_dot(graph, kinship, dot_path, root_id)
    return kinship, csv_path, dot_path


def _rows(csv_path: Path) -> list[dict[str, str]]:
    with csv_path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


# ---------------------------------------------------------------------------
# CSV: header, one row per person, order, empty degree/removal, path_count
# ---------------------------------------------------------------------------


def test_csv_header_is_exact_and_has_one_row_per_person(tmp_path):
    graph, people = _graph()
    _, csv_path, _ = _write(graph, people["root"].id, tmp_path)

    with csv_path.open(newline="", encoding="utf-8") as handle:
        assert next(csv.reader(handle)) == CSV_HEADER
    rows = _rows(csv_path)
    assert {row["id"] for row in rows} == {person.id for person in graph.people()}
    assert len(rows) == len(list(graph.people())) == 9


def test_csv_sorts_origin_then_close_kin_then_no_blood_path(tmp_path):
    graph, people = _graph()
    _, csv_path, _ = _write(graph, people["root"].id, tmp_path)
    rows = _rows(csv_path)

    assert [row["display_name"] for row in rows] == [
        "Lydia Steinmark",     # self, degree 0
        "Anna Farnwald",       # parent, degree 1 (surname Farnwald before Steinmark)
        "Jakob Steinmark",     # parent, degree 1
        "Otto Steinmark",      # sibling, degree 2 removal 0
        "Adam Kienholz",       # grandparent, degree 2 removal 2
        "Rosina Tannberg",     # aunt/uncle, degree 3 removal 1
        "Gustav Moosbeck",     # unrelated, connected
        "Adele Tannberg",      # affinal
        "Ida Winteraue",       # unrelated, unconnected
    ]


def test_csv_degree_and_removal_are_empty_without_a_blood_path(tmp_path):
    graph, people = _graph()
    _, csv_path, _ = _write(graph, people["root"].id, tmp_path)
    by_name = {row["display_name"]: row for row in _rows(csv_path)}

    for name, expected_type in (
        ("Adele Tannberg", "affinal"),
        ("Gustav Moosbeck", "unrelated"),
        ("Ida Winteraue", "unrelated"),
    ):
        row = by_name[name]
        assert row["degree"] == ""
        assert row["removal"] == ""
        assert row["kinship_type"] == expected_type
        assert row["path_count"] == "0"

    affinal = by_name["Adele Tannberg"]
    assert affinal["affinal"] == "true"
    assert affinal["in_origin_component"] == "true"
    assert by_name["Ida Winteraue"]["in_origin_component"] == "false"
    assert by_name["Lydia Steinmark"]["kinship_type"] == "self"


def test_csv_path_count_reflects_two_distinct_degrees(tmp_path):
    graph, people = _graph()
    _, csv_path, _ = _write(graph, people["root"].id, tmp_path)
    by_name = {row["display_name"]: row for row in _rows(csv_path)}

    # Two distinct (degree, removal) paths: (2, 0) sibling and (4, 0).
    assert by_name["Otto Steinmark"]["path_count"] == "2"
    assert by_name["Otto Steinmark"]["degree"] == "2"
    assert by_name["Otto Steinmark"]["removal"] == "0"
    # A single, unambiguous path.
    assert by_name["Jakob Steinmark"]["path_count"] == "1"
    assert by_name["Lydia Steinmark"]["path_count"] == "1"


# ---------------------------------------------------------------------------
# DOT: membership, labels, edge labels, deterministic order
# ---------------------------------------------------------------------------


def _parse_dot(path: Path) -> tuple[dict[str, tuple[str, str, tuple[float, float]]], list[tuple[str, str]]]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert lines[0] == "digraph kin {"
    assert lines[1:-1] and lines[-1] == "}"

    graph_attrs = [line for line in lines[1:-1] if _GRAPH_ATTR_RE.match(line)]
    assert graph_attrs == [
        "  layout=neato;",
        "  overlap=voronoi;",
        "  splines=true;",
    ]

    nodes: dict[str, tuple[str, str, tuple[float, float]]] = {}
    edges: list[tuple[str, str]] = []
    for line in lines[1:-1]:
        if _GRAPH_ATTR_RE.match(line):
            continue
        node_match = _NODE_RE.match(line)
        if node_match:
            nodes[node_match.group("id")] = (
                node_match.group("label"),
                node_match.group("type"),
                (float(node_match.group("x")), float(node_match.group("y"))),
            )
            continue
        edge_match = _EDGE_RE.match(line)
        assert edge_match, f"unparsed DOT line: {line!r}"
        edges.append((edge_match.group("a"), edge_match.group("b")))
    return nodes, edges


def test_dot_parses_and_membership_is_origin_blood_plus_affinal(tmp_path):
    graph, people = _graph()
    kinship, _, dot_path = _write(graph, people["root"].id, tmp_path)
    nodes, edges = _parse_dot(dot_path)

    assert set(nodes) == kinship_dot_member_ids(kinship, people["root"].id)
    assert set(nodes) == {
        people["root"].id, people["sibling"].id, people["father"].id,
        people["mother"].id, people["other_mother"].id, people["shared"].id,
        people["spouse"].id,
    }
    # Renderability: the unrelated people (connected or not) are omitted.
    assert people["in_law"].id not in nodes
    assert people["isolated"].id not in nodes

    # Every node label ends with "\n" plus its kinship_type attribute.
    for person_id, (label, kinship_type, _pos) in nodes.items():
        assert label.endswith("\\n" + kinship_type), (person_id, label)
        assert label.count("\\n") == 1
        assert label.split("\\n", 1)[0] == graph.get_person(person_id).display_name()

    # The chart is a spokes-only star: exactly one edge from the subject to
    # each relative, no self-loop on the subject, and no edge at all between
    # two non-subject nodes. The spoke list is emitted in sorted member-id
    # order, so the sequence itself is the deterministic contract.
    root_id = people["root"].id
    non_origin = set(nodes) - {root_id}
    assert edges == [(root_id, person_id) for person_id in sorted(non_origin)]
    assert (root_id, root_id) not in edges
    for person_a, person_b in edges:
        assert person_a == root_id
        assert person_b in non_origin

    # Determinism: the same graph written again yields the same spoke set.
    _, _, dot_again = _write(graph, root_id, tmp_path / "again")
    assert _parse_dot(dot_again)[1] == edges


def test_dot_draws_one_spoke_per_member_despite_parallel_evidence(tmp_path):
    """A pair recorded from two different documents still yields one spoke.

    ``PersonGraph`` deliberately keeps one Relationship per evidence record.
    The DOT edge set is derived from membership, not from relationships, so
    duplicate evidence can never mint a parallel edge -- the shape that made
    Graphviz 2.43's routesplines abort with "illegal values of prev 1 and
    next 1" on the real kinship graph.
    """
    graph = PersonGraph()
    root = _p(graph, "Lydia", "Steinmark")
    spouse = _p(graph, "Adele", "Tannberg")
    first = _rel("spouse", root, spouse)
    second = _rel("spouse", spouse, root)
    second.evidence.document_url = "https://example.invalid/other-sheet.txt"
    graph.add_relationship(first)
    graph.add_relationship(second)
    assert len(list(graph.relationships())) == 2

    kinship = kinship_of(graph, root.id)
    dot_path = tmp_path / "parallel_kinship.dot"
    write_kinship_dot(graph, kinship, dot_path, root.id)

    _, edges = _parse_dot(dot_path)
    assert edges == [(root.id, spouse.id)]


def test_dot_escapes_quotes_and_draws_the_spoke_toward_the_parent(tmp_path):
    graph = PersonGraph()
    root = _p(graph, "Lydia", 'Stein"mark')
    parent = _p(graph, "Jakob", "Steinmark")
    _pc(graph, parent, root)
    kinship = kinship_of(graph, root.id)
    dot_path = tmp_path / "quote_kinship.dot"
    write_kinship_dot(graph, kinship, dot_path, root.id)

    text = dot_path.read_text(encoding="utf-8")
    assert text.startswith(
        "digraph kin {\n  layout=neato;\n  overlap=voronoi;\n  splines=true;\n"
    )
    # No undirected edge operator remains anywhere in the file.
    assert " -- " not in text
    # The parent is a spoke from the subject, not a parent -> child edge.
    assert f'"{root.id}" -> "{parent.id}" [dir=none, constraint=false];' in text
    assert f'"{parent.id}" -> "{root.id}"' not in text
    assert 'Stein\\"mark' in text
    # The quote escaping does not break the structural parser.
    nodes, edges = _parse_dot(dot_path)
    assert root.id in nodes
    assert parent.id in nodes
    assert edges == [(root.id, parent.id)]


def test_dot_spokes_are_unlabelled_and_rank_neutral(tmp_path):
    graph = PersonGraph()
    root = _p(graph, "Lydia", "Steinmark")
    spouse = _p(graph, "Adele", "Tannberg")
    sibling = _p(graph, "Otto", "Steinmark")
    parent = _p(graph, "Jakob", "Steinmark")
    _pc(graph, parent, root)
    _pc(graph, parent, sibling)
    graph.add_relationship(_rel("spouse", root, spouse))
    graph.add_relationship(_rel("sibling", root, sibling))
    kinship = kinship_of(graph, root.id)
    dot_path = tmp_path / "rank_neutral_kinship.dot"
    write_kinship_dot(graph, kinship, dot_path, root.id)

    text = dot_path.read_text(encoding="utf-8")
    edge_lines = [line for line in text.splitlines() if " -> " in line]
    assert edge_lines
    for line in edge_lines:
        assert line.startswith(f'  "{root.id}" -> "')
        assert "label=" not in line
        # Spokes render without an arrowhead and do not impose a rank.
        assert line.endswith(" [dir=none, constraint=false];")
    # The parents, sibling and spouse are leaves of the star, never joined
    # to each other (or to anyone but the subject).
    _nodes, edges = _parse_dot(dot_path)
    assert set(edges) == {
        (root.id, parent.id),
        (root.id, sibling.id),
        (root.id, spouse.id),
    }


def _ring_of(person_id, graph, kinship, root_id):
    """The radial ring the writer assigns: degree, or one step past the
    closest blood spouse for an affinal person."""
    if person_id == root_id:
        return 0
    degree = kinship[person_id].degree
    if degree is not None:
        return degree
    spouse_degrees = []
    for rel in graph.relationships():
        if rel.type != "spouse" or person_id not in (rel.person_a, rel.person_b):
            continue
        spouse_id = rel.person_b if rel.person_a == person_id else rel.person_a
        spouse_degree = kinship[spouse_id].degree
        if spouse_degree is not None:
            spouse_degrees.append(spouse_degree)
    return min(spouse_degrees) + 1 if spouse_degrees else 1


def test_dot_layout_is_radial_rings_centred_on_the_origin(tmp_path):
    graph, people = _graph()
    kinship, _, dot_path = _write(graph, people["root"].id, tmp_path)
    nodes, _ = _parse_dot(dot_path)

    assert nodes[people["root"].id][2] == (0.0, 0.0)

    rings: dict[int, list[tuple[str, float, float]]] = {}
    for person_id, (_label, _term, (x, y)) in nodes.items():
        if person_id == people["root"].id:
            continue
        ring = _ring_of(person_id, graph, kinship, people["root"].id)
        rings.setdefault(ring, []).append((person_id, x, y))

    # The fixture covers rings 1 (parents + the root's spouse), 2 (sibling
    # and grandparent) and 3 (an aunt/uncle), so the test exercises a
    # crowded inner ring, a mixed-term ring, and a single-node outer ring.
    assert sorted(rings) == [1, 2, 3]
    radii = []
    for ring in sorted(rings):
        entries = rings[ring]
        distances = [math.hypot(x, y) for _pid, x, y in entries]
        assert max(distances) - min(distances) < 1e-3, (ring, distances)
        radii.append(distances[0])

        angles = sorted(math.atan2(y, x) % (2.0 * math.pi) for _pid, x, y in entries)
        gaps = [
            (b - a) for a, b in zip(angles, angles[1:] + [angles[0] + 2.0 * math.pi])
        ]
        # Evenly spread around the circle (a one-node ring is a single full
        # turn, so the gap is 2*pi).
        assert max(gaps) - min(gaps) < 1e-3, (ring, gaps)

    assert radii[0] > 0
    assert radii == sorted(radii)
    assert len(set(radii)) == len(radii)


def test_dot_affinal_person_sits_one_ring_beyond_their_blood_spouse(tmp_path):
    graph = PersonGraph()
    root = _p(graph, "Lydia", "Steinmark")
    parent = _p(graph, "Jakob", "Steinmark")
    grandparent = _p(graph, "Adam", "Kienholz")
    step_parent = _p(graph, "Rosina", "Tannberg")
    _pc(graph, grandparent, parent)
    _pc(graph, parent, root)
    graph.add_relationship(_rel("spouse", parent, step_parent))
    kinship = kinship_of(graph, root.id)
    dot_path = tmp_path / "affinal_ring.dot"
    write_kinship_dot(graph, kinship, dot_path, root.id)

    nodes, _ = _parse_dot(dot_path)
    parent_radius = math.hypot(*nodes[parent.id][2])
    grandparent_radius = math.hypot(*nodes[grandparent.id][2])
    step_parent_radius = math.hypot(*nodes[step_parent.id][2])

    # Rosina is affinal (spouse of the degree-1 parent), so she joins the
    # degree-2 ring with Adam instead of sharing the parent's inner ring.
    assert step_parent_radius == pytest.approx(grandparent_radius, abs=1e-3)
    assert step_parent_radius > parent_radius


def test_dot_single_person_is_the_centred_origin(tmp_path):
    graph = PersonGraph()
    root = _p(graph, "Maria", "Mueller")
    kinship = kinship_of(graph, root.id)
    dot_path = tmp_path / "single_kinship.dot"
    write_kinship_dot(graph, kinship, dot_path, root.id)

    nodes, edges = _parse_dot(dot_path)
    assert list(nodes) == [root.id]
    assert nodes[root.id][2] == (0.0, 0.0)
    assert edges == []


def test_dot_positions_helper_matches_the_written_file(tmp_path):
    graph, people = _graph()
    kinship, _, dot_path = _write(graph, people["root"].id, tmp_path)
    nodes, _ = _parse_dot(dot_path)

    expected = kinship_dot_positions(graph, kinship, people["root"].id)
    assert set(expected) == set(nodes)
    for person_id, (_label, _term, (x, y)) in nodes.items():
        assert expected[person_id][0] == pytest.approx(x, abs=1e-4)
        assert expected[person_id][1] == pytest.approx(y, abs=1e-4)


def test_dot_positions_are_pinned_across_a_graphviz_render(tmp_path):
    dot_binary = shutil.which("dot")
    if dot_binary is None:
        pytest.skip("Graphviz is not installed")

    graph, people = _graph()
    _, _, dot_path = _write(graph, people["root"].id, tmp_path)
    nodes, _ = _parse_dot(dot_path)

    rendered = subprocess.run(
        [dot_binary, "-Tplain", str(dot_path)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    coords = {}
    for line in rendered.splitlines():
        fields = line.split()
        if fields and fields[0] == "node":
            coords[fields[1]] = (float(fields[2]), float(fields[3]))

    # The canvas is translated by Graphviz's margin, but pin=true keeps
    # every node exactly where pos put it, so distances from the origin are
    # preserved (and the layout really is circular, not just in the markup).
    root_x, root_y = coords[people["root"].id]
    for person_id, (_label, _term, (x, y)) in nodes.items():
        expected = math.hypot(x, y)
        actual = math.hypot(coords[person_id][0] - root_x, coords[person_id][1] - root_y)
        assert actual == pytest.approx(expected, abs=0.01), person_id


def test_dot_parses_with_pydot_when_available(tmp_path):
    pydot = pytest.importorskip("pydot")  # optional `dot` extra
    graph, people = _graph()
    _, _, dot_path = _write(graph, people["root"].id, tmp_path)

    parsed = pydot.graph_from_dot_file(str(dot_path))
    assert parsed, "pydot must be able to parse the written file"
    assert parsed[0].get_type() == "digraph"


def test_two_writes_are_byte_identical(tmp_path):
    graph, people = _graph()
    first = _write(graph, people["root"].id, tmp_path / "a")
    second = _write(graph, people["root"].id, tmp_path / "b")

    assert first[1].read_bytes() == second[1].read_bytes()
    assert first[2].read_bytes() == second[2].read_bytes()
    # No half-written temp files left behind.
    assert sorted(path.name for path in (tmp_path / "a").iterdir()) == [
        "Weber_Otto_kinship.csv", "Weber_Otto_kinship.dot",
    ]


# ---------------------------------------------------------------------------
# Crawl-level wiring: written by default, suppressed, never fatal
# ---------------------------------------------------------------------------

_ROOT_DOC_URL = "https://example.invalid/otto_family.txt"
_ROOT_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)
_CHILD_DOC_URL = "https://example.invalid/karl_family.txt"
_CHILD_TEXT = (
    "husband:   Weber           Karl             1 Jan 1925 Arzis\n"
    "wife:      Kessler         Lydia            1 Jan 1927 Arzis\n"
    "children:                  Michael          1 Jan 1950 Arzis\n"
)

_LOG = logging.getLogger("test_kinship_graph_file")


class _Transport:
    def __init__(self) -> None:
        self.requests = 0

    def discover_form(self, session, logger):
        self.requests += 1
        return {}

    def search_all_categories(
        self, session, form_config, given, surname, logger,
        village_filter, max_hits, state=None,
    ):
        self.requests += 1
        key = (given, surname)
        if key == ("Otto", "Weber"):
            return [crawl.SearchHit(document_url=_ROOT_DOC_URL, snippet=_ROOT_TEXT)]
        if key == ("Karl", "Weber"):
            return [crawl.SearchHit(document_url=_CHILD_DOC_URL, snippet=_CHILD_TEXT)]
        return []

    def fetch_document(self, session, url, logger):
        self.requests += 1
        return {_ROOT_DOC_URL: _ROOT_TEXT, _CHILD_DOC_URL: _CHILD_TEXT}.get(url, "")


def _install(monkeypatch) -> _Transport:
    transport = _Transport()
    monkeypatch.setattr(crawl, "discover_form", transport.discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", transport.search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", transport.fetch_document)
    return transport


def _config(tmp_path: Path, *, kinship_graph: bool = True) -> CrawlConfig:
    return CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path / "results",
        cache_dir=tmp_path / "cache",
        use_cache=False,
        kinship_graph=kinship_graph,
    )


def test_crawl_writes_both_files_and_logs_membership_counts(tmp_path, monkeypatch, caplog):
    _install(monkeypatch)

    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(_config(tmp_path), _LOG)

    csv_path = tmp_path / "results" / "Weber_Otto_kinship.csv"
    dot_path = tmp_path / "results" / "Weber_Otto_kinship.dot"
    assert csv_path.is_file()
    assert dot_path.is_file()

    # 5 people total; DOT keeps origin + blood (Otto, Karl, Michael) +
    # affinal (Anna, Lydia) = 5 nodes, and 4 subject->member spokes.
    rows = _rows(csv_path)
    assert len(rows) == 5 == len(list(graph.people()))
    nodes, edges = _parse_dot(dot_path)
    assert len(nodes) == 5
    assert len(edges) == 4

    messages = [
        record.getMessage()
        for record in caplog.records
        if "kinship graph" in record.getMessage().lower()
    ]
    assert any(
        "Wrote kinship graph:" in message
        and str(csv_path) in message
        and "5 people" in message
        and str(dot_path) in message
        and "5 nodes" in message
        and "4 edges" in message
        for message in messages
    ), messages


def test_no_kinship_graph_suppresses_both_files_and_says_so(tmp_path, monkeypatch, caplog):
    _install(monkeypatch)

    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(_config(tmp_path, kinship_graph=False), _LOG)

    output_dir = tmp_path / "results"
    assert not (output_dir / "Weber_Otto_kinship.csv").exists()
    assert not (output_dir / "Weber_Otto_kinship.dot").exists()
    assert len(list(graph.people())) == 5
    assert any(
        "suppressed" in record.getMessage()
        for record in caplog.records
        if "Kinship graph" in record.getMessage()
    )


def test_writer_failure_warns_and_never_fails_the_crawl(tmp_path, monkeypatch, caplog):
    _install(monkeypatch)

    def boom(graph, kinship_map, path, root_id):
        raise OSError("deliberate write failure")

    monkeypatch.setattr(crawl, "write_kinship_csv", boom)

    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(_config(tmp_path), _LOG)

    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING and "Kinship graph" in record.getMessage()
    ]
    assert len(warnings) == 1, warnings
    assert "Kinship graph files failed" in warnings[0]
    assert "OSError" in warnings[0]
    assert "deliberate write failure" in warnings[0]

    assert len(list(graph.people())) == 5
    assert not (tmp_path / "results" / "Weber_Otto_kinship.dot").exists()


def test_cli_flag_reaches_the_config(tmp_path, monkeypatch):
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None, snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
        "--no-kinship-graph", "--output-dir", str(tmp_path),
        "--formats", "csv", "--yes",
    ])
    assert exit_code == 0
    assert captured["config"].kinship_graph is False

    parsed = cli.build_arg_parser().parse_args([
        "--given", "Karl", "--surname", "Stumpp", "--contact", "you@example.invalid",
    ])
    assert parsed.no_kinship_graph is False
    assert CrawlConfig(given_name="Otto", surname="Weber").kinship_graph is True


# ---------------------------------------------------------------------------
# Directory snapshot: the two files are the only addition, exports unchanged
# ---------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _export_files(output_dir: Path) -> dict[str, str]:
    """Hash the fixed export set (never the log files, whose names carry a
    timestamp)."""
    names = [
        "Weber_Otto.ged",
        "Weber_Otto_linked.ged",
        "Weber_Otto.graphml",
        "Weber_Otto_people.csv",
        "Weber_Otto_relationships.csv",
    ]
    return {name: _sha256(output_dir / name) for name in names}


def test_kinship_files_are_the_only_addition_to_an_export_directory(tmp_path, monkeypatch):
    _install(monkeypatch)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)
    output_dir = tmp_path / "results"
    argv = [
        "--given", "Otto", "--surname", "Weber", "--contact", "test@example.invalid",
        "--max-tree-search-depth", "2", "--max-requests", "50",
        "--output-dir", str(output_dir), "--formats", "gedcom", "graphml", "csv",
        "--no-cache", "--yes",
    ]

    # Baseline: no kinship files, only the fixed export set.
    assert cli.main([*argv, "--no-kinship-graph"]) == 0
    baseline = _export_files(output_dir)
    baseline_names = {
        path.name
        for path in output_dir.iterdir()
        if path.suffix != ".log" and not path.name.startswith("search_log_")
    }

    # With kinship files: same exports byte-for-byte, plus exactly two files.
    assert cli.main(argv) == 0
    after = _export_files(output_dir)
    after_names = {
        path.name
        for path in output_dir.iterdir()
        if path.suffix != ".log" and not path.name.startswith("search_log_")
    }

    assert after == baseline
    assert after_names - baseline_names == {
        "Weber_Otto_kinship.csv", "Weber_Otto_kinship.dot",
    }
    assert baseline_names - after_names == set()
