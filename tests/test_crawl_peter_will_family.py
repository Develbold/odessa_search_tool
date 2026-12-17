"""Full synthetic two-generation crawl regression for the post-crawl family
consistency pass (M050/S05 T03).

The discovered Neu Arcis shape, reproduced with committed synthetic-pool names
(INV-05): a b.1809 father and his b.1844 same-named son, each with his own
wife and children. A register states child rows with a bare ``Peter`` father
cell, and the father's 1864 death record names only ``Peter`` too. Before the
post-crawl pass the graph can put the son's children on the grandfather, put
the father's death on the son, keep the son as two identities, and split a
child's birth and death records.

``run_crawl`` is driven through stubbed transport (the established
``discover_form`` / ``search_all_categories`` / ``fetch_document`` seam) so the
real orchestrator, parser, identity resolution and post-crawl pass all run.
The assertions are the slice's acceptance criteria:

* the b.1809 father and b.1844 son are distinct nodes;
* the son's children attach to the son, not the father;
* no child has two distinct ``Peter`` fathers;
* the 28 Dec 1864 death belongs to the father;
* the son is one node;
* Christina's 1866 birth and 1867 death are one node;
* two distinct death events (a different year each) remain separate.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_peter_Siedkamp_family")
_VARIANTS = load_variant_table()

_URL_SON = "https://example.invalid/kienholz-son-sheet.txt"
_URL_FATHER = "https://example.invalid/kienholz-father-sheet.txt"
_URL_DEATH = "https://example.invalid/kienholz-death-register.txt"
_URL_BIRTH = "https://example.invalid/kienholz-birth-register.txt"

_SON_SHEET = (
    "Family Sheet\n"
    "\n"
    "husband:  Kienholz    Peter     15 May 1844 Neu Arcis\n"
    "wife:     Quellmoor   Rosine    1 Jan 1845 Neu Arcis   m. 1864 in Neu Arcis\n"
    "children:               Christina  31 Aug 1866 Neu Arcis\n"
    "                        Gottlieb   12 Mar 1868 Neu Arcis\n"
    "                        Magdalene  3 Jul 1872 Neu Arcis\n"
)

_FATHER_SHEET = (
    "Family Sheet\n"
    "\n"
    "husband:  Kienholz    Peter     15 May 1809 Sarata\n"
    "wife:     Quellenfeld  Rosina    1 Jan 1811 Sarata      m. 1826 in Sarata\n"
    "children:               Peter     15 May 1844 Neu Arcis\n"
    "                        Jakob     1 Jan 1832 Neu Arcis\n"
    "                        Anna      1 Jan 1836 Neu Arcis\n"
)

_REG_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge  Birthplace"
)


def _reg_row(
    name, day_month, year_place, father, mother, film="2766533/1", pge="14",
    origin="",
):
    """One REG-FM data row at the parser's own column starts.

    ``origin`` fills the death register's ``Birthplace`` column -- the
    deceased's stated ORIGIN (M094/S01 T01), which a death-kind document
    keeps out of the event place. Birth-kind rows leave it empty, where the
    same label stays an empty when-column exactly as before.
    """
    return (
        f"{name:<30}{day_month:<7}{year_place:<19}{father:<16}{mother:<25}"
        f"{film:<10}{pge:<5}{origin}"
    )


def _register(title, rows):
    return "\n".join([title, "", _REG_HEADER, *rows]) + "\n"


# The death register's Peter row states the death EVENT place (``Neu
# Arcis``) and, in the real arc186db.txt geometry, the deceased's ORIGIN
# (``Sarata``) in its Birthplace column. Pre-M094/S01 the fixture had no
# such column, so ``Sarata`` doubled as the event place -- a shape that can
# no longer corroborate the father now that the row states its true origin.
# The Christina row names the couple and is the child death record the pass
# must link to her birth.
_DEATH_REGISTER = _register(
    "Neu Arcis Death Records, 1860-1870 (R. Vennhaus)",
    [
        _reg_row(
            "Kienholz, Peter", "28 Dec", "1864 Neu Arcis", "", "",
            pge="14", origin="Sarata",
        ),
        _reg_row("Kienholz, Christina", "20 Oct", "1867 Neu Arcis", "Peter", "Quellmoor, Rosine", pge="15"),
        _reg_row("Dornfeld, Jakob", "28 Dec", "1861 Neu Arcis", "Johann", "Quellmoor, Eva", pge="109"),
        _reg_row("Kessler, Magdalene", "15 Jul", "1860 Arzis", "Friedrich", "Weber, Christina", pge="18"),
        _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Friedrich", "Mueller, Christina", pge="19"),
    ],
)

_BIRTH_REGISTER = _register(
    "Neu Arcis Birth Records, 1860-1880 (R. Vennhaus)",
    [
        _reg_row("Kienholz, Christina", "31 Aug", "1866 Neu Arcis", "Peter", "Quellmoor, Rosine", pge="14"),
        _reg_row("Kienholz, Gottlieb", "12 Mar", "1868 Neu Arcis", "Peter", "Quellmoor, Rosine", pge="15"),
        _reg_row("Kienholz, Magdalene", "3 Jul", "1872 Neu Arcis", "Peter", "Quellmoor, Rosine", pge="16"),
        _reg_row("Dornfeld, Jakob", "28 Dec", "1861 Neu Arcis", "Johann", "Quellmoor, Eva", pge="109"),
        _reg_row("Kessler, Magdalene", "15 Jul", "1860 Arzis", "Friedrich", "Weber, Christina", pge="18"),
    ],
)

_DOCUMENTS = {
    _URL_SON: _SON_SHEET,
    _URL_FATHER: _FATHER_SHEET,
    _URL_DEATH: _DEATH_REGISTER,
    _URL_BIRTH: _BIRTH_REGISTER,
}


def _run(monkeypatch, tmp_path, caplog):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Gottlieb", "Kienholz"):
            return [SearchHit(document_url=_URL_SON, snippet=_SON_SHEET)]
        if (given, surname) == ("Peter", "Kienholz"):
            # The father sheet opens the second generation, the death row
            # states the father's death on the default Peter, and the birth
            # register links the son's children through the mother cell.
            return [
                SearchHit(document_url=_URL_FATHER, snippet=_FATHER_SHEET),
                SearchHit(document_url=_URL_DEATH, snippet=_DEATH_REGISTER),
                SearchHit(document_url=_URL_BIRTH, snippet=_BIRTH_REGISTER),
            ]
        if (given, surname) == ("Christina", "Kienholz"):
            return [
                SearchHit(document_url=_URL_BIRTH, snippet=_BIRTH_REGISTER),
                SearchHit(document_url=_URL_DEATH, snippet=_DEATH_REGISTER),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return _DOCUMENTS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Gottlieb",
        surname="Kienholz",
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path,
    )
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)
    return graph


def _people_by_given(graph, given: str):
    return [
        person for person in graph.people() if person.primary_given == given
    ]


def _parent_ids(graph, person) -> set[str]:
    return {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == person.id
    }


def _has_edge(graph, a_id: str, b_id: str, rel_type: str = "parent-child") -> bool:
    return any(
        rel.type == rel_type and rel.person_a == a_id and rel.person_b == b_id
        for rel in graph.relationships()
    )


def _ledger(caplog):
    return [
        record.getMessage()
        for record in caplog.records
        if "[family-consistency]" in record.getMessage()
    ]


def test_two_generation_family_reconciles_to_a_consistent_shape(monkeypatch, tmp_path, caplog):
    graph = _run(monkeypatch, tmp_path, caplog)

    peters = {
        person.id: person for person in _people_by_given(graph, "Peter")
    }
    # Father (b.1809) and son (b.1844) are distinct, and the son is ONE node.
    father = next(p for p in peters.values() if p.birth_year == "15 May 1809")
    sons = [p for p in peters.values() if p.birth_year == "15 May 1844"]
    assert len(sons) == 1, [
        (person.id, person.birth_year) for person in sons
    ]
    son = sons[0]
    assert father.id != son.id

    # The father's origin-matched 1864 death, never the son's.
    assert father.death_year is not None and "1864" in father.death_year
    assert son.death_year is None

    # The son's children attach to the son; no child has two Peter fathers.
    children = [
        person for person in graph.people()
        if person.primary_given in {"Christina", "Gottlieb", "Magdalene"}
        and person.birth_year in {"31 Aug 1866", "12 Mar 1868", "3 Jul 1872"}
    ]
    assert len(children) == 3, [
        (person.id, person.primary_given, person.birth_year) for person in children
    ]
    for child in children:
        parents = _parent_ids(graph, child)
        peter_parents = {pid for pid in parents if pid in peters}
        assert peter_parents == {son.id}, (
            child.primary_given, peter_parents, son.id
        )
        assert _has_edge(graph, son.id, child.id)

    # Christina's 1866 birth and 1867 death are one node.
    christinas = [
        person for person in _people_by_given(graph, "Christina")
        if person.birth_year == "31 Aug 1866" or person.death_year
    ]
    assert len(christinas) == 1, [
        (person.id, person.birth_year, person.death_year) for person in christinas
    ]
    assert christinas[0].birth_year == "31 Aug 1866"
    assert christinas[0].death_year is not None and "1867" in christinas[0].death_year

    # The pass recorded its decisions at DEBUG, name-free. The death reached
    # the father either through the attribution-time death-row guard (both
    # Peters already existed when the row was read: the family-consistency
    # moves are then not needed) or through the post-crawl parent-origin
    # backstop (the father was minted after the death row). M094/S01 T03
    # pins both paths in tests/test_crawl_death_row_corroboration.py; this
    # acceptance test requires at least one name-free line recording the
    # decision.
    ledger = _ledger(caplog)
    attribution = [
        record.getMessage() for record in caplog.records
        if "[death-attribution]" in record.getMessage()
    ]
    assert (
        any("action=reassign-death" in line for line in ledger)
        or any("action=route-death" in line for line in attribution)
    ), (ledger, attribution)
    assert any("action=merge-identity" in line for line in ledger), ledger
    for line in ledger + attribution:
        assert "Kienholz" not in line and "Christina" not in line
        assert "Sarata" not in line and "Neu Arcis" not in line
        assert "http" not in line.lower()

    # Idempotent: a second pass finds nothing left to correct.
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []


def test_two_distinct_death_events_stay_separate_after_the_crawl(monkeypatch, tmp_path, caplog):
    graph = _run(monkeypatch, tmp_path, caplog)

    # A name whose only records are two death events in different years:
    # the R099 split already keeps them apart, and the consistency pass must
    # not collapse them.
    first = graph.get_or_create_person(
        "Ida", "Kienholz", _VARIANTS, 2, identity_suffix="1875",
    )
    graph.merge_person_attrs(
        first.id, death_year="4 May 1875", death_place="Neu Arcis",
    )
    second = graph.get_or_create_person(
        "Ida", "Kienholz", _VARIANTS, 2, identity_suffix="1878",
    )
    graph.merge_person_attrs(
        second.id, death_year="19 Sep 1878", death_place="Neu Arcis",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    ida_deaths = sorted(
        person.death_year for person in _people_by_given(graph, "Ida")
        if person.death_year
    )
    assert len(ida_deaths) == 2, ida_deaths
    assert not any(
        change.action == "merge-identity" for change in changes
    ), changes
