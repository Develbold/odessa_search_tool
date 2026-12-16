"""M088/S02 T01: end-to-end acceptance for alternate-surname searches.

A woman may be indexed under both her maiden and her married surname.  The
S01 derivation turns a ``geb.``/``verh.`` statement on a searched person
into one terminal direct search under the other surname.  This file drives
the *real* orchestrator over a stubbed transport with ONE coherent synthetic
corpus and proves, in both directions, that:

* a crawl seeded from either surname searches exactly the two names, in the
  deterministic ``[seed, alternate]`` order and nothing else;
* the documents indexed under the *other* surname are fetched and their
  facts enter the graph (``Friedrich Mueller``/``Marta Keller`` on the
  maiden side, ``Otto Weber``/``Karl Weber`` on the married side);
* the two name conventions stay TWO separate Person nodes (INV-02's
  name-only keying; this slice's reach-not-merge scope), each carrying its
  own side's facts and neither dropped (INV-03);
* ``alternate_surname_search=False`` searches only the seed and no
  cross-surname fact enters the graph.

Both directions share the same four documents, so the fixture is one
coherent corpus rather than two parallel ones.  All names and places are
synthetic pool vocabulary (INV-05); every document lives at
``example.invalid``.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import SearchHit

_LOG = logging.getLogger("test_crawl_alternate_surname_e2e")

# ---------------------------------------------------------------------------
# The one synthetic corpus (pool vocabulary only -- INV-05)
# ---------------------------------------------------------------------------

# The maiden-indexed family sheet: the woman's parents' family, with Anna
# recorded as the child. Its only surname-bearing rows are Mueller/Keller,
# so Friedrich Mueller and Marta Keller exist in the graph only if the
# maiden-surname search fetched this document.
_MAIDEN_SHEET_DOC = "https://example.invalid/anna_maiden_family.txt"
_MAIDEN_SHEET_TEXT = (
    "husband:   Mueller        Friedrich        1 Jan 1860 Arzis\n"
    "wife:      Keller         Marta            1 Jan 1862 Arzis\n"
    "children:                 Anna             1 Jan 1885 Arzis\n"
)

# The married-indexed family sheet: Anna's own marriage, with Otto Weber as
# the husband and Karl Weber as the child. Its facts exist only if the
# married-surname search fetched this document.
_MARRIED_SHEET_DOC = "https://example.invalid/anna_married_family.txt"
_MARRIED_SHEET_TEXT = (
    "husband:   Weber          Otto             1 Jan 1880 Arzis\n"
    "wife:      Weber          Anna             1 Jan 1885 Arzis\n"
    "children:                 Karl             1 Jan 1910 Arzis\n"
)

# The married narrative marker: the seed's own record states the maiden name
# with ``geb.``, which extraction's self-alias harvest records on the person
# and the S01 derivation turns into the alternate ``(Anna, Mueller)`` search.
_MARRIED_NARRATIVE_DOC = "https://example.invalid/anna_married_record.txt"
_MARRIED_NARRATIVE_TEXT = "Anna Weber, geb. Mueller, was born 1885 in Arzis.\n"

# The maiden narrative marker: the mirror statement, ``verh.`` harvesting
# the married name for a crawl seeded from Anna Mueller.
_MAIDEN_NARRATIVE_DOC = "https://example.invalid/anna_maiden_record.txt"
_MAIDEN_NARRATIVE_TEXT = "Anna Mueller, verh. Weber, was born 1885 in Arzis.\n"

_DOCUMENTS = {
    _MAIDEN_SHEET_DOC: _MAIDEN_SHEET_TEXT,
    _MARRIED_SHEET_DOC: _MARRIED_SHEET_TEXT,
    _MARRIED_NARRATIVE_DOC: _MARRIED_NARRATIVE_TEXT,
    _MAIDEN_NARRATIVE_DOC: _MAIDEN_NARRATIVE_TEXT,
}

# A name can return more than one document: the seed's own name yields both
# its narrative marker and its family sheet, so the search stub maps each
# (given, surname) to an ordered list of document URLs.
_HITS_BY_NAME: dict[tuple[str, str], list[str]] = {
    ("Anna", "Weber"): [_MARRIED_NARRATIVE_DOC, _MARRIED_SHEET_DOC],
    ("Anna", "Mueller"): [_MAIDEN_NARRATIVE_DOC, _MAIDEN_SHEET_DOC],
}


def _run(
    monkeypatch,
    tmp_path,
    *,
    given: str,
    surname: str,
    alternate_surname_search: bool = True,
    max_depth: int = 0,
) -> tuple[list[tuple[str, str]], PersonGraph]:
    """Drive one crawl with a stubbed transport and return (searches, graph)."""
    searches: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None,
    ):
        searches.append((g, s))
        return [
            SearchHit(document_url=url, snippet=_DOCUMENTS[url])
            for url in _HITS_BY_NAME.get((g, s), [])
        ]

    def fake_fetch_document(session, url, logger):
        return _DOCUMENTS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=max_depth,
        # Both directions use a seed document that also states the seed's own
        # parents (the family sheet indexed under the seed's surname).  Zero
        # generations stops the ancestors-first climb from turning this
        # acceptance crawl into a parent search; it does not touch the
        # alternate-surname seam, which enqueues the subject's own name
        # directly rather than as a relative.
        max_generations=0,
        max_requests=100,
        # Hermetic: the stub transport makes no requests, and disabling the
        # cache keeps the run off the shared on-disk cache directory.
        use_cache=False,
        contact="test@example.invalid",
        output_dir=tmp_path,
        alternate_surname_search=alternate_surname_search,
        # Orthogonal eligibility axis: the alternate-surname seam is what
        # these tests pin, so they run the documented blood-gate rollback and
        # keep their pre-gate eligibility exactly.
        blood_eligibility_gate=False,
    )
    graph = crawl.run_crawl(config, _LOG)
    return searches, graph


def _people(graph, given: str, surname: str):
    return [
        person for person in graph.people()
        if (person.primary_given, person.primary_surname) == (given, surname)
    ]


def _has_person(graph, given: str, surname: str) -> bool:
    return bool(_people(graph, given, surname))


# ---------------------------------------------------------------------------
# (a) Married -> maiden: the seed's geb. statement reaches the maiden rows
# ---------------------------------------------------------------------------


def test_married_seed_reaches_the_maiden_indexed_rows(monkeypatch, tmp_path):
    """Seeded from ``Anna Weber`` the crawl searches the maiden name second
    and that search's family sheet puts ``Friedrich Mueller`` and ``Marta
    Keller`` in the graph, alongside the married side's own facts."""
    searches, graph = _run(
        monkeypatch, tmp_path, given="Anna", surname="Weber",
    )

    # Exact-string ordered sequence: the seed, then exactly one alternate
    # search -- no third search, no fuzzy spelling.
    assert searches == [("Anna", "Weber"), ("Anna", "Mueller")]

    # Married-indexed facts (the seed's own sheet).
    assert _has_person(graph, "Otto", "Weber")
    assert _has_person(graph, "Karl", "Weber")

    # Maiden-indexed facts: only the alternate search could have fetched the
    # document that names them -- a request alone is not evidence.
    assert _has_person(graph, "Friedrich", "Mueller")
    assert _has_person(graph, "Marta", "Keller")


