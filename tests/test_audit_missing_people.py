"""Audit offline battery (M014/S01 T02): per-class classification tests and
guarantee pins for ``scripts/audit_missing_people.py``.

Documents are module-constant synthetic shapes of the real formats: the
Koblenz family-group-sheet rows (``husband:``/``wife:``/``children:``) and
REG-FM columnar birth-register rows, both parsed by the real engine. No
real rows anywhere (INV-05) -- every name below is a SYNTHETIC_POOL name
(scripts/scan_personal_data.py), matching the scanner's fixture-shape
audit rules; ``stumpp``-style surnames stay on the SANCTIONED_ALLOWLIST
as in every other test file.

Scenes are built through the REAL writers: the graph fills via the real
D046 seam (``crawl.process_search_hit`` with ``queue=None`` -- no
transport object exists at all), the export via ``export_review``, the
recalls via the real ``VerdictStore`` API, and the run logs are
hand-shaped text files with ``os.utime``-stamped mtimes. The audit then
runs over the scene directory exactly as it would over the operator's
export base, so every classification asserts the real trace, never a
copy.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from odessa_tool import crawl
from odessa_tool.cache_store import write_entry
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import export_review
from odessa_tool.review_verdicts import VerdictStore, store_path_for_index
from tests.fixtures.register_refusal_classes import STRADDLES_DOC

from scripts import audit_missing_people as audit


# ---------------------------------------------------------------------------
# Module-constant synthetic shapes (INV-05: no real rows, pool names only)
# ---------------------------------------------------------------------------

_ROOT = ("Wilhelm", "Gruneberg")
_INDEX_NAME = "GruneWoltdamm_Wilhelm_review.json"

_SHEET_URL = "https://example.invalid/battery_family_sheet.txt"
# The root family's own sheet: the only block the root's subject-relative
# reading can emit.
_ROOT_SHEET = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1922\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)

_COMPILATION_URL = "https://example.invalid/battery_compilation_sheet.txt"
# A compilation document: the root's family sheet first, then a second
# family's sheet on the same page. INV-01: under the root's reading the
# second block is invisible (the root is in none of its husband/wife/
# child/grandparent slots), so the export lacks Jakob Ahrensfeld even
# though the stored document names him.
_COMPILATION_SHEET = (
    _ROOT_SHEET
    + "\n"
    + "husband:   Ahrensfeld      Jakob            8 Jan 1890 Quellenfeld  d. 1955\n"
    + "wife:      Kessler         Sophie           12 Nov 1892 Farnwald    m. 1918\n"
    + "children:                  Gustav           20 Sep 1921 Quellenfeld\n"
)

_SAME_NAME_URL_A = "https://example.invalid/battery_jakob_sheet.txt"
_SAME_NAME_URL_B = "https://example.invalid/battery_other_jakob_sheet.txt"
# Two documents, each with a subject row for the same name "Jakob
# Quirlbach" carrying far-apart birth data: replayed in URL order, the
# second document's own subject row positively conflicts with the birth
# data the first recorded -- the visit conflict (INV-03: that visit's
# candidates are skipped, the person stays, the explanatory note is
# kept).
_JAKOB_SHEET_A = (
    "husband:   Quirlbach       Jakob            12 Jul 1880 Farnwald   d. 1961\n"
    "wife:      Weber           Maria            3 Mar 1884 Tarutino     m. 1903\n"
    "children:                  Otto             5 Jun 1925 Farnwald\n"
)
_JAKOB_SHEET_B = (
    "husband:   Quirlbach       Jakob            2 Feb 1952 Quellenfeld  d. 1999\n"
    "wife:      Kessler         Sophie           12 Nov 1950 Farnwald    m. 1975\n"
    "children:                  Gustav           20 Sep 1981 Quellenfeld\n"
)

_PROSE_URL = "https://example.invalid/battery_prose.txt"
# A document that covers the person's name tokens but carries no family
# block and no relationship phrase: the replay can emit nothing for the
# subject from it.
_PROSE_DOC = (
    "Register extracts, entered by scribe Jakob Rehberg (Farnwald, 1955) "
    "in the village compilation. No family rows carry data in this file.\n"
)


def _reg_row(name: str, date: str, year: str, place: str, father: str, mother: str) -> str:
    """One REG-FM data row at the tracked fixtures' exact column geometry
    (tests/fixtures/register_refusal_classes.py's layout, where the
    header's tokens sit: name 0-29, date 30-41, place 42-55, Father
    56-71, Mother 72+). The cuts snap to the header's token starts, so a
    cell that starts outside its band parses with shifted content."""
    # the tracked rows' when-blob is exactly 11 chars: a 6-wide date
    # (single-digit days carry a leading space), one space, a 4-digit
    # year -- so no 2+ space gutter ever forms inside the when band and
    # the boundary snapping sees only the real column gutters.
    when = f"{date:>6} {year}"
    return (
        name.ljust(30) + when.ljust(12) + place.ljust(14)
        + father.ljust(16) + mother
    )


_REG_D044_URL = "https://example.invalid/battery_reg_d044.txt"
# Two-word father cell whose second word is not the row's surname (D044's
# ambiguity rule withheld it; the parser never logs this one). Row 3's
# cell carries the candidate given name; the other rows are single-word
# cells the surname rule accepts normally.
_REG_D044_DOC = (
    "Farnwald Birth Records (synthetic)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother\n"
    + _reg_row("Quirlbach, Otto", "20 Oct", "1895", "Farnwald", "Jakob", "Weber, Maria") + "\n"
    + _reg_row("Quirlbach, Wilhelm", "7 Mar", "1897", "Farnwald", "Jakob", "Weber, Maria") + "\n"
    + _reg_row("Quirlbach, Berta", "28 Dec", "1899", "Farnwald", "Jakob Adam", "Weber, Maria") + "\n"
    + _reg_row("Quirlbach, Anna", "3 Jun", "1901", "Farnwald", "Jakob", "Weber, Maria") + "\n"
    + _reg_row("Quirlbach, Justine", "15 Oct", "1903", "Farnwald", "Jakob", "Weber, Maria") + "\n"
)

_REG_D017_URL = "https://example.invalid/battery_reg_d017.txt"
# Non-name father cells (D017/R010): a digit-artefact cell (row 3:
# "Jakob 1855" -- the father's given name with a birth year bled in, so
# the name-shape check refuses the whole cell) and a dotted abbreviation
# (row 4: "Kbl." -- nothing name-shaped at all). The single-word rows
# parse normally.
_REG_D017_DOC = (
    "Woltdammholz Birth Records (synthetic)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother\n"
    + _reg_row("Woltdammholz, Otto", "20 Oct", "1895", "Waldheim", "Jakob", "Weber, Maria") + "\n"
    + _reg_row("Woltdammholz, Wilhelm", "7 Mar", "1897", "Waldheim", "Jakob", "Weber, Maria") + "\n"
    + _reg_row("Woltdammholz, Berta", "28 Dec", "1899", "Waldheim", "Jakob 1855", "Weber, Maria") + "\n"
    + _reg_row("Woltdammholz, Anna", "3 Jun", "1901", "Waldheim", "Kbl.", "Weber, Maria") + "\n"
    + _reg_row("Woltdammholz, Justine", "15 Oct", "1903", "Waldheim", "Jakob", "Weber, Maria") + "\n"
)

# The engine's own seed-note format (crawl.py, D076):
_SEED_NOTE = (
    "Directly searched: a live review missing-person recall "
    "({fact_id}) in this run's output directory named this person."
)

# Every name token this battery's fixtures use -- the name-free console
# guarantee's negative surface (pool names only; "stumpp" is sanctioned).
_NAME_TOKENS = (
    "gruneberg", "brauer", "ahrensfeld", "kessler", "quirlbach", "weber",
    "moosbeck", "bergholz", "rehberg", "falk", "vennbruch", "waldheim",
    "wilhelm", "jakob", "anna", "heinrich", "otto", "gustav", "sofia",
    "berta", "justine", "maria",
)


# ---------------------------------------------------------------------------
# Fixture construction helpers (real writers, no transport, no cache)
# ---------------------------------------------------------------------------


def _silence_odessa():
    """Silence the engine's own log lines while a scene is built (they
    carry display names -- INV-05) and restore afterwards."""
    odessa = logging.getLogger("odessa")
    saved_handlers, saved_level = odessa.handlers[:], odessa.level
    odessa.handlers, odessa.level = [logging.NullHandler()], logging.CRITICAL + 1
    return odessa, saved_handlers, saved_level


def _restore_odessa(quiet) -> None:
    odessa, saved_handlers, saved_level = quiet
    odessa.handlers, odessa.level = saved_handlers, saved_level


def _build_scene(
    tmp_root: Path,
    name: str,
    *,
    subject: tuple[str, str],
    documents: dict[str, str],
    alias_surnames: dict | None = None,
    notes_by_spelling: dict | None = None,
    review_graphs_dir: object | None = None,
    linked_ids: object | None = None,
) -> Path:
    """One scene: a real review export built through the real seam plus
    the engine's own alias merge; returns the scene directory.

    ``linked_ids="component"`` stamps the linked-GEDCOM membership exactly
    as the real call path does -- the exported graph's own
    ``connected_people(subject)``; ``review_graphs_dir=None`` (the
    historical default) keeps the pre-M007 review-only shape. The
    verify-present battery tests are the only callers of the two knobs.
    """
    scene = tmp_root / name
    variant_table = load_variant_table()
    graph = PersonGraph()
    quiet = _silence_odessa()
    try:
        person = graph.get_or_create_person(*subject, variant_table, 0)
        for url, text in sorted(documents.items()):
            crawl.process_search_hit(
                graph, person, *subject, text, url, 0,
                config=None, variant_table=variant_table,
                logger=logging.getLogger("odessa.battery_scene"), queue=None,
            )
    finally:
        _restore_odessa(quiet)

    for spelling, surnames in (alias_surnames or {}).items():
        person = graph.get_or_create_person(*spelling, variant_table, 0)
        graph.merge_person_attrs(person.id, surnames=list(surnames))
    for spelling, notes in (notes_by_spelling or {}).items():
        person = graph.get_or_create_person(*spelling, variant_table, 0)
        graph.merge_person_attrs(person.id, notes=list(notes))

    base = f"{subject[1]}_{subject[0]}"
    root_person = graph.get_person(
        graph.get_or_create_person(*subject, variant_table, 0).id
    )
    if linked_ids == "component":
        linked_ids_arg: object | None = frozenset(graph.connected_people(root_person.id))
    else:
        linked_ids_arg = None
    export_review(
        graph, documents, {}, scene / f"{base}_review.json",
        scene / f"{base}_review_documents",
        subject_given=subject[0], subject_surname=subject[1],
        linked_ids=linked_ids_arg, review_graphs_dir=review_graphs_dir,
        logger=logging.getLogger("odessa.battery_scene"),
    )
    return scene


def _post_run_log(
    scene: Path,
    index_path: Path,
    sidecar_path: Path,
    name: str,
    *,
    searched: list[str],
    mtime_offset: float,
    write_line: bool = True,
    budget_stop: bool = False,
) -> None:
    """A hand-shaped post-filing run log, mtime-stamped so the audit's
    read-time comparisons see the intended history."""
    lines: list[str] = [
        "Starting crawl from Wilhelm Gruneberg (tree search depth 2, "
        "5 generations up, request budget 100)",
        f"Recall seeding: 1 live recall(s) in {sidecar_path} -> 1 seeded "
        "search subject(s) (0 fact-kind skipped, 0 partial-name skipped).",
    ]
    if budget_stop:
        lines.append("Request budget reached (2); ending crawl with partial results.")
    for display in searched:
        lines.append(f"[depth 2] Searching for {display} (tier: unconnected)")
    lines.append(
        "Crawl finished: 2 people, 1 relationships, 2 requests used (2 served from cache)."
    )
    if write_line:
        lines.append(f"Wrote review index: {index_path}")
        lines.append("Wrote review documents store: docs (1 stored, 0 snippet, 0 absent)")
    path = scene / name
    path.write_text(
        "".join(f"19:45:{10 + i:02d}  INFO     {line}\n" for i, line in enumerate(lines)),
        encoding="utf-8",
    )
    stamp = datetime.now(timezone.utc).timestamp() + mtime_offset
    os.utime(path, (stamp, stamp))


def _index_path(scene: Path, subject: tuple[str, str] = _ROOT) -> Path:
    return scene / f"{subject[1]}_{subject[0]}_review.json"


def _forward_stamp(path: Path, offset: float) -> None:
    """Stamp the index forward so a post-filing run log that wrote it is
    never credited as staleness (the export is the newer truth)."""
    stamp = datetime.now(timezone.utc).timestamp() + offset
    os.utime(path, (stamp, stamp))


def _file_recall(index: Path, given: str, surname: str, comment: str = "battery fixture") -> dict:
    return VerdictStore.for_index(index).record_recall_person(
        given=given, surname=surname, comment=comment,
    )


def _person_for(report: dict, surname: str) -> dict:
    for person in report["persons"]:
        if person["filed_surname"] == surname:
            return person
    raise AssertionError(f"{surname} missing from the report's persons")


def _tree_snapshot(root: Path) -> tuple:
    return tuple(sorted(
        (str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns)
        for p in root.rglob("*") if p.is_file()
    ))


@pytest.fixture
def battery_env():
    """A fresh temp root per test."""
    with tempfile.TemporaryDirectory(prefix="odessa_audit_battery_") as tmp:
        yield Path(tmp)


@pytest.fixture(autouse=True)
def _battery_scene_logger_quiet():
    """Scene building and the audit's own replay must never echo engine
    lines (they carry display names -- INV-05); root-level handlers would
    print them, so keep the root logger deaf during every battery test."""
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    root.handlers, root.level = [logging.NullHandler()], logging.CRITICAL + 1
    yield
    root.handlers, root.level = saved_handlers, saved_level


# ---------------------------------------------------------------------------
# 1. One classification test per candidate miss class
# ---------------------------------------------------------------------------


def test_recall_no_rerun_classifies_with_no_post_filing_run(battery_env):
    """Recall filed after the last run: no run ever existed to seed it.

    The stage trace must classify recall-no-rerun and its loop-integrity
    reading must say exactly that (T03 item 4 reads these rows)."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    rec = _file_recall(index, "Heinrich", "Rehberg")
    _post_run_log(scene, index, sidecar, "search_log_20261012_103000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=-600.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Rehberg")
    assert person["verdict"] == audit.VERDICT_RECALL_NO_RERUN
    assert person["recall_ids"] == [rec["fact_id"]]
    assert person["loop_reading"] == "no-post-filing-run"
    runs_row = next(r for r in person["stages"]["recall_seeding"]["evidence"]
                    if r.get("kind") == "runs-after-filing")
    assert runs_row["value"] == 0


