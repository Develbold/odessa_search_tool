"""Crawl-level proof of the death-before-family reattachment (M060/S06 T05).

The unit battery (``tests/test_death_before_family_reattachment.py``) builds
the graph state directly and the rollback battery drives the flag plumbing.
This module is the end-to-end proof on the surface the operator actually
runs: the real ``crawl.run_crawl`` orchestrator, reached through stubbed
transport, over a synthetic corpus that reproduces the measured
infant/adult shape:

* an infant whose own birth-and-death rows state 22 Feb / 14 Aug 1848, and
* an adult of the same name whose marriage and children are recorded from
  1875 on,

which resolve onto one Person because the name is the same. After the crawl's
family-consistency pass the adult must own the marriage and the whole child
set while the infant keeps only its own facts (birth, death, parents), and the
exported artefacts must be valid: one ``_SID`` per INDI, no ``DEAT`` before
``BIRT``, no dangling pointers, and no family whose child set repeats.

Every name and place is from the committed synthetic pool (INV-05); the
crawled documents live in the test's own ``tmp_path`` and never touch the
shared (symlinked) ``odessa_results`` directory.
"""

from __future__ import annotations

import csv
import logging
import re
from pathlib import Path

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.csv_export import export_csv
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.gedcom_validate import validate_gedcom
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_euphrosina_family")

# ---------------------------------------------------------------------------
# The synthetic corpus: one REG-FM birth register, one death register, one
# family sheet naming the couple, and the adult fragment's own sheet.
# ---------------------------------------------------------------------------

_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge"
)
_URL_BIRTH = "https://example.invalid/es-birth.txt"
_URL_DEATH = "https://example.invalid/es-death.txt"
_URL_SHEET = "https://example.invalid/es-sheet.txt"
_URL_ADULT = "https://example.invalid/es-adult.txt"


def _reg_row(name, day_month, year_place, father, mother, film="2766533/1", pge="14"):
    """One REG-FM data row at the parser's own column starts."""
    return (
        f"{name:<30}{day_month:<7}{year_place:<19}{father:<16}{mother:<25}"
        f"{film:<10}{pge}"
    )


def _register(title, rows):
    return "\n".join([title, "", _HEADER, *rows]) + "\n"


# The infant's own birth row, two children whose mother cell names her (so the
# child edges resolve onto her identity), plus rows for unrelated people so
# the register is not a single-family stub.
_BIRTH = _register(
    "Neu Arcis Birth Records, 1840-1890 (R. Vennhaus)",
    [
        _reg_row("Farnwald, Anna", "22 Feb", "1848 Neu Arcis", "Gottlieb", "Moosbeck, Rosine"),
        _reg_row("Farnwald, Christiana", "3 Jul", "1872 Neu Arcis", "Ludwig", "Farnwald, Anna"),
        _reg_row("Farnwald, Gustav", "1 Jan", "1882 Neu Arcis", "Ludwig", "Farnwald, Anna"),
        _reg_row("Kessler, Jakob", "28 Dec", "1861 Neu Arcis", "Johann", "Moosbeck, Eva"),
        _reg_row("Dornfeld, Otto", "2 Mar", "1864 Arzis", "Sterbweiderich", "Quellmoor, Christina"),
    ],
)
# The infant's own death row (14 Aug 1848) plus rows for unrelated people.
_DEATH = _register(
    "Neu Arcis Death Records, 1840-1890 (R. Vennhaus)",
    [
        _reg_row("Farnwald, Anna", "14 Aug", "1848 Neu Arcis", "", ""),
        _reg_row("Kessler, Jakob", "28 Dec", "1871 Neu Arcis", "Johann", "Moosbeck, Eva"),
        _reg_row("Dornfeld, Magdalene", "15 Jul", "1870 Arzis", "Sterbweiderich", "Quellmoor, Christina"),
        _reg_row("Kessler, Eva", "3 Sep", "1878 Arzis", "Johann", "Moosbeck, Eva"),
        _reg_row("Dornfeld, Otto", "2 Mar", "1874 Arzis", "Sterbweiderich", "Quellmoor, Christina"),
        _reg_row("Dornfeld, Ida", "2 Mar", "1876 Arzis", "Sterbweiderich", "Quellmoor, Christina"),
    ],
)
# The family sheet: the wife row states no dates of its own, so the couple
# resolves onto the default Anna -- the infant. This is the defect's seam.
_SHEET = (
    "husband:  Farnwald     Ludwig     1 Jan 1815 Sarata\n"
    "wife:     Farnwald     Anna                      m. 1875 in Neu Arcis\n"
    "children:              Christiana 1 Jan 1876 Neu Arcis\n"
    "                       Sterbweiderich  1 Jan 1879 Neu Arcis\n"
)
# The same-named adult fragment: the source states her own birth here. The
# crawl merges that stated 1835 birth into the 1848 identity as a source
# disagreement (INV-02 keeps the first stated value), so the identity the
# family moves onto is the pass's no-identifiable-adult fallback: a distinct
# same-name identity with no copied vital facts. Either way the family must
# end on an adult that is not the dead infant.
_ADULT = (
    "husband:  Farnwald     Ludwig     1 Jan 1815 Sarata\n"
    "wife:     Farnwald     Anna       1 Jan 1835 Neu Arcis   m. 1875 in Neu Arcis\n"
)
_DOCS = {
    _URL_BIRTH: _BIRTH,
    _URL_DEATH: _DEATH,
    _URL_SHEET: _SHEET,
    _URL_ADULT: _ADULT,
}


