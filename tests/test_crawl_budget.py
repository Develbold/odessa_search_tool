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
    "husband:   Bergmann        Jakob            1 Jan 1898 Tarutino\n"
    "wife:      Weber           Otto             1 Jan 1900 Arzis   m. 3 Jun 1921 in Tarutino\n"
)

# The prose variant of the incident (finding 21's en_wife_of matches): the
# subject named as somebody's wife in prose.
_PROSE_WIFE_OF = (
    "Otto Weber, wife of Jakob Bergmann, appears in the 1930 Arzis list.\n"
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
        n == f"Marriage to Jakob Bergmann not recorded: {refusal_reason}"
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
    _visit(graph, "Jakob", "Bergmann",
           "husband:   Bergmann        Jakob            1 Jan 1898 Tarutino\n",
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
    "husband:   Brenner        Friedrich        1 Jan 1860 Arzis\n"
    "wife:      Keller         Marta            1 Jan 1862 Arzis\n"
    "children:                 Otto             1 Jan 1890 Arzis\n"
    "children:                 August           1 Jan 1893 Arzis\n"
)
_P2_GRANDPARENTS_URL = "https://example.invalid/p2_friedrich_grandparents.txt"
_P2_GRANDPARENTS = (
    "husband:   Brenner        Wilhelm          1 Jan 1835 Arzis\n"
    "wife:      Fischer        Martha           1 Jan 1837 Arzis\n"
    "children:                 Friedrich        1 Jan 1860 Arzis\n"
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
    Otto/Anna/Karl/Emma/Friedrich/Marta/August/Wilhelm/Martha/Sophie/Gustav.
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
            ("Friedrich", "Brenner"): [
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


# ----------------------------------------------------------------------
# M069/S02: the father/son same-surname spouse-generation withhold guard,
# through the real orchestrator (stub transport).  A bride recorded as the
# wife of a son and then as the wife of that son's father, both marriages
# dated within one year, is one register event whose groom resolved by
# name-only matching to the wrong generation -- not a second marriage.
#
# The same shape as D050c above: withhold only the union, keep every Person
# node (INV-03), log one name-free INFO ledger line, and make the refusal
# reviewable in a note on all three records (the bride, the withheld groom
# and the groom whose union already stands).  The field rollback
# (``--no-spouse-generation-conflict`` -> ``spouse_generation_conflict_guard
# = False``) restores the pre-M069 recording path exactly.
#
# INV-05: every name is drawn from SYNTHETIC_POOL (scripts/scan_personal_data.py).
# ----------------------------------------------------------------------

_SGC_SON = ("Karl", "Quellenfeld")
_SGC_FATHER = ("Friedrich", "Quellenfeld")
_SGC_BRIDE = ("Christiana", "Dornbrunn")

# Karl's own family sheet: the union that already stands (the son's).
_SGC_SON_SHEET_URL = "https://example.invalid/m069_son_family.txt"
_SGC_SON_SHEET = (
    "husband:   Quellenfeld   Karl       1 Jan 1878 Arzis\n"
    "wife:      Dornbrunn     Christiana  1 Jan 1880 Arzis   m. 27 Jan 1902 in Arcis\n"
)
# Karl's parents' sheet: the parent-child edge the generation test reads.
# The mother is a different woman, so the collision is the FATHER's later
# marriage to the bride -- not a second parent claim on Karl.
_SGC_PARENTS_URL = "https://example.invalid/m069_karl_parents.txt"
_SGC_PARENTS = (
    "husband:   Quellenfeld   Friedrich  1 Jan 1850 Arzis\n"
    "wife:      Moosbeck      Marta      1 Jan 1852 Arzis\n"
    "children:                Karl       1 Jan 1878 Arzis\n"
)
# The bride's own sheet: the same register event, its groom resolved to the
# father.  Its marriage is the one the guard withholds.
_SGC_BRIDE_URL = "https://example.invalid/m069_bride_family.txt"
_SGC_BRIDE_SHEET = (
    "husband:   Quellenfeld   Friedrich  1 Jan 1850 Arzis   m. 24 Jan 1902 in Arcis\n"
    "wife:      Dornbrunn     Christiana  1 Jan 1880 Arzis\n"
)

_SGC_DOCS = {
    _SGC_SON_SHEET_URL: _SGC_SON_SHEET,
    _SGC_PARENTS_URL: _SGC_PARENTS,
    _SGC_BRIDE_URL: _SGC_BRIDE_SHEET,
}
_SGC_HITS = {
    _SGC_SON: [_SGC_SON_SHEET_URL, _SGC_PARENTS_URL],
    _SGC_BRIDE: [_SGC_BRIDE_URL],
}


def _run_spouse_generation_crawl(monkeypatch, *, guard=True, explode_predicate=False):
    """Run the collision corpus through the real orchestrator, stub transport.

    ``explode_predicate`` replaces both graph predicates with raisers, so a
    run that still completes proves the caller never consulted them -- the
    rollback path is the pre-M069 recording path, not a masked predicate."""
    def fake_discover(session, logger):
        return {}

    def fake_search(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        return [
            SearchHit(document_url=url, snippet=_SGC_DOCS[url])
            for url in _SGC_HITS.get((given, surname), [])
        ]

    def fake_fetch(session, url, logger):
        return _SGC_DOCS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)
    if explode_predicate:
        def explode(*args, **kwargs):
            raise AssertionError("the rollback must never consult the predicate")
        monkeypatch.setattr(PersonGraph, "spouse_generation_conflict", explode)
        monkeypatch.setattr(PersonGraph, "spouse_generation_conflict_spouse", explode)

    config = CrawlConfig(
        given_name="Karl",
        surname="Quellenfeld",
        max_tree_search_depth=1,
        max_generations=5,
        max_requests=50,
        spouse_generation_conflict_guard=guard,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, logging.getLogger("test_crawl_budget"))


def _sgc_person(graph, given, surname):
    matches = [
        p for p in graph.people()
        if (p.primary_given, p.primary_surname) == (given, surname)
    ]
    assert len(matches) == 1, (given, surname, [p.id for p in matches])
    return matches[0]


def _sgc_notes_starting_with(person, prefix):
    return [note for note in person.notes if note.startswith(prefix)]


def test_spouse_generation_collision_withholds_the_fathers_union_and_keeps_every_node(
    monkeypatch, caplog,
):
    with caplog.at_level(logging.INFO, logger="test_crawl_budget"):
        graph = _run_spouse_generation_crawl(monkeypatch)

    karl = _sgc_person(graph, *_SGC_SON)
    friedrich = _sgc_person(graph, *_SGC_FATHER)
    christiana = _sgc_person(graph, *_SGC_BRIDE)

    # INV-03: both groom nodes survive; only the refused union is missing.
    assert graph.get_person(karl.id) is not None
    assert graph.get_person(friedrich.id) is not None

    # The union that already stood is untouched: edge and marriage both stay.
    assert len(_spouse_edges_between(graph, karl.id, christiana.id)) == 1
    standing = graph.recorded_marriage(karl.id, christiana.id)
    assert standing is not None and "1902" in (standing[0] or ""), standing

    # The father's union is withheld -- neither the edge nor the marriage.
    assert _spouse_edges_between(graph, friedrich.id, christiana.id) == []
    assert graph.recorded_marriage(friedrich.id, christiana.id) is None

    # The parent-child edge the generation test read is untouched: the
    # guard refused a spouse edge, never the person or an unrelated edge.
    assert "parent-child" in graph.relation_types_between(friedrich.id, karl.id)

    # The refusal is reviewable on all three records.  The two withheld
    # endpoints say what marriage was not recorded; the third record -- the
    # son whose union stands -- names the withheld pair explicitly.
    bride_notes = _sgc_notes_starting_with(
        graph.get_person(christiana.id),
        "Marriage to Friedrich Quellenfeld not recorded:",
    )
    father_notes = _sgc_notes_starting_with(
        graph.get_person(friedrich.id),
        "Marriage to Christiana Dornbrunn not recorded:",
    )
    son_notes = _sgc_notes_starting_with(
        graph.get_person(karl.id),
        "Marriage of Friedrich Quellenfeld to Christiana Dornbrunn not recorded:",
    )
    for notes in (bride_notes, father_notes, son_notes):
        assert notes, (christiana.notes, friedrich.notes, karl.notes)
        assert any("wrong generation" in note for note in notes), notes
        assert any("share the surname" in note for note in notes), notes

    # The relatives-loop mirror refused the same edge too. Without it the
    # withheld marriage's own wife cell would re-create the spouse edge and
    # the export would show the bride married to both generations with only
    # the date withheld.
    mirror_notes = [
        note
        for person in (christiana, friedrich)
        for note in graph.get_person(person.id).notes
        if note.startswith("Not linked as spouse to ")
    ]
    assert mirror_notes, (christiana.notes, friedrich.notes)
    assert any(
        "wrong generation" in note and _SGC_BRIDE_URL in note
        for note in mirror_notes
    ), mirror_notes

    # One name-free INFO ledger line per refusal (D050c's soft-guard shape):
    # the console carries person ids only -- names live in the notes above.
    ledger = [
        record for record in caplog.records
        if "[spouse-generation] action=withhold" in record.getMessage()
    ]
    assert ledger, "the withhold must log"
    assert all(record.levelname == "INFO" for record in ledger)
    for record in ledger:
        message = record.getMessage()
        for leaked in ("Karl", "Friedrich", "Christiana", "Quellenfeld", "Dornbrunn"):
            assert leaked not in message, message


def test_no_spouse_generation_conflict_restores_the_ordinary_recording_path(
    monkeypatch, tmp_path,
):
    """The field rollback restores the pre-M069 graph exactly.

    Guard off, the father's union is recorded like any ordinary marriage --
    spouse edge plus MarriageFact -- and the post-crawl fused-spouse pass then
    performs its own pre-M069 split of the same-name bride across the two
    generations (the very split the guard exists to prevent). No guard note
    exists anywhere. Replacing BOTH graph predicates with raisers changes
    nothing: the run completes and its GEDCOM export is byte-for-byte
    identical to the plain rollback run, so the disabled path never consults
    the predicate and is the pre-M069 recording path.
    """
    from odessa_tool.gedcom_export import write_gedcom

    graph = _run_spouse_generation_crawl(monkeypatch, guard=False)
    karl = _sgc_person(graph, *_SGC_SON)
    friedrich = _sgc_person(graph, *_SGC_FATHER)

    # The pre-M069 split is back: the same-name bride ends up as two ids,
    # one per generation, each with the union the record stated.
    brides = [
        p for p in graph.people()
        if (p.primary_given, p.primary_surname) == ("Christiana", "Dornbrunn")
    ]
    assert len(brides) == 2, [(p.id, p.notes) for p in brides]
    son_bride = next(
        p for p in brides if _spouse_edges_between(graph, karl.id, p.id)
    )
    father_bride = next(
        p for p in brides if _spouse_edges_between(graph, friedrich.id, p.id)
    )
    assert son_bride.id != father_bride.id
    assert len(_spouse_edges_between(graph, friedrich.id, father_bride.id)) == 1

    for pair in ((karl.id, son_bride.id), (friedrich.id, father_bride.id)):
        recorded = graph.recorded_marriage(*pair)
        assert recorded is not None and "1902" in (recorded[0] or ""), recorded

    # Nothing of the guard is left behind -- no note, on any record.
    for person in graph.people():
        assert not any(
            "wrong generation" in note or "share the surname" in note
            for note in person.notes
        ), (person.id, person.notes)

    baseline_path = tmp_path / "rollback.ged"
    write_gedcom(graph, baseline_path)

    exploded = _run_spouse_generation_crawl(
        monkeypatch, guard=False, explode_predicate=True,
    )
    exploded_path = tmp_path / "rollback_predicate_untouched.ged"
    write_gedcom(exploded, exploded_path)

    assert exploded_path.read_bytes() == baseline_path.read_bytes(), (
        "the rollback must not consult or be influenced by the predicate"
    )


def _bride_with_late_phantom_father_union():
    """The bypass shape: a bride married to the son by edge and fact, plus a
    phantom marriage fact to the same-surname father with no spouse edge.

    This is how the primary collision reaches ``_marriages``: the record-time
    guard asks ancestor/descendant before pair-specific identity routing has
    finalized the parent edge, so the phantom fact is recorded while its edge
    is withheld (M069/S04)."""
    table = load_variant_table()
    graph = PersonGraph()
    bride = graph.get_or_create_person("Maria", "Dornbrunn", table, 0)
    father = graph.get_or_create_person("Georg", "Quellenfeld", table, 0)
    son = graph.get_or_create_person("Friedrich", "Quellenfeld", table, 1)
    evidence = Evidence(
        document_url="https://example.invalid/sheet.txt", search_name="",
        category="", snippet_text="evidence", pattern_name="test_pattern",
    )
    graph.add_relationship(Relationship("spouse", bride.id, son.id, 0.8, evidence))
    graph.add_relationship(
        Relationship("parent-child", father.id, son.id, 0.9, evidence),
    )
    graph.record_marriage(bride.id, son.id, "27 Jan 1902", "Arzis")
    graph.record_marriage(bride.id, father.id, "24 Jan 1902", "Arzis")
    return graph, bride, father, son


def test_post_crawl_spouse_generation_recheck_notes_three_records_and_logs_ids_only(
    caplog,
):
    """The M069/S04 re-check's INV-03 contract on the bypass shape.

    Re-asking the predicate over the finished graph must withhold the phantom
    marriage fact with one name-free INFO ledger line, leave a reviewable note
    on all three records (both withheld endpoints plus the spouse whose union
    already stands), and keep every Person node."""
    graph, bride, father, son = _bride_with_late_phantom_father_union()
    logger = logging.getLogger("test_post_crawl_spouse_generation_recheck")
    caplog.set_level(logging.INFO, logger=logger.name)

    withheld = crawl._withhold_post_crawl_spouse_generation_collisions(
        graph, logger,
    )

    assert withheld == 1
    ledger = [
        record for record in caplog.records
        if "[spouse-generation] action=withhold" in record.getMessage()
    ]
    assert len(ledger) == 1
    assert ledger[0].levelname == "INFO"
    message = ledger[0].getMessage()
    # Name-free: the ids a reviewer follows live in the notes, not the console.
    for leaked in (
        "Maria", "Georg", "Friedrich", "Dornbrunn", "Quellenfeld", "Arzis",
    ):
        assert leaked not in message, message
    for person_id in (bride.id, father.id, son.id):
        assert person_id in message, message

    # The phantom union is gone; the standing union survives.
    pairs = {
        frozenset((a, b)) for a, b, _y, _p, _s in graph.recorded_marriages()
    }
    assert frozenset((bride.id, father.id)) not in pairs
    assert frozenset((bride.id, son.id)) in pairs

    # INV-03: a reviewable note on all three records. The endpoints say
    # "Marriage to" the withheld partner; the standing spouse says
    # "Marriage of" the withheld pair, because its own union was not the
    # one withheld.
    for person in (bride, father):
        notes = graph.get_person(person.id).notes
        assert any(
            note.startswith("Marriage to ") and "wrong generation" in note
            for note in notes
        ), (person.id, notes)
    standing_notes = graph.get_person(son.id).notes
    assert any(
        note.startswith("Marriage of ") and "wrong generation" in note
        for note in standing_notes
    ), standing_notes

    # Every person node stays.
    node_ids = {person.id for person in graph.people()}
    assert {bride.id, father.id, son.id} <= node_ids


def test_post_crawl_spouse_generation_recheck_is_silent_when_rolled_back(
    caplog,
):
    """--no-spouse-generation-conflict restores the pre-M069 shape: the
    re-check withholds nothing, logs nothing and leaves the phantom marriage
    in the marriages block."""
    graph, bride, father, _son = _bride_with_late_phantom_father_union()
    graph.spouse_generation_conflict_guard = False
    logger = logging.getLogger("test_post_crawl_spouse_generation_recheck_off")
    caplog.set_level(logging.INFO, logger=logger.name)

    withheld = crawl._withhold_post_crawl_spouse_generation_collisions(
        graph, logger,
    )

    assert withheld == 0
    assert not [
        record for record in caplog.records
        if "[spouse-generation]" in record.getMessage()
    ]
    pairs = {
        frozenset((a, b)) for a, b, _y, _p, _s in graph.recorded_marriages()
    }
    assert frozenset((bride.id, father.id)) in pairs


# ----------------------------------------------------------------------
# M069/S04: the primary father/son collision -- the bypass shape through the
# real orchestrator, and the census's after-count 0 on this crawl's own
# export.
#
# The collision here is the one the record-time guard is structurally blind
# to (T01): the phantom marriage fact is a MARR-register row whose groom
# resolves name-only to the father's generation, and the parent-child edge
# plus the standing spouse edge are finalized only after that fact has been
# recorded.  The MARR branch emits no RelationCandidate at all, so the
# phantom union never gets a spouse edge either; the fact lands in the
# marriages block alone.
#
# The pinned contract: the post-crawl re-check withholds the phantom
# marriage on the finished graph with one name-free ledger line and an
# INV-03 note on all three records, and the census over the export this
# crawl writes prints ``father_son_spouse_collisions 0``.  With the guard
# rolled back the same corpus prints ``1`` -- the fixture really is the
# collision shape, so the zero is the withhold's doing.
#
# INV-05: every name is drawn from SYNTHETIC_POOL.  The subject is the
# father and his MARR register is processed first: its row states only the
# event, so the phantom marriage fact is recorded while the bride has no
# spouse edge at all.  The parents' sheet then finalizes the parent-child
# edge the generation test reads, and the son's family sheet last adds the
# standing spouse edge -- i.e. both signals land after the phantom fact,
# exactly the plan's bypass order.
# ----------------------------------------------------------------------

_PC_ROOT = ("Georg", "Quellenfeld")
_PC_SON = ("Karl", "Quellenfeld")
_PC_BRIDE = ("Ida", "Vogt")

_PC_MARR_URL = "https://example.invalid/m069_primary_marr.txt"
_PC_PARENTS_URL = "https://example.invalid/m069_primary_parents.txt"
_PC_SON_URL = "https://example.invalid/m069_primary_son.txt"

# A MARR header carries Groom+Bride columns; both marriage rows name the
# same bride and the two generations of one surname, three days apart.
_PC_MARR_HEADER = (
    "Groom Last, First     Date   Year Place     Bride Last, First Film/It Pg Reg Remakrs"
)


def _pc_marr_row(groom, when, bride, film="1198694 74 18"):
    """One fixed-width MARR data row in the committed fixture's layout.

    The register parser derives its column cuts from the header/datum
    gutters (groom at 0, when at 22, bride at 45, provenance at 61), so the
    cells are padded to those starts -- a single-space-joined row refuses
    the document instead of misreading the couples."""
    return f"{groom:<22}{when:<23}{bride:<16}{film}"


_PC_MARR = "\n".join([
    "Alt Arcis Marriage Records, 1900-1905",
    "",
    _PC_MARR_HEADER,
    "",
    _pc_marr_row("Quellenfeld, Karl", "27 Jan 1902 Arcis", "Vogt, Ida"),
    _pc_marr_row("Quellenfeld, Georg", "24 Jan 1902 Arcis", "Vogt, Ida"),
    _pc_marr_row("Weber, Otto", "31 May 1900 Arcis", "Mueller, Anna"),
    _pc_marr_row("Kessler, Friedrich", "07 Oct 1897 Arcis", "Braun, Emma"),
    _pc_marr_row("Schmidt, Jakob", "09 Sep 1897 Arcis", "Fischer, Anna"),
    "",
])
_PC_PARENTS = (
    "husband:   Quellenfeld   Georg      1 Jan 1850 Arzis\n"
    "wife:      Moosbeck      Marta      1 Jan 1852 Arzis\n"
    "children:                Karl       1 Jan 1878 Arzis\n"
)
_PC_SON_SHEET = (
    "husband:   Quellenfeld   Karl       1 Jan 1878 Arzis\n"
    "wife:      Vogt          Ida        1 Jan 1880 Arzis   m. 27 Jan 1902 in Arcis\n"
)
_PC_DOCS = {
    _PC_MARR_URL: _PC_MARR,
    _PC_PARENTS_URL: _PC_PARENTS,
    _PC_SON_URL: _PC_SON_SHEET,
}
# The parents' sheet is the father's second document (the parent edge is
# finalized after the phantom fact), and the son's sheet is his only one
# (the standing spouse edge).  The bride is searched but answers with no
# documents on purpose: a re-read of her MARR row after the standing edge
# existed would take the record-time guard's path instead of the bypass
# this fixture pins.
_PC_HITS = {
    _PC_ROOT: [_PC_MARR_URL, _PC_PARENTS_URL],
    _PC_SON: [_PC_SON_URL],
}

_PC_NAMES = (*_PC_ROOT, *_PC_SON, *_PC_BRIDE, "Marta", "Moosbeck")


def _census_module():
    """Import scripts/report_identity_defects.py by path (the census's own
    loader pattern in tests/test_report_identity_defects.py).

    The module is registered in ``sys.modules`` before execution because the
    script declares a module-level dataclass."""
    import importlib.util
    import sys
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "scripts" / "report_identity_defects.py"
    spec = importlib.util.spec_from_file_location(
        "report_identity_defects_primary_collision", path,
    )
    assert spec is not None and spec.loader is not None, path
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _run_primary_collision_crawl(monkeypatch, *, guard=True):
    """The primary collision corpus through the real orchestrator, stub
    transport.  Returns ``(graph, document_texts, snippet_texts)``."""
    def fake_discover(session, logger):
        return {}

    def fake_search(
        session, form_config, given, surname, logger, village_filter,
        max_hits, state=None,
    ):
        return [
            SearchHit(document_url=url, snippet=_PC_DOCS[url])
            for url in _PC_HITS.get((given, surname), [])
        ]

    def fake_fetch(session, url, logger):
        return _PC_DOCS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    config = CrawlConfig(
        given_name=_PC_ROOT[0],
        surname=_PC_ROOT[1],
        max_tree_search_depth=1,
        max_generations=5,
        max_requests=50,
        spouse_generation_conflict_guard=guard,
        kinship_graph=False,
        contact="test@example.invalid",
    )
    document_texts: dict[str, str] = {}
    snippet_texts: dict[str, str] = {}
    graph = crawl.run_crawl(
        config, logging.getLogger("test_crawl_budget"),
        document_texts=document_texts, snippet_texts=snippet_texts,
    )
    return graph, document_texts, snippet_texts


def _census_over_the_crawl_export(graph, document_texts, snippet_texts, tmp_path):
    """Write this crawl's CSV + review export and run the census over it.

    Returns ``(collisions, population, refusals, stdout)`` parsed from the
    census's own printed lines, so the assertion reads the instrument
    instead of inferring its arithmetic."""
    import contextlib
    import io

    from odessa_tool import csv_export, review_export

    csv_export.export_csv(
        graph,
        tmp_path / "fixture_people.csv",
        tmp_path / "fixture_relationships.csv",
    )
    review_export.export_review(
        graph, document_texts, snippet_texts,
        tmp_path / "fixture_review.json", tmp_path / "documents",
        subject_given=_PC_ROOT[0], subject_surname=_PC_ROOT[1],
        linked_ids=None, review_graphs_dir=None,
    )

    module = _census_module()
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        exit_code = module.main(["--directory", str(tmp_path)])
    assert exit_code == 0
    output = buffer.getvalue()

    counts = next(
        line for line in output.splitlines()
        if line.startswith("father_son_spouse_collisions ")
    )
    refusals_line = next(
        line for line in output.splitlines()
        if line.startswith("father_son_spouse_refusals:")
    )
    collisions, population = (
        int(value) for value in
        (counts.split()[1], counts.split()[3])
    )
    refusals = {
        key: int(value) for key, value in (
            pair.split("=") for pair in refusals_line.split(":", 1)[1].split()
        )
    }
    return collisions, population, refusals, output


def _pc_person(graph, given, surname):
    matches = [
        person for person in graph.people()
        if (person.primary_given, person.primary_surname) == (given, surname)
    ]
    assert len(matches) == 1, (given, surname, [person.id for person in matches])
    return matches[0]


def test_primary_father_son_collision_is_withheld_post_crawl(
    monkeypatch, tmp_path, caplog,
):
    """The primary pair's phantom marriage is withheld by the post-crawl
    re-check, with the INV-03/name-free-ledger contract, and the census over
    this crawl's own export counts zero.

    The withhold must be the post-crawl pass's (no ``[depth N]`` prefix):
    the record-time guard cannot see the collision in this document order,
    which is exactly the bypass the pass exists to close."""
    with caplog.at_level(logging.INFO, logger="test_crawl_budget"):
        graph, document_texts, snippet_texts = _run_primary_collision_crawl(
            monkeypatch,
        )

    father = _pc_person(graph, *_PC_ROOT)
    son = _pc_person(graph, *_PC_SON)
    bride = _pc_person(graph, *_PC_BRIDE)

    # The parent edge and the standing spouse edge both exist on the finished
    # graph -- the signals the record-time guard needed and did not have.
    assert "parent-child" in graph.relation_types_between(father.id, son.id)
    assert len(_spouse_edges_between(graph, son.id, bride.id)) == 1

    # The phantom union is gone from the marriages block; the standing one
    # stays.  The phantom never had a spouse edge (the MARR branch emits no
    # RelationCandidate), so the export cannot show a second marriage.
    pairs = {
        frozenset((person_a, person_b))
        for person_a, person_b, _year, _place, _sources in graph.recorded_marriages()
    }
    assert frozenset((bride.id, father.id)) not in pairs
    assert frozenset((bride.id, son.id)) in pairs
    assert _spouse_edges_between(graph, father.id, bride.id) == []

    # INV-03: every person node survives, and all three records carry the
    # reviewable note (both withheld endpoints plus the spouse whose union
    # already stands).
    node_ids = {person.id for person in graph.people()}
    assert {father.id, son.id, bride.id} <= node_ids
    for person, prefix in (
        (bride, "Marriage to "),
        (father, "Marriage to "),
        (son, "Marriage of "),
    ):
        notes = [
            note for note in graph.get_person(person.id).notes
            if note.startswith(prefix) and "wrong generation" in note
        ]
        assert notes, (person.id, graph.get_person(person.id).notes)
        assert "not recorded" in notes[0], notes[0]

    # One ledger line, and it is the post-crawl shape: the record-time guard
    # never fired here, so the pass is the only thing that could withhold.
    ledger = [
        record for record in caplog.records
        if "[spouse-generation] action=withhold" in record.getMessage()
    ]
    assert len(ledger) == 1, [record.getMessage() for record in ledger]
    assert ledger[0].levelname == "INFO"
    message = ledger[0].getMessage()
    assert "[depth" not in message, message
    for leaked in _PC_NAMES:
        assert leaked not in message, message
    for person_id in (bride.id, father.id, son.id):
        assert person_id in message, message

    # The census's own after-count on the export this crawl wrote.
    collisions, population, refusals, output = _census_over_the_crawl_export(
        graph, document_texts, snippet_texts, tmp_path,
    )
    assert collisions == 0
    assert population == 0, "the withheld subject keeps one partner, not two"
    assert not any(refusals.values()), refusals
    assert collisions + sum(refusals.values()) == population
    for leaked in _PC_NAMES:
        assert leaked not in output, f"INV-05: the census leaked {leaked!r}"


def test_primary_father_son_collision_rolls_back_to_the_census_count_one(
    monkeypatch, tmp_path, caplog,
):
    """The same corpus with ``--no-spouse-generation-conflict`` is what the
    census counts as one collision.

    Without this arm the zero above could be a fixture that never held the
    shape: with the guard off neither the record-time guard nor the
    post-crawl pass withholds, the bride keeps both recorded marriages, and
    the census prints ``1 of 1`` on its own exported fixture."""
    with caplog.at_level(logging.INFO, logger="test_crawl_budget"):
        graph, document_texts, snippet_texts = _run_primary_collision_crawl(
            monkeypatch, guard=False,
        )

    father = _pc_person(graph, *_PC_ROOT)
    son = _pc_person(graph, *_PC_SON)
    bride = _pc_person(graph, *_PC_BRIDE)
    pairs = {
        frozenset((person_a, person_b))
        for person_a, person_b, _year, _place, _sources in graph.recorded_marriages()
    }
    assert frozenset((bride.id, father.id)) in pairs
    assert frozenset((bride.id, son.id)) in pairs
    assert not [
        record for record in caplog.records
        if "[spouse-generation]" in record.getMessage()
    ]

    collisions, population, refusals, _output = _census_over_the_crawl_export(
        graph, document_texts, snippet_texts, tmp_path,
    )
    assert collisions == 1
    assert population == 1
    assert not any(refusals.values()), refusals
    assert collisions + sum(refusals.values()) == population


# ----------------------------------------------------------------------
# M078/S02: a hit processed on its search snippet alone contributes name
# mentions but no relationship edge. A snippet carries no columnar header
# and no PROSE shape, so neither the D053 gate nor the S01 PROSE gate can
# key on it; the guard is the extraction-boundary withhold.
# ----------------------------------------------------------------------

_SNIP_SHEET_URL = "https://example.invalid/m078_snippet_family.txt"
_SNIP_SHEET = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)

# The measured M078 defect shape: a columnar register fragment cut down to
# a search-result snippet. Without its column header (the snippet starts
# inside the table) it is not a columnar register to D053, so the remarks
# column's ``wife of`` prose binds -- exactly the register-sourced Vokatus
# spouse edge (@F8@) the slice removes.
_SNIP_REGISTER_URL = "https://example.invalid/m078_snippet_register.txt"
_SNIP_REGISTER = (
    "Neu Arcis Birth Records, 1900-1920\n"
    "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich"
    "       Quellenfeld, Christiana  2766533/1 14  wife of Jakob Bergmann\n"
)


def _run_snippet_crawl(monkeypatch, *, url, given, surname, text, max_docs):
    """The snippet corpus through the real orchestrator, stub transport.

    ``max_docs`` is the per-person document cap: 0 means the full fetch is
    capped for the subject's every hit, so each hit is processed on its
    snippet; 1 lets the single hit be fetched as full text (the control
    arm proving the same document does mint its edges when fetched).

    Returns ``(graph, fetched_urls, search_calls)``; the search stub answers
    only the root person, so the crawl stays a single search."""
    fetched_urls: list[str] = []
    search_calls: list[tuple[str, str]] = []

    def fake_discover(session, logger):
        return {}

    def fake_search(
        session, form_config, search_given, search_surname, logger,
        village_filter, max_hits, state=None,
    ):
        search_calls.append((search_given, search_surname))
        if (search_given, search_surname) == (given, surname):
            return [SearchHit(document_url=url, snippet=text)]
        return []

    def fake_fetch(session, requested_url, logger):
        fetched_urls.append(requested_url)
        return text if requested_url == url else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    config = CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=0,
        max_generations=0,
        max_requests=10,
        max_docs_per_person=max_docs,
        # Hermetic: the stub transport makes no requests, and the snippet
        # path never consults the response/parsed cache.
        use_cache=False,
        contact="test@example.invalid",
    )
    graph = crawl.run_crawl(config, logging.getLogger("test_crawl_budget"))
    return graph, fetched_urls, search_calls


def _snippet_person(graph, given, surname):
    matches = [
        p for p in graph.people()
        if (p.primary_given, p.primary_surname) == (given, surname)
    ]
    assert len(matches) == 1, (given, surname, [p.id for p in matches])
    return matches[0]


def test_snippet_only_hit_contributes_name_mentions_but_no_relationship_edge(
    monkeypatch, caplog,
):
    """A capped full fetch leaves the hit on its snippet: everyone the
    snippet names becomes a person (name mentions survive), but no spouse
    or parent-child edge is minted -- and the fetched control arm proves
    this corpus does mint both edges when the document is fetched."""
    with caplog.at_level(logging.DEBUG, logger="odessa_tool.extraction"):
        graph, fetched_urls, search_calls = _run_snippet_crawl(
            monkeypatch, url=_SNIP_SHEET_URL, given="Otto", surname="Weber",
            text=_SNIP_SHEET, max_docs=0,
        )

    # The cap withheld the fetch: the hit's processed text stayed the snippet.
    assert fetched_urls == []
    assert search_calls == [("Otto", "Weber")]

    # Name mentions survive: all three sheet names are person nodes, and the
    # subject kept the birth data his own person fact stated.
    otto = _snippet_person(graph, "Otto", "Weber")
    _snippet_person(graph, "Anna", "Mueller")
    _snippet_person(graph, "Karl", "Weber")
    assert otto.birth_year == "1 Jan 1900"

    # ...but the snippet minted no relationship edge of any kind.
    assert list(graph.relationships()) == []

    # The skip is observable and name-free: one gate line, counts + URL.
    gate_lines = [
        record.getMessage() for record in caplog.records
        if record.getMessage().startswith("snippet relationship gate:")
    ]
    assert len(gate_lines) == 1, gate_lines
    assert "withheld 3 relationship row(s)" in gate_lines[0], gate_lines[0]
    assert _SNIP_SHEET_URL in gate_lines[0]
    for name in ("Otto", "Weber", "Anna", "Mueller", "Karl"):
        assert name not in gate_lines[0]

    # Control: the same document fetched as full text mints the edges the
    # capped arm withheld, so the empty assertion above is not a fixture
    # that never held the shape.
    control_graph, control_fetched, _calls = _run_snippet_crawl(
        monkeypatch, url=_SNIP_SHEET_URL, given="Otto", surname="Weber",
        text=_SNIP_SHEET, max_docs=1,
    )
    assert control_fetched == [_SNIP_SHEET_URL]
    control_types = {r.type for r in control_graph.relationships()}
    assert "spouse" in control_types
    assert "parent-child" in control_types


def test_columnar_register_snippet_mints_no_spouse_edge_but_the_document_does(
    monkeypatch, caplog,
):
    """The measured defect shape: a columnar register hit processed as a
    headerless snippet. Its remarks-column ``wife of`` prose would mint a
    register-sourced spouse edge (@F8@); processed as a snippet it mints
    none, while the same text fetched as full text still mints it."""
    with caplog.at_level(logging.DEBUG, logger="odessa_tool.extraction"):
        graph, fetched_urls, _search_calls = _run_snippet_crawl(
            monkeypatch, url=_SNIP_REGISTER_URL, given="Magdalene",
            surname="Steinmark", text=_SNIP_REGISTER, max_docs=0,
        )

    assert fetched_urls == []
    # The subject node exists (the crawl root), but no partner node and no
    # relationship of any kind was minted from the snippet.
    _snippet_person(graph, "Magdalene", "Steinmark")
    assert list(graph.relationships()) == []
    assert [
        (p.primary_given, p.primary_surname) for p in graph.people()
    ] == [("Magdalene", "Steinmark")]

    gate_lines = [
        record.getMessage() for record in caplog.records
        if record.getMessage().startswith("snippet relationship gate:")
    ]
    assert len(gate_lines) == 1, gate_lines
    assert "withheld 1 relationship row(s)" in gate_lines[0], gate_lines[0]

    # Control: fetched as full text, the headerless fragment's wife-of prose
    # binds and the spouse edge appears -- the snippet guard, not the fixture,
    # is what withholds it above.
    control_graph, control_fetched, _calls = _run_snippet_crawl(
        monkeypatch, url=_SNIP_REGISTER_URL, given="Magdalene",
        surname="Steinmark", text=_SNIP_REGISTER, max_docs=1,
    )
    assert control_fetched == [_SNIP_REGISTER_URL]
    spouse_edges = [r for r in control_graph.relationships() if r.type == "spouse"]
    assert len(spouse_edges) == 1
    control_magdalene = _snippet_person(control_graph, "Magdalene", "Steinmark")
    control_jakob = _snippet_person(control_graph, "Jakob", "Bergmann")
    assert {spouse_edges[0].person_a, spouse_edges[0].person_b} == {
        control_magdalene.id, control_jakob.id,
    }
