"""CLI wiring for the optional kinship GEDCOM (``--gedcom-kinship``).

The flag adds a third GEDCOM next to the full and linked exports; it must
never change those two. These tests pin the default-off shape, the written
kinship scope (the blood+affinal kin plus their family closure, and nobody
from an unrelated or disconnected family), the log line's path and counts,
and the byte-identity of the untouched full/linked files.

The crawl is stubbed at the cli seam exactly like ``tests/test_cli.py``:
``cli.run_crawl`` returns a synthetic graph, so the real export leg runs
against real (in-memory) data with no network or cache. All names are
SYNTHETIC_POOL names (INV-05).
"""

from __future__ import annotations

import logging
from pathlib import Path

from odessa_tool import cli
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

_ROOT_GIVEN = "Karl"
_ROOT_SURNAME = "Mustermann"
_FULL_NAME = "Mustermann_Karl.ged"
_LINKED_NAME = "Mustermann_Karl_linked.ged"
_KINSHIP_NAME = "Mustermann_Karl_kinship.ged"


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


def _kinship_graph() -> tuple[PersonGraph, dict[str, object]]:
    """Root + blood parents, the root's non-kin spouse and her parents, an
    unrelated family, and a family disconnected from the root entirely.

    The closure is the six people [root, father, mother, spouse, spouse's
    father, spouse's mother] across three FAM records: the root's birth
    family, the root's marriage, and the spouse's birth family.
    """
    graph = PersonGraph()
    karl = _p(graph, _ROOT_GIVEN, _ROOT_SURNAME)
    Sterbweiderich = _p(graph, "Sterbweiderich", "Mustermann")
    christine = _p(graph, "Christine", "Mueller")
    anna = _p(graph, "Anna", "Weber")
    wilhelm = _p(graph, "Wilhelm", "Weber")
    elisabeth = _p(graph, "Elisabeth", "Kessler")
    gustav = _p(graph, "Gustav", "Fischer")
    rosine = _p(graph, "Rosine", "Fischer")
    konrad = _p(graph, "Konrad", "Fischer")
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

    # An unrelated family (no kin member) and a family disconnected from
    # the root's component: neither may enter the kinship scope.
    _spouse(graph, gustav, rosine)
    _pc(graph, gustav, konrad)
    _pc(graph, rosine, konrad)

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
        "unrelated": (gustav, rosine, konrad),
        "disconnected": (emil, adele, lydia),
    }


def _stub_crawl(monkeypatch) -> None:
    """A fresh graph per invocation, in a fixed creation order, so two runs
    assign the same person ids and their GEDCOM bytes are comparable."""

    def fake_run_crawl(
        config, logger, state=None, document_texts=None, snippet_texts=None,
        inherited_document_urls=None,
    ):
        return _kinship_graph()[0]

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


def _indi_count(path: Path) -> int:
    return sum(
        1 for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("0 @") and line.endswith(" INDI")
    )


def _fam_count(path: Path) -> int:
    return sum(
        1 for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("0 @") and line.endswith(" FAM")
    )


def test_default_run_writes_the_full_and_linked_gedcoms_but_no_kinship_file(
    tmp_path, monkeypatch,
):
    _stub_crawl(monkeypatch)

    assert _run(tmp_path) == 0

    assert (tmp_path / _FULL_NAME).is_file()
    assert (tmp_path / _LINKED_NAME).is_file()
    assert not (tmp_path / _KINSHIP_NAME).exists(), (
        "--gedcom-kinship is off by default; no third GEDCOM may appear"
    )


def test_gedcom_kinship_writes_a_third_file_with_the_family_closure(
    tmp_path, monkeypatch,
):
    graph, people = _kinship_graph()
    closure = {person.id for person in (
        people["root"], people["father"], people["mother"],
        people["spouse"], people["spouse_father"], people["spouse_mother"],
    )}
    assert len(closure) == 6
    _stub_crawl(monkeypatch)

    assert _run(tmp_path, "--gedcom-kinship") == 0

    kinship_path = tmp_path / _KINSHIP_NAME
    assert kinship_path.is_file()
    assert _indi_count(kinship_path) == len(closure)
    # Three whole families: the root's birth family, the root's marriage,
    # and the spouse's birth family.
    assert _fam_count(kinship_path) == 3

    text = kinship_path.read_text(encoding="utf-8")
    for person in (
        people["root"], people["father"], people["mother"],
        people["spouse"], people["spouse_father"], people["spouse_mother"],
    ):
        assert f"{person.primary_given} /{person.primary_surname}/" in text

    # The unrelated and disconnected families never enter the kinship scope.
    for person in (*people["unrelated"], *people["disconnected"]):
        assert f"1 NAME {person.primary_given} /{person.primary_surname}/" not in text


def test_gedcom_kinship_flag_does_not_change_the_full_or_linked_files(
    tmp_path, monkeypatch,
):
    """The flag is additive: a run without it and a run with it must write
    byte-identical full and linked GEDCOMs."""
    default_dir = tmp_path / "default"
    kinship_dir = tmp_path / "kinship"
    _stub_crawl(monkeypatch)

    assert _run(default_dir) == 0
    assert _run(kinship_dir, "--gedcom-kinship") == 0

    for name in (_FULL_NAME, _LINKED_NAME):
        assert (default_dir / name).read_bytes() == (kinship_dir / name).read_bytes(), (
            f"{name} changed when --gedcom-kinship was set"
        )


def test_gedcom_kinship_is_inert_without_the_gedcom_format(tmp_path, monkeypatch):
    """The flag lives inside the gedcom export gate: a CSV-only run must not
    create a GEDCOM of any kind, kinship included."""
    _stub_crawl(monkeypatch)

    exit_code = cli.main([
        "--given", _ROOT_GIVEN, "--surname", _ROOT_SURNAME,
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
        "--gedcom-kinship",
    ])
    _close_log_handlers()

    assert exit_code == 0
    assert not (tmp_path / _FULL_NAME).exists()
    assert not (tmp_path / _KINSHIP_NAME).exists()


def test_gedcom_kinship_logs_the_path_and_record_counts(tmp_path, monkeypatch, capsys):
    _stub_crawl(monkeypatch)

    assert _run(tmp_path, "--gedcom-kinship") == 0

    out = capsys.readouterr().out
    assert "kinship family closure" in out
    assert _KINSHIP_NAME in out
    assert "6 individuals, 3 families" in out
