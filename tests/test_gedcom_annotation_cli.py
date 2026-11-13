"""CLI wiring for the kinship/connection GEDCOM annotations (M052/S02 T03).

``write_gedcom`` annotates every INDI only when it is handed a ``root_id``
(S02 T02). These tests pin that the CLI passes the resolved crawl subject to
all three GEDCOMs it writes -- the full ``.ged``, the subject-component
``_linked.ged`` and the optional ``_kinship.ged`` -- so no export is left
half-tagged, and that a direct ``write_gedcom`` call without ``root_id`` is
still the unannotated legacy shape.

The crawl is stubbed at the cli seam exactly like ``tests/test_gedcom_kinship_cli.py``:
``cli.run_crawl`` returns a synthetic graph, so the real export leg runs
against real in-memory data with no network or cache. All names are
SYNTHETIC_POOL names (INV-05).
"""

from __future__ import annotations

import logging
from pathlib import Path

from odessa_tool import cli
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

_ROOT_GIVEN = "Karl"
_ROOT_SURNAME = "Mustermann"
_FULL_NAME = "Mustermann_Karl.ged"
_LINKED_NAME = "Mustermann_Karl_linked.ged"
_KINSHIP_NAME = "Mustermann_Karl_kinship.ged"

REQUIRED_TAGS = ("_KINSHIP", "_AFFINAL", "_CONNECTION")


def _rel(rel_type: str, person_a, person_b, confidence: float = 0.9) -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=person_a.id,
        person_b=person_b.id,
        confidence=confidence,
        evidence=Evidence(
            document_url="https://example.invalid/sheet.txt",
            search_name="test",
            category="",
            snippet_text="synthetic fixture edge",
            pattern_name="test",
        ),
    )


def _p(graph: PersonGraph, given: str, surname: str):
    return graph.get_or_create_person(given, surname, VARIANTS, 0)


def _pc(graph: PersonGraph, parent, child) -> None:
    graph.add_relationship(_rel("parent-child", parent, child))


def _spouse(graph: PersonGraph, a, b) -> None:
    graph.add_relationship(_rel("spouse", a, b))


def _annotation_cli_graph() -> tuple[PersonGraph, dict[str, object]]:
    """Root + blood parents, the root's affinal spouse and her parents, and
    a family with no edge to the root at all.

    All three exports are non-empty and different:

    * full -- all 9 people, so the disconnected family is present and
      tagged ``_KINSHIP disconnected``;
    * linked -- the root's 6-person component (the disconnected family drops
      out);
    * kinship -- the blood/affinal seed (root, parents, spouse) plus the
      family closure that keeps their FAM records whole, which is the same 6
      people here and includes the spouse's parents -- closure-only members
      tagged ``_KINSHIP unrelated`` with a ``_CONNECTION`` category.
    """
    graph = PersonGraph()
    karl = _p(graph, _ROOT_GIVEN, _ROOT_SURNAME)
    Sterbweiderich = _p(graph, "Sterbweiderich", "Mustermann")
    christine = _p(graph, "Christine", "Mueller")
    anna = _p(graph, "Anna", "Weber")
    wilhelm = _p(graph, "Wilhelm", "Weber")
    elisabeth = _p(graph, "Elisabeth", "Kessler")
    emil = _p(graph, "Emil", "Vogt")
    adele = _p(graph, "Adele", "Vogt")
    lydia = _p(graph, "Lydia", "Vogt")

    _spouse(graph, Sterbweiderich, christine)
    _pc(graph, Sterbweiderich, karl)
    _pc(graph, christine, karl)

    _spouse(graph, karl, anna)

    _spouse(graph, wilhelm, elisabeth)
    _pc(graph, wilhelm, anna)
    _pc(graph, elisabeth, anna)

    # A whole family with no relationship edge to the root's component.
    _spouse(graph, emil, adele)
    _pc(graph, emil, lydia)
    _pc(graph, adele, lydia)

    return graph, {
        "root": karl,
        "father": Sterbweiderich,
        "mother": christine,
        "spouse": anna,
        "spouse_father": wilhelm,
        "spouse_mother": elisabeth,
        "disconnected": (emil, adele, lydia),
    }


