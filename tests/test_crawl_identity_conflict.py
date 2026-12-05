"""Integration test for cross-document identity-conflict splitting: two
different real people sharing a name, discovered via entirely separate,
unrelated family sheets (not the same-sheet collision covered by
identity_suffix at parse time), should be kept as distinct Person nodes
instead of one blended into both families.

Modeled on a real bug: two different "Katharina Kienholz"s (a grandmother
in one family, an unrelated wife in another) were merged into one
Person that ended up structurally part of both families at once.

S02/T03 adds the crawl-level proof of the other half of split
correctness (the S01 T03 precedent: the wrong-split facts are
graph-level artifacts, so the proof must survive the whole
crawl-to-graph path): a repeat mention of a legitimately split-off
same-named identity, stating the same birth data at different precision,
rejoins that identity instead of minting a third node -- while a repeat
whose birth data agrees with no existing variant still mints a separate
identity (a conservative duplicate a human merges in Gramps beats
merging two real people, INV-02's own lesser-evil). The conflict
documents carry marriage remarks because a document whose subject row
conflicts has its relatives-from-subject loop skipped, so the marriage
record -- plus the parent-child facts, which carry their own birth data
and resolve every name independently -- is the spouse/children surface
for those documents. All names are SYNTHETIC_POOL names (INV-05)."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import _composite_identity_suffix
from odessa_tool.models import SearchHit

_DOC_B_URL = "https://example.invalid/mueller_family.txt"
_DOC_A_URL = "https://example.invalid/fischer_family.txt"

# Karl Mueller's grandmother "Anna Weber" -- born 1878 in Neusatz.
_DOC_B_TEXT = (
    "husband:   Mueller         Karl             1 Jan 1900 Teplitz\n"
    "wife:      Schmidt         Berta            1 Jan 1902 Teplitz\n"
    "father:    Mueller         Gustav           1 Jan 1878 Neusatz\n"
    "mother:    Weber           Anna             1 Jan 1878 Neusatz\n"
)
# A completely unrelated "Anna Weber" -- born 1866 in Sarata, wife of
# Friedrich Fischer, with her own child Otto.
_DOC_A_TEXT = (
    "husband:   Fischer         Friedrich        1 Jan 1860 Arzis\n"
    "wife:      Weber           Anna             1 Jan 1866 Sarata\n"
    "children:                  Otto             1 Jan 1890 Arzis\n"
)


def test_run_crawl_keeps_unrelated_same_named_people_from_different_documents_distinct(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Karl", "Mueller"):
            return [SearchHit(document_url=_DOC_B_URL, snippet=_DOC_B_TEXT)]
        if (given, surname) == ("Anna", "Weber"):
            return [SearchHit(document_url=_DOC_A_URL, snippet=_DOC_A_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return {_DOC_A_URL: _DOC_A_TEXT, _DOC_B_URL: _DOC_B_TEXT}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Karl",
        surname="Mueller",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_identity_conflict")
    graph = crawl.run_crawl(config, logger)

    annas = [p for p in graph.people() if p.primary_given == "Anna" and p.primary_surname == "Weber"]
    assert len(annas) == 2, "the two unrelated Anna Webers must be kept distinct"

    grandmother = next(p for p in annas if p.birth_place == "Neusatz")
    fischer_wife = next(p for p in annas if p.birth_place == "Sarata")
    assert grandmother.birth_year == "1 Jan 1878"
    assert fischer_wife.birth_year == "1 Jan 1866"
    assert any("kept distinct" in note for note in fischer_wife.notes)

    karl = next(p for p in graph.people() if p.primary_given == "Karl" and p.primary_surname == "Mueller")
    otto = next(p for p in graph.people() if p.primary_given == "Otto")

    karls_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == karl.id
    }
    ottos_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == otto.id
    }
    assert grandmother.id in karls_parents
    assert fischer_wife.id not in karls_parents
    assert fischer_wife.id in ottos_parents
    assert grandmother.id not in ottos_parents


# --- S02/T03: the fragmented split rejoins end to end --------------------
#
# Three synthetic documents, all served during the root's pass (the 1871
# August Quellenfeld's own sheet first, then two unrelated sheets whose
# husband row is the same-named 1899 person):
#
# - DOC1: the root's own family sheet (birth "1 Jan 1871", Arzis).
# - DOC2: the 1899 person's family sheet, birth at full precision
#   ("22 Sep 1899", Tarutino), wife Pauline, two children.
# - DOC3: the SAME 1899 person's second family sheet, birth stated at a
#   different precision ("1 Jan 1899" -- a different stated day, same
#   year), his second wife Amalie and a child of his own.
#
# Pre-fix, DOC3's differently-stated mention minted a third August
# Quellenfeld fragment; post-fix it rejoins the split-off 1899 identity
# (INV-02: exact data comparison only, no edit distance). DOC4, used by
# the conservative guard below, carries a third same-named person whose
# birth data ("1 Jan 1930", Sarata) agrees with no existing variant, so
# a separate identity MUST be minted.

_DOC_1871_URL = "https://example.invalid/quellenfeld_1871.txt"
_DOC_1899_A_URL = "https://example.invalid/quellenfeld_1899_first_marriage.txt"
_DOC_1899_B_URL = "https://example.invalid/quellenfeld_1899_second_marriage.txt"
_DOC_1930_URL = "https://example.invalid/quellenfeld_1930.txt"

_DOC_1871_TEXT = (
    "husband:   Quellenfeld     August           1 Jan 1871 Arzis\n"
    "wife:      Moosbeck        Marta            5 Mar 1873 Arzis\n"
    "children:                  Otto             14 Feb 1896 Arzis\n"
)
# The 1899 person's first family sheet: birth stated at full precision.
# The wife row carries a marriage remark so a MarriageFact is emitted --
# the spouse edge for this conflict document (relatives-from-subject is
# skipped for it).
_DOC_1899_A_TEXT = (
    "husband:   Quellenfeld     August           22 Sep 1899 Tarutino\n"
    "wife:      Bergholz        Pauline          2 May 1901 Tarutino    m. 8 Jun 1922\n"
    "children:                  Wilhelm          3 Mar 1924 Tarutino\n"
    "children:                  Adele            17 Aug 1926 Tarutino\n"
)
# The SAME 1899 person's second family sheet: same year, different stated
# day, and a second wife -- the repeat mention that used to mint a third
# node.
_DOC_1899_B_TEXT = (
    "husband:   Quellenfeld     August           1 Jan 1899 Tarutino\n"
    "wife:      Tannenberg      Amalie           19 Nov 1904 Tarutino   m. 15 Oct 1925\n"
    "children:                  Erwin            7 Jul 1928 Tarutino\n"
)
# A third, different same-named person: birth data that agrees with no
# existing variant (the year is far outside every tolerance and the place
# differs from every recorded one).
_DOC_1930_TEXT = (
    "husband:   Quellenfeld     August           1 Jan 1930 Sarata\n"
    "wife:      Tannenberg      Elfriede         9 Apr 1933 Sarata      m. 3 May 1955\n"
    "children:                  Konrad           6 Jan 1957 Sarata\n"
)


def _run_quellenfeld_crawl(monkeypatch, document_urls):
    """Run the real orchestrator against a stub transport that serves the
    given documents during the root's pass (the established offline
    convention: monkeypatch discover_form, search_all_categories and
    fetch_document; see the Katharina test above and tests/test_crawl_budget.py)."""
    docs = {
        _DOC_1871_URL: _DOC_1871_TEXT,
        _DOC_1899_A_URL: _DOC_1899_A_TEXT,
        _DOC_1899_B_URL: _DOC_1899_B_TEXT,
        _DOC_1930_URL: _DOC_1930_TEXT,
    }

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("August", "Quellenfeld"):
            return [SearchHit(document_url=url, snippet=docs[url]) for url in document_urls]
        return []

    def fake_fetch_document(session, url, logger):
        return docs.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="August",
        surname="Quellenfeld",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_identity_conflict")
    return crawl.run_crawl(config, logger)


def _person(graph, given, surname):
    return next(
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    )


def _parents_of(graph, child):
    return {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == child.id
    }


def _marriage_with_year(graph, year):
    return next(row for row in graph.recorded_marriages() if row[2] == year)


def test_run_crawl_rejoins_repeat_mention_of_split_same_named_identity(caplog, monkeypatch):
    """End to end: the 1871 root's search turns up two unrelated family
    sheets whose husband row is the same-named 1899 person, stated at
    different precision. Pre-fix that minted a third August Quellenfeld;
    post-fix the two 1899 documents' facts, marriages and children all
    land on ONE split-off node while the 1871 person stays untouched."""
    with caplog.at_level(logging.INFO):
        graph = _run_quellenfeld_crawl(
            monkeypatch, [_DOC_1871_URL, _DOC_1899_A_URL, _DOC_1899_B_URL]
        )

    augusts = [
        p for p in graph.people()
        if p.primary_given == "August" and p.primary_surname == "Quellenfeld"
    ]
    assert len(augusts) == 2, (
        "the differently-stated repeat mention of the 1899 person must rejoin "
        "the split-off identity, not mint a third August Quellenfeld fragment node"
    )
    born_1871 = next(p for p in augusts if p.birth_year == "1 Jan 1871")
    born_1899 = next(p for p in augusts if p.birth_year == "22 Sep 1899")

    # The 1899 node carries BOTH conflict documents' facts: DOC2's birth
    # value wins (first-seen-wins), DOC3's differently-stated value stays
    # visible as the honest existing Sources-disagree surface, and the
    # birth value's provenance still cites the document whose value won.
    assert born_1899.birth_place == "Tarutino"
    assert born_1899.fact_provenance["birth_year"].document_url == _DOC_1899_A_URL
    assert any(
        n.startswith("Sources disagree on birth date") and
        "'22 Sep 1899'" in n and "'1 Jan 1899'" in n
        for n in born_1899.notes
    )
    assert any("Identity kept distinct" in note for note in born_1899.notes)

    # Both documents' marriages and children attach to the rejoined node;
    # there is no third same-named node left to dangle an edge on.
    pauline = _person(graph, "Pauline", "Bergholz")
    amalie = _person(graph, "Amalie", "Tannenberg")
    wilhelm = _person(graph, "Wilhelm", "Quellenfeld")
    adele = _person(graph, "Adele", "Quellenfeld")
    erwin = _person(graph, "Erwin", "Quellenfeld")
    doc2_marriage = _marriage_with_year(graph, "8 Jun 1922")
    doc3_marriage = _marriage_with_year(graph, "15 Oct 1925")
    assert {doc2_marriage[0], doc2_marriage[1]} == {born_1899.id, pauline.id}
    assert {doc3_marriage[0], doc3_marriage[1]} == {born_1899.id, amalie.id}
    assert doc2_marriage[4]["marriage_year"].document_url == _DOC_1899_A_URL
    assert doc3_marriage[4]["marriage_year"].document_url == _DOC_1899_B_URL
    assert _parents_of(graph, wilhelm) == {born_1899.id, pauline.id}
    assert _parents_of(graph, adele) == {born_1899.id, pauline.id}
    assert _parents_of(graph, erwin) == {born_1899.id, amalie.id}

    # The validated split survives: the 1871 person's birth data and his
    # own family are untouched by the two 1899 documents.
    marta = _person(graph, "Marta", "Moosbeck")
    otto = _person(graph, "Otto", "Quellenfeld")
    assert born_1871.birth_place == "Arzis"
    assert born_1871.fact_provenance["birth_year"].document_url == _DOC_1871_URL
    assert any(
        rel.type == "spouse" and {rel.person_a, rel.person_b} == {born_1871.id, marta.id}
        for rel in graph.relationships()
    )
    assert _parents_of(graph, otto) == {born_1871.id, marta.id}

    # The subject-visit conflict note is still present on the 1871 node:
    # DOC2/DOC3 were processed during the root's visit and their
    # relatives-from-subject were skipped -- behaviour unchanged by the
    # rejoin fix.
    for url in (_DOC_1899_A_URL, _DOC_1899_B_URL):
        assert any(
            url in note and "not linked to this person" in note
            for note in born_1871.notes
        )

    # The rejoining mention is countable: the T02 [identity-rejoined]
    # reason code names the person and the variant suffix it rejoined.
    rejoined = [m for m in caplog.messages if "[identity-rejoined]" in m]
    assert rejoined, "expected the [identity-rejoined] INFO reason code for the rejoining mention"
    assert all("August Quellenfeld" in m for m in rejoined)
    assert any(
        "split-off identity suffix "
        f"'{_composite_identity_suffix('22 Sep 1899', 'Tarutino', None, None)}'"
        in m
        for m in rejoined
    )

    # No relationship edge references a node that does not exist.
    known_ids = {p.id for p in graph.people()}
    assert all(
        rel.person_a in known_ids and rel.person_b in known_ids
        for rel in graph.relationships()
    )


def test_run_crawl_mints_separate_identity_when_repeat_agrees_with_no_variant(monkeypatch):
    """Conservative crawl guard (Q7): a fourth document carrying a third
    same-named person whose birth data agrees with NO existing variant
    must mint a separate node -- the engine must not over-merge; a
    duplicate for a human to merge beats merging two real people."""
    graph = _run_quellenfeld_crawl(
        monkeypatch,
        [_DOC_1871_URL, _DOC_1899_A_URL, _DOC_1899_B_URL, _DOC_1930_URL],
    )

    augusts = [
        p for p in graph.people()
        if p.primary_given == "August" and p.primary_surname == "Quellenfeld"
    ]
    assert len(augusts) == 3, (
        "the 1930 person agrees with no existing variant and must stay his own "
        "identity instead of being merged into the 1871 or 1899 person"
    )
    born_1871 = next(p for p in augusts if p.birth_year == "1 Jan 1871")
    born_1899 = next(p for p in augusts if p.birth_year == "22 Sep 1899")
    born_1930 = next(p for p in augusts if p.birth_year == "1 Jan 1930")
    assert born_1930.birth_place == "Sarata"
    assert any("Identity kept distinct" in note for note in born_1930.notes)

    # The 1930 person keeps his own family, attached to his own node.
    elfriede = _person(graph, "Elfriede", "Tannenberg")
    konrad = _person(graph, "Konrad", "Quellenfeld")
    doc4_marriage = _marriage_with_year(graph, "3 May 1955")
    assert {doc4_marriage[0], doc4_marriage[1]} == {born_1930.id, elfriede.id}
    assert doc4_marriage[4]["marriage_year"].document_url == _DOC_1930_URL
    assert _parents_of(graph, konrad) == {born_1930.id, elfriede.id}

    # The extra document changes nothing about the validated split or the
    # rejoin: the 1871 person's birth data is untouched, and the two 1899
    # documents' facts and families still sit on ONE node.
    assert born_1871.birth_place == "Arzis"
    assert born_1899.birth_place == "Tarutino"
    assert any(
        n.startswith("Sources disagree on birth date") and
        "'22 Sep 1899'" in n and "'1 Jan 1899'" in n
        for n in born_1899.notes
    )
    pauline = _person(graph, "Pauline", "Bergholz")
    amalie = _person(graph, "Amalie", "Tannenberg")
    doc2_marriage = _marriage_with_year(graph, "8 Jun 1922")
    doc3_marriage = _marriage_with_year(graph, "15 Oct 1925")
    assert {doc2_marriage[0], doc2_marriage[1]} == {born_1899.id, pauline.id}
    assert {doc3_marriage[0], doc3_marriage[1]} == {born_1899.id, amalie.id}
    wilhelm = _person(graph, "Wilhelm", "Quellenfeld")
    erwin = _person(graph, "Erwin", "Quellenfeld")
    assert _parents_of(graph, wilhelm) == {born_1899.id, pauline.id}
    assert _parents_of(graph, erwin) == {born_1899.id, amalie.id}


# --- M006/S01/T01: the family-sheet emission gate (D050a + D050b) ---------
#
# The review's largest defect class (finding 21 Class 1, D050a): a
# different same-named man's entire family sheet attached to the subject
# identity because the relatives loop anchored every family-sheet spouse
# candidate at the visited (default) identity, gated only by the
# all-or-nothing subject_visit_conflict suppression -- while the same
# sheet's parent-child facts and marriages, which resolve every name
# independently via resolve_identity_suffix, still routed to the
# split-off identity. The reproduction (banked in the exec store at
# 3dad0847-3ad3-4a87-b202-61d7666c5517 during the interrupted first
# attempt) located the leak for all three visit orderings:
#
# - correct-first: the wrong sheet's subject row conflicts with the
#   already-recorded birth data -> relatives suppressed wholesale -> the
#   wrong wife's spouse edge DROPPED while her children still got parent
#   edges on the split identity and the wrong marriage still recorded
#   (inconsistent attachment);
# - wrong-first: the wrong sheet arrives while nothing is recorded under
#   the name -> nothing to compare at emission time -> it keeps the
#   default identity (honest first-seen), and the later correct sheet's
#   spouse edge was suppressed along with its relatives;
# - wrong-only: no counter-evidence anywhere -> no split is possible and
#   none may be invented (the no-over-splitting pin).
#
# The gate (D050a): on a visit conflict the sheet's relatives anchor at
# resolve_identity_suffix's resolution of the subject row's own stated
# birth data -- the split-off identity the D045 choke point already
# routes the same sheet's parent-child facts and marriages to -- instead
# of being suppressed. Split, never merge (INV-02); the default identity
# keeps its explanatory note and only the attachment moves (INV-03);
# emission stays subject-relative (INV-01) and no request/budget surface
# is touched (INV-04). D050b pins birth-place conflict as a split
# trigger equal to a far-apart year, and its conservative side: one
# curated place never splits.
#
# All names are SYNTHETIC_POOL names (INV-05); the Koblenz/Arzis/Sarata
# shapes mirror the banked reproduction's synthetic corpus.

_GATE_1871_URL = "https://example.invalid/quellenfeld_gate_1871_arzis.txt"
_GATE_1896_URL = "https://example.invalid/quellenfeld_gate_1896_koblenz.txt"
_GATE_SARATA_URL = "https://example.invalid/quellenfeld_gate_1871_sarata.txt"
_GATE_ARZIS2_URL = "https://example.invalid/quellenfeld_gate_neu_arzis_1871.txt"
_GATE_ARCIS_URL = "https://example.invalid/quellenfeld_gate_neu_arcis_1893.txt"

# The root's own family sheet (the 1871 Arzis man).
_GATE_1871_TEXT = (
    "husband:   Quellenfeld     August           1 Jan 1871 Arzis\n"
    "wife:      Moosbeck        Marta            5 Mar 1873 Arzis\n"
    "children:                  Otto             14 Feb 1896 Arzis\n"
    "children:                  Adele            17 Aug 1898 Arzis\n"
)
# A different same-named man's sheet: birth day-month-year + place that
# positively conflicts with the 1871 man's recorded birth data (different
# year AND different place), a wife and four children behind it.
_GATE_1896_TEXT = (
    "husband:   Quellenfeld     August           23 May 1896 Koblenz\n"
    "wife:      Tannenberg      Elfriede         9 Apr 1899 Koblenz    m. 3 Jun 1921\n"
    "children:                  Erwin            7 Jul 1922 Koblenz\n"
    "children:                  Konrad           6 Jan 1924 Koblenz\n"
    "children:                  Berta            11 Sep 1926 Koblenz\n"
    "children:                  Emma             30 Dec 1928 Koblenz\n"
)
# The D050b pin: the same year, a different place -- a birth-place
# conflict alone must split exactly like a far-apart year does.
_GATE_SARATA_TEXT = (
    "husband:   Quellenfeld     August           1 Jan 1871 Sarata\n"
    "wife:      Bergmann        Ida              2 Feb 1874 Sarata     m. 5 Jun 1895\n"
    "children:                  Johann           3 Mar 1896 Sarata\n"
)
# The no-over-blocking pin for D050b: two spellings the curated place
# groups say are one village must not split -- the second sheet attaches.
_GATE_ARZIS2_TEXT = (
    "husband:   Quellenfeld     August           1 Jan 1871 Neu Arzis\n"
    "wife:      Moosbeck        Marta            5 Mar 1873 Neu Arzis\n"
    "children:                  Otto             14 Feb 1896 Neu Arzis\n"
)
_GATE_ARCIS_TEXT = (
    "husband:   Quellenfeld     August           1 Jan 1871 Neu Arcis\n"
    "wife:      Quirlbach       Christine        2 Feb 1874 Neu Arcis\n"
    "children:                  Daniel           3 Mar 1897 Neu Arcis\n"
)

_GATE_DOCS = {
    _GATE_1871_URL: _GATE_1871_TEXT,
    _GATE_1896_URL: _GATE_1896_TEXT,
    _GATE_SARATA_URL: _GATE_SARATA_TEXT,
    _GATE_ARZIS2_URL: _GATE_ARZIS2_TEXT,
    _GATE_ARCIS_URL: _GATE_ARCIS_TEXT,
}

_WRONG_CHILDREN_GIVEN = ("Erwin", "Konrad", "Berta", "Emma")


def _run_gate_crawl(monkeypatch, document_urls):
    """The established offline convention (see _run_quellenfeld_crawl
    above and tests/test_crawl_budget.py): the real orchestrator against
    a stub transport serving the given documents, in the given hit order,
    during the root's own visit."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("August", "Quellenfeld"):
            return [SearchHit(document_url=url, snippet=_GATE_DOCS[url]) for url in document_urls]
        return []

    def fake_fetch_document(session, url, logger):
        return _GATE_DOCS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="August",
        surname="Quellenfeld",
        max_tree_search_depth=1,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_identity_conflict")
    return crawl.run_crawl(config, logger)