def test_seed_never_ran_classifies_when_the_seed_was_never_served(battery_env):
    """Seeded by a post-filing run but no log line ever served the search:
    seed-never-ran (the never-served route, with no budget evidence)."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Ahrensfeld")
    _post_run_log(scene, index, sidecar, "search_log_20261013_090000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Ahrensfeld")
    assert person["verdict"] == audit.VERDICT_SEED_NEVER_RAN
    assert person["loop_reading"] == "not-seeded-in-post-filing-runs"
    evidence = person["stages"]["recall_seeding"]["evidence"]
    assert any(r.get("kind") == "seeded" for r in evidence)
    assert any(r.get("kind") == "seeded-but-never-searched" for r in evidence)


def test_policy_traced_classifies_when_the_budget_stopped_before_the_seed(battery_env):
    """Seed enqueued, the run's own budget statement stopped before the
    seed was served: the INV-04 soft budget's deliberate shape is the
    policy-traced-escalation-flag class (S02 resolves these)."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Otto", "Vennbruch")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=600.0,
                  budget_stop=True)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Vennbruch")
    assert person["verdict"] == audit.VERDICT_POLICY_TRACED
    assert person["loop_reading"] == "seeded-but-never-searched (budget stop)"
    assert any(r.get("kind") == "budget-stop-before-seed"
               for r in person["stages"]["recall_seeding"]["evidence"])