def _stub_crawl(monkeypatch) -> None:
    def fake_run_crawl(
        config, logger, state=None, document_texts=None, snippet_texts=None,
        inherited_document_urls=None,
    ):
        return _annotation_cli_graph()[0]

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)


def _close_log_handlers() -> None:
    """``setup_logging`` replaces the shared logger's handlers each call but
    does not close the old ones; close them here so a test that runs main()
    twice does not leak file handles (the MEM103 gotcha)."""
    odessa_logger = logging.getLogger("odessa")
    for handler in list(odessa_logger.handlers):
        odessa_logger.removeHandler(handler)
        handler.close()


def _run(tmp_path: Path, *extra: str) -> int:
    exit_code = cli.main([
        "--given", _ROOT_GIVEN, "--surname", _ROOT_SURNAME,
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "gedcom", "--yes", *extra,
    ])
    _close_log_handlers()
    return exit_code


def _records(text: str) -> list[list[str]]:
    """Every INDI record as its list of body lines."""
    records: list[list[str]] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("0 "):
            if current is not None:
                records.append(current)
            current = [] if line.endswith(" INDI") else None
        elif current is not None:
            current.append(line)
    if current is not None:
        records.append(current)
    return records


def _tags(record: list[str]) -> dict[str, str]:
    """The level-1 ``_TAG value`` map of one INDI record."""
    tags: dict[str, str] = {}
    for line in record:
        parts = line.split(" ", 2)
        if len(parts) == 3 and parts[0] == "1" and parts[1].startswith("_"):
            tags[parts[1]] = parts[2]
    return tags


def _record_for_name(text: str, given: str, surname: str) -> list[str]:
    """The one INDI record whose NAME line is ``given /surname/``."""
    wanted = f"1 NAME {given} /{surname}/"
    matches = [record for record in _records(text) if wanted in record]
    assert len(matches) == 1, f"expected one INDI record for {given} {surname}"
    return matches[0]


def _indi_count(path: Path) -> int:
    return sum(
        1 for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("0 @") and line.endswith(" INDI")
    )


# ---------------------------------------------------------------------------
# Every INDI, in every file, carries all three annotations
# ---------------------------------------------------------------------------

def test_all_three_gedcoms_annotate_every_indi(tmp_path, monkeypatch):
    _stub_crawl(monkeypatch)

    assert _run(tmp_path, "--gedcom-kinship") == 0

    for name in (_FULL_NAME, _LINKED_NAME, _KINSHIP_NAME):
        text = (tmp_path / name).read_text(encoding="utf-8")
        records = _records(text)
        assert records, f"{name} wrote no INDI records"
        for record in records:
            tags = _tags(record)
            for tag in REQUIRED_TAGS:
                assert tag in tags, f"{name}: INDI missing {tag}: {record[:3]}"


def test_full_export_tags_the_disconnected_family(tmp_path, monkeypatch):
    _stub_crawl(monkeypatch)

    assert _run(tmp_path, "--gedcom-kinship") == 0

    full_text = (tmp_path / _FULL_NAME).read_text(encoding="utf-8")
    assert _indi_count(tmp_path / _FULL_NAME) == 9
    for given, surname in (("Emil", "Vogt"), ("Adele", "Vogt"), ("Lydia", "Vogt")):
        tags = _tags(_record_for_name(full_text, given, surname))
        assert tags["_KINSHIP"] == "disconnected"
        assert tags["_AFFINAL"] == "N"
        assert tags["_CONNECTION"] == "disconnected"

    # The root's own component is not disconnected; the origin is blood at
    # degree 0 and its spouse is affinal.
    root_tags = _tags(_record_for_name(full_text, _ROOT_GIVEN, _ROOT_SURNAME))
    assert root_tags["_KINSHIP"] == "blood"
    assert root_tags["_CONNECTION"] == "blood"
    spouse_tags = _tags(_record_for_name(full_text, "Anna", "Weber"))
    assert spouse_tags["_KINSHIP"] == "affinal"
    assert spouse_tags["_AFFINAL"] == "Y"


