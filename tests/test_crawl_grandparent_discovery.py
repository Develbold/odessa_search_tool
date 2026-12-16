"""R089 (M042/S06): a person reachable only through a parent-cell row is
searched within an explicit, measured bound, so the children recorded on
their own family sheet are not silently absent from the export.

The measured defect
-------------------
A person who appears in the cached corpus *only* as a parent cell -- a
family-sheet ``father:``/``mother:`` row or a register Father/Mother column
-- is created as a person and linked by one edge, but is enqueued at
``depth + 1`` for their own search.  With ``--max-tree-search-depth 1`` a
person first discovered while a *relative's* document is processed (depth
1) lands at hop 2, fails the ordinary hop gate, and is never searched.  The
grandparent is in the graph; the children on the grandparent's own family
sheet never are.  This is the live reproduction recorded in the operator
scratchpad on 2026-11-08 (R089 notes).

The bounded mechanism
---------------------
``CrawlConfig.search_discovered_parents`` (CLI
``--search-discovered-parents``) grants that ONE discovery class -- the
parent side of a ``ParentChildFact`` -- up to N extra relationship hops
beyond ``--max-tree-search-depth``.  The ordinary ``--max-generations``
bound still applies, the request budget (INV-04) still applies, and no
other relationship class is touched.  Default is 1 (the measured gap); 0
restores the pre-M042/S06 eligibility exactly, which is both the rollback
switch and the non-vacuous control below.

Boundary note (why the literal two-sheet shape is not the failing one)
----------------------------------------------------------------------
A grandparent named on the *subject's own* family sheet is discovered at
depth 0 and therefore enqueued at hop 1, which passes ``--max-tree-search-
depth 1`` even before this change -- pinned as
``test_grandparent_on_the_subjects_own_sheet_was_already_searchable``.  The
gap only opens when the parent cell is read on a document processed at
depth 1 (the relative's own register/family sheet), i.e. a grandparent of
a *searched relative* (a parent-in-law) or a second-generation grandparent.
The fixture below is that measured shape.

INV-05: every name is drawn from SYNTHETIC_POOL (scripts/scan_personal_data.py);
no real personal data.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import cli, crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

# ---------------------------------------------------------------------------
# Synthetic fixture: Otto Brenner (root) x Anna Weber; Anna's father Wilhelm
# appears only as a register Father cell; Wilhelm's own family sheet names
# his children (Anna, Konrad, Emma) and is reachable only by searching him.
# ---------------------------------------------------------------------------

_URL_SELF = "https://example.invalid/otto_family.txt"
_TEXT_SELF = (
    "husband:   Brenner        Otto             1 Jan 1890 Arzis\n"
    "wife:      Weber          Anna             1 Jan 1892 Arzis\n"
    "children:                 Karl             1 Jan 1920 Arzis\n"
)

# REG-FM column geometry (verbatim from tests/test_registers.py's _DOC
# layout; _MIN_DATA_ROWS data rows are required for the parser to accept
# the document, hence the filler rows).
_HEADER = (
    "Last, First                   Date   Year Place         "
    "Father          Mother                   Film/It   Pge"
)
_COLUMNS = ((0, 30), (30, 7), (37, 5), (42, 14), (56, 16), (72, 25), (97, 12))

_URL_INLAW_REGISTER = "https://example.invalid/arcis_register.txt"


def _row(name, day_month, year, place, father, mother, film_page="2766533/1 14"):
    """One REG-FM data row, left-aligned to the header's own column starts."""
    cells = (name, day_month, year, place, father, mother, film_page)
    out = ""
    for (start, width), cell in zip(_COLUMNS, cells):
        assert len(out) == start, (out, start)
        out += cell.ljust(width)
    return out.rstrip()


def _register(*rows):
    return (
        "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n\n"
        + _HEADER + "\n" + "\n".join(rows) + "\n"
    )


# Anna's own birth row names her father (Wilhelm) and mother (Martha) as
# parent cells only -- Wilhelm's surname is inferred from the family
# surname, so he exists in the corpus ONLY as a Father cell.
_TEXT_INLAW_REGISTER = _register(
    _row("Weber, Anna", "1 Jan", "1892", "Arzis", "Wilhelm", "Fischer, Martha"),
    _row("Weber, Konrad", "1 Jan", "1895", "Arzis", "Wilhelm", "Fischer, Martha"),
    _row("Achterberg, Jakob", "7 May", "1835", "Arzis", "Jakob", "Ehrenfels, Justine", "2766532/1 8"),
    _row("Dornfeld, Jakob", "28 Dec", "1861", "Arzis", "Johann", "Quellmoor, Eva", "2766532/1 109"),
    _row("Quellenfeld, Christiana", "23 Jun", "1881", "Arzis", "Peter", "Adler, Berta"),
)

