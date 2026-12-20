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

The second half pins the section-80 ROUTE: a children row's name-only
``m. <name>`` remark names the same wife under a different source spelling
than her own ``wife:`` row, states no birth data of its own, and is
emitted as a reconciliation-only candidate. It may reopen the recorded
spouse (one node, one edge) and is otherwise dropped -- a bare spelling
never mints a person.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl, crawl_identity, crawl_register_rows
from odessa_tool.extraction import extract_relatives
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
                death_year=None, death_place=None, death_context=None,
                fact_parent_names=None, fact_is_parent=False, *, source_less=False):
        if given.lower() == "elfriede" and surname.lower() == "quellenfeld":
            return "1914"
        return original(
            self, given, surname, variant_table, birth_year, birth_place,
            death_year, death_place, death_context, fact_parent_names,
            fact_is_parent, source_less=source_less,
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
    # Every module that calls the resolver binds its own name for it.
    for module in (crawl, crawl_identity, crawl_register_rows):
        monkeypatch.setattr(module, "_recorded_agreeing_spouse", lambda *a, **k: None)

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


# ---------------------------------------------------------------------------
# Section 80: the children row's name-only ``m. <name>`` remark
#
# The couple's own sheet names the wife in her ``wife:`` row; the husband's
# parents' sheet names the same wife in his children-row remark under a
# DIFFERENT given-name spelling, and states no birth data for her. Nothing
# here compares the two spellings (INV-02): the remark carries the record's
# own parenthetical as an alternate spelling, and reconciliation reopens the
# already-recorded wife through that stated spelling.
# ---------------------------------------------------------------------------

_COUPLE_SHEET_URL = "https://example.invalid/tannberg-couple-sheet.txt"
_PARENTS_SHEET_URL = "https://example.invalid/tannberg-parents-sheet.txt"

_COUPLE_SHEET = (
    "husband:   Tannberg       Emil            13 Feb 1892 Neu Arzis   m. 31 May 1938 in Alt Arzis\n"
    "wife:      Tannberg       Rosine            22 Aug 1914 Gnadental\n"
    "children:                 Otto              4 Nov 1939 Kaschpalat\n"
)

_PARENTS_SHEET = (
    "husband:   Tannberg       Gustav            1 Jan 1860 Neu Arzis\n"
    "wife:      Dornbrunn      Wilhelmine        1 Jan 1862 Neu Arzis\n"
    "children:                 Emil            13 Feb 1892 Neu Arzis   m. Lina (Rosine)Tannberg\n"
)

_BOTH_SHEETS = _COUPLE_SHEET + "\n" + _PARENTS_SHEET

_DATE_REMARK_SHEET = _PARENTS_SHEET.replace(
    "m. Lina (Rosine)Tannberg", "m. 31 May 1938 in Alt Arzis",
)


def _new_case() -> tuple[PersonGraph, object]:
    graph = PersonGraph()
    husband = graph.get_or_create_person("Emil", "Tannberg", load_variant_table(), 0)
    return graph, husband


def _apply(graph, person, text, url):
    crawl.process_search_hit(
        graph, person, "Emil", "Tannberg", text, url, 0,
        config=None, variant_table=load_variant_table(), logger=_LOG, queue=None,
    )


def _remark_wife_candidates(text: str):
    return [
        candidate for candidate in extract_relatives(
            text, "Emil", "Tannberg", _PARENTS_SHEET_URL,
        ).relatives
        if candidate.reconciliation_only
    ]


def _tannberg_wives(graph: PersonGraph):
    """The wife under either of the two source spellings. ``Lina`` and
    ``Rosine`` are not variant-table groups, so the pre-fix route cannot
    merge them by name alone -- only the remark's stated alternate can."""
    return [
        person for person in graph.people()
        if person.primary_surname.lower() == "tannberg"
        and person.primary_given.lower() in ("rosine", "lina")
    ]


def _strip_remark_guard(monkeypatch):
    """Re-emit a name-only remark in its PRE-fix shape: an ordinary,
    data-less spouse candidate with no source-stated alternates. That is
    the route that minted the second wife node, so the pin below proves the
    regression is non-vacuous."""
    original = crawl.extract_relatives

    def stripped(*args, **kwargs):
        result = original(*args, **kwargs)
        for candidate in result.relatives:
            if candidate.reconciliation_only:
                candidate.reconciliation_only = False
                candidate.alternate_names = ()
        return result

    monkeypatch.setattr(crawl, "extract_relatives", stripped)


def test_remark_under_a_second_spelling_exports_one_wife_and_one_marriage(caplog):
    caplog.set_level(logging.DEBUG)
    graph, husband = _new_case()
    _apply(graph, husband, _COUPLE_SHEET, _COUPLE_SHEET_URL)

    recorded = _tannberg_wives(graph)
    assert len(recorded) == 1, "the couple sheet records exactly one wife"
    wife_id = recorded[0].id

    subject = graph.get_person(husband.id)
    _apply(graph, subject, _PARENTS_SHEET, _PARENTS_SHEET_URL)

    wives = _tannberg_wives(graph)
    assert [wife.id for wife in wives] == [wife_id], (
        "the remark's spelling must reopen the recorded wife, not mint a "
        "second node for one marriage"
    )
    assert graph.spouses_of(subject.id) == [wife_id]
    assert len(graph.recorded_marriages()) == 1
    # The ledger shows the whole path: the remark reopened a recorded spouse
    # and the existing edge was kept, so no second edge was added.
    assert "action=reuse-recorded-spouse" in caplog.text
    assert "action=keep-single-edge" in caplog.text
    assert "action=drop-unreconciled-remark" not in caplog.text


def test_without_the_remark_guard_the_second_spelling_mints_a_false_wife(monkeypatch):
    """Non-vacuity: with the pre-fix emission shape the SAME two documents
    leave two wife nodes and two spouse edges for one marriage fact."""
    graph, husband = _new_case()
    _apply(graph, husband, _COUPLE_SHEET, _COUPLE_SHEET_URL)
    _strip_remark_guard(monkeypatch)

    subject = graph.get_person(husband.id)
    _apply(graph, subject, _PARENTS_SHEET, _PARENTS_SHEET_URL)

    wives = _tannberg_wives(graph)
    assert {wife.primary_given for wife in wives} == {"Rosine", "Lina"}
    assert len(graph.spouses_of(subject.id)) == 2


def test_bare_remark_spelling_mints_no_false_wife(caplog):
    """A remark whose spelling no recorded spouse carries names nobody this
    crawl can place: zero new people, zero edges, zero marriages."""
    caplog.set_level(logging.DEBUG)
    graph, husband = _new_case()

    _apply(graph, husband, _PARENTS_SHEET, _PARENTS_SHEET_URL)

    assert [p for p in graph.people() if p.primary_given.lower() == "lina"] == []
    assert _tannberg_wives(graph) == []
    assert graph.spouses_of(husband.id) == []
    assert graph.recorded_marriages() == []
    assert "action=drop-unreconciled-remark" in caplog.text


def test_remark_states_both_spellings_and_takes_the_sheets_own_spouse_row():
    """One document carrying both the remark and the wife's own row: the
    remark is emission-mode reconciliation-only, carries the record's own
    alternate spelling, and takes the sheet row's birth data (the row is the
    authority for that person)."""
    candidates = _remark_wife_candidates(_BOTH_SHEETS)

    assert len(candidates) == 1
    remark = candidates[0]
    assert remark.pattern_name == "family_sheet_spouse_remark"
    assert remark.relation_type == "spouse"
    assert remark.raw_name == "Lina Tannberg"
    assert remark.alternate_names == ("Rosine Tannberg",)
    assert (remark.birth_year, remark.birth_place) == ("22 Aug 1914", "Gnadental")


def test_marriage_date_remark_is_never_a_spouse_name():
    """``m. 31 May 1938`` states the child's marriage DATE, not a spouse
    name: no reconciliation-only candidate is emitted for it."""
    assert _remark_wife_candidates(_DATE_REMARK_SHEET) == []
