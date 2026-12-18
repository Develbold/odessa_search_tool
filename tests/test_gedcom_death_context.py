"""War-death context in GEDCOM: CAUS / NOTE / approximate DATE (M045/S02).

S01 carries ``Person.death_context`` (war, kind, year) and
``fact_provenance["death_context"]`` (document URL + verbatim remark)
onto the person, but ``write_gedcom`` dropped the reading entirely: the
DEAT block was gated only on ``death_year``/``death_place`` and emitted
no cause, no note and no provenance.  These tests pin the emission:

* killed without a year -> CAUS + NOTE, no DATE;
* missing, even with a stated year -> CAUS + NOTE, no DATE (a
  disappearance is never a dated death, MEM647);
* killed with year ``1918`` -> ``2 DATE ABT 1918``;
* killed with range ``1914-1918`` -> ``2 DATE BET 1914 AND 1918``;
* a SOUR/PAGE/TEXT citation naming the document URL and the verbatim
  remark;
* a plain dated death stays byte-identical (no CAUS/NOTE/ABT);
* a person with both a real ``death_year`` and a context emits a single
  DATE -- the real dated death;
* python-gedcom round-trips with no dangling SOUR pointers.
"""

from __future__ import annotations

import re
from pathlib import Path

from gedcom.parser import Parser

from odessa_tool.gedcom_export import _format_death_context_date, write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import DeathContext, FactSource
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

URL = "https://example.invalid/odessa-sheet.txt"


def _graph_with_context(
    context: DeathContext,
    evidence_text: str = "gefallen im 1. Weltkrieg",
    *,
    death_year: str | None = None,
    death_place: str | None = None,
) -> PersonGraph:
    graph = PersonGraph()
    person = graph.get_or_create_person("Test", "Person", VARIANTS, 0)
    attrs: dict = {
        "death_context": context,
        "fact_sources": {
            "death_context": FactSource(document_url=URL, evidence_text=evidence_text),
        },
    }
    if death_year is not None:
        attrs["death_year"] = death_year
    if death_place is not None:
        attrs["death_place"] = death_place
    graph.merge_person_attrs(person.id, **attrs)
    return graph


def _deat_block(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line == "1 DEAT")
    end = next(
        (
            i
            for i in range(start + 1, len(lines))
            if lines[i].startswith("1 ") or lines[i].startswith("0 ")
        ),
        len(lines),
    )
    return lines[start:end]


def _write(graph: PersonGraph, tmp_path: Path) -> Path:
    out = tmp_path / "out.ged"
    write_gedcom(graph, out)
    return out


# ---------------------------------------------------------------------------
# Date helper
# ---------------------------------------------------------------------------

def test_single_year_becomes_approximate() -> None:
    assert _format_death_context_date("1918") == "ABT 1918"


def test_range_becomes_between() -> None:
    assert _format_death_context_date("1914-1918") == "BET 1914 AND 1918"


def test_unparseable_year_text_is_preserved_as_a_date_phrase() -> None:
    """Neither a bare year nor a range: keep the text visible rather than
    inventing an approximate/range qualifier it did not have."""
    assert _format_death_context_date("circa 1918") == "(circa 1918)"


# ---------------------------------------------------------------------------
# CAUS + NOTE, no DATE
# ---------------------------------------------------------------------------

def test_killed_without_year_emits_cause_and_note_but_no_date(tmp_path: Path) -> None:
    graph = _graph_with_context(
        DeathContext(war="World War I", kind="killed", year=None),
        evidence_text="gefallen im 1. Weltkrieg",
    )
    block = _deat_block(_write(graph, tmp_path))

    assert "2 CAUS World War I" in block
    assert "2 NOTE gefallen im 1. Weltkrieg" in block
    assert not any(line.startswith("2 DATE") for line in block)


def test_missing_with_a_stated_year_emits_no_date(tmp_path: Path) -> None:
    """A disappearance is never a dated death (MEM647), even when the
    remark states a year or range."""
    graph = _graph_with_context(
        DeathContext(war="World War I", kind="missing", year="1914-1918"),
        evidence_text="vermisst 1914-1918",
    )
    block = _deat_block(_write(graph, tmp_path))

    assert "2 CAUS World War I" in block
    assert "2 NOTE vermisst 1914-1918" in block
    assert not any(line.startswith("2 DATE") for line in block)


# ---------------------------------------------------------------------------
# Approximate / range DATE
# ---------------------------------------------------------------------------

def test_killed_with_single_year_emits_approximate_date(tmp_path: Path) -> None:
    graph = _graph_with_context(
        DeathContext(war="World War I", kind="killed", year="1918"),
    )
    block = _deat_block(_write(graph, tmp_path))

    assert "2 DATE ABT 1918" in block
    assert not any(line.startswith("2 DATE BET") for line in block)


