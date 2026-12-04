"""Record-context identity resolution (D074 / M010 S01 T01).

Every person mention in a record resolves its identity against the birth
data that record states for that name anywhere in its OTHER family-sheet
blocks, so name-only rows and remark-level marriages stop silently
routing to whichever same-named identity happened to be the default.
Guarded conservatively: zero or two-plus distinct canonical values
propagate nothing, a mention's own row data always wins, and same-sheet
collision rows (provably different people, the _collision_suffix_for
premise) neither feed nor receive context.

The reproduction scenarios use only SYNTHETIC_POOL names (INV-05):
the Jakob/Vennbrook real-corpus defect shape is represented with the pooled
Vogt/Bergmann family instead -- same shape, audit-neutral and
watchlist-neutral literals. Merged-fact note: within one document, any
data-stating fact under the same (name, suffix) key merges into the
data-less mention's fact (extraction.py's cross-row merge), so a merged
PersonFact routes through its own row data; the surviving context lives
on facts that never gained own data (pure data-less mentions) and on the
other emission classes (ParentChildFact sides, MarriageFact sides,
RelationCandidate) -- all pinned here."""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import (
    _context_key,
    _record_context_birth_data,
    _record_context_for_mention,
    extract_relatives,
)
from odessa_tool.graph import _composite_identity_suffix, _extract_year
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table, person_identity_key

# A two-sheet record: block 0 states the right man's birth data in his
# parents' family; block 1 is his own family, where his husband row is
# name-only (states no birth data) and a same-named child row states its
# own data (the collision). This is the measured wrong-join shape: the
# data-less husband row has no collision suffix of its own and pre-S01
# silently routed to the default identity.
THREE_JAKOBS_DOC = (
    "parents of the record-stated man\n"
    "husband:   Vogt            Heinrich        1 Jan 1872 Arzis\n"
    "wife:      Vogt            Berta           1 Jan 1878 Arzis\n"
    "children:                  Jakob           1 Jan 1901 Arzis\n"
    "\n"
    "his own family; his own row states no birth data\n"
    "husband:   Vogt            Jakob\n"
    "wife:      Bergmann        Anna            1 Jan 1902 Tarutino    m. 3 Jun 1921 in Friedenstal\n"
    "children:                  Jakob           1 Jan 1937 Arzis\n"
)

# The seed document that creates the default Jakob Vogt identity first
# (the conflicting same-named man), as a real separate document would.
SEED_DOC = (
    "husband:   Vogt            Jakob           1 Jan 1874 Tarutino\n"
    "wife:      Braun           Emma            1 Jan 1876 Tarutino\n"
)

_SEED_URL = "https://example.invalid/jakob-vogt-seed.txt"
_PAGE_URL = "https://example.invalid/voigt-family-page.txt"

_SHEET_A_CHILD_ROW = "children:                  Jakob           1 Jan 1901 Arzis"
_SHEET_B_CHILD_ROW = "children:                  Jakob           1 Jan 1937 Arzis"
# M080/S01: the record-stated man states birth year + birth place, so his
# identity index key is the composite digest (re-baselined from "1901").
_STATED_MAN_SUFFIX = _composite_identity_suffix("1 Jan 1901", "Arzis", None, None)


def _ctx_mention_values(document_text, exclude_block, key=("jakob", "vogt")):
    """The collapsed record-context value the emission side attaches for
    a mention of ``key`` living in block ``exclude_block``; None when it
    propagates nothing."""
    block_maps, _ = _record_context_birth_data(document_text)
    year, place = _record_context_for_mention(block_maps, exclude_block, key)
    if year is None and place is None:
        return None
    return (year, place)


# ----------------------------------------------------------------------
# (a) unit battery: the record-context builder and the collapse rule
# ----------------------------------------------------------------------

