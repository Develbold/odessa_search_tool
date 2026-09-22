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
# Sterbweiderich Fischer, with her own child Otto.
_DOC_A_TEXT = (
    "husband:   Fischer         Sterbweiderich        1 Jan 1860 Arzis\n"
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
    "wife:      Woltdammholz        Pauline          2 May 1901 Tarutino    m. 8 Jun 1922\n"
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
    "wife:      Tannenberg      ElSterbweidee         9 Apr 1933 Sarata      m. 3 May 1955\n"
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
        "Sources disagree on birth year: '22 Sep 1899' vs '1 Jan 1899'" in note
        for note in born_1899.notes
    )
    assert any("Identity kept distinct" in note for note in born_1899.notes)

    # Both documents' marriages and children attach to the rejoined node;
    # there is no third same-named node left to dangle an edge on.
    pauline = _person(graph, "Pauline", "Woltdammholz")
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
    assert any("split-off identity suffix '1899'" in m for m in rejoined)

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
    elSterbweidee = _person(graph, "ElSterbweidee", "Tannenberg")
    konrad = _person(graph, "Konrad", "Quellenfeld")
    doc4_marriage = _marriage_with_year(graph, "3 May 1955")
    assert {doc4_marriage[0], doc4_marriage[1]} == {born_1930.id, elSterbweidee.id}
    assert doc4_marriage[4]["marriage_year"].document_url == _DOC_1930_URL
    assert _parents_of(graph, konrad) == {born_1930.id, elSterbweidee.id}

    # The extra document changes nothing about the validated split or the
    # rejoin: the 1871 person's birth data is untouched, and the two 1899
    # documents' facts and families still sit on ONE node.
    assert born_1871.birth_place == "Arzis"
    assert born_1899.birth_place == "Tarutino"
    assert any(
        "Sources disagree on birth year: '22 Sep 1899' vs '1 Jan 1899'" in note
        for note in born_1899.notes
    )
    pauline = _person(graph, "Pauline", "Woltdammholz")
    amalie = _person(graph, "Amalie", "Tannenberg")
    doc2_marriage = _marriage_with_year(graph, "8 Jun 1922")
    doc3_marriage = _marriage_with_year(graph, "15 Oct 1925")
    assert {doc2_marriage[0], doc2_marriage[1]} == {born_1899.id, pauline.id}
    assert {doc3_marriage[0], doc3_marriage[1]} == {born_1899.id, amalie.id}
    wilhelm = _person(graph, "Wilhelm", "Quellenfeld")
    erwin = _person(graph, "Erwin", "Quellenfeld")
    assert _parents_of(graph, wilhelm) == {born_1899.id, pauline.id}
    assert _parents_of(graph, erwin) == {born_1899.id, amalie.id}
