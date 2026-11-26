"""Spouse-emission correctness: one wife, one marriage edge (M070/S04).

A wife named under two source spellings can resolve to two same-name
identity nodes and record the SAME marriage fact twice. The second node is
order-dependent: the mention resolves to a fresh suffix because the
conflicting same-named default present at one moment is gone (or rejoined)
at the next. The fix reconciles a spouse mention with the subject's already
recorded spouse BEFORE minting, using positive birth-data agreement only
(the same ``_describe_conflict``/``_positive_birth_agreement`` vocabulary
the rest of the engine uses -- no edit distance, INV-02).

The seam test drives the real ``crawl.process_search_hit`` path with a
deliberately diverging resolver (monkeypatched ``resolve_identity_suffix``)
so the pre-fix duplicate is reproducible without depending on crawl order.
Synthetic pool names only (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_spouse_emission_correctness")

_URL = "https://example.invalid/fgs-spouse-emission.txt"

_SHEET_TEXT = (
    "husband:   Gruneberg       Daniel            13 Feb 1892 Neu Arzis             m. 31 May 1938 in Alt Arzis\n"
    "wife:      Quellenfeld         Elfriede          22 Aug 1914 Gnadental\n"
    "children:                  Otto             4 Nov 1939 Kaschpalat\n"
    "father:    Gruneberg       Gustav            1 Jan 1860 Neu Arzis\n"
    "mother:    Brauer          Wilhelmine        1 Jan 1862 Neu Arzis\n"
    "father:    Quellenfeld         Gustav            24 Jan 1892 Eigenheim\n"
    "mother:    Kessler         Elisabeth          1892 Gnadental\n"
)


def _seed_graph() -> tuple[PersonGraph, object, object]:
    """The husband and his already-recorded wife (the sheet's own row was
    processed earlier). One spouse edge, no marriage yet -- the document
    under test states the marriage."""
    graph = PersonGraph()
    table = load_variant_table()
    husband = graph.get_or_create_person("Daniel", "Gruneberg", table, 0)
    graph.merge_person_attrs(
        husband.id, birth_year="13 Feb 1892", birth_place="Neu Arzis",
    )
    wife = graph.get_or_create_person("Elfriede", "Quellenfeld", table, 1)
    graph.merge_person_attrs(
        wife.id, birth_year="22 Aug 1914", birth_place="Gnadental",
    )
    graph.add_relationship(Relationship(
        "spouse", husband.id, wife.id, 0.9,
        Evidence(
            document_url=_URL,
            search_name="Daniel Gruneberg",
            category="family-sheet",
            snippet_text="wife:      Quellenfeld         Elfriede          22 Aug 1914 Gnadental",
            pattern_name="family_sheet_spouse",
        ),
    ))
    return graph, husband, wife


def _run(graph, husband):
    table = load_variant_table()
    crawl.process_search_hit(
        graph, husband, "Daniel", "Gruneberg", _SHEET_TEXT, _URL, 0,
        config=None, variant_table=table, logger=_LOG, queue=None,
    )


def _diverging_resolver(monkeypatch):
    """The identity resolver keeps returning a birth-year suffix for the
    wife even though an agreeing recorded spouse already exists -- the
    order-dependent duplicate's route."""
    original = PersonGraph.resolve_identity_suffix

    def resolve(self, given, surname, variant_table, birth_year, birth_place,
                death_year=None, death_place=None, *, source_less=False):
        if given.lower() == "elfriede" and surname.lower() == "quellenfeld":
            return "1914"
        return original(
            self, given, surname, variant_table, birth_year, birth_place,
            death_year, death_place, source_less=source_less,
        )

    monkeypatch.setattr(PersonGraph, "resolve_identity_suffix", resolve)
    return resolve


def _wives(graph):
    return [
        p for p in graph.people()
        if p.primary_given.lower() == "elfriede"
        and p.primary_surname.lower() == "quellenfeld"
    ]


def _marriages_for(graph, person):
    return [m for m in graph.recorded_marriages() if person.id in m[:2]]


def test_one_wife_under_two_spellings_exports_one_node_and_one_marriage(monkeypatch):
    graph, husband, wife = _seed_graph()
    _diverging_resolver(monkeypatch)

    _run(graph, husband)

    wives = _wives(graph)
    assert [w.id for w in wives] == [wife.id], (
        "the already-recorded wife must be reopened, not duplicated"
    )
    assert len(_marriages_for(graph, husband)) == 1


def test_without_reconciliation_the_diverging_resolver_duplicates_the_wife(monkeypatch):
    """Non-vacuity: the same fixture WITHOUT the S04 guard reproduces the
    defect -- a second wife node for one marriage fact."""
    graph, husband, wife = _seed_graph()
    _diverging_resolver(monkeypatch)
    monkeypatch.setattr(crawl, "_recorded_agreeing_spouse", lambda *a, **k: None)

    _run(graph, husband)

    wives = _wives(graph)
    assert len(wives) == 2
    assert {w.id for w in wives} != {wife.id}


def test_reconciliation_declines_without_stated_birth_data():
    graph, husband, wife = _seed_graph()
    table = load_variant_table()
    assert crawl._recorded_agreeing_spouse(
        graph, husband.id, "Elfriede", "Quellenfeld", None, None, table,
    ) is None


def test_reconciliation_declines_on_a_disagreeing_birth_year():
    graph, husband, wife = _seed_graph()
    table = load_variant_table()
    assert crawl._recorded_agreeing_spouse(
        graph, husband.id, "Elfriede", "Quellenfeld", "1880", "Gnadental", table,
    ) is None


def test_reconciliation_declines_between_two_same_named_spouses():
    """Two same-named recorded spouses are a real serial-marriage shape;
    never pick one by mention."""
    graph, husband, wife = _seed_graph()
    table = load_variant_table()
    second = graph.get_or_create_person(
        "Elfriede", "Quellenfeld", table, 1, identity_suffix="1901",
    )
    graph.merge_person_attrs(
        second.id, birth_year="22 Aug 1914", birth_place="Gnadental",
    )
    graph.add_relationship(Relationship(
        "spouse", husband.id, second.id, 0.9,
        Evidence(
            document_url=_URL,
            search_name="Daniel Gruneberg",
            category="family-sheet",
            snippet_text="wife 2: ...",
            pattern_name="family_sheet_spouse",
        ),
    ))
    assert crawl._recorded_agreeing_spouse(
        graph, husband.id, "Elfriede", "Quellenfeld",
        "22 Aug 1914", "Gnadental", table,
    ) is None
