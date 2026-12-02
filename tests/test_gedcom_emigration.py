"""Children-row emigration remarks export as GEDCOM EMIG events (M062/S03).

A children row can state where a person went instead of (or beside) where
they were born: ``<Given>   to Canada``.  S01 models that as the
statement-backed ``emigration_destination`` field; this module pins its
GEDCOM rendering:

* one ``EMIG`` event per distinct destination, with the destination as
  ``TYPE`` (5.5.1 has no dedicated destination tag), the place the row
  itself recorded as ``PLAC`` when it states one, the verbatim row as
  ``NOTE``, and one ``SOUR`` per stating document -- the multi-SOUR path
  M065/S03 already uses for the vital facts;
* two documents stating the same destination collapse into one event with
  both citations, while conflicting destinations stay two events;
* a person with no emigration statement exports byte-identically to the
  pre-M062 writer (the golden below was captured before the change);
* the written file passes the structural validator, both through the
  module and through the tracked ``scripts/validate_gedcom.py`` CLI run
  end to end (zero errors, zero dangling references);
* the migration wording never survives in a birth place or a fact value:
  the pre-M062 positional read turned a remark-only cell into
  ``birth_place = "to Canada"``, and that regression is now pinned through
  the real crawl-and-export path.

All names/places/URLs here are synthetic or from the committed fixture pool
(INV-05); no real family data.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
from pathlib import Path

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.gedcom_validate import validate_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import STATEMENT_FIELDS, FactSource, SearchHit
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

URL_A = "https://example.invalid/emigration_a.txt"
URL_B = "https://example.invalid/emigration_b.txt"

# A row that states a genuine place AND a migration remark: extraction keeps
# both claims and both cite this same verbatim row.
ROW_A = "children:   Elfriede Tannenfeld   1 Apr 1886 Wittenberg      to Canada"
# A second document restating the same destination with the same place.
ROW_B = "children:   Elfriede Tannenfeld   1 Apr 1886 Wittenberg      nach Canada"
# The common remark-only cell: it states no place at all.
ROW_NO_PLACE = "children:   Wilhelm Tannenfeld                       to Canada"
# A conflicting destination from a second document.
ROW_CONFLICT = "children:   Elfriede Tannenfeld                       nach Caucasus"

GIVEN = "Elfriede"
SURNAME = "Tannenfeld"


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------

def _graph_with_emigration() -> tuple[PersonGraph, str]:
    """One person whose single document states place, date and destination."""
    graph = PersonGraph()
    person = graph.get_or_create_person(GIVEN, SURNAME, VARIANTS, 0)
    graph.merge_person_attrs(
        person.id,
        fact_sources={
            "birth_year": FactSource(URL_A, ROW_A),
            "birth_place": FactSource(URL_A, ROW_A),
            "emigration_destination": FactSource(URL_A, ROW_A),
        },
        birth_year="1 Apr 1886",
        birth_place="Wittenberg",
        emigration_destination="Canada",
    )
    return graph, person.id


def _add_emigration(
    graph: PersonGraph,
    person_id: str,
    destination: str,
    url: str,
    row: str,
) -> None:
    graph.merge_person_attrs(
        person_id,
        fact_sources={"emigration_destination": FactSource(url, row)},
        emigration_destination=destination,
    )


def _lines_outside_emig(text: str) -> list[str]:
    """Every GEDCOM line that is not inside a ``1 EMIG`` event.

    An EMIG event legitimately carries the destination in its ``TYPE`` and
    the verbatim migration wording in its ``NOTE``.
    """
    outside: list[str] = []
    in_emig = False
    for line in text.splitlines():
        if line.startswith("1 EMIG"):
            in_emig = True
            continue
        if in_emig and line[:1].isdigit() and int(line.split(" ", 1)[0]) <= 1:
            in_emig = False
        if not in_emig:
            outside.append(line)
    return outside


#: Tags of the citation/provenance subtree.  A citation quotes the verbatim
#: source row, so an ordinary fact's ``4 TEXT`` may legitimately contain the
#: migration remark -- provenance must stay honest.  The negative check is
#: about *fact values* (PLAC, DATE, CAUS, SEX, NOTE), so those lines are
#: excluded from it.
_CITATION_TAGS = {"SOUR", "PAGE", "DATA", "TEXT", "CONT", "CONC"}


def _fact_value_lines_outside_emig(text: str) -> list[str]:
    """Fact-value lines that are neither citations nor inside an EMIG."""
    kept: list[str] = []
    for line in _lines_outside_emig(text):
        parts = line.split(" ", 2)
        if len(parts) >= 2 and parts[1].upper() in _CITATION_TAGS:
            continue
        kept.append(line)
    return kept


def _emig_blocks(text: str) -> list[str]:
    """Every ``1 EMIG`` block, each up to the next ``1``-level record."""
    blocks: list[str] = []
    for part in text.split("\n1 EMIG\n")[1:]:
        block = "1 EMIG\n" + part
        match = re.search(r"\n1 \S", block)
        if match is not None:
            block = block[: match.start() + 1]
        blocks.append(block)
    return blocks


def _indi_block(text: str, xref: str) -> str:
    """One ``0 @I<n>@ INDI`` record, up to the next level-0 record."""
    start = text.index(f"0 {xref} INDI")
    rest = text[start:]
    match = re.search(r"\n0 ", rest)
    return rest if match is None else rest[: match.start() + 1]


# ----------------------------------------------------------------------
# the EMIG block shape
# ----------------------------------------------------------------------

def test_emig_block_carries_type_place_note_and_source(tmp_path: Path):
    graph, _ = _graph_with_emigration()
    out = tmp_path / "emig.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    blocks = _emig_blocks(text)
    assert len(blocks) == 1
    block = blocks[0]
    assert block.startswith("1 EMIG\n")
    assert "\n2 TYPE Emigration to Canada\n" in block
    # The row stated Wittenberg, so the event records the departure place.
    assert "\n2 PLAC Wittenberg\n" in block
    # The verbatim row, not a paraphrase.
    assert f"\n2 NOTE {ROW_A}\n" in block
    assert block.count("2 SOUR @S") == 1
    assert f"3 PAGE {URL_A}" in block
    assert f"4 TEXT {ROW_A}" in block
    # Block order matches the GEDCOM event layout the slice demo names.
    assert (
        block.index("2 TYPE")
        < block.index("2 PLAC")
        < block.index("2 NOTE")
        < block.index("2 SOUR")
    )


def test_dated_emigration_emits_a_date(tmp_path: Path):
    graph = PersonGraph()
    person = graph.get_or_create_person("Elfriede", SURNAME, VARIANTS, 0)
    # A dated fragment states both the destination and the year, and both
    # cite the same verbatim row -- the join key _emigration_year_for uses.
    graph.merge_person_attrs(
        person.id,
        fact_sources={
            "emigration_destination": FactSource(URL_A, ROW_A),
            "emigration_year": FactSource(URL_A, ROW_A),
        },
        emigration_destination="Canada",
        emigration_year="1910",
    )

    out = tmp_path / "dated_emig.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    block = _emig_blocks(text)[0]
    assert "\n2 TYPE Emigration to Canada\n" in block
    assert "\n2 DATE 1910\n" in block
    assert block.index("2 TYPE") < block.index("2 DATE")


def test_row_without_a_place_emits_no_plac(tmp_path: Path):
    graph = PersonGraph()
    person = graph.get_or_create_person("Wilhelm", SURNAME, VARIANTS, 0)
    _add_emigration(graph, person.id, "Canada", URL_A, ROW_NO_PLACE)

    out = tmp_path / "no_place.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    block = _emig_blocks(text)[0]
    assert "2 TYPE Emigration to Canada" in block
    assert "2 PLAC" not in block
    assert f"2 NOTE {ROW_NO_PLACE}" in block


def test_place_from_another_document_is_not_borrowed(tmp_path: Path):
    """PLAC joins on the stating row, not on the person's winning birthplace."""
    graph = PersonGraph()
    person = graph.get_or_create_person(GIVEN, SURNAME, VARIANTS, 0)
    # A birthplace from document A -- but the emigration claim is document
    # B's remark-only row, which states no place at all.
    graph.merge_person_attrs(
        person.id,
        fact_sources={
            "birth_place": FactSource(URL_A, ROW_A),
            "emigration_destination": FactSource(URL_B, ROW_NO_PLACE),
        },
        birth_place="Wittenberg",
        emigration_destination="Canada",
    )

    out = tmp_path / "borrowed_place.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    [block] = _emig_blocks(text)
    assert "2 TYPE Emigration to Canada" in block
    # URL_A's birthplace belongs to another row/document; it must not be
    # smuggled into the EMIG event.
    assert "2 PLAC" not in block
    # The person's own BIRT still carries it.
    assert "1 BIRT" in text and "2 PLAC Wittenberg" in text