def _run_crawl(monkeypatch, caplog, tmp_path):
    """Drive the real orchestrator through stubbed transport (offline)."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Anna", "Farnwald"):
            return [
                SearchHit(document_url=_URL_BIRTH, snippet=_BIRTH),
                SearchHit(document_url=_URL_DEATH, snippet=_DEATH),
                SearchHit(document_url=_URL_SHEET, snippet=_SHEET),
            ]
        if (given, surname) == ("Ludwig", "Farnwald"):
            return [SearchHit(document_url=_URL_ADULT, snippet=_ADULT)]
        return []

    def fake_fetch_document(session, url, logger):
        return _DOCS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Anna",
        surname="Farnwald",
        max_tree_search_depth=2,
        max_requests=80,
        contact="test@example.invalid",
        output_dir=tmp_path,
    )
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        return crawl.run_crawl(config, _LOG)


def _annas(graph):
    return [person for person in graph.people() if person.primary_given == "Anna"]




# ---------------------------------------------------------------------------
# 1. After the crawl, the adult owns the whole family and the infant only its
#    own facts.
# ---------------------------------------------------------------------------

def test_crawl_moves_the_marriage_and_every_child_onto_the_adult(monkeypatch, caplog, tmp_path):
    graph = _run_crawl(monkeypatch, caplog, tmp_path)

    annas = _annas(graph)
    assert len(annas) == 2, [(p.id, p.birth_year, p.death_year) for p in annas]
    infant = next(p for p in annas if p.death_year)
    adult = next(p for p in annas if not p.death_year)

    # The infant keeps exactly the facts its own two rows state.
    assert "1848" in infant.birth_year and "1848" in infant.death_year
    assert graph.spouses_of(infant.id) == []
    assert graph.children_of(infant.id) == []
    parents = {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == infant.id
    }
    assert {p.primary_given for p in graph.people() if p.id in parents} == {
        "Gottlieb", "Rosine",
    }

    # The adult owns the marriage and the children the infant was holding --
    # the two register children whose mother cell names her.  The sheet's own
    # children rows are dated (1876/1879), so their edges are withheld from the
    # dead infant by the chronology check (INV-03) instead of being parked on
    # it and moved; the sheet's Christiana resolves onto the register
    # Christiana's identity by name, so no digit-tainted duplicate child is
    # listed.  No child is listed twice.
    ludwigs = [p for p in graph.people() if p.primary_given == "Ludwig"]
    assert len(ludwigs) == 1, [(p.id, p.birth_year) for p in ludwigs]
    ludwig = ludwigs[0]
    assert graph.spouses_of(adult.id) == [ludwig.id]
    assert graph._marriages[frozenset({adult.id, ludwig.id})] == ("1875", "Neu Arcis")
    owned = sorted(
        graph._people[child_id].primary_given for child_id in graph.children_of(adult.id)
    )
    assert owned == ["Christiana", "Gustav"], owned
    # M071/S05 T02: the sheet's fused name-cell child now carries a clean name
    # and its own birth data, so no person in the graph is digit-tainted.
    for person in graph.people():
        name = f"{person.primary_given or ''} {person.primary_surname or ''}".strip()
        assert not any(ch.isdigit() for ch in name), name

    # The move is ledgered name-free, once, naming both identities by id.
    lines = [
        record.getMessage() for record in caplog.records
        if "action=reattach-family" in record.getMessage()
    ]
    assert len(lines) == 1, lines
    assert "reason=death-before-family" in lines[0]
    assert f"person={infant.id}" in lines[0]
    assert f"related={adult.id}" in lines[0]
    for name in ("Anna", "Farnwald", "Ludwig", "Christiana"):
        assert name not in lines[0]


# ---------------------------------------------------------------------------
# 2. The exported GEDCOM/CSV of that crawl pass the structural gates.
# ---------------------------------------------------------------------------

def _gedcom_years(block: str, tag: str) -> list[int]:
    """Every ``DATE`` year of the block's level-1 ``tag`` events."""
    years: list[int] = []
    lines = block.splitlines()
    for position, line in enumerate(lines):
        if line.strip() != f"1 {tag}":
            continue
        for follow in lines[position + 1:]:
            if re.match(r"^[01] ", follow):
                break
            match = re.match(r"^2 DATE .*\b(1[5-9]\d\d|20\d\d)\b", follow.strip())
            if match:
                years.append(int(match.group(1)))
        continue
    return years