def test_killed_with_range_emits_between_date(tmp_path: Path) -> None:
    graph = _graph_with_context(
        DeathContext(war="World War I", kind="killed", year="1914-1918"),
    )
    block = _deat_block(_write(graph, tmp_path))

    assert "2 DATE BET 1914 AND 1918" in block
    assert "2 DATE ABT" not in block


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------

def test_death_context_citation_names_document_and_verbatim_remark(tmp_path: Path) -> None:
    remark = "gefunden: gefallen im 1. Weltkrieg"
    graph = _graph_with_context(
        DeathContext(war="World War I", kind="killed", year="1918"),
        evidence_text=remark,
    )
    out = _write(graph, tmp_path)
    block = _deat_block(out)

    assert "2 SOUR @S1@" in block
    assert f"3 PAGE {URL}" in block
    assert "3 DATA" in block
    assert f"4 TEXT {remark}" in block


def test_at_signs_in_the_remark_stay_escaped(tmp_path: Path) -> None:
    graph = _graph_with_context(
        DeathContext(war="World War I", kind="killed"),
        evidence_text="remark with @mention@",
    )
    text = _write(graph, tmp_path).read_text(encoding="utf-8")

    assert "remark with @@mention@@" in text


# ---------------------------------------------------------------------------
# Plain deaths stay untouched
# ---------------------------------------------------------------------------

def test_context_without_provenance_still_states_the_cause(tmp_path: Path) -> None:
    """An honest gap: no provenance record means no fabricated NOTE or
    citation, but the parsed war is still exported."""
    graph = PersonGraph()
    person = graph.get_or_create_person("Test", "Person", VARIANTS, 0)
    graph.merge_person_attrs(
        person.id, death_context=DeathContext(war="World War II", kind="died")
    )
    out = _write(graph, tmp_path)
    block = _deat_block(out)

    assert "2 CAUS World War II" in block
    assert not any(line.startswith("2 NOTE") for line in block)
    assert not any(line.startswith("2 SOUR") for line in block)


def test_plain_dated_death_is_byte_identical_without_context(tmp_path: Path) -> None:
    graph = PersonGraph()
    person = graph.get_or_create_person("Maria", "Mueller", VARIANTS, 0)
    graph.merge_person_attrs(person.id, death_year="1982", death_place="Odessa")
    out = _write(graph, tmp_path)
    block = _deat_block(out)

    assert block == ["1 DEAT", "2 DATE 1982", "2 PLAC Odessa"]
    text = out.read_text(encoding="utf-8")
    assert "2 CAUS" not in text
    assert "2 NOTE " not in text
    assert "2 DATE ABT" not in text
    assert "2 DATE BET" not in text


def test_real_death_year_outranks_the_context_date(tmp_path: Path) -> None:
    """A person with both a real dated death and a war-period reading
    carries exactly one DATE line -- the real one."""
    graph = _graph_with_context(
        DeathContext(war="World War I", kind="killed", year="1918"),
        death_year="1917",
    )
    block = _deat_block(_write(graph, tmp_path))

    assert block.count("2 DATE 1917") == 1
    assert sum(line.startswith("2 DATE") for line in block) == 1
    assert "2 DATE ABT 1918" not in block
    assert "2 CAUS World War I" in block


def test_dated_war_death_emits_cause_and_note_but_no_place(tmp_path: Path) -> None:
    """A war name after a dated death ("d. 1917 in WWI") is a cause, never
    a PLAC: the DEAT block carries DATE + CAUS + NOTE and no fabricated
    place line."""
    graph = _graph_with_context(
        DeathContext(war="World War I", kind="died", year="1917"),
        evidence_text="d. 1917 in WWI",
        death_year="1917",
    )
    block = _deat_block(_write(graph, tmp_path))

    assert "2 DATE 1917" in block
    assert "2 CAUS World War I" in block
    assert "2 NOTE d. 1917 in WWI" in block
    assert not any(line.startswith("2 PLAC") for line in block)


# ---------------------------------------------------------------------------
# Structural integrity
# ---------------------------------------------------------------------------

def test_context_citations_round_trip_with_no_dangling_pointers(tmp_path: Path) -> None:
    graph = _graph_with_context(
        DeathContext(war="World War I", kind="killed", year="1914-1918"),
    )
    out = _write(graph, tmp_path)
    text = out.read_text(encoding="utf-8")

    cited = set(re.findall(r"2 SOUR (@S\d+@)", text))
    defined = set(re.findall(r"0 (@S\d+@) SOUR", text))
    assert cited == defined, f"cited={cited} defined={defined}"

    parser = Parser()
    parser.parse_file(str(out), strict=False)
    indis = [e for e in parser.get_root_child_elements() if e.get_tag() == "INDI"]
    assert len(indis) == 1
