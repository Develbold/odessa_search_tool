"""Year-level corroboration vote (D075) in PersonGraph._apply_date_plurality.

The M006 per-value plurality tally counts raw value strings, so two
documents stating the same YEAR in different shapes ("18 Jan 1908" vs bare
"1908") never aggregate: each 1908 shape counted alone, and a first-stated
outlier year kept the field -- the recorded shape-split failure behind
S02's goal. The fix is a two-tier policy inside _apply_date_plurality:

- same stated year (or an unreadable shape): the M006 per-value policy
  byte-for-byte -- same counts, same note text with no document names;
- differing stated years: a corroboration vote over the machinery's own
  _extract_year -- values group by the year they state, each year's vote
  is its distinct citing document_urls (with the same anonymous-1 floor),
  and a strictly more-corroborated challenger year swaps in the tipper's
  value and citation (R016 winner-record rule, unchanged).

Boundaries pinned in this battery: 1-v-1 ties keep the first-stated value
and 2-v-2 ties keep the incumbent (no oscillation), one document counts
once however many shapes it states, far-year conflicts
(> CONFLICTING_YEAR_GAP_THRESHOLD) never vote (_describe_conflict's split
gate runs before any voting and still owns them), and the vote never
splits or rejoins anything (one node, INV-02/INV-03) -- the identity
machinery is untouched.

The battery follows the plurality-section style of tests/test_graph.py;
every name is invented (INV-05), so any resemblance to a real family is
coincidence by construction.
"""

import logging

from gedcom.parser import Parser

from odessa_tool import crawl, review_replay as rr
from odessa_tool.config import CrawlConfig
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource, SearchHit
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

_LOG = logging.getLogger("test_corroboration_vote")

_SRC_A = FactSource("https://example.invalid/vote_a.txt", "row a")
_SRC_B = FactSource("https://example.invalid/vote_b.txt", "row b")
_SRC_C = FactSource("https://example.invalid/vote_c.txt", "row c")
_SRC_D = FactSource("https://example.invalid/vote_d.txt", "row d")

_GIVEN = "Magdalene"
_SURNAME = "Steinmark"


def _disagree_note(person) -> str:
    return next(n for n in person.notes if n.startswith("Sources disagree on birth"))


def test_year_vote_corroborated_majority_beats_first_stated_outlier():
    """The recorded shape-split: two documents corroborate year 1908 at two
    shapes while a first-stated 1906 outlier kept the field under the
    per-value tally (each 1908 shape counted alone). The year-vote ties on
    shape B alone, then shape C tips year 1908 to 2 sources > 1 and wins."""
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1906", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jan 1908", fact_sources={"birth_year": _SRC_B})
    assert p.birth_year == "1906", "a 1-v-1 year tie keeps the first-stated year"
    g.merge_person_attrs(p.id, birth_year="1908", fact_sources={"birth_year": _SRC_C})
    assert p.birth_year == "1908", (
        "the year stated by 2 documents must beat the first-stated outlier "
        "however the 1908 shapes are split"
    )


def test_year_vote_records_the_vote_tipper_s_citation():
    """R016 winner-record across a year vote: the tie keeps doc A's citation;
    the tipping merge replaces it with the tipper's FactSource."""
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1906", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jan 1908", fact_sources={"birth_year": _SRC_B})
    assert p.fact_provenance["birth_year"] == _SRC_A, "a losing challenger wins no provenance"
    g.merge_person_attrs(p.id, birth_year="1908", fact_sources={"birth_year": _SRC_C})
    assert p.fact_provenance["birth_year"] == _SRC_C, (
        "the vote-tipper's citation is the recorded one after the swap"
    )


def test_year_vote_note_names_every_document_once_per_field():
    """The year-vote note is the review surface: every value listed with its
    distinct-document count, every citing document URL named, the prefix and
    tail kept, and ONE note per field -- replaced, never accumulated."""
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1906", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jan 1908", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="1908", fact_sources={"birth_year": _SRC_C})
    note = _disagree_note(p)
    assert note.startswith("Sources disagree on birth year: ")
    assert note.endswith("Verify against the source documents.")
    assert "1906" in note and "18 Jan 1908" in note and "'1908'" in note, (
        "every cited value is listed"
    )
    assert _SRC_A.document_url in note
    assert _SRC_B.document_url in note
    assert _SRC_C.document_url in note
    assert "2 sources" in note, "the winning year's corroboration count is stated"
    assert "corroborated by 2 sources vs 1" in note
    assert "swapped to plurality value '1908'" in note
    # Most-corroborated year first, then year, then value count, then value:
    # the 1908 entries precede the 1906 entry.
    assert note.index("'18 Jan 1908'") < note.index("'1906'")
    assert note.index("'1908' (1 source") < note.index("'1906'")
    assert sum(1 for n in p.notes if n.startswith("Sources disagree on birth year")) == 1


