"""M050/S03 T04: crawl-level regressions for register relationship endpoint
identity.

T01-T03 made register sibling/child candidates carry an endpoint identity
and taught the crawl's candidate -> endpoint seam to prefer it, refuse a
contradicting node and withhold an unresolvable edge. This suite proves the
two core shapes through the REAL ``run_crawl`` orchestrator (not the
queue-less ``process_search_hit`` seam), using stubbed transport:

Shape A -- date-less sibling row. A subject family sheet states the
subject's own birth data and parents and names a real sibling. The register
contains the subject's dated row AND a date-less same-named row whose
Father+Mother pair belongs to a different family and whose only stated
birth data is a place. The date-less row must mint its own register-parents
identity node (carrying the row's parent pair), never fuse onto the
subject's node, and never become the subject's sibling -- while the
subject's REAL sibling from the family sheet survives.

Shape B -- dated endpoint conflict. The register names the same-named child
with a birth year that conflicts with the family-sheet child's. The register
row must resolve to a distinct node carrying its OWN birth year, with no
sibling or parent edge from the family-sheet child's family; the register
row's own parents keep their edge.

The register documents are the committed synthetic fixtures
``tests/fixtures/relationship_identity/date_less_register_sibling.txt`` and
``same_name_birth_data_register.txt`` (the M050/S01 corpus). Every name is
drawn from ``SYNTHETIC_POOL`` (``scripts/scan_personal_data.py``); no real
personal data is carried (INV-05). All transport is stubbed and the on-disk
cache is disabled, so the tests stay fast and offline.
"""

from __future__ import annotations

import logging
from pathlib import Path

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Person, SearchHit
from odessa_tool.normalization import load_variant_table
from odessa_tool.registers import _parent_pair_suffix, _parse_rows

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_crawl_register_relationship_identity")

_FIXTURES_DIR = Path(__file__).parent / "fixtures" / "relationship_identity"
_DATE_LESS_REGISTER_TEXT = (
    _FIXTURES_DIR / "date_less_register_sibling.txt"
).read_text(encoding="utf-8")
_DATED_CONFLICT_REGISTER_TEXT = (
    _FIXTURES_DIR / "same_name_birth_data_register.txt"
).read_text(encoding="utf-8")

_FAMILY_SHEET_URL = "https://example.invalid/steinmark-family-sheet.txt"
_REGISTER_URL = "https://example.invalid/steinmark-birth-register.txt"

# The subject's own family sheet: Lydia Steinmark is one of the children,
# born 18 Oct 1883 in Neu Arcis, with Sterbweiderich + Christiana Quellenfeld as
# her parents and Otto as her real sibling. The register reuses the same
# child name in a different family (see the fixtures).
_FAMILY_SHEET_TEXT = (
    "Family Sheet\n"
    "\n"
    "husband:  Steinmark    Sterbweiderich   1 Jan 1856 Arzis\n"
    "wife:     Quellenfeld  Christiana  1 Jan 1858 Arzis\n"
    "children:              Lydia      18 Oct 1883 Neu Arcis\n"
    "                       Otto        2 Mar 1880 Neu Arcis\n"
)

_SUBJECT = ("Lydia", "Steinmark")