def test_builder_collects_labeled_rows_birth_data_by_canonical_key():
    block_maps, doc_map = _record_context_birth_data(THREE_JAKOBS_DOC)
    # Per-block: block 0 states the right man's data (keyed by the child
    # row's family surname), block 1 states the same-named child's data.
    assert block_maps[0][("jakob", "vogt")] == [("1 Jan 1901", "Arzis")]
    assert block_maps[1][("jakob", "vogt")] == [("1 Jan 1937", "Arzis")]
    # Husbands/wives/grandparents key by their own surname cells.
    assert block_maps[0][("heinrich", "vogt")] == [("1 Jan 1872", "Arzis")]
    assert block_maps[1][("anna", "bergmann")] == [("1 Jan 1902", "Tarutino")]
    # Document-level aggregation carries both same-name statements.
    assert doc_map[("jakob", "vogt")] == [("1 Jan 1901", "Arzis"), ("1 Jan 1937", "Arzis")]


def test_rows_stating_no_birth_data_contribute_nothing():
    # The name-only husband row and the wife's marriage remark add no
    # birth statements; a death-only remark is death data, not birth data.
    doc = (
        "husband:   Vogt            Jakob\n"
        "wife:      Bergmann        Anna    m. 3 Jun 1921 in Friedenstal\n"
        "children:                  Friedrich       d. 12 Jun 1901 in Arzis\n"
    )
    _blocks, doc_map = _record_context_birth_data(doc)
    assert doc_map == {}


def test_children_of_each_couple_key_by_that_couples_family_surname():
    doc = (
        "husband:   Vogt            Heinrich        1 Jan 1872 Arzis\n"
        "wife:      Vogt            Berta           1 Jan 1878 Arzis\n"
        "children:                  Jakob           1 Jan 1901 Arzis\n"
        "\n"
        "husband:   Ahrensfeld      Daniel          14 Dec 1909 Leipzig\n"
        "wife:      Quirlbach       Maria           23 May 1909 Leipzig\n"
        "children:                  Arnold          23 Apr 1935 Leipzig\n"
    )
    block_maps, _doc_map = _record_context_birth_data(doc)
    # Each child keyed under ITS couple's family surname, not the first
    # surname on the page.
    assert ("jakob", "vogt") in block_maps[0]
    assert ("arnold", "ahrensfeld") in block_maps[1]
    assert {k for k in block_maps[0] if k == ("arnold", "ahrensfeld")} == set()


def test_same_sheet_collision_rows_excluded_pairwise_from_feeding():
    # The pairwise-exclusion pin, on the measured shape: block 1's own
    # sheet carries a same-named child row stating 1937 -- the husband's
    # collision. Without exclusion the 1901 and 1937 statements for
    # (jakob, vogt) would be two-plus distinct values and would propagate
    # NOTHING. With it, the block-1 name-only mention sees exactly the
    # other block's single statement.
    assert _ctx_mention_values(THREE_JAKOBS_DOC, 1) == ("1 Jan 1901", "Arzis")
    # And a mention IN block 0 sees only block 1's statement when asked at
    # the builder level (its own emissions don't take context at all).
    assert _ctx_mention_values(THREE_JAKOBS_DOC, 0) == ("1 Jan 1937", "Arzis")


def test_own_row_data_wins_no_context_field():
    result = extract_relatives(THREE_JAKOBS_DOC, "Jakob", "Vogt", _PAGE_URL)
    # A fact whose own row states birth data must never carry context,
    # even though the record also states other birth data for the same
    # canonical name elsewhere in the document.
    own_data = [
        pf for pf in result.person_facts
        if pf.birth_year is not None or pf.birth_place is not None
    ]
    assert own_data
    assert all(pf.context_birth_year is None and pf.context_birth_place is None for pf in own_data)


