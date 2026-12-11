"""R015/R016 end to end through the real orchestrator: a stubbed-transport
``run_crawl`` over a synthetic family-group sheet and a synthetic REG-FM
register leaves every winning vital fact on the Person carrying its
document URL and its matched source text.

On a family sheet that text is the row which states the fact: a person's
own row for that person's birth and sex, whichever fact carried the data
-- a person fact, either side of a parent-child fact, a sibling fact or a
relative candidate. A register row is its own citation. The block snippet
is cited only where a pair of rows states a fact (a marriage).

Stub protocol of tests/test_crawl_family_linking.py /
test_crawl_register_sex.py; every name is invented (INV-05)."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource, SearchHit

_SHEET_URL = "https://example.invalid/provenance_sheet.txt"
_REG_URL = "https://example.invalid/provenance_register.txt"

# Two blocks in one document: the subject's parents' family (the child
# row supplies his birth) and his own family (the husband row supplies
# sex and death). The father:/mother: rows name grandparents whose birth
# data reaches the graph ONLY through the parent_child_facts path.
_BLOCK1 = [
    "husband:   Brenner        Friedrich         1 Mar 1850 Friedenstal            d. 1910 in Friedenstal",
    "wife:      Keller         Katharina         22 Sep 1855 Neu Arzis",
    "children:                 Otto              1902 Friedenstal",
    "                          Emma              1905 Friedenstal            d. 1907",
    "father:    Brenner        Georg             12 Jun 1825 Friedenstal            d. 1889",
    "mother:    Steinke        Dorothea          1830 Neu Arzis",
]
_BLOCK2 = [
    "husband:   Brenner        Otto              1902 Friedenstal            d. 1955",
    "wife:      Weber          Anna              1910 Neu Arzis",
    "children:                 Hans              1930 Friedenstal",
]
_SHEET_DOC = "\n".join([*_BLOCK1, "", *_BLOCK2])  # blank line separates the two sheets
_OTTO_CHILD_ROW = _BLOCK1[2]
_OTTO_HUSBAND_ROW = _BLOCK2[0]
_ANNA_ROW = _BLOCK2[1]
_HANS_ROW = _BLOCK2[2]
_FRIEDRICH_ROW = _BLOCK1[0]
_KATHARINA_ROW = _BLOCK1[1]
_EMMA_ROW = _BLOCK1[3]
_GEORG_ROW = _BLOCK1[4]
_DOROTHEA_ROW = _BLOCK1[5]

# Synthetic REG-FM register (the reviewed synthetic shape of
# tests/test_registers.py): the subject's row states his birth a day
# more precisely than the family sheet, and its Father/Mother columns
# name his parents -- the only source of the father's column-stated sex.
# The Otto row keeps the proven fixture's column geometry exactly
# ("Friedenstal" is two characters longer than "Neu Arcis", so the
# Father column keeps its start offset with one space less).
_REG_DOC = """Neu Arzis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Brenner, Otto                 19 Oct 1902 Friedenstal Friedrich       Keller, Katharina        2766533/1 14
Brenner, Magdalene            18 Jan 1908 Neu Arcis   Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis   Friedrich       Quellenfeld, Christiana  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis   Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis    Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis   Peter                                    2766533/1 14
"""
_OTTO_REGISTER_ROW = _REG_DOC.splitlines()[3]

_HITS = [
    SearchHit(document_url=_SHEET_URL, snippet=_SHEET_DOC),
    SearchHit(document_url=_REG_URL, snippet=_REG_DOC),
]


def _run_crawl(
    monkeypatch, given: str = "Otto", surname: str = "Brenner", hits: list = _HITS,
) -> PersonGraph:
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        if (g, s) == (given, surname):
            return list(hits)
        return []

    def fake_fetch_document(session, url, logger):
        return {_SHEET_URL: _SHEET_DOC, _REG_URL: _REG_DOC}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, logging.getLogger("test_crawl_fact_provenance"))


def _by_given(graph, given: str):
    matches = [p for p in graph.people() if p.primary_given == given]
    assert len(matches) == 1, f"expected exactly one {given}, got {[p.display_name() for p in matches]}"
    return matches[0]


def test_subject_fact_provenance_covers_birth_death_and_sex_per_row(monkeypatch):
    graph = _run_crawl(monkeypatch)
    otto = _by_given(graph, "Otto")
    # The register states the same birth a day more precisely, so the
    # register's row wins the birth-year merge and supplies its
    # provenance (the date-refinement path through the crawl).
    assert otto.birth_year == "19 Oct 1902"
    by = otto.fact_provenance["birth_year"]
    assert by == FactSource(_REG_URL, _OTTO_REGISTER_ROW)
    # The place never changes -- the register repeats it -- so the
    # incumbent keeps its citation: the family-sheet child row.
    bp = otto.fact_provenance["birth_place"]
    assert bp == FactSource(_SHEET_URL, _OTTO_CHILD_ROW)
    # Sex and death arrive only from the husband row (his own sheet row).
    assert otto.fact_provenance["sex"].document_url == _SHEET_URL
    assert otto.fact_provenance["sex"].evidence_text == _OTTO_HUSBAND_ROW
    assert otto.fact_provenance["death_year"] == FactSource(_SHEET_URL, _OTTO_HUSBAND_ROW)


def test_spouse_fact_provenance_cites_her_row_not_the_block_snippet(monkeypatch):
    graph = _run_crawl(monkeypatch)
    anna = _by_given(graph, "Anna")
    # The spouse candidate restates the same birth data the person_facts
    # merge already recorded with the row's own text -- the equal second
    # value must not overwrite the incumbent's citation with the block
    # snippet the candidate carries.
    assert anna.birth_year == "1910"
    assert anna.fact_provenance["birth_year"] == FactSource(_SHEET_URL, _ANNA_ROW)
    assert anna.fact_provenance["sex"] == FactSource(_SHEET_URL, _ANNA_ROW)


def test_child_fact_provenance_cites_the_children_row(monkeypatch):
    graph = _run_crawl(monkeypatch)
    hans = _by_given(graph, "Hans")
    # His own children-row fact supplies the birth (row text); the
    # parent_child_facts child merge restates it (equal) and keeps it.
    assert hans.fact_provenance["birth_year"] == FactSource(_SHEET_URL, _HANS_ROW)
    assert hans.fact_provenance["birth_place"] == FactSource(_SHEET_URL, _HANS_ROW)


def test_register_parent_sex_provenance_names_the_register_row(monkeypatch):
    graph = _run_crawl(monkeypatch)
    friedrich = _by_given(graph, "Friedrich")
    # Friedrich appears as the husband on Block 1 of the family sheet, so his
    # sex is first established by the husband: label there (person_facts loop
    # runs before the register); the register's Father column agrees but the
    # incumbent's citation wins.
    sex_source = friedrich.fact_provenance["sex"]
    assert sex_source.document_url == _SHEET_URL
    assert sex_source.evidence_text == _BLOCK1[0]
    # His birth data also came from his husband row on the family sheet.
    assert friedrich.birth_year == "1 Mar 1850"
    by = friedrich.fact_provenance["birth_year"]
    assert by.document_url == _SHEET_URL
    assert by.evidence_text == _BLOCK1[0]
    assert by.evidence_text.startswith("husband:")


def test_register_mother_sex_keeps_the_family_sheet_row_it_agrees_with(monkeypatch):
    graph = _run_crawl(monkeypatch)
    katharina = _by_given(graph, "Katharina")
    # The register's Mother column states the same sex the family sheet's
    # wife label already recorded -- the equal second value keeps the
    # incumbent's row-level citation.
    assert katharina.sex == "F"
    assert katharina.fact_provenance["sex"] == FactSource(_SHEET_URL, _KATHARINA_ROW)
    # Her birth data came from her wife row on the family sheet's Block 1,
    # which the is_child branch emits as a PersonFact; it cites that row directly.
    assert katharina.fact_provenance["birth_year"] == FactSource(_SHEET_URL, _KATHARINA_ROW)


def test_pcf_only_birth_data_cites_the_parent_cells_own_row(monkeypatch):
    graph = _run_crawl(monkeypatch)
    georg = _by_given(graph, "Georg")
    # Georg is named only as a father: row (an ordinal-1 grandparent) --
    # no PersonFact is emitted for him, so his birth data reaches the
    # graph solely through the parent_child_facts merge. The fact now
    # carries the parent cell's OWN row and cites it (R015), so the birth
    # year is not attributed to the whole block whose headline is a
    # different person.
    assert georg.birth_year == "12 Jun 1825"
    src = georg.fact_provenance["birth_year"]
    assert src == FactSource(_SHEET_URL, _GEORG_ROW)


def _birth_evidence_rows(person, field: str):
    """Every text cited for a person's ``field``: the evidence rows of all
    of its statements, the winning claim's and every losing one's."""
    return {
        source.evidence_text
        for statement in person.statements_for(field)
        for source in statement.evidence
    }


def test_child_side_birth_data_cites_the_childs_own_row(monkeypatch):
    graph = _run_crawl(monkeypatch)
    # Friedrich is the parent on two ordinary facts and the child on the
    # two grandparent facts (his own father:/mother: rows). Every merge of
    # his birth data cites his husband row, so his statement carries that
    # row and never the whole block his sheet was parsed from.
    friedrich = _by_given(graph, "Friedrich")
    assert _birth_evidence_rows(friedrich, "birth_year") == {_FRIEDRICH_ROW}
    assert _birth_evidence_rows(friedrich, "birth_place") == {_FRIEDRICH_ROW}
    # Hans is the child on both facts of his parents' sheet.
    hans = _by_given(graph, "Hans")
    assert _birth_evidence_rows(hans, "birth_year") == {_HANS_ROW}
    assert _birth_evidence_rows(hans, "birth_place") == {_HANS_ROW}


def test_sibling_fact_birth_data_cites_each_siblings_own_row(monkeypatch):
    graph = _run_crawl(monkeypatch)
    # Otto and Emma are each other's sibling on Block 1, and each is also a
    # child on their parents' facts. The sibling fact cites each one's own
    # children row, so Emma's statement carries that row once.
    emma = _by_given(graph, "Emma")
    assert _birth_evidence_rows(emma, "birth_year") == {_EMMA_ROW}
    assert _birth_evidence_rows(emma, "birth_place") == {_EMMA_ROW}
    # Otto's sheet-stated year "1902" loses to the register's day-precise
    # date. His statement for it cites the two rows that state it: his
    # children row on his parents' sheet and his husband row on his own.
    otto = _by_given(graph, "Otto")
    sheet_claims = [
        statement for statement in otto.statements_for("birth_year")
        if statement.value_text() == "1902"
    ]
    assert len(sheet_claims) == 1
    assert {
        source.evidence_text
        for statement in sheet_claims
        for source in statement.evidence
    } == {_OTTO_CHILD_ROW, _OTTO_HUSBAND_ROW}


def test_sibling_fact_carries_each_siblings_own_row():
    from odessa_tool.extraction import extract_relatives

    (fact,) = extract_relatives(_SHEET_DOC, "Otto", "Brenner", _SHEET_URL).sibling_facts
    assert {
        fact.sibling_a_name: fact.sibling_a_evidence_text,
        fact.sibling_b_name: fact.sibling_b_evidence_text,
    } == {"Otto Brenner": _OTTO_CHILD_ROW, "Emma Brenner": _EMMA_ROW}


def test_family_sheet_relative_birth_data_cites_the_relatives_own_row(monkeypatch):
    graph = _run_crawl(monkeypatch)
    # Anna is named on her own wife row and again as Otto's spouse
    # candidate, which carries her row's birth data. The candidate cites
    # her wife row, so her statement carries that row once.
    anna = _by_given(graph, "Anna")
    assert _birth_evidence_rows(anna, "birth_year") == {_ANNA_ROW}
    assert _birth_evidence_rows(anna, "birth_place") == {_ANNA_ROW}


def test_parent_cell_sex_cites_the_parent_cells_own_row(monkeypatch):
    graph = _run_crawl(monkeypatch)
    # Georg and Dorothea are named only by their father:/mother: rows, so
    # each one's sex is stated by the label of that row. The citation
    # quotes that row, not the whole block, which begins with another
    # person's row.
    georg = _by_given(graph, "Georg")
    assert georg.sex == "M"
    assert georg.fact_provenance["sex"] == FactSource(_SHEET_URL, _GEORG_ROW)
    dorothea = _by_given(graph, "Dorothea")
    assert dorothea.sex == "F"
    assert dorothea.fact_provenance["sex"] == FactSource(_SHEET_URL, _DOROTHEA_ROW)


def _crawl_with_parent_child_facts(monkeypatch, facts):
    """Run the crawl with extraction replaced by fixed parent-child facts.

    No PersonFact precedes the facts, so each side's own citation is
    observed directly instead of behind a PersonFact that states the same
    data first.
    """
    from odessa_tool.extraction import ExtractionResult

    def fake_extract(document_text, subject_given, subject_surname, document_url, **kwargs):
        return ExtractionResult(parent_child_facts=list(facts))

    monkeypatch.setattr(crawl, "extract_relatives", fake_extract)
    return _run_crawl(monkeypatch, hits=[_HITS[1]])


def test_each_side_cites_the_row_it_carries(monkeypatch):
    from odessa_tool.extraction import ParentChildFact

    # Otto is the subject and Hans his child on the sheet of _BLOCK2. The
    # fact's snippet is that whole block; each side carries its own row.
    graph = _crawl_with_parent_child_facts(monkeypatch, [ParentChildFact(
        "Otto Brenner", "Hans Brenner", _SHEET_URL, "\n".join(_BLOCK2),
        parent_birth_year="1902", parent_birth_place="Friedenstal",
        parent_evidence_text=_OTTO_HUSBAND_ROW,
        child_birth_year="1930", child_birth_place="Friedenstal",
        child_evidence_text=_HANS_ROW,
    )])
    assert _by_given(graph, "Otto").fact_provenance == {
        "birth_year": FactSource(_SHEET_URL, _OTTO_HUSBAND_ROW),
        "birth_place": FactSource(_SHEET_URL, _OTTO_HUSBAND_ROW),
    }
    assert _by_given(graph, "Hans").fact_provenance == {
        "birth_year": FactSource(_SHEET_URL, _HANS_ROW),
        "birth_place": FactSource(_SHEET_URL, _HANS_ROW),
    }


def test_each_side_cites_the_record_row_when_it_carries_no_row(monkeypatch):
    from odessa_tool.extraction import ParentChildFact

    # A register fact names the parent in a column of the child's own row
    # and carries no isolated row for either side. Each side then cites
    # that record row: the child for its birth data, the parent for the
    # sex its column states.
    pauline_row = _REG_DOC.splitlines()[5]
    graph = _crawl_with_parent_child_facts(monkeypatch, [ParentChildFact(
        "Friedrich Steinmark", "Pauline Steinmark", _REG_URL, pauline_row,
        child_birth_year="25 Oct 1909",
        parent_sex="M", parent_cell_only=True, parent_cell_origin="register",
    )])
    assert _by_given(graph, "Pauline").fact_provenance["birth_year"] == FactSource(
        _REG_URL, pauline_row,
    )
    father = _by_given(graph, "Friedrich")
    assert father.sex == "M"
    assert father.fact_provenance["sex"] == FactSource(_REG_URL, pauline_row)


def test_every_birth_citation_is_one_row_of_a_document(monkeypatch):
    graph = _run_crawl(monkeypatch)
    # A document states a person's birth on that person's own row.
    # Whichever path the value arrives by -- a person fact, either side of
    # a parent-child fact, a sibling fact, a relative candidate -- its
    # citation is that one row, never the multi-row block the fact was
    # read in.
    rows = set(_SHEET_DOC.splitlines()) | set(_REG_DOC.splitlines())
    cited = {
        source.evidence_text
        for person in graph.people()
        for field in ("birth_year", "birth_place")
        for statement in person.statements_for(field)
        for source in statement.evidence
    }
    assert cited
    assert cited <= rows, cited - rows

# ---------------------------------------------------------------------------
# Marriage provenance (R031, M003/S01 T01): a family sheet whose marriage
# remark states the year and place must leave both fields' FactSource on
# graph.recorded_marriages(), citing the document and the block snippet
# the marriage rows were parsed from (D030: a marriage is a pair of rows,
# so the block is the honest granularity).
# ---------------------------------------------------------------------------

_MARRIAGE_SHEET_URL = "https://example.invalid/marriage_sheet.txt"

# Same column geometry as _BLOCK2; the m. remark sits on the husband row,
# exercising the "wife row first, husband row fallback" rule.
_MARRIAGE_BLOCK = [
    "husband:   Brenner        Otto              1902 Friedenstal            m. 1932 in Friedenstal",
    "wife:      Weber          Anna              1910 Neu Arzis",
    "children:                 Hans              1930 Friedenstal",
]
_MARRIAGE_SHEET = "\n".join(_MARRIAGE_BLOCK)


def _run_crawl_marriage(monkeypatch) -> PersonGraph:
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        if (given, surname) == ("Otto", "Brenner"):
            return [SearchHit(document_url=_MARRIAGE_SHEET_URL, snippet=_MARRIAGE_SHEET)]
        return []

    def fake_fetch_document(session, url, logger):
        return {_MARRIAGE_SHEET_URL: _MARRIAGE_SHEET}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Otto",
        surname="Brenner",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, logging.getLogger("test_crawl_fact_provenance"))


def test_marriage_provenance_carries_url_and_block_snippet(monkeypatch):
    graph = _run_crawl_marriage(monkeypatch)
    recorded = graph.recorded_marriages()
    assert len(recorded) == 1, f"expected exactly one recorded marriage, got {recorded}"
    a_id, b_id, year, place, prov = recorded[0]
    assert (year, place) == ("1932", "Friedenstal")
    names = {graph.get_person(pid).display_name() for pid in (a_id, b_id)}
    assert names == {"Otto Brenner", "Anna Weber"}, f"wrong couple recorded: {names}"
    # Both fields cite the MarriageFact's own document and the block
    # snippet it was parsed from: a marriage is stated by a pair of rows,
    # so no single row states it.
    assert prov == {
        "marriage_year": FactSource(_MARRIAGE_SHEET_URL, "\n".join(_MARRIAGE_BLOCK)[:400]),
        "marriage_place": FactSource(_MARRIAGE_SHEET_URL, "\n".join(_MARRIAGE_BLOCK)[:400]),
    }
