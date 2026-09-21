"""The offline replay harness (S04 T01): loader, replay engine, verdict
classifier, report model.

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
"""

from __future__ import annotations

import hashlib
import json
import types
from pathlib import Path

import pytest

from odessa_tool import cli, crawl, extraction, registers, review_harness as rh
from odessa_tool.models import SearchHit
from odessa_tool.review_export import _document_filename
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
# Subject-relevant row: Lydia Steinmark (father Sterbweiderich, mother
# Quellenfeld Christiana); the rest are in-pool filler rows.
_REG_TEXT = (
    "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
    "\n"
    "Last, First                   Date         Year Place      Father          "
    "Mother                   Film/It\n"
    + _reg_row("Steinmark, Lydia", "20 Oct 1904", "Neu Arcis", "Sterbweiderich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Magdalene", "18 Jan 1908", "Neu Arcis", "Sterbweiderich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Heinrich", "5 Apr 1902", "Neu Arcis", "Sterbweiderich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Wilhelm", "9 Sep 1906", "Neu Arcis", "Sterbweiderich",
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

_INDEX_NAME = "GruneWoltdamm_Wilhelm_review.json"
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
    muddy the annotation-only proof."""
    import logging

    _stub_transport(monkeypatch)
    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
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
    p7 = _person(index, given="Sterbweiderich", surname="Steinmark")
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
        "3 correct verdict(s): 0 no-longer-derived; 0 unknown fact id(s)"
    )
    # Per-case lines follow, keyed by name-free fact ids, and carry the
    # reviewer's comment.
    assert any("off by a decade" in line for line in human.splitlines()[1:])

    payload = json.loads(rh.format_json(report))
    assert payload["schema_version"] == 1
    assert payload["counts"] == report.counts
    assert [c["fact_id"] for c in payload["cases"]] == sorted(
        c["fact_id"] for c in payload["cases"]
    )
    assert "comment" not in rh.format_json(report), "--json is comment-free"
    assert "off by a decade" not in rh.format_json(report)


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
    for fact_id, comment in incorrect_ids.items():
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
    p7 = _person(exported.index, given="Sterbweiderich", surname="Steinmark")
    register_person = _fact_id(exported.index, p6, "birth_year")
    register_edge = _rel_id(exported.index, "parent-child", p7["id"], p6["id"],
                            "family_sheet_parent_child_fact")
    assert register_person in incorrect_ids
    assert register_person.rsplit("/", 1)[0] == p6["id"]

    def empty_candidates(document_text, subject_given, subject_surname, document_url):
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
            {"id": "P4", "primary_given": "Sterbweiderich", "primary_surname": "Steinmark",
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


# ----------------------------------------------------------------------
# Truncated stored text
# ----------------------------------------------------------------------


def test_truncated_stored_text_is_honestly_unreplayable(monkeypatch, tmp_path: Path):
    """A real CLI run with --review-max-document-chars tuned small: facts
    whose row falls beyond the cut are unreplayable (stored text
    truncated -- never claimed fixed from partial text), while facts
    whose row survives the cut stay still_derived."""
    _stub_transport(monkeypatch)
    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
        "--review-max-document-chars", str(_MAX_CHARS),
    ]) == 0
    import logging
    for handler in list(logging.getLogger("odessa").handlers):
        logging.getLogger("odessa").removeHandler(handler)
        handler.close()
    index_path = tmp_path / _INDEX_NAME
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
    p7 = _person(index, given="Sterbweiderich", surname="Steinmark")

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
    path.write_text(json.dumps({"schema_version": 2, "documents_dir": "docs"}), encoding="utf-8")
    with pytest.raises(ValueError, match="schema_version"):
        rh.load_review_export(path)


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

def test_warning_verdicts_classify_as_unreplayable_sanity_not_extraction(tmp_path):
    """A verdict filed on an INV-03 warning (`warn/...`) is honestly
    unanswerable: the per-document replay (D039) has no whole-graph state
    to re-run sanity against, so the case reports unreplayable with the
    sanity reason -- never still-wrong, never guessed."""
    index_path = tmp_path / "warn_review.json"
    note = (
        "Not linking X Y as parent of Wilhelm Gruneberg: child already has 2 recorded "
        "parents (pattern family_sheet_parent_child_fact, source " + _FGS_URL + ")"
    )
    wid = "warn/P1/" + hashlib.sha1(f"P1\x00{note}".encode("utf-8")).hexdigest()[:12]
    index = {
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [{
            "id": "P1", "primary_given": "Wilhelm", "primary_surname": "Gruneberg",
            "facts": [],
            "warnings": [{
                "fact_id": wid, "text": note, "document_url": _FGS_URL,
                "document": _sha1_name(_FGS_URL),
            }],
        }],
        "relationships": [], "marriages": [],
        "documents": [
            {"url": _FGS_URL, "kind": "document", "document": _sha1_name(_FGS_URL),
             "truncated": False, "stored_chars": len(_FGS_TEXT),
             "full_chars": len(_FGS_TEXT)},
        ],
    }
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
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
    store.record(fact_id=wid, verdict="incorrect",
                 comment="the rejection was a false positive", person_id="P1",
                 fact_kind="warning")
    report = rh.run_harness(index_path)
    assert report.counts["unreplayable"] == 1
    case = report.cases[0]
    assert case.fact_id == wid
    assert case.kind == "warning"
    assert case.status == "unreplayable"
    assert case.reason == rh.REASON_SANITY
    assert case.document_url == _FGS_URL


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
    assert after.counts["still_wrong"] == 0