def test_seed_ran_searched_bare_classifies_the_ran_and_lost_shape(battery_env):
    """Recalled and ran but lost: the seed ran, the run searched the name,
    and no document in the audit's reading holds the name; the export
    carries the bare node with the engine's own seed note."""
    scene_dir = battery_env / "scene"
    scene_dir.mkdir()
    index = _index_path(scene_dir)
    rec = _file_recall(index, "Jakob", "Rehberg")
    scene = _build_scene(
        battery_env, "scene", subject=_ROOT, documents={_SHEET_URL: _ROOT_SHEET},
        notes_by_spelling={("Jakob", "Rehberg"): [_SEED_NOTE.format(fact_id=rec["fact_id"])]},
    )
    sidecar = store_path_for_index(index)
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Jakob Rehberg"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Rehberg")
    assert person["verdict"] == audit.VERDICT_SEED_RAN_SEARCHED_BARE
    assert person["loop_reading"] == "seeded-and-searched (documents stage)"
    assert any(r.get("kind") == "export-seed-note"
               for r in person["stages"]["search"]["evidence"])
    assert person["stages"]["documents"]["evidence"][0]["kind"] == "cache-search-entries"
    assert person["stages"]["documents"]["evidence"][0]["count"] == 0


def test_stale_export_classifies_and_precedes_the_later_stages(battery_env):
    """The export predates a run that wrote no review index: stale-export
    is the first firing stage, whatever the later stages would say."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _post_run_log(scene, index, sidecar, "search_log_20261012_103000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=-3600.0)
    _file_recall(index, "Jakob", "Rehberg")
    # A newer run that wrote no review index (the export predates it).
    _post_run_log(scene, index, sidecar, "search_log_20261013_120000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=1800.0,
                  write_line=False)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Rehberg")
    assert person["verdict"] == audit.VERDICT_STALE_EXPORT
    assert report["staleness"]["verdict"] == audit.VERDICT_STALE_EXPORT
    assert "search_log_20261013_120000.txt" in report["staleness"]["reasons"][0]
    assert person["stages"]["stale"]["verdict_candidate"] == audit.VERDICT_STALE_EXPORT


def test_withheld_row_classifies_non_name_father_cell_d017(battery_env):
    """D017/R010: a digit-bearing father cell ("Jakob 1855") is not a name
    by the parser's own name-shape check, so the father edge that cell
    would name was withheld; attributed from the cell's candidate given
    token + the row's surname column. The dotted "Kbl." cell carries
    nothing name-shaped and must NOT credit the class."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_REG_D017_URL: _REG_D017_DOC})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Woltdammholz")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Jakob Woltdammholz"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Woltdammholz")
    assert person["verdict"] == audit.VERDICT_WITHHELD_ROW
    rows = person["stages"]["registers"]["evidence"]
    non_name = [r for r in rows if r.get("kind") == audit.WITHHOLDING_NON_NAME_FATHER]
    assert len(non_name) == 1, rows
    assert non_name[0]["code"] == "non-name-father-cell"
    assert non_name[0]["row"] == 3


