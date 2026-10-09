"""Degenerate same-name parent-child split (T02 / M010 S01).

An infant's death row -- a children row or register row carrying death
data and no birth data, named after the same-named adult -- poisoned the
adult: the data-less mention routed to the default identity under the
name (which is the adult), the death data merged there, and
sanity.check_marriage refused the adult's real later marriage. The
review defect shape is the Sterbweiderich Woltdammmann case; per INV-05 this
file represents it with pooled synthetic names (Sterbweiderich Weber / his
wife Christina Mueller / Otto / for the register shape Sterbweiderich Vogt +
Woltdammmann + Kessler, Neu Arcis).

The record itself carries the structural proof these are two people: its
parent-child fact names the same canonical person on BOTH sides, and a
person cannot be their own parent. So when the two sides of one
parent-child fact resolve to the same node (or a data-less fact is about
to land on the same default node the record's same-named parent side
resolved to), the child side mints the machinery's existing
"distinct-from-{id}" suffix (graph.resolve_degenerate_same_name_child_
suffix) and the parent-child edge is built through the ordinary
sanity/structural gates: the impossible self-parent edge is never
asserted, both persons stay, the true edge is built (INV-03). No data
predicates, no chronology, no new comparison vocabulary (INV-02).

Guard shape also pinned here: the degenerate rule is a LAST resort (the
parent-conflict companion and the extractor's collision suffix win first)
and it must not fire on a data-stating same-named row (a father's own row
consulting a father-entry) or on a data-less husband mention whose record
context identifies it (the T01 three-Jakobs shape).

Every test transports its own stubbed hit map -- a shared search map
would leak one scenario's documents into another scenario's crawl (the
crawl's queue genuinely searches the split child's name too).
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool import sanity
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import _canonical_identity_suffix, PersonGraph
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

# The adult's own sheet: the husband row states his birth data; the
# children rows carry one data-less same-named row holding ONLY a death
# remark (the infant), plus a data-stating child. No marriage here --
# the marriage comes from the second document.
INFANT_SHEET_DOC = (
    "husband:   Weber           Sterbweiderich        1 Jan 1852 Arzis\n"
    "wife:      Mueller         Christina        1 Jan 1855 Arzis\n"
    "children:                  Sterbweiderich        d. 29 Sep 1853 in Arzis\n"
    "children:                  Otto             1 Jan 1880 Arzis\n"
)

# The second document supplying the adult's real marriage -- the marriage
# year is AFTER the infant's death year, so a merged death would refuse it.
MARRIAGE_DOC = (
    "husband:   Weber           Sterbweiderich        1 Jan 1852 Arzis\n"
    "wife:      Mueller         Christina        1 Jan 1855 Arzis  m. 3 Jun 1878 in Arzis\n"
)

_INFANT_SHEET_URL = "https://example.invalid/weber-family-sheet.txt"
_MARRIAGE_URL = "https://example.invalid/weber-marriage.txt"

# The register (b) shape's adult: his own sheet states his birth data and
# records the same marriage the register row's death must not kill.
VOGT_SEED_DOC = (
    "husband:   Vogt            Sterbweiderich        1 Jan 1870 Arzis\n"
    "wife:      Woltdammmann        Anna             1 Jan 1873 Arzis  m. 3 Jun 1898 in Arzis\n"
)

# A REG-FM register whose row name matches the father cell's implied name
# (same given+surname parent/child -- a patrilineal register of a
# Sterbweiderich-named family). PRE-T03 the row's date rides the birth slots
# (the parser's masquerade T03 removes); AFTER T03 the same row's date
# arrives as death data and no birth data. The assertions below are
# deliberately slot-agnostic: the same-name structure split must hold
# while the date sits in either slot, so this pin survives T03.
VOGT_REGISTER_DOC = (
    "Neu Arcis Death Records, 1900-1910 (R. Vennhaus)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge\n"
    "Vogt, Sterbweiderich               21 Sep 1901 Neu Arcis     Sterbweiderich       Woltdammmann, Anna           2766533/1 14\n"
    "Vogt, Otto                    2 Mar 1903 Neu Arcis      Sterbweiderich       Woltdammmann, Anna           2766533/1 14\n"
    "Vogt, Maria                   8 Mar 1904 Neu Arcis      Sterbweiderich       Woltdammmann, Anna           2766533/1 14\n"
    "Vogt, Johann                  2 Feb 1905 Neu Arcis      Sterbweiderich       Woltdammmann, Anna           2766533/1 14\n"
    "Kessler, Berta                30 Jul 1905 Neu Arcis     Konrad          Weber, Rosine            2766533/1 15\n"
    "Vogt, Amalie                 14 Nov 1906 Neu Arcis     Sterbweiderich       Woltdammmann, Anna           2766533/1 14\n"
)

_VOGT_SEED_URL = "https://example.invalid/vogt-seed.txt"
_VOGT_REGISTER_URL = "https://example.invalid/vogt-register.txt"

# The T01 three-Jakobs shape (tests/test_record_context_identity.py's
# page, abbreviated): a data-less HUSBAND mention whose record context
# identifies it must NOT degenerate-split -- the guard pin.
JAKOB_PAGE_DOC = (
    "parents of the record-stated man\n"
    "husband:   Vogt            Heinrich        1 Jan 1872 Arzis\n"
    "wife:      Vogt            Berta           1 Jan 1878 Arzis\n"
    "children:                  Jakob           1 Jan 1901 Arzis\n"
    "\n"
    "his own family; his own row states no birth data\n"
    "husband:   Vogt            Jakob\n"
    "wife:      Woltdammmann        Anna            1 Jan 1902 Tarutino    m. 3 Jun 1921 in Sterbweideenstal\n"
    "children:                  Jakob           1 Jan 1937 Arzis\n"
)
_JAKOB_SEED_DOC = (
    "husband:   Vogt            Jakob           1 Jan 1874 Tarutino\n"
    "wife:      Braun           Emma            1 Jan 1876 Tarutino\n"
)
_JAKOB_SEED_URL = "https://example.invalid/jakob-vogt-seed.txt"
_JAKOB_PAGE_URL = "https://example.invalid/voigt-family-page.txt"

# A child row with its own birth data and a working collision suffix: the
# son named after his father keeps HIS suffix and the degenerate rule must
# never touch this shape (extraction routes it).
COLLISION_SHEET_DOC = (
    "husband:   Weber           Sterbweiderich        1 Jan 1870 Arzis\n"
    "wife:      Mueller         Christina        1 Jan 1873 Arzis\n"
    "children:                  Otto             1 Jan 1900 Arzis\n"
    "                           Sterbweiderich        1 Jan 1902 Arzis\n"
)
_COLLISION_URL = "https://example.invalid/name-collision-sheet.txt"

_DOCS = {
    _INFANT_SHEET_URL: INFANT_SHEET_DOC,
    _MARRIAGE_URL: MARRIAGE_DOC,
    _VOGT_SEED_URL: VOGT_SEED_DOC,
    _VOGT_REGISTER_URL: VOGT_REGISTER_DOC,
    _JAKOB_SEED_URL: _JAKOB_SEED_DOC,
    _JAKOB_PAGE_URL: JAKOB_PAGE_DOC,
    _COLLISION_URL: COLLISION_SHEET_DOC,
}


def _fake_discover_form(session, logger):
    return {}


def _make_search(hits_by_name):
    def fake_search_all_categories(session, fc, given, surname, logger, vf, mh, state=None):
        return list(hits_by_name.get((given, surname), []))
    return fake_search_all_categories


def _fake_fetch(session, url, logger):
    return _DOCS.get(url, "")


def _patch(monkeypatch, hits_by_name):
    """Stub the transport for ONE scenario's search map (test_crawl_budget
    conventions: real orchestrator, stubbed transport)."""
    monkeypatch.setattr(crawl, "discover_form", _fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", _make_search(hits_by_name))
    monkeypatch.setattr(crawl, "fetch_document", _fake_fetch)


def _config(given, surname):
    return CrawlConfig(
        given_name=given, surname=surname,
        max_tree_search_depth=2,
        max_requests=100,
        contact="test@example.invalid",
        use_cache=False, cache_dir=None,
    )


def _identities(graph, given, surname):
    """{canonical suffix: person id} under one canonical name key."""
    key = (given.lower(), surname.lower())
    return {
        suffix: person_id
        for (g, s, suffix), person_id in graph._identity_index.items()
        if (g, s) == key
    }


def _split_identity(graph, ids):
    """The non-default identity under a name; None when there is none."""
    for suffix, person_id in ids.items():
        if suffix is not None:
            return suffix, person_id
    return None, None


def _spouse_ids(graph, person_id):
    ids = set()
    for rel in graph.relationships():
        if rel.type == "spouse" and person_id in (rel.person_a, rel.person_b):
            ids |= {rel.person_a, rel.person_b}
    ids.discard(person_id)
    return ids


def _parent_child_edges(graph):
    return {
        (r.person_a, r.person_b)
        for r in graph.relationships()
        if r.type == "parent-child"
    }


# ----------------------------------------------------------------------
# (a) family-sheet shape: the infant's death-only children row
# ----------------------------------------------------------------------

def test_family_sheet_infant_death_lands_on_a_distinct_identity_not_the_adult(monkeypatch):
    _patch(monkeypatch, {
        ("Sterbweiderich", "Weber"): [SearchHit(document_url=_INFANT_SHEET_URL, snippet="")],
        ("Otto", "Weber"): [],
    })
    graph = crawl.run_crawl(_config("Sterbweiderich", "Weber"), logging.getLogger("test_same_name_parent_child_split"))
    ids = _identities(graph, "Sterbweiderich", "weber")
    assert None in ids and len(ids) == 2, ids
    adult = graph._people[ids[None]]
    suffix, infant_id = _split_identity(graph, ids)
    infant = graph._people[infant_id]

    # The machinery's distinct-from suffix names the collapsed parent node,
    # stored at the index under the canonical form of the mint (the same
    # canonicalization every suffix goes through -- MEM119: unmodified). The
    # adult is this run's first node, so P1's raw mint carries no digit run.
    assert suffix == _canonical_identity_suffix(f"distinct-from-{adult.id}"), suffix

    # The infant carries its own death data and no birth data of its own;
    # the adult carries none of the infant's death.
    assert infant.death_year == "29 Sep 1853"
    assert infant.birth_year is None
    assert adult.death_year is None and adult.death_place is None
    # The adult's own birth fact survived the split (his row's data).
    assert adult.birth_year == "1 Jan 1852"

    # The true parent-child edge is built: the record says the adult is
    # the infant's parent, and after the split that edge is assertable.
    assert (adult.id, infant.id) in _parent_child_edges(graph)


def test_adult_marriage_survives_check_marriage(monkeypatch):
    docs = [SearchHit(document_url=_INFANT_SHEET_URL, snippet=""),
            SearchHit(document_url=_MARRIAGE_URL, snippet="")]
    _patch(monkeypatch, {
        ("Sterbweiderich", "Weber"): docs,
        ("Otto", "Weber"): [],
    })
    graph = crawl.run_crawl(_config("Sterbweiderich", "Weber"), logging.getLogger("test_same_name_parent_child_split"))
    ids = _identities(graph, "Sterbweiderich", "weber")
    assert None in ids and len(ids) == 2, ids
    adult = graph._people[ids[None]]
    wife = next(p for p in graph.people() if p.primary_surname == "Mueller")
    spouse_ids = _spouse_ids(graph, adult.id)
    assert wife.id in spouse_ids, "the adult's marriage was not recorded"
    # Pre-fix the merged death (29 Sep 1853) refused the marriage year
    # 1878 ("marriage year 1878 is after Sterbweiderich Weber's death year
    # 1853"); post-fix the adult carries no death and the marriage passes.
    assert sanity.check_marriage(adult, wife, "3 Jun 1878") is None


def test_infant_death_provenance_never_cites_the_adult(monkeypatch):
    """INV-02/INV-03 shape: the split is a person-identity decision, the
    death fields stay the infant's own fact fields (own row provenance),
    and the adult's birth provenance never names the infant's row."""
    _patch(monkeypatch, {
        ("Sterbweiderich", "Weber"): [SearchHit(document_url=_INFANT_SHEET_URL, snippet="")],
        ("Otto", "Weber"): [],
    })
    graph = crawl.run_crawl(_config("Sterbweiderich", "Weber"), logging.getLogger("test_same_name_parent_child_split"))
    ids = _identities(graph, "Sterbweiderich", "weber")
    adult = graph._people[ids[None]]
    _suffix, infant_id = _split_identity(graph, ids)
    infant = graph._people[infant_id]
    assert infant.fact_provenance["death_year"].document_url == _INFANT_SHEET_URL
    assert "children:" in infant.fact_provenance["death_year"].evidence_text
    assert "husband:" not in infant.fact_provenance["death_year"].evidence_text
    if "birth_year" in adult.fact_provenance:
        assert "children:" not in adult.fact_provenance["birth_year"].evidence_text


# ----------------------------------------------------------------------
# (b) register shape: REG-FM row whose name matches the father cell
# ----------------------------------------------------------------------

def test_register_same_name_father_child_row_keeps_adult_unpoisoned(monkeypatch):
    """Slot-agnostic pin (pre-T03 the row's date rides the birth slots and
    the existing conflict machinery splits it; after T03 it rides the
    death slots and T02's degenerate rule splits it): either way the
    same-name structure splits into exactly two identities, the split-off
    one carries the row's date, the adult carries none of it, and his
    recorded marriage passes check_marriage."""
    _patch(monkeypatch, {
        ("Sterbweiderich", "Vogt"): [
            SearchHit(document_url=_VOGT_SEED_URL, snippet=""),
            SearchHit(document_url=_VOGT_REGISTER_URL, snippet=""),
        ],
        ("Anna", "Woltdammmann"): [],
    })
    graph = crawl.run_crawl(_config("Sterbweiderich", "Vogt"), logging.getLogger("test_same_name_parent_child_split"))
    ids = _identities(graph, "Sterbweiderich", "vogt")
    assert None in ids and len(ids) == 2, ids
    adult = graph._people[ids[None]]
    _suffix, split_id = _split_identity(graph, ids)
    split_child = graph._people[split_id]

    # The row's date landed on the split identity (slot-agnostic: birth
    # pre-T03, death post-T03), never on the adult.
    row_date = f"{split_child.birth_year or ''} {split_child.death_year or ''}"
    assert "1901" in row_date, (split_child.birth_year, split_child.death_year)
    assert adult.death_year is None
    assert adult.birth_year == "1 Jan 1870"

    # The record's father->child edge is built between the two identities,
    # whichever mechanism split them.
    assert (adult.id, split_id) in _parent_child_edges(graph)

    # The adult's real marriage survives.
    wife = next(p for p in graph.people() if p.primary_surname == "Woltdammmann")
    assert wife.id in _spouse_ids(graph, adult.id)
    assert sanity.check_marriage(adult, wife, "3 Jun 1898") is None


# ----------------------------------------------------------------------
# (c) guards and negative pins
# ----------------------------------------------------------------------

def test_helper_returns_suffix_only_for_the_same_canonical_name():
    graph = PersonGraph()
    table = load_variant_table()
    parent = graph.get_or_create_person("Sterbweiderich", "Weber", table, 0)
    suffix = graph.resolve_degenerate_same_name_child_suffix(parent.id, "Sterbweiderich", "Weber", table)
    assert suffix == f"distinct-from-{parent.id}"
    # A different canonical name is NOT a degenerate same-name pair.
    assert graph.resolve_degenerate_same_name_child_suffix(parent.id, "Otto", "Weber", table) is None
    assert graph.resolve_degenerate_same_name_child_suffix(parent.id, "Sterbweiderich", "Mueller", table) is None
    # D-08: a non-matchable name can never be identity-matched.
    assert graph.resolve_degenerate_same_name_child_suffix(parent.id, "", "Weber", table) is None
    assert graph.resolve_degenerate_same_name_child_suffix(parent.id, "Sterbweiderich", "", table) is None
    # An unknown parent id cannot name the collapse.
    assert graph.resolve_degenerate_same_name_child_suffix("P9999", "Sterbweiderich", "Weber", table) is None


def test_child_with_own_birth_data_routes_through_its_collision_suffix(monkeypatch):
    """The son named after his father carries his own birth data, so the
    extractor's collision suffix routes him and the degenerate rule never
    fires: exactly two Sterbweiderich identities, both data-suffixed, and the
    father->son edge built through the ordinary gates."""
    _patch(monkeypatch, {
        ("Otto", "Weber"): [SearchHit(document_url=_COLLISION_URL, snippet="")],
        ("Sterbweiderich", "Weber"): [],
    })
    graph = crawl.run_crawl(_config("Otto", "Weber"), logging.getLogger("test_same_name_parent_child_split"))
    ids = _identities(graph, "Sterbweiderich", "weber")
    assert set(ids.keys()) == {None, "1902"}, ids
    father = graph._people[ids[None]]
    son = graph._people[ids["1902"]]
    assert father.birth_year == "1 Jan 1870" and father.death_year is None
    assert son.birth_year == "1 Jan 1902"
    assert (father.id, son.id) in _parent_child_edges(graph)


def test_data_less_husband_mention_still_routes_via_record_context(monkeypatch):
    """Guard regression pin (T01's three-Jakobs shape): a name-only
    husband mention whose record context identifies it must keep routing
    through record-context resolution -- the degenerate rule must not
    fragment it, and exactly three Jakob identities result."""
    _patch(monkeypatch, {
        ("Jakob", "Vogt"): [
            SearchHit(document_url=_JAKOB_SEED_URL, snippet=""),
            SearchHit(document_url=_JAKOB_PAGE_URL, snippet=""),
        ],
        ("Anna", "Woltdammmann"): [SearchHit(document_url=_JAKOB_PAGE_URL, snippet="")],
    })
    graph = crawl.run_crawl(_config("Jakob", "Vogt"), logging.getLogger("test_same_name_parent_child_split"))
    ids = _identities(graph, "jakob", "vogt")
    assert set(ids.keys()) == {None, "1901", "1937"}, ids


def test_distinct_from_suffix_behaves_like_any_other_identity_suffix(monkeypatch):
    """The split uses the machinery's canonical identity index (MEM119:
    distinct-from ids are deliberately non-canonical across documents --
    the documented over-split trade is review + human merge in Gramps):
    (1) get_or_create_person with the same suffix rejoins the SAME node,
        not a fragment;
    (2) the node carries get_or_create_person's 'Identity kept distinct'
        note exactly like any other suffix mint;
    (3) because the split identity states no birth data, the rejoin
        machinery never positively agrees with it -- a third conflicting
        same-named person mints its own suffix instead of rejoining the
        data-less infant identity."""
    _patch(monkeypatch, {
        ("Sterbweiderich", "Weber"): [SearchHit(document_url=_INFANT_SHEET_URL, snippet="")],
        ("Otto", "Weber"): [],
    })
    graph = crawl.run_crawl(_config("Sterbweiderich", "Weber"), logging.getLogger("test_same_name_parent_child_split"))
    ids = _identities(graph, "Sterbweiderich", "weber")
    assert None in ids and len(ids) == 2, ids
    adult = graph._people[ids[None]]
    suffix, infant_id = _split_identity(graph, ids)
    infant = graph._people[infant_id]
    assert any(
        "Identity kept distinct from another same-named person" in note
        for note in infant.notes
    )
    table = load_variant_table()
    # (1) the canonical index: pass the suffix back through the public
    # constructor and expect the same Person, not a fragment.
    rejoined = graph.get_or_create_person("Sterbweiderich", "Weber", table, 0,
                                          identity_suffix=suffix)
    assert rejoined.id == infant.id, "the canonical index must reuse the split identity"
    # Equally with the suffix at the raw distinct-from shape the rule
    # minted: canonicalization folds it to the same index entry.
    rejoined_raw = graph.get_or_create_person("Sterbweiderich", "Weber", table, 0,
                                              identity_suffix=f"distinct-from-{adult.id}")
    assert rejoined_raw.id == infant.id
    # (3) a third same-named man's birth data conflicts with the default
    # and does NOT rejoin the data-less infant variant: it mints its own
    # suffix identity.
    minted = graph.resolve_identity_suffix("Sterbweiderich", "Weber", table, "12 Jul 1799", None)
    assert minted == "1799", minted
    third = graph.get_or_create_person("Sterbweiderich", "Weber", table, 0, identity_suffix=minted)
    assert third.id not in (adult.id, infant.id)