def test_merged_fact_drops_context_when_it_gains_own_data():
    result = extract_relatives(THREE_JAKOBS_DOC, "Jakob", "Vogt", _PAGE_URL)
    # The block-0 child-row fact (own 1901, suffix None) and the block-1
    # data-less husband fact (context 1901) merge on (name, suffix). The
    # merged fact carries the own row data and -- the invariant -- NO
    # context: a fact with stated birth data never also carries context,
    # because crawl.py's own-data-wins check has nothing to fall back to.
    merged = [pf for pf in result.person_facts if pf.raw_name == "Jakob Vogt" and pf.identity_suffix is None]
    assert merged and len(merged) == 1
    assert merged[0].birth_year == "1 Jan 1901"
    assert merged[0].context_birth_year is None and merged[0].context_birth_place is None


def test_data_less_surviving_facts_and_relation_sides_take_context():
    result = extract_relatives(THREE_JAKOBS_DOC, "Jakob", "Vogt", _PAGE_URL)
    # ParentChildFact: the name-only husband side takes the record's
    # stated 1901 (its own block's 1937 collision excluded); the child
    # side states its own data and takes none.
    pcf = next(
        p for p in result.parent_child_facts
        if p.parent_name == "Jakob Vogt" and p.child_name == "Jakob Vogt"
        and p.child_identity_suffix == "1 Jan 1937"
    )
    assert pcf.parent_birth_year is None and pcf.parent_context_birth_year == "1 Jan 1901"
    assert pcf.parent_context_birth_place == "Arzis"
    assert pcf.child_birth_year == "1 Jan 1937" and pcf.child_context_birth_year is None
    # The parents' own-side pcfs state their own data on both sides: no
    # context anywhere.
    p_heim = next(p for p in result.parent_child_facts if p.parent_name == "Heinrich Vogt")
    assert p_heim.parent_context_birth_year is None and p_heim.child_context_birth_year is None

    # MarriageFact: the name-only husband side takes the record context;
    # the wife side states her own birth data and takes none.
    mf = result.marriages[0]
    assert mf.spouse_a == "Jakob Vogt"
    assert mf.spouse_a_birth_year is None and mf.spouse_a_context_birth_year == "1 Jan 1901"
    assert mf.spouse_b_birth_year == "1 Jan 1902" and mf.spouse_b_context_birth_year is None

    # RelationCandidate: the family-sheet spouse candidate carries the
    # wife row's own data, so no context.
    spouse_cands = [c for c in result.relatives if c.pattern_name == "family_sheet_spouse"]
    assert spouse_cands and all(
        c.birth_year == "1 Jan 1902"
        and c.context_birth_year is None and c.context_birth_place is None
        for c in spouse_cands
    )


def test_two_plus_distinct_cross_block_values_propagate_nothing():
    doc = (
        "husband:   Vogt            Jakob           1 Jan 1901 Arzis\n"
        "\n"
        "husband:   Vogt            Wilhelm         1 Jan 1910 Leipzig\n"
        "wife:      Steinmark       Katharina       1 Jan 1902 Leipzig\n"
        "children:                  Jakob           1 Jan 1925 Arzis\n"
        "\n"
        "husband:   Vogt            Jakob\n"
    )
    block_maps, doc_map = _record_context_birth_data(doc)
    # The record states two distinct canonical birth values for
    # (jakob, vogt), in two blocks.
    assert len(doc_map[("jakob", "vogt")]) == 2
    # The block-2 name-only mention sees the two others: two-plus distinct
    # -> nothing (exact pre-S01 routing preserved).
    assert _ctx_mention_values(doc, 2) is None
    result = extract_relatives(doc, "Jakob", "Vogt", _PAGE_URL)
    # No fact of this name carries context, and the merged (name, None)
    # fact routes through its own first-stated row data -- the merge makes
    # the data-less block-2 mention's routing the data-stating row's.
    jakob_facts = [pf for pf in result.person_facts if "jakob vogt" == pf.raw_name.lower()]
    assert all(pf.context_birth_year is None and pf.context_birth_place is None for pf in jakob_facts)
    assert any(pf.birth_year == "1 Jan 1901" and pf.identity_suffix is None for pf in jakob_facts)
    # And nothing context-fed reached the relations either.
    assert all(p.parent_context_birth_year is None for p in result.parent_child_facts
               if p.parent_name == "Jakob Vogt" and p.parent_birth_year is None)