def test_withheld_row_classifies_two_word_surname_rule_d044(battery_env):
    """D044: a name-shaped two-word father cell ("Jakob Adam") whose
    second word does not state the row's surname was withheld by the
    ambiguity rule (never logged by the parser) -- attributed from the
    cell's given token + the row's surname column."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_REG_D044_URL: _REG_D044_DOC})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Quirlbach")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Jakob Quirlbach"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Quirlbach")
    assert person["verdict"] == audit.VERDICT_WITHHELD_ROW
    rows = person["stages"]["registers"]["evidence"]
    two_word = [r for r in rows if r.get("kind") == audit.WITHHOLDING_TWO_WORD_FATHER]
    assert len(two_word) == 1, rows
    assert two_word[0]["code"] == "two-word-surname-rule"
    assert two_word[0]["row"] == 3


def test_withheld_row_classifies_a_refused_register_document(battery_env):
    """The register-refused shape: a columnar register-class document the
    parser refuses outright (the tracked label-straddles-cut fixture)
    credits the person its tokens cover -- the rows naming them were
    never even read."""
    scene = _build_scene(
        battery_env, "scene", subject=_ROOT,
        documents={"https://example.invalid/battery_straddle.txt": STRADDLES_DOC},
    )
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Dornfeld")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Jakob Dornfeld"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Dornfeld")
    assert person["verdict"] == audit.VERDICT_WITHHELD_ROW
    rows = person["stages"]["registers"]["evidence"]
    assert rows and rows[0]["kind"] == audit.WITHHOLDING_DOC_REFUSAL
    assert rows[0]["code"] == "label-straddles-cut"


def test_registers_evidence_never_credits_a_non_register_document():
    """The D053 gate in registers_evidence: the parser's refusal codes
    fire on any non-parsable -- including non-register -- document, so
    only the engine's own register-class classifier (D053) may credit a
    register-refused event; a Koblenz family sheet or a prose page is
    not a register at all and its extraction lives in the replay paths."""
    from odessa_tool.normalization import normalize_name

    person = audit.AuditPerson()
    person.key = ("jakob", "ahrensfeld")
    # a family sheet and a prose page: never a refused register
    assert audit.registers_evidence(
        person, {_SHEET_URL: _ROOT_SHEET, _PROSE_URL: _PROSE_DOC},
    ) == []
    # a refused register-class document still credits the document-level shape
    straddle_url = "https://example.invalid/battery_straddle.txt"
    events = audit.registers_evidence(person, {straddle_url: STRADDLES_DOC})
    assert len(events) == 1 and events[0]["kind"] == audit.WITHHOLDING_DOC_REFUSAL
    assert events[0]["code"] == "label-straddles-cut"
    assert events[0]["url"] == straddle_url
    assert normalize_name is not None  # keep the import honest for flake


def test_edge_rejected_classifies_with_the_person_kept(battery_env):
    """INV-03: the person is derivable but their family edge was refused
    -- the trace reads the INV-03 note on their replayed node and keeps
    the person (they carry their own derived birth data; only the edge is
    gone)."""
    scene = _build_scene(
        battery_env, "scene", subject=_ROOT,
        documents={_SAME_NAME_URL_A: _JAKOB_SHEET_A, _SAME_NAME_URL_B: _JAKOB_SHEET_B},
    )
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Quirlbach")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Jakob Quirlbach"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Quirlbach")
    assert person["verdict"] == audit.VERDICT_EDGE_REJECTED
    notes = person["stages"]["edges"]["evidence"]
    assert any(r.get("kind") == "inv03-note" and r.get("source") == "replay" for r in notes)
    replay_row = next(r for r in person["stages"]["extraction_replay"]["evidence"]
                      if r.get("kind") == "derived-facts")
    assert replay_row["count"] >= 1, "the person is kept with their own derived facts"


def test_present_under_related_identity_classifies_and_never_merges(battery_env):
    """The node lives under an alternate recorded spelling: the audit
    cites the match and never merges (INV-02) -- both name groups stay
    separate people in the export and the index stays byte-identical."""
    scene = _build_scene(
        battery_env, "scene", subject=_ROOT, documents={_SHEET_URL: _ROOT_SHEET},
        alias_surnames={("Anna", "Brauer"): ["Kessler"]},
    )
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Anna", "Kessler")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    before = index.read_bytes()
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Kessler")
    assert person["verdict"] == audit.VERDICT_PRESENT_UNDER_RELATED_IDENTITY
    matched = person["present_under"]["matches"][0]
    assert "kessler" in [s.casefold() for s in matched["surnames"]]
    assert matched["given"] == ["anna"]
    # never merged: the export's two surnames stay on separate people
    index_json = json.loads(index.read_text(encoding="utf-8"))
    surnames = sorted({s for e in index_json["people"] for s in e["surnames"]})
    assert sorted(map(str.casefold, surnames)) == ["brauer", "gruneberg", "kessler"]
    assert index.read_bytes() == before


def test_export_mechanism_classifies_from_the_free_reread(battery_env):
    """The person is absent from the export entirely, but a store
    document mentions them; the replay through the D046 seam derives
    their family under their own subject reading (the INV-01 free
    re-read the crawl never ran) -- export-mechanism."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_COMPILATION_URL: _COMPILATION_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Ahrensfeld")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Jakob Ahrensfeld"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Ahrensfeld")
    assert person["verdict"] == audit.VERDICT_EXPORT_MECHANISM
    export_stage = person["stages"]["export"]
    assert export_stage["evidence"][0]["person_ids"] == []
    assert export_stage["evidence"][1]["value"] is True
    replay_row = next(r for r in person["stages"]["extraction_replay"]["evidence"]
                      if r.get("kind") == "derived-facts")
    assert replay_row["count"] >= 1
    docs_row = next(r for r in person["stages"]["documents"]["evidence"]
                    if r.get("kind") == "store-document-mentions")
    assert docs_row["url"] == _COMPILATION_URL
    assert not any(
        r.get("kind") == audit.WITHHOLDING_DOC_REFUSAL
        for r in person["stages"]["registers"]["evidence"]
    ), "a family sheet must not credit register-refused (D053 gate)"