def test_linked_export_drops_the_disconnected_family_but_stays_tagged(tmp_path, monkeypatch):
    _stub_crawl(monkeypatch)

    assert _run(tmp_path, "--gedcom-kinship") == 0

    linked_text = (tmp_path / _LINKED_NAME).read_text(encoding="utf-8")
    assert _indi_count(tmp_path / _LINKED_NAME) == 6
    assert "Lydia /Vogt/" not in linked_text
    for record in _records(linked_text):
        assert _tags(record)["_KINSHIP"] != "disconnected"


def test_kinship_export_tags_closure_members_as_unrelated(tmp_path, monkeypatch):
    """The spouse's parents are neither blood nor affinal: they enter the
    kinship file only through the family closure, and must still say how
    they are connected rather than being left unannotated."""
    _stub_crawl(monkeypatch)

    assert _run(tmp_path, "--gedcom-kinship") == 0

    kinship_text = (tmp_path / _KINSHIP_NAME).read_text(encoding="utf-8")
    assert _indi_count(tmp_path / _KINSHIP_NAME) == 6
    for given, surname in (("Wilhelm", "Weber"), ("Elisabeth", "Kessler")):
        tags = _tags(_record_for_name(kinship_text, given, surname))
        assert tags["_KINSHIP"] == "unrelated"
        assert tags["_AFFINAL"] == "N"
        assert tags["_CONNECTION"] == "spouse-side-family"

    # The kin seed itself keeps its blood/affinal classes in this file too.
    assert _tags(_record_for_name(kinship_text, "Sterbweiderich", "Mustermann"))["_KINSHIP"] == "blood"
    assert _tags(_record_for_name(kinship_text, "Anna", "Weber"))["_KINSHIP"] == "affinal"


# ---------------------------------------------------------------------------
# Direct write_gedcom call without root_id: legacy, unannotated shape
# ---------------------------------------------------------------------------

def test_write_gedcom_without_root_id_emits_no_annotation(tmp_path: Path):
    graph, _people = _annotation_cli_graph()
    out = tmp_path / "plain.ged"

    write_gedcom(graph, out, min_confidence_for_structural_fam=0.5)

    text = out.read_text(encoding="utf-8")
    for tag in (*REQUIRED_TAGS, "_DEGREE", "_REMOVAL", "_KINSHIP_TYPE"):
        assert tag not in text
    assert "Kinship:" not in text
    assert "Connection:" not in text


def test_graph_without_the_subject_gets_the_origin_created_once(tmp_path, monkeypatch):
    """A crawl stub that never returned the subject still exports a
    coherent file: resolving the origin before the first write creates the
    one Person it needs (never a second, duplicate root) and every other
    INDI is honestly ``disconnected``."""

    def fake_run_crawl(
        config, logger, state=None, document_texts=None, snippet_texts=None,
        inherited_document_urls=None,
    ):
        graph = PersonGraph()
        _p(graph, "Emil", "Vogt")
        return graph

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    assert _run(tmp_path, "--gedcom-kinship") == 0

    full_text = (tmp_path / _FULL_NAME).read_text(encoding="utf-8")
    assert _indi_count(tmp_path / _FULL_NAME) == 2
    root_tags = _tags(_record_for_name(full_text, _ROOT_GIVEN, _ROOT_SURNAME))
    assert root_tags["_KINSHIP"] == "blood"
    assert root_tags["_DEGREE"] == "0"
    other_tags = _tags(_record_for_name(full_text, "Emil", "Vogt"))
    assert other_tags["_KINSHIP"] == "disconnected"

    # The kinship scope degenerates to the origin alone -- never an error.
    assert _indi_count(tmp_path / _KINSHIP_NAME) == 1


def test_full_export_adds_no_extra_person_for_the_root(tmp_path, monkeypatch):
    """Resolving the origin before the first write is idempotent: the stub
    graph already holds the subject, so the full export gets no phantom
    root INDI."""
    _stub_crawl(monkeypatch)

    assert _run(tmp_path, "--gedcom-kinship") == 0

    # 6 connected people + the 3-person disconnected family, and nobody else.
    assert _indi_count(tmp_path / _FULL_NAME) == 9