# Wilhelm's own family sheet -- fetched only if Wilhelm is searched. Its
# children include Emma, who appears nowhere else.
_URL_GRANDPARENT = "https://example.invalid/wilhelm_family.txt"
_TEXT_GRANDPARENT = (
    "husband:   Weber          Wilhelm          1 Jan 1860 Arzis\n"
    "wife:      Fischer        Martha           1 Jan 1862 Arzis\n"
    "children:                 Anna             1 Jan 1892 Arzis\n"
    "children:                 Konrad           1 Jan 1895 Arzis\n"
    "children:                 Emma             1 Jan 1898 Arzis\n"
)

# A deep parent-cell-only chain used by the budget-bound control: Anna's
# register names Wilhelm/Martha, Wilhelm's register names Georg/Sabine, and
# each grandparent has an own family sheet with one unique child.
_URL_WILHELM_REGISTER = "https://example.invalid/wilhelm_register.txt"
_TEXT_WILHELM_REGISTER = _register(
    _row("Weber, Wilhelm", "1 Jan", "1860", "Arzis", "Georg", "Fischer, Sabine"),
    _row("Achterberg, Jakob", "7 May", "1835", "Arzis", "Jakob", "Ehrenfels, Justine", "2766532/1 8"),
    _row("Dornfeld, Jakob", "28 Dec", "1861", "Arzis", "Johann", "Quellmoor, Eva", "2766532/1 109"),
    _row("Quellenfeld, Christiana", "23 Jun", "1881", "Arzis", "Peter", "Adler, Berta"),
    _row("Adler, Berta", "4 Apr", "1855", "Arzis", "Adam", "Vogt, Lina"),
)
_URL_GEORG = "https://example.invalid/georg_family.txt"
_TEXT_GEORG = (
    "husband:   Weber          Georg            1 Jan 1830 Arzis\n"
    "wife:      Fischer        Sabine           1 Jan 1832 Arzis\n"
    "children:                 Wilhelm          1 Jan 1860 Arzis\n"
    "children:                 Heinrich         1 Jan 1863 Arzis\n"
)


def _stubs(monkeypatch, docs: dict[str, str], hits: dict[tuple[str, str], list[str]]):
    """Wire the crawl's three transport seams to the given fixture.

    ``hits`` maps a searched (given, surname) to the document URLs its
    search returns; ``docs`` maps URL -> text. Returns the recorded search
    call list (populated as the crawl runs)."""
    search_calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        search_calls.append((given, surname))
        return [
            SearchHit(document_url=url, snippet=docs[url])
            for url in hits.get((given, surname), [])
        ]

    def fake_fetch(session, url, logger):
        return docs.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)
    return search_calls


def _config(**overrides) -> CrawlConfig:
    base = dict(
        given_name="Otto",
        surname="Brenner",
        max_tree_search_depth=1,
        max_requests=100,
        contact="test@example.invalid",
    )
    base.update(overrides)
    return CrawlConfig(**base)


def _people_by_given(graph) -> set[str]:
    return {person.primary_given for person in graph.people()}


def _children_of(graph, given: str, surname: str) -> set[tuple[str, str]]:
    """Endpoint names of every parent-child edge whose parent is the named
    person (assertions are on edge endpoint sets, never bare node counts)."""
    people = {person.id: person for person in graph.people()}
    matches = [p for p in people.values() if (p.primary_given, p.primary_surname) == (given, surname)]
    result: set[tuple[str, str]] = set()
    for parent in matches:
        for child_id in graph.children_of(parent.id):
            child = people[child_id]
            result.add((child.primary_given, child.primary_surname))
    return result


@pytest.fixture
def inlaw_corpus(monkeypatch):
    return _stubs(
        monkeypatch,
        {
            _URL_SELF: _TEXT_SELF,
            _URL_INLAW_REGISTER: _TEXT_INLAW_REGISTER,
            _URL_GRANDPARENT: _TEXT_GRANDPARENT,
        },
        {
            ("Otto", "Brenner"): [_URL_SELF],
            ("Anna", "Weber"): [_URL_INLAW_REGISTER],
            ("Wilhelm", "Weber"): [_URL_GRANDPARENT],
        },
    )


# ---------------------------------------------------------------------------
# The reproduction: the fix (default bound) finds the missing children.
# ---------------------------------------------------------------------------