def _quellenfelds(graph):
    return [
        p for p in graph.people()
        if p.primary_given == "August" and p.primary_surname == "Quellenfeld"
    ]


def _spouse_ids(graph, person):
    return {
        rel.person_a if rel.person_b == person.id else rel.person_b
        for rel in graph.relationships()
        if rel.type == "spouse" and person.id in (rel.person_a, rel.person_b)
    }


def _visit_conflict_note(graph, person, url):
    """The exact INV-03 note the visit-conflict defense records on the
    default identity (review_replay's KIND_VISIT_CONFLICT parses this
    shape verbatim -- start and end pinned, the reason blob opaque)."""
    return next(
        (
            note
            for note in person.notes
            if note.startswith(f"Relatives from {url} not linked to this person: ")
            and note.endswith("-- likely a different same-named person's document.")
        ),
        None,
    )


def test_emission_gate_routes_the_whole_conflicting_sheet_to_the_split_identity(monkeypatch):
    """Correct-first (the reviewer's incident shape): the root's own sheet
    records his birth data first; the wrong same-named man's Koblenz
    sheet arrives second. Post-gate the ENTIRE wrong family -- spouse
    edge, parent-child edges and the recorded marriage -- attaches to the
    split-off identity, and nothing of it touches the root identity."""
    graph = _run_gate_crawl(monkeypatch, [_GATE_1871_URL, _GATE_1896_URL])

    augusts = _quellenfelds(graph)
    assert len(augusts) == 2, (
        "the conflicting sheet's subject row states birth data that positively "
        "conflicts with the root's recorded birth data: split, never merge (INV-02)"
    )
    born_1871 = next(p for p in augusts if p.birth_year == "1 Jan 1871")
    born_1896 = next(p for p in augusts if p.birth_year == "23 May 1896")
    assert born_1871.birth_place == "Arzis"
    assert born_1896.birth_place == "Koblenz"
    assert any("Identity kept distinct" in note for note in born_1896.notes)

    # The root's own family stays on the root identity.
    marta = _person(graph, "Marta", "Moosbeck")
    otto = _person(graph, "Otto", "Quellenfeld")
    adele = _person(graph, "Adele", "Quellenfeld")
    assert marta.id in _spouse_ids(graph, born_1871)
    assert _parents_of(graph, otto) == {born_1871.id, marta.id}
    assert _parents_of(graph, adele) == {born_1871.id, marta.id}

    # The ENTIRE wrong family attaches to the split-off identity --
    # including the spouse edge the pre-gate engine dropped entirely while
    # the same sheet's children still routed there.
    elfriede = _person(graph, "Elfriede", "Tannenberg")
    wrong_children = [_person(graph, given, "Quellenfeld") for given in _WRONG_CHILDREN_GIVEN]
    assert elfriede.id in _spouse_ids(graph, born_1896)
    for child in wrong_children:
        assert _parents_of(graph, child) == {born_1896.id, elfriede.id}
    marriage = _marriage_with_year(graph, "3 Jun 1921")
    assert {marriage[0], marriage[1]} == {born_1896.id, elfriede.id}

    # Nothing of the wrong family touches the root identity, and the
    # INV-03 note stays on it verbatim (the harness's visit-conflict kind
    # parses exactly this shape).
    assert elfriede.id not in _spouse_ids(graph, born_1871)
    assert all(child.id not in _spouse_ids(graph, born_1871) for child in wrong_children)
    assert all(born_1871.id not in _parents_of(graph, child) for child in wrong_children)
    note = _visit_conflict_note(graph, born_1871, _GATE_1896_URL)
    assert note is not None, "the default identity keeps its explanatory note (INV-03)"
    assert "conflicting birth year '1 Jan 1871' vs '23 May 1896'" in note