def test_not_extracted_classifies_when_coverage_carries_nothing_emittable(battery_env):
    """Documents exist and are covered by the person's name tokens, the
    replay emits nothing and no standing rule held back a row:
    not-extracted -- the plain engine answer, never a silent skip."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_PROSE_URL: _PROSE_DOC})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Rehberg")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Jakob Rehberg"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Rehberg")
    assert person["verdict"] == audit.VERDICT_NOT_EXTRACTED
    assert person["stages"]["registers"]["evidence"][0].get("reason"), (
        "the registers stage must stamp its explicit no-evidence reason"
    )


def test_no_document_classifies_for_additions_entries(battery_env):
    """An additions-file person whose name appears nowhere in the audit's
    reading: no-document (the additions route, no sidecar recall)."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    additions = battery_env / "additions.txt"
    additions.write_text("Heinrich Falk\n", encoding="utf-8")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=600.0,
                  write_line=False)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=additions, cache_dir=None,
                             write_report=False)
    person = _person_for(report, "Falk")
    assert person["verdict"] == audit.VERDICT_NO_DOCUMENT
    assert person["sources"] == ["additions"]
    assert person["loop_reading"] == "not-applicable (operator addition)"


def test_unclassifiable_evidence_gaps_get_an_explicit_row(battery_env, monkeypatch):
    """A trace that cannot complete becomes unclassified-evidence-gap with
    the failure recorded on the row -- never a silent skip."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Ahrensfeld")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)

    def _boom(*args, **kwargs):
        raise RuntimeError("synthetic trace failure (battery)")

    monkeypatch.setattr(audit, "trace_recall_seeding", _boom)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Ahrensfeld")
    assert person["verdict"] == audit.VERDICT_UNCLASSIFIED
    assert person["loop_reading"] == "trace-error"
    error_stage = person["stages"].get("trace-error")
    assert error_stage is not None
    assert "RuntimeError" in error_stage["evidence"][0]["reason"]
    assert report["counts"]["verdicts"].get(audit.VERDICT_UNCLASSIFIED) == 1


# ---------------------------------------------------------------------------
# 2. Derived-list rule pins
# ---------------------------------------------------------------------------


def test_fact_kind_recalls_reported_but_never_listed(battery_env):
    """Live person-kind only: a fact-kind recall claims a vital value for
    someone the export already carries -- reported as a note, never a
    list entry."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    store = VerdictStore.for_index(index)
    wife_id = next(
        e["id"] for e in json.loads(index.read_text(encoding="utf-8"))["people"]
        if e["primary_given"] == "Anna"
    )
    store.record_recall_fact(person_id=wife_id, field="birth_year", value="1901",
                             comment="battery fact fixture")
    store.record_recall_person(given="Jakob", surname="Ahrensfeld", comment="battery")
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    surnames = [p["filed_surname"] for p in report["persons"]]
    assert surnames == ["Ahrensfeld"]
    fact_note = next(n for n in report["notes"] if n.get("kind") == "fact-kind-recalls")
    assert fact_note["records"][0]["person_id"] == wife_id
    assert fact_note["records"][0]["field"] == "birth_year"
    assert fact_note["records"][0]["value"] == "1901"


def test_cleared_recalls_excluded_from_the_list(battery_env):
    """A cleared tombstone drops the recall: the reviewer's clearing is
    the loop's completion signal, and the audit must not re-list it."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    store = VerdictStore.for_index(index)
    rec = store.record_recall_person(given="Jakob", surname="Ahrensfeld")
    store.clear(fact_id=rec["fact_id"], person_id=rec["person_id"],
                fact_kind=rec["fact_kind"])
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    assert report["persons"] == [], f"the cleared recall served: {report['persons']}"
    assert report["counts"]["verdicts"] == {}


def test_root_anchor_and_one_part_exclusions_are_notes(battery_env):
    """Root-anchored recalls and one-part names can never bear a list
    entry (MEM256/P009, D-08): excluded, each with an explicit note."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    store = VerdictStore.for_index(index)
    store.record_recall_person(given="Wilhelm", surname="Gruneberg", comment="root fixture")
    store.record_recall_person(given="Jakob", surname="", comment="one-part fixture")
    store.record_recall_person(given="Anna", surname="Moosbeck", comment="filed person")
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    kinds = {n.get("kind") for n in report["notes"]}
    assert "root-anchor-excluded-recall" in kinds
    assert "non-list-bearing-recall" in kinds
    assert [p["filed_surname"] for p in report["persons"]] == ["Moosbeck"]


def test_additions_file_merges_with_the_sidecar_recall(battery_env):
    """The same person filed both ways is ONE audited person with both
    sources, deduped by canonical identity (the D090 same-key semantics)."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    rec = _file_recall(index, "Otto", "Vennbruch")
    additions = battery_env / "additions.txt"
    additions.write_text("Otto Vennbruch\n", encoding="utf-8")
    report = audit.run_audit(index, additions_path=additions, cache_dir=None,
                             write_report=False)
    assert [p["filed_surname"] for p in report["persons"]] == ["Vennbruch"]
    person = report["persons"][0]
    assert person["sources"] == ["additions", "sidecar-recall"]
    assert person["recall_ids"] == [rec["fact_id"]]


def test_late_additions_picked_up_by_rerun_without_code_change(battery_env):
    """Adding a name to the additions file between runs is picked up by
    the next audit run with no code change (the file is read at run
    time)."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Ahrensfeld")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    additions = battery_env / "additions.txt"
    first = audit.run_audit(index, additions_path=additions, cache_dir=None,
                            write_report=False)
    assert [p["filed_surname"] for p in first["persons"]] == ["Ahrensfeld"]
    additions.write_text("Heinrich Falk\n", encoding="utf-8")
    second = audit.run_audit(index, additions_path=additions, cache_dir=None,
                             write_report=False)
    surnames = sorted(p["filed_surname"] for p in second["persons"])
    assert surnames == ["Ahrensfeld", "Falk"]
    assert _person_for(second, "Falk")["verdict"] == audit.VERDICT_NO_DOCUMENT


# ---------------------------------------------------------------------------
# 3. Guarantee pins: read-only, name-free, zero-network, output placement
# ---------------------------------------------------------------------------