def test_parent_cell_discovered_grandparent_is_searched_and_children_appear(inlaw_corpus):
    graph = crawl.run_crawl(_config(), logging.getLogger("test_gp_fix"))

    calls = set(inlaw_corpus)
    assert ("Wilhelm", "Weber") in calls, (
        "the grandfather discovered only as a register Father cell must be searched"
    )
    assert ("Martha", "Fischer") in calls, (
        "the grandmother discovered only as a register Mother cell must be searched too"
    )

    assert "Emma" in _people_by_given(graph), (
        "Emma is recorded only on Wilhelm's own family sheet; the search must reach it"
    )
    # The parent-child edges land on the grandparent's own sheet as well.
    assert ("Anna", "Weber") in _children_of(graph, "Wilhelm", "Weber")
    assert ("Emma", "Weber") in _children_of(graph, "Wilhelm", "Weber")


# ---------------------------------------------------------------------------
# Non-vacuous control: the pre-M042/S06 expectation, reproduced explicitly.
# ---------------------------------------------------------------------------


def test_control_without_the_discovered_parent_bound_reproduces_the_miss(inlaw_corpus):
    """``search_discovered_parents=0`` is the documented rollback switch and
    the pre-fix expectation: the same fixture loses the grandparent's own
    family sheet exactly as measured in the live reproduction."""
    graph = crawl.run_crawl(
        _config(search_discovered_parents=0), logging.getLogger("test_gp_control"),
    )

    calls = set(inlaw_corpus)
    assert ("Wilhelm", "Weber") not in calls
    assert ("Martha", "Fischer") not in calls

    # INV-03 shape: the person still exists and is connected by an edge --
    # only their own search (and the children it would have found) is missing.
    assert "Wilhelm" in _people_by_given(graph)
    assert ("Anna", "Weber") in _children_of(graph, "Wilhelm", "Weber")
    assert "Emma" not in _people_by_given(graph), (
        "the control must reproduce the miss, or the fix test proves nothing"
    )


# ---------------------------------------------------------------------------
# Boundary: the literal two-sheet shape was already searchable.
# ---------------------------------------------------------------------------


def test_grandparent_on_the_subjects_own_sheet_was_already_searchable(monkeypatch):
    """A grandparent named on the ROOT's own family sheet is discovered at
    depth 0 and enqueued at hop 1, which passes ``--max-tree-search-depth
    1`` even with the bound switched off. Documents the boundary of the
    defect (and why the failing shape needs a relative's document)."""
    url_own = "https://example.invalid/own_parents.txt"
    text_own = (
        "husband:   Brenner        Friedrich        1 Jan 1860 Arzis\n"
        "wife:      Keller         Marta            1 Jan 1862 Arzis\n"
        "children:                 Otto             1 Jan 1890 Arzis\n"
        "father:    Brenner        Wilhelm          1 Jan 1835 Arzis\n"
        "mother:    Fischer        Martha           1 Jan 1837 Arzis\n"
    )
    calls = _stubs(
        monkeypatch,
        {url_own: text_own},
        {("Otto", "Brenner"): [url_own]},
    )
    crawl.run_crawl(_config(search_discovered_parents=0), logging.getLogger("test_gp_boundary"))
    assert ("Wilhelm", "Brenner") in set(calls)


# ---------------------------------------------------------------------------
# Q5/Q6/Q7: the bound cannot run away.
# ---------------------------------------------------------------------------


def test_budget_bound_control_the_parent_cell_chain_stops_after_one_extra_hop(monkeypatch):
    """The allowance is exactly one hop deep, not an open ancestor climb:
    with ``max_tree_search_depth=1`` + ``search_discovered_parents=1`` the
    grandparent (hop 2) is searched, while the great-grandparent (hop 3)
    is discovered but never searched -- bounded by both the extra-hop
    allowance and the ordinary hop gate."""
    calls = _stubs(
        monkeypatch,
        {
            _URL_SELF: _TEXT_SELF,
            _URL_INLAW_REGISTER: _TEXT_INLAW_REGISTER,
            _URL_GRANDPARENT: _TEXT_GRANDPARENT,
            _URL_WILHELM_REGISTER: _TEXT_WILHELM_REGISTER,
            _URL_GEORG: _TEXT_GEORG,
        },
        {
            ("Otto", "Brenner"): [_URL_SELF],
            ("Anna", "Weber"): [_URL_INLAW_REGISTER],
            ("Wilhelm", "Weber"): [_URL_GRANDPARENT, _URL_WILHELM_REGISTER],
            ("Georg", "Weber"): [_URL_GEORG],
        },
    )
    graph = crawl.run_crawl(_config(), logging.getLogger("test_gp_bound"))

    searched = set(calls)
    # hop 2: Wilhelm/Martha are the one extra parent-cell hop beyond the gate.
    assert ("Wilhelm", "Weber") in searched
    assert ("Martha", "Fischer") in searched
    # hop 3: Georg/Sabine are discovered on Wilhelm's own register but are
    # beyond the allowance -- discovered, never searched.
    assert "Georg" in _people_by_given(graph), "Georg must be recorded from Wilhelm's register"
    assert ("Georg", "Weber") not in searched
    assert ("Sabine", "Fischer") not in searched
    assert "Heinrich" not in _people_by_given(graph), (
        "Georg's own family sheet must not be reached"
    )


