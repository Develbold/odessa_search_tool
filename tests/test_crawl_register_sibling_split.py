"""End-to-end crawl regression for the register-sibling / family-sheet-child
identity split (M033/S02).

S01 propagated a REG-FM register sibling row's OWN birth data into the
``register_sibling`` candidate and widened the two name-only dedup keys, so
a same-named register sibling no longer fuses onto a family-sheet child of
the same name. That proof was extraction-layer only; the milestone success
criterion is end-to-end: a register sibling (b. 1883) must not fuse onto a
family-sheet child of the same name (b. 1925), and the legitimate
parent-child edge from the husband must survive. That is a crawl-level
artifact, so this test drives the real ``run_crawl`` orchestrator against
stubbed transport and asserts the resulting graph.

The observed case: the seed ``Sterbweiderich Weber``'s family sheet names a child
``Anna Weber`` born 1925, while a birth register the same crawl fetches
derives ``Anna Weber`` born 1883 as Sterbweiderich's full sibling (both register
rows share the same Father+Mother pair). Pre-fix, the register sibling
carried no birth data, so ``resolve_identity_suffix`` had nothing to split
on and the 1883 sibling fused onto the 1925 child -- one node blending two
real people (INV-02's worse evil). Post-fix, the sibling's own birth year
(1883 vs 1925) drives the split: two distinct ``Anna Weber`` nodes, the 1925
child attached to Sterbweiderich by a parent-child edge and the 1883 sibling by a
sibling edge.

Both documents use the place ``Neu Arcis`` (a place token, not a name) so the
subject ``Sterbweiderich Weber`` -- stated b. 1870 in both -- resolves to ONE node:
``Arzis`` and ``Neu Arcis`` are distinct curated places, and mixing them
would split the subject and defeat the singular-Sterbweiderich assertion. All
names are SYNTHETIC_POOL names (INV-05); the register reuses the reviewed
REG-FM column geometry from ``tests/test_registers.py``'s ``_DOC``.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

_LOG = logging.getLogger("test_crawl_register_sibling_split")

_FAMILY_SHEET_URL = "https://example.invalid/weber-family-sheet.txt"
_REGISTER_URL = "https://example.invalid/weber-birth-register.txt"

# The seed's own family sheet (Koblenz format): husband Sterbweiderich Weber
# b. 1870, wife Christina Mueller, and a child Anna b. 1925.
_FAMILY_SHEET_TEXT = (
    "husband:   Weber           Sterbweiderich        1 Jan 1870 Neu Arcis\n"
    "wife:      Mueller         Christina        1 Jan 1873 Neu Arcis  m. 3 Jun 1898 in Neu Arcis\n"
    "children:                  Anna             1 Jan 1925 Neu Arcis\n"
)

# A synthetic REG-FM birth register, the same fixed-width shape (and the
# same reviewed column geometry) as tests/test_registers.py's _DOC: fixed-
# width "Last, First  Date  Year Place  Father  Mother  Film/It  Pge", where
# Father is a given name whose surname is inferred from the family surname
# and Mother is a given name plus a stated maiden surname. The subject
# Sterbweiderich Weber and the sibling Anna Weber share the Father "Johann" and
# Mother "Mueller, Maria" pair, so the subject derives Anna (b. 1883) as a
# full sibling. The three trailing rows (Dornfeld/Achterberg/Quellenfeld,
# copied from _DOC) reach the parser's five-data-row minimum without
# sharing the Weber parent pair.
_REGISTER_TEXT = (
    "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge\n"
    "Weber, Sterbweiderich              1 Jan  1870 Neu Arcis     Johann          Mueller, Maria           2766533/1 14\n"
    "Weber, Anna                   8 May  1883 Neu Arcis     Johann          Mueller, Maria           2766533/1 15\n"
    "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109\n"
    "Achterberg, Jakob             7 May  1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8\n"
    "Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14\n"
)


def _run_crawl(monkeypatch):
    """Drive the real orchestrator over stubbed transport (offline): the
    established convention from tests/test_crawl_identity_conflict.py and
    tests/test_crawl_register_sex.py."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        if (given, surname) == ("Sterbweiderich", "Weber"):
            return [
                SearchHit(document_url=_FAMILY_SHEET_URL, snippet=_FAMILY_SHEET_TEXT),
                SearchHit(document_url=_REGISTER_URL, snippet=_REGISTER_TEXT),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return {
            _FAMILY_SHEET_URL: _FAMILY_SHEET_TEXT,
            _REGISTER_URL: _REGISTER_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Sterbweiderich",
        surname="Weber",
        max_tree_search_depth=0,
        max_requests=50,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, _LOG)


def test_register_sibling_does_not_fuse_onto_family_sheet_child(monkeypatch):
    graph = _run_crawl(monkeypatch)

    # The core INV-02 assertion: the register sibling (b. 1883) and the
    # family-sheet child (b. 1925) are two DISTINCT nodes, not one fused
    # node blending two real people.
    annas = [
        p for p in graph.people()
        if p.primary_given == "Anna" and p.primary_surname == "Weber"
    ]
    assert len(annas) == 2, (
        "the register sibling (b. 1883) must stay distinct from the "
        "family-sheet child (b. 1925)"
    )

    # One carries the register sibling's own birth data, the other the
    # family-sheet child's -- each from its own document.
    got_births = {p.birth_year for p in annas}
    assert got_births == {"8 May 1883", "1 Jan 1925"}

    anna_1883 = next(p for p in annas if p.birth_year == "8 May 1883")
    anna_1925 = next(p for p in annas if p.birth_year == "1 Jan 1925")

    # The subject resolves to a single Sterbweiderich Weber node (both documents
    # state b. 1870 in the same place).
    Sterbweiderichs = [
        p for p in graph.people()
        if p.primary_given == "Sterbweiderich" and p.primary_surname == "Weber"
    ]
    assert len(Sterbweiderichs) == 1
    Sterbweiderich = Sterbweiderichs[0]

    # The b. 1925 child is Sterbweiderich's child: a parent-child edge from him.
    assert any(
        rel.type == "parent-child"
        and rel.person_a == Sterbweiderich.id
        and rel.person_b == anna_1925.id
        for rel in graph.relationships()
    ), "the b. 1925 child must remain Sterbweiderich's child via a parent-child edge"

    # The b. 1883 register sibling is a sibling of Sterbweiderich ...
    assert any(
        rel.type == "sibling"
        and {rel.person_a, rel.person_b} == {Sterbweiderich.id, anna_1883.id}
        for rel in graph.relationships()
    ), "the b. 1883 register sibling must be linked as a sibling of Sterbweiderich"

    # ... and is NOT a parent-child child of Sterbweiderich.
    assert not any(
        rel.type == "parent-child"
        and rel.person_a == Sterbweiderich.id
        and rel.person_b == anna_1883.id
        for rel in graph.relationships()
    ), "the b. 1883 register sibling must not be a child of Sterbweiderich"

    # Every relationship endpoint resolves to an existing person.
    known_ids = {p.id for p in graph.people()}
    assert all(
        rel.person_a in known_ids and rel.person_b in known_ids
        for rel in graph.relationships()
    )
