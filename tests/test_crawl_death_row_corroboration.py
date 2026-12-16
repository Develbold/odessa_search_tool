"""Full-crawl acceptance tests for the death-row corroboration guard
(M094/S01 T03, R165).

The motivating corpus shape, reproduced with committed synthetic-pool names
(INV-05): a b.1809 father born in ``Poland`` and his b.1844 same-named son
born in ``Neu Arcis``, both with wives and dated children. A columnar death
register states the father's 28 Dec 1864 death with the event place
``Neu Arcis`` and the deceased's ORIGIN ``Poland`` in its ``Birthplace``
column. Name-only attribution cannot choose between the two Peters; the
origin can.

``run_crawl`` is driven through the established stubbed transport seam
(``discover_form`` / ``search_all_categories`` / ``fetch_document``) so the
real orchestrator, register parser, identity resolution, attribution guard
and post-crawl consistency pass all run. The tests pin:

* (a) the 1864 origin-``Poland`` death lands on the elder, never the son --
  both when the guard can route at attribution time (both Peters already
  exist) and when it cannot (the father is minted later, so the
  order-independent post-crawl backstop must move it);
* (b) a death row whose origin matches the son's birth place attaches to
  the son;
* (c) a death row with no origin, no stated birth data and no parent cells
  (the 1973 Portland class) is withheld from both identities -- unattributed
  with an INV-03 note, never merged by name;
* (d) exactly one name-free ledger line per refusal/route, carrying ids and
  a reason code only -- never a name, a place or document text.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_death_row_corroboration")
_VARIANTS = load_variant_table()

_URL_SON = "https://example.invalid/kienholz-son-sheet.txt"
_URL_FATHER = "https://example.invalid/kienholz-father-sheet.txt"
_URL_DEATH = "https://example.invalid/kienholz-death-register.txt"
_URL_BIRTH = "https://example.invalid/kienholz-birth-register.txt"

_SON_SHEET = (
    "Family Sheet\n"
    "\n"
    "husband:  Kienholz   Peter     15 May 1844 Neu Arcis\n"
    "wife:     Quellmoor  Rosine    1 Jan 1845 Neu Arcis   m. 1864 in Neu Arcis\n"
    "children:               Christina  31 Aug 1866 Neu Arcis\n"
    "                        Gottlieb   12 Mar 1868 Neu Arcis\n"
    "                        Magdalene  3 Jul 1872 Neu Arcis\n"
)

# The father's recorded birth place is the ORIGIN the 1864 death row states.
_FATHER_SHEET = (
    "Family Sheet\n"
    "\n"
    "husband:  Kienholz   Peter     15 May 1809 Poland\n"
    "wife:     Quellenfeld  Rosina    1 Jan 1811 Poland      m. 1826 in Poland\n"
    "children:               Peter     15 May 1844 Neu Arcis\n"
    "                        Jakob     1 Jan 1832 Neu Arcis\n"
    "                        Anna      1 Jan 1836 Neu Arcis\n"
)

# The reviewed REG-FM geometry WITH the death register's ``Birthplace``
# column (M094/S01 T01). Birth-kind rows leave the column empty, where the
# same label stays an empty when-column exactly as before.
_REG_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge  Birthplace"
)


def _reg_row(
    name, day_month, year_place, father, mother, film="2766533/1", pge="14",
    origin="",
):
    return (
        f"{name:<30}{day_month:<7}{year_place:<19}{father:<16}{mother:<25}"
        f"{film:<10}{pge:<5}{origin}"
    )


def _register(title, rows):
    return "\n".join([title, "", _REG_HEADER, *rows]) + "\n"


# The birth register shares the header; its Birthplace cells stay empty.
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


def _death_register(peter_row):
    """The death register with the Peter row under test plus four bystander
    rows (the parser's five-data-row minimum)."""
    return _register(
        "Neu Arcis Death Records, 1860-1880 (R. Vennhaus)",
        [
            peter_row,
            _reg_row("Kienholz, Christina", "20 Oct", "1867 Neu Arcis", "Peter", "Quellmoor, Rosine", pge="15"),
            _reg_row("Dornfeld, Jakob", "28 Dec", "1861 Neu Arcis", "Johann", "Quellmoor, Eva", pge="109"),
            _reg_row("Kessler, Magdalene", "15 Jul", "1860 Arzis", "Friedrich", "Weber, Christina", pge="18"),
            _reg_row("Weber, Otto", "2 Mar", "1864 Arzis", "Friedrich", "Mueller, Christina", pge="19"),
        ],
    )


# The father's 1864 death: event place Neu Arcis, stated origin Poland.
_DEATH_PETER_1864 = _reg_row(
    "Kienholz, Peter", "28 Dec", "1864 Neu Arcis", "", "", pge="14",
    origin="Poland",
)
# A death whose stated origin matches the SON's recorded birth place.
_DEATH_PETER_1888 = _reg_row(
    "Kienholz, Peter", "4 May", "1888 Neu Arcis", "", "", pge="16",
    origin="Neu Arcis",
)
# The 1973 Portland class: a dated death with no origin, no stated birth
# data and no parent cells -- nothing corroborates any identity.
_DEATH_PETER_1973 = _reg_row(
    "Kienholz, Peter", "23 Feb", "1973 Portland", "", "", pge="31",
)


def _run(monkeypatch, tmp_path, caplog, *, peter_row, death_before_father):
    """Drive ``run_crawl`` over the synthetic two-Peter shape.

    The register parser is subject-relative, so the Peter death row is only
    read while the crawl is searching for ``Peter``. ``death_before_father``
    puts the death register ahead of the father sheet in that person's hit
    list: the row is then read while only the son identity exists (the
    crawl-order-dependent shape the post-crawl backstop must repair). When
    False the father sheet is read first and mints the elder, so the
    attribution-time guard itself can route the death.
    """
    documents = {
        _URL_SON: _SON_SHEET,
        _URL_FATHER: _FATHER_SHEET,
        _URL_DEATH: _death_register(peter_row),
        _URL_BIRTH: _BIRTH_REGISTER,
    }

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Gottlieb", "Kienholz"):
            return [SearchHit(document_url=_URL_SON, snippet=_SON_SHEET)]
        if (given, surname) == ("Peter", "Kienholz"):
            father = SearchHit(document_url=_URL_FATHER, snippet=_FATHER_SHEET)
            death = SearchHit(document_url=_URL_DEATH, snippet=documents[_URL_DEATH])
            birth = SearchHit(document_url=_URL_BIRTH, snippet=_BIRTH_REGISTER)
            if death_before_father:
                return [death, father, birth]
            return [father, death, birth]
        if (given, surname) == ("Christina", "Kienholz"):
            # Never re-fetch the death register here: a second visit would
            # replay the Peter row for another subject and could emit a
            # second attribution ledger line for the same document.
            return [SearchHit(document_url=_URL_BIRTH, snippet=_BIRTH_REGISTER)]
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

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


def _peters(graph):
    """The two Peter identities, keyed by their recorded birth year."""
    peters = [
        person for person in graph.people() if person.primary_given == "Peter"
    ]
    elder = next(p for p in peters if p.birth_year == "15 May 1809")
    sons = [p for p in peters if p.birth_year == "15 May 1844"]
    assert len(sons) == 1, [
        (p.id, p.birth_year) for p in peters
    ]
    return elder, sons[0]


def _attribution_lines(caplog):
    return [
        record.getMessage()
        for record in caplog.records
        if "[death-attribution]" in record.getMessage()
    ]


def _consistency_lines(caplog):
    return [
        record.getMessage()
        for record in caplog.records
        if "[family-consistency]" in record.getMessage()
    ]


def _assert_name_free(lines):
    """The ledger lines carry ids and reason codes only (INV-05)."""
    for line in lines:
        for forbidden in (
            "Kienholz", "Peter", "Christina", "Poland", "Neu Arcis",
            "Portland", "example.invalid", "http",
        ):
            assert forbidden not in line, (forbidden, line)


# ---------------------------------------------------------------------------
# (a) the 1864 origin-matching death belongs to the elder, never the son
# ---------------------------------------------------------------------------

def test_origin_matching_death_is_routed_to_the_elder_at_attribution_time(
    monkeypatch, tmp_path, caplog,
):
    """Both Peters exist when the row is read, so the attribution-time guard
    routes the death onto the corroborated elder identity."""
    graph = _run(
        monkeypatch, tmp_path, caplog,
        peter_row=_DEATH_PETER_1864, death_before_father=False,
    )
    elder, son = _peters(graph)

    assert elder.death_year is not None and "1864" in elder.death_year
    assert son.death_year is None
    # The stated origin travelled with the death it corroborates.
    assert elder.death_origin_place == "Poland"

    lines = _attribution_lines(caplog)
    assert len(lines) == 1, lines
    assert "action=route-death" in lines[0]
    assert "reason=origin-matches-other-identity" in lines[0]
    assert f"person={son.id}" in lines[0] and f"target={elder.id}" in lines[0]
    _assert_name_free(lines)


def test_post_crawl_backstop_moves_the_death_when_the_elder_is_minted_later(
    monkeypatch, tmp_path, caplog,
):
    """The row is read while only the son identity exists, so the
    attribution-time guard cannot route it. The post-crawl parent-origin
    backstop must move the death off the son -- and must do so by consulting
    the DEATH'S stated origin, not the event place (which names the village
    both men lived in)."""
    graph = _run(
        monkeypatch, tmp_path, caplog,
        peter_row=_DEATH_PETER_1864, death_before_father=True,
    )
    elder, son = _peters(graph)

    assert elder.death_year is not None and "1864" in elder.death_year
    assert son.death_year is None
    assert son.death_origin_place is None
    assert elder.death_origin_place == "Poland"

    # No attribution-time verdict was possible (one identity at read time).
    assert _attribution_lines(caplog) == []

    moves = [
        line for line in _consistency_lines(caplog)
        if "action=reassign-death" in line
        and "reason=parent-origin-matches-death-remark" in line
    ]
    assert len(moves) == 1, _consistency_lines(caplog)
    assert f"person={son.id}" in moves[0] and f"related={elder.id}" in moves[0]
    assert "1864" in moves[0]
    _assert_name_free(moves)


def test_origin_matching_death_attaches_to_the_son(
    monkeypatch, tmp_path, caplog,
):
    """A death row whose stated origin equals the SON's recorded birth place
    corroborates the son and attaches there -- the guard is not a
    blanket refusal."""
    graph = _run(
        monkeypatch, tmp_path, caplog,
        peter_row=_DEATH_PETER_1888, death_before_father=False,
    )
    elder, son = _peters(graph)

    assert son.death_year is not None and "1888" in son.death_year
    assert elder.death_year is None
    assert son.death_origin_place == "Neu Arcis"
    # Corroborated at attribution time: no route and no refusal line.
    assert _attribution_lines(caplog) == []


# ---------------------------------------------------------------------------
# (c) the 1973 Portland class is withheld, not merged by name
# ---------------------------------------------------------------------------

def test_uncorroborated_dated_death_is_withheld_from_both_identities(
    monkeypatch, tmp_path, caplog,
):
    graph = _run(
        monkeypatch, tmp_path, caplog,
        peter_row=_DEATH_PETER_1973, death_before_father=False,
    )
    elder, son = _peters(graph)

    assert elder.death_year is None
    assert son.death_year is None
    assert elder.death_origin_place is None
    assert son.death_origin_place is None

    # INV-03: the identity keeps a node and a reviewable note naming the
    # withheld death and its source row.
    notes = [note for person in (elder, son) for note in person.notes]
    withheld_notes = [
        note for note in notes
        if "Withheld death_year" in note and "do not corroborate" in note
    ]
    assert len(withheld_notes) == 1, notes
    assert "person_fact" in withheld_notes[0]
    assert _URL_DEATH in withheld_notes[0]

    lines = _attribution_lines(caplog)
    assert len(lines) == 1, lines
    assert "action=withhold-death" in lines[0]
    assert "reason=no-corroboration" in lines[0]
    assert f"person={son.id}" in lines[0]
    _assert_name_free(lines)