def test_audit_leaves_sidecar_index_documents_and_cache_byte_identical(battery_env):
    """After an audit run the sidecar, review index, documents store and
    cache directory are byte-identical (mtimes included), and the report
    JSON is the ONLY file the audit wrote, exactly under the configured
    output dir."""
    scene = _build_scene(
        battery_env, "scene", subject=_ROOT, documents={_SHEET_URL: _ROOT_SHEET},
        notes_by_spelling={("Jakob", "Rehberg"): [_SEED_NOTE.format(fact_id="battery-seed")]},
    )
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    cache_dir = battery_env / "battery_cache"
    cache_dir.mkdir()
    write_entry(cache_dir, "hit-search-root", {
        "status_code": 200, "url": "https://example.invalid/battery_search.txt",
        "text": "search results page for another family", "headers": {},
        "request": {"search_name": "Wilhelm Gruneberg"},
    })
    write_entry(cache_dir, "hit-doc-unrelated", {
        "status_code": 200, "url": "https://example.invalid/battery_cache_doc.txt",
        "text": "Moosbeck village register page (no battery person named)",
        "headers": {"Content-Type": "text/html"}, "request": {},
    })
    old = datetime.now(timezone.utc).timestamp() - 200000
    for path in cache_dir.iterdir():
        os.utime(path, (old, old))
    _file_recall(index, "Jakob", "Rehberg")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Jakob Rehberg"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)

    out_dir = battery_env / "audit_out"
    out_dir.mkdir()
    before_scene, before_sidecar = _tree_snapshot(scene), sidecar.read_bytes()
    before_cache, before_out = _tree_snapshot(cache_dir), _tree_snapshot(out_dir)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=cache_dir, output_dir=out_dir, write_report=True)
    after_scene, after_sidecar = _tree_snapshot(scene), sidecar.read_bytes()
    after_cache, after_out = _tree_snapshot(cache_dir), _tree_snapshot(out_dir)

    assert after_scene == before_scene, "the export dir changed across the audit"
    assert after_sidecar == before_sidecar, "the verdicts sidecar changed"
    assert after_cache == before_cache, "the cache dir changed across the audit"
    assert tuple(sorted(os.listdir(out_dir))) == (
        "GruneWoltdamm_Wilhelm_missing_audit.json",
    ), f"the audit wrote more than its own report: {after_out}"
    assert Path(report["report_path"]) == out_dir / "GruneWoltdamm_Wilhelm_missing_audit.json"
    # and the audit really read the cache (the pin would be hollow otherwise)
    assert report["runtime"]["cache_entries_seen"] == 2
    assert report["runtime"]["cache_search_entries"] == 1
    assert report["runtime"]["cache_document_entries"] == 1
    person = _person_for(report, "Rehberg")
    assert person["verdict"] == audit.VERDICT_SEED_RAN_SEARCHED_BARE, (
        person["stages"],
    )


def test_write_report_false_writes_nothing_at_all(battery_env):
    """The pure-read run must write genuinely nothing -- not even the
    report JSON (INV-05's at-rest shape)."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Ahrensfeld")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Wilhelm Gruneberg"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    before = _tree_snapshot(battery_env)
    audit.run_audit(index, additions_path=battery_env / "absent.txt",
                    cache_dir=None, write_report=False)
    assert _tree_snapshot(battery_env) == before
    assert not any(
        p.name.endswith(audit.AUDIT_REPORT_SUFFIX) for p in battery_env.rglob("*")
    )


def test_console_table_is_name_free_with_only_class_keys_and_p_keys(battery_env):
    """The name-free console shape over a scene whose audit carries
    several classes at once: P-keys, class names, evidence pointers and
    counts only -- never a name token from the fixture vocabulary and
    never an evidence quote."""
    scene_dir = battery_env / "scene"
    scene_dir.mkdir()
    index = _index_path(scene_dir)
    rec = _file_recall(index, "Jakob", "Rehberg")
    scene = _build_scene(
        battery_env, "scene", subject=_ROOT, documents={_SHEET_URL: _ROOT_SHEET},
        alias_surnames={("Anna", "Brauer"): ["Kessler"]},
        notes_by_spelling={("Jakob", "Rehberg"): [_SEED_NOTE.format(fact_id=rec["fact_id"])]},
    )
    sidecar = store_path_for_index(index)
    store = VerdictStore.for_index(index)
    store.record_recall_person(given="Anna", surname="Kessler", comment="alias fixture")
    store.record_recall_person(given="Wilhelm", surname="Gruneberg", comment="root fixture")
    store.record_recall_person(given="Jakob", surname="", comment="one-part fixture")
    _post_run_log(scene, index, sidecar, "search_log_20261013_093000.txt",
                  searched=["Jakob Rehberg"], mtime_offset=600.0)
    _forward_stamp(index, 1200.0)
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    console = audit.print_audit_report(report)
    for token in _NAME_TOKENS:
        assert token not in console.casefold(), f"console leaked '{token}'"
    assert "Directly searched" not in console
    assert "fixture" not in console.casefold()
    # the class names and the P-keys carry the surface
    assert "P1" in console and "P2" in console
    assert audit.VERDICT_PRESENT_UNDER_RELATED_IDENTITY in console
    assert audit.VERDICT_SEED_RAN_SEARCHED_BARE in console


def test_zero_network_guarantee_no_request_imports_anywhere():
    """The script's import surface names no request-issuing path (the
    grep pin from T01, restated as a battery assertion)."""
    source = Path(audit.__file__).resolve().read_text(encoding="utf-8")
    network_modules = ("requests", "urllib", "urllib3", "http.client", "httplib",
                       "socket", "aiohttp", "httpx")
    for line in source.splitlines():
        stripped = line.strip()
        if not (stripped.startswith("import ") or stripped.startswith("from ")):
            continue
        for module in network_modules:
            assert not re.match(
                rf"(import|from)\s+{re.escape(module)}\b", stripped
            ), f"network module {module} imported: {stripped}"


# ---------------------------------------------------------------------------
# 4. Malformed-sidecar degrade (M013's precedent)
# ---------------------------------------------------------------------------


def test_malformed_sidecar_one_aggregate_note_valid_rows_serve(battery_env):
    """Malformed lines and records without a fact_id count into ONE
    aggregate note each, valid rows serve unchanged, nothing echoed per
    line."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    _file_recall(index, "Jakob", "Ahrensfeld")
    with open(sidecar, "a", encoding="utf-8") as fh:
        fh.write("NOT VALID JSON\n")
        fh.write(json.dumps({"verdict": "missing", "comment": "no fact id here"}) + "\n")
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    assert [p["filed_surname"] for p in report["persons"]] == ["Ahrensfeld"], (
        "the valid recall must serve unchanged"
    )
    note_kinds = {n.get("kind"): n for n in report["notes"]}
    assert note_kinds.get("malformed-sidecar-lines", {}).get("count") == 1
    assert note_kinds.get("sidecar-records-without-fact-id", {}).get("count") == 1
    assert report["sidecar"]["malformed_lines"] == 1
    assert report["sidecar"]["records_without_fact_id"] == 1