def test_destination_escape_is_applied(tmp_path: Path):
    graph = PersonGraph()
    person = graph.get_or_create_person(GIVEN, SURNAME, VARIANTS, 0)
    _add_emigration(graph, person.id, "Can@ada", URL_A, ROW_NO_PLACE)

    out = tmp_path / "escape.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    assert "2 TYPE Emigration to Can@@ada" in text


# ----------------------------------------------------------------------
# multi-source citations (reuse of the M065/S03 path)
# ----------------------------------------------------------------------

def test_two_documents_stating_one_destination_emit_one_event_two_sources(
    tmp_path: Path,
):
    graph, person_id = _graph_with_emigration()  # URL_A / Canada
    _add_emigration(graph, person_id, "Canada", URL_B, ROW_B)

    out = tmp_path / "multi.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    blocks = _emig_blocks(text)
    assert len(blocks) == 1, "the same destination is one claim, not two events"
    block = blocks[0]
    assert block.count("2 SOUR @S") == 2
    assert f"3 PAGE {URL_A}" in block
    assert f"3 PAGE {URL_B}" in block
    # Each document's own verbatim row stays visible.
    assert f"2 NOTE {ROW_A}" in block
    assert f"2 NOTE {ROW_B}" in block


def test_conflicting_destinations_stay_two_events(tmp_path: Path):
    graph, person_id = _graph_with_emigration()  # Canada from URL_A
    _add_emigration(graph, person_id, "Caucasus", URL_B, ROW_CONFLICT)

    out = tmp_path / "conflict.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    blocks = _emig_blocks(text)
    assert len(blocks) == 2
    by_type = {re.search(r"2 TYPE (.+)", block).group(1): block for block in blocks}
    assert set(by_type) == {"Emigration to Canada", "Emigration to Caucasus"}
    assert URL_A not in by_type["Emigration to Caucasus"]
    assert URL_B not in by_type["Emigration to Canada"]
    assert f"2 NOTE {ROW_CONFLICT}" in by_type["Emigration to Caucasus"]