def test_two_places_for_one_name_propagate_nothing():
    doc = (
        "husband:   Vogt            Jakob           1 Jan 1901 Arzis\n"
        "\n"
        "husband:   Vogt            Jakob           1 Jan 1901 Tarutino\n"
        "\n"
        "husband:   Vogt            Jakob\n"
    )
    _blocks, doc_map = _record_context_birth_data(doc)
    assert len(doc_map[("jakob", "vogt")]) == 2
    assert _ctx_mention_values(doc, 2) is None


def test_one_year_across_rows_with_partial_detail_collapses():
    # One row states the year only, another the full date and place: the
    # omission is missing detail, not a disagreement (the machinery's own
    # disposition), so this collapses to exactly one canonical value --
    # both components feed a data-less mention of the name.
    doc = (
        "husband:   Vogt            Jakob           1901\n"
        "\n"
        "husband:   Vogt            Jakob           1 Jan 1901 Arzis\n"
        "\n"
        "husband:   Vogt            Jakob\n"
    )
    _blocks, doc_map = _record_context_birth_data(doc)
    assert len(doc_map[("jakob", "vogt")]) == 2
    ctx = _ctx_mention_values(doc, 2)
    assert ctx is not None
    year, place = ctx
    assert _extract_year(year) == 1901
    assert place == "Arzis"


def test_partially_named_row_takes_no_context():
    doc = (
        "husband:   Vogt            no entry\n"
        "wife:      Bergmann        Anna            1 Jan 1902 Tarutino\n"
        "\n"
        "husband:   Vogt            Jakob           1 Jan 1901 Arzis\n"
    )
    result = extract_relatives(doc, "Anna", "Bergmann", _PAGE_URL)
    partial = [pf for pf in result.person_facts if pf.explicit_parts is not None]
    assert partial, "expected the partially-named row to be emitted"
    assert all(pf.context_birth_year is None and pf.context_birth_place is None for pf in partial)


def test_prose_candidate_takes_no_context():
    doc = (
        "Jakob Vogt, son of Heinrich Vogt, was recorded in the Arzis list.\n"
        "\n"
        "husband:   Vogt            Jakob           1 Jan 1901 Arzis\n"
        "wife:      Bergmann        Anna            1 Jan 1902 Tarutino\n"
        "children:                  Jakob           1 Jan 1937 Arzis\n"
    )
    result = extract_relatives(doc, "Jakob", "Vogt", _PAGE_URL)
    prose = [c for c in result.relatives if c.pattern_name != "family_sheet_spouse"]
    assert prose and all(c.context_birth_year is None and c.context_birth_place is None for c in prose)


def test_context_key_gates_placeholder_given_cells():
    assert _context_key(None, "Vogt") is None
    assert _context_key("no entry", "Vogt") is None
    assert _context_key("Jakob", None) == ("jakob", "")


# ----------------------------------------------------------------------
# (b) crawl-level reproduction: three Jakobs on one page
# ----------------------------------------------------------------------

def _fake_discover_form(session, logger):
    return {}


def _make_search(hits_by_name):
    def fake_search_all_categories(session, fc, given, surname, logger, vf, mh, state=None):
        return list(hits_by_name.get((given, surname), []))
    return fake_search_all_categories


def _fake_fetch(session, url, logger):
    return {
        _SEED_URL: SEED_DOC,
        _PAGE_URL: THREE_JAKOBS_DOC,
    }.get(url, "")


_SEARCHES = {
    # The default Jakob Vogt's search turns up both documents, seed
    # first (so the conflicting same-named data lands first).
    ("Jakob", "Vogt"): [
        SearchHit(document_url=_SEED_URL, snippet=""),
        SearchHit(document_url=_PAGE_URL, snippet=""),
    ],
    # A later search under a different name surfaces the same page
    # again -- the rejoin path (the machinery's canonical-suffix rejoin)
    # then routes the repeat mention, instead of minting a fragment.
    ("Anna", "Bergmann"): [SearchHit(document_url=_PAGE_URL, snippet="")],
}


