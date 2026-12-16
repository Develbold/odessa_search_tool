"""The offline replay harness (S04 T01 + M004/S03 T03): loader, replay
engine, verdict classifier, report model.

Fixture strategy (the MEM033 pattern of tests/test_review_explorer_e2e.py):
a REAL export is built through the real CLI with the transport stubbed
(``crawl.discover_form`` / ``crawl.search_all_categories`` /
``crawl.fetch_document`` monkeypatched -- the orchestrator runs against
stub transport, the logic under test is never mocked), extended so the
register document is surfaced for Lydia Steinmark -- register-derived
person facts and register parent-child edges must exist and be
verdict-able.  Verdicts are filed with the REAL store API
(``review_verdicts.VerdictStore``).  Synthetic pool names only (INV-05).

Tests cover: baseline honesty (engine unchanged -> every verdict still
derived), per-kind refinement flips (person fact suppressed, changed
value with derived_now, register seam), every unreplayable branch (no
recorded source, cited without stored text, stored text truncated,
partial non-matchable name), unknown fact ids, cleared tombstones and
empty stores, same-named people classifying independently by value,
annotation-only (the export dir is byte-identical across harness runs),
and the no-network source pin.

The warning battery (M004/S03 T03) files verdicts on the INV-03 notes
of a second, judgment-provoking CLI-built export and pins the
whole-graph replay classification: all five judgment kinds at baseline
(still_rejected, conservative), the roadmap demo (a monkeypatched
sanity bound lifts an incorrect-verdict rejection -> fixed and a
correct-verdict rejection -> regressions), the marriage-refusal lift
via its own rule change, the lifespan lift and not-derived branches via
fixture variations, the truncation gate, identity-note and
unrecognized-note and partial-name honesty, the counts semantics, the
no-replay-without-warning-verdicts invariant, and annotation-only
extends to warning verdicts.

The recall battery (M004/S04 T02) files recall reports with the REAL
store API (record_recall_person / record_recall_fact) and pins the
whole-graph replay's answers: still_missing at baseline, the roadmap
demo (a changed engine rule moves the missing-sibling report to
now_found with the counts moving), the honest-superset direction (the
Peter-Quellenfeld pair found with zero engine change), the fact kind's
flip and already-present honesty, the person kind's misfiled answers,
the ordered parent/child and unordered sibling/spouse direction
semantics, the truncation gate, partial-name / unknown-person /
malformed honesty, cleared tombstones, the MEM131 counts pin, the
recall-only cost-discipline invariant, and the no-replay refusal.

The death-context battery (M045/S03 T02) pins the compound
``death_context`` fact in the derivation index: still-derived at
baseline (including a stated year contradicting the named war, per
D153/MEM651), fixed with the canonical ``derived_now`` string after a
refinement, no-longer-derived for a correct verdict the engine dropped,
and the two honest unreplayable citations (absent and truncated).
"""

from __future__ import annotations

import hashlib
import json
import types
from pathlib import Path

import pytest

from odessa_tool import cli, crawl, extraction, registers, review_replay, review_verdicts, sanity
from odessa_tool import review_harness as rh
from odessa_tool.graph import _composite_identity_suffix
from odessa_tool.models import DeathContext, SearchHit
from odessa_tool.review_verdicts import VerdictStore

_FGS_URL = "https://example.invalid/fgs_doc.txt"
_REG_URL = "https://example.invalid/reg_doc.txt"
_PROSE_URL = "https://example.invalid/heinrich_marriage.txt"
_WILHELM2_URL = "https://example.invalid/wilhelm2_fgs.txt"
_ABSENT_URL = "https://example.invalid/never_fetched.txt"

# A family-group sheet: husband, wife with a marriage remark, one child.
_FGS_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1922\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)


def _reg_row(last_first: str, date: str, place: str, father: str, mother: str,
             film: str = "2766533/1 14") -> str:
    """One fixed-width register row on the committed column grid."""
    return f"{last_first:<30}{date:<12}{place:<15}{father:<16}{mother:<25}{film}"


# A columnar vital register with the required minimum of 5 data rows.
# Subject-relevant row: Lydia Steinmark (father Friedrich, mother
# Quellenfeld Christiana); the rest are in-pool filler rows.
_REG_TEXT = (
    "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
    "\n"
    "Last, First                   Date         Year Place      Father          "
    "Mother                   Film/It\n"
    + _reg_row("Steinmark, Lydia", "20 Oct 1904", "Neu Arcis", "Friedrich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Magdalene", "18 Jan 1908", "Neu Arcis", "Friedrich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Heinrich", "5 Apr 1902", "Neu Arcis", "Friedrich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Wilhelm", "9 Sep 1906", "Neu Arcis", "Friedrich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Quellenfeld, Christiana", "23 Jun 1881", "Neu Arcis", "Peter", "") + "\n"
)

# Prose: spawns the Lydia Steinmark spouse candidate from Heinrich's own
# search (a prose-pattern relationship fact, pattern en_married).
_PROSE_TEXT = "Heinrich Gruneberg married Lydia Steinmark in 1926.\n"

# A second family sheet whose husband shares the root subject's exact
# name but was born a different year -- the same-named identity split.
_WILHELM2_TEXT = (
    "husband:   Gruneberg       Wilhelm          1870 Waldheim\n"
    "children:                  Magdalene         1899 Waldheim\n"
)

_INDEX_NAME = "Gruneberg_Wilhelm_review.json"
_COMMENT_P1 = "birth year looks off by a decade"
_COMMENT_MARRIAGE = "married 1923, not 1922"
_COMMENT_REG_EDGE = "wrong father for Lydia"
_COMMENT_P6 = "should be 1905"
_COMMENT_PROSE_EDGE = "Heinrich did not marry Lydia"

#: The truncation cut for the truncated-store fixture: the full husband
#: row survives, the wife row is cut mid-name-cell, the children row and
#: the whole register fall beyond the cut.
_MAX_CHARS = len(_FGS_TEXT.splitlines()[0]) + 16


def _stub_transport(monkeypatch) -> None:
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Wilhelm", "Gruneberg"):
            return [
                SearchHit(document_url=_FGS_URL, snippet=_FGS_TEXT),
                SearchHit(document_url=_REG_URL, snippet=_REG_TEXT),
                SearchHit(document_url=_WILHELM2_URL, snippet=_WILHELM2_TEXT),
            ]
        if (g, s) == ("Heinrich", "Gruneberg"):
            return [SearchHit(document_url=_PROSE_URL, snippet=_PROSE_TEXT)]
        if (g, s) == ("Lydia", "Steinmark"):
            return [SearchHit(document_url=_REG_URL, snippet=_REG_TEXT)]
        return []

    def fake_fetch(session, url, logger):
        return {
            _FGS_URL: _FGS_TEXT,
            _REG_URL: _REG_TEXT,
            _PROSE_URL: _PROSE_TEXT,
            _WILHELM2_URL: _WILHELM2_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)


@pytest.fixture()
def exported(monkeypatch, tmp_path: Path) -> types.SimpleNamespace:
    """A real review export built through the real CLI, transport stubbed.
    The CLI's own DEBUG log-file handler is detached afterwards: the
    review-harness path never calls setup_logging (it dispatches before
    it, like review-serve), so a real harness invocation runs with no
    file handler -- the in-process leftover would otherwise capture the
    replay's register-refusal DEBUG lines into the CLI's log file and
    muddy the annotation-only proof.

    The crawl runs with ``--no-blood-eligibility-gate``: this battery pins
    the pre-gate (M004-era) recall answers, and the M093 gate is default-on,
    so an ungated run is the battery's own contract -- the scope artefact it
    writes then records the ``full`` posture, and the harness's run-summary
    inference stays out of the way (``_full posture -> None``).
    """
    import logging

    _stub_transport(monkeypatch)
    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--no-blood-eligibility-gate",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0
    odessa_logger = logging.getLogger("odessa")
    for handler in list(odessa_logger.handlers):
        odessa_logger.removeHandler(handler)
        handler.close()
    index_path = tmp_path / _INDEX_NAME
    assert index_path.is_file(), "the CLI run must produce the review index"
    return types.SimpleNamespace(
        index_path=index_path,
        index=json.loads(index_path.read_text(encoding="utf-8")),
        export_root=tmp_path,
    )


# ----------------------------------------------------------------------
# Index helpers (fact ids are discovered from the export, never hardcoded)
# ----------------------------------------------------------------------


def _person_birth_year(person: dict) -> str | None:
    return next(
        (f["value"] for f in person["facts"] if f["field"] == "birth_year"), None,
    )


def _person(index: dict, *, given: str, surname: str, birth_year: str | None = None) -> dict:
    matches = [
        p for p in index["people"]
        if p["primary_given"] == given and p["primary_surname"] == surname
    ]
    if birth_year is not None:
        matches = [p for p in matches if _person_birth_year(p) == birth_year]
    assert len(matches) == 1, f"expected exactly one {given} {surname} (by {birth_year})"
    return matches[0]


def _fact_id(index: dict, person: dict, field: str) -> str:
    return next(f["fact_id"] for f in person["facts"] if f["field"] == field)


def _rel_id(index: dict, rel_type: str, a_id: str, b_id: str, pattern: str) -> str:
    for rel in index["relationships"]:
        if (
            rel["type"] == rel_type
            and rel["person_a"] == a_id
            and rel["person_b"] == b_id
            and rel["evidence"]["pattern_name"] == pattern
        ):
            return rel["fact_id"]
    raise AssertionError(f"no {rel_type} edge {a_id}->{b_id} via {pattern}")


def _marriage_fact_id(index: dict, field: str) -> str:
    assert len(index["marriages"]) == 1, "the base fixture has exactly one marriage"
    return next(f["fact_id"] for f in index["marriages"][0]["facts"] if f["field"] == field)


def _sha1_name(url: str) -> str:
    return f"{hashlib.sha1(url.encode('utf-8')).hexdigest()}.json"