def test_source_less_emigration_statement_cites_nothing(tmp_path: Path):
    graph = PersonGraph()
    person = graph.get_or_create_person(GIVEN, SURNAME, VARIANTS, 0)
    statement = person._append_statement("emigration_destination", "Canada")
    person._set_winner("emigration_destination", statement.statement_id)

    out = tmp_path / "no_source.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    block = _emig_blocks(text)[0]
    assert "2 TYPE Emigration to Canada" in block
    assert "2 SOUR" not in block
    assert "2 NOTE" not in block
    assert re.search(r"0 @S\d+@ SOUR", text) is None


# ----------------------------------------------------------------------
# unchanged persons keep their exact bytes
# ----------------------------------------------------------------------

#: Captured from the writer BEFORE the EMIG change, for a graph carrying no
#: emigration statement.  Equality here is the byte-identity promise: the
#: new emission is gated on `emigration_destination` statements, so this
#: text must never move.
_UNCHANGED_GOLDEN = """\
0 HEAD
1 SOUR odessa_tool
2 NAME odessa_tool
1 SUBM @SUBM@
1 GEDC
2 VERS 5.5.1
2 FORM LINEAGE-LINKED
1 CHAR UTF-8
0 @SUBM@ SUBM
1 NAME odessa_tool
0 @I1@ INDI
1 NAME Karl /Stumpp/
1 _STID cfa421689ea62a4b8ce969ffa6d0ff020b2f8dbc
1 _SID P1
1 BIRT
2 DATE 1896
2 SOUR @S1@
3 PAGE https://example.invalid/sheet.txt
3 DATA
4 TEXT row: b. 1896
0 @I2@ INDI
1 NAME Anna /Weber/
1 _STID b82ea5e63250f1fffec97a495640abc5a0d1f475
1 _SID P2
0 @S1@ SOUR
1 TITL https://example.invalid/sheet.txt
0 TRLR
"""