def test_same_year_day_disagreement_keeps_the_m006_per_value_note():
    """Boundary pin: same stated year, disagreeing day -- the reviewed M006
    per-value policy byte-for-byte, including note text with NO document
    names (that note format was already reviewed and accepted)."""
    g = PersonGraph()
    p = g.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Mar 1862", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_C})
    assert p.birth_year == "18 Mar 1862"
    note = next(
        n for n in p.notes if n.startswith("Sources disagree on birth date")
    )
    assert note == (
        "Sources disagree on birth date (day differs): "
        "'18 Mar 1862' (2 sources), '1 Mar 1862' (1 source) "
        "-- swapped to plurality value '18 Mar 1862'. "
        "Verify against the source documents."
    )


def test_one_v_one_year_tie_keeps_the_first_stated_year():
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1906", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="1907", fact_sources={"birth_year": _SRC_B})
    assert p.birth_year == "1906"
    assert "keeping the first" in _disagree_note(p)


def test_two_v_two_year_tie_keeps_the_incumbent_without_oscillating():
    """Equal corroboration on both sides never swaps -- the stored year must
    stop moving once the votes tie."""
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1901", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="1901", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="1911", fact_sources={"birth_year": _SRC_C})
    assert p.birth_year == "1901", "2 corroborated years beat 1"
    g.merge_person_attrs(p.id, birth_year="1911", fact_sources={"birth_year": _SRC_D})
    assert p.birth_year == "1901", "a 2-v-2 tie keeps the incumbent -- no oscillation"
    assert "keeping the plurality value" in _disagree_note(p)


def test_one_document_stating_two_shapes_of_one_year_counts_once():
    """Distinct-url semantics carry through the vote: the same document
    citing both 1908 shapes still leaves year 1908 at ONE source."""
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1906", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jan 1908", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="1908", fact_sources={"birth_year": _SRC_B})
    assert p.birth_year == "1906", "two shapes of one year from ONE document still tie 1-v-1"


def test_year_vote_wins_regardless_of_arrival_order():
    """The corroborated year wins whichever shape stated it first."""
    docs = {
        "a": ("1906", _SRC_A),
        "b": ("18 Jan 1908", _SRC_B),
        "c": ("1908", _SRC_C),
    }
    for order in (("a", "b", "c"), ("c", "b", "a"), ("b", "c", "a"), ("c", "a", "b")):
        g = PersonGraph()
        p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
        for key in order:
            value, src = docs[key]
            g.merge_person_attrs(p.id, birth_year=value, fact_sources={"birth_year": src})
        assert p.birth_year in ("1908", "18 Jan 1908"), (
            f"arrival order {order}: year 1908 must end up recorded, "
            f"not {p.birth_year!r}"
        )
        assert p.birth_year != "1906"
        assert len(list(g.people())) == 1


def test_far_year_shape_variants_never_vote():
    """Far-year conflicts (> CONFLICTING_YEAR_GAP_THRESHOLD) stay the
    _describe_conflict split gate's territory whatever shape they take: no
    corroboration vote, no 'Sources disagree' note, no swap."""
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1906", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="1950", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="1 Jan 1950", fact_sources={"birth_year": _SRC_C})
    assert p.birth_year == "1906", "a far-year conflict never swaps"
    assert not any(n.startswith("Sources disagree") for n in p.notes)
    assert any("conflicting birth year '1906' vs '1950'" in n for n in p.notes)
    assert any("conflicting birth year '1906' vs '1 Jan 1950'" in n for n in p.notes)


