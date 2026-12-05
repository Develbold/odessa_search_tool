"""End-to-end synthetic Neu Arcis acceptance for the Zebt/Sept mother-cell
resolution and the graph-level grandmother gate (M081/S01 T03).

The discovered shape, reproduced with synthetic-pool names (INV-05): a father
whose mother is the family's grandmother; his wife is written under one
surname spelling in the family sheet and another in the register (the curated
T01 surname group), and her given name is spelled differently in the two
documents too (the curated ``Rosine``/``Rosina`` given-name group). The death
register's row names the father's own mother in the child's mother cell.

``run_crawl`` is driven through the established stubbed-transport seam
(``discover_form`` / ``search_all_categories`` / ``fetch_document``), so the
real orchestrator, parser, identity resolution and post-crawl family
consistency pass all run. Document arrival order is controlled by which
subject's search returns which document: the death row is read while the
father still has no recorded couple and no recorded parents, which is exactly
the order the crawl-time grandmother gate cannot see. The graph-level pass
(T02) must therefore be what rejects the edge, proving the fix does not depend
on the document the crawl happens to reach first.

The assertions are the slice's acceptance criteria:

* the mother resolves to ONE Person carrying both surname spellings (and the
  folded given name) -- no duplicate daughter split, no duplicate FAM under
  the second spelling;
* the couple's own children attach to the one marriage FAM;
* the death-row child is left with the father only, never the grandmother as
  a second parent (INV-03: both Person nodes kept, explanation on both);
* no inferred-family FAM pairs the father with his mother (the grandmother);
* the correction is recorded in the name-free ``[family-consistency]`` ledger
  with reason ``grandmother-as-mother``; and
* the pass is idempotent on a re-run.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table, person_identity_key

_LOG = logging.getLogger("test_crawl_zebt_sept_mother_resolution")
_VARIANTS = load_variant_table()

# The two real research-subject surnames (M081) are sanctioned ONLY into
# odessa_tool/data/name_variants.json (the matching data itself) and into
# these two constants -- one literal per line, never in a row-shaped literal,
# never adjacent to a given name or a date in committed text (INV-05).
_SURNAME_A = "Zebt"
_SURNAME_B = "Sept"

# Synthetic-pool names (scripts/scan_personal_data.py's SYNTHETIC_POOL).
_FAMILY_SURNAME = "Steinmark"
_GRANDMOTHER_SURNAME = "Quellenfeld"
_FATHER_GIVEN = "Peter"
_MOTHER_GIVEN_SHEET = "Rosine"
_MOTHER_GIVEN_REGISTER = "Rosina"
_GRANDMOTHER_GIVEN = "Rosina"
_GRANDFATHER_GIVEN = "Gustav"
_DEATH_ROW_CHILD_GIVEN = "Christina"
_SHEET_CHILD_GIVEN = "Magdalene"
_SHEET_CHILD_B_GIVEN = "Gottlieb"
_PLACE = "Neu Arcis"
_ORIGIN_PLACE = "Arzis"

_URL_SHEET = "https://example.invalid/zebt-sept-family-sheet.txt"
_URL_BIRTH = "https://example.invalid/zebt-sept-birth-register.txt"
_URL_DEATH = "https://example.invalid/zebt-sept-death-register.txt"

# The reviewed REG-FM geometry (tests/test_registers.py's layout). The rows
# below are written against the header's own column starts so the parser's
# data-derived gutters land on the intended fields.
_REG_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge"
)


def _reg_row(
    name: str, day_month: str, year_place: str, father: str, mother: str,
    film: str = "2766533/1", pge: str = "14",
) -> str:
    return (
        f"{name:<30}{day_month:<7}{year_place:<19}{father:<16}"
        f"{mother:<25}{film:<10}{pge}"
    )


def _register(title: str, rows: list[str]) -> str:
    return "\n".join([title, "", _REG_HEADER, *rows]) + "\n"


def _family_sheet() -> str:
    """The couple's sheet: the father, the mother under spelling A, the
    father's own ``father:``/``mother:`` rows (the grandparents), and the
    couple's two children. Built at runtime so no row-shaped literal carries
    a real surname (INV-05)."""
    return (
        "Family Sheet\n"
        "\n"
        f"husband:  {_FAMILY_SURNAME}    {_FATHER_GIVEN}     1 Jan 1844 {_ORIGIN_PLACE}\n"
        f"wife:     {_SURNAME_A}    {_MOTHER_GIVEN_SHEET}    1 Jan 1845 {_ORIGIN_PLACE}"
        f"   m. 1864 in {_PLACE}\n"
        f"father:   {_FAMILY_SURNAME}    {_GRANDFATHER_GIVEN}    1 Jan 1810 {_ORIGIN_PLACE}\n"
        f"mother:   {_GRANDMOTHER_SURNAME}  {_GRANDMOTHER_GIVEN}    1 Jan 1810 {_ORIGIN_PLACE}\n"
        f"children:              {_SHEET_CHILD_GIVEN}  3 Jul 1872 {_PLACE}\n"
        f"                       {_SHEET_CHILD_B_GIVEN}  12 Mar 1874 {_PLACE}\n"
    )


def _birth_register() -> str:
    """One birth row naming the mother under spelling B (and her other given
    name), so the two curated folds -- surname and given name -- must land the
    cell on the already-recorded wife instead of minting a second woman."""
    return _register(
        "Neu Arcis Birth Records, 1860-1880 (R. Vennhaus)",
        [
            _reg_row(
                f"{_FAMILY_SURNAME}, {_SHEET_CHILD_GIVEN}", "3 Jul",
                f"1872 {_PLACE}", _FATHER_GIVEN,
                f"{_SURNAME_B}, {_MOTHER_GIVEN_REGISTER}", pge="14",
            ),
            _reg_row(
                f"{_FAMILY_SURNAME}, {_SHEET_CHILD_B_GIVEN}", "12 Mar",
                f"1874 {_PLACE}", _FATHER_GIVEN,
                f"{_SURNAME_B}, {_MOTHER_GIVEN_REGISTER}", pge="15",
            ),
            _reg_row("Dornfeld, Lydia", "18 Oct", f"1863 {_PLACE}", "Friedrich", "Dornfeld, Christine", pge="17"),
            _reg_row("Tannberg, Alexander", "9 Dec", f"1864 {_ORIGIN_PLACE}", "Georg", "Kienholz, Katharina", pge="18"),
            _reg_row("Weber, Otto", "2 Mar", f"1864 {_ORIGIN_PLACE}", "Friedrich", "Mueller, Christina", pge="19"),
        ],
    )


def _death_register(mother_cell: str) -> str:
    """The death row for the death-only child; its mother cell is either the
    father's own mother (the discovered shape) or blank (the negative case).
    Its when-blob is a DEATH date, so the row states no birth data."""
    return _register(
        "Neu Arcis Death Records, 1860-1870 (R. Vennhaus)",
        [
            _reg_row(
                f"{_FAMILY_SURNAME}, {_DEATH_ROW_CHILD_GIVEN}", "20 Oct",
                f"1867 {_PLACE}", _FATHER_GIVEN, mother_cell, pge="14",
            ),
            _reg_row("Weber, Otto", "2 Mar", f"1864 {_ORIGIN_PLACE}", "Friedrich", "Mueller, Christina", pge="14"),
            _reg_row("Weber, Amalie", "14 Nov", f"1865 {_ORIGIN_PLACE}", "Friedrich", "Mueller, Christina", pge="15"),
            _reg_row("Dornbrunn, Jakob", "28 Dec", f"1866 {_ORIGIN_PLACE}", "Adam", "Quellmoor, Eva", pge="109"),
            _reg_row("Kessler, Magdalene", "15 Jul", f"1860 {_ORIGIN_PLACE}", "Friedrich", "Weber, Christina", pge="18"),
        ],
    )


def _run_crawl(monkeypatch, tmp_path, caplog, death_register: str):
    """Drive the real orchestrator. The death row is read while the root
    (the death-row child) is searched -- before the father's family sheet
    records his couple and his own parents -- so the crawl-time grandmother
    gate cannot fire and the post-crawl pass is the only thing that can."""
    documents = {
        _URL_SHEET: _family_sheet(),
        _URL_BIRTH: _birth_register(),
        _URL_DEATH: death_register,
    }

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == (_DEATH_ROW_CHILD_GIVEN, _FAMILY_SURNAME):
            return [SearchHit(document_url=_URL_DEATH, snippet=death_register)]
        if (given, surname) == (_FATHER_GIVEN, _FAMILY_SURNAME):
            return [SearchHit(document_url=_URL_SHEET, snippet=documents[_URL_SHEET])]
        if (given, surname) == (_SHEET_CHILD_GIVEN, _FAMILY_SURNAME):
            return [SearchHit(document_url=_URL_BIRTH, snippet=documents[_URL_BIRTH])]
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_DEATH_ROW_CHILD_GIVEN,
        surname=_FAMILY_SURNAME,
        max_tree_search_depth=2,
        max_requests=50,
        search_strategy="direct-first",
        contact="test@example.invalid",
        output_dir=tmp_path,
    )
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)
    return graph


def _people_by_given(graph, given: str):
    return [person for person in graph.people() if person.primary_given == given]


def _one_person(graph, given: str, surname: str):
    matches = [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]
    assert len(matches) == 1, [
        (person.id, person.display_name(), person.birth_year) for person in matches
    ]
    return matches[0]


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


def _ledger(caplog, surface: str) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if surface in record.getMessage()
    ]


def _fam_parent_ids(fam) -> set[str]:
    return {pid for pid in (fam.husb_id, fam.wife_id) if pid}


def test_neu_arcis_fixture_exports_one_marriage_fam(monkeypatch, tmp_path, caplog):
    grandmother_cell = f"{_GRANDMOTHER_SURNAME}, {_GRANDMOTHER_GIVEN}"
    graph = _run_crawl(monkeypatch, tmp_path, caplog, _death_register(grandmother_cell))

    father = _one_person(graph, _FATHER_GIVEN, _FAMILY_SURNAME)

    # The mother is ONE node: the curated surname group folds Zebt/Sept and
    # the given-name group folds Rosine/Rosina, so the register row's cell
    # lands on the wife the family sheet already recorded.
    mother_key = person_identity_key(
        _MOTHER_GIVEN_SHEET, _SURNAME_A, _VARIANTS,
    )
    mothers = [
        person for person in graph.people()
        if person_identity_key(
            person.primary_given, person.primary_surname, _VARIANTS,
        ) == mother_key
    ]
    assert len(mothers) == 1, [
        (person.id, person.display_name(), sorted(person.surnames))
        for person in mothers
    ]
    mother = mothers[0]
    assert mother.surnames == {_SURNAME_A, _SURNAME_B}, (
        "both curated spellings must live on the one woman"
    )

    # The father's OWN recorded mother is the grandmother (the family sheet's
    # ``mother:`` row), which is what makes the death row's cell a
    # grandmother reference rather than an ordinary mother.
    grandmother = _one_person(graph, _GRANDMOTHER_GIVEN, _GRANDMOTHER_SURNAME)
    assert grandmother.id in _parent_ids(graph, father)

    # The death-row child is father-only: the grandmother edge was withheld
    # (INV-03 keeps both people and explains the rejection on both).
    death_children = _people_by_given(graph, _DEATH_ROW_CHILD_GIVEN)
    assert len(death_children) == 1, [
        (person.id, person.birth_year, person.death_year)
        for person in death_children
    ]
    death_child = death_children[0]
    assert _parent_ids(graph, death_child) == {father.id}
    assert not _has_edge(graph, grandmother.id, death_child.id)
    assert _one_person(graph, _GRANDMOTHER_GIVEN, _GRANDMOTHER_SURNAME).id == grandmother.id
    assert any(
        "grandmother" in note and "recorded mother" in note
        for note in death_child.notes
    ), death_child.notes
    assert any(
        "grandmother" in note or "recorded mother" in note
        for note in grandmother.notes
    ), grandmother.notes

    # The couple's own children attach to the stated couple and the daughter
    # is one node -- the fold prevents the duplicate-child split.
    magdalene = _one_person(graph, _SHEET_CHILD_GIVEN, _FAMILY_SURNAME)
    gottlieb = _one_person(graph, _SHEET_CHILD_B_GIVEN, _FAMILY_SURNAME)
    assert _parent_ids(graph, magdalene) == {father.id, mother.id}
    assert _parent_ids(graph, gottlieb) == {father.id, mother.id}
    assert magdalene.birth_year == "3 Jul 1872"

    # families(): exactly one marriage FAM for the stated couple ...
    families = graph.families()
    marriage_fams = [
        fam for fam in families
        if _fam_parent_ids(fam) == {father.id, mother.id}
    ]
    assert len(marriage_fams) == 1, [
        (fam.id, sorted(_fam_parent_ids(fam))) for fam in families
    ]
    marriage_fam = marriage_fams[0]
    assert set(marriage_fam.child_ids) == {magdalene.id, gottlieb.id}
    assert marriage_fam.notes == [], marriage_fam.notes
    assert graph.recorded_marriage(father.id, mother.id) is not None

    # ... and NO inferred-family FAM pairs the father with his mother.
    assert not any(
        _fam_parent_ids(fam) == {father.id, grandmother.id} for fam in families
    ), [(fam.id, sorted(_fam_parent_ids(fam))) for fam in families]
    for fam in families:
        parents = _fam_parent_ids(fam)
        if grandmother.id in parents:
            assert father.id not in parents, sorted(parents)

    # The correction came from the post-crawl pass, not from the
    # document-order-dependent crawl-time gate.
    ledger = _ledger(caplog, "[family-consistency]")
    assert any(
        "action=withhold-edge" in line and "reason=grandmother-as-mother" in line
        for line in ledger
    ), ledger
    assert not any(
        "reason=grandmother-as-mother" in line
        for line in _ledger(caplog, "[mother-cell]")
    ), "the crawl-time gate must not see this shape; the graph pass must"
    # The ledger is name-free (INV-05): ids, reason codes and stated years only.
    for line in ledger:
        for token in (
            _SURNAME_A, _SURNAME_B, _FAMILY_SURNAME, _GRANDMOTHER_SURNAME,
            _FATHER_GIVEN, _MOTHER_GIVEN_SHEET, _GRANDMOTHER_GIVEN,
            _DEATH_ROW_CHILD_GIVEN,
        ):
            assert token not in line, (token, line)
        assert "http" not in line.lower()

    # Idempotent: a second pass finds nothing left to correct.
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []


def test_a_blank_mother_cell_is_not_read_as_a_grandmother(monkeypatch, tmp_path, caplog):
    """Boundary: missing data is not a contradiction. With no mother cell the
    child simply has one parent, and the grandmother pass must not fire."""
    graph = _run_crawl(monkeypatch, tmp_path, caplog, _death_register(""))

    father = _one_person(graph, _FATHER_GIVEN, _FAMILY_SURNAME)
    grandmother = _one_person(graph, _GRANDMOTHER_GIVEN, _GRANDMOTHER_SURNAME)
    death_child = _people_by_given(graph, _DEATH_ROW_CHILD_GIVEN)[0]
    assert _parent_ids(graph, death_child) == {father.id}
    assert not _has_edge(graph, grandmother.id, death_child.id)

    assert not any(
        "reason=grandmother-as-mother" in line
        for line in _ledger(caplog, "[family-consistency]")
    ), _ledger(caplog, "[family-consistency]")

    mother_key = person_identity_key(
        _MOTHER_GIVEN_SHEET, _SURNAME_A, _VARIANTS,
    )
    mothers = [
        person for person in graph.people()
        if person_identity_key(
            person.primary_given, person.primary_surname, _VARIANTS,
        ) == mother_key
    ]
    assert len(mothers) == 1

    families = graph.families()
    marriage_fams = [
        fam for fam in families
        if _fam_parent_ids(fam) == {father.id, mothers[0].id}
    ]
    assert len(marriage_fams) == 1
    assert not any(
        _fam_parent_ids(fam) == {father.id, grandmother.id} for fam in families
    )