def _run_stubbed_crawl(monkeypatch, register_text: str) -> PersonGraph:
    """Drive the real orchestrator over stubbed transport (offline).

    Only the subject returns hits; every discovered relative finds nothing,
    so the run reaches exactly the (subject, family sheet) and (subject,
    register) pairs this task is about. ``use_cache=False`` keeps the shared
    on-disk cache out of the test.
    """

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == _SUBJECT:
            return [
                SearchHit(document_url=_FAMILY_SHEET_URL, snippet=_FAMILY_SHEET_TEXT),
                SearchHit(document_url=_REGISTER_URL, snippet=register_text),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {
            _FAMILY_SHEET_URL: _FAMILY_SHEET_TEXT,
            _REGISTER_URL: register_text,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_SUBJECT[0],
        surname=_SUBJECT[1],
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
        use_cache=False,
    )
    return crawl.run_crawl(config, _LOG)


def _default_identity(graph: PersonGraph, given: str, surname: str) -> Person:
    """The default (suffix-less) identity for a name -- the node the BFS
    queue and the family sheet resolve to."""
    return graph.get_or_create_person(given, surname, _VARIANTS, 0)


def _has_edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> bool:
    return any(
        rel.type == rel_type and {rel.person_a, rel.person_b} == {a_id, b_id}
        for rel in graph.relationships()
    )


def _directed_edge(
    graph: PersonGraph, rel_type: str, parent: Person, child: Person,
) -> bool:
    """A parent->child edge with the parent in ``person_a`` (the graph's
    direction) and the child in ``person_b``."""
    return any(
        rel.type == rel_type
        and rel.person_a == parent.id
        and rel.person_b == child.id
        for rel in graph.relationships()
    )


def _assert_endpoints_resolve(graph: PersonGraph) -> None:
    known_ids = {p.id for p in graph.people()}
    assert all(
        rel.person_a in known_ids and rel.person_b in known_ids
        for rel in graph.relationships()
    ), "every relationship endpoint must resolve to an existing person"


# ---------------------------------------------------------------------------
# Shape A: a date-less register row mints its own parent-pair identity
# ---------------------------------------------------------------------------

def test_date_less_register_row_mints_a_parent_pair_identity_not_a_sibling(monkeypatch):
    graph = _run_stubbed_crawl(monkeypatch, _DATE_LESS_REGISTER_TEXT)

    subject = _default_identity(graph, *_SUBJECT)
    assert subject.birth_year == "18 Oct 1883", (
        "the subject's own family-sheet birth data must reach the default node"
    )

    # The date-less same-named row: no birth year, only its birth place, and
    # the OTHER family's Father+Mother pair.
    dateless_row = next(
        row for row in _parse_rows(_DATE_LESS_REGISTER_TEXT)
        if row.given == "Lydia" and row.surname == "Steinmark" and row.birth_year is None
    )
    dateless_suffix = _parent_pair_suffix(dateless_row)
    assert dateless_suffix is not None, "the row's parent pair must resolve"
    assert dateless_row.birth_place is not None, "the row states a birth place"
    assert (dateless_row.father_name(), dateless_row.mother_name()) != (
        "Sterbweiderich Steinmark", "Christiana Quellenfeld",
    ), "the date-less row must name the OTHER family's parent pair, not the subject's"

    # It carries the register-parents identity: resolving that suffix lands
    # on the existing date-less node, not a fresh one and not the subject.
    dateless = graph.get_or_create_person(
        "Lydia", "Steinmark", _VARIANTS, 0, identity_suffix=dateless_suffix,
    )
    assert dateless.id != subject.id
    assert dateless.birth_year is None, "a date-less row states no birth year"
    assert dateless.birth_place is not None
    assert any(
        "Identity kept distinct" in note for note in dateless.notes
    ), "the split identity must carry the identity-kept-distinct note"

    # The same-named child is NOT a sibling of the subject, and no
    # parent-child edge attaches it to the subject either.
    assert not _has_edge(graph, subject.id, dateless.id, "sibling"), (
        "the date-less row's family must not become the subject's siblings"
    )
    assert not _has_edge(graph, subject.id, dateless.id, "parent-child")

    # ... and it stays in its own family: its parent pair are the nodes the
    # crawl stored for this register row.
    assert _directed_edge(
        graph, "parent-child", _default_identity(graph, "Wilhelm", "Steinmark"), dateless,
    ), "the register row's stated father must keep its parent-child edge"
    assert _directed_edge(
        graph, "parent-child", _default_identity(graph, "Justine", "Dornfeld"), dateless,
    ), "the register row's stated mother must keep its parent-child edge"

    # The subject's REAL sibling from the family sheet survives.
    otto = _default_identity(graph, "Otto", "Steinmark")
    assert _has_edge(graph, subject.id, otto.id, "sibling"), (
        "the family-sheet sibling must survive the date-less register row"
    )

    _assert_endpoints_resolve(graph)


# ---------------------------------------------------------------------------
# Shape B: a dated register row conflicts with the family-sheet child
# ---------------------------------------------------------------------------

def test_dated_register_conflict_splits_instead_of_attaching_to_family_sheet_child(monkeypatch):
    graph = _run_stubbed_crawl(monkeypatch, _DATED_CONFLICT_REGISTER_TEXT)

    subject = _default_identity(graph, *_SUBJECT)
    assert subject.birth_year == "18 Oct 1883"

    conflict_row = next(
        row for row in _parse_rows(_DATED_CONFLICT_REGISTER_TEXT)
        if row.given == "Lydia" and row.surname == "Steinmark"
        and row.birth_year is not None and row.birth_year != subject.birth_year
    )
    split_suffix = graph.resolve_identity_suffix(
        "Lydia", "Steinmark", _VARIANTS,
        conflict_row.birth_year, conflict_row.birth_place,
    )
    assert split_suffix is not None, (
        "a conflicting birth year must resolve to a distinct identity"
    )
    split = graph.get_or_create_person(
        "Lydia", "Steinmark", _VARIANTS, 0, identity_suffix=split_suffix,
    )

    assert split.id != subject.id, (
        "the register row must not fuse onto the family-sheet child"
    )
    assert split.birth_year == conflict_row.birth_year, (
        "the distinct node must keep the register row's own birth year"
    )
    assert split.birth_place is not None

    # No sibling edge to the family-sheet child ...
    assert not _has_edge(graph, subject.id, split.id, "sibling")

    # ... and no parent edge from the family-sheet parents to the split node:
    # the register row's own parents keep that edge instead.
    family_sheet_parents = (
        _default_identity(graph, "Sterbweiderich", "Steinmark"),
        _default_identity(graph, "Christiana", "Quellenfeld"),
    )
    for parent in family_sheet_parents:
        assert not _directed_edge(graph, "parent-child", parent, split), (
            f"{parent.display_name()} is not the register row's parent"
        )
    assert _directed_edge(
        graph, "parent-child", _default_identity(graph, "Wilhelm", "Steinmark"), split,
    )
    assert _directed_edge(
        graph, "parent-child", _default_identity(graph, "Justine", "Dornfeld"), split,
    )

    _assert_endpoints_resolve(graph)