def test_no_extractable_year_falls_back_to_per_value_plurality():
    """A shape the machinery cannot read a year from stays on tier 1
    (per-value plurality): no crash, no year vote, no document names."""
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="unbekannt", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="1906", fact_sources={"birth_year": _SRC_B})
    assert p.birth_year == "unbekannt", "an unreadable incumbent simply ties and keeps"
    g.merge_person_attrs(p.id, birth_year="1907", fact_sources={"birth_year": _SRC_C})
    assert p.birth_year == "unbekannt", "the fallback keeps the first on the tie"
    note = _disagree_note(p)
    assert "unbekannt" in note and "'1906'" in note and "'1907'" in note
    assert "keeping the first" in note
    assert "https://example.invalid" not in note, "the M006 format names no documents"
    # Challenger-side fallback too: an unreadable challenger never votes.
    g2 = PersonGraph()
    q = g2.get_or_create_person("Otto", "Kienholz", VARIANTS, 0)
    g2.merge_person_attrs(q.id, birth_year="1906", fact_sources={"birth_year": _SRC_A})
    g2.merge_person_attrs(q.id, birth_year="unbekannt", fact_sources={"birth_year": _SRC_B})
    assert q.birth_year == "1906"
    assert "https://example.invalid" not in _disagree_note(q)


def test_death_year_gets_the_same_vote():
    """The vote machinery is per-field: death_year votes by year exactly as
    birth_year does."""
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, death_year="1974", fact_sources={"death_year": _SRC_A})
    g.merge_person_attrs(p.id, death_year="18 Jun 1976", fact_sources={"death_year": _SRC_B})
    assert p.death_year == "1974"
    g.merge_person_attrs(p.id, death_year="1976", fact_sources={"death_year": _SRC_C})
    assert p.death_year == "1976"
    assert p.fact_provenance["death_year"] == _SRC_C
    note = next(
        n for n in p.notes if n.startswith("Sources disagree on death year")
    )
    assert "year 1976 corroborated by 2 sources vs 1" in note
    assert _SRC_C.document_url in note


def test_the_vote_never_splits_the_person():
    """A year vote is a merge-layer decision only: exactly one node, and no
    identity-split note -- INV-02/INV-03 shape untouched (the identity
    machinery does not see the vote at all)."""
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1906", birth_place="Kaselau", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jan 1908", birth_place="Kaselau", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="1908", birth_place="Kaselau", fact_sources={"birth_year": _SRC_C})
    assert p.birth_year == "1908"
    assert len(list(g.people())) == 1, "the vote must never mint a second node"
    assert not any(n.startswith("Identity kept distinct") for n in p.notes)


def test_year_vote_note_still_parses_as_an_identity_note():
    """Mirror of the parse pin in tests/test_review_replay.py: the year-vote
    note keeps the 'Sources disagree on' prefix, so
    review_replay.parse_warning_note still classifies it KIND_IDENTITY_NOTE
    (the review harness's identity-note class keeps recognizing the longer
    URL-bearing format)."""
    g = PersonGraph()
    p = g.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1906", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Jan 1908", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="1908", fact_sources={"birth_year": _SRC_C})
    note = _disagree_note(p)
    parsed = rr.parse_warning_note(note, VARIANTS)
    assert parsed is not None
    assert parsed.kind == rr.KIND_IDENTITY_NOTE
    assert parsed.reason == note
    # The same-year tier's untouched note parses identically.
    same_year_note = _disagree_note(
        _same_year_person()
    )
    assert rr.parse_warning_note(same_year_note, VARIANTS).kind == rr.KIND_IDENTITY_NOTE


# ---------------------------------------------------------------------------
# End to end (D075): the vote through the REAL crawl orchestrator, and the
# corroborated year surviving into a python-gedcom round-trip.
# ---------------------------------------------------------------------------
_E2E_HUSBAND_GIVEN = "Otto"
_E2E_HUSBAND_SURNAME = "Ahrensfeld"
_E2E_WIFE_GIVEN = "Marta"
_E2E_WIFE_SURNAME = "Winteraue"
_E2E_PLACE = "Kassel"

_E2E_URL_A = "https://example.invalid/vote_e2e_a.txt"
_E2E_URL_B = "https://example.invalid/vote_e2e_b.txt"
_E2E_URL_C = "https://example.invalid/vote_e2e_c.txt"