# ---------------------------------------------------------------------------
# (b) Maiden -> married: the mirror direction
# ---------------------------------------------------------------------------


def test_maiden_seed_reaches_the_married_indexed_rows(monkeypatch, tmp_path):
    """Seeded from ``Anna Mueller`` the crawl searches the married name
    second and that search's family sheet puts ``Otto Weber`` and ``Karl
    Weber`` in the graph, alongside the maiden side's own facts."""
    searches, graph = _run(
        monkeypatch, tmp_path, given="Anna", surname="Mueller",
    )

    assert searches == [("Anna", "Mueller"), ("Anna", "Weber")]

    # Maiden-indexed facts (the seed's own sheet).
    assert _has_person(graph, "Friedrich", "Mueller")
    assert _has_person(graph, "Marta", "Keller")

    # Married-indexed facts reached through the alternate search.
    assert _has_person(graph, "Otto", "Weber")
    assert _has_person(graph, "Karl", "Weber")


# ---------------------------------------------------------------------------
# (c) Parallel identity pin: reach, never merge (INV-02's name-only keying)
# ---------------------------------------------------------------------------


def _assert_parallel_identities(graph) -> None:
    """Both name conventions survive as two distinct nodes, each with its
    own side's facts and neither dropped (INV-03)."""
    anna_married = _people(graph, "Anna", "Weber")
    anna_maiden = _people(graph, "Anna", "Mueller")
    assert len(anna_married) == 1, [p.id for p in anna_married]
    assert len(anna_maiden) == 1, [p.id for p in anna_maiden]
    assert anna_married[0].id != anna_maiden[0].id, (
        "INV-02: two spelled identities stay two nodes -- reach, never merge"
    )

    # Each node is still present in the graph (never dropped).
    node_ids = {person.id for person in graph.people()}
    assert anna_married[0].id in node_ids
    assert anna_maiden[0].id in node_ids


def test_both_conventions_stay_two_nodes_married_seed(monkeypatch, tmp_path):
    """After the married-seeded crawl both Anna nodes exist, each with its
    own side's facts: the married node's spouse/child and the maiden node's
    parents."""
    _, graph = _run(monkeypatch, tmp_path, given="Anna", surname="Weber")

    _assert_parallel_identities(graph)
    married = _people(graph, "Anna", "Weber")[0]
    maiden = _people(graph, "Anna", "Mueller")[0]

    anna_married_id, anna_maiden_id = married.id, maiden.id
    spouse_types = {
        frozenset((a, b))
        for a, b, *_rest in _spouse_pairs(graph)
    }
    otto = _people(graph, "Otto", "Weber")[0]
    friedrich = _people(graph, "Friedrich", "Mueller")[0]
    assert frozenset((anna_married_id, otto.id)) in spouse_types
    assert "parent-child" in graph.relation_types_between(
        friedrich.id, anna_maiden_id,
    )


