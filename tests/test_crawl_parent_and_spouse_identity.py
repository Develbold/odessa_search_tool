"""M050/S04 T03: crawl-level parent-cell and spouse identity regressions.

T01 made register parent-cell matching exact-normalized-first and tagged
every couple only the variant-table fallback yields (``parent_match_mode``
``"variant"``, ``co_parent_name`` set). T02 added the crawl seam that
consumes the tag (admit only when the graph corroborates the couple) and
pinned the family-sheet spouse endpoint to the row's own birth data. This
suite proves the same two shapes through the REAL ``run_crawl`` orchestrator
with stubbed transport -- every assertion is graph-level (Person nodes and
relationship edges), never a mocked internal.

Shapes:

* Parent variant, uncorroborated.  The subject ``Christiana Dornfeld`` has
  no exact-spelling cell in the register, whose mother column is
  ``Dornfeld, Christine``.  Nothing records that couple, so the spelling
  guess is withheld: no spouse edge to the row's father, no parent-child
  edge to the row's children, and every Person node kept -- the refusal is
  recorded on the DEBUG candidate ledger only, with no warning-shaped person
  note (M050/S05 T01).
* Parent variant, corroborated.  The same register, but the subject's
  search also returns a family sheet that records the couple by the exact
  ``Christiana`` spelling first.  The recorded spouse pair corroborates the
  variant cells, so the spouse and child edges attach.
* Same-name spouse.  A family sheet states ``Andreas Sonnenwald`` born
  1887 married to ``Amalie``; a same-named Andreas child born 1922 already
  exists (the default identity).  The spouse edge must land on the 1887
  identity, never on the 1922 child, and the 1922 node keeps its own birth
  data.

Every document is an inline fixture and every name is drawn from the
committed synthetic pool (``scripts/scan_personal_data.py``); no real
personal data is carried (INV-05).  All transport is stubbed and the
on-disk cache is disabled, so the suite stays offline and fast.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Person, SearchHit
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_crawl_parent_and_spouse_identity")

_URL_REGISTER = "https://example.invalid/dornfeld-birth-register.txt"
_URL_COUPLE_SHEET = "https://example.invalid/dornfeld-couple-sheet.txt"
_URL_SONNENWALD_FAMILY = "https://example.invalid/sonnenwald-family-sheet.txt"
_URL_SONNENWALD_MARRIAGE = "https://example.invalid/sonnenwald-marriage-sheet.txt"

# The register states every mother cell as the "Christine" spelling: no
# exact cell exists for a subject named "Christiana", so the variant
# fallback is the only path to the couple (T01).  The six data rows are
# deliberate: ``registers._parse_rows`` refuses a table with fewer than
# ``_MIN_DATA_ROWS`` (5) data rows as not provably columnar, so trimming
# this fixture silently disables the whole register path.
_BIRTH_REGISTER = """Neu Arcis Birth Records, 1880-1910 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia             18 Oct 1883 Neu Arcis     Sterbweiderich       Dornfeld, Christine     2766533/1 14
Steinmark, Magdalene         18 Jan 1908 Neu Arcis     Sterbweiderich       Dornfeld, Christine     2766533/1 16
Steinmark, Heinrich           5 Apr 1902 Neu Arcis     Sterbweiderich       Dornfeld, Christine     2766533/1 17
Kessler, Magdalene           15 Jul 1860 Arzis         Sterbweiderich       Weber, Christina        2766533/1 18
Dornfeld, Jakob              28 Dec 1861 Neu Arcis     Johann          Quellmoor, Eva          2766532/1 109
Tannberg, Alexander           9 Dec 1904 Arzis         Georg           Kienholz, Katharina     2766533/1 19
"""

# The same couple recorded by the mother's EXACT spelling, so the graph
# knows Christiana + Sterbweiderich are married before the register is read.
_COUPLE_SHEET = (
    "Family Sheet\n"
    "\n"
    "husband:  Steinmark  Sterbweiderich   1 Jan 1855 Arzis\n"
    "wife:     Dornfeld   Christiana  1 Jan 1858 Arzis\n"
)

_CHILDREN = {"Lydia", "Magdalene", "Heinrich"}

_VARIANT_SUBJECT = ("Christiana", "Dornfeld")
_COUPLE_SUBJECT = ("Christiana", "Dornfeld")

# Same-name spouse shape.  The family sheet records Amalie as a child of
# Michael + Marta alongside her brother Andreas b. 1922, so the default
# "Andreas Sonnenwald" node carries 1922.  A second sheet then states
# Andreas b. 1887 married to Amalie: the 1922 identity must not take that
# spouse edge.
_SONNENWALD_SUBJECT = ("Amalie", "Sonnenwald")
_SONNENWALD_FAMILY = (
    "Family Sheet\n"
    "\n"
    "husband:  Sonnenwald  Michael  1 Jan 1870 Arzis\n"
    "wife:     Moosbeck    Marta    1 Jan 1872 Arzis\n"
    "children:              Amalie   1 Jan 1890 Arzis\n"
    "                       Andreas  1 Jan 1922 Arzis\n"
)
_SONNENWALD_MARRIAGE = (
    "Family Sheet\n"
    "\n"
    "husband:  Sonnenwald  Andreas   1 Jan 1887 Arzis\n"
    "wife:     Sonnenwald  Amalie    1 Jan 1890 Arzis\n"
)


# ---------------------------------------------------------------------------
# Harness: the real orchestrator over stubbed transport
# ---------------------------------------------------------------------------

def _run_stubbed_crawl(
    monkeypatch, subject: tuple[str, str], documents: list[tuple[str, str]],
) -> PersonGraph:
    """Drive ``run_crawl`` offline.

    Only the root subject returns hits (the documents, in order); every
    discovered relative finds nothing, so the run reaches exactly the
    (subject, document) pairs this task is about.  ``use_cache=False`` keeps
    the shared on-disk cache out of the test.
    """
    text_by_url = dict(documents)

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == subject:
            return [
                SearchHit(document_url=url, snippet=text)
                for url, text in documents
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return text_by_url.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=subject[0],
        surname=subject[1],
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
        use_cache=False,
    )
    return crawl.run_crawl(config, _LOG)


# ---------------------------------------------------------------------------
# Graph-level assertions
# ---------------------------------------------------------------------------

def _has_edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str) -> bool:
    return any(
        rel.type == rel_type and {rel.person_a, rel.person_b} == {a_id, b_id}
        for rel in graph.relationships()
    )


def _people_named(graph: PersonGraph, given: str, surname: str) -> list[Person]:
    return [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]


def _default_identity(graph: PersonGraph, given: str, surname: str) -> Person:
    return graph.get_or_create_person(given, surname, _VARIANTS, 0)


def _is_child_of(graph: PersonGraph, parent: Person, child: Person) -> bool:
    return any(
        rel.type == "parent-child"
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
# Shape 1: variant-only parent cell -> withheld
# ---------------------------------------------------------------------------

def test_variant_only_parent_cell_is_withheld_at_crawl_level(monkeypatch):
    graph = _run_stubbed_crawl(
        monkeypatch, _VARIANT_SUBJECT, [(_URL_REGISTER, _BIRTH_REGISTER)],
    )

    subject = _default_identity(graph, *_VARIANT_SUBJECT)
    assert subject.primary_given == "Christiana"

    # The spelling guess never becomes an edge ...
    for person in graph.people():
        if person.id == subject.id:
            continue
        assert not _has_edge(graph, subject.id, person.id, "spouse"), (
            "a variant-only mother cell must not marry the subject to the row's father"
        )
    for child in graph.people():
        assert not _is_child_of(graph, subject, child), (
            "a variant-only mother cell must not hand the register's children "
            "to the subject"
        )

    # ... but INV-03 keeps every node: the subject and the row's children.
    assert graph.get_person(subject.id) is subject
    children = [
        p for p in graph.people()
        if p.primary_surname == "Steinmark" and p.primary_given in _CHILDREN
    ]
    assert {p.primary_given for p in children} == _CHILDREN, (
        "each withheld child keeps its Person node"
    )

    # M050/S05 T01: the refusal is a candidate-ledger decision only -- a
    # never-admitted candidate leaves no relationship warning note on either
    # endpoint.
    assert not any("Not linked as" in note for note in subject.notes), (
        "an identity-withheld candidate must not leave a warning note on the subject"
    )
    for child in children:
        assert not any("Not linked as" in note for note in child.notes), (
            "an identity-withheld candidate must not leave a warning note on the child"
        )

    _assert_endpoints_resolve(graph)


# ---------------------------------------------------------------------------
# Shape 2: variant parent cell corroborated by a recorded spouse pair -> admitted
# ---------------------------------------------------------------------------

def test_variant_parent_cell_is_admitted_when_the_couple_is_recorded(monkeypatch):
    graph = _run_stubbed_crawl(
        monkeypatch,
        _COUPLE_SUBJECT,
        [(_URL_COUPLE_SHEET, _COUPLE_SHEET), (_URL_REGISTER, _BIRTH_REGISTER)],
    )

    subject = _default_identity(graph, *_COUPLE_SUBJECT)
    Sterbweiderich = next(
        p for p in graph.people()
        if p.primary_given == "Sterbweiderich" and p.primary_surname == "Steinmark"
    )
    assert _has_edge(graph, subject.id, Sterbweiderich.id, "spouse"), (
        "the exact-spelling family sheet must record the couple first"
    )

    children = [
        p for p in graph.people()
        if p.primary_surname == "Steinmark" and p.primary_given in _CHILDREN
    ]
    assert {p.primary_given for p in children} == _CHILDREN
    for child in children:
        assert _is_child_of(graph, subject, child), (
            "a corroborated variant parent keeps attaching the register's children"
        )

    assert not any(
        "name-variant spelling" in note for note in subject.notes
    ), "the corroborated cells are admitted, never noted as withheld"

    _assert_endpoints_resolve(graph)


# ---------------------------------------------------------------------------
# Shape 3: same-name spouse lands on its own birth-year identity
# ---------------------------------------------------------------------------

def test_same_name_spouse_lands_on_the_1887_identity_not_the_1922_child(monkeypatch):
    graph = _run_stubbed_crawl(
        monkeypatch,
        _SONNENWALD_SUBJECT,
        [
            (_URL_SONNENWALD_FAMILY, _SONNENWALD_FAMILY),
            (_URL_SONNENWALD_MARRIAGE, _SONNENWALD_MARRIAGE),
        ],
    )

    subject = _default_identity(graph, *_SONNENWALD_SUBJECT)
    andreas_nodes = _people_named(graph, "Andreas", "Sonnenwald")
    assert len(andreas_nodes) == 2, (
        "the conflicting 1887 spouse row must mint its own Andreas identity"
    )
    by_year = {p.birth_year: p for p in andreas_nodes}
    assert "1 Jan 1922" in by_year, "the child keeps its own birth year"
    assert "1 Jan 1887" in by_year, "the spouse row's birth year lands on its own node"

    child_1922 = by_year["1 Jan 1922"]
    husband_1887 = by_year["1 Jan 1887"]

    # The 1922 node is the family's CHILD; the 1887 node is the spouse row's
    # separate identity, so the two roles never fuse.
    michael = next(
        p for p in graph.people()
        if p.primary_given == "Michael" and p.primary_surname == "Sonnenwald"
    )
    assert _is_child_of(graph, michael, child_1922), (
        "the 1922 Andreas must stay the family sheet's child"
    )
    assert not _is_child_of(graph, michael, husband_1887), (
        "the 1887 spouse row's identity must not also become a child of the family"
    )

    assert _has_edge(graph, subject.id, husband_1887.id, "spouse"), (
        "the spouse edge must attach to the 1887 identity"
    )
    assert not _has_edge(graph, subject.id, child_1922.id, "spouse"), (
        "the spouse edge must never attach to the same-named 1922 child"
    )
    assert child_1922.birth_year == "1 Jan 1922", (
        "the 1922 node keeps its own birth data"
    )
    assert husband_1887.birth_year == "1 Jan 1887"

    _assert_endpoints_resolve(graph)