def _e2e_sheet(child_given: str, child_year: str, wife_birth: str) -> str:
    """One family-group sheet naming the same synthetic couple -- the sheet
    shape tests/test_date_conflict_disposition.py commits, with the wife's
    birth value the only branch variable and child years chosen so every
    parent/child gap stays inside sanity's plausible band (12..52y),
    whatever year the vote ends up storing."""
    return (
        f"husband:   {_E2E_HUSBAND_SURNAME}       {_E2E_HUSBAND_GIVEN}          1890 {_E2E_PLACE}\n"
        f"wife:      {_E2E_WIFE_SURNAME}       {_E2E_WIFE_GIVEN}          {wife_birth} {_E2E_PLACE}\n"
        f"children:                  {child_given}          {child_year} {_E2E_PLACE}\n"
    )


def _run_vote_sheet_crawl(monkeypatch, doc_a: str, doc_b: str, doc_c: str) -> PersonGraph:
    """The three-entry-point stub protocol of
    tests/test_date_conflict_disposition.py::_run_three_sheet_crawl:
    monkeypatch exactly the three crawl.* entry points whose default
    implementations touch the network (discover_form,
    search_all_categories, fetch_document), so no request ever leaves the
    process. All three sheets are hits for the couple's own search -- the
    recorded finding's shape (one couple, many same-page sheets)."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        if (given, surname) == (_E2E_HUSBAND_GIVEN, _E2E_HUSBAND_SURNAME):
            return [
                SearchHit(document_url=_E2E_URL_A, snippet=doc_a),
                SearchHit(document_url=_E2E_URL_B, snippet=doc_b),
                SearchHit(document_url=_E2E_URL_C, snippet=doc_c),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {_E2E_URL_A: doc_a, _E2E_URL_B: doc_b, _E2E_URL_C: doc_c}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_E2E_HUSBAND_GIVEN,
        surname=_E2E_HUSBAND_SURNAME,
        max_tree_search_depth=1,
        max_requests=15,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOG)


def _reassembled_note_text(note_elem) -> str:
    """Convention helper from tests/test_gedcom_export.py: _add_text writes
    values longer than _MAX_LINE_VALUE_LEN (200) as CONC/CONT continuation
    records, and python-gedcom's get_value() returns only the first chunk
    -- so the honest read of a long NOTE reassembles its continuations."""
    parts = [note_elem.get_value() or ""]
    for child in note_elem.get_child_elements():
        if child.get_tag() == "CONT":
            parts.append("\n" + (child.get_value() or ""))
        elif child.get_tag() == "CONC":
            parts.append(child.get_value() or "")
    return "".join(parts)


def _assert_no_dangling_pointers(path) -> None:
    """The round-trip helper convention from
    tests/test_date_conflict_disposition.py: the file parses and every
    FAMC/FAMS/HUSB/WIFE/CHIL pointer resolves."""
    parser = Parser()
    parser.parse_file(str(path), strict=False)
    root = parser.get_root_child_elements()
    indi_pointers = {e.get_pointer() for e in root if e.get_tag() == "INDI"}
    fam_pointers = {e.get_pointer() for e in root if e.get_tag() == "FAM"}
    assert indi_pointers
    for indi in (e for e in root if e.get_tag() == "INDI"):
        for child in indi.get_child_elements():
            if child.get_tag() in ("FAMC", "FAMS"):
                assert child.get_value() in fam_pointers
    for fam in (e for e in root if e.get_tag() == "FAM"):
        for child in fam.get_child_elements():
            if child.get_tag() in ("HUSB", "WIFE", "CHIL"):
                assert child.get_value() in indi_pointers


def test_corroboration_vote_survives_the_real_crawl_and_reaches_the_gedcom(
    monkeypatch, tmp_path
):
    """End to end (D075): three same-couple family sheets feed the REAL
    crawl orchestrator -- doc A states the wife's birth as bare "1906",
    doc B as "18 Jan 1908" and doc C as bare "1908" -- two different 1908
    shapes against a first-stated outlier, the exact shape-split that
    defeated the M006 per-value tally. Pre-fix direction: under the
    per-value tally this exact scenario kept '1906' -- each 1908 shape
    arrived with one citation of its own, both 1908 challenges tied
    1-v-1 against the incumbent, and the first-stated year kept the
    field. Under the vote, the two 1908-shape citations corroborate one
    year -- distinct document_urls are the unit, shapes are not -- the
    tipping merge wins 2 sources vs 1, and the corroborated year
    survives identity routing, the graph note, and the written GEDCOM.
    The export-level note must round-trip through python-gedcom, because
    the URL-bearing note CONC-chunks at 200 chars and a raw-line grep
    would read only the first chunk."""
    doc_a = _e2e_sheet("Friedrich", "1930", "1906")
    doc_b = _e2e_sheet("Anna", "1932", "18 Jan 1908")
    doc_c = _e2e_sheet("Konrad", "1934", "1908")
    graph = _run_vote_sheet_crawl(monkeypatch, doc_a, doc_b, doc_c)

    wives = [
        p for p in graph.people()
        if p.primary_given == _E2E_WIFE_GIVEN and p.primary_surname == _E2E_WIFE_SURNAME
    ]
    assert len(wives) == 1, "the corroboration vote never splits the person (INV-02)"
    wife = wives[0]
    assert wife.birth_year == "1908", (
        "a 1908 statement must win: two documents corroborate year 1908 at "
        "two shapes while the bare '1906' outlier is first-stated"
    )
    assert wife.fact_provenance["birth_year"].document_url == _E2E_URL_C, (
        "R016 winner-record: the recorded citation is the vote-tipper's "
        "document (doc C's merge tipped the vote)"
    )

    note = next(
        n for n in wife.notes if n.startswith("Sources disagree on birth year")
    )
    assert note.startswith("Sources disagree on birth year: ")
    assert note.endswith("Verify against the source documents.")
    assert "'1906'" in note and "'18 Jan 1908'" in note and "'1908' (1 source" in note, (
        "the note lists every cited value"
    )
    for url in (_E2E_URL_A, _E2E_URL_B, _E2E_URL_C):
        assert url in note, "the note names every citing document"
    assert "swapped to plurality value '1908'" in note
    assert "corroborated by 2 sources vs 1" in note
    # Most-corroborated year first: the 1908 entries precede the 1906 entry.
    assert note.index("'18 Jan 1908'") < note.index("'1906'")
    assert note.index("'1908' (1 source") < note.index("'1906'")
    assert sum(1 for n in wife.notes if n.startswith("Sources disagree")) == 1, (
        "still ONE note per field -- replaced, never accumulated"
    )
    parsed = rr.parse_warning_note(note, VARIANTS)
    assert parsed is not None
    assert parsed.kind == rr.KIND_IDENTITY_NOTE, (
        "the longer URL-bearing note is still the review harness's "
        "identity-note class"
    )

    out = tmp_path / "corroboration_e2e.ged"
    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)
    text = out.read_text(encoding="utf-8")
    assert text.count(f"1 NAME {_E2E_WIFE_GIVEN} /{_E2E_WIFE_SURNAME}/") == 1
    assert "2 CONC" in text, (
        "the URL-bearing note exceeds _MAX_LINE_VALUE_LEN (200) and CONC-"
        "chunks -- this round-trip test exists because raw-line greps "
        "cannot see the whole value"
    )
    assert "2 DATE 1908" in text and "2 DATE 1906" not in text, (
        "the export carries the corroborated year, not the first-stated outlier"
    )

    parser = Parser()
    parser.parse_file(str(out), strict=False)
    root = parser.get_root_child_elements()
    wife_indi = next(
        e for e in root
        if e.get_tag() == "INDI"
        and any(
            c.get_tag() == "NAME" and _E2E_WIFE_GIVEN in (c.get_value() or "")
            for c in e.get_child_elements()
        )
    )
    notes_full = [
        _reassembled_note_text(c)
        for c in wife_indi.get_child_elements()
        if c.get_tag() == "NOTE"
    ]
    # The SEX fact's provenance travels in its own NOTE record (GEDCOM 5.5.1
    # gives SEX no subordinate citations, so it cannot be a SOUR there), so
    # compare only the identity note this test is about.
    disagreement_notes = [
        n for n in notes_full if n.startswith("Sources disagree on birth year")
    ]
    assert disagreement_notes == [note], (
        "after CONC reassembly the exported INDI NOTE must equal the graph "
        f"note exactly; got {notes_full!r}"
    )
    _assert_no_dangling_pointers(out)


def _same_year_person():
    g = PersonGraph()
    p = g.get_or_create_person("Dorothea", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(p.id, birth_year="1 Mar 1862", fact_sources={"birth_year": _SRC_A})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_B})
    g.merge_person_attrs(p.id, birth_year="18 Mar 1862", fact_sources={"birth_year": _SRC_C})
    return p