def test_both_conventions_stay_two_nodes_maiden_seed(monkeypatch, tmp_path):
    """The mirror: after the maiden-seeded crawl the same two nodes exist,
    with the same per-side facts, in swapped arrival order."""
    _, graph = _run(monkeypatch, tmp_path, given="Anna", surname="Mueller")

    _assert_parallel_identities(graph)
    married = _people(graph, "Anna", "Weber")[0]
    maiden = _people(graph, "Anna", "Mueller")[0]
    otto = _people(graph, "Otto", "Weber")[0]
    friedrich = _people(graph, "Friedrich", "Mueller")[0]

    spouse_types = {
        frozenset((a, b)) for a, b, *_rest in _spouse_pairs(graph)
    }
    assert frozenset((married.id, otto.id)) in spouse_types
    assert "parent-child" in graph.relation_types_between(
        friedrich.id, maiden.id,
    )


def _spouse_pairs(graph):
    return [
        (relationship.person_a, relationship.person_b)
        for relationship in graph.relationships()
        if relationship.type == "spouse"
    ]


# ---------------------------------------------------------------------------
# (d) Rollback: only the seed is searched, no cross-surname facts
# ---------------------------------------------------------------------------


def test_rollback_searches_only_the_seed_and_adds_no_cross_surname_facts(
    monkeypatch, tmp_path,
):
    """``alternate_surname_search=False`` restores the pre-feature crawl:
    one search, and the other convention's rows never enter the graph."""
    searches, graph = _run(
        monkeypatch, tmp_path,
        given="Anna", surname="Weber", alternate_surname_search=False,
    )

    assert searches == [("Anna", "Weber")]

    # The seed's own (married) facts are present...
    assert _has_person(graph, "Otto", "Weber")
    assert _has_person(graph, "Karl", "Weber")
    # ...and no maiden-indexed fact arrived.
    assert not _has_person(graph, "Friedrich", "Mueller")
    assert not _has_person(graph, "Marta", "Keller")
    assert not _people(graph, "Anna", "Mueller")


def test_rollback_mirror_direction_adds_no_married_surname_facts(
    monkeypatch, tmp_path,
):
    """The mirror rollback: seeded from the maiden name with the feature off,
    the married-side rows never enter the graph."""
    searches, graph = _run(
        monkeypatch, tmp_path,
        given="Anna", surname="Mueller", alternate_surname_search=False,
    )

    assert searches == [("Anna", "Mueller")]

    assert _has_person(graph, "Friedrich", "Mueller")
    assert _has_person(graph, "Marta", "Keller")
    assert not _has_person(graph, "Otto", "Weber")
    assert not _has_person(graph, "Karl", "Weber")
    assert not _people(graph, "Anna", "Weber")

def test_gate_refuses_and_retains_the_alternate_surname_enqueue(monkeypatch, tmp_path):
    """The M088 x gate interplay (review required change 4, contract
    resolution): under the DEFAULT-ON blood-eligibility gate the
    alternate-surname terminal subject is refused and retained — the identity
    index is write-once under the primary surname, so the geb. alternate
    enqueue resolves to no Person and the pop-time gate does not admit an
    unresolvable name, where the pre-gate queue served the name through the
    unconnected tier.  The residual is the documented one (SPEC section 3
    residual paragraph, README's --no-alternate-surname-search row): the
    refusal is the INV-03 shape (retained entry, recorded name), never a
    dropped search, and it counts in the scope artefact's
    ``excluded_candidates``; the rollback ``--no-blood-eligibility-gate``
    restores the pre-gate serving exactly (the file's other tests)."""
    searches: list[tuple[str, str]] = []
    json_import = __import__("json", fromlist=["json"])

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None,
    ):
        searches.append((g, s))
        return [
            SearchHit(document_url=url, snippet=_DOCUMENTS[url])
            for url in _HITS_BY_NAME.get((g, s), [])
        ]

    def fake_fetch_document(session, url, logger):
        return _DOCUMENTS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Anna",
        surname="Weber",
        max_tree_search_depth=0,
        max_generations=0,
        max_requests=100,
        use_cache=False,
        contact="test@example.invalid",
        output_dir=tmp_path,
        # The gate stays DEFAULT-ON: this test pins the interplay, and the
        # alternate seam stays on (default) to show its enqueue is what is
        # refused.
    )
    graph = crawl.run_crawl(config, _LOG)
    assert searches == [("Anna", "Weber")], (
        "under the gate only the seed is searched: the alternate-surname "
        "enqueue resolves to no Person and is refused at the pop"
    )
    assert _has_person(graph, "Anna", "Weber")
    assert not _has_person(graph, "Anna", "Mueller"), (
        "the refused alternate never reaches a search that would record the "
        "maiden-indexed rows"
    )
    summary = json_import.loads(
        (tmp_path / "Weber_Anna_scope_summary.json").read_text(encoding="utf-8")
    )
    assert summary["gate_scope"] == "gated"
    assert summary["excluded_candidates"] == 1, (
        "the sticky refused-name accumulator records the alternate enqueue"
    )