def test_higher_allowance_reaches_the_next_parent_cell_hop(monkeypatch):
    """The bound is configurable, not hard-coded: raising it to 2 searches
    the next parent-cell generation (Georg), which proves the knob is the
    mechanism rather than an accidental side effect.

    The gate is off here on purpose: Georg is the affinal person's
    grandparent, which the M093 blood-affinal ring deliberately stops short
    of (the in-law-parent clause reaches only the affinal person's own
    parents).  This test isolates the orthogonal ``search_discovered_parents``
    eligibility knob from the gate, using the documented field rollback.
    """
    calls = _stubs(
        monkeypatch,
        {
            _URL_SELF: _TEXT_SELF,
            _URL_INLAW_REGISTER: _TEXT_INLAW_REGISTER,
            _URL_GRANDPARENT: _TEXT_GRANDPARENT,
            _URL_WILHELM_REGISTER: _TEXT_WILHELM_REGISTER,
            _URL_GEORG: _TEXT_GEORG,
        },
        {
            ("Otto", "Brenner"): [_URL_SELF],
            ("Anna", "Weber"): [_URL_INLAW_REGISTER],
            ("Wilhelm", "Weber"): [_URL_GRANDPARENT, _URL_WILHELM_REGISTER],
            ("Georg", "Weber"): [_URL_GEORG],
        },
    )
    graph = crawl.run_crawl(
        _config(search_discovered_parents=2, blood_eligibility_gate=False),
        logging.getLogger("test_gp_deeper"),
    )
    assert ("Georg", "Weber") in set(calls)
    assert "Heinrich" in _people_by_given(graph)


def test_only_the_parent_side_of_a_parent_child_fact_gets_the_allowance():
    """Unit pin on the gate: the extra-hop allowance is a discovery-class
    exemption, so it must not widen the hop gate for any other relation."""
    from odessa_tool.graph import PersonGraph

    graph = PersonGraph()
    config = _config(max_tree_search_depth=1, search_discovered_parents=1)

    # At the boundary, the parent-cell class passes and the ordinary class
    # does not -- and switching the knob off restores the ordinary gate.
    assert crawl._hop_gate_allows(
        config, graph, "p1", depth=1, parent_cell_discovered=True,
    )
    assert not crawl._hop_gate_allows(config, graph, "p1", depth=1)
    assert not crawl._hop_gate_allows(
        _config(max_tree_search_depth=1, search_discovered_parents=0),
        graph, "p1", depth=1, parent_cell_discovered=True,
    )
    # One hop beyond the allowance still fails for the class.
    assert not crawl._hop_gate_allows(
        config, graph, "p1", depth=2, parent_cell_discovered=True,
    )


# ---------------------------------------------------------------------------
# CLI surface (the knob is explicit, not a hidden default).
# ---------------------------------------------------------------------------


def test_cli_exposes_the_discovered_parents_bound():
    parser = cli.build_arg_parser()
    args = parser.parse_args(["--given", "Otto", "--surname", "Brenner"])
    assert args.search_discovered_parents == 1
    args = parser.parse_args([
        "--given", "Otto", "--surname", "Brenner",
        "--search-discovered-parents", "0",
    ])
    assert args.search_discovered_parents == 0


def test_cli_rejects_a_negative_discovered_parents_bound():
    """A negative allowance has no meaning and must not silently tighten
    the ordinary hop gate; ``cli.main`` refuses it before any crawl work."""
    with pytest.raises(SystemExit) as excinfo:
        cli.main([
            "--given", "Otto", "--surname", "Brenner",
            "--contact", "test@example.invalid",
            "--search-discovered-parents=-1",
        ])
    assert excinfo.value.code == 2
