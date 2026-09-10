"""Integration test for a real-world bug found reviewing Gramps imports:
when a person is discovered only as a grandparent (father:/mother: row)
on someone else's family sheet, and then gets her own BFS subject visit,
a document where *she* appears only as a grandparent again (never as the
husband/wife/child) used to be silently skipped in full -- dropping her
own fact and her entire son's family (spouse, children, the other
grandparents), even though the document names her with matching birth
data.

Uses the real-world case: Katharina Zimmer (born 22 Sep 1878, Neusatz) is
discovered as Gottlieb Rehberg's mother on the Kessler/Rehberg family
sheet, then searched in her own right at depth 1 -- where ODESSA returns
the "Sterbweideenstal" Koblenz extraction naming her again, this time only as
the mother of an unrelated son, Bernhard Rehberg.

Also exercises a second, related real-world bug this same real data
happens to trigger: both family sheets have a daughter named "Adele
Rehberg" -- Gottlieb & Lydia's (b. 15 Oct 1932) and Bernhard & Rosina's
(b. 24 Sep 1934), an unrelated coincidence only 2 years apart. That gap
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

_ROOT_DOC_URL = "https://example.invalid/Siedstift_Musterberg.txt"
_GRANDMOTHER_DOC_URL = "https://example.invalid/Sterbweideent.txt"

_ROOT_DOC_TEXT = (
    "husband:   Rehberg       Gottlieb          15 Dec 1902 Sterbweideenstal   m. 1 May 1923 in Sterbweideenstal\n"
    "wife:      Kessler        Lydia             20 Oct 1902 Neu Arzis\n"
    "children:                  Otto              16 Aug 1924 Sterbweideenstal\n"
    "                           Adele             15 Oct 1932 Sterbweideenstal\n"
    "father:    Rehberg       Karl               1 Mar 1858 Sterbweideenstal           d. 1921 in Sterbweideenstal\n"
    "mother:    Zimmer          Katharina         22 Sep 1878 Neusatz               d. in Neu Sterbweideenstal\n"
    "father:    Kessler        Sterbweiderich         28 Jun 1878                       d. Jul 1929 in Sterbweideenstal\n"
    "mother:    Mueller            Christiana        23 Jun 1879 Neu Arzis\n"
)

# Real ODESSA text (odessa3.org/collections/bess/koblenz/link/Sterbweideent.txt):
# Katharina Zimmer named again here, only as Bernhard's mother.
_GRANDMOTHER_DOC_TEXT = (
    "husband:   Rehberg       Bernhard          20 Dec 1906 Sterbweideenstal           m. 19 May 1927\n"
    "wife:      Fischer           Rosina            24 May 1908 Korntal\n"
    "children:                  Emil               1 Jun 1928                       d. 3 Aug 1928\n"
    "                           Oskar             19 Oct 1930\n"
    "                           Adolf              5 May 1932\n"
    "                           Adele             24 Sep 1934                       d. 23 Dec 1934\n"
    "                           Gerhard            5 May 1939\n"
    "father:    Rehberg       Karl               1 Mar 1858 Sterbweideenstal           d. 1921 in Sterbweideenstal\n"
    "mother:    Zimmer          Katharina         22 Sep 1878 Neusatz               d. in Neu Sterbweideenstal\n"
    "father:    Fischer           Jakob             20 Jun 1876 Lichtental            d. 20 May 1929 in Lichtental\n"
    "mother:    Ahlsiek          Johanna           23 Sep 1876                       d. 1927 in Neu Sterbweideenstal\n"
)


def _run(monkeypatch):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None):
        if (given, surname) == ("Gottlieb", "Rehberg"):
            return [SearchHit(document_url=_ROOT_DOC_URL, snippet=_ROOT_DOC_TEXT)]
        if (given, surname) == ("Katharina", "Zimmer"):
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
        surname="Rehberg",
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

    assert ("Bernhard", "Rehberg") in people_by_name, (
        "Bernhard Rehberg's family must be linked in from Katharina Zimmer's own "
        "subject visit, even though she appears there only as his mother"
    )
    bernhard = _one("Bernhard", "Rehberg")
    rosina = _one("Rosina", "Fischer")

    # families() is how the GEDCOM exporter actually derives FAM records --
    # a couple's own explicit "spouse" Relationship edge isn't required
    # when they already share recorded children (see graph.py's "inferred
    # family grouping" fallback), but the marriage date/place found on
    # this sheet ("m. 19 May 1927") should still be attached now that
    # MarriageFact is recorded regardless of which role the crawl subject
    # matched.
    family = next(
        fam for fam in graph.families()
        if {fam.husb_id, fam.wife_id} == {bernhard.id, rosina.id}
    )
    assert family.marriage_year == "19 May 1927"

    for child_given in ("Emil", "Oskar", "Adolf", "Gerhard"):
        child = _one(child_given, "Rehberg")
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
    emil = _one("Emil", "Rehberg")
    assert emil.death_year == "3 Aug 1928"

    # Both same-named "Adele Rehberg"s (Gottlieb & Lydia's, and Bernhard
    # & Rosina's -- an unrelated coincidence, only 2 years apart in birth
    # year) must end up as two distinct people, each linked to their own
    # real parents, not merged into one.
    adeles = people_by_name[("Adele", "Rehberg")]
    assert len(adeles) == 2, "the two unrelated same-named Adeles must be kept distinct"
    gottliebs_adele = next(a for a in adeles if a.birth_year == "15 Oct 1932")
    bernhards_adele = next(a for a in adeles if a.birth_year == "24 Sep 1934")
    assert gottliebs_adele.id != bernhards_adele.id

    gottlieb = _one("Gottlieb", "Rehberg")
    lydia = _one("Lydia", "Kessler")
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
    assert bernhards_adele.death_year == "23 Dec 1934"

    # Rosina's own parents, named only as father:/mother: rows on this
    # same sheet, must be linked too.
    jakob = _one("Jakob", "Fischer")
    johanna = _one("Johanna", "Ahlsiek")
    rosinas_parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == rosina.id
    }
    assert jakob.id in rosinas_parents
    assert johanna.id in rosinas_parents