def _graph_without_emigration() -> PersonGraph:
    graph = PersonGraph()
    karl = graph.get_or_create_person("Karl", "Stumpp", VARIANTS, 0)
    graph.get_or_create_person("Anna", "Weber", VARIANTS, 0)
    graph.merge_person_attrs(
        karl.id,
        fact_sources={
            "birth_year": FactSource("https://example.invalid/sheet.txt", "row: b. 1896"),
        },
        birth_year="1896",
    )
    return graph


def test_person_without_emigration_exports_byte_identically(tmp_path: Path):
    out = tmp_path / "unchanged.ged"
    write_gedcom(_graph_without_emigration(), out)

    assert out.read_text(encoding="utf-8") == _UNCHANGED_GOLDEN
    assert "EMIG" not in out.read_text(encoding="utf-8")


def test_unchanged_person_stays_identical_beside_an_emigrating_person(
    tmp_path: Path,
):
    """The realistic run shape: one person emigrates, another does not."""
    graph = _graph_without_emigration()
    emigrant = graph.get_or_create_person(GIVEN, SURNAME, VARIANTS, 0)
    _add_emigration(graph, emigrant.id, "Canada", URL_A, ROW_NO_PLACE)

    out = tmp_path / "mixed.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    # Karl (P1) still cites @S1@ and his record is byte-identical to the
    # standalone golden run.
    golden_karl = _indi_block(_UNCHANGED_GOLDEN, "@I1@")
    assert _indi_block(text, "@I1@") == golden_karl


# ----------------------------------------------------------------------
# validator and observability
# ----------------------------------------------------------------------

def test_emig_export_passes_the_structural_validator(tmp_path: Path):
    graph, person_id = _graph_with_emigration()
    _add_emigration(graph, person_id, "Canada", URL_B, ROW_B)

    out = tmp_path / "validated.ged"
    write_gedcom(graph, out)

    report = validate_gedcom(out)
    assert report["ok"] is True, report["errors"]
    assert report["errors"] == []
    assert report["counts"]["sour"] == 2


def test_export_logs_the_emig_event_count_without_names(tmp_path: Path, caplog):
    graph, person_id = _graph_with_emigration()
    _add_emigration(graph, person_id, "Caucasus", URL_B, ROW_CONFLICT)

    with caplog.at_level(logging.INFO, logger="odessa.gedcom_export"):
        write_gedcom(graph, tmp_path / "logged.ged")

    messages = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("GEDCOM emigration events written:")
    ]
    assert messages == ["GEDCOM emigration events written: 2"]
    for message in messages:
        assert GIVEN not in message and SURNAME not in message
        assert "Canada" not in message and "Caucasus" not in message

    # The count reaches the CLI's ``odessa`` handler by hierarchy, not only
    # a test-local handler: a module-scoped ``odessa_tool.*`` logger would
    # be dropped by the unconfigured root in a real run.
    assert (
        logging.getLogger("odessa.gedcom_export").parent
        is logging.getLogger("odessa")
    )


# ----------------------------------------------------------------------
# T02: the validator script, end to end, over exporter fixture output
# ----------------------------------------------------------------------

#: The tracked CLI wrapper -- the acceptance path a consumer runs, so the
#: end-to-end check goes through it rather than importing its module body.
_VALIDATOR_SCRIPT = Path(__file__).parent.parent / "scripts" / "validate_gedcom.py"


def test_exporter_fixture_passes_the_validator_script_end_to_end(
    tmp_path: Path,
):
    graph, person_id = _graph_with_emigration()  # Canada from URL_A
    _add_emigration(graph, person_id, "Canada", URL_B, ROW_B)

    out = tmp_path / "script_validated.ged"
    write_gedcom(graph, out)

    # ``--json`` keeps the assertion on the report shape the module and the
    # CLI share, while the process exit code is the human contract.
    result = subprocess.run(
        [sys.executable, str(_VALIDATOR_SCRIPT), "--json", str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    [report] = json.loads(result.stdout)
    assert report["ok"] is True, report["errors"]
    assert report["errors"] == []
    # Zero dangling references: every broken pointer the validator can name
    # has a ``dangling_*`` code, so an empty error list is that promise --
    # spelled out here so a future error class cannot slip past the check.
    assert [
        issue for issue in report["errors"]
        if issue["code"].startswith("dangling")
    ] == []
    assert report["counts"]["indi"] == 1
    assert report["counts"]["sour"] == 2


def test_validator_script_reports_ok_and_no_errors_on_stdout(tmp_path: Path):
    graph, _ = _graph_with_emigration()
    out = tmp_path / "human_report.ged"
    write_gedcom(graph, out)

    result = subprocess.run(
        [sys.executable, str(_VALIDATOR_SCRIPT), str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ok" in result.stdout
    assert "error:" not in result.stdout
    assert "dangling" not in result.stdout


# ----------------------------------------------------------------------
# T02: no `to <Destination>` survives in a birth place or a fact value
# ----------------------------------------------------------------------

_SHEET_URL = "https://example.invalid/emigration_children_sheet.txt"

# One family sheet as the crawl really reads it: Rosine states a genuine
# birthplace, while Elfriede and Wilhelm state only where they went.  The
# remark-only children row is the pre-M062 regression shape: read
# positionally it became "birth_place = to Canada", so this fixture would
# fail the negative check below if that reading ever came back.
_ROSINE_ROW = "children:                  Rosine        1 Apr 1886 Wittenberg"
_ELFRIEDE_REMARK_ROW = (
    "children:                  Elfriede                        to Canada"
)
_WILHELM_REMARK_ROW = (
    "children:                  Wilhelm                         nach Caucasus"
)
_SHEET_TEXT = (
    "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
    f"{_ROSINE_ROW}\n"
    f"{_ELFRIEDE_REMARK_ROW}\n"
    f"{_WILHELM_REMARK_ROW}\n"
)

#: The two marker phrases the migration remarks used, one per language form.
_MIGRATION_PHRASES = ("to Canada", "nach Caucasus")


def _crawl_sheet(monkeypatch, text: str = _SHEET_TEXT) -> PersonGraph:
    """Run the real orchestrator over the synthetic sheet (stub transport).

    Extraction, identity resolution and statement merging all run for
    real; only the three network seams are replaced, exactly as
    ``tests/test_emigration_facts.py`` does for the crawl-level assertions.
    """

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter,
        max_hits, state=None,
    ):
        if (given, surname) == ("Gottlieb", "Tannenfeld"):
            return [SearchHit(document_url=_SHEET_URL, snippet=text)]
        return []

    def fake_fetch_document(session, url, logger):
        return text if url == _SHEET_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name="Gottlieb",
        surname="Tannenfeld",
        max_tree_search_depth=1,
        max_requests=20,
        contact="test@example.invalid",
    )
    return crawl.run_crawl(
        config, logging.getLogger("test_gedcom_emigration_negative"),
    )


def _named(graph: PersonGraph, given: str, surname: str):
    return [
        person for person in graph.people()
        if person.primary_given == given
        and person.primary_surname == surname
    ]


def test_destination_never_survives_in_a_birth_place_or_fact_value(
    monkeypatch, tmp_path: Path,
):
    """The migration remark must exist only as an EMIG event (M062/S03).

    Before M062 the remark cell was read positionally into ``birth_place``,
    so the GEDCOM carried ``2 PLAC to Canada`` -- a fabricated birthplace.
    This drives the real crawl and then the real writer, and asserts the
    migration wording survives nowhere but the EMIG block.
    """
    graph = _crawl_sheet(monkeypatch)

    # Model level first: the claim is its own field, no birthplace was
    # fabricated from it, and no statement value of ANY fact field keeps
    # the remark's wording.
    for given, destination, phrase in (
        ("Elfriede", "Canada", "to Canada"),
        ("Wilhelm", "Caucasus", "nach Caucasus"),
    ):
        people = _named(graph, given, SURNAME)
        assert people, [p.display_name() for p in graph.people()]
        person = people[0]
        assert person.emigration_destination == destination
        assert person.birth_place is None
        assert person.birth_year is None
        assert person.statements_for("birth_place") == []
        for field in STATEMENT_FIELDS:
            for statement in person.statements_for(field):
                assert phrase not in statement.value_text(), (field, statement)

    out = tmp_path / "no_destination_in_facts.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    # GEDCOM level: outside the EMIG events no FACT VALUE keeps the
    # wording -- not a PLAC, a DATE, a CAUS or an ordinary NOTE.  A
    # citation's ``4 TEXT`` may quote the verbatim row (provenance stays
    # honest), which is why the scan skips the citation subtree.
    fact_values = _fact_value_lines_outside_emig(text)
    assert fact_values, "the scan must have lines to check"
    for line in fact_values:
        for phrase in _MIGRATION_PHRASES:
            assert phrase not in line

    # Every PLAC in the file is a real recorded place, never the remark.
    plac_values = re.findall(r"^2 PLAC (.*)$", text, re.MULTILINE)
    assert plac_values, "the sheet states real birthplaces"
    assert all(value == "Wittenberg" for value in plac_values), plac_values
    assert "2 PLAC to Canada" not in text

    # ...while the EMIG events are where that wording is kept, so the
    # negative scan above is not vacuous.
    assert "2 TYPE Emigration to Canada" in text
    assert f"2 NOTE {_ELFRIEDE_REMARK_ROW}" in text
    assert "2 TYPE Emigration to Caucasus" in text
    assert f"2 NOTE {_WILHELM_REMARK_ROW}" in text

    # The fixture output still passes the structural validator.
    report = validate_gedcom(out)
    assert report["ok"] is True, report["errors"]


def test_row_with_both_birthplace_and_remark_keeps_both_through_the_crawl(
    monkeypatch, tmp_path: Path,
):
    """``1 Apr 1886 Wittenberg   to Canada`` keeps the place and gains the event."""
    row = "children:                  Rosine        1 Apr 1886 Wittenberg      to Canada"
    sheet = (
        "husband:   Tannenfeld     Gottlieb     2 Feb 1862 Wittenberg\n"
        "wife:      Dornbrunn      Anna Maria   5 Apr 1870 Wittenberg\n"
        f"{row}\n"
    )

    graph = _crawl_sheet(monkeypatch, sheet)

    people = _named(graph, "Rosine", SURNAME)
    assert people, [p.display_name() for p in graph.people()]
    person = people[0]
    assert person.birth_place == "Wittenberg"
    assert person.emigration_destination == "Canada"
    assert person.statements_for("birth_place")[0].value == "Wittenberg"

    out = tmp_path / "place_and_remark.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")

    [block] = _emig_blocks(text)
    assert "2 TYPE Emigration to Canada" in block
    # PLAC inside the EMIG event is the row's recorded departure place.
    assert "2 PLAC Wittenberg" in block
    # ...and the birth event keeps the same real place, never the remark.
    assert "1 BIRT" in text
    for line in _fact_value_lines_outside_emig(text):
        assert "to Canada" not in line

    report = validate_gedcom(out)
    assert report["ok"] is True, report["errors"]