@pytest.fixture
def patched_crawl(monkeypatch):
    # test_crawl_budget conventions: stub the transport, exercise the real
    # orchestrator through run_crawl.
    monkeypatch.setattr(crawl, "discover_form", _fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", _make_search(_SEARCHES))
    monkeypatch.setattr(crawl, "fetch_document", _fake_fetch)


def _crawl_config() -> CrawlConfig:
    return CrawlConfig(
        given_name="Jakob", surname="Vogt",
        max_tree_search_depth=2,
        max_requests=100,
        contact="test@example.invalid",
        use_cache=False, cache_dir=None,
    )


def _jakob_identities(graph):
    return {
        suffix: graph._identity_index[("jakob", "vogt", suffix)]
        for suffix in (None, _STATED_MAN_SUFFIX, "1937")
        if ("jakob", "vogt", suffix) in graph._identity_index
    }


def test_three_jakobs_split_into_three_identities(patched_crawl, caplog):
    caplog.set_level(logging.INFO)
    graph = crawl.run_crawl(_crawl_config(), logging.getLogger("test_record_context_identity"))
    identities = _jakob_identities(graph)
    # Exactly three: the default (seed man), the record-stated man
    # (composite key over his stated birth year + place), and the
    # collision-suffixed child.
    assert set(identities) == {None, _STATED_MAN_SUFFIX, "1937"}
    # And no fourth fragment under the name from this page.
    jakob_keys = {k for k in graph._identity_index if k[0] == "jakob" and k[1] == "vogt"}
    assert jakob_keys == {
        ("jakob", "vogt", None),
        ("jakob", "vogt", _STATED_MAN_SUFFIX),
        ("jakob", "vogt", "1937"),
    }


def test_marriage_and_children_land_on_the_record_stated_identity(patched_crawl, caplog):
    caplog.set_level(logging.INFO)
    graph = crawl.run_crawl(_crawl_config(), logging.getLogger("test_record_context_identity"))
    identities = _jakob_identities(graph)
    stated_man = graph._people[identities[_STATED_MAN_SUFFIX]]
    child = graph._people[identities["1937"]]

    # The record-stated man carries HIS OWN row's birth evidence (the
    # parents' family child row), never a context-fed citation.
    assert stated_man.birth_year == "1 Jan 1901"
    source = stated_man.fact_provenance["birth_year"]
    assert source.document_url == _PAGE_URL
    assert _SHEET_A_CHILD_ROW in source.evidence_text
    assert _SHEET_B_CHILD_ROW not in source.evidence_text

    # His remark-level marriage routed to HIM, with the wife the remark
    # names -- not to the default identity.
    spouse_edges = [
        r for r in graph.relationships()
        if r.type == "spouse" and stated_man.id in (r.person_a, r.person_b)
    ]
    assert spouse_edges, "the record-stated man's marriage was not recorded"
    assert all(r.evidence.document_url == _PAGE_URL for r in spouse_edges)
    spouse_ids = {r.person_a for r in spouse_edges} | {r.person_b for r in spouse_edges}
    spouse_ids.discard(stated_man.id)
    spouse_ids = {r.person_a for r in spouse_edges} | {r.person_b for r in spouse_edges}
    spouse_ids = spouse_ids - {stated_man.id}
    spouse = graph._people[max(spouse_ids)]
    assert spouse.primary_surname == "Bergmann"
    marriages = {
        frozenset({m[0], m[1]}): m for m in graph.recorded_marriages()
    }
    assert marriages[frozenset({stated_man.id, spouse.id})][2] == "3 Jun 1921"

    # And he is the father of the collision-suffixed child, whose birth
    # data cites its own children row.
    parent_edges = [
        r for r in graph.relationships()
        if r.type == "parent-child" and r.person_a == stated_man.id and r.person_b == child.id
    ]
    assert parent_edges
    child_birth_source = child.fact_provenance["birth_year"]
    assert _SHEET_B_CHILD_ROW in child_birth_source.evidence_text

    # The chronology gate passed for the marriage (born 1901, married
    # 1921): no refusal note on either side.
    assert not any("Sanity check" in n for n in stated_man.notes)
    assert not any("not recorded" in n for n in stated_man.notes)


def test_default_identity_receives_nothing_from_the_page(patched_crawl, caplog):
    caplog.set_level(logging.INFO)
    graph = crawl.run_crawl(_crawl_config(), logging.getLogger("test_record_context_identity"))
    identities = _jakob_identities(graph)
    default = graph._people[identities[None]]

    # The default man keeps only his own seed data.
    assert default.birth_year == "1 Jan 1874"
    seed_source = default.fact_provenance["birth_year"]
    assert seed_source.document_url == _SEED_URL
    assert "1 Jan 1874 Tarutino" in seed_source.evidence_text

    # And NO relationship from the three-Jakobs page touches him: no
    # spouse edge, no parent-child edge from this page.
    from_page = [
        r for r in graph.relationships()
        if r.evidence.document_url == _PAGE_URL
        and (r.person_a == default.id or r.person_b == default.id)
    ]
    assert from_page == [], (
        "the previously-wrong default identity received a join from the page"
    )
    # His only edges are the seed document's own ones.
    default_edges = [
        r for r in graph.relationships()
        if r.person_a == default.id or r.person_b == default.id
    ]
    assert default_edges and all(r.evidence.document_url == _SEED_URL for r in default_edges)


def test_repeat_mention_rejoins_the_canonical_suffix(patched_crawl, caplog):
    caplog.set_level(logging.INFO)
    graph = crawl.run_crawl(_crawl_config(), logging.getLogger("test_record_context_identity"))

    # Anna Bergmann's search of the same page ran the page through the
    # engine a second time; the name-only husband row resolved through
    # the record context again -- the machinery's rejoin path this time,
    # not a fresh mint (three identities, not four).
    rejoined = [r.getMessage() for r in caplog.records if "[identity-rejoined]" in r.getMessage()]
    assert rejoined, "the canonical-suffix rejoin path never fired"
    jakob_keys = {k for k in graph._identity_index if k[0] == "jakob" and k[1] == "vogt"}
    assert jakob_keys == {
        ("jakob", "vogt", None),
        ("jakob", "vogt", _STATED_MAN_SUFFIX),
        ("jakob", "vogt", "1937"),
    }


def test_name_only_subject_row_routes_relatives_by_record_context(patched_crawl, caplog):
    caplog.set_level(logging.INFO)
    graph = crawl.run_crawl(_crawl_config(), logging.getLogger("test_record_context_identity"))
    identities = _jakob_identities(graph)
    default = graph._people[identities[None]]
    stated_man = graph._people[identities[_STATED_MAN_SUFFIX]]

    # The name-only subject row (block 1's husband row) is the measured
    # 15-of-22 wrong-join path: the document's relatives anchored at the
    # default before this slice. After it, the visit-level routing moved
    # the anchor to the record-stated identity.
    assert any(
        "routing this document's relatives to the distinct" in r.getMessage()
        for r in caplog.records
    ), "the subject-anchor conflict route never fired"
    # And default and stated man are distinct, non-merged identities.
    assert default.id != stated_man.id


def test_identity_keys_use_the_graphs_own_vocabulary():
    # The canonical keys this slice routes by are the graph's own
    # person_identity_key vocabulary -- sanity-check the pooled names
    # resolve as the tests above expect (no variant-table surprise).
    table = load_variant_table()
    key = person_identity_key("Jakob", "Vogt", table)
    assert (key.given, key.surname) == ("jakob", "vogt")