def test_emission_gate_routes_the_later_contradicting_sheet_off_the_captured_default(monkeypatch):
    """Wrong-first: the wrong sheet arrives while nothing is recorded under
    the name -- nothing to compare at emission time -- so it keeps the
    default identity (honest first-seen; no counter-evidence existed yet,
    and no edge may be retroactively re-routed). The gate's job here is
    the LATER sheet: the root's own document is routed to the split-off
    identity COMPLETE, its spouse edge included, instead of being
    suppressed -- and the two families never cross-link."""
    graph = _run_gate_crawl(monkeypatch, [_GATE_1896_URL, _GATE_1871_URL])

    augusts = _quellenfelds(graph)
    assert len(augusts) == 2
    default_1896 = next(p for p in augusts if p.birth_year == "23 May 1896")
    split_1871 = next(p for p in augusts if p.birth_year == "1 Jan 1871")
    assert default_1896.birth_place == "Koblenz"
    assert split_1871.birth_place == "Arzis"
    assert any("Identity kept distinct" in note for note in split_1871.notes)

    # The wrong sheet captured the default identity when nothing was
    # recorded; its family stays there, whole.
    elfriede = _person(graph, "Elfriede", "Tannenberg")
    wrong_children = [_person(graph, given, "Quellenfeld") for given in _WRONG_CHILDREN_GIVEN]
    assert elfriede.id in _spouse_ids(graph, default_1896)
    for child in wrong_children:
        assert _parents_of(graph, child) == {default_1896.id, elfriede.id}
    marriage = _marriage_with_year(graph, "3 Jun 1921")
    assert {marriage[0], marriage[1]} == {default_1896.id, elfriede.id}

    # The later contradicting sheet routes to the split-off identity,
    # complete: spouse edge included (pre-gate it was suppressed with the
    # rest of the sheet's relatives).
    marta = _person(graph, "Marta", "Moosbeck")
    otto = _person(graph, "Otto", "Quellenfeld")
    adele = _person(graph, "Adele", "Quellenfeld")
    assert marta.id in _spouse_ids(graph, split_1871)
    assert _parents_of(graph, otto) == {split_1871.id, marta.id}
    assert _parents_of(graph, adele) == {split_1871.id, marta.id}

    # INV-03 notes on both nodes: the routed-away default keeps the
    # visit-conflict note citing the document that was routed away.
    assert _visit_conflict_note(graph, default_1896, _GATE_1871_URL) is not None

    # No cross-family edges anywhere.
    assert marta.id not in _spouse_ids(graph, default_1896)
    assert elfriede.id not in _spouse_ids(graph, split_1871)
    assert default_1896.id not in _parents_of(graph, otto)
    assert split_1871.id not in _parents_of(graph, wrong_children[0])