def test_sidecar_line_without_recorded_at_never_guesses_the_trace(battery_env):
    """A hand-shaped recall line whose recorded_at carries no parseable
    timestamp: the trace stamps the recall-seeding stage not-evaluable
    with an explicit reason instead of ordering against a guess."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    sidecar = store_path_for_index(index)
    with open(sidecar, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "schema_version": 1, "fact_id": "battery/no-recorded-at",
            "verdict": "missing", "recall_kind": "person",
            "given": "Jakob", "surname": "Quirlbach",
            "comment": "battery fixture",
        }) + "\n")
    report = audit.run_audit(index, additions_path=battery_env / "absent.txt",
                             cache_dir=None, write_report=False)
    person = _person_for(report, "Quirlbach")
    stage = person["stages"]["recall_seeding"]
    assert stage["status"] == "not-evaluable"
    assert "no parseable recorded_at" in stage["evidence"][0]["reason"]


# ---------------------------------------------------------------------------
# 2b. The S03 verify-present checklist (M014/S03 T01)
# ---------------------------------------------------------------------------


def _verify_row(report: dict, given: str) -> dict:
    for row in report["persons"]:
        if row["filed_given"] == given:
            return row
    raise AssertionError(f"{given} missing from the verify report's rows")


def test_verify_present_recovers_present_persons_and_keeps_misses_open(battery_env):
    """The full named population (sidecar recalls + additions) gets rows:
    a present-with-facts person is recovered with provenance, stamp and
    graph evidence; an absent person stays fix-insufficient with the
    no-post-filing-run loop reading; an additions miss keeps the
    operator-addition reading. Read-only, name-free console, distinct
    report file."""
    scene = _build_scene(
        battery_env, "scene", subject=_ROOT, documents={_SHEET_URL: _ROOT_SHEET},
        review_graphs_dir=battery_env / "scene" / "GruneWoltdamm_Wilhelm_review_graphs",
        linked_ids="component",
    )
    index = _index_path(scene)
    VerdictStore.for_index(index).record_recall_person(
        given="Heinrich", surname="Gruneberg", comment="battery: in the export with facts",
    )
    VerdictStore.for_index(index).record_recall_person(
        given="Karl", surname="Stumpp", comment="battery: absent from the export",
    )
    additions = battery_env / "additions.txt"
    additions.write_text("Otto Rehberg\n", encoding="utf-8")
    out_dir = battery_env / "verify_out"
    out_dir.mkdir()
    before = _tree_snapshot(scene)
    report = audit.run_verify_present(index, additions_path=additions, output_dir=out_dir)
    after = _tree_snapshot(scene)
    assert before == after, "the export dir changed across the checklist run"
    assert tuple(sorted(os.listdir(out_dir))) == (
        "GruneWoltdamm_Wilhelm_presence_missing_audit.json",
    ), f"the checklist wrote more than its own report: {sorted(os.listdir(out_dir))}"
    assert report["report_path"].endswith("_presence_missing_audit.json")
    assert report["mode"] == "verify-present"
    assert report["runtime"]["zero_requests_by_construction"] is True
    assert report["runtime"]["cache_consulted"] is False
    heinrich = _verify_row(report, "Heinrich")
    assert heinrich["verdict"] == "recovered"
    checks = heinrich["checks"]
    assert checks["index-present"]["outcome"] == "exact-present"
    assert checks["facts-cite-held-text"]["status"] == "pass"
    assert checks["facts-cite-held-text"]["evidence"]["cited-checked"] > 0
    assert checks["linked-gedcom"]["status"] == "pass"
    assert checks["linked-gedcom"]["evidence"]["stamp"] is True
    assert checks["family-graph"]["status"] == "pass"
    assert (scene / "GruneWoltdamm_Wilhelm_review_graphs"
            / checks["family-graph"]["evidence"]["file"]).is_file()
    assert heinrich["loop_reading"] == "not-needed (person present in the fresh export)"
    karl = _verify_row(report, "Karl")
    assert karl["verdict"] == "fix-insufficient"
    assert karl["checks"]["index-present"]["outcome"] == "absent"
    assert karl["loop_reading"] == "no-post-filing-run"
    for name in ("facts-cite-held-text", "linked-gedcom", "family-graph"):
        assert karl["checks"][name]["status"] == "not-evaluable"
    otto = _verify_row(report, "Otto")
    assert otto["verdict"] == "fix-insufficient"
    assert otto["loop_reading"] == "not-applicable (operator addition)"
    assert report["counts"]["verdicts"] == {"fix-insufficient": 2, "recovered": 1}
    console = audit.print_verify_report(report)
    for token in ("Stumpp", "Gruneberg", "Brauer", "Rehberg", "Heinrich", "Karl", "Otto"):
        assert token not in console


def test_verify_present_r036_bites_on_falsified_evidence_text(battery_env):
    """A fact whose evidence_text is not a verbatim substring of the held
    stored text fails the facts check (the R-snip semantics as a checklist
    row), and presence alone does not recover the person."""
    scene = _build_scene(
        battery_env, "scene", subject=_ROOT, documents={_SHEET_URL: _ROOT_SHEET},
        review_graphs_dir=battery_env / "scene" / "GruneWoltdamm_Wilhelm_review_graphs",
        linked_ids="component",
    )
    index = _index_path(scene)
    index_json = json.loads(index.read_text(encoding="utf-8"))
    wife = next(e for e in index_json["people"] if e["primary_given"] == "Anna")
    wife["facts"][0]["evidence_text"] = "battery: fabricated evidence text"
    index.write_text(json.dumps(index_json, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                     encoding="utf-8")
    VerdictStore.for_index(index).record_recall_person(
        given="Anna", surname="Brauer", comment="battery: falsified citation",
    )
    report = audit.run_verify_present(index, additions_path=battery_env / "absent.txt")
    row = _verify_row(report, "Anna")
    assert row["checks"]["index-present"]["status"] == "pass"
    facts = row["checks"]["facts-cite-held-text"]
    assert facts["status"] == "fail"
    assert [v["reason"] for v in facts["evidence"]["violations"]] == ["evidence-not-in-stored-text"]
    assert row["verdict"] == "fix-insufficient"


def test_verify_present_stamp_and_graph_honesty_bite(battery_env):
    """A component member stamped false, a member missing the stamp, and
    a render-failed graph entry each fail their check; the untouched
    stamp still lands."""
    scene = _build_scene(
        battery_env, "scene", subject=_ROOT, documents={_SHEET_URL: _ROOT_SHEET},
        review_graphs_dir=battery_env / "scene" / "GruneWoltdamm_Wilhelm_review_graphs",
        linked_ids="component",
    )
    index = _index_path(scene)
    index_json = json.loads(index.read_text(encoding="utf-8"))
    wife = next(e for e in index_json["people"] if e["primary_given"] == "Anna")
    child = next(e for e in index_json["people"] if e["primary_given"] == "Heinrich")
    wife["linked_gedcom"] = False  # a component member stamped out of the GEDCOM
    wife["graph"] = {"file": None, "reason": "render-failed"}
    child.pop("linked_gedcom")
    index.write_text(json.dumps(index_json, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                     encoding="utf-8")
    store = VerdictStore.for_index(index)
    store.record_recall_person(given="Anna", surname="Brauer", comment="battery: stamp and graph")
    store.record_recall_person(given="Heinrich", surname="Gruneberg", comment="battery: stamp dropped")
    report = audit.run_verify_present(index, additions_path=battery_env / "absent.txt")
    wife_row = _verify_row(report, "Anna")
    assert wife_row["checks"]["linked-gedcom"]["status"] == "fail"
    stamp_reason = wife_row["checks"]["linked-gedcom"]["evidence"]["reason"]
    assert "connected component" in stamp_reason and "false" in stamp_reason
    assert wife_row["checks"]["family-graph"]["status"] == "fail"
    assert wife_row["checks"]["facts-cite-held-text"]["status"] == "pass"
    assert wife_row["verdict"] == "fix-insufficient"
    child_row = _verify_row(report, "Heinrich")
    assert child_row["checks"]["linked-gedcom"]["status"] == "fail"
    assert child_row["verdict"] == "fix-insufficient"


def test_verify_present_review_only_export_stamps_honest_absence(battery_env):
    """A review-only export (no linked_gedcom stamps, no graphs dir) never
    fails its absent-by-construction checks: the stamp check is
    not-applicable and the graph check not-evaluable, and a present person
    is still recovered."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    VerdictStore.for_index(index).record_recall_person(
        given="Heinrich", surname="Gruneberg", comment="battery: present in a review-only export",
    )
    report = audit.run_verify_present(index, additions_path=battery_env / "absent.txt")
    row = _verify_row(report, "Heinrich")
    assert row["verdict"] == "recovered"
    assert row["checks"]["linked-gedcom"]["status"] == "not-applicable"
    assert row["checks"]["family-graph"]["status"] == "not-evaluable"
    assert report["linked_gedcom"]["stamps_present"] is False


