"""Integration test for a real-world bug found reviewing Gramps imports:
when a person is discovered only as a grandparent (father:/mother: row)
on someone else's family sheet, and then gets her own BFS subject visit,
a document where *she* appears only as a grandparent again (never as the
husband/wife/child) used to be silently skipped in full -- dropping her
own fact and her entire son's family (spouse, children, the other
grandparents), even though the document names her with matching birth
data.

Uses the real-world case: Katharina Kienholz (born 22 Sep 1880, Neusatz) is
discovered as Gottlieb Tannberg's mother on the Steinmark/Tannberg family
sheet, then searched in her own right at depth 1 -- where ODESSA returns
the "Sterbweideenstal" Koblenz extraction naming her again, this time only as
the mother of an unrelated son, Bernhard Tannberg.

Also exercises a second, related real-world bug this same real data
happens to trigger: both family sheets have a daughter named "Adele
Tannberg" -- Gottlieb & Lydia's (b. 15 Oct 1934) and Bernhard & Rosina's
(b. 24 Sep 1936), an unrelated coincidence only 2 years apart. That gap
is well under resolve_identity_suffix's 18-year typo/calendar-drift
tolerance, so without
PersonGraph.resolve_child_identity_suffix_for_parent_conflict, Bernhard's
Adele would be silently discarded rather than split into her own Person
(see test_graph.py's
test_resolve_child_identity_suffix_for_parent_conflict_real_world_adele_Siedstift_case
for the isolated unit-level case)."""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_ROOT_DOC_URL = "https://example.invalid/tannWoltdamm_musterberg.txt"
_GRANDMOTHER_DOC_URL = "https://example.invalid/Sterbweideent.txt"

_ROOT_DOC_TEXT = (
    "husband:   Tannberg       Gottlieb          15 Dec 1904 Sterbweideenstal   m. 1 May 1925 in Sterbweideenstal\n"
    "wife:      Steinmark        Lydia             20 Oct 1904 Neu Arzis\n"
    "children:                  Otto              16 Aug 1926 Sterbweideenstal\n"
    "                           Adele             15 Oct 1934 Sterbweideenstal\n"
    "father:    Tannberg       Karl               1 Mar 1860 Sterbweideenstal           d. 1923 in Sterbweideenstal\n"
    "mother:    Kienholz          Katharina         22 Sep 1880 Neusatz               d. in Neu Sterbweideenstal\n"
    "father:    Steinmark        Sterbweiderich         28 Jun 1880                       d. Jul 1931 in Sterbweideenstal\n"
    "mother:    Quellenfeld            Christiana        23 Jun 1881 Neu Arzis\n"
)

# Real ODESSA text (odessa3.org/collections/bess/koblenz/link/Sterbweideent.txt):
# Katharina Kienholz named again here, only as Bernhard's mother.
_GRANDMOTHER_DOC_TEXT = (
    "husband:   Tannberg       Bernhard          20 Dec 1908 Sterbweideenstal           m. 19 May 1929\n"
    "wife:      Ahornbeck           Rosina            24 May 1908 Korntal\n"
    "children:                  Emil               1 Jun 1930                       d. 3 Aug 1930\n"
    "                           Oskar             19 Oct 1932\n"
    "                           Adolf              5 May 1934\n"
    "                           Adele             24 Sep 1936                       d. 23 Dec 1936\n"
    "                           Gerhard            5 May 1941\n"
    "father:    Tannberg       Karl               1 Mar 1860 Sterbweideenstal           d. 1923 in Sterbweideenstal\n"
    "mother:    Kienholz          Katharina         22 Sep 1880 Neusatz               d. in Neu Sterbweideenstal\n"
    "father:    Ahornbeck           Jakob             20 Jun 1878 Lichtental            d. 20 May 1931 in Lichtental\n"
    "mother:    Ahlberg          Johanna           23 Sep 1878                       d. 1927 in Neu Sterbweideenstal\n"
)