def test_emission_gate_attaches_a_conflicting_sheet_with_nothing_to_conflict_against(monkeypatch):
    """Wrong-only: with no recorded birth data anywhere, no conflict signal
    exists at any point -- the engine has no counter-evidence, so the
    whole sheet attaches to the one identity and NO split may be invented
    (INV-02's conservative side: a conflict-free split would be a guess,
    not a comparison)."""
    graph = _run_gate_crawl(monkeypatch, [_GATE_1896_URL])

    augusts = _quellenfelds(graph)
    assert len(augusts) == 1
    single = augusts[0]
    assert single.birth_year == "23 May 1896"
    assert single.birth_place == "Koblenz"
    assert not any("Identity kept distinct" in note for note in single.notes)
    assert not any("not linked to this person" in note for note in single.notes)

    elfriede = _person(graph, "Elfriede", "Tannenberg")
    assert elfriede.id in _spouse_ids(graph, single)
    for given in _WRONG_CHILDREN_GIVEN:
        assert _parents_of(graph, _person(graph, given, "Quellenfeld")) == {single.id, elfriede.id}
    marriage = _marriage_with_year(graph, "3 Jun 1921")
    assert {marriage[0], marriage[1]} == {single.id, elfriede.id}


def test_emission_gate_splits_on_a_birth_place_conflict_alone(monkeypatch):
    """D050b (finding 21 1b): a stated birth place that conflicts
    (normalize_place-unequal under the curated place groups) while the
    stated years agree is an identity-split trigger exactly like a
    far-apart year: the sheet routes to the split-off identity, its
    family attached, its spouse edge included; the root's own family is
    untouched. Finding 13's day-level note-only rule and the Class-2
    month-level day disagreement (one person) live elsewhere and stay
    untouched by this gate."""
    graph = _run_gate_crawl(monkeypatch, [_GATE_1871_URL, _GATE_SARATA_URL])

    augusts = _quellenfelds(graph)
    assert len(augusts) == 2, (
        "a conflicting birth place must split the identity exactly like a "
        "far-apart birth year does (D050b)"
    )
    born_arzis = next(p for p in augusts if p.birth_place == "Arzis")
    born_sarata = next(p for p in augusts if p.birth_place == "Sarata")
    assert born_arzis.birth_year == "1 Jan 1871"
    assert born_sarata.birth_year == "1 Jan 1871"
    assert any("Identity kept distinct" in note for note in born_sarata.notes)

    ida = _person(graph, "Ida", "Bergmann")
    johann = _person(graph, "Johann", "Quellenfeld")
    assert ida.id in _spouse_ids(graph, born_sarata)
    assert _parents_of(graph, johann) == {born_sarata.id, ida.id}
    marriage = _marriage_with_year(graph, "5 Jun 1895")
    assert {marriage[0], marriage[1]} == {born_sarata.id, ida.id}

    # The root's own family is untouched, and the INV-03 note names the
    # place conflict.
    marta = _person(graph, "Marta", "Moosbeck")
    assert marta.id in _spouse_ids(graph, born_arzis)
    assert ida.id not in _spouse_ids(graph, born_arzis)
    note = _visit_conflict_note(graph, born_arzis, _GATE_SARATA_URL)
    assert note is not None
    assert "conflicting birth place" in note


def test_emission_gate_does_not_split_when_the_two_places_are_one_curated_place(monkeypatch):
    """D050b's conservative side: two spellings the curated place groups
    say are one village must not split anything -- the agreeing sheet
    still attaches to the one identity, spouse edges and all (no
    over-blocking, no over-splitting)."""
    graph = _run_gate_crawl(monkeypatch, [_GATE_ARZIS2_URL, _GATE_ARCIS_URL])

    augusts = _quellenfelds(graph)
    assert len(augusts) == 1, (
        "Neu Arzis and Neu Arcis are one curated place: the second sheet's "
        "subject row agrees, so nothing may split"
    )
    single = augusts[0]
    assert not any("Identity kept distinct" in note for note in single.notes)
    assert not any("not linked to this person" in note for note in single.notes)

    marta = _person(graph, "Marta", "Moosbeck")
    christine = _person(graph, "Christine", "Quirlbach")
    assert marta.id in _spouse_ids(graph, single)
    assert christine.id in _spouse_ids(graph, single)
    assert _parents_of(graph, _person(graph, "Otto", "Quellenfeld")) == {single.id, marta.id}
    assert _parents_of(graph, _person(graph, "Daniel", "Quellenfeld")) == {single.id, christine.id}
