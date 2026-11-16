"""CLI wiring for the blood-relatives and blood-spouse-parents GEDCOM flags.

The three flags (``--gedcom-blood-relatives``,
``--gedcom-blood-spouse-parents``, ``--gedcom-blood-spouse-parents-closure``)
are additive and individually opt-in: each writes exactly one extra file next
to the full and linked exports and never changes them. ``--gedcom-kinship``
keeps writing ``_kinship.ged`` (the blood-relatives family closure).

The crawl is stubbed at the CLI seam exactly like ``tests/test_cli.py``:
``cli.run_crawl`` returns a synthetic graph, so the real export leg runs
against real (in-memory) data with no network or cache. All names are
SYNTHETIC_POOL names (INV-05).
"""

from __future__ import annotations

import json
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
_BLOOD_NAME = "Mustermann_Karl_blood_relatives.ged"
_BLOOD_SPOUSE_PARENTS_NAME = "Mustermann_Karl_blood_spouse_parents.ged"
_BLOOD_SPOUSE_PARENTS_CLOSURE_NAME = (
    "Mustermann_Karl_blood_spouse_parents_closure.ged"
)

_DOC_URL = "https://example.invalid/blood_cli_sheet.txt"
_DOC_TEXT = "synthetic blood CLI fixture document"


def _rel(rel_type: str, person_a, person_b, confidence: float = 0.9) -> Relationship:
    return Relationship(
        type=rel_type,
        person_a=person_a.id,
        person_b=person_b.id,
        confidence=confidence,
        evidence=Evidence(
            document_url=_DOC_URL,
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


def _blood_graph() -> tuple[PersonGraph, dict[str, object]]:
    """Root + blood parents, the root's affinal spouse and her parents, the
    spouse's grandfather's family, and an unrelated family.

    * blood relatives        = {root, father, mother, spouse}            (4)
    * blood-spouse-parents   = that + {spouse's father, spouse's mother} (6)
    * kinship closure        = family closure of 4 = 6
    * blood-spouse-parents closure = family closure of 6 = 8
      (adds the spouse's paternal grandparents, whose only link into the
      set is the spouse's father's birth family)
    """
    graph = PersonGraph()
    karl = _p(graph, _ROOT_GIVEN, _ROOT_SURNAME)
    Sterbweiderich = _p(graph, "Sterbweiderich", "Mustermann")
    christine = _p(graph, "Christine", "Mueller")
    anna = _p(graph, "Anna", "Weber")
    wilhelm = _p(graph, "Wilhelm", "Weber")
    elisabeth = _p(graph, "Elisabeth", "Kessler")
    heinrich = _p(graph, "Heinrich", "Weber")
    wilhelmine = _p(graph, "Wilhelmine", "Sterbdamm")
    gustav = _p(graph, "Gustav", "Fischer")
    rosine = _p(graph, "Rosine", "Fischer")
    konrad = _p(graph, "Konrad", "Fischer")

    _spouse(graph, Sterbweiderich, christine)
    _pc(graph, Sterbweiderich, karl)
    _pc(graph, christine, karl)

    _spouse(graph, karl, anna)

    _spouse(graph, wilhelm, elisabeth)
    _pc(graph, wilhelm, anna)
    _pc(graph, elisabeth, anna)

    # The spouse's paternal grandparents: only the blood-spouse-parents
    # closure reaches them (via the spouse's father's birth family).
    _spouse(graph, heinrich, wilhelmine)
    _pc(graph, heinrich, wilhelm)
    _pc(graph, wilhelmine, wilhelm)

    # An unrelated family: never in any scope.
    _spouse(graph, gustav, rosine)
    _pc(graph, gustav, konrad)
    _pc(graph, rosine, konrad)

    return graph, {
        "root": karl,
        "father": Sterbweiderich,
        "mother": christine,
        "spouse": anna,
        "spouse_father": wilhelm,
        "spouse_mother": elisabeth,
        "spouse_grandfather": heinrich,
        "spouse_grandmother": wilhelmine,
        "unrelated": (gustav, rosine, konrad),
    }


def _stub_crawl(monkeypatch) -> None:
    def fake_run_crawl(
        config, logger, state=None, document_texts=None, snippet_texts=None,
        inherited_document_urls=None,
    ):
        if document_texts is not None:
            document_texts[_DOC_URL] = _DOC_TEXT
        if snippet_texts is not None:
            snippet_texts[_DOC_URL] = _DOC_TEXT
        return _blood_graph()[0]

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


def _run(tmp_path: Path, *extra: str, formats: tuple[str, ...] = ("gedcom",)) -> int:
    exit_code = cli.main([
        "--given", _ROOT_GIVEN, "--surname", _ROOT_SURNAME,
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", *formats, "--yes", *extra,
    ])
    _close_log_handlers()
    return exit_code


def _indi_count(path: Path) -> int:
    return sum(
        1 for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("0 @") and line.endswith(" INDI")
    )


def _ids(people) -> set[str]:
    return {person.id for person in people}


def test_default_run_writes_only_the_full_and_linked_gedcoms(tmp_path, monkeypatch):
    _stub_crawl(monkeypatch)

    assert _run(tmp_path) == 0

    written = {path.name for path in tmp_path.glob("*.ged")}
    assert written == {_FULL_NAME, _LINKED_NAME}


def test_each_blood_flag_writes_exactly_its_own_file(tmp_path, monkeypatch):
    cases = (
        ("--gedcom-blood-relatives", _BLOOD_NAME),
        ("--gedcom-blood-spouse-parents", _BLOOD_SPOUSE_PARENTS_NAME),
        (
            "--gedcom-blood-spouse-parents-closure",
            _BLOOD_SPOUSE_PARENTS_CLOSURE_NAME,
        ),
    )
    _stub_crawl(monkeypatch)

    for index, (flag, expected_name) in enumerate(cases):
        run_dir = tmp_path / str(index)
        assert _run(run_dir, flag) == 0
        written = {path.name for path in run_dir.glob("*.ged")}
        assert written == {_FULL_NAME, _LINKED_NAME, expected_name}, (
            f"{flag} must write exactly one additional GEDCOM"
        )


def test_all_gedcom_flags_together_write_the_four_opt_in_files(tmp_path, monkeypatch):
    _stub_crawl(monkeypatch)

    assert _run(
        tmp_path,
        "--gedcom-kinship",
        "--gedcom-blood-relatives",
        "--gedcom-blood-spouse-parents",
        "--gedcom-blood-spouse-parents-closure",
    ) == 0

    written = {path.name for path in tmp_path.glob("*.ged")}
    assert written == {
        _FULL_NAME,
        _LINKED_NAME,
        _KINSHIP_NAME,
        _BLOOD_NAME,
        _BLOOD_SPOUSE_PARENTS_NAME,
        _BLOOD_SPOUSE_PARENTS_CLOSURE_NAME,
    }


def test_gedcom_export_all_writes_every_available_gedcom(tmp_path, monkeypatch):
    """The one-flag form selects every opt-in scope, so a single run writes
    all six GEDCOM files -- the two defaults plus the four opt-in scopes."""
    _stub_crawl(monkeypatch)

    assert _run(tmp_path, "--gedcom-export-all") == 0

    written = {path.name for path in tmp_path.glob("*.ged")}
    assert written == {
        _FULL_NAME,
        _LINKED_NAME,
        _KINSHIP_NAME,
        _BLOOD_NAME,
        _BLOOD_SPOUSE_PARENTS_NAME,
        _BLOOD_SPOUSE_PARENTS_CLOSURE_NAME,
    }, "--gedcom-export-all must write every GEDCOM scope"


def test_gedcom_export_all_is_byte_identical_to_the_four_flags(
    tmp_path, monkeypatch,
):
    """The alias is a spelling convenience over the four flags, not a
    separate export mode: every file must match the explicit run byte for
    byte."""
    explicit_dir = tmp_path / "explicit"
    all_dir = tmp_path / "all"
    _stub_crawl(monkeypatch)

    assert _run(
        explicit_dir,
        "--gedcom-kinship",
        "--gedcom-blood-relatives",
        "--gedcom-blood-spouse-parents",
        "--gedcom-blood-spouse-parents-closure",
    ) == 0
    assert _run(all_dir, "--gedcom-export-all") == 0

    for name in (
        _FULL_NAME,
        _LINKED_NAME,
        _KINSHIP_NAME,
        _BLOOD_NAME,
        _BLOOD_SPOUSE_PARENTS_NAME,
        _BLOOD_SPOUSE_PARENTS_CLOSURE_NAME,
    ):
        assert (explicit_dir / name).read_bytes() == (all_dir / name).read_bytes(), (
            f"{name} differs between the explicit flags and --gedcom-export-all"
        )


def test_gedcom_export_all_is_inert_without_the_gedcom_format(
    tmp_path, monkeypatch,
):
    """It shares the individual flags' gedcom-format gate; a CSV-only run
    must not create a GEDCOM of any kind."""
    _stub_crawl(monkeypatch)

    assert _run(tmp_path, "--gedcom-export-all", formats=("csv",)) == 0

    assert not list(tmp_path.glob("*.ged")), (
        "no GEDCOM of any kind may be written when gedcom is not in --formats"
    )


def test_blood_files_export_the_expected_scope_membership(tmp_path, monkeypatch):
    graph, people = _blood_graph()
    blood = _ids((
        people["root"], people["father"], people["mother"], people["spouse"],
    ))
    blood_spouse_parents = blood | _ids((
        people["spouse_father"], people["spouse_mother"],
    ))
    blood_spouse_parents_closure = blood_spouse_parents | _ids((
        people["spouse_grandfather"], people["spouse_grandmother"],
    ))
    assert (len(blood), len(blood_spouse_parents),
            len(blood_spouse_parents_closure)) == (4, 6, 8)
    _stub_crawl(monkeypatch)

    assert _run(
        tmp_path,
        "--gedcom-blood-relatives",
        "--gedcom-blood-spouse-parents",
        "--gedcom-blood-spouse-parents-closure",
    ) == 0

    assert _indi_count(tmp_path / _BLOOD_NAME) == len(blood)
    assert _indi_count(tmp_path / _BLOOD_SPOUSE_PARENTS_NAME) == len(
        blood_spouse_parents
    )
    assert _indi_count(tmp_path / _BLOOD_SPOUSE_PARENTS_CLOSURE_NAME) == len(
        blood_spouse_parents_closure
    )

    blood_text = (tmp_path / _BLOOD_NAME).read_text(encoding="utf-8")
    spouse_parents_text = (tmp_path / _BLOOD_SPOUSE_PARENTS_NAME).read_text(
        encoding="utf-8"
    )
    closure_text = (tmp_path / _BLOOD_SPOUSE_PARENTS_CLOSURE_NAME).read_text(
        encoding="utf-8"
    )

    # The spouse's parents are excluded from the narrow set, included in
    # the wider one; the grandparents only reach the wider closure.
    for person in (people["spouse_father"], people["spouse_mother"]):
        name = f"{person.primary_given} /{person.primary_surname}/"
        assert name not in blood_text
        assert name in spouse_parents_text
    for person in (people["spouse_grandfather"], people["spouse_grandmother"]):
        name = f"{person.primary_given} /{person.primary_surname}/"
        assert name not in blood_text
        assert name not in spouse_parents_text
        assert name in closure_text

    # No unrelated person leaks into any scope.
    for person in people["unrelated"]:
        name = f"{person.primary_given} /{person.primary_surname}/"
        for text in (blood_text, spouse_parents_text, closure_text):
            assert name not in text


def test_review_export_still_gets_linked_ids_with_only_the_blood_flags(
    tmp_path, monkeypatch,
):
    """The blood flags live inside the gedcom gate and never disturb the
    linked-GEDCOM membership the review index stamps."""
    _stub_crawl(monkeypatch)

    assert _run(
        tmp_path,
        "--gedcom-blood-relatives",
        "--gedcom-blood-spouse-parents",
        formats=("gedcom", "review"),
    ) == 0

    index = json.loads(
        (tmp_path / "Mustermann_Karl_review.json").read_text(encoding="utf-8")
    )
    assert index["people"], "review index must list people"
    assert all("linked_gedcom" in entry for entry in index["people"]), (
        "the linked-GEDCOM badge must still be stamped when only the blood "
        "flags are selected"
    )


def test_blood_flags_are_inert_without_the_gedcom_format(tmp_path, monkeypatch):
    _stub_crawl(monkeypatch)

    assert _run(
        tmp_path,
        "--gedcom-kinship",
        "--gedcom-blood-relatives",
        "--gedcom-blood-spouse-parents",
        "--gedcom-blood-spouse-parents-closure",
        formats=("csv",),
    ) == 0

    assert not list(tmp_path.glob("*.ged")), (
        "no GEDCOM of any kind may be written when gedcom is not in --formats"
    )


def test_each_blood_flag_logs_its_path_and_record_counts(
    tmp_path, monkeypatch, capsys,
):
    _stub_crawl(monkeypatch)

    assert _run(
        tmp_path,
        "--gedcom-blood-relatives",
        "--gedcom-blood-spouse-parents",
        "--gedcom-blood-spouse-parents-closure",
    ) == 0

    out = capsys.readouterr().out
    assert _BLOOD_NAME in out
    assert "4 individuals" in out
    assert _BLOOD_SPOUSE_PARENTS_NAME in out
    assert "6 individuals" in out
    assert _BLOOD_SPOUSE_PARENTS_CLOSURE_NAME in out
    assert "8 individuals" in out