def _run(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Gottlieb", "Tannberg"):
            return [SearchHit(document_url=_ROOT_DOC_URL, snippet=_ROOT_DOC_TEXT)]
        if (given, surname) == ("Katharina", "Kienholz"):
            return [SearchHit(document_url=_GRANDMOTHER_DOC_URL, snippet=_GRANDMOTHER_DOC_TEXT)]
        return []

    def fake_fetch_document(session, url, logger):
        return {
            _ROOT_DOC_URL: _ROOT_DOC_TEXT,
            _GRANDMOTHER_DOC_URL: _GRANDMOTHER_DOC_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Gottlieb",
        surname="Tannberg",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
    )
    logger = logging.getLogger("test_crawl_grandparent_subject")
    return crawl.run_crawl(config, logger)


def test_run_crawl_links_family_found_via_a_subject_named_only_as_grandparent(monkeypatch):
    graph = _run(monkeypatch)
    people_by_name: dict[tuple[str, str], list] = {}
    for p in graph.people():
        people_by_name.setdefault((p.primary_given, p.primary_surname), []).append(p)

    def _one(given: str, surname: str):
        matches = people_by_name[(given, surname)]
        assert len(matches) == 1, f"expected exactly one {given} {surname}, got {len(matches)}"
        return matches[0]

    assert ("Bernhard", "Tannberg") in people_by_name, (
        "Bernhard Tannberg's family must be linked in from Katharina Kienholz's own "
        "subject visit, even though she appears there only as his mother"
    )
    bernhard = _one("Bernhard", "Tannberg")
    rosina = _one("Rosina", "Ahornbeck")

    # families() is how the GEDCOM exporter actually derives FAM records --
    # a couple's own explicit "spouse" Relationship edge isn't required
    # when they already share recorded children (see graph.py's "inferred
    # family grouping" fallback), but the marriage date/place found on
    # this sheet ("m. 19 May 1929") should still be attached now that
    # MarriageFact is recorded regardless of which role the crawl subject
    # matched.
    family = next(
        fam for fam in graph.families()
        if {fam.husb_id, fam.wife_id} == {bernhard.id, rosina.id}
    )
    assert family.marriage_year == "19 May 1929"

    for child_given in ("Emil", "Oskar", "Adolf", "Gerhard"):
        child = _one(child_given, "Tannberg")
        parents = {
            rel.person_a for rel in graph.relationships()
            if rel.type == "parent-child" and rel.person_b == child.id
        }
        assert bernhard.id in parents
        assert rosina.id in parents

    # This sheet is only reached via Katharina's grandparent row -- its own
    # husband/wife/children are never independently visited as the crawl
    # subject -- so their death dates (parsed off the "d." remark on their
    # row) must still make it into the graph via this document, not just
    # their birth data (which parent_child_facts would carry regardless).
    emil = _one("Emil", "Tannberg")
    assert emil.death_year == "3 Aug 1930"

    # Both same-named "Adele Tannberg"s (Gottlieb & Lydia's, and Bernhard
    # & Rosina's -- an unrelated coincidence, only 2 years apart in birth
    # year) must end up as two distinct people, each linked to their own
    # real parents, not merged into one.
    adeles = people_by_name[("Adele", "Tannberg")]
    assert len(adeles) == 2, "the two unrelated same-named Adeles must be kept distinct"
    gottliebs_adele = next(a for a in adeles if a.birth_year == "15 Oct 1934")
    bernhards_adele = next(a for a in adeles if a.birth_year == "24 Sep 1936")
    assert gottliebs_adele.id != bernhards_adele.id

    gottlieb = _one("Gottlieb", "Tannberg")
    lydia = _one("Lydia", "Steinmark")
    gottliebs_adele_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == gottliebs_adele.id
    }
    assert gottliebs_adele_parents == {gottlieb.id, lydia.id}

    bernhards_adele_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == bernhards_adele.id
    }
    assert bernhards_adele_parents == {bernhard.id, rosina.id}
    assert bernhards_adele.death_year == "23 Dec 1936"

    # Rosina's own parents, named only as father:/mother: rows on this
    # same sheet, must be linked too.
    jakob = _one("Jakob", "Ahornbeck")
    johanna = _one("Johanna", "Ahlberg")
    rosinas_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == rosina.id
    }
    assert jakob.id in rosinas_parents
    assert johanna.id in rosinas_parents
