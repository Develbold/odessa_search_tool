"""M063/S02 row-provenance guards, end to end through the real orchestrator.

Two default-ON, flag-gated guards are pinned here with a synthetic battery
run through ``crawl.run_crawl`` over a stubbed transport (the protocol of
tests/test_crawl_fact_provenance.py: monkeypatched ``discover_form``,
``search_all_categories`` and ``fetch_document``).

Guard 1 -- childlist-row fact provenance
    A two-wife compilation (document A) has a dataless wife 1 whose couple
    has a dated child; a different family sheet (document B) carries a bare
    child-list row (empty surname cell, sibling context) whose given name
    matches wife 1 and whose stated birth year contradicts her dated child.
    Default: the row-foreign birth fact is withheld, wife 1 keeps her
    spouse edge and gains an INV-03 note; the ledger line names no name.
    ``childlist_row_provenance=False`` restores today's pass-through.

    No bundled parser emits a ``PersonFact`` whose per-field evidence row
    begins with the empty surname cell's leading separator (MEM971 / T01
    Known Issues), so document B's fact enters through the extraction seam
    -- exactly as T01's end-to-end smoke did -- while the document text
    carries the same child list.

Guard 2 -- surname-harvest filter
    A subject row sits beside neighbour-family rows carrying ``geb. X`` /
    ``verh. X`` markers, and the subject has a recorded marriage. Default:
    only the own-cell surname and the recorded-marriage partner's surname
    survive; ``surname_harvest_guard=False`` restores today's full harvest.

Every name is drawn from ``scripts/scan_personal_data.py`` SYNTHETIC_POOL
(INV-05). Notes and ledger lines are asserted name-free.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import ExtractionResult, PersonFact
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship, SearchHit
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_row_provenance_guards")

# ---------------------------------------------------------------------------
# Guard 1 fixtures
# ---------------------------------------------------------------------------

_DOC_A_URL = "https://example.invalid/row_prov_a.txt"
_DOC_B_URL = "https://example.invalid/row_prov_b.txt"

# Document A: the two-wife compilation. Wife 1's row states NO birth data
# (dataless); the couple's children are dated, which is the contradiction
# premise document B's foreign birth year violates (1906 - 1900 < 12).
_DOC_A = "\n".join(
    [
        "Family group sheet extract, Sterbweideenstal (R. Vennhaus)",
        "",
        "husband:   Brenner       Otto        1880 Sterbweideenstal",
        "wife 1:    Kessler       Marta",
        "wife 2:    Weber         Katharina   1890 Neu Arzis          m. 1905",
        "children:                 Hans        1906 Sterbweideenstal",
        "                          Anna        1909 Sterbweideenstal",
    ]
)

# Document B: a DIFFERENT family's sheet. Its bare children list carries no
# surname cell -- two sibling tokens, one of them the given name that collides
# with wife 1 -- and the stated birth year contradicts her dated child.
_DOC_B = "\n".join(
    [
        "Family group sheet extract, Tarutino (R. Vennhaus)",
        "",
        "husband:   Steinke       Sterbweiderich   1860 Sterbweideenstal",
        "wife:      Quellenfeld   Katharina   1865 Sterbweideenstal",
        "children:                 Marta       1900 Sterbweideenstal",
        "                          Otto        1903 Sterbweideenstal",
    ]
)

# The census detector's shape (a row whose empty surname cell is a leading
# separator) rendered over document B's own child list. Injected at the
# extraction seam because today's parsers cite the whole line instead
# (MEM971); the names and years are document B's own.
_BARE_CHILD_LIST_ROW = ", Marta 1900, Otto 1903"


def _fake_extract_factory(real_extract):
    """Delegate to the real extractor everywhere but document B, whose bare
    child-list fact enters through this seam (see the module docstring)."""

    def fake_extract(
        document_text, subject_given, subject_surname, document_url, **kwargs,
    ):
        if document_url == _DOC_B_URL:
            result = ExtractionResult()
            result.person_facts.append(
                PersonFact(
                    "Marta Kessler",
                    "1900",
                    None,
                    None,
                    None,
                    None,
                    None,
                    False,
                    document_url=_DOC_B_URL,
                    evidence={"birth_year": _BARE_CHILD_LIST_ROW},
                )
            )
            return result
        return real_extract(
            document_text, subject_given, subject_surname, document_url, **kwargs,
        )

    return fake_extract


def _run_guard1(monkeypatch, *, guard_on: bool) -> PersonGraph:
    documents = {_DOC_A_URL: _DOC_A, _DOC_B_URL: _DOC_B}

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Otto", "Brenner"):
            # Document A first: its spouse edge must exist before the
            # foreign document's fact lands on the same identity.
            return [
                SearchHit(document_url=_DOC_A_URL, snippet=_DOC_A),
                SearchHit(document_url=_DOC_B_URL, snippet=_DOC_B),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)
    monkeypatch.setattr(
        crawl, "extract_relatives", _fake_extract_factory(crawl.extract_relatives),
    )

    config = CrawlConfig(
        given_name="Otto",
        surname="Brenner",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
        childlist_row_provenance=guard_on,
    )
    return crawl.run_crawl(config, _LOG)


def _only_person(graph: PersonGraph, given: str, surname: str):
    matches = [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]
    assert len(matches) == 1, (
        f"expected exactly one {given} {surname}, got "
        f"{[person.display_name() for person in matches]}"
    )
    return matches[0]


def _spouse_relationship(graph: PersonGraph, person_id: str):
    incident = [
        rel for rel in graph.relationships()
        if rel.type == "spouse" and person_id in (rel.person_a, rel.person_b)
    ]
    assert len(incident) == 1, f"expected exactly one spouse edge, got {incident}"
    return incident[0]


def _ledger_lines(caplog, marker: str) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if marker in record.getMessage()
    ]


def test_guard1_withholds_the_bare_child_list_birth_fact_by_default(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    graph = _run_guard1(monkeypatch, guard_on=True)

    marta = _only_person(graph, "Marta", "Kessler")
    # The row-foreign birth fact never fused onto her.
    assert marta.birth_year is None
    assert marta.birth_place is None
    # INV-03: she keeps her node, her sex from her own row, and her spouse
    # edge recorded from document A -- the rejected fact drops nothing.
    assert marta.sex == "F"
    spouse_rel = _spouse_relationship(graph, marta.id)
    assert spouse_rel.evidence.document_url == _DOC_A_URL
    partner = graph.get_person(
        spouse_rel.person_b if spouse_rel.person_a == marta.id else spouse_rel.person_a
    )
    assert partner.primary_given == "Otto"
    assert partner.primary_surname == "Brenner"

    # The withhold carries an INV-03 note naming the withheld field and the
    # source URL, never a name.
    notes = [note for note in marta.notes if "bare child-list row" in note]
    assert len(notes) == 1, marta.notes
    assert "birth_year" in notes[0]
    assert _DOC_B_URL in notes[0]
    assert "Marta" not in notes[0] and "Kessler" not in notes[0]

    # One name-free ledger line records the refusal.
    lines = _ledger_lines(caplog, "[fact-provenance]")
    assert len(lines) == 1, lines
    assert "action=withhold" in lines[0]
    assert "reason=bare-child-list-row-on-spouse-identity" in lines[0]
    assert "fields=birth_year" in lines[0]
    assert "Marta" not in lines[0] and "Kessler" not in lines[0]


def test_guard1_rollback_restores_the_row_foreign_birth_fact(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    graph = _run_guard1(monkeypatch, guard_on=False)

    marta = _only_person(graph, "Marta", "Kessler")
    # --no-childlist-row-provenance restores the pre-M063 pass-through.
    assert marta.birth_year == "1900"
    assert not [note for note in marta.notes if "bare child-list row" in note]
    assert _ledger_lines(caplog, "[fact-provenance]") == []
    # The spouse edge was never in question; the rollback changes nothing
    # about identity or topology.
    spouse_rel = _spouse_relationship(graph, marta.id)
    assert spouse_rel.evidence.document_url == _DOC_A_URL


def test_guard1_fixture_premise_dated_child_contradicts_the_foreign_year(monkeypatch):
    graph = _run_guard1(monkeypatch, guard_on=True)
    hans = _only_person(graph, "Hans", "Brenner")
    # The contradiction premise: her dated child is 1906 while the foreign
    # row claims 1900 -- six years, below MIN_PARENT_CHILD_GAP_YEARS (12).
    assert hans.birth_year == "1906"
    assert 1906 - 1900 < 12


# ---------------------------------------------------------------------------
# Guard 2 fixtures
# ---------------------------------------------------------------------------

_HARVEST_URL = "https://example.invalid/surname_harvest.txt"

# The subject's own row plus neighbour-family rows in ONE paragraph, so the
# page-neighbour `geb. X` / `verh. X` markers all fall inside the subject's
# extraction window. "geb. Brenner" is the subject's recorded-marriage
# partner surname (legitimately kept); "verh. Steinke" is a neighbour's
# married name (harvested and withheld by default).
_HARVEST_DOC = "\n".join(
    [
        "Family group sheet extract, Sterbweideenstal (R. Vennhaus)",
        "",
        "husband:   Brenner       Otto        1880 Sterbweideenstal",
        "wife:      Keller        Anna        1885 Neu Arzis          m. 1902",
        "children:                 Hans        1905 Sterbweideenstal",
        "husband:   Kienholz      Sterbweiderich   1870 Sterbweideenstal",
        "wife:      Quellenfeld   Katharina   1875 Sterbweideenstal        geb. Brenner",
        "children:                 Emma        1900 Sterbweideenstal",
        "husband:   Steinke       Georg       1865 Sterbweideenstal",
        "wife:      Kessler       Marta       1870 Sterbweideenstal        verh. Steinke",
        "children:                 Otto        1895 Sterbweideenstal",
    ]
)


def _run_guard2(monkeypatch, *, guard_on: bool) -> PersonGraph:
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Anna", "Keller"):
            return [SearchHit(document_url=_HARVEST_URL, snippet=_HARVEST_DOC)]
        return []

    def fake_fetch_document(session, url, logger):
        return _HARVEST_DOC if url == _HARVEST_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Anna",
        surname="Keller",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
        surname_harvest_guard=guard_on,
    )
    return crawl.run_crawl(config, _LOG)


def test_guard2_keeps_only_own_cell_and_recorded_marriage_surnames(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    graph = _run_guard2(monkeypatch, guard_on=True)

    anna = _only_person(graph, "Anna", "Keller")
    # Own-cell "Keller" and the recorded-marriage partner's "Brenner" stay;
    # the neighbour row's "verh. Steinke" is withheld.
    assert anna.surnames == {"Keller", "Brenner"}

    # The recorded marriage is the reason "Brenner" is legitimate.
    spouse_rel = _spouse_relationship(graph, anna.id)
    partner = graph.get_person(
        spouse_rel.person_b if spouse_rel.person_a == anna.id else spouse_rel.person_a
    )
    assert (partner.primary_given, partner.primary_surname) == ("Otto", "Brenner")

    # INV-03 note names the removed count only -- never a surname.
    notes = [note for note in anna.notes if "harvested from page neighbours" in note]
    assert len(notes) == 1, anna.notes
    assert "1 surname spelling(s)" in notes[0]
    assert "Steinke" not in notes[0] and "Keller" not in notes[0]

    # One name-free ledger line records the removal count.
    lines = _ledger_lines(caplog, "[surname-harvest]")
    assert len(lines) == 1, lines
    assert "action=withhold" in lines[0]
    assert "removed=1" in lines[0]
    assert "Steinke" not in lines[0] and "Keller" not in lines[0]


def test_guard2_rollback_restores_the_harvested_surname(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    graph = _run_guard2(monkeypatch, guard_on=False)

    anna = _only_person(graph, "Anna", "Keller")
    # --no-surname-harvest-guard restores today's full harvest.
    assert anna.surnames == {"Keller", "Brenner", "Steinke"}
    assert not [note for note in anna.notes if "harvested from page neighbours" in note]
    assert _ledger_lines(caplog, "[surname-harvest]") == []


def test_guard2_subject_marriage_stays_recorded_under_the_guard(monkeypatch):
    graph = _run_guard2(monkeypatch, guard_on=True)
    anna = _only_person(graph, "Anna", "Keller")
    recorded = graph.recorded_marriages()
    assert len(recorded) == 1, recorded
    first, second, year, _place, _prov = recorded[0]
    assert {graph.get_person(first).primary_given, graph.get_person(second).primary_given} == {
        "Otto", "Anna",
    }
    assert year == "1902"
    assert anna.id in (first, second)


# ---------------------------------------------------------------------------
# Structural discriminators (negative boundary coverage)
#
# Both guards act on an exact structural signal, never a name measurement: the
# child-list detector needs an empty surname cell AND sibling context, and the
# spouse predicate needs a DIFFERENT recorded document. These boundaries are
# what keep the default-on guards inert on ordinary rows.
# ---------------------------------------------------------------------------


def test_bare_child_list_detector_requires_a_sibling_list():
    assert crawl._is_bare_child_list_evidence(_BARE_CHILD_LIST_ROW) is True
    # One child after the empty surname cell is not a sibling list.
    assert crawl._is_bare_child_list_evidence(", Marta 1900") is False
    # A row whose leading cell names a person is the sibling guard's job.
    assert crawl._is_bare_child_list_evidence("Kessler, Marta 1900") is False
    # A labelled row, an empty string and a dateless list are all silence.
    assert crawl._is_bare_child_list_evidence("children:   Marta  1900") is False
    assert crawl._is_bare_child_list_evidence("") is False
    assert crawl._is_bare_child_list_evidence(", 1900; 1903") is False


def test_spouse_identity_predicate_requires_a_foreign_document():
    variant_table = load_variant_table()
    graph = PersonGraph()
    husband = graph.get_or_create_person("Otto", "Brenner", variant_table, 1)
    wife = graph.get_or_create_person("Marta", "Kessler", variant_table, 1)
    graph.add_relationship(
        Relationship(
            person_a=husband.id,
            person_b=wife.id,
            type="spouse",
            confidence=0.9,
            evidence=Evidence(
                document_url=_DOC_A_URL,
                search_name="subject",
                category="family sheet",
                snippet_text="husband: Brenner Otto wife 1: Kessler Marta",
                pattern_name="family_sheet_spouse",
            ),
        )
    )
    # A fact from another document may be the bare child-list shape; the
    # same document's own row never trips the guard.
    assert crawl._fact_lands_on_recorded_spouse_identity(graph, wife.id, _DOC_B_URL) is True
    assert crawl._fact_lands_on_recorded_spouse_identity(graph, wife.id, _DOC_A_URL) is False
    # A person with no spouse edge is unaffected.
    stranger = graph.get_or_create_person("Hans", "Weber", variant_table, 1)
    assert crawl._fact_lands_on_recorded_spouse_identity(graph, stranger.id, _DOC_B_URL) is False