def test_exported_artefacts_pass_the_structural_gates(monkeypatch, caplog, tmp_path):
    graph = _run_crawl(monkeypatch, caplog, tmp_path)
    variants = load_variant_table()
    root = graph.get_or_create_person("Anna", "Farnwald", variants, 0)

    ged_path = tmp_path / "Farnwald_Anna.ged"
    write_gedcom(graph, ged_path, 0.5, root_id=root.id)
    export_csv(
        graph,
        tmp_path / "Farnwald_Anna_people.csv",
        tmp_path / "Farnwald_Anna_relationships.csv",
    )

    report = validate_gedcom(str(ged_path))
    assert report["ok"] is True, report.get("errors")
    assert report["counts"]["unique_sid"] == report["counts"]["indi"]

    text = ged_path.read_text(encoding="utf-8")
    blocks = [block for block in re.split(r"\n(?=0 @)", text) if block.startswith("0 @")]
    assert blocks
    for block in blocks:
        birt = _gedcom_years(block, "BIRT")
        deat = _gedcom_years(block, "DEAT")
        if birt and deat:
            assert min(deat) >= min(birt), block

    # No family repeats a child, and no two families share one child set.
    child_sets: list[tuple[str, ...]] = []
    for block in blocks:
        if "@ FAM" not in block.splitlines()[0]:
            continue
        links = re.findall(r"\n1 CHIL @([^@]+)@", block)
        assert len(links) == len(set(links)), block
        if links:
            child_sets.append(tuple(sorted(links)))
    assert len(child_sets) == len(set(child_sets)), child_sets

    # The CSV agrees with the graph: the adult is the spouse the people row
    # names, the infant is nobody's spouse or parent, and the relationships
    # file carries no byte-identical duplicate row (a pair may legitimately
    # appear once per citing document -- the export records evidence rows).
    with (tmp_path / "Farnwald_Anna_people.csv").open(newline="", encoding="utf-8") as handle:
        people = {row["id"]: row for row in csv.DictReader(handle)}
    infant = next(p for p in _annas(graph) if p.death_year)
    adult = next(p for p in _annas(graph) if not p.death_year)
    assert people[adult.id]["spouses"] == "Ludwig Farnwald"
    assert people[infant.id]["spouses"] == ""
    with (tmp_path / "Farnwald_Anna_relationships.csv").open(
        newline="", encoding="utf-8",
    ) as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == len({tuple(row.values()) for row in rows}), (
        "byte-identical duplicate relationship rows in the CSV export"
    )
    infant_edges = [
        row for row in rows
        if row["person_a_id"] == infant.id
        and row["relation_type"] in ("spouse", "parent-child", "child", "parent")
    ]
    assert infant_edges == [], infant_edges
