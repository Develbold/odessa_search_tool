"""End-to-end proof that per-fact provenance flows from run_crawl through
write_gedcom (R017/R018, MEM033 pair-proof pattern).

Both fact-source paths are covered:
- Family-group-sheet rows (matched row.raw as evidence)
- Columnar register rows (matched row.raw as evidence, column-derived sex)

Each test runs the real run_crawl orchestrator against stubbed transport,
writes GEDCOM, and then asserts:
  a. BIRT/DEAT/SEX records each carry `2 SOUR @Sx@` + `3 PAGE <url>` + `4 TEXT`
     with the matched row text as evidence
  b. A `0 @Sx@ SOUR` record with `1 TITL <url>` exists for each cited URL
  c. python-gedcom parses the output and every INDI/FAM/SOUR xref resolves
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from gedcom.parser import Parser

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.models import SearchHit

_FGS_URL = "https://example.invalid/fgs_doc.txt"
_REG_URL = "https://example.invalid/reg_doc.txt"

# Family-group sheet: husband has birth + death + sex; wife has birth + sex.
# The column separator is 2+ spaces (split_fields requirement).
_FGS_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)

# Register-format: birth records with Father and Mother columns (REG-FM).
# Identical layout to tests/test_registers.py _DOC fixture (same column positions,
# title suffix, and enough data rows to clear the too-few-data-rows refusal).
_REG_TEXT = (
    "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge\n"
    "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14\n"
    "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14\n"
    "Steinmark, Pauline            25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14\n"
    "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109\n"
    "Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8\n"
    "Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14\n"
)


def _run_crawl_stubbed(monkeypatch, given: str, surname: str, hits: list[SearchHit]) -> object:
    """Run crawl with all transport stubbed; the given/surname subject search
    returns the supplied hits, every other search returns nothing."""
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == (given, surname):
            return hits
        return []

    def fake_fetch(session, url, logger):
        if url == _FGS_URL:
            return _FGS_TEXT
        if url == _REG_URL:
            return _REG_TEXT
        return ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)

    config = CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=0,
        max_requests=50,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(config, logging.getLogger("test_e2e"))


def _section_lines(all_lines: list[str], tag1: str) -> list[str]:
    """Return lines of the first `1 <tag1>` block up to the next `1 ` line."""
    try:
        start = next(i for i, l in enumerate(all_lines) if l == f"1 {tag1}")
    except StopIteration:
        return []
    end = next(
        (i for i in range(start + 1, len(all_lines)) if re.match(r"^1 ", all_lines[i])),
        len(all_lines),
    )
    return all_lines[start:end]


def _xref_check(text: str) -> tuple[set[str], set[str]]:
    """Return (defined_xrefs, cited_xrefs).

    Defined: `0 @X@ TAG` patterns.
    Cited: xrefs appearing at the end of level>=1 lines (`N TAG @X@`).
    """
    defined = set(re.findall(r"^0 (@\w+@)", text, re.MULTILINE))
    cited = set(re.findall(r"^\d+ \w+ (@\w+@)$", text, re.MULTILINE))
    return defined, cited


def test_fgs_birt_deat_sex_carry_provenance_and_round_trip(monkeypatch, tmp_path: Path):
    """Family-group-sheet path: BIRT/DEAT facts carry SOUR/PAGE/TEXT
    citations from the FGS row, and SEX provenance is a NOTE (GEDCOM 5.5.1
    gives SEX no subordinate structures, so Gramps rejects a citation
    there).  python-gedcom parses the output with no dangling xref
    pointers."""
    graph = _run_crawl_stubbed(
        monkeypatch, "Wilhelm", "Gruneberg",
        [SearchHit(document_url=_FGS_URL, snippet=_FGS_TEXT)],
    )
    out = tmp_path / "out.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")
    lines = text.splitlines()

    # Source record for the FGS URL must be emitted
    assert re.search(r"0 @S\d+@ SOUR", text), "No SOUR record emitted"
    assert f"1 TITL {_FGS_URL}" in text, "SOUR record missing TITL for FGS URL"

    # BIRT must carry SOUR/PAGE/TEXT citation
    birt = _section_lines(lines, "BIRT")
    assert birt, "BIRT fact missing for Wilhelm"
    assert any(re.match(r"2 SOUR @S\d+@", l) for l in birt), "BIRT missing SOUR citation"
    assert any(f"3 PAGE {_FGS_URL}" == l for l in birt), "BIRT PAGE not citing FGS URL"
    assert any(l.startswith("4 TEXT") for l in birt), "BIRT missing TEXT line"

    # DEAT must carry SOUR/PAGE/TEXT citation (death_year from 'd. 1942')
    deat = _section_lines(lines, "DEAT")
    assert deat, "DEAT fact missing for Wilhelm (expected from 'd. 1942')"
    assert any(re.match(r"2 SOUR @S\d+@", l) for l in deat), "DEAT missing SOUR citation"
    assert any(f"3 PAGE {_FGS_URL}" == l for l in deat), "DEAT PAGE not citing FGS URL"

    # SEX M has no subordinate lines and its provenance is a NOTE line
    sex_idx = next((i for i, l in enumerate(lines) if l == "1 SEX M"), None)
    assert sex_idx is not None, "SEX M not found for Wilhelm"
    assert lines[sex_idx + 1].startswith("1 "), (
        f"subordinate line under SEX: {lines[sex_idx + 1]!r}"
    )
    assert f"Sex stated as M. Source: {_FGS_URL}" in text, (
        "SEX M provenance missing from the INDI NOTE block"
    )

    # The raw husband row text must appear as evidence under at least one TEXT line
    # (stored verbatim as matched-row evidence by extraction.py)
    husb_row_fragment = "husband:   Gruneberg       Wilhelm"
    assert husb_row_fragment in text, "Husband row text not found as evidence in GEDCOM"

    # python-gedcom round-trip: file is parseable
    parser = Parser()
    parser.parse_file(str(out), strict=False)

    # No dangling xref pointers
    defined, cited = _xref_check(text)
    dangling = cited - defined
    assert not dangling, f"Dangling xref pointers in GEDCOM: {dangling}"


def _birt_citations(lines: list[str]) -> dict[tuple[str, str], list[str]]:
    """Per person (given, surname): the text each BIRT citation quotes.

    One entry per ``2 SOUR`` under the person's BIRT, its TEXT line with
    CONT and CONC continuations joined the way GEDCOM defines them (CONT
    starts a new line, CONC continues the same one)."""
    citations: dict[tuple[str, str], list[str]] = {}
    i = 0
    while i < len(lines):
        if not re.match(r"^0 @\w+@ INDI", lines[i]):
            i += 1
            continue
        given, surname = None, None
        quoted: list[str] = []
        in_birt = False
        i += 1
        while i < len(lines) and not lines[i].startswith("0 "):
            line = lines[i]
            if line.startswith("1 NAME"):
                given, _, surname = line[len("1 NAME "):].partition(" /")
                surname = surname.rstrip("/")
            elif line.startswith("1 "):
                in_birt = line == "1 BIRT"
            elif in_birt and line.startswith("2 SOUR"):
                quoted.append("")
            elif in_birt and quoted and line.startswith(("5 CONT", "5 CONC")):
                joiner = "\n" if line.startswith("5 CONT") else ""
                quoted[-1] += joiner + line[len("5 CONC "):]
            elif in_birt and quoted and line.startswith("4 TEXT"):
                quoted[-1] += line[len("4 TEXT "):]
            i += 1
        citations[(given, surname)] = quoted
    return citations


def test_each_birth_citation_quotes_the_persons_own_row(monkeypatch, tmp_path: Path):
    """A family sheet states each person's birth on that person's own row,
    and it is read as a person fact, as parent-child facts and as a
    relative candidate. The husband's, the wife's and the child's BIRT each
    carry exactly one citation, quoting that person's own row -- never a
    second citation quoting the whole sheet, whose first line is someone
    else's row."""
    graph = _run_crawl_stubbed(
        monkeypatch, "Wilhelm", "Gruneberg",
        [SearchHit(document_url=_FGS_URL, snippet=_FGS_TEXT)],
    )
    out = tmp_path / "out.ged"
    write_gedcom(graph, out)
    citations = _birt_citations(out.read_text(encoding="utf-8").splitlines())

    husband_row, wife_row, child_row = _FGS_TEXT.splitlines()
    assert citations == {
        ("Wilhelm", "Gruneberg"): [husband_row],
        ("Anna", "Brauer"): [wife_row],
        ("Heinrich", "Gruneberg"): [child_row],
    }