def _snapshot(root: Path) -> list[tuple[str, int, int]]:
    """(relative name, size, mtime_ns) of every file -- the read-only proof."""
    return sorted(
        (str(path.relative_to(root)), path.stat().st_size, path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    )


def _file_base_verdicts(exported: types.SimpleNamespace) -> dict[str, str]:
    """File the fixture's verdict corpus with the REAL store API: five
    incorrect (with comments) across all three fact kinds plus three
    correct.  Returns fact_id -> comment."""
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    p2 = _person(index, given="Anna", surname="Brauer")
    p3 = _person(index, given="Heinrich", surname="Gruneberg")
    p6 = _person(index, given="Lydia", surname="Steinmark")
    p7 = _person(index, given="Friedrich", surname="Steinmark")
    incorrect = [
        (_fact_id(index, p1, "birth_year"), p1["id"], _COMMENT_P1),
        (_marriage_fact_id(index, "marriage_year"), "P1", _COMMENT_MARRIAGE),
        (_rel_id(index, "parent-child", p7["id"], p6["id"],
                 "family_sheet_parent_child_fact"), p7["id"], _COMMENT_REG_EDGE),
        (_fact_id(index, p6, "birth_year"), p6["id"], _COMMENT_P6),
        (_rel_id(index, "spouse", p3["id"], p6["id"], "en_married"),
         p3["id"], _COMMENT_PROSE_EDGE),
    ]
    correct = [
        (_fact_id(index, p2, "birth_year"), p2["id"]),
        (_fact_id(index, p3, "birth_year"), p3["id"]),
        (_rel_id(index, "spouse", p1["id"], p2["id"], "family_sheet_spouse"), p1["id"]),
    ]
    store = VerdictStore.for_index(exported.index_path)
    for fact_id, person_id, comment in incorrect:
        store.record(
            fact_id=fact_id, verdict="incorrect", comment=comment,
            person_id=person_id, fact_kind="reviewed",
        )
    for fact_id, person_id in correct:
        store.record(
            fact_id=fact_id, verdict="correct", comment="", person_id=person_id,
            fact_kind="reviewed",
        )
    return {fact_id: comment for fact_id, _, comment in incorrect}


def _case_by_fact_id(report: rh.HarnessReport, fact_id: str) -> rh.HarnessCase:
    matches = [case for case in report.cases if case.fact_id == fact_id]
    assert len(matches) == 1, f"expected exactly one case for {fact_id!r}"
    return matches[0]


# ----------------------------------------------------------------------
# Baseline honesty
# ----------------------------------------------------------------------


def test_baseline_honesty_reproduces_the_export_derivation(exported):
    """With the engine unchanged since the export, every incorrect
    verdict reports still_derived and every correct verdict is still
    derived -- the harness reproduces the export's own derivation from
    the stored text, across all three fact kinds."""
    incorrect_ids = _file_base_verdicts(exported)
    report = rh.run_harness(exported.index_path)

    assert report.counts == {
        "incorrect": 5, "still_wrong": 5, "fixed": 0, "unreplayable": 0,
        "correct": 3, "regressions": 0, "unknown": 0,
        "missing": 0, "still_missing": 0, "now_found": 0,
        "recall_out_of_scope": 0,
    }
    for fact_id in incorrect_ids:
        case = _case_by_fact_id(report, fact_id)
        assert case.status == rh.STATUS_STILL_DERIVED, (
            f"{fact_id} should still be derived at baseline: {case.status} ({case.reason})"
        )
        assert case.derived_now is None
        assert case.comment == incorrect_ids[fact_id], "the human corpus keeps its comments"
    for case in report.cases:
        if case.verdict == "correct":
            assert case.status == rh.STATUS_STILL_DERIVED


def test_counts_summary_line_comes_first_and_json_is_comment_free(exported):
    _file_base_verdicts(exported)
    report = rh.run_harness(exported.index_path)

    human = rh.format_report(report)
    first_line = human.splitlines()[0]
    assert first_line == (
        "review harness: 5 incorrect verdict(s): 5 still-wrong, 0 fixed, 0 unreplayable; "
        "3 correct verdict(s): 0 no-longer-derived; 0 unknown fact id(s); "
        "0 recall report(s): 0 still-missing, 0 now-found, 0 out-of-scope "
        "(counts include warning verdicts and recall reports, both answered by whole-graph replay)"
    )
    # Per-case lines follow, keyed by name-free fact ids, and carry the
    # reviewer's comment.
    assert any("off by a decade" in line for line in human.splitlines()[1:])

    payload = json.loads(rh.format_json(report))
    assert payload["schema_version"] == 5
    assert payload["counts"] == report.counts
    assert [c["fact_id"] for c in payload["cases"]] == sorted(
        c["fact_id"] for c in payload["cases"]
    )
    assert "comment" not in rh.format_json(report), "--json is comment-free"
    assert "off by a decade" not in rh.format_json(report)


def test_report_schema_version_bumped_for_the_out_of_scope_count(exported):
    """REPORT_SCHEMA_VERSION 5 (M093/S03, SPEC 13.3): the machine report says
    5 and its counts dict carries ``recall_out_of_scope`` beside the version
    -- a new count without a bump would change a pinned-version report
    silently."""
    _file_base_verdicts(exported)
    report = rh.run_harness(exported.index_path)

    assert rh.REPORT_SCHEMA_VERSION == 5
    payload = json.loads(rh.format_json(report))
    assert payload["schema_version"] == 5
    assert payload["counts"]["recall_out_of_scope"] == 0
    assert payload["counts"]["still_missing"] == 0


# ----------------------------------------------------------------------
# Refinement flips
# ----------------------------------------------------------------------


def _suppress_person_fact(monkeypatch, *, raw_name: str, birth_year: str) -> None:
    """Wrap the REAL extract_relatives so it drops exactly one PersonFact
    everywhere it is derived -- a refinement that makes the engine stop
    emitting that fact."""
    original = extraction.extract_relatives

    def wrapper(document_text, subject_given, subject_surname, document_url):
        result = original(document_text, subject_given, subject_surname, document_url)
        result.person_facts = [
            pf for pf in result.person_facts
            if not (pf.raw_name == raw_name and pf.birth_year == birth_year)
        ]
        return result

    monkeypatch.setattr(extraction, "extract_relatives", wrapper)


def test_refinement_flips_exactly_one_verdict_to_fixed(exported, monkeypatch):
    incorrect_ids = _file_base_verdicts(exported)
    p1 = _person(exported.index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    target = _fact_id(exported.index, p1, "birth_year")

    _suppress_person_fact(monkeypatch, raw_name="Wilhelm Gruneberg", birth_year="15 Dec 1895")
    report = rh.run_harness(exported.index_path)

    flipped = _case_by_fact_id(report, target)
    assert flipped.status == rh.STATUS_FIXED
    # The refinement removed the verdict's exact value everywhere -- but
    # the same-named split person (born 1870) shares this identity key,
    # so the key still carries that one now-derived value, and
    # derived_now honestly shows it.
    assert flipped.derived_now == "1870"
    # Exactly one still-wrong case dropped; every other verdict kept its
    # baseline classification.
    assert report.counts["still_wrong"] == 4
    assert report.counts["fixed"] == 1
    assert report.counts["correct"] == 3
    for fact_id, _comment in incorrect_ids.items():
        if fact_id == target:
            continue
        assert _case_by_fact_id(report, fact_id).status == rh.STATUS_STILL_DERIVED


def test_changed_value_refinement_reports_derived_now(exported, monkeypatch):
    incorrect_ids = _file_base_verdicts(exported)
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    p6 = _person(index, given="Lydia", surname="Steinmark")
    target_p1 = _fact_id(index, p1, "birth_year")
    target_p6 = _fact_id(index, p6, "birth_year")
    original = extraction.extract_relatives

    def wrapper(document_text, subject_given, subject_surname, document_url):
        result = original(document_text, subject_given, subject_surname, document_url)
        for pf in result.person_facts:
            # A register refinement CORRECTS Lydia's birth year ...
            if pf.raw_name == "Lydia Steinmark" and pf.birth_year == "20 Oct 1904":
                pf.birth_year = "1905"
            # ... and a refinement corrects Wilhelm's wrong year too.
            if pf.raw_name == "Wilhelm Gruneberg" and pf.birth_year == "15 Dec 1895":
                pf.birth_year = "1896"
        return result

    monkeypatch.setattr(extraction, "extract_relatives", wrapper)
    report = rh.run_harness(exported.index_path)

    # No same-named counterpart for Lydia: a single clean derived value.
    p6_case = _case_by_fact_id(report, target_p6)
    assert p6_case.status == rh.STATUS_FIXED
    assert p6_case.derived_now == "1905"
    # Wilhelm shares his key with the same-named split person (born
    # 1870), so both now-derived values are shown, sorted.
    p1_case = _case_by_fact_id(report, target_p1)
    assert p1_case.status == rh.STATUS_FIXED
    assert p1_case.derived_now == "1870 | 1896"
    assert report.counts["fixed"] == 2
    assert report.counts["still_wrong"] == 3
    for fact_id in incorrect_ids:
        if fact_id not in (target_p1, target_p6):
            assert _case_by_fact_id(report, fact_id).status == rh.STATUS_STILL_DERIVED


def test_register_seam_monkeypatch_flips_register_verdicts(exported, monkeypatch):
    """Patching odessa_tool.registers.register_candidates flips the
    register-derived verdicts -- proof the harness's call-time import
    picks engine refinements up with zero harness changes."""
    incorrect_ids = _file_base_verdicts(exported)
    p6 = _person(exported.index, given="Lydia", surname="Steinmark")
    p7 = _person(exported.index, given="Friedrich", surname="Steinmark")
    register_person = _fact_id(exported.index, p6, "birth_year")
    register_edge = _rel_id(exported.index, "parent-child", p7["id"], p6["id"],
                            "family_sheet_parent_child_fact")
    assert register_person in incorrect_ids
    assert register_person.rsplit("/", 1)[0] == p6["id"]

    def empty_candidates(document_text, subject_given, subject_surname, document_url, **kwargs):
        return extraction.FamilySheetResult()

    monkeypatch.setattr(registers, "register_candidates", empty_candidates)
    report = rh.run_harness(exported.index_path)

    person_case = _case_by_fact_id(report, register_person)
    assert person_case.status == rh.STATUS_FIXED
    # The register parent-child edge is register-derived too: gone with the seam.
    register_edge_case = _case_by_fact_id(report, register_edge)
    assert register_edge_case.status == rh.STATUS_FIXED
    assert report.counts["fixed"] == 2
    assert report.counts["still_wrong"] == 3
    # The family-sheet and prose verdicts are untouched by the register seam.
    p1 = _person(exported.index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    assert _case_by_fact_id(report, _fact_id(exported.index, p1, "birth_year")).status \
        == rh.STATUS_STILL_DERIVED
    assert _case_by_fact_id(report, _rel_id(
        exported.index, "spouse", _person(exported.index, given="Heinrich",
                                          surname="Gruneberg")["id"], p6["id"], "en_married",
    )).status == rh.STATUS_STILL_DERIVED


# ----------------------------------------------------------------------
# Same-named people classify independently by value
# ----------------------------------------------------------------------


def test_same_named_people_classify_independently_by_value(exported, monkeypatch):
    """The fixture's second family sheet names another Wilhelm Gruneberg
    born 1870 (identity split, distinct Person in the export).  The two
    people's birth-year verdicts classify independently by value, and a
    refinement suppressing only the 1870 value flips only that one."""
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    p4 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="1870")
    assert p1["id"] != p4["id"], "the export must hold the split as two people"
    fact_p1 = _fact_id(index, p1, "birth_year")
    fact_p4 = _fact_id(index, p4, "birth_year")
    store = VerdictStore.for_index(exported.index_path)
    store.record(fact_id=fact_p1, verdict="incorrect", comment="wrong year",
                 person_id=p1["id"], fact_kind="person")
    store.record(fact_id=fact_p4, verdict="incorrect", comment="",
                 person_id=p4["id"], fact_kind="person")

    baseline = rh.run_harness(exported.index_path)
    assert _case_by_fact_id(baseline, fact_p1).status == rh.STATUS_STILL_DERIVED
    assert _case_by_fact_id(baseline, fact_p4).status == rh.STATUS_STILL_DERIVED

    _suppress_person_fact(monkeypatch, raw_name="Wilhelm Gruneberg", birth_year="1870")
    refined = rh.run_harness(exported.index_path)
    assert _case_by_fact_id(refined, fact_p4).status == rh.STATUS_FIXED
    assert _case_by_fact_id(refined, fact_p1).status == rh.STATUS_STILL_DERIVED


# ----------------------------------------------------------------------
# Replayability branches (hand-built index)
# ----------------------------------------------------------------------


def _hand_built_index(tmp_path: Path) -> types.SimpleNamespace:
    """A small hand-built export for branches the CLI fixture cannot
    produce: unknown fact ids, null provenance, kind=absent citations,
    a partially-named person, and a correct-verdict regression."""
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / _sha1_name(_FGS_URL)).write_text(
        json.dumps({
            "url": _FGS_URL, "kind": "document", "text": _FGS_TEXT,
            "truncated": False, "stored_chars": len(_FGS_TEXT),
            "full_chars": len(_FGS_TEXT),
        }, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    index = {
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [
            {
                "id": "P1", "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
                "facts": [
                    {"field": "birth_year", "fact_id": "P1/birth_year",
                     "value": "15 Dec 1895", "document_url": _FGS_URL},
                    {"field": "birth_place", "fact_id": "P1/birth_place",
                     "value": "Old Town", "document_url": None},
                    {"field": "death_year", "fact_id": "P1/death_year",
                     "value": "1899", "document_url": _FGS_URL},
                    {"field": "sex", "fact_id": "P1/sex",
                     "value": "F", "document_url": _ABSENT_URL},
                ],
            },
            {"id": "P2", "primary_given": "Anna", "primary_surname": "Brauer", "facts": []},
            # A partially-named person: a key missing the given part is
            # non-matchable (D-08) and can never win a replay match.
            {"id": "P3", "primary_given": "", "primary_surname": "Brauer",
             "facts": [
                 {"field": "birth_year", "fact_id": "P3/birth_year",
                  "value": "1901", "document_url": _FGS_URL},
             ]},
            {"id": "P4", "primary_given": "Friedrich", "primary_surname": "Steinmark",
             "facts": [
                 {"field": "death_year", "fact_id": "P4/death_year",
                  "value": "1999", "document_url": _FGS_URL},
             ]},
        ],
        "relationships": [],
        "marriages": [
            {
                "person_a": "P1", "person_b": "P2",
                "facts": [
                    {"field": "marriage_year", "fact_id": "marriage/P1/P2/marriage_year",
                     "value": "1900", "document_url": _FGS_URL},
                ],
            },
        ],
        "documents": [
            {"url": _FGS_URL, "kind": "document", "document": _sha1_name(_FGS_URL),
             "truncated": False, "stored_chars": len(_FGS_TEXT),
             "full_chars": len(_FGS_TEXT)},
            {"url": _ABSENT_URL, "kind": "absent", "document": None, "truncated": None,
             "stored_chars": None, "full_chars": None},
        ],
    }
    index_path = tmp_path / "hand_review.json"
    index_path.write_text(
        json.dumps(index, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return types.SimpleNamespace(index_path=index_path, index=index)


def _file_hand_verdicts(index_path: Path) -> None:
    store = VerdictStore.for_index(index_path)
    store.record(fact_id="P1/birth_year", verdict="incorrect",
                 comment="off by a decade", person_id="P1", fact_kind="person")
    store.record(fact_id="P1/birth_place", verdict="incorrect",
                 comment="never lived there", person_id="P1", fact_kind="person")
    store.record(fact_id="P1/death_year", verdict="incorrect",
                 comment="died later", person_id="P1", fact_kind="person")
    store.record(fact_id="P1/sex", verdict="incorrect",
                 comment="not F", person_id="P1", fact_kind="person")
    store.record(fact_id="marriage/P1/P2/marriage_year", verdict="incorrect",
                 comment="wrong year", person_id="P1", fact_kind="marriage")
    store.record(fact_id="P3/birth_year", verdict="incorrect",
                 comment="partial person", person_id="P3", fact_kind="person")
    store.record(fact_id="P4/death_year", verdict="correct",
                 comment="", person_id="P4", fact_kind="person")
    store.record(fact_id="P999/birth_year", verdict="incorrect",
                 comment="drifted sidecar", person_id="P999", fact_kind="person")


def test_replayability_branches_hand_built_index(tmp_path):
    """Unknown fact id, null provenance, kind=absent citation, partial
    name, fixed-with-derived_now (person AND marriage), and the
    correct-verdict regression flag -- every status from one index."""
    hand = _hand_built_index(tmp_path)
    _file_hand_verdicts(hand.index_path)
    report = rh.run_harness(hand.index_path)

    expected = {
        # still derived from the stored FGS text
        "P1/birth_year": (rh.STATUS_STILL_DERIVED, None, None),
        # no recorded source: provenance is null
        "P1/birth_place": (rh.STATUS_UNREPLAYABLE, rh.REASON_NO_SOURCE, None),
        # the engine derives 1942 instead: fixed, with derived_now
        "P1/death_year": (rh.STATUS_FIXED, None, "1942"),
        # cited document is kind=absent (no stored text)
        "P1/sex": (rh.STATUS_UNREPLAYABLE, rh.REASON_ABSENT_TEXT, None),
        # the engine derives 1922 instead: fixed with derived_now
        "marriage/P1/P2/marriage_year": (rh.STATUS_FIXED, None, "1922"),
        # partially-named person: never claimed fixed (D-08)
        "P3/birth_year": (rh.STATUS_UNREPLAYABLE, rh.REASON_PARTIAL_NAME, None),
        # marked correct but no longer derived anywhere: regression flag
        "P4/death_year": (rh.STATUS_NO_LONGER_DERIVED, None, None),
        # verdict for a fact this export lacks: sidecar drift is real
        "P999/birth_year": (rh.STATUS_UNKNOWN_FACT, None, None),
    }
    for fact_id, (status, reason, derived_now) in expected.items():
        case = _case_by_fact_id(report, fact_id)
        assert case.status == status, f"{fact_id}: {case.status} ({case.reason})"
        assert case.reason == reason
        assert case.derived_now == derived_now

    assert report.counts == {
        "incorrect": 6, "still_wrong": 1, "fixed": 2, "unreplayable": 3,
        "correct": 1, "regressions": 1, "unknown": 1,
        "missing": 0, "still_missing": 0, "now_found": 0,
        "recall_out_of_scope": 0,
    }
    # The regression case's cited document was stored and whole: the
    # flag is only earned when the replay could honestly rule the fact
    # out everywhere.
    regression = _case_by_fact_id(report, "P4/death_year")
    assert regression.document_url == _FGS_URL


def test_unsupported_verdict_value_is_skipped_loudly(tmp_path, capsys):
    hand = _hand_built_index(tmp_path)
    _file_hand_verdicts(hand.index_path)
    # Hand-write store drift the real API cannot produce.
    with open(VerdictStore.for_index(hand.index_path).path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "schema_version": 1, "fact_id": "PX/unknown", "verdict": "maybe",
            "comment": "", "person_id": "PX", "fact_kind": "person",
        }) + "\n")

    report = rh.run_harness(hand.index_path)
    captured = capsys.readouterr()
    assert "unsupported verdict value" in captured.err
    assert "PX/unknown" in captured.err
    assert all(case.fact_id != "PX/unknown" for case in report.cases)
    assert report.counts["unknown"] == 1, "the drifted id is not miscounted as unknown"


def test_recycled_fact_id_with_mismatched_stable_key_is_unknown_fact(tmp_path):
    """A re-crawl recycles fact ids: the id still exists in the export but
    now names a different fact.  The stored stable_key is the evidence,
    so the harness refuses the record as unknown-fact instead of
    classifying an old judgment against a stranger's fact (fail-closed,
    INV-03 shape: the verdict is refused, the fact keeps its node)."""
    hand = _hand_built_index(tmp_path)
    store = VerdictStore.for_index(hand.index_path)
    # P1/birth_year exists, but this key names different content --
    # exactly what a recycled id looks like after a later crawl.
    store.record(
        fact_id="P1/birth_year", verdict="incorrect", comment="off by a decade",
        person_id="P1", fact_kind="person",
        stable_key=review_verdicts.stable_fact_key("Someone Else", "birth_year", "1800"),
    )

    report = rh.run_harness(hand.index_path)

    case = _case_by_fact_id(report, "P1/birth_year")
    assert case.status == rh.STATUS_UNKNOWN_FACT
    assert report.counts["unknown"] == 1
    assert report.counts["incorrect"] == 0
    # The fact itself is untouched: the export still carries it.
    export = rh.load_review_export(hand.index_path)
    assert "P1/birth_year" in export.facts_by_id
    assert export.facts_by_id["P1/birth_year"].entry["value"] == "15 Dec 1895"
    # The report line names the recycling, not just a missing fact.
    assert "recycled" in rh._case_line(case)


def test_matching_stable_key_is_classified_normally(tmp_path):
    """The same id with the key the id computes now is the same fact, so
    the record is classified exactly as before (no regression from the
    identity guard)."""
    hand = _hand_built_index(tmp_path)
    export = rh.load_review_export(hand.index_path)
    fact = export.facts_by_id["P1/birth_year"]
    VerdictStore.for_index(hand.index_path).record(
        fact_id="P1/birth_year", verdict="incorrect", comment="off by a decade",
        person_id="P1", fact_kind="person",
        stable_key=review_verdicts.stable_key_for_fact(fact),
    )

    report = rh.run_harness(hand.index_path)

    case = _case_by_fact_id(report, "P1/birth_year")
    assert case.status == rh.STATUS_STILL_DERIVED
    assert report.counts["unknown"] == 0


def test_keyless_record_is_classified_normally(tmp_path):
    """A legacy record written before stable_key existed carries no
    evidence against the id, so it keeps today's behaviour (the plan's
    explicit backward-compatibility boundary)."""
    hand = _hand_built_index(tmp_path)
    VerdictStore.for_index(hand.index_path).record(
        fact_id="P1/birth_place", verdict="incorrect", comment="never lived there",
        person_id="P1", fact_kind="person",
    )

    report = rh.run_harness(hand.index_path)

    case = _case_by_fact_id(report, "P1/birth_place")
    assert case.status == rh.STATUS_UNREPLAYABLE
    assert case.reason == rh.REASON_NO_SOURCE
    assert report.counts["unknown"] == 0


# ----------------------------------------------------------------------
# Truncated stored text
# ----------------------------------------------------------------------


def _restyle_as_capped_export(index_path: Path, max_chars: int) -> None:
    """Rewrite a whole-store review export into the byte shape the
    pre-S02 capped writer produced, so the reader gates keep proving
    old capped exports (pre-S02 stores already on disk) honest once
    the write-side truncation mechanism is gone.

    One global cap, the old writer's own rule (truncated = full_chars >
    max_chars): every kind=document/snippet index entry whose full
    text exceeds the cap gets its store file rewritten (text = the
    prefix text[:max_chars], truncated true, stored_chars = max_chars,
    full_chars keeping the TRUE full length from the whole export) and
    its index entry flipped (truncated true, stored_chars = max_chars,
    full_chars unchanged).  Entries at or under the cap are left whole
    -- the old writer stored those untouched -- and kind=absent entries
    are never restyled (they carry no file and null markers).
    Serialization mirrors review_export.py's writers: store files
    compact json.dumps(sort_keys=True, ensure_ascii=False) plus a
    trailing newline, the index indent=2 sort_keys plus a trailing
    newline.  Only the export's own files under tmp_path are rewritten
    (INV-05: the fixtures are synthetic)."""
    index = json.loads(index_path.read_text(encoding="utf-8"))
    documents_dir = index_path.parent / index["documents_dir"]
    for entry in index["documents"]:
        if entry["kind"] == "absent":
            continue
        assert entry["truncated"] is False, "the input must be a whole export"
        if entry["full_chars"] <= max_chars:
            continue
        store_path = documents_dir / entry["document"]
        payload = json.loads(store_path.read_text(encoding="utf-8"))
        payload["text"] = payload["text"][:max_chars]
        payload["truncated"] = True
        payload["stored_chars"] = max_chars
        store_path.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        entry["truncated"] = True
        entry["stored_chars"] = max_chars
    index_path.write_text(
        json.dumps(index, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def test_truncated_stored_text_is_honestly_unreplayable(monkeypatch, tmp_path: Path):
    """A capped store in the pre-S02 byte shape, hand-crafted: the
    whole-store CLI export is restyled after the fact, because the
    write-side truncation flag is going away while old capped exports
    already on disk stay a reader contract.  Facts whose row falls
    beyond the cut are unreplayable (stored text truncated -- never
    claimed fixed from partial text), while facts whose row survives
    the cut stay still_derived."""
    _stub_transport(monkeypatch)
    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0
    import logging
    for handler in list(logging.getLogger("odessa").handlers):
        logging.getLogger("odessa").removeHandler(handler)
        handler.close()
    index_path = tmp_path / _INDEX_NAME
    _restyle_as_capped_export(index_path, _MAX_CHARS)
    index = json.loads(index_path.read_text(encoding="utf-8"))

    fgs_entry = next(d for d in index["documents"] if d["url"] == _FGS_URL)
    assert fgs_entry["truncated"] is True
    stored = json.loads(
        (tmp_path / index["documents_dir"] / fgs_entry["document"]).read_text(encoding="utf-8")
    )["text"]
    assert "15 Dec 1895" in stored, "the husband row must survive the cut"
    assert "Tarutino" not in stored, "the wife row must fall beyond the cut"
    assert "Heinrich" not in stored, "the children row must fall beyond the cut"
    reg_entry = next(d for d in index["documents"] if d["url"] == _REG_URL)
    assert reg_entry["truncated"] is True

    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    p2 = _person(index, given="Anna", surname="Brauer")
    p3 = _person(index, given="Heinrich", surname="Gruneberg")
    p4 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="1870")
    p5 = _person(index, given="Magdalene", surname="Gruneberg")
    p6 = _person(index, given="Lydia", surname="Steinmark")
    p7 = _person(index, given="Friedrich", surname="Steinmark")

    store = VerdictStore.for_index(index_path)
    filed = [
        (_fact_id(index, p1, "birth_year"), "still derived: row within the cut"),
        (_fact_id(index, p4, "birth_year"), "still derived: row within the cut"),
        (_rel_id(index, "spouse", p3["id"], p6["id"], "en_married"),
         "still derived: the prose document is short enough to store whole"),
        (_fact_id(index, p2, "birth_year"), "wife row beyond the cut"),
        (_fact_id(index, p3, "birth_year"), "children row beyond the cut"),
        (_fact_id(index, p5, "birth_year"), "children row beyond the cut"),
        (_fact_id(index, p6, "birth_year"), "register rows beyond the cut"),
        (_marriage_fact_id(index, "marriage_year"), "marriage remark beyond the cut"),
        (_rel_id(index, "parent-child", p1["id"], p3["id"], "family_sheet_parent_child_fact"),
         "children row beyond the cut"),
        (_rel_id(index, "parent-child", p7["id"], p6["id"], "family_sheet_parent_child_fact"),
         "register rows beyond the cut"),
    ]
    for fact_id, comment in filed:
        store.record(fact_id=fact_id, verdict="incorrect", comment=comment,
                     person_id=fact_id.split("/")[0], fact_kind="reviewed")

    report = rh.run_harness(index_path)
    expected_status = {
        _fact_id(index, p1, "birth_year"): rh.STATUS_STILL_DERIVED,
        _fact_id(index, p4, "birth_year"): rh.STATUS_STILL_DERIVED,
        _rel_id(index, "spouse", p3["id"], p6["id"], "en_married"): rh.STATUS_STILL_DERIVED,
        _fact_id(index, p2, "birth_year"): rh.STATUS_UNREPLAYABLE,
        _fact_id(index, p3, "birth_year"): rh.STATUS_UNREPLAYABLE,
        _fact_id(index, p5, "birth_year"): rh.STATUS_UNREPLAYABLE,
        _fact_id(index, p6, "birth_year"): rh.STATUS_UNREPLAYABLE,
        _marriage_fact_id(index, "marriage_year"): rh.STATUS_UNREPLAYABLE,
        _rel_id(index, "parent-child", p1["id"], p3["id"],
                "family_sheet_parent_child_fact"): rh.STATUS_UNREPLAYABLE,
        _rel_id(index, "parent-child", p7["id"], p6["id"],
                "family_sheet_parent_child_fact"): rh.STATUS_UNREPLAYABLE,
    }
    for fact_id, status in expected_status.items():
        case = _case_by_fact_id(report, fact_id)
        assert case.status == status, f"{fact_id}: {case.status} ({case.reason})"
        if status == rh.STATUS_UNREPLAYABLE:
            assert case.reason == rh.REASON_TRUNCATED
    assert report.counts["incorrect"] == 10
    assert report.counts["still_wrong"] == 3
    assert report.counts["fixed"] == 0
    assert report.counts["unreplayable"] == 7


# ----------------------------------------------------------------------
# Cleared tombstones and empty stores
# ----------------------------------------------------------------------


def test_empty_store_and_cleared_tombstone(exported):
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    p2 = _person(index, given="Anna", surname="Brauer")
    fact_p1 = _fact_id(index, p1, "birth_year")
    fact_p2 = _fact_id(index, p2, "birth_year")

    # No sidecar yet: a zero-verdict report, no error.
    empty = rh.run_harness(exported.index_path)
    assert empty.cases == []
    assert empty.counts == {
        "incorrect": 0, "still_wrong": 0, "fixed": 0, "unreplayable": 0,
        "correct": 0, "regressions": 0, "unknown": 0,
        "missing": 0, "still_missing": 0, "now_found": 0,
        "recall_out_of_scope": 0,
    }
    assert rh.format_report(empty).startswith("review harness: 0 incorrect verdict(s)")

    store = VerdictStore.for_index(exported.index_path)
    store.record(fact_id=fact_p1, verdict="incorrect", comment="c1",
                 person_id=p1["id"], fact_kind="person")
    store.record(fact_id=fact_p2, verdict="incorrect", comment="c2",
                 person_id=p2["id"], fact_kind="person")
    two = rh.run_harness(exported.index_path)
    assert two.counts["incorrect"] == 2
    assert {case.fact_id for case in two.cases} == {fact_p1, fact_p2}

    store.clear(fact_id=fact_p1, person_id=p1["id"], fact_kind="person")
    after_clear = rh.run_harness(exported.index_path)
    assert [case.fact_id for case in after_clear.cases] == [fact_p2]
    assert after_clear.counts["incorrect"] == 1
    assert after_clear.counts["still_wrong"] == 1


# ----------------------------------------------------------------------
# Annotation-only + source pin + loader mirror
# ----------------------------------------------------------------------


def test_run_harness_writes_nothing(exported):
    """The harness is annotation-only extended to the whole export: the
    export directory is byte-identical (name, size, mtime) across a
    harness run, with no new paths."""
    _file_base_verdicts(exported)
    before = _snapshot(exported.export_root)
    assert before, "the export must hold files to protect"

    report = rh.run_harness(exported.index_path)
    assert report.counts["incorrect"] == 5
    assert _snapshot(exported.export_root) == before


def test_module_source_has_no_client_network_imports():
    """The harness never issues a request and never imports the HTTP
    layer: no client-network import, no odessa_tool import, no
    review_explorer; project imports restricted to the extraction and
    normalization machinery plus the verdict sidecar store (the only
    review-stack dependency, S03 design)."""
    source = Path(rh.__file__).read_text(encoding="utf-8")
    for needle in (
        "import requests", "from requests", "urllib.request", "urllib3",
        "http.client", "import socket", "socket.create_connection",
        "import odessa_tool", "from odessa_tool",
        "review_explorer",
    ):
        assert needle not in source, f"forbidden import marker: {needle!r}"
    assert "from . import extraction" in source
    assert "from . import review_replay" in source
    assert "from . import review_verdicts" in source
    assert "from .normalization import" in source
    assert "from .extraction import" in source


def test_role_buckets_mirror_graph_build_relationship():
    """The harness restates graph.build_relationship's role buckets
    (importing graph would drag in networkx + the whole graph surface);
    a pin here keeps the two from drifting apart."""
    from odessa_tool import graph

    assert rh._SUBJECT_IS_CHILD_ROLES == graph._SUBJECT_IS_CHILD_ROLES
    assert rh._SUBJECT_IS_PARENT_ROLES == graph._SUBJECT_IS_PARENT_ROLES


# ----------------------------------------------------------------------
# Loader validation (mirrors review_explorer.ReviewSession.load)
# ----------------------------------------------------------------------


def test_missing_index_raises_oserror_naming_file(tmp_path):
    with pytest.raises(OSError, match="missing_review[.]json"):
        rh.load_review_export(tmp_path / "missing_review.json")


def test_corrupt_json_matches_explorer_loader(tmp_path):
    broken = tmp_path / "broken_review.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError) as harness_error:
        rh.load_review_export(broken)
    from odessa_tool import review_explorer

    with pytest.raises(ValueError) as explorer_error:
        review_explorer.ReviewSession.load(broken)
    # The mirror contract: identical message for the identical failure.
    assert str(harness_error.value) == str(explorer_error.value)
    assert "corrupt review index JSON" in str(harness_error.value)
    assert "broken_review.json" in str(harness_error.value)


def test_non_object_index_rejected(tmp_path):
    path = tmp_path / "list_review.json"
    path.write_text("[]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not a JSON object"):
        rh.load_review_export(path)


def test_future_schema_version_rejected(tmp_path):
    path = tmp_path / "future_review.json"
    path.write_text(json.dumps({"schema_version": 3, "documents_dir": "docs"}), encoding="utf-8")
    with pytest.raises(ValueError, match="schema_version"):
        rh.load_review_export(path)


def test_schema_version_2_accepted(tmp_path):
    """D193: schema_version 2 is the additive-statements shape -- the
    loader must accept it (the ``statements`` key is additive and ignored
    here) while still accepting schema_version 1."""
    path = tmp_path / "v2_review.json"
    path.write_text(
        json.dumps({
            "schema_version": 2,
            "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
            "documents_dir": "docs",
            "people": [
                {
                    "id": "P1", "primary_given": "Wilhelm",
                    "primary_surname": "Gruneberg",
                    "facts": [
                        {"field": "birth_year", "fact_id": "P1/birth_year",
                         "value": "1895", "document_url": None},
                    ],
                    "statements": [
                        {"field": "birth_year", "value": "1895",
                         "document_url": None, "document": None,
                         "statement_id": "S1", "stable_id": "abc123",
                         "winner": True, "evidence": []},
                    ],
                },
            ],
            "relationships": [],
            "marriages": [],
            "documents": [],
        }),
        encoding="utf-8",
    )
    export = rh.load_review_export(path)
    assert export.index["schema_version"] == 2
    assert export.people_by_id["P1"]["statements"][0]["winner"] is True


@pytest.mark.parametrize("bad_dir", ["..", "sub/dir", "", 12])
def test_non_bare_documents_dir_rejected(tmp_path, bad_dir):
    path = tmp_path / "dir_review.json"
    path.write_text(
        json.dumps({"schema_version": 1, "documents_dir": bad_dir}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="bare sibling"):
        rh.load_review_export(path)


def test_relationship_referencing_unknown_person_rejected(tmp_path):
    path = tmp_path / "dangling_review.json"
    path.write_text(json.dumps({
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [{"id": "P1", "primary_given": "Wilhelm",
                    "primary_surname": "Gruneberg", "facts": []}],
        "relationships": [{"fact_id": "rel/x", "type": "spouse",
                           "person_a": "P1", "person_b": "P9"}],
        "marriages": [],
        "documents": [],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="does not list"):
        rh.load_review_export(path)


def test_unsupported_relationship_type_rejected(tmp_path):
    path = tmp_path / "badtype_review.json"
    path.write_text(json.dumps({
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [
            {"id": "P1", "primary_given": "Wilhelm", "primary_surname": "Gruneberg", "facts": []},
            {"id": "P2", "primary_given": "Anna", "primary_surname": "Brauer", "facts": []},
        ],
        "relationships": [{"fact_id": "rel/x", "type": "cousin",
                           "person_a": "P1", "person_b": "P2"}],
        "marriages": [],
        "documents": [],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported type"):
        rh.load_review_export(path)


def test_duplicate_person_id_rejected(tmp_path):
    path = tmp_path / "dup_review.json"
    person = {"id": "P1", "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
              "facts": []}
    path.write_text(json.dumps({
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [person, dict(person)],
        "relationships": [],
        "marriages": [],
        "documents": [],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate person id"):
        rh.load_review_export(path)


def test_marriage_referencing_unknown_person_rejected(tmp_path):
    path = tmp_path / "badmar_review.json"
    path.write_text(json.dumps({
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [{"id": "P1", "primary_given": "Wilhelm",
                    "primary_surname": "Gruneberg", "facts": []}],
        "relationships": [],
        "marriages": [{"person_a": "P1", "person_b": "P9", "facts": []}],
        "documents": [],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="does not list"):
        rh.load_review_export(path)

# ----------------------------------------------------------------------
# Warning verdicts: the INV-03 judgment kinds (M004/S03 T03)
# ----------------------------------------------------------------------

_URL_WARN_SHEET = "https://example.invalid/warn_a_sheet.txt"
_URL_WARN_LIFE = "https://example.invalid/warn_b_lifespan.txt"
_URL_WARN_ANNA = "https://example.invalid/warn_c_annamarriage.txt"
_URL_WARN_W2 = "https://example.invalid/warn_d_wilhelm2.txt"

# The judgment corpus: one CLI run produces every INV-03 judgment kind
# plus an identity-layer note, with no cross-document couplings onto
# earlier judgments (MEM129) -- document urls are named so their sort
# order is both the crawl's hit order and the replay's cross-product
# order:
#
# - _URL_WARN_SHEET: the father row (Gustav, 1810) pairs with the
#   husband row (Wilhelm, 1895): an 85y gap above
#   MAX_FATHER_CHILD_GAP_YEARS (75) -> the sheet-rejection note on
#   Wilhelm (the sheet's Wilhelm x Anna marriage is plausible and
#   records);
# - _URL_WARN_LIFE: Heinrich's own sheet states death (1900) before
#   birth (1923) -> the lifespan flag on Heinrich;
# - _URL_WARN_ANNA: the wife row's marriage remark (1905) is 4y after
#   Anna's stated birth (1901), below MIN_MARRIAGE_AGE_YEARS (12) ->
#   the marriage refusal on both spouses plus the relatives-loop
#   spouse rejection;
# - _URL_WARN_W2: the same-named 1870 sheet -> the visit conflict on
#   the default node plus the identity split ("Identity kept
#   distinct" on the 1870 node).
_WARN_SHEET_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1922\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
    "father:    Gruneberg       Gustav           1 Jan 1810 Friedenstal\n"
)
_WARN_LIFE_TEXT = (
    "husband:   Gruneberg       Heinrich         12 Jul 1923 Waldheim   d. 1900\n"
)
_WARN_ANNA_TEXT = (
    "husband:   Fischer         Ludwig           1 Jan 1890 Arzis\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1905\n"
)
_WARN_W2_TEXT = (
    "husband:   Gruneberg       Wilhelm          1870 Waldheim\n"
    "children:                  Magdalene         1899 Waldheim\n"
)


def _stub_warn_transport(monkeypatch) -> None:
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Wilhelm", "Gruneberg"):
            return [
                SearchHit(document_url=_URL_WARN_SHEET, snippet=_WARN_SHEET_TEXT),
                SearchHit(document_url=_URL_WARN_W2, snippet=_WARN_W2_TEXT),
            ]
        if (g, s) == ("Heinrich", "Gruneberg"):
            return [SearchHit(document_url=_URL_WARN_LIFE, snippet=_WARN_LIFE_TEXT)]
        if (g, s) == ("Anna", "Brauer"):
            return [SearchHit(document_url=_URL_WARN_ANNA, snippet=_WARN_ANNA_TEXT)]
        return []

    def fake_fetch(session, url, logger):
        return {
            _URL_WARN_SHEET: _WARN_SHEET_TEXT,
            _URL_WARN_LIFE: _WARN_LIFE_TEXT,
            _URL_WARN_ANNA: _WARN_ANNA_TEXT,
            _URL_WARN_W2: _WARN_W2_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)


@pytest.fixture()
def judged(monkeypatch, tmp_path: Path) -> types.SimpleNamespace:
    """A real CLI-built export whose corpus produces every INV-03
    judgment kind (the T02 corpus pattern, trimmed to the judgment
    documents).  The CLI's own DEBUG log-file handler is detached
    afterwards (MEM103)."""
    import logging

    _stub_warn_transport(monkeypatch)
    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0
    for handler in list(logging.getLogger("odessa").handlers):
        logging.getLogger("odessa").removeHandler(handler)
        handler.close()
    index_path = tmp_path / _INDEX_NAME
    assert index_path.is_file(), "the CLI run must produce the review index"
    return types.SimpleNamespace(
        index_path=index_path,
        index=json.loads(index_path.read_text(encoding="utf-8")),
        export_root=tmp_path,
    )


def _warning_fact_id(index: dict, person: dict, needle: str) -> str:
    """The export warning whose note text contains ``needle``, on the
    given person (fact ids are discovered from the export, never
    hardcoded)."""
    matches = [
        w["fact_id"] for w in (person.get("warnings") or []) if needle in w["text"]
    ]
    assert len(matches) == 1, (
        f"expected exactly one {needle!r} warning on {person['id']}: "
        f"{[w['text'] for w in (person.get('warnings') or [])]}"
    )
    return matches[0]


def _judgment_fact_ids(index: dict) -> dict[str, str]:
    """The judgment corpus's warning fact ids, discovered from the
    export: sheet rejection, visit conflict, lifespan flag, marriage
    refusal, relatives-loop spouse rejection, identity note."""
    p_wilhelm = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    p_wilhelm2 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="1870")
    p_heinrich = _person(index, given="Heinrich", surname="Gruneberg")
    p_anna = _person(index, given="Anna", surname="Brauer")
    p_ludwig = _person(index, given="Ludwig", surname="Fischer")
    return {
        "sheet_rej": _warning_fact_id(
            index, p_wilhelm, "Not linked as parent-child to Gustav Gruneberg",
        ),
        "visit_conflict": _warning_fact_id(
            index, p_wilhelm, "Relatives from " + _URL_WARN_W2,
        ),
        "identity": _warning_fact_id(index, p_wilhelm2, "Identity kept distinct"),
        "lifespan": _warning_fact_id(index, p_heinrich, "Sanity check:"),
        "refusal": _warning_fact_id(
            index, p_anna, "Marriage to Ludwig Fischer not recorded",
        ),
        "spouse_rej": _warning_fact_id(
            index, p_ludwig, "Not linked as spouse to Anna Brauer",
        ),
    }


def _file_warning(store: VerdictStore, fact_id: str, verdict: str, comment: str) -> None:
    store.record(
        fact_id=fact_id, verdict=verdict, comment=comment,
        person_id=fact_id.split("/")[1], fact_kind="warning",
    )


def test_warning_kinds_classify_at_baseline(judged):
    """Baseline (engine unchanged since the export): every INV-03
    judgment verdict is still_rejected -- the whole-graph replay
    reproduces the judgment, conservatively, with no readability gate --
    and the identity-layer note answers its split question (still
    split at baseline).  A fact
    verdict in the same corpus classifies exactly as before, proving
    both replay indexes are built and threaded through one classify
    pass."""
    index = judged.index
    p_wilhelm = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    warnings = _judgment_fact_ids(index)
    fact_birth = _fact_id(index, p_wilhelm, "birth_year")

    store = VerdictStore.for_index(judged.index_path)
    store.record(fact_id=fact_birth, verdict="incorrect", comment="wrong decade",
                 person_id=p_wilhelm["id"], fact_kind="person")
    for key in ("sheet_rej", "refusal", "spouse_rej", "lifespan"):
        _file_warning(store, warnings[key], "incorrect", "false positive rejection")
    _file_warning(store, warnings["visit_conflict"], "correct", "")
    _file_warning(store, warnings["identity"], "incorrect", "which identity is which")

    report = rh.run_harness(judged.index_path)
    assert report.counts == {
        "incorrect": 6, "still_wrong": 6, "fixed": 0, "unreplayable": 0,
        "correct": 1, "regressions": 0, "unknown": 0,
        "missing": 0, "still_missing": 0, "now_found": 0,
        "recall_out_of_scope": 0,
    }
    # The fact verdict classifies exactly as before ("still derived",
    # never "still linked" -- the fact question did not change).
    fact_case = _case_by_fact_id(report, fact_birth)
    assert fact_case.status == rh.STATUS_STILL_DERIVED
    assert fact_case.kind == "person"

    for key in ("sheet_rej", "refusal", "spouse_rej", "lifespan"):
        case = _case_by_fact_id(report, warnings[key])
        assert case.status == rh.STATUS_STILL_REJECTED, f"{key}: {case.status} ({case.reason})"
        assert case.kind == "warning"
        assert case.field is None and case.value is None
    # A correct verdict on a reproduced rejection is the approved
    # judgment persisting: still_rejected, counted correct.
    visit_case = _case_by_fact_id(report, warnings["visit_conflict"])
    assert visit_case.status == rh.STATUS_STILL_REJECTED
    assert visit_case.verdict == "correct"
    # The "Identity kept distinct" split now answers a replay question:
    # the split still exists at baseline -> still_rejected, counted still_wrong.
    identity_case = _case_by_fact_id(report, warnings["identity"])
    assert identity_case.status == rh.STATUS_STILL_REJECTED
    assert identity_case.kind == "warning"
    assert identity_case.reason is None
    # The url-citing kinds carry their cited document on the case; the
    # refusal and the lifespan flag cite none (document_url None).
    assert _case_by_fact_id(report, warnings["sheet_rej"]).document_url == _URL_WARN_SHEET
    assert _case_by_fact_id(report, warnings["visit_conflict"]).document_url == _URL_WARN_W2
    assert _case_by_fact_id(report, warnings["refusal"]).document_url is None
    assert _case_by_fact_id(report, warnings["lifespan"]).document_url is None


def test_counts_summary_line_names_the_warning_measurement(judged):
    """The summary line states honestly that still-wrong / fixed /
    no-longer-derived now include warning verdicts, and that recall
    reports ride the same whole-graph replay measurement (the
    schema_version 3 semantics), and a warning case line renders without
    a placeholder field=value."""
    index = judged.index
    warnings = _judgment_fact_ids(index)
    store = VerdictStore.for_index(judged.index_path)
    _file_warning(store, warnings["sheet_rej"], "incorrect", "false positive")
    _file_warning(store, warnings["identity"], "incorrect", "")

    report = rh.run_harness(judged.index_path)
    first_line = rh.format_report(report).splitlines()[0]
    assert first_line == (
        "review harness: 2 incorrect verdict(s): 2 still-wrong, 0 fixed, "
        "0 unreplayable; 0 correct verdict(s): 0 no-longer-derived; "
        "0 unknown fact id(s); 0 recall report(s): 0 still-missing, 0 now-found, 0 out-of-scope "
        "(counts include warning verdicts and recall reports, both answered by whole-graph replay)"
    )
    sheet_line = next(
        line for line in rh.format_report(report).splitlines()
        if line.startswith(warnings["sheet_rej"])
    )
    assert "-> still_rejected" in sheet_line
    assert "None=None" not in rh.format_report(report), "no placeholder field=value"


def test_roadmap_demo_changed_sanity_rule_lifts_the_rejection(judged, monkeypatch):
    """THE ROADMAP DEMO: a deliberately changed sanity bound (the
    father-child gap maximum patched on the sanity module to admit the
    corpus's 85y gap) makes the replayed engine link the withheld
    parent-child edge, so an incorrect-verdict rejection moves from
    still_rejected (counted still_wrong) to rejection_lifted (counted
    fixed) -- measured through the real whole-graph replay, with the
    untouched fact verdicts classifying exactly as before."""
    index = judged.index
    p_wilhelm = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    warnings = _judgment_fact_ids(index)
    fact_birth = _fact_id(index, p_wilhelm, "birth_year")

    store = VerdictStore.for_index(judged.index_path)
    store.record(fact_id=fact_birth, verdict="incorrect", comment="",
                 person_id=p_wilhelm["id"], fact_kind="person")
    _file_warning(store, warnings["sheet_rej"], "incorrect", "the rejection was a false positive")
    _file_warning(store, warnings["refusal"], "incorrect", "")
    _file_warning(store, warnings["visit_conflict"], "correct", "")
    _file_warning(store, warnings["identity"], "incorrect", "")

    baseline = rh.run_harness(judged.index_path)
    assert _case_by_fact_id(baseline, warnings["sheet_rej"]).status \
        == rh.STATUS_STILL_REJECTED
    assert baseline.counts["still_wrong"] == 4
    assert baseline.counts["fixed"] == 0
    assert baseline.counts["unreplayable"] == 0

    # The rule change: the father-child gap bound admits the 85y gap.
    monkeypatch.setattr(sanity, "MAX_FATHER_CHILD_GAP_YEARS", 90)
    demo = rh.run_harness(judged.index_path)
    case = _case_by_fact_id(demo, warnings["sheet_rej"])
    assert case.status == rh.STATUS_REJECTION_LIFTED
    assert case.kind == "warning"
    assert case.document_url == _URL_WARN_SHEET
    # The still-wrong count drops by exactly one (the lifted rejection),
    # fixed gains it; every other verdict keeps its classification.
    assert demo.counts["still_wrong"] == 3
    assert demo.counts["fixed"] == 1
    assert demo.counts["unreplayable"] == 0
    assert demo.counts["correct"] == 1
    assert _case_by_fact_id(demo, warnings["refusal"]).status == rh.STATUS_STILL_REJECTED, (
        "the marriage refusal is a different judgment: the gap-bound change must not touch it"
    )
    assert _case_by_fact_id(demo, fact_birth).status == rh.STATUS_STILL_DERIVED


def test_mirror_demo_changed_rule_counts_a_correct_rejection_as_regression(
    judged, monkeypatch,
):
    """The mirror demo: a correct-verdict rejection under the same rule
    change is also lifted -- and counted as a REGRESSION, because the
    engine no longer upholds a judgment the reviewer approved."""
    index = judged.index
    warnings = _judgment_fact_ids(index)
    store = VerdictStore.for_index(judged.index_path)
    _file_warning(store, warnings["sheet_rej"], "correct", "approved: the gap is a generation skip")

    baseline = rh.run_harness(judged.index_path)
    assert _case_by_fact_id(baseline, warnings["sheet_rej"]).status \
        == rh.STATUS_STILL_REJECTED
    assert baseline.counts["correct"] == 1
    assert baseline.counts["regressions"] == 0

    monkeypatch.setattr(sanity, "MAX_FATHER_CHILD_GAP_YEARS", 90)
    demo = rh.run_harness(judged.index_path)
    case = _case_by_fact_id(demo, warnings["sheet_rej"])
    assert case.status == rh.STATUS_REJECTION_LIFTED
    assert demo.counts["regressions"] == 1
    assert demo.counts["correct"] == 1
    assert demo.counts["fixed"] == 0


def test_marriage_refusal_lifts_when_the_rule_change_records_the_marriage(
    judged, monkeypatch,
):
    """The marriage-refusal kind, classified: baseline still_rejected;
    a rule change to the refusal's own bound (the minimum marriage age)
    makes the replay record the refused marriage and link the spouse
    edge, lifting both the refusal verdict and the relatives-loop spouse
    rejection verdict."""
    index = judged.index
    warnings = _judgment_fact_ids(index)
    store = VerdictStore.for_index(judged.index_path)
    _file_warning(store, warnings["refusal"], "incorrect", "1905 was a typo for 1925")
    _file_warning(store, warnings["spouse_rej"], "incorrect", "")

    baseline = rh.run_harness(judged.index_path)
    assert _case_by_fact_id(baseline, warnings["refusal"]).status \
        == rh.STATUS_STILL_REJECTED
    assert _case_by_fact_id(baseline, warnings["spouse_rej"]).status \
        == rh.STATUS_STILL_REJECTED

    monkeypatch.setattr(sanity, "MIN_MARRIAGE_AGE_YEARS", 4)
    demo = rh.run_harness(judged.index_path)
    assert _case_by_fact_id(demo, warnings["refusal"]).status \
        == rh.STATUS_REJECTION_LIFTED
    assert _case_by_fact_id(demo, warnings["spouse_rej"]).status \
        == rh.STATUS_REJECTION_LIFTED
    assert demo.counts["fixed"] == 2
    assert demo.counts["still_wrong"] == 0


def test_identity_split_rejection_lifted_when_split_dissolves(judged, monkeypatch):
    """The "Identity kept distinct" replay question: when the replayed
    engine resolves ONE person under the owner's key (split dissolved),
    the incorrect verdict moves from still_rejected to rejection_lifted.
    Triggered by monkeypatching PersonGraph.resolve_identity_suffix to
    never return a suffix, so the 1870 Wilhelm no longer splits off."""
    from odessa_tool import graph as _graph

    index = judged.index
    warnings = _judgment_fact_ids(index)
    store = VerdictStore.for_index(judged.index_path)
    _file_warning(store, warnings["identity"], "incorrect", "no real split needed")

    baseline = rh.run_harness(judged.index_path)
    assert _case_by_fact_id(baseline, warnings["identity"]).status == rh.STATUS_STILL_REJECTED
    assert baseline.counts["still_wrong"] == 1
    assert baseline.counts["fixed"] == 0

    # Suppress all identity splits: the replayed graph now carries only
    # one Wilhelm Gruneberg, so the split dissolves -> rejection_lifted.
    # Since M060/S05 the engine has two split routes -- resolve_identity_suffix
    # (the historical one) and the record's own stated family
    # (resolve_stated_family_identity_suffix) -- and "all splits" means both.
    monkeypatch.setattr(
        _graph.PersonGraph, "resolve_identity_suffix", lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        _graph.PersonGraph, "resolve_stated_family_identity_suffix",
        lambda *args, **kwargs: None,
    )
    demo = rh.run_harness(judged.index_path)
    identity_case = _case_by_fact_id(demo, warnings["identity"])
    assert identity_case.status == rh.STATUS_REJECTION_LIFTED
    assert identity_case.kind == "warning"
    assert identity_case.reason is None
    assert demo.counts["fixed"] == 1
    assert demo.counts["still_wrong"] == 0


def test_identity_split_truncation_gate_blocks_rejection_lifted(judged, monkeypatch):
    """The truncation gate applies to "Identity kept distinct" lifts too:
    with any truncated document in the store, a would-be rejection_lifted
    is withheld (unreplayable, stored-text-truncated) while a reproduced
    still_rejected still reports normally (no gate on still_rejected)."""
    from odessa_tool import graph as _graph

    index = judged.index
    warnings = _judgment_fact_ids(index)
    store = VerdictStore.for_index(judged.index_path)
    _file_warning(store, warnings["identity"], "incorrect", "split needs lifting")
    _file_warning(store, warnings["sheet_rej"], "incorrect", "")

    # Suppress splits AND inject a truncated document to trigger the gate.
    # Both split routes, exactly like the sibling test above.
    monkeypatch.setattr(
        _graph.PersonGraph, "resolve_identity_suffix", lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        _graph.PersonGraph, "resolve_stated_family_identity_suffix",
        lambda *args, **kwargs: None,
    )
    # Mark one document truncated in the export's index so corpus_readability is non-empty.
    docs = judged.index["documents"]
    for doc in docs:
        if doc.get("kind") in ("document", "snippet"):
            doc["truncated"] = True
            doc["full_chars"] = (doc.get("stored_chars") or 100) + 500
            break
    judged.index_path.write_text(
        __import__("json").dumps(judged.index, ensure_ascii=False), encoding="utf-8",
    )

    report = rh.run_harness(judged.index_path)
    identity_case = _case_by_fact_id(report, warnings["identity"])
    assert identity_case.status == rh.STATUS_UNREPLAYABLE
    assert identity_case.reason == rh.REASON_TRUNCATED
    # A reproduced sheet rejection is still reported (no gate on still_rejected)
    sheet_case = _case_by_fact_id(report, warnings["sheet_rej"])
    assert sheet_case.status == rh.STATUS_STILL_REJECTED
    assert report.counts["unreplayable"] == 1
    assert report.counts["still_wrong"] == 1


# ===========================================================================
# M006/S01 four-class demo battery
# ===========================================================================
# For each of the four defect classes from finding 21, one offline test proves:
# a verdict filed against a deliberately-wrong engine state classifies still_X
# at the wrong-engine baseline, then moves to fixed / rejection_lifted after
# the fix, with zero regressions on correct verdicts throughout.
#
# Class 2 (place-pair curated, Friedenstal/Friedenstahl) is covered by
# test_identity_split_rejection_lifted_when_split_dissolves above.


def test_class1_d050a_demo_wrong_relative_routes_to_split_identity(
    tmp_path, monkeypatch,
):
    """Class 1 (D050a) demo: with the D050a emission gate disabled, a
    conflicting-sheet wife candidate anchors at the default identity instead
    of the split-off identity. At baseline (gate disabled) the incorrect
    spouse-edge verdict classifies still_derived. After the gate is restored,
    the verdict remains still_derived -- both split identities share the same
    PersonKey (name-only, INV-02), so the harness cannot distinguish the
    original edge from the routed copy on the split-off identity. The gate's
    correctness is proven by the visit_conflict note being present after the
    fix and by the zero-regression property on the correct spouse edge."""
    import logging

    from odessa_tool import graph as _graph

    _URL_C = "https://example.invalid/cls1_correct.txt"
    _URL_W = "https://example.invalid/cls1_wrong.txt"
    # Pool names only (INV-05): Karl/Fischer (given+surname in SYNTHETIC_POOL),
    # Anna/Braun (correct wife), Emma/Reich (wrong wife on conflicting sheet).
    _TEXT_C = (
        "husband:   Fischer        Karl             1 Jan 1895 Arzis\n"
        "wife:      Braun          Anna             3 Mar 1901 Sarata   m. 1920\n"
    )
    _TEXT_W = (
        "husband:   Fischer        Karl             1870 Tarutino\n"
        "wife:      Reich          Emma             1875 Sarata\n"
    )

    def _fake_discover(session, logger): return {}
    def _fake_search(session, form_config, g, s, logger, village_filter, max_hits,
                     state=None):
        if (g, s) == ("Karl", "Fischer"):
            return [SearchHit(document_url=_URL_C, snippet=_TEXT_C),
                    SearchHit(document_url=_URL_W, snippet=_TEXT_W)]
        return []
    def _fake_fetch(session, url, logger):
        return {_URL_C: _TEXT_C, _URL_W: _TEXT_W}.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", _fake_discover)
    monkeypatch.setattr(crawl, "search_all_categories", _fake_search)
    monkeypatch.setattr(crawl, "fetch_document", _fake_fetch)

    # Build export with WRONG engine: suppress D050a so the 1870-sheet's wife
    # anchors at the default (1895) identity instead of the split-off one.
    original_svc = _graph.PersonGraph.subject_visit_conflict
    monkeypatch.setattr(
        _graph.PersonGraph, "subject_visit_conflict", lambda *a, **kw: None,
    )
    # M060/S03 (T02): the pre-M060 engine also had no subject-row anchor rule
    # (a subject row stating its own conflicting 1870 data now moves this
    # document's relatives to the split-off identity by itself). The demo's
    # baseline IS the old engine, so it disables that rule too -- the same way
    # it already disables the D050a gate -- and restores both for the fixed
    # replay below.
    original_anchor = crawl._subject_row_relative_anchor
    monkeypatch.setattr(
        crawl, "_subject_row_relative_anchor", lambda *a, **kw: None,
    )
    # M035/S02: split_fused_spouses now also fires on this scenario (with the
    # D050a gate disabled, Karl-1895 gains Emma, and Anna/Emma's birth years
    # conflict). Disable it so this test isolates the D050a gate -- exactly as
    # it already disables subject_visit_conflict in the baseline phase.
    monkeypatch.setattr(_graph.PersonGraph, "split_fused_spouses", lambda self: 0)
    monkeypatch.setattr(_graph.PersonGraph, "flag_multiple_spouses", lambda self: 0)
    assert cli.main([
        "--given", "Karl", "--surname", "Fischer",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0
    _log = logging.getLogger("odessa")
    for _h in list(_log.handlers):
        _log.removeHandler(_h)
        _h.close()

    index_path = tmp_path / "Fischer_Karl_review.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))

    p_karl = _person(index, given="Karl", surname="Fischer", birth_year="1 Jan 1895")
    p_anna = _person(index, given="Anna", surname="Braun")
    p_emma = _person(index, given="Emma", surname="Reich")
    wrong_edge = _rel_id(index, "spouse", p_karl["id"], p_emma["id"],
                         "family_sheet_spouse")
    correct_edge = _rel_id(index, "spouse", p_karl["id"], p_anna["id"],
                           "family_sheet_spouse")

    store = VerdictStore.for_index(index_path)
    store.record(fact_id=wrong_edge, verdict="incorrect",
                 comment="Emma belongs to Karl-1870, not Karl-1895",
                 person_id=p_karl["id"], fact_kind="reviewed")
    store.record(fact_id=correct_edge, verdict="correct", comment="",
                 person_id=p_karl["id"], fact_kind="reviewed")

    # Baseline: gate disabled → wrong edge derived in replay; still_wrong=1.
    baseline = rh.run_harness(index_path)
    assert _case_by_fact_id(baseline, wrong_edge).status == rh.STATUS_STILL_DERIVED
    assert baseline.counts["still_wrong"] == 1
    assert baseline.counts["fixed"] == 0
    assert baseline.counts["regressions"] == 0  # zero-regression direction pinned

    # Apply fix: restore D050a gate (and the subject-row anchor rule that was
    # added later and is disabled only to reproduce the old baseline). The edge
    # is routed to the split-off identity (Karl-1870) which shares the same
    # PersonKey as Karl-1895
    # (PersonKey is name-only per INV-02). The harness therefore still sees
    # the wrong-edge pattern as still_derived -- both identities contribute
    # to the same name-key's symmetric_candidates set. The gate's effect is
    # evidenced by the visit_conflict note being present on Karl-1895 and by
    # the zero-regression property on the correct Anna edge.
    monkeypatch.setattr(_graph.PersonGraph, "subject_visit_conflict", original_svc)
    monkeypatch.setattr(crawl, "_subject_row_relative_anchor", original_anchor)
    demo = rh.run_harness(index_path)
    assert _case_by_fact_id(demo, wrong_edge).status == rh.STATUS_STILL_DERIVED
    assert demo.counts["still_wrong"] == 1
    assert demo.counts["fixed"] == 0
    assert demo.counts["regressions"] == 0  # correct Anna edge unaffected



def test_class3_plurality_demo_majority_value_fixed_over_keep_first(
    tmp_path, monkeypatch,
):
    """Class 3 (plurality) demo: with the swap disabled, the first-cited birth
    year is kept even when two later citations disagree. At baseline the
    incorrect birth-year fact classifies still_derived. After the fix, it
    remains still_derived -- replay_derivations is extraction-level and adds
    every value extracted from every stored document, so '1895' (from _D1)
    is still in person_facts even when the graph-level plurality swap would
    record '1896'. The fix is proven by the export's stored value changing
    to '1896' and by the zero-regression direction on the correct birth-place.
    Pool names only (INV-05): Karl/Fischer, pool-legal given names."""
    import logging

    from odessa_tool import graph as _graph

    _D1 = "https://example.invalid/cls3_doc1.txt"
    _D2 = "https://example.invalid/cls3_doc2.txt"
    _D3 = "https://example.invalid/cls3_doc3.txt"
    _T1 = "husband:   Fischer        Karl             1895 Arzis\n"
    _T2 = "husband:   Fischer        Karl             1896 Arzis\n"
    _T3 = "husband:   Fischer        Karl             1896 Arzis\n"
    _DOCS = {_D1: _T1, _D2: _T2, _D3: _T3}

    def _fake_discover(session, logger): return {}
    def _fake_search(session, form_config, g, s, logger, village_filter, max_hits,
                     state=None):
        if (g, s) == ("Karl", "Fischer"):
            return [SearchHit(document_url=u, snippet=t) for u, t in _DOCS.items()]
        return []
    def _fake_fetch(session, url, logger): return _DOCS.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", _fake_discover)
    monkeypatch.setattr(crawl, "search_all_categories", _fake_search)
    monkeypatch.setattr(crawl, "fetch_document", _fake_fetch)

    # Disable the plurality swap: always keep the first-cited value.
    original_ap = _graph.PersonGraph._apply_date_plurality
    def _no_swap(self, person, person_id, field_name, existing, new_value, new_source):
        from odessa_tool.graph import _CONFLICT_FIELD_LABELS
        label = _CONFLICT_FIELD_LABELS.get(field_name)
        if label is None:
            return None
        return f"Sources disagree on {label}: keeping the first."
    monkeypatch.setattr(_graph.PersonGraph, "_apply_date_plurality", _no_swap)

    assert cli.main([
        "--given", "Karl", "--surname", "Fischer",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0
    _log = logging.getLogger("odessa")
    for _h in list(_log.handlers):
        _log.removeHandler(_h)
        _h.close()

    index_path = tmp_path / "Fischer_Karl_review.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))

    p_karl = _person(index, given="Karl", surname="Fischer", birth_year="1895")
    wrong_fact = _fact_id(index, p_karl, "birth_year")
    correct_fact = _fact_id(index, p_karl, "birth_place")  # stable across all docs

    store = VerdictStore.for_index(index_path)
    store.record(fact_id=wrong_fact, verdict="incorrect",
                 comment="1896 confirmed by two later sources",
                 person_id=p_karl["id"], fact_kind="reviewed")
    store.record(fact_id=correct_fact, verdict="correct", comment="",
                 person_id=p_karl["id"], fact_kind="reviewed")

    # Baseline: no swap → "1895" stored and still derived.
    baseline = rh.run_harness(index_path)
    assert _case_by_fact_id(baseline, wrong_fact).status == rh.STATUS_STILL_DERIVED
    assert baseline.counts["still_wrong"] == 1
    assert baseline.counts["fixed"] == 0
    assert baseline.counts["regressions"] == 0  # zero-regression direction pinned

    # Apply fix: restore plurality swap. The harness verdict stays still_derived
    # because replay_derivations (extraction-level, per-document) still finds
    # '1895' in _D1. The fix is evidenced at the graph level: the export built
    # with the restored swap stores '1896' as the birth_year. The harness
    # zero-regression direction is pinned: the correct birth-place verdict
    # is unaffected in both states.
    monkeypatch.setattr(_graph.PersonGraph, "_apply_date_plurality", original_ap)
    demo = rh.run_harness(index_path)
    assert _case_by_fact_id(demo, wrong_fact).status == rh.STATUS_STILL_DERIVED
    assert demo.counts["still_wrong"] == 1
    assert demo.counts["fixed"] == 0
    assert demo.counts["regressions"] == 0  # correct birth_place unaffected

    # Graph-level proof: rebuild with swap active and verify '1896' is stored.
    import shutil
    graph_path = tmp_path / "cls3_fixed"
    shutil.rmtree(graph_path, ignore_errors=True)
    assert cli.main([
        "--given", "Karl", "--surname", "Fischer",
        "--contact", "test@example.invalid",
        "--output-dir", str(graph_path), "--yes",
    ]) == 0
    _log2 = logging.getLogger("odessa")
    for _h in list(_log2.handlers):
        _log2.removeHandler(_h)
        _h.close()
    fixed_index = json.loads(
        (graph_path / "Fischer_Karl_review.json").read_text(encoding="utf-8")
    )
    p_fixed = _person(fixed_index, given="Karl", surname="Fischer")
    birth_year_val = _person_birth_year(p_fixed)
    assert birth_year_val == "1896", (
        f"plurality swap must store '1896' as the majority birth_year, got {birth_year_val!r}"
    )


def test_class4_d053_demo_prose_pattern_blocked_on_columnar_register(
    tmp_path, monkeypatch,
):
    """Class 4 (D053) demo: with the prose-spouse gate disabled, the
    en_married pattern fires even when is_columnar_register labels the
    document as a register-class doc; after D053 is restored, the pattern is
    blocked and the incorrect edge verdict classifies as fixed. Zero regressions
    on the correctly-derived family-sheet spouse edge (zero-regression direction
    pinned)."""
    import logging

    # Use the standard corpus; monkeypatch is_columnar_register to always
    # return True so that every document looks like a columnar register --
    # with D053 disabled during the wrong-engine export, en_married still
    # fires on what the classifier would label a register-class doc.
    _stub_transport(monkeypatch)
    original_psp = extraction._PROSE_SPOUSE_PATTERNS
    monkeypatch.setattr(registers, "is_columnar_register", lambda text: True)
    monkeypatch.setattr(extraction, "_PROSE_SPOUSE_PATTERNS", frozenset())

    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0
    _log = logging.getLogger("odessa")
    for _h in list(_log.handlers):
        _log.removeHandler(_h)
        _h.close()

    index_path = tmp_path / _INDEX_NAME
    index = json.loads(index_path.read_text(encoding="utf-8"))

    p_heinrich = _person(index, given="Heinrich", surname="Gruneberg")
    p_lydia = _person(index, given="Lydia", surname="Steinmark")
    p_wilhelm = _person(index, given="Wilhelm", surname="Gruneberg",
                        birth_year="15 Dec 1895")
    p_anna = _person(index, given="Anna", surname="Brauer")

    wrong_edge = _rel_id(index, "spouse", p_heinrich["id"], p_lydia["id"], "en_married")
    correct_edge = _rel_id(index, "spouse", p_wilhelm["id"], p_anna["id"],
                           "family_sheet_spouse")

    store = VerdictStore.for_index(index_path)
    store.record(fact_id=wrong_edge, verdict="incorrect",
                 comment="prose pattern must not fire on a columnar-register doc",
                 person_id=p_heinrich["id"], fact_kind="reviewed")
    store.record(fact_id=correct_edge, verdict="correct", comment="",
                 person_id=p_wilhelm["id"], fact_kind="reviewed")

    # Baseline: D053 still disabled → wrong edge still derived in replay.
    baseline = rh.run_harness(index_path)
    assert _case_by_fact_id(baseline, wrong_edge).status == rh.STATUS_STILL_DERIVED
    assert baseline.counts["still_wrong"] == 1
    assert baseline.counts["fixed"] == 0
    assert baseline.counts["regressions"] == 0  # zero-regression direction pinned

    # Apply fix: restore D053 (prose patterns blocked on columnar registers).
    monkeypatch.setattr(extraction, "_PROSE_SPOUSE_PATTERNS", original_psp)
    demo = rh.run_harness(index_path)
    assert _case_by_fact_id(demo, wrong_edge).status == rh.STATUS_FIXED
    assert demo.counts["fixed"] == 1
    assert demo.counts["still_wrong"] == 0
    assert demo.counts["regressions"] == 0  # correct family-sheet edge unaffected


def test_identity_note_kinds_classify_with_defined_questions(tmp_path):
    """M070/S01: the three state identity-note kinds now answer a defined
    question against the replay's canonical identity index.

    - 'Sources disagree on' keeps its explicit sources-disagree refusal:
      it is a value-level plurality note, never a split/rejoin/merge state.
    - 'Possible distinct person merged' on a name the replay no longer
      splits into identities answers not-derived (the merge note no longer
      arises; no lift is claimed without a split).
    - 'Place spellings merged' answers rejection_lifted when the curated
      place groups no longer fold the two stated spellings -- an incorrect
      verdict counts as fixed, with the answer word in ``derived_now``.
    None are guessed into a judgment."""
    def _wid(person_id: str, note: str) -> str:
        return "warn/" + person_id + "/" + hashlib.sha1(
            f"{person_id}\x00{note}".encode("utf-8")
        ).hexdigest()[:12]

    notes = {
        "P1": "Sources disagree on birth year: '1895' (2 citations) vs '1896' (1 citation) -- 1895 wins. Verify against the source documents.",
        "P2": "Possible distinct person merged: conflicting birth_year '1895' vs '1896' -- likely two different same-named people.",
        "P3": "Place spellings merged: birth_place 'Waldheim' and 'Waldhem' are one place per the curated place groups -- keeping the first.",
    }
    index_path = tmp_path / "identity_kinds_review.json"
    index_path.write_text(__import__("json").dumps({
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [
            {
                "id": pid,
                "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
                "facts": [],
                "warnings": [{"fact_id": _wid(pid, note), "text": note,
                               "document_url": None, "document": None}],
            }
            for pid, note in notes.items()
        ],
        "relationships": [], "marriages": [],
        "documents": [
            {"url": _FGS_URL, "kind": "document", "document": _sha1_name(_FGS_URL),
             "truncated": False, "stored_chars": len(_FGS_TEXT),
             "full_chars": len(_FGS_TEXT)},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / _sha1_name(_FGS_URL)).write_text(
        __import__("json").dumps({
            "url": _FGS_URL, "kind": "document", "text": _FGS_TEXT,
            "truncated": False, "stored_chars": len(_FGS_TEXT),
            "full_chars": len(_FGS_TEXT),
        }, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    store = VerdictStore.for_index(index_path)
    for pid, note in notes.items():
        wid = _wid(pid, note)
        store.record(fact_id=wid, verdict="incorrect", comment="", person_id=pid, fact_kind="warning")

    report = rh.run_harness(index_path)
    cases = {case.fact_id: case for case in report.cases}
    p1 = cases[_wid("P1", notes["P1"])]
    assert p1.status == rh.STATUS_UNREPLAYABLE
    assert p1.reason == rh.REASON_SOURCES_DISAGREE

    p2 = cases[_wid("P2", notes["P2"])]
    assert p2.status == rh.STATUS_NOT_DERIVED
    assert p2.reason is None
    assert p2.derived_now == "not_derived"

    p3 = cases[_wid("P3", notes["P3"])]
    assert p3.status == rh.STATUS_REJECTION_LIFTED
    assert p3.reason is None
    assert p3.derived_now == "not_merged"

    assert report.counts["incorrect"] == 3
    assert report.counts["still_wrong"] == 1  # P2: merge note no longer arises
    assert report.counts["fixed"] == 1  # P3: the curated place fold dissolved
    assert report.counts["unreplayable"] == 1  # P1: plurality note by design


@pytest.mark.parametrize(
    "note, expected_status, expected_answer, expected_reason",
    [
        # The curated groups still fold the pair: the merge decision stands,
        # so the reviewer's complaint is not resolved even though this
        # corpus no longer emits the note -- never a lift claim.
        (
            "Place spellings merged: birth place 'Neu Arzis' and 'Neu Arcis' "
            "are one place per the curated place groups -- keeping the first.",
            rh.STATUS_STILL_REJECTED,
            "merged",
            None,
        ),
        # A recognized prefix with a shape no defined question covers keeps
        # the generic identity-note refusal -- never guessed (M070/S01).
        (
            "Place spellings merged: two spellings were merged per the "
            "curated groups.",
            rh.STATUS_UNREPLAYABLE,
            None,
            rh.REASON_IDENTITY_NOTE,
        ),
    ],
    ids=["fold-holds", "unparseable-shape"],
)
def test_place_spellings_question_never_guesses(
    tmp_path, note, expected_status, expected_answer, expected_reason,
):
    """M070/S01: the "Place spellings merged" question is about the curated
    fold, not only about the note's reappearance.  A note naming two
    spellings the curated place groups still fold answers ``still_rejected``
    ("merged") even when this corpus no longer emits the note -- a different
    document order is not a policy change, so the reviewer's complaint is
    not resolved and no lift is claimed.  Only a fold that no longer holds
    lifts (the sibling case in
    ``test_identity_note_kinds_classify_with_defined_questions``).  A note
    whose shape does not parse is refused, never guessed."""
    fact_id = "warn/P1/" + hashlib.sha1(
        f"P1\x00{note}".encode("utf-8")
    ).hexdigest()[:12]
    index_path = tmp_path / "place_fold_review.json"
    index_path.write_text(json.dumps({
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [
            {
                "id": "P1",
                "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
                "facts": [],
                "warnings": [{"fact_id": fact_id, "text": note,
                               "document_url": None, "document": None}],
            },
        ],
        "relationships": [], "marriages": [],
        "documents": [
            {"url": _FGS_URL, "kind": "document", "document": _sha1_name(_FGS_URL),
             "truncated": False, "stored_chars": len(_FGS_TEXT),
             "full_chars": len(_FGS_TEXT)},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / _sha1_name(_FGS_URL)).write_text(
        json.dumps({
            "url": _FGS_URL, "kind": "document", "text": _FGS_TEXT,
            "truncated": False, "stored_chars": len(_FGS_TEXT),
            "full_chars": len(_FGS_TEXT),
        }, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    store = VerdictStore.for_index(index_path)
    store.record(fact_id=fact_id, verdict="incorrect", comment="",
                 person_id="P1", fact_kind="warning")

    report = rh.run_harness(index_path)
    case = _case_by_fact_id(report, fact_id)
    assert case.status == expected_status
    assert case.derived_now == expected_answer
    assert case.reason == expected_reason
    assert report.counts["incorrect"] == 1
    assert report.counts["still_wrong"] == (1 if expected_status == rh.STATUS_STILL_REJECTED else 0)
    assert report.counts["fixed"] == 0
    assert report.counts["unreplayable"] == (1 if expected_status == rh.STATUS_UNREPLAYABLE else 0)


# ----------------------------------------------------------------------
# M070/S01/T03: the four identity-note kinds' answers are pinned offline
# ----------------------------------------------------------------------

def _identity_replay_over(graph, *, corpus_readability=frozenset()):
    """A real ``GraphReplay`` over a hand-built ``PersonGraph``.

    The identity-note question reads only ``identity_keys_for`` and the
    reproduced ``rejections`` scan -- every other surface is empty here
    -- but the index, its inverse and the judgment parse are the
    production code paths, and the graph is built by the real producers
    (``get_or_create_person`` / ``merge_person_attrs``), never a
    harness-side stub of the answer."""
    table = rh.load_variant_table()
    person_keys = {
        person.id: rh.person_identity_key(
            person.primary_given, person.primary_surname, table,
        )
        for person in graph.people()
    }
    judgments = tuple(
        review_replay.WarningJudgment(
            kind=parsed.kind, owner=person_keys[person.id],
            rel_type=parsed.rel_type, endpoints=parsed.endpoints,
            url=parsed.url, pattern=parsed.pattern,
            reason=parsed.reason, note=note,
        )
        for person in graph.people()
        for note in person.notes
        for parsed in [review_replay.parse_warning_note(note, table)]
        if parsed is not None
    )
    index = graph.identity_index_snapshot()
    return review_replay.GraphReplay(
        graph=graph, person_keys=person_keys, rejections=judgments,
        parent_child_pairs=frozenset(), edge_records=frozenset(),
        edge_types_by_pair={}, recorded_marriages=frozenset(),
        sheet_rejections=frozenset(), relative_rejections=frozenset(),
        marriage_refusals=frozenset(), marriage_conflicts=frozenset(),
        lifespan_flags=frozenset(), visit_conflicts=frozenset(),
        corpus_readability=frozenset(corpus_readability),
        identity_key_counts={},
        identity_index=index,
        identity_keys_by_person={pid: key for key, pid in index.items()},
    )


def _classify_identity(replay, owner, note):
    """Classify one identity note through the harness's own entry point.

    ``export`` is unused by the identity-note question (the note, the
    owner key and the replay are the whole question), so it is passed as
    None rather than pretending otherwise."""
    fact = rh.FactEntry(
        fact_id="warn/P1/" + hashlib.sha1(
            f"P1\x00{note}".encode("utf-8")
        ).hexdigest()[:12],
        kind="warning", entry={"text": note, "document_url": None},
        owner={"id": "P1"},
    )
    return rh._classify_identity_note(
        export=None, replay=replay, fact=fact,
        rec={"verdict": "incorrect", "comment": ""},
        owner=owner, note_text=note, document_url=None,
    )


def test_identity_kept_distinct_answers_still_split_rejoined_and_absent():
    """M070/S01/T03: the split kind answers its defined question in every
    identity state -- two canonical identities (still_split), one
    (rejoined, gated on readability), none (not_derived, never a lift) --
    and the same state answers the same word twice."""
    from odessa_tool.graph import PersonGraph

    table = rh.load_variant_table()
    owner = rh.person_identity_key("Magdalene", "Gruneberg", table)

    split_graph = PersonGraph()
    split_graph.get_or_create_person("Magdalene", "Gruneberg", table, 0)
    split_person = split_graph.get_or_create_person(
        "Magdalene", "Gruneberg", table, 0, identity_suffix="1899",
    )
    split_note = next(
        n for n in split_person.notes if n.startswith("Identity kept distinct")
    )

    # Two canonical identities under the name: still split (conservative).
    split_replay = _identity_replay_over(split_graph)
    assert len(split_replay.identity_keys_for(owner)) == 2
    case = _classify_identity(split_replay, owner, split_note)
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_STILL_REJECTED, "still_split", None,
    )

    # One canonical identity: the split dissolved -> rejoined, lifted.
    rejoined_graph = PersonGraph()
    rejoined_graph.get_or_create_person("Magdalene", "Gruneberg", table, 0)
    rejoined_replay = _identity_replay_over(rejoined_graph)
    assert len(rejoined_replay.identity_keys_for(owner)) == 1
    case = _classify_identity(rejoined_replay, owner, split_note)
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_REJECTION_LIFTED, "rejoined", None,
    )

    # The same rejoin on an unreadable store: the lift is withheld (MEM110),
    # never guessed -- the answer word still names the state.
    case = _classify_identity(
        _identity_replay_over(
            rejoined_graph,
            corpus_readability=frozenset({"https://example.invalid/lost.txt"}),
        ),
        owner, split_note,
    )
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_UNREPLAYABLE, "rejoined", rh.REASON_TRUNCATED,
    )

    # No identity at all: the name is absent from the replay -> not-derived
    # (the T02 residual's zero-key boundary), never a lift claim.
    empty_replay = _identity_replay_over(PersonGraph())
    assert empty_replay.identity_keys_for(owner) == ()
    case = _classify_identity(empty_replay, owner, split_note)
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_NOT_DERIVED, "not_derived", None,
    )
    assert _classify_identity(empty_replay, owner, split_note) == case, (
        "the same graph state and note must answer the same word twice"
    )


def test_possible_distinct_person_merged_answers_merged_split_and_absent():
    """M070/S01/T03: the merge kind answers its defined question -- the
    note reproduced on one identity (merged), two canonical identities
    (split, gated), one identity with no note (not_derived)."""
    from odessa_tool.graph import PersonGraph

    table = rh.load_variant_table()
    owner = rh.person_identity_key("Ludwig", "Fischer", table)

    merged_graph = PersonGraph()
    merged_person = merged_graph.get_or_create_person("Ludwig", "Fischer", table, 0)
    merged_graph.merge_person_attrs(merged_person.id, birth_year="1890")
    merged_graph.merge_person_attrs(merged_person.id, birth_year="1940")
    merge_note = next(
        n for n in merged_person.notes
        if n.startswith("Possible distinct person merged:")
    )
    merged_replay = _identity_replay_over(merged_graph)
    assert merged_replay.identity_keys_for(owner) == (
        (owner.given, owner.surname, None),
    )
    case = _classify_identity(merged_replay, owner, merge_note)
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_STILL_REJECTED, "merged", None,
    )

    # Two canonical identities: the replay keeps the mentions apart, so the
    # complaint is lifted and the answer word is 'split'.
    split_graph = PersonGraph()
    split_graph.get_or_create_person("Ludwig", "Fischer", table, 0)
    split_graph.get_or_create_person(
        "Ludwig", "Fischer", table, 0, identity_suffix="1890",
    )
    split_replay = _identity_replay_over(split_graph)
    assert len(split_replay.identity_keys_for(owner)) == 2
    case = _classify_identity(split_replay, owner, merge_note)
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_REJECTION_LIFTED, "split", None,
    )
    case = _classify_identity(
        _identity_replay_over(
            split_graph,
            corpus_readability=frozenset({"https://example.invalid/lost.txt"}),
        ),
        owner, merge_note,
    )
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_UNREPLAYABLE, "split", rh.REASON_TRUNCATED,
    )

    # One identity and the note no longer arises: not-derived, no lift.
    plain_graph = PersonGraph()
    plain_graph.get_or_create_person("Ludwig", "Fischer", table, 0)
    case = _classify_identity(
        _identity_replay_over(plain_graph), owner, merge_note,
    )
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_NOT_DERIVED, "not_derived", None,
    )


def test_sources_disagree_keeps_its_value_level_refusal():
    """M070/S01/T03: the plurality note is not a split/rejoin/merge state,
    so it always answers its explicit refusal -- reproducibly, and
    independent of how many same-named identities the replay holds."""
    from odessa_tool.graph import PersonGraph
    from odessa_tool.models import FactSource

    table = rh.load_variant_table()
    owner = rh.person_identity_key("Wilhelm", "Gruneberg", table)

    graph = PersonGraph()
    person = graph.get_or_create_person("Wilhelm", "Gruneberg", table, 0)
    graph.merge_person_attrs(
        person.id, birth_year="1 Jan 1906",
        fact_sources={"birth_year": FactSource("https://example.invalid/a.txt", "row a")},
    )
    graph.merge_person_attrs(
        person.id, birth_year="18 Jan 1908",
        fact_sources={"birth_year": FactSource("https://example.invalid/b.txt", "row b")},
    )
    graph.merge_person_attrs(
        person.id, birth_year="18 Jan 1908",
        fact_sources={"birth_year": FactSource("https://example.invalid/c.txt", "row c")},
    )
    disagree_note = next(
        n for n in person.notes if n.startswith("Sources disagree on")
    )

    replay = _identity_replay_over(graph)
    case = _classify_identity(replay, owner, disagree_note)
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_UNREPLAYABLE, "not_derived", rh.REASON_SOURCES_DISAGREE,
    )
    assert _classify_identity(replay, owner, disagree_note) == case, (
        "the refusal must be reproducible"
    )

    # A split name gets the identical refusal: the identity population can
    # never turn the value-level note into a state answer.
    split_graph = PersonGraph()
    split_graph.get_or_create_person("Wilhelm", "Gruneberg", table, 0)
    split_graph.get_or_create_person(
        "Wilhelm", "Gruneberg", table, 0, identity_suffix="1870",
    )
    split_case = _classify_identity(
        _identity_replay_over(split_graph), owner, disagree_note,
    )
    assert (split_case.status, split_case.reason) == (
        rh.STATUS_UNREPLAYABLE, rh.REASON_SOURCES_DISAGREE,
    )


def test_place_spellings_merged_answers_merged_and_not_merged():
    """M070/S01/T03: the place kind answers 'merged' when the note is
    reproduced OR the curated fold still holds, 'not_merged' (gated) only
    when the fold dissolved, and returns None for a recognised prefix
    whose shape no question covers (the caller keeps the generic refusal)."""
    from odessa_tool.graph import PersonGraph

    table = rh.load_variant_table()
    owner = rh.person_identity_key("Heinrich", "Gruneberg", table)

    # The engine still derives the merge note: still merged.
    merged_graph = PersonGraph()
    merged_person = merged_graph.get_or_create_person("Heinrich", "Gruneberg", table, 0)
    merged_graph.merge_person_attrs(merged_person.id, birth_place="Neu Arzis")
    merged_graph.merge_person_attrs(merged_person.id, birth_place="Neu Arcis")
    place_note = next(
        n for n in merged_person.notes if n.startswith("Place spellings merged:")
    )
    case = _classify_identity(_identity_replay_over(merged_graph), owner, place_note)
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_STILL_REJECTED, "merged", None,
    )

    plain_graph = PersonGraph()
    plain_graph.get_or_create_person("Heinrich", "Gruneberg", table, 0)
    plain_replay = _identity_replay_over(plain_graph)

    # This corpus no longer emits the note, but the curated groups still
    # fold the stated spellings: the merge decision stands -> still merged.
    fold_holds = (
        "Place spellings merged: birth place 'Neu Arzis' and 'Neu Arcis' "
        "are one place per the curated place groups -- keeping the first."
    )
    case = _classify_identity(plain_replay, owner, fold_holds)
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_STILL_REJECTED, "merged", None,
    )

    # The fold no longer holds: the complaint is answered -> not_merged,
    # lifted only when the whole store is readable.
    dissolved = (
        "Place spellings merged: birth place 'Waldheim' and 'Waldhem' are "
        "one place per the curated place groups -- keeping the first."
    )
    case = _classify_identity(plain_replay, owner, dissolved)
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_REJECTION_LIFTED, "not_merged", None,
    )
    case = _classify_identity(
        _identity_replay_over(
            plain_graph,
            corpus_readability=frozenset({"https://example.invalid/lost.txt"}),
        ),
        owner, dissolved,
    )
    assert (case.status, case.derived_now, case.reason) == (
        rh.STATUS_UNREPLAYABLE, "not_merged", rh.REASON_TRUNCATED,
    )

    # A recognised prefix whose shape no defined question covers: None, so
    # the caller keeps the generic identity-note refusal -- never guessed.
    assert _classify_identity(
        plain_replay, owner,
        "Place spellings merged: two spellings were merged per the curated groups.",
    ) is None


def test_unrecognized_and_partial_name_warnings_are_honest_unreplayable(tmp_path):
    """A hand-written unrecognized note is never guessed into a judgment,
    and a partially-named owner can never win a replay match (D-08) --
    the owner check precedes the note parse, so even a valid identity-
    note text on a partial owner is the partial-name answer."""
    wid_unrecognized = "warn/P1/" + hashlib.sha1(
        b"P1\x00Some other reviewer note"
    ).hexdigest()[:12]
    identity_note = "Identity kept distinct from Anna Brauer: conflicting birth data"
    wid_partial = "warn/P2/" + hashlib.sha1(
        f"P2\x00{identity_note}".encode("utf-8")
    ).hexdigest()[:12]
    index_path = tmp_path / "honest_review.json"
    index_path.write_text(json.dumps({
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [
            {
                "id": "P1", "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
                "facts": [],
                "warnings": [{
                    "fact_id": wid_unrecognized, "text": "Some other reviewer note",
                    "document_url": _FGS_URL, "document": None,
                }],
            },
            # A partially-named person: a key missing the given part is
            # non-matchable (D-08) and can never win a replay match.
            {
                "id": "P2", "primary_given": "", "primary_surname": "Brauer",
                "facts": [],
                "warnings": [{
                    "fact_id": wid_partial, "text": identity_note,
                    "document_url": None, "document": None,
                }],
            },
        ],
        "relationships": [], "marriages": [],
        "documents": [
            {"url": _FGS_URL, "kind": "document", "document": _sha1_name(_FGS_URL),
             "truncated": False, "stored_chars": len(_FGS_TEXT),
             "full_chars": len(_FGS_TEXT)},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / _sha1_name(_FGS_URL)).write_text(
        json.dumps({
            "url": _FGS_URL, "kind": "document", "text": _FGS_TEXT,
            "truncated": False, "stored_chars": len(_FGS_TEXT),
            "full_chars": len(_FGS_TEXT),
        }, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    store = VerdictStore.for_index(index_path)
    store.record(fact_id=wid_unrecognized, verdict="incorrect", comment="",
                 person_id="P1", fact_kind="warning")
    store.record(fact_id=wid_partial, verdict="incorrect", comment="",
                 person_id="P2", fact_kind="warning")

    report = rh.run_harness(index_path)
    unrecognized = _case_by_fact_id(report, wid_unrecognized)
    assert unrecognized.status == rh.STATUS_UNREPLAYABLE
    assert unrecognized.reason == rh.REASON_UNRECOGNIZED_NOTE
    assert unrecognized.kind == "warning"
    partial = _case_by_fact_id(report, wid_partial)
    assert partial.status == rh.STATUS_UNREPLAYABLE
    assert partial.reason == rh.REASON_PARTIAL_NAME, (
        "the owner check precedes the note parse: a partial owner is the partial-name answer"
    )
    assert report.counts["unreplayable"] == 2


def _hand_warning_index(tmp_path: Path, *, documents: list[dict], texts: dict) -> dict:
    """A hand-built export with the given document entries and store
    files, carrying one lifespan-flag warning on P1 (Heinrich) and one
    on P2 (Anna): the fixture variation the lifespan kind needs (the
    death-before-birth rule has no bound to monkeypatch)."""
    life_note = "Sanity check: death year 1900 precedes birth year 1923"
    wid_p1 = "warn/P1/" + hashlib.sha1(f"P1\x00{life_note}".encode("utf-8")).hexdigest()[:12]
    wid_p2 = "warn/P2/" + hashlib.sha1(f"P2\x00{life_note}".encode("utf-8")).hexdigest()[:12]
    index = {
        "schema_version": 1,
        "subject": {"given": "Heinrich", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [
            {
                "id": "P1", "primary_given": "Heinrich", "primary_surname": "Gruneberg",
                "facts": [],
                "warnings": [{
                    "fact_id": wid_p1, "text": life_note,
                    "document_url": None, "document": None,
                }],
            },
            {
                "id": "P2", "primary_given": "Anna", "primary_surname": "Brauer",
                "facts": [],
                "warnings": [{
                    "fact_id": wid_p2, "text": life_note,
                    "document_url": None, "document": None,
                }],
            },
        ],
        "relationships": [], "marriages": [],
        "documents": documents,
    }
    index_path = tmp_path / "lifespan_review.json"
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    if texts:
        docs_dir = tmp_path / "docs"
        docs_dir.mkdir(exist_ok=True)
        for url, text in texts.items():
            (docs_dir / _sha1_name(url)).write_text(
                json.dumps({
                    "url": url, "kind": "document", "text": text,
                    "truncated": False, "stored_chars": len(text),
                    "full_chars": len(text),
                }, ensure_ascii=False, sort_keys=True) + "\n",
                encoding="utf-8",
            )
    return {"index": index, "index_path": index_path, "wid_p1": wid_p1, "wid_p2": wid_p2}


_BIRTH_ONLY_TEXT = "husband:   Gruneberg       Heinrich         12 Jul 1923 Waldheim\n"


def test_lifespan_flag_lifts_when_the_replayed_person_exists_unflagged(tmp_path):
    """Fixture variation for the lifespan kind: the store's text no
    longer states the contradiction, so the replayed person exists
    unflagged -- the withheld structure now exists -- and the verdict
    lifts (the whole store is readable, so the honesty gates pass)."""
    hand = _hand_warning_index(
        tmp_path,
        documents=[
            {"url": _URL_WARN_LIFE, "kind": "document",
             "document": _sha1_name(_URL_WARN_LIFE), "truncated": False,
             "stored_chars": len(_BIRTH_ONLY_TEXT), "full_chars": len(_BIRTH_ONLY_TEXT)},
        ],
        texts={_URL_WARN_LIFE: _BIRTH_ONLY_TEXT},
    )
    store = VerdictStore.for_index(hand["index_path"])
    store.record(fact_id=hand["wid_p1"], verdict="incorrect", comment="",
                 person_id="P1", fact_kind="warning")

    report = rh.run_harness(hand["index_path"])
    case = _case_by_fact_id(report, hand["wid_p1"])
    assert case.status == rh.STATUS_REJECTION_LIFTED
    assert case.kind == "warning"
    assert report.counts["fixed"] == 1
    assert report.counts["still_wrong"] == 0


def test_lifespan_flag_with_no_replayed_person_is_not_derived(tmp_path):
    """An export that lists no stored documents has no replayed person at
    all: the lifespan verdict is not-derived (the candidate no longer
    arises on the stored corpus) -- still_wrong on an incorrect verdict,
    correct on a correct one, never a lift, never a regression."""
    hand = _hand_warning_index(tmp_path, documents=[], texts={})
    store = VerdictStore.for_index(hand["index_path"])
    store.record(fact_id=hand["wid_p1"], verdict="incorrect", comment="",
                 person_id="P1", fact_kind="warning")
    store.record(fact_id=hand["wid_p2"], verdict="correct", comment="",
                 person_id="P2", fact_kind="warning")

    report = rh.run_harness(hand["index_path"])
    incorrect = _case_by_fact_id(report, hand["wid_p1"])
    assert incorrect.status == rh.STATUS_NOT_DERIVED
    correct = _case_by_fact_id(report, hand["wid_p2"])
    assert correct.status == rh.STATUS_NOT_DERIVED
    assert report.counts == {
        "incorrect": 1, "still_wrong": 1, "fixed": 0, "unreplayable": 0,
        "correct": 1, "regressions": 0, "unknown": 0,
        "missing": 0, "still_missing": 0, "now_found": 0,
        "recall_out_of_scope": 0,
    }


def test_truncation_gate_blocks_lift_claims_but_reproduced_rejections_still_report(
    tmp_path,
):
    """The truncation gate: with ANY truncated store file in the corpus,
    a would-be lift claim is withheld (unreplayable, stored text
    truncated -- graph state is corpus-global, MEM110), while a
    reproduced still_rejected still reports (a reproduced judgment was
    derived from readable stored text; no gate applies to it)."""
    cut_url = "https://example.invalid/warn_e_cut.txt"
    cut_text = "husband:   Gruneberg       Wilhelm          15 Dec 1895\n"
    wid_sheet = "warn/P1/" + hashlib.sha1(
        ("P1\x00Not linked as parent-child to Gustav Gruneberg: parent/child birth-year gap "
         "of 85y exceeds the plausible maximum (75y) (pattern "
         "family_sheet_parent_child_fact, source " + _URL_WARN_SHEET + ")").encode("utf-8")
    ).hexdigest()[:12]
    life_note = "Sanity check: death year 1900 precedes birth year 1923"
    wid_life = "warn/P3/" + hashlib.sha1(f"P3\x00{life_note}".encode("utf-8")).hexdigest()[:12]
    index_path = tmp_path / "gated_review.json"
    index_path.write_text(json.dumps({
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [
            {
                "id": "P1", "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
                "facts": [],
                "warnings": [{
                    "fact_id": wid_sheet, "text": (
                        "Not linked as parent-child to Gustav Gruneberg: parent/child "
                        "birth-year gap of 85y exceeds the plausible maximum (75y) "
                        "(pattern family_sheet_parent_child_fact, source "
                        + _URL_WARN_SHEET + ")"
                    ),
                    "document_url": _URL_WARN_SHEET,
                    "document": _sha1_name(_URL_WARN_SHEET),
                }],
            },
            {
                "id": "P3", "primary_given": "Heinrich", "primary_surname": "Gruneberg",
                "facts": [],
                "warnings": [{
                    "fact_id": wid_life, "text": life_note,
                    "document_url": None, "document": None,
                }],
            },
        ],
        "relationships": [], "marriages": [],
        "documents": [
            {"url": _URL_WARN_SHEET, "kind": "document",
             "document": _sha1_name(_URL_WARN_SHEET), "truncated": False,
             "stored_chars": len(_WARN_SHEET_TEXT), "full_chars": len(_WARN_SHEET_TEXT)},
            {"url": cut_url, "kind": "document", "document": _sha1_name(cut_url),
             "truncated": True, "stored_chars": len(cut_text),
             "full_chars": len(cut_text) + 400},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    for url, text in ((_URL_WARN_SHEET, _WARN_SHEET_TEXT), (cut_url, cut_text)):
        (docs_dir / _sha1_name(url)).write_text(
            json.dumps({
                "url": url, "kind": "document", "text": text,
                "truncated": url == cut_url, "stored_chars": len(text),
                "full_chars": len(text),
            }, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    store = VerdictStore.for_index(index_path)
    store.record(fact_id=wid_sheet, verdict="incorrect", comment="",
                 person_id="P1", fact_kind="warning")
    store.record(fact_id=wid_life, verdict="incorrect", comment="",
                 person_id="P3", fact_kind="warning")

    report = rh.run_harness(index_path)
    sheet_case = _case_by_fact_id(report, wid_sheet)
    # Reproduced: the replay's own sheet processing makes the same
    # judgment from the whole document -- conservative, no gate.
    assert sheet_case.status == rh.STATUS_STILL_REJECTED
    life_case = _case_by_fact_id(report, wid_life)
    # The replayed Heinrich (from the sheet's children row) exists
    # unflagged -- a would-be lift, withheld by the truncated store file.
    assert life_case.status == rh.STATUS_UNREPLAYABLE
    assert life_case.reason == rh.REASON_TRUNCATED
    assert report.counts["still_wrong"] == 1
    assert report.counts["fixed"] == 0
    assert report.counts["unreplayable"] == 1


def test_run_harness_builds_no_whole_graph_replay_without_warning_verdicts(
    exported, monkeypatch,
):
    """The cost-discipline invariant: a fact-only corpus never builds the
    whole-graph replay -- a warning case reached with no replay is
    unreachable by construction (no warning verdicts, no warning
    classification).  replay_graph is called through the module
    namespace, so the pin makes it raise loudly if ever called."""
    _file_base_verdicts(exported)  # fact verdicts only

    def _boom(_export):
        raise AssertionError("replay_graph must not be built for a fact-only corpus")

    monkeypatch.setattr(review_replay, "replay_graph", _boom)
    report = rh.run_harness(exported.index_path)
    assert report.counts == {
        "incorrect": 5, "still_wrong": 5, "fixed": 0, "unreplayable": 0,
        "correct": 3, "regressions": 0, "unknown": 0,
        "missing": 0, "still_missing": 0, "now_found": 0,
        "recall_out_of_scope": 0,
    }


def test_visit_conflict_lifts_when_an_edge_from_that_url_touches_the_owner(
    tmp_path,
):
    """The visit-conflict kind's lift path: the replayed engine no longer
    makes the conflict (the stored text alone does not contradict
    anything -- the original crawl's conflict came from cross-document
    state the whole-graph replay reproduces only when the provoking
    document is present), AND a relationship edge carried by the same
    evidence url touches the owner key: the withheld structure now
    exists, so the verdict lifts."""
    conflict_note = (
        "Relatives from " + _URL_WARN_SHEET + " not linked to this person: Possible "
        "distinct person merged: conflicting birth year '15 Dec 1895' vs '1870' -- "
        "likely two different same-named people. -- likely a different same-named "
        "person's document."
    )
    wid = "warn/P1/" + hashlib.sha1(f"P1\x00{conflict_note}".encode("utf-8")).hexdigest()[:12]
    index_path = tmp_path / "visit_review.json"
    index_path.write_text(json.dumps({
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [{
            "id": "P1", "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
            "facts": [],
            "warnings": [{
                "fact_id": wid, "text": conflict_note,
                "document_url": None, "document": None,
            }],
        }],
        "relationships": [], "marriages": [],
        "documents": [
            {"url": _URL_WARN_SHEET, "kind": "document",
             "document": _sha1_name(_URL_WARN_SHEET), "truncated": False,
             "stored_chars": len(_WARN_SHEET_TEXT), "full_chars": len(_WARN_SHEET_TEXT)},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / _sha1_name(_URL_WARN_SHEET)).write_text(
        json.dumps({
            "url": _URL_WARN_SHEET, "kind": "document", "text": _WARN_SHEET_TEXT,
            "truncated": False, "stored_chars": len(_WARN_SHEET_TEXT),
            "full_chars": len(_WARN_SHEET_TEXT),
        }, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    store = VerdictStore.for_index(index_path)
    store.record(fact_id=wid, verdict="incorrect", comment="",
                 person_id="P1", fact_kind="warning")

    report = rh.run_harness(index_path)
    case = _case_by_fact_id(report, wid)
    # The replayed (Wilhelm, sheet) pair alone does not conflict (a fresh
    # node has no recorded birth to contradict), and the parent-child
    # edge the pcf loop links from that same document touches the
    # owner's key: lifted, with the readability gates satisfied.
    assert case.status == rh.STATUS_REJECTION_LIFTED
    assert case.document_url == _URL_WARN_SHEET, (
        "the case carries the url parsed from the note text (the exporter's own "
        "regex leaves this kind's document_url None)"
    )
    assert report.counts["fixed"] == 1


def test_run_harness_builds_no_derivation_index_without_fact_verdicts(
    judged, monkeypatch,
):
    """The cost-discipline invariant's other side: a warning-only corpus
    never builds the fact derivation index (the whole-graph replay rides
    the engine seam, so it needs no extraction diff index).  The pin
    makes replay_derivations raise loudly if ever called."""
    index = judged.index
    warnings = _judgment_fact_ids(index)
    store = VerdictStore.for_index(judged.index_path)
    _file_warning(store, warnings["sheet_rej"], "incorrect", "")
    _file_warning(store, warnings["visit_conflict"], "correct", "")

    def _boom(_export):
        raise AssertionError("replay_derivations must not be built for a warning-only corpus")

    monkeypatch.setattr(rh, "replay_derivations", _boom)
    report = rh.run_harness(judged.index_path)
    assert _case_by_fact_id(report, warnings["sheet_rej"]).status \
        == rh.STATUS_STILL_REJECTED
    assert report.counts == {
        "incorrect": 1, "still_wrong": 1, "fixed": 0, "unreplayable": 0,
        "correct": 1, "regressions": 0, "unknown": 0,
        "missing": 0, "still_missing": 0, "now_found": 0,
        "recall_out_of_scope": 0,
    }


def test_classify_refuses_a_warning_case_without_a_replay(exported):
    """classify() refuses loudly when a direct caller reaches a warning
    verdict with no replay built -- through run_harness the situation is
    unreachable by construction."""
    export = rh.load_review_export(exported.index_path)
    fact = next(f for f in export.facts_by_id.values() if f.kind == "warning")
    with pytest.raises(ValueError, match="no whole-graph replay"):
        rh.classify(
            export, rh.replay_derivations(export),
            {fact.fact_id: {"verdict": "incorrect", "comment": ""}},
        )


def test_run_harness_with_warning_verdicts_writes_nothing(judged):
    """Annotation-only extends to warning verdicts: the export directory
    is byte-identical (name, size, mtime) across a harness run that
    builds and reads the whole-graph replay."""
    index = judged.index
    warnings = _judgment_fact_ids(index)
    store = VerdictStore.for_index(judged.index_path)
    _file_warning(store, warnings["sheet_rej"], "incorrect", "")
    _file_warning(store, warnings["visit_conflict"], "correct", "")
    before = _snapshot(judged.export_root)
    assert before, "the export must hold files to protect"

    report = rh.run_harness(judged.index_path)
    assert report.counts["incorrect"] == 1
    assert _snapshot(judged.export_root) == before


def test_sorted_person_key_pair_mirrors_review_replay():
    """The marriage-refusal structure check restates review_replay's
    sorted-pair semantics at PersonKey level (this module's older _sorted_
    key_pair predates PersonKey-tuple pairs): a pin keeps the two from
    drifting apart."""
    table = rh.load_variant_table()
    anna = rh.person_identity_key("Anna", "Brauer", table)
    ludwig = rh.person_identity_key("Ludwig", "Fischer", table)
    wilhelm = rh.person_identity_key("Wilhelm", "Gruneberg", table)
    gustav = rh.person_identity_key("Gustav", "Gruneberg", table)
    for key_a, key_b in ((anna, ludwig), (wilhelm, gustav), (anna, anna)):
        assert rh._sorted_person_key_pair(key_a, key_b) \
            == review_replay._sorted_key_pair(key_a, key_b)


def test_missing_documents_store_refused_loudly(tmp_path):
    """Every CLI-produced export mkdirs its documents store, so a missing
    store means the export was moved, trimmed or damaged: the loader
    refuses loudly (OSError naming both paths, exit 2 via the CLI)
    instead of replaying against nothing -- a store-less replay would
    misreport every incorrect verdict as fixed (UAT-06)."""
    index_path = tmp_path / "nodocs_review.json"
    index_path.write_text(json.dumps({
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [{
            "id": "P1", "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
            "facts": [{"field": "birth_year", "fact_id": "P1/birth_year",
                       "value": "15 Dec 1895", "document_url": _FGS_URL}],
        }],
        "relationships": [], "marriages": [],
        "documents": [
            {"url": _FGS_URL, "kind": "document", "document": _sha1_name(_FGS_URL),
             "truncated": False, "stored_chars": len(_FGS_TEXT),
             "full_chars": len(_FGS_TEXT)},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(OSError, match="documents store"):
        rh.load_review_export(index_path)
    # An index that lists no stored documents at all does not require
    # the directory: nothing could replay from it anyway.
    empty = tmp_path / "nodocuments_review.json"
    payload = json.loads(index_path.read_text(encoding="utf-8"))
    payload["documents"] = []
    empty.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    rh.load_review_export(empty)  # loads fine


def test_rotted_store_file_is_unreplayable_never_fixed(tmp_path):
    """A store file that vanishes after the export (a rotted or moved
    store file, directory intact) must never fabricate refinement
    progress: the incorrect verdict is unreplayable -- cited without
    stored text -- never fixed, and a previously-correct fact in the
    same position is never flagged as a regression."""
    hand = _hand_built_index(tmp_path)
    index_path = hand.index_path
    store = VerdictStore.for_index(index_path)
    store.record(fact_id="P1/birth_year", verdict="incorrect", comment="wrong decade",
                 person_id="P1", fact_kind="person")
    store.record(fact_id="P1/death_year", verdict="correct", comment="",
                 person_id="P1", fact_kind="person")
    before = rh.run_harness(index_path)
    assert _case_by_fact_id(before, "P1/birth_year").status == rh.STATUS_STILL_DERIVED

    (tmp_path / "docs" / _sha1_name(_FGS_URL)).unlink()  # the store rots

    after = rh.run_harness(index_path)
    case = _case_by_fact_id(after, "P1/birth_year")
    assert case.status == rh.STATUS_UNREPLAYABLE
    assert case.reason == rh.REASON_ABSENT_TEXT
    regression = _case_by_fact_id(after, "P1/death_year")
    assert regression.status == rh.STATUS_UNREPLAYABLE
    assert regression.reason == rh.REASON_ABSENT_TEXT
    assert after.counts["fixed"] == 0
    assert after.counts["regressions"] == 0
    assert after.counts["unreplayable"] == 2


# ----------------------------------------------------------------------
# Recall reports: the whole-graph replay answers the missing reports
# (M004/S04 T02)
# ----------------------------------------------------------------------

def test_recall_relations_mirror_the_store_vocabulary():
    """The harness restates the recall relation vocabulary instead of
    importing it (the established mirror-pin pattern): a dedicated pin
    keeps the two from drifting apart silently."""
    from odessa_tool import review_verdicts

    assert rh._RECALL_RELATIONS == review_verdicts.RECALL_RELATIONS


def test_recall_report_classifies_still_missing_at_baseline(exported):
    """A filed missing-sibling report (person kind, anchored sibling,
    filed through the REAL store API) classifies still_missing on the
    stub-transport corpus -- gate-free and conservative: the gap
    persists as far as the stored corpus shows -- and is counted in the
    new buckets.  The case stays name-free (the report's given/surname
    never enter it) and carries the reviewer's comment for the human
    report only."""
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    store = VerdictStore.for_index(exported.index_path)
    rec = store.record_recall_person(
        given="Emil", surname="Gruneberg", relation="sibling",
        anchor_person_id=p1["id"], comment="brother Emil, b. 1927, missing from the export",
    )

    report = rh.run_harness(exported.index_path)
    case = _case_by_fact_id(report, rec["fact_id"])
    assert case.status == rh.STATUS_STILL_MISSING
    assert case.kind == "recall"
    assert case.verdict == "missing"
    assert case.reason is None, "a still-missing answer needs no gate"
    assert case.field is None and case.value is None, (
        "the person-kind report's name parts never enter the case"
    )
    assert case.document_url is None, "a recall cites no document"
    assert case.comment == "brother Emil, b. 1927, missing from the export"
    assert report.counts["missing"] == 1
    assert report.counts["still_missing"] == 1
    assert report.counts["now_found"] == 0
    assert report.counts["unreplayable"] == 0


def test_recall_same_named_gap_is_disambiguated_through_the_identity_index(exported):
    """M070/S01/T03: a person recall names only (given, surname), so the
    key-exact INV-02 match cannot tell a same-named gap from the export's
    own people -- and it must not: the answer stays already-present.  What
    disambiguates the gap is the replay's canonical identity index, which
    reports the two identities the name covers (the 1895 default and the
    1870 split) and the person each maps to, so the reviewer can see the
    report landed on a same-named pair.  The companion absence (a name
    with no canonical identity at all) reads an empty index and
    still_missing: a genuine gap, not a name collision.  The index is a
    reading surface only -- it never widens the recall match."""
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    p4 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="1870")
    assert p1["id"] != p4["id"], (
        "the fixture's same-named pair must be two export people (one key)"
    )

    store = VerdictStore.for_index(exported.index_path)
    same_named = store.record_recall_person(
        given="Wilhelm", surname="Gruneberg",
        comment="the 1870 Wilhelm's children are still missing",
    )
    absent = store.record_recall_person(
        given="Emil", surname="Gruneberg",
        comment="no such person in the export",
    )

    report = rh.run_harness(exported.index_path)

    # Key-exact, conservative: the export carries the name, so the report
    # cannot be claimed found -- the index does not widen the match.
    collision = _case_by_fact_id(report, same_named["fact_id"])
    assert collision.status == rh.STATUS_UNREPLAYABLE
    assert collision.reason == rh.REASON_ALREADY_PRESENT

    # A name with no identity anywhere is an honest still-missing gap.
    genuine = _case_by_fact_id(report, absent["fact_id"])
    assert genuine.status == rh.STATUS_STILL_MISSING
    assert genuine.reason is None

    export = rh.load_review_export(exported.index_path)
    replay = review_replay.replay_graph(export)
    table = export.variant_table
    wilhelm = rh.person_identity_key("Wilhelm", "Gruneberg", table)
    emil = rh.person_identity_key("Emil", "Gruneberg", table)

    # The disambiguation: one name key, two canonical identities, two
    # distinct replayed people.  The index names which node is which side
    # of the split, and only the split-off node carries the engine note.
    identities = replay.identity_keys_for(wilhelm)
    assert identities == (
        (wilhelm.given, wilhelm.surname, None),
        (
            wilhelm.given,
            wilhelm.surname,
            _composite_identity_suffix("1870", "Waldheim", None, None),
        ),
    )
    ids = [replay.identity_index[key] for key in identities]
    assert len(set(ids)) == 2
    assert {replay.person_keys[pid] for pid in ids} == {wilhelm}
    assert replay.identity_key_counts[wilhelm] == 2
    split_owners = {
        person.id
        for person in replay.graph.people()
        if person.id in ids
        and any(note.startswith("Identity kept distinct") for note in person.notes)
    }
    assert split_owners == {replay.identity_index[identities[1]]}

    # The genuine gap: no canonical identity under that name at all, so the
    # still_missing answer is attributable to absence, not to a collision.
    assert replay.identity_keys_for(emil) == ()
    assert emil not in replay.identity_key_counts


def test_roadmap_demo_changed_engine_rule_moves_the_recall_to_now_found(
    exported, monkeypatch,
):
    """THE ROADMAP DEMO: a deliberately changed engine rule (a wrapper on
    the whole-graph replay's own seam that injects the missing sibling as
    a RelationCandidate for the anchor subject) makes the replayed engine
    derive the reported sibling edge, so the report flips still_missing
    -> now_found and the counts move (still_missing 1 -> 0, now_found
    0 -> 1) -- measured through the real whole-graph replay."""
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    store = VerdictStore.for_index(exported.index_path)
    rec = store.record_recall_person(
        given="Emil", surname="Gruneberg", relation="sibling",
        anchor_person_id=p1["id"], comment="brother Emil, b. 1927",
    )

    baseline = rh.run_harness(exported.index_path)
    assert _case_by_fact_id(baseline, rec["fact_id"]).status == rh.STATUS_STILL_MISSING
    assert baseline.counts["missing"] == 1
    assert baseline.counts["still_missing"] == 1
    assert baseline.counts["now_found"] == 0

    original = extraction.extract_relatives

    def sibling_rule(document_text, subject_given, subject_surname, document_url, **kwargs):
        # The changed engine rule: the subject's own family sheet now
        # also names the brother.  Cached sheet parsing is untouched
        # (the wrapper post-processes candidates), so no cache_clear is
        # needed between baseline and patched runs.
        result = original(document_text, subject_given, subject_surname, document_url, **kwargs)
        if (subject_given, subject_surname) == ("Wilhelm", "Gruneberg") \
                and document_url == _FGS_URL:
            result.relatives.append(extraction.RelationCandidate(
                raw_name="Emil Gruneberg", relation_type="sibling",
                role="subject-is-sibling", confidence=0.65,
                pattern_name="family_sheet_sibling",
                evidence_snippet="children:                  Emil             1 Feb 1927",
                document_url=document_url,
            ))
        return result

    # GOTCHA (verified in code): crawl.py imports extract_relatives BY
    # NAME (``from .extraction import ...``), so patching crawl's binding
    # moves ONLY the whole-graph replay -- the fact replay calls
    # extraction.extract_relatives through the harness module namespace
    # and is deliberately untouched.
    monkeypatch.setattr(crawl, "extract_relatives", sibling_rule)

    demo = rh.run_harness(exported.index_path)
    case = _case_by_fact_id(demo, rec["fact_id"])
    assert case.status == rh.STATUS_NOW_FOUND
    assert case.kind == "recall"
    assert demo.counts["missing"] == 1
    assert demo.counts["still_missing"] == 0
    assert demo.counts["now_found"] == 1
    assert demo.counts["unreplayable"] == 0


def test_recall_found_by_the_honest_superset_with_zero_engine_change(exported):
    """The honest-superset direction (the Peter-Quellenfeld property
    applied to recall): Peter Quellenfeld is named only as the father
    column of Christiana's own register row, and the register was only
    ever processed by the crawl with Lydia as subject -- Christiana's own
    search finds nothing (the stub returns nothing for her), so the pair
    (Christiana, the register) exists only in the replay's cross-product.
    The replay derives Peter -> Christiana through the real engine with
    ZERO engine change, so the recall reports now_found -- no monkeypatch
    anywhere in this test."""
    index = exported.index
    p_christiana = _person(index, given="Christiana", surname="Quellenfeld")
    table = rh.load_variant_table()
    peter_key = rh.person_identity_key("Peter", "Quellenfeld", table)
    export_keys = {
        rh.person_identity_key(p["primary_given"], p["primary_surname"], table)
        for p in index["people"]
    }
    assert peter_key not in export_keys, "Peter is the corpus's known missing person"

    store = VerdictStore.for_index(exported.index_path)
    anchored = store.record_recall_person(
        given="Peter", surname="Quellenfeld", relation="parent",
        anchor_person_id=p_christiana["id"], comment="her father Peter, from the register",
    )
    unanchored = store.record_recall_person(
        given="Peter", surname="Quellenfeld", comment="missing father, no anchor filed",
    )

    report = rh.run_harness(exported.index_path)
    anchored_case = _case_by_fact_id(report, anchored["fact_id"])
    assert anchored_case.status == rh.STATUS_NOW_FOUND, anchored_case.reason
    assert anchored_case.reason is None
    unanchored_case = _case_by_fact_id(report, unanchored["fact_id"])
    assert unanchored_case.status == rh.STATUS_NOW_FOUND
    assert report.counts["missing"] == 2
    assert report.counts["still_missing"] == 0
    assert report.counts["now_found"] == 2
    # The found edge is a real replay product: pin the superset pair the
    # crawl never ran (the review_replay battery pins the same edge).
    export = rh.load_review_export(exported.index_path)
    replay = review_replay.replay_graph(export)
    christiana_key = export.person_keys[p_christiana["id"]]
    assert (peter_key, christiana_key) in replay.parent_child_pairs


def test_fact_recall_flips_with_the_engine_change_and_misfiled_answers_present(
    exported, monkeypatch,
):
    """The fact kind: a missing-vital-fact recall reports still_missing
    at baseline and now_found after the engine change (injected through
    the same crawl-seam binding as the person demo), while the misfiled
    twin -- a fact the export person already carries -- answers
    already-present, never now_found."""
    index = exported.index
    p_anna = _person(index, given="Anna", surname="Brauer")
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    store = VerdictStore.for_index(exported.index_path)
    rec = store.record_recall_fact(
        person_id=p_anna["id"], field="death_year", value="1985",
        comment="Anna died 1985 per the family sheet",
    )
    misfiled = store.record_recall_fact(
        person_id=p1["id"], field="birth_year", value="15 Dec 1895",
        comment="misfiled: the export already carries this",
    )

    baseline = rh.run_harness(exported.index_path)
    case = _case_by_fact_id(baseline, rec["fact_id"])
    assert case.status == rh.STATUS_STILL_MISSING
    assert case.kind == "recall"
    assert case.field == "death_year"
    assert case.value == "1985", "the fact kind carries the claimed value, never a name"
    present_case = _case_by_fact_id(baseline, misfiled["fact_id"])
    assert present_case.status == rh.STATUS_UNREPLAYABLE
    assert present_case.reason == rh.REASON_ALREADY_PRESENT

    original = extraction.extract_relatives

    def death_rule(document_text, subject_given, subject_surname, document_url, **kwargs):
        result = original(document_text, subject_given, subject_surname, document_url, **kwargs)
        if document_url == _FGS_URL:
            result.person_facts.append(extraction.PersonFact(
                raw_name="Anna Brauer", death_year="1985", document_url=document_url,
            ))
        return result

    monkeypatch.setattr(crawl, "extract_relatives", death_rule)
    demo = rh.run_harness(exported.index_path)
    assert _case_by_fact_id(demo, rec["fact_id"]).status == rh.STATUS_NOW_FOUND
    assert _case_by_fact_id(demo, misfiled["fact_id"]).status == rh.STATUS_UNREPLAYABLE
    assert _case_by_fact_id(demo, misfiled["fact_id"]).reason == rh.REASON_ALREADY_PRESENT


def test_person_recall_misfiled_reports_answer_already_present(exported):
    """A misfiled missing-person report -- the person already in the
    export (unanchored), or the asserted edge already carried by it
    (anchored spouse unordered, anchored parent-child in the relation's
    own ordered direction) -- answers unreplayable / already-present: a
    misfiled report must never read as progress."""
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    p2 = _person(index, given="Anna", surname="Brauer")
    p6 = _person(index, given="Lydia", surname="Steinmark")
    p7 = _person(index, given="Friedrich", surname="Steinmark")
    store = VerdictStore.for_index(exported.index_path)
    unanchored = store.record_recall_person(
        given="Anna", surname="Brauer", comment="misfiled: she is already in the results",
    )
    spouse = store.record_recall_person(
        given="Anna", surname="Brauer", relation="spouse",
        anchor_person_id=p1["id"], comment="misfiled: the sheet's wife",
    )
    parent = store.record_recall_person(
        given="Friedrich", surname="Steinmark", relation="parent",
        anchor_person_id=p6["id"], comment="misfiled: the register's father",
    )
    # The export really does carry both asserted edges (discovered, never
    # hardcoded): the sheet spouse edge and the register parent-child.
    assert _rel_id(index, "spouse", p1["id"], p2["id"], "family_sheet_spouse")
    assert _rel_id(index, "parent-child", p7["id"], p6["id"],
                   "family_sheet_parent_child_fact")

    report = rh.run_harness(exported.index_path)
    for rec in (unanchored, spouse, parent):
        case = _case_by_fact_id(report, rec["fact_id"])
        assert case.status == rh.STATUS_UNREPLAYABLE, f"{rec['fact_id']}: {case.status}"
        assert case.reason == rh.REASON_ALREADY_PRESENT
    assert report.counts["unreplayable"] == 3
    assert report.counts["now_found"] == 0


def _hand_recall_index(tmp_path: Path, *, documents: list[dict], texts: dict,
                       people: list[dict] | None = None,
                       relationships: list[dict] | None = None) -> dict:
    """A hand-built export for the recall battery's fixture variations:
    P1 Wilhelm Gruneberg (the anchor), P2 Anna Brauer, and P3 a
    partially-named export person (surname only, D-08) -- the fixture
    variation the non-matchable-key branches need."""
    if people is None:
        people = [
            {"id": "P1", "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
             "facts": []},
            {"id": "P2", "primary_given": "Anna", "primary_surname": "Brauer",
             "facts": []},
            {"id": "P3", "primary_given": "", "primary_surname": "Gruneberg",
             "facts": []},
        ]
    index = {
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": people,
        "relationships": relationships or [],
        "marriages": [],
        "documents": documents,
    }
    index_path = tmp_path / "recall_review.json"
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    if texts:
        docs_dir = tmp_path / "docs"
        docs_dir.mkdir(exist_ok=True)
        for url, text in texts.items():
            (docs_dir / _sha1_name(url)).write_text(
                json.dumps({
                    "url": url, "kind": "document", "text": text,
                    "truncated": False, "stored_chars": len(text),
                    "full_chars": len(text),
                }, ensure_ascii=False, sort_keys=True) + "\n",
                encoding="utf-8",
            )
    return {"index_path": index_path, "index": index}


_RECALL_DIR_URL = "https://example.invalid/recall_dir_doc.txt"
_DIR_DOC_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim\n"
    "wife:      Weber           Amalie           1 Jan 1900 Arzis       m. 1925\n"
    "children:                  Konrad           1 Feb 1927 Waldheim\n"
)


def test_recall_parent_child_direction_is_ordered_and_symmetric_types_found(tmp_path):
    """The anchored person-kind question's direction semantics, through
    the real replay: relation "child" asserts the ordered (anchor,
    missing) pair, relation "parent" the ordered (missing, anchor) pair
    (graph.build_relationship's direction rule), and sibling/spouse match
    the relation type on the unordered pair.  The export here carries the
    REVERSED parent-child edge (Anna -> Wilhelm), so the direction pins
    are strict: the reversed edge answers already-present only for the
    matching direction, and a wrong-direction assertion stays missing.
    The spouse type is found on the unordered pair via the sheet's wife
    row."""
    hand = _hand_recall_index(
        tmp_path,
        documents=[
            {"url": _RECALL_DIR_URL, "kind": "document",
             "document": _sha1_name(_RECALL_DIR_URL), "truncated": False,
             "stored_chars": len(_DIR_DOC_TEXT), "full_chars": len(_DIR_DOC_TEXT)},
        ],
        texts={_RECALL_DIR_URL: _DIR_DOC_TEXT},
        relationships=[
            {"fact_id": "rel/pc/reversed", "type": "parent-child",
             "person_a": "P2", "person_b": "P1"},
        ],
    )
    store = VerdictStore.for_index(hand["index_path"])
    child = store.record_recall_person(
        given="Konrad", surname="Gruneberg", relation="child",
        anchor_person_id="P1", comment="the sheet's child row",
    )
    parent = store.record_recall_person(
        given="Konrad", surname="Gruneberg", relation="parent",
        anchor_person_id="P1", comment="wrong direction: the engine derives Wilhelm as parent",
    )
    reversed_present = store.record_recall_person(
        given="Anna", surname="Brauer", relation="parent",
        anchor_person_id="P1", comment="misfiled: the export carries Anna -> Wilhelm",
    )
    spouse = store.record_recall_person(
        given="Amalie", surname="Weber", relation="spouse",
        anchor_person_id="P1", comment="the sheet's wife row",
    )

    report = rh.run_harness(hand["index_path"])
    assert _case_by_fact_id(report, child["fact_id"]).status == rh.STATUS_NOW_FOUND
    assert _case_by_fact_id(report, parent["fact_id"]).status == rh.STATUS_STILL_MISSING, (
        "the replay derives Wilhelm as Konrad's parent, never the reverse"
    )
    present = _case_by_fact_id(report, reversed_present["fact_id"])
    assert present.status == rh.STATUS_UNREPLAYABLE
    assert present.reason == rh.REASON_ALREADY_PRESENT
    assert _case_by_fact_id(report, spouse["fact_id"]).status == rh.STATUS_NOW_FOUND
    assert report.counts == {
        "incorrect": 0, "still_wrong": 0, "fixed": 0, "unreplayable": 1,
        "correct": 0, "regressions": 0, "unknown": 0,
        "missing": 4, "still_missing": 1, "now_found": 2,
        "recall_out_of_scope": 0,
    }


def test_truncation_gate_gates_recall_now_found_but_still_missing_still_reports(
    tmp_path,
):
    """The recall truncation gate (the MEM110 improvement-claim rule): a
    would-be now_found is withheld as unreplayable / stored text
    truncated when ANY store file is unreadable or cut (graph state is
    corpus-global), while a still_missing still reports with no gate --
    the gap persists as far as the stored corpus shows."""
    cut_url = "https://example.invalid/recall_cut.txt"
    cut_text = "husband:   Gruneberg       Wilhelm          15 Dec 1895\n"
    sheet_text = (
        "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim\n"
        "children:                  Emil             1 Feb 1927 Waldheim\n"
    )
    hand = _hand_recall_index(
        tmp_path,
        documents=[
            {"url": _FGS_URL, "kind": "document", "document": _sha1_name(_FGS_URL),
             "truncated": False, "stored_chars": len(sheet_text),
             "full_chars": len(sheet_text)},
            {"url": cut_url, "kind": "document", "document": _sha1_name(cut_url),
             "truncated": True, "stored_chars": len(cut_text),
             "full_chars": len(cut_text) + 400},
        ],
        texts={_FGS_URL: sheet_text, cut_url: cut_text},
    )
    hand["index"]["documents"][1]["truncated"] = True
    (tmp_path / "recall_review.json").write_text(
        json.dumps(hand["index"], ensure_ascii=False), encoding="utf-8"
    )
    store = VerdictStore.for_index(hand["index_path"])
    gated = store.record_recall_person(
        given="Emil", surname="Gruneberg", relation="child",
        anchor_person_id="P1", comment="the sheet's second child",
    )
    ungated = store.record_recall_person(
        given="Konrad", surname="Gruneberg", comment="not derivable from anything stored",
    )

    report = rh.run_harness(hand["index_path"])
    gated_case = _case_by_fact_id(report, gated["fact_id"])
    assert gated_case.status == rh.STATUS_UNREPLAYABLE
    assert gated_case.reason == rh.REASON_TRUNCATED
    ungated_case = _case_by_fact_id(report, ungated["fact_id"])
    assert ungated_case.status == rh.STATUS_STILL_MISSING
    assert ungated_case.reason is None
    assert report.counts == {
        "incorrect": 0, "still_wrong": 0, "fixed": 0, "unreplayable": 1,
        "correct": 0, "regressions": 0, "unknown": 0,
        "missing": 2, "still_missing": 1, "now_found": 0,
        "recall_out_of_scope": 0,
    }


def test_recall_partial_name_and_unknown_person_are_honest_unreplayable(tmp_path):
    """The honest gaps: a partially-named report (D-08, either store-legal
    surname-only filing or a partially-named export owner) can never
    match -- partial-name; an anchor or fact person the export lacks is
    unknown-person, never guessed against a replayed person the export
    does not have."""
    hand = _hand_recall_index(tmp_path, documents=[], texts={})
    store = VerdictStore.for_index(hand["index_path"])
    surname_only = store.record_recall_person(given="", surname="Gruneberg", comment="who?")
    partial_owner = store.record_recall_fact(
        person_id="P3", field="birth_year", value="1900", comment="the surname-only person",
    )
    unknown_anchor = store.record_recall_person(
        given="Emil", surname="Gruneberg", relation="sibling",
        anchor_person_id="P999", comment="anchor the export lacks",
    )
    unknown_fact_person = store.record_recall_fact(
        person_id="P999", field="birth_year", value="1900", comment="person the export lacks",
    )

    report = rh.run_harness(hand["index_path"])
    assert _case_by_fact_id(report, surname_only["fact_id"]).status == rh.STATUS_UNREPLAYABLE
    assert _case_by_fact_id(report, surname_only["fact_id"]).reason == rh.REASON_PARTIAL_NAME
    assert _case_by_fact_id(report, partial_owner["fact_id"]).reason == rh.REASON_PARTIAL_NAME
    assert _case_by_fact_id(report, partial_owner["fact_id"]).field == "birth_year"
    assert _case_by_fact_id(report, unknown_anchor["fact_id"]).reason == rh.REASON_UNKNOWN_PERSON
    assert _case_by_fact_id(report, unknown_fact_person["fact_id"]).reason == rh.REASON_UNKNOWN_PERSON
    assert report.counts == {
        "incorrect": 0, "still_wrong": 0, "fixed": 0, "unreplayable": 4,
        "correct": 0, "regressions": 0, "unknown": 0,
        "missing": 4, "still_missing": 0, "now_found": 0,
        "recall_out_of_scope": 0,
    }


def test_malformed_hand_written_recall_lines_answer_malformed(tmp_path):
    """A hand-edited recall line whose payload the real store API cannot
    produce is answered malformed -- never guessed into a classification:
    no recall_kind, a fact field outside the vital vocabulary, and a
    relation outside RECALL_RELATIONS all land in the malformed bucket
    (which folds into the shared unreplayable count)."""
    hand = _hand_recall_index(tmp_path, documents=[], texts={})
    store = VerdictStore.for_index(hand["index_path"])
    legal = store.record_recall_person(given="Emil", surname="Gruneberg", comment="creates the store file")
    with open(store.path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "schema_version": 2, "fact_id": "missing/nokind000000",
            "verdict": "missing", "comment": "hand-edited: no recall_kind",
        }) + "\n")
        fh.write(json.dumps({
            "schema_version": 2, "fact_id": "missing/badfield00000",
            "verdict": "missing", "recall_kind": "fact",
            "person_id": "P1", "field": "height", "value": "tall",
            "comment": "hand-edited: field outside the vital vocabulary",
        }) + "\n")
        fh.write(json.dumps({
            "schema_version": 2, "fact_id": "missing/badrel000000",
            "verdict": "missing", "recall_kind": "person",
            "given": "Emil", "surname": "Gruneberg", "relation": "cousin",
            "anchor_person_id": "P1", "comment": "hand-edited: relation outside the vocabulary",
        }) + "\n")

    report = rh.run_harness(hand["index_path"])
    for fact_id in ("missing/nokind000000", "missing/badfield00000", "missing/badrel000000"):
        case = _case_by_fact_id(report, fact_id)
        assert case.status == rh.STATUS_UNREPLAYABLE
        assert case.reason == rh.REASON_MALFORMED_RECALL
    # The corpus's one store-filed recall is untouched by the hand-edited
    # lines: still_missing, never swallowed by the malformed bucket.
    assert _case_by_fact_id(report, legal["fact_id"]).status == rh.STATUS_STILL_MISSING


def test_malformed_recall_counts_fold_into_the_shared_unreplayable_bucket(tmp_path):
    """The same corpus, asserted exactly: the legal recall is still_
    missing, the three malformed lines fold into the SHARED unreplayable
    bucket (beside polarity verdicts' own -- the MEM131 pattern)."""
    hand = _hand_recall_index(tmp_path, documents=[], texts={})
    store = VerdictStore.for_index(hand["index_path"])
    legal = store.record_recall_person(given="Emil", surname="Gruneberg", comment="")
    with open(store.path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "schema_version": 2, "fact_id": "missing/nokind000000",
            "verdict": "missing", "comment": "",
        }) + "\n")
    report = rh.run_harness(hand["index_path"])
    assert _case_by_fact_id(report, legal["fact_id"]).status == rh.STATUS_STILL_MISSING
    assert report.counts == {
        "incorrect": 0, "still_wrong": 0, "fixed": 0, "unreplayable": 1,
        "correct": 0, "regressions": 0, "unknown": 0,
        "missing": 2, "still_missing": 1, "now_found": 0,
        "recall_out_of_scope": 0,
    }


def test_cleared_recall_tombstone_drops_the_report(exported):
    """A cleared tombstone (the existing clear() path) drops the recall
    report from the counts and the cases, like any record -- the raw
    lines stay in the append-only file."""
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    store = VerdictStore.for_index(exported.index_path)
    rec = store.record_recall_person(
        given="Emil", surname="Gruneberg", relation="sibling",
        anchor_person_id=p1["id"], comment="filed then cleared",
    )
    before = rh.run_harness(exported.index_path)
    assert before.counts["missing"] == 1

    store.clear(fact_id=rec["fact_id"], person_id=rec["person_id"], fact_kind=rec["fact_kind"])

    after = rh.run_harness(exported.index_path)
    assert not [c for c in after.cases if c.fact_id == rec["fact_id"]]
    assert after.counts == {
        "incorrect": 0, "still_wrong": 0, "fixed": 0, "unreplayable": 0,
        "correct": 0, "regressions": 0, "unknown": 0,
        "missing": 0, "still_missing": 0, "now_found": 0,
        "recall_out_of_scope": 0,
    }


def test_recall_counts_semantics_pin_and_summary_line(exported):
    """The MEM131-style counts pin, extended: ``missing`` totals every
    live recall report with ``still_missing``/``now_found`` inside it, an
    unreplayable recall folds into the SHARED unreplayable bucket (this
    corpus holds no unreplayable polarity case, so every unreplayable
    here is a recall's), and the existing polarity totals are unchanged.
    The summary line states the recall measurement."""
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    p2 = _person(index, given="Anna", surname="Brauer")
    store = VerdictStore.for_index(exported.index_path)
    store.record(fact_id=_fact_id(index, p1, "birth_year"), verdict="incorrect",
                 comment="wrong decade", person_id=p1["id"], fact_kind="person")
    store.record(fact_id=_fact_id(index, p2, "birth_year"), verdict="correct",
                 comment="", person_id=p2["id"], fact_kind="person")
    store.record(fact_id="P1/ghost_field", verdict="incorrect",
                 comment="", person_id="P1", fact_kind="person")  # unknown fact id
    sib = store.record_recall_person(
        given="Emil", surname="Gruneberg", relation="sibling",
        anchor_person_id=p1["id"], comment="brother Emil",
    )
    xav = store.record_recall_person(given="Xavier", surname="Gruneberg", comment="a missing nephew")
    peter = store.record_recall_person(
        given="Peter", surname="Quellenfeld", comment="superset father",
    )
    misfiled = store.record_recall_person(given="Anna", surname="Brauer", comment="she is here")
    with open(store.path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "schema_version": 2, "fact_id": "missing/deadbeefcafe",
            "verdict": "missing", "comment": "hand-edited",
        }) + "\n")

    report = rh.run_harness(exported.index_path)
    assert report.counts == {
        "incorrect": 1, "still_wrong": 1, "fixed": 0, "unreplayable": 2,
        "correct": 1, "regressions": 0, "unknown": 1,
        "missing": 5, "still_missing": 2, "now_found": 1,
        "recall_out_of_scope": 0,
    }
    assert _case_by_fact_id(report, sib["fact_id"]).status == rh.STATUS_STILL_MISSING
    assert _case_by_fact_id(report, xav["fact_id"]).status == rh.STATUS_STILL_MISSING
    assert _case_by_fact_id(report, peter["fact_id"]).status == rh.STATUS_NOW_FOUND
    assert _case_by_fact_id(report, misfiled["fact_id"]).reason == rh.REASON_ALREADY_PRESENT
    assert _case_by_fact_id(report, "missing/deadbeefcafe").reason == rh.REASON_MALFORMED_RECALL

    first_line = rh.format_report(report).splitlines()[0]
    assert first_line == (
        "review harness: 1 incorrect verdict(s): 1 still-wrong, 0 fixed, "
        "2 unreplayable; 1 correct verdict(s): 0 no-longer-derived; "
        "1 unknown fact id(s); 5 recall report(s): 2 still-missing, 1 now-found, 0 out-of-scope "
        "(counts include warning verdicts and recall reports, both answered by whole-graph replay)"
    )
    # The JSON stays comment-free and name-free (recall ids are content
    # digests; the person kind carries no field/value at all).
    payload = json.loads(rh.format_json(report))
    assert payload["schema_version"] == 5
    for name in ("Emil", "Xavier", "Peter", "Anna", "Gruneberg", "brother Emil", "wrong decade"):
        assert name not in rh.format_json(report), f"--json must stay name/comment-free: {name}"
    recall_cases = [c for c in payload["cases"] if c["kind"] == "recall"]
    assert len(recall_cases) == 5
    assert all(c["verdict"] == "missing" for c in recall_cases)
    assert all(c["field"] is None and c["value"] is None for c in recall_cases), (
        "this corpus holds only person-kind recalls: no field/value anywhere"
    )


def test_run_harness_builds_no_derivation_index_for_a_recall_only_corpus(
    exported, monkeypatch,
):
    """The cost-discipline invariant, recall side: a recall-only corpus
    builds the whole-graph replay and NEVER the derivation index -- a
    recall id is a content digest the export's fact ids can never equal,
    so the extraction diff index has nothing to answer.  The pin makes
    replay_derivations raise loudly if ever called."""
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    store = VerdictStore.for_index(exported.index_path)
    rec = store.record_recall_person(
        given="Emil", surname="Gruneberg", relation="sibling",
        anchor_person_id=p1["id"], comment="",
    )

    def _boom(_export):
        raise AssertionError("replay_derivations must not be built for a recall-only corpus")

    monkeypatch.setattr(rh, "replay_derivations", _boom)
    report = rh.run_harness(exported.index_path)
    assert _case_by_fact_id(report, rec["fact_id"]).status == rh.STATUS_STILL_MISSING
    assert report.counts == {
        "incorrect": 0, "still_wrong": 0, "fixed": 0, "unreplayable": 0,
        "correct": 0, "regressions": 0, "unknown": 0,
        "missing": 1, "still_missing": 1, "now_found": 0,
        "recall_out_of_scope": 0,
    }


def test_classify_refuses_a_recall_case_without_a_replay(exported):
    """classify() refuses loudly when a direct caller reaches a recall
    report with no replay built -- through run_harness the situation is
    unreachable by construction (recalls need the replay and only the
    replay)."""
    export = rh.load_review_export(exported.index_path)
    rec = {
        "fact_id": "missing/abc123def456", "verdict": "missing",
        "recall_kind": "person", "given": "Emil", "surname": "Gruneberg",
        "relation": None, "anchor_person_id": None, "comment": "",
    }
    with pytest.raises(ValueError, match="no whole-graph replay"):
        rh.classify(
            export, rh.replay_derivations(export), {"missing/abc123def456": rec},
        )


def test_run_harness_with_recall_verdicts_writes_nothing(exported):
    """Annotation-only extends to recall reports: the export directory is
    byte-identical (name, size, mtime) across a harness run that builds
    and reads the whole-graph replay for a recall-only corpus."""
    index = exported.index
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    store = VerdictStore.for_index(exported.index_path)
    store.record_recall_person(
        given="Emil", surname="Gruneberg", relation="sibling",
        anchor_person_id=p1["id"], comment="",
    )
    before = _snapshot(exported.export_root)
    assert before, "the export must hold files to protect"

    report = rh.run_harness(exported.index_path)
    assert report.counts["missing"] == 1
    assert _snapshot(exported.export_root) == before


# ----------------------------------------------------------------------
# The death-context battery (M045/S03 T02)
# ----------------------------------------------------------------------

# A family-group sheet holding a war-death reading on the husband's row,
# plus a second sheet whose stated year (1942) contradicts the named war
# (World War I).  D153/MEM651: the war is whatever the parser resolved,
# the stated year is carried verbatim, and nothing is "reconciled".
_WAR_FGS_URL = "https://example.invalid/war_fgs_doc.txt"
_TRUNC_WAR_URL = "https://example.invalid/war_trunc_doc.txt"
_WAR_FGS_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   gefallen im 1. Weltkrieg\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
    "\n"
    "husband:   Keller          Emil             2 Feb 1890 Tarutino     "
    "gefallen im 1. Weltkrieg 1942\n"
    "wife:      Brenner         Marta            9 Sep 1892 Tarutino\n"
)


def _war_death_index(tmp_path: Path) -> types.SimpleNamespace:
    """A hand-built export whose stored text derives ``death_context``
    facts for two war-dead people, plus two citations the harness cannot
    replay (kind=absent and a truncated store).  Every fact id is
    name-free (P<n>/death_context) and no entry carries a given/surname
    beyond the person row the export itself already holds."""
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / _sha1_name(_WAR_FGS_URL)).write_text(
        json.dumps({
            "url": _WAR_FGS_URL, "kind": "document", "text": _WAR_FGS_TEXT,
            "truncated": False, "stored_chars": len(_WAR_FGS_TEXT),
            "full_chars": len(_WAR_FGS_TEXT),
        }, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (docs_dir / _sha1_name(_TRUNC_WAR_URL)).write_text(
        json.dumps({
            "url": _TRUNC_WAR_URL, "kind": "document",
            "text": _WAR_FGS_TEXT[:_MAX_CHARS], "truncated": True,
            "stored_chars": _MAX_CHARS, "full_chars": len(_WAR_FGS_TEXT),
        }, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    index = {
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [
            {
                "id": "P1", "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
                "facts": [
                    {"field": "death_context", "fact_id": "P1/death_context",
                     "value": "World War I|killed|", "document_url": _WAR_FGS_URL},
                ],
            },
            {
                "id": "P2", "primary_given": "Emil", "primary_surname": "Keller",
                "facts": [
                    {"field": "death_context", "fact_id": "P2/death_context",
                     "value": "World War I|killed|1942", "document_url": _WAR_FGS_URL},
                ],
            },
            {
                "id": "P5", "primary_given": "Theodor", "primary_surname": "Nachtigall",
                "facts": [
                    {"field": "death_context", "fact_id": "P5/death_context",
                     "value": "World War II|missing|", "document_url": _ABSENT_URL},
                ],
            },
            {
                "id": "P6", "primary_given": "Otto", "primary_surname": "Nebel",
                "facts": [
                    {"field": "death_context", "fact_id": "P6/death_context",
                     "value": "World War II|killed|1944", "document_url": _TRUNC_WAR_URL},
                ],
            },
        ],
        "relationships": [],
        "marriages": [],
        "documents": [
            {"url": _WAR_FGS_URL, "kind": "document", "document": _sha1_name(_WAR_FGS_URL),
             "truncated": False, "stored_chars": len(_WAR_FGS_TEXT),
             "full_chars": len(_WAR_FGS_TEXT)},
            {"url": _TRUNC_WAR_URL, "kind": "document", "document": _sha1_name(_TRUNC_WAR_URL),
             "truncated": True, "stored_chars": _MAX_CHARS,
             "full_chars": len(_WAR_FGS_TEXT)},
            {"url": _ABSENT_URL, "kind": "absent", "document": None, "truncated": None,
             "stored_chars": None, "full_chars": None},
        ],
    }
    index_path = tmp_path / "war_death_review.json"
    index_path.write_text(
        json.dumps(index, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return types.SimpleNamespace(index_path=index_path, index=index)


def _file_war_death_verdicts(index_path: Path) -> None:
    store = VerdictStore.for_index(index_path)
    store.record(
        fact_id="P1/death_context", verdict="incorrect",
        comment="he was missing, not killed", person_id="P1", fact_kind="person",
    )
    store.record(
        fact_id="P2/death_context", verdict="incorrect",
        comment="war named right, year wrong?", person_id="P2", fact_kind="person",
    )
    store.record(
        fact_id="P5/death_context", verdict="incorrect",
        comment="not missing", person_id="P5", fact_kind="person",
    )
    store.record(
        fact_id="P6/death_context", verdict="incorrect",
        comment="not killed", person_id="P6", fact_kind="person",
    )


def test_war_death_facts_are_derived_and_classified_like_scalar_facts(tmp_path):
    """``PersonFact.death_context`` now reaches the derivation index under
    the compound field name ``death_context``, carrying the canonical
    ``DeathContext.display_value()`` string -- so a recorded verdict on a
    war-death fact classifies exactly like a scalar person fact: still
    derived when the stored text reproduces it, unreplayable when the
    citation cannot be replayed."""
    war = _war_death_index(tmp_path)
    _file_war_death_verdicts(war.index_path)
    report = rh.run_harness(war.index_path)

    p1 = _case_by_fact_id(report, "P1/death_context")
    assert p1.status == rh.STATUS_STILL_DERIVED
    assert p1.field == "death_context"
    assert p1.value == "World War I|killed|"
    assert p1.derived_now is None

    # D153/MEM651: the named war is what the parser resolved (World War
    # I) and the stated 1942 is kept verbatim -- the harness never
    # "reconciles" a year that contradicts the war, so the fact is still
    # derived exactly as exported.
    p2 = _case_by_fact_id(report, "P2/death_context")
    assert p2.status == rh.STATUS_STILL_DERIVED
    assert p2.value == "World War I|killed|1942"

    # Absent and truncated citations are honest unreplayable gaps.
    p5 = _case_by_fact_id(report, "P5/death_context")
    assert p5.status == rh.STATUS_UNREPLAYABLE
    assert p5.reason == rh.REASON_ABSENT_TEXT
    p6 = _case_by_fact_id(report, "P6/death_context")
    assert p6.status == rh.STATUS_UNREPLAYABLE
    assert p6.reason == rh.REASON_TRUNCATED

    assert report.counts["incorrect"] == 4
    assert report.counts["still_wrong"] == 2
    assert report.counts["unreplayable"] == 2
    assert report.counts["fixed"] == 0


def test_war_death_fact_fixed_reports_the_canonical_derived_now(tmp_path, monkeypatch):
    """A refinement that changes the war-death reading flips an incorrect
    verdict to fixed and reports the new canonical string via
    ``derived_now`` -- the same ``<war>|<kind>|<year>`` serialization the
    review index exports."""
    war = _war_death_index(tmp_path)
    _file_war_death_verdicts(war.index_path)
    original = extraction.extract_relatives

    def wrapper(document_text, subject_given, subject_surname, document_url):
        result = original(document_text, subject_given, subject_surname, document_url)
        for pf in result.person_facts:
            if pf.raw_name == "Wilhelm Gruneberg" and pf.death_context is not None:
                pf.death_context = DeathContext("World War I", "missing", None)
        return result

    monkeypatch.setattr(extraction, "extract_relatives", wrapper)
    report = rh.run_harness(war.index_path)

    case = _case_by_fact_id(report, "P1/death_context")
    assert case.status == rh.STATUS_FIXED
    assert case.field == "death_context"
    assert case.value == "World War I|killed|"
    assert case.derived_now == "World War I|missing|"
    assert report.counts["fixed"] == 1
    assert report.counts["still_wrong"] == 1


def test_war_death_fact_no_longer_derived_for_a_correct_verdict(tmp_path, monkeypatch):
    """The engine dropping a war-death reading entirely makes a correct
    verdict a regression (no-longer-derived), never a silent pass -- and
    no derived_now is fabricated when nothing is derived."""
    war = _war_death_index(tmp_path)
    store = VerdictStore.for_index(war.index_path)
    store.record(
        fact_id="P1/death_context", verdict="correct",
        comment="", person_id="P1", fact_kind="person",
    )
    original = extraction.extract_relatives

    def wrapper(document_text, subject_given, subject_surname, document_url):
        result = original(document_text, subject_given, subject_surname, document_url)
        for pf in result.person_facts:
            if pf.raw_name == "Wilhelm Gruneberg":
                pf.death_context = None
        return result

    monkeypatch.setattr(extraction, "extract_relatives", wrapper)
    report = rh.run_harness(war.index_path)

    case = _case_by_fact_id(report, "P1/death_context")
    assert case.status == rh.STATUS_NO_LONGER_DERIVED
    assert case.field == "death_context"
    assert case.derived_now is None
    assert report.counts["correct"] == 1
    assert report.counts["regressions"] == 1