def test_verify_present_component_ambiguity_never_guesses_membership(battery_env):
    """When the subject's canonical key matches zero or several index
    persons, the component cannot be rooted: the membership sub-check
    degrades to not-evaluable (recorded, never guessed -- INV-03's shape)
    and a present person with an honest stamp still passes."""
    from scripts.audit_missing_people import ExportPersonView

    view_a = ExportPersonView(
        person_id="p0001", key=("Wilhelm", "Gruneberg"),
        given_spellings=frozenset({"wilhelm"}), surname_spellings=frozenset({"gruneberg"}),
        has_content=True, facts=[], notes=[], warnings=[],
    )
    view_b = ExportPersonView(
        person_id="p0002", key=("Wilhelm", "Gruneberg"),
        given_spellings=frozenset({"wilhelm"}), surname_spellings=frozenset({"gruneberg"}),
        has_content=True, facts=[], notes=[], warnings=[],
    )
    by_key_two = {("Wilhelm", "Gruneberg"): [view_a, view_b]}
    component, reason = audit._subject_component_ids(None, ("Wilhelm", "Gruneberg"), by_key_two)
    assert component is None
    assert "2 index persons" in reason and "not evaluable" in reason
    by_key_none: dict = {}
    component, reason = audit._subject_component_ids(None, ("Wilhelm", "Gruneberg"), by_key_none)
    assert component is None
    assert "0 index persons" in reason
    # A stamped member of an evaluable component passes; membership never
    # fires on a not-evaluable component.
    stamped_true = {"id": "p0001", "linked_gedcom": True}
    check = audit._check_linked_gedcom(stamped_true, {"p0001"}, True)
    assert check["status"] == "pass"
    check = audit._check_linked_gedcom(stamped_true, None, True)
    assert check["status"] == "pass"
    assert check["evidence"]["component_evaluable"] is False


def test_verify_present_staleness_recorded_not_hidden(battery_env):
    """A run log postdating the export that wrote no review index is
    recorded as staleness evidence on the verify report and its console,
    never silently ignored."""
    scene = _build_scene(battery_env, "scene", subject=_ROOT,
                         documents={_SHEET_URL: _ROOT_SHEET})
    index = _index_path(scene)
    VerdictStore.for_index(index).record_recall_person(
        given="Heinrich", surname="Gruneberg", comment="battery: present",
    )
    index_json = json.loads(index.read_text(encoding="utf-8"))
    index.write_text(json.dumps(index_json, ensure_ascii=False, sort_keys=True) + "\n",
                     encoding="utf-8")
    _post_run_log(scene, index, store_path_for_index(index),
                  "search_log_20261012_120000.txt", searched=[],
                  mtime_offset=1800.0, write_line=False)
    report = audit.run_verify_present(index, additions_path=battery_env / "absent.txt")
    assert report["staleness"]["verdict"] == audit.VERDICT_STALE_EXPORT
    assert any("wrote no review index" in reason for reason in report["staleness"]["reasons"])
    assert "staleness:" in audit.print_verify_report(report)
    # The recovered verdict itself is unchanged: staleness is evidence,
    # not a verdict override (the re-export runner's own log assertion is
    # the fresh-export proof the operator cites).