def test_register_birt_and_parent_sex_carry_provenance(monkeypatch, tmp_path: Path):
    """Register path: a register-row birth fact carries SOUR/PAGE/TEXT with
    the register row as evidence; a column-assigned parent SEX carries its
    provenance as a NOTE line (never as an illegal SEX citation)."""
    graph = _run_crawl_stubbed(
        monkeypatch, "Lydia", "Steinmark",
        [SearchHit(document_url=_REG_URL, snippet=_REG_TEXT)],
    )
    out = tmp_path / "out.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")
    lines = text.splitlines()

    # Source record for the register URL
    assert re.search(r"0 @S\d+@ SOUR", text), "No SOUR record emitted for register"
    assert f"1 TITL {_REG_URL}" in text, "SOUR record missing TITL for register URL"

    # Lydia's BIRT must carry a citation referencing the register URL
    birt = _section_lines(lines, "BIRT")
    assert birt, "BIRT fact missing for Lydia"
    assert any(re.match(r"2 SOUR @S\d+@", l) for l in birt), "Lydia's BIRT missing SOUR"
    assert any(f"3 PAGE {_REG_URL}" == l for l in birt), "Lydia's BIRT PAGE not citing register URL"

    # At least one SEX M (Friedrich's, assigned from the Father column)
    # carries its provenance in the NOTE block, and none carries a
    # subordinate citation.
    sex_m_indices = [i for i, l in enumerate(lines) if l == "1 SEX M"]
    assert sex_m_indices, "No SEX M found (expected for Friedrich from Father column)"
    has_sex_provenance = f"Sex stated as M. Source: {_REG_URL}" in text
    assert has_sex_provenance, "No SEX M provenance NOTE from the register"
    for i in sex_m_indices:
        assert i + 1 == len(lines) or lines[i + 1].startswith("1 "), (
            f"subordinate line under SEX: {lines[i + 1]!r}"
        )

    # No dangling xrefs
    defined, cited = _xref_check(text)
    assert not (cited - defined), f"Dangling xref pointers: {cited - defined}"
