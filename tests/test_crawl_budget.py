"""Crawl-level engine batteries: the request-budget softness (INV-04) and
the D050c same-sex spouse-edge guard, both through the real orchestrator
(stub transport) and the process_search_hit seam.

All names are SYNTHETIC_POOL names (INV-05)."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.http_client import RequestBudgetExceeded
from odessa_tool.models import SearchHit

_DOC_URL = "https://example.invalid/otto_family.txt"
_TEXT = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)


def test_run_crawl_finishes_current_persons_search_before_stopping_on_budget(monkeypatch):
    search_calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        if (given, surname) == ("Otto", "Weber"):
            # Simulate the budget having just run out mid-search: the
            # first attempt fails, and only succeeds once crawl.py has
            # set allow_over_budget after catching the exception.
            if not session.allow_over_budget:
                raise RequestBudgetExceeded("budget exhausted mid-search")
            return [SearchHit(document_url=_DOC_URL, snippet=_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _TEXT if url == _DOC_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=2,
        max_requests=1,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_budget")
    graph = crawl.run_crawl(config, logger)

    # Otto's own search was retried and completed despite the budget
    # having already run out -- his family was fully discovered.
    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Anna" in people_by_given
    assert "Karl" in people_by_given

    # But no new person's search started after Otto: Anna and Karl were
    # both discovered/enqueued, yet neither was ever searched themselves
    # (Otto himself is searched twice -- the failed attempt, then the
    # retry that completes once allow_over_budget is set).
    assert set(search_calls) == {("Otto", "Weber")}

# ----------------------------------------------------------------------
# D050c: the same-sex spouse-edge guard (finding 21 Class 1c)
# ----------------------------------------------------------------------

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

_SEAM_LOGGER = logging.getLogger("test_crawl_budget_seam")
_SEAM_LOGGER.addHandler(logging.NullHandler())

# Doc A: the subject Otto Weber appears on a husband: row, so the visited
# identity records sex M from the row label.
_SHEET_HUSBAND = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)

# Doc B: the SAME subject name sits on a wife: row of another couple, with
# a marriage remark so the couple's MarriageFact is emitted. The row label
# records the row's own role sex (F) on the wife-row fact, but Otto's
# identity already carries the recorded M from doc A (first-seen wins), so
# the MarriageFact resolves to two recorded-M people and the spouse
# candidate resolves the same way -- both D050c paths.
_SHEET_WIFE_ROW = (
    "husband:   Woltdammmann        Jakob            1 Jan 1898 Tarutino\n"
    "wife:      Weber           Otto             1 Jan 1900 Arzis   m. 3 Jun 1921 in Tarutino\n"
)

# The prose variant of the incident (finding 21's en_wife_of matches): the
# subject named as somebody's wife in prose.
_PROSE_WIFE_OF = (
    "Otto Weber, wife of Jakob Woltdammmann, appears in the 1930 Arzis list.\n"
)


def _visit(graph, given, surname, text, url, table, depth=0):
    person = graph.get_or_create_person(given, surname, table, depth)
    crawl.process_search_hit(
        graph, person, given, surname, text, url, depth,
        None, table, _SEAM_LOGGER, queue=None,
    )
    return person


def _spouse_edges_between(graph, id_a, id_b):
    return [
        r for r in graph.relationships()
        if r.type == "spouse" and {r.person_a, r.person_b} == {id_a, id_b}
    ]


def test_same_sex_spouse_edge_and_marriage_are_withheld_with_notes():
    table = load_variant_table()
    graph = PersonGraph()

    otto = _visit(graph, "Otto", "Weber", _SHEET_HUSBAND, "https://example.invalid/a.txt", table)
    assert otto.sex == "M"  # recorded from doc A's husband: row label

    _visit(graph, "Otto", "Weber", _SHEET_WIFE_ROW, "https://example.invalid/b.txt", table)
    people = {p.primary_given: p for p in graph.people()}
    jakob = people["Jakob"]
    assert jakob.sex == "M"  # doc B's husband: row label
    otto = graph.get_person(otto.id)

    # INV-03: both person nodes stay; only the spouse edge and the
    # marriage are withheld.
    assert _spouse_edges_between(graph, otto.id, jakob.id) == []
    assert graph.recorded_marriages() == []

    # The marriage refusal (KIND_MARRIAGE_REFUSAL shape) rides both
    # spouses, each naming the other, with the D050c reason phrase.
    refusal_reason = "both spouses carry the same recorded sex (M)"
    assert any(
        n == f"Marriage to Jakob Woltdammmann not recorded: {refusal_reason}"
        for n in otto.notes
    ), otto.notes
    assert any(
        n == f"Marriage to Otto Weber not recorded: {refusal_reason}"
        for n in jakob.notes
    ), jakob.notes

    # The spouse-edge withhold (KIND_RELATIVE_REJECTION shape) rides the
    # relative, naming the subject, with the same D050c reason phrase.
    assert any(
        n.startswith("Not linked as spouse to Otto Weber: ") and refusal_reason in n
        and "(pattern family_sheet_spouse, source https://example.invalid/b.txt)" in n
        for n in jakob.notes
    ), jakob.notes


def test_same_sex_withhold_logs_at_info_not_warning(caplog):
    """D050c: INFO-coded, deliberately distinct from the engine's WARNING
    rejections."""
    table = load_variant_table()
    graph = PersonGraph()
    with caplog.at_level(logging.INFO, logger="test_crawl_budget_seam"):
        _visit(graph, "Otto", "Weber", _SHEET_HUSBAND, "https://example.invalid/a.txt", table)
        _visit(graph, "Otto", "Weber", _SHEET_WIFE_ROW, "https://example.invalid/b.txt", table)
    records = [
        r for r in caplog.records
        if ("Not recording marriage" in r.getMessage() or "Not linking" in r.getMessage())
        and "same recorded sex" in r.getMessage()
    ]
    assert records, "the same-sex withhold must log"
    assert all(r.levelname == "INFO" for r in records)


def test_prose_wife_of_spouse_edge_is_withheld_between_two_recorded_men():
    """The finding's own shape: en_wife_of prose matches produced male-male
    spouse edges. The guard withholds the edge with the INV-03 note; the
    person node stays (never dropped). Both sides carry a RECORDED sex:
    Otto from his husband: row, Jakob from his own husband: row."""
    table = load_variant_table()
    graph = PersonGraph()
    otto = _visit(graph, "Otto", "Weber", _SHEET_HUSBAND, "https://example.invalid/a.txt", table)
    _visit(graph, "Jakob", "Woltdammmann",
           "husband:   Woltdammmann        Jakob            1 Jan 1898 Tarutino\n",
           "https://example.invalid/d.txt", table)
    _visit(graph, "Otto", "Weber", _PROSE_WIFE_OF, "https://example.invalid/c.txt", table)

    people = {p.primary_given: p for p in graph.people()}
    jakob = people["Jakob"]
    assert jakob.sex == "M"
    assert _spouse_edges_between(graph, otto.id, jakob.id) == []
    assert any(
        "Not linked as spouse to Otto Weber" in n and "same recorded sex (M)" in n
        and "pattern en_wife_of" in n and "https://example.invalid/c.txt" in n
        for n in jakob.notes
    ), jakob.notes


def test_unrecorded_sex_stays_the_ordinary_missing_data_case():
    """No same-sex pair: the spouse edge and the marriage still link, the
    ordinary missing-data path unchanged -- no guard, no note."""
    table = load_variant_table()
    graph = PersonGraph()
    otto = _visit(graph, "Otto", "Weber", _SHEET_WIFE_ROW, "https://example.invalid/b.txt", table)
    # Doc B alone: Otto's wife-row fact records sex F (his own row label),
    # Jakob's husband row records M -- different sexes, ordinary case.
    people = {p.primary_given: p for p in graph.people()}
    jakob = people["Jakob"]
    assert len(_spouse_edges_between(graph, otto.id, jakob.id)) == 1
    assert graph.recorded_marriages(), "the marriage is recorded"
    assert not any("same recorded sex" in n for n in jakob.notes)
    assert not any("not recorded" in n for n in otto.notes)


def test_guard_note_phrases_are_distinct_from_the_families_same_sex_note():
    """D050c: the guard's note phrase shares no leading phrase with
    graph.families()' two-parent same-sex HUSB/WIFE note."""
    table = load_variant_table()
    graph = PersonGraph()
    otto = _visit(graph, "Otto", "Weber", _SHEET_HUSBAND, "https://example.invalid/a.txt", table)
    _visit(graph, "Otto", "Weber", _SHEET_WIFE_ROW, "https://example.invalid/b.txt", table)
    guard_notes = [
        n for p in graph.people() for n in p.notes if "same recorded sex" in n
    ]
    assert guard_notes, "the battery must have produced the guard notes"

    # A fresh two-parent family with both parents recorded M: families()
    # emits its own same-sex slotting note.
    parent_a = graph.get_or_create_person("Gustav", "Weber", table, 1)
    graph.merge_person_attrs(parent_a.id, sex="M")
    parent_b = graph.get_or_create_person("Gustav", "Dornbrunn", table, 1)
    graph.merge_person_attrs(parent_b.id, sex="M")
    child = graph.get_or_create_person("Berta", "Weber", table, 1)
    for parent in (parent_a, parent_b):
        graph.add_relationship(Relationship(
            type="parent-child", person_a=parent.id, person_b=child.id, confidence=0.9,
            evidence=Evidence(document_url="https://example.invalid/fam.txt",
                              search_name="Berta Weber", category="", snippet_text="x",
                              pattern_name="family_sheet_parent_child_fact", note=""),
        ))
    family_notes = [
        n for group in graph.families() for n in group.notes if "same recorded sex" in n
    ]
    assert family_notes, "families() must have emitted its own same-sex note"
    for guard in guard_notes:
        for family in family_notes:
            assert guard.split(":")[0].strip() != family.split(":")[0].strip(), (
                "the guard phrase must be distinguishable from the families() phrase"
            )


# ----------------------------------------------------------------------
# ancestors-first phase-2 (M027/S02): the downward sweep has no depth /
# generation cap, so the request budget (INV-04) is its only bound.  A
# budget exhausted mid-sweep must finish the in-flight person and stop --
# never run away through the deeper descendants it would otherwise reach.
# ----------------------------------------------------------------------

_P2_NUCLEAR_URL = "https://example.invalid/p2_otto_nuclear.txt"
_P2_NUCLEAR = (
    "husband:   Brenner        Otto             1 Jan 1890 Arzis\n"
    "wife:      Weber          Anna             1 Jan 1892 Arzis\n"
    "children:                 Karl             1 Jan 1920 Arzis\n"
    "children:                 Emma             1 Jan 1922 Arzis\n"
)
_P2_PARENTS_URL = "https://example.invalid/p2_otto_parents.txt"
_P2_PARENTS = (
    "husband:   Brenner        Sterbweiderich        1 Jan 1860 Arzis\n"
    "wife:      Keller         Marta            1 Jan 1862 Arzis\n"
    "children:                 Otto             1 Jan 1890 Arzis\n"
    "children:                 August           1 Jan 1893 Arzis\n"
)
_P2_GRANDPARENTS_URL = "https://example.invalid/p2_Sterbweiderich_grandparents.txt"
_P2_GRANDPARENTS = (
    "husband:   Brenner        Wilhelm          1 Jan 1835 Arzis\n"
    "wife:      Fischer        Martha           1 Jan 1837 Arzis\n"
    "children:                 Sterbweiderich        1 Jan 1860 Arzis\n"
)
_P2_KARL_URL = "https://example.invalid/p2_karl_family.txt"
_P2_KARL = (
    "husband:   Brenner        Karl             1 Jan 1920 Arzis\n"
    "wife:      Vogt           Sophie           1 Jan 1922 Arzis\n"
    "children:                 Gustav           1 Jan 1945 Arzis\n"
)

_P2_DOCS = {
    _P2_NUCLEAR_URL: _P2_NUCLEAR,
    _P2_PARENTS_URL: _P2_PARENTS,
    _P2_GRANDPARENTS_URL: _P2_GRANDPARENTS,
    _P2_KARL_URL: _P2_KARL,
}


def test_ancestors_first_phase2_stops_at_budget_exhaustion_without_runaway(monkeypatch):
    """The phase-2 downward sweep carries no depth/generation cap, so its only
    bound is the request budget.  With the budget exhausted on the first
    phase-2 descendant (Karl, Otto's son), the crawl finishes Karl's own
    search (INV-04: finish the in-flight person) and stops -- it does not run
    away through Emma / August / Gustav.

    Names are SYNTHETIC_POOL (INV-05): Brenner/Weber/Keller/Fischer/Vogt and
    Otto/Anna/Karl/Emma/Sterbweiderich/Marta/August/Wilhelm/Martha/Sophie/Gustav.
    """
    search_calls: list[tuple[str, str]] = []

    def fake_discover(session, logger):
        return {}

    def fake_search(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        search_calls.append((given, surname))
        if (given, surname) == ("Karl", "Brenner"):
            if not session.allow_over_budget:
                raise RequestBudgetExceeded("budget exhausted in phase 2")
            return [SearchHit(document_url=_P2_KARL_URL, snippet=_P2_KARL)]
        return {
            ("Otto", "Brenner"): [
                SearchHit(document_url=_P2_NUCLEAR_URL, snippet=_P2_NUCLEAR),
                SearchHit(document_url=_P2_PARENTS_URL, snippet=_P2_PARENTS),
            ],
            ("Sterbweiderich", "Brenner"): [
                SearchHit(document_url=_P2_GRANDPARENTS_URL, snippet=_P2_GRANDPARENTS),
            ],
        }.get((given, surname), [])

    def fake_fetch(session, url, logger):
        return _P2_DOCS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    config = CrawlConfig(
        given_name="Otto",
        surname="Brenner",
        max_tree_search_depth=1,
        max_generations=5,
        max_requests=1,
        search_strategy="ancestors-first",
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_budget")
    graph = crawl.run_crawl(config, logger)

    # Karl's own search was finished (INV-04): his family is fully discovered
    # even though the budget ran out on him.
    people_by_given = {p.primary_given: p for p in graph.people()}
    assert "Gustav" in people_by_given, "Karl's family must be fully discovered"
    assert "Sophie" in people_by_given, "Karl's wife must be discovered"

    # No runaway: nothing is searched after Karl.  Karl appears twice (the
    # budget-exhausted attempt, then the retry that completes once
    # allow_over_budget is set); Emma / August / Gustav are never started.
    first_karl = search_calls.index(("Karl", "Brenner"))
    after_karl = [name for name in search_calls[first_karl + 1:] if name != ("Karl", "Brenner")]
    assert not after_karl, (
        f"the downward sweep ran away after budget exhaustion: {search_calls}"
    )
    for not_started in ("Emma", "August", "Gustav"):
        assert not any(g == not_started for g, _ in search_calls), (
            f"{not_started} must not be searched after the budget ran out: {search_calls}"
        )
