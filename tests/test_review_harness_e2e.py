"""The flip demo over a real reviewed export, at the product surface
(S04 T03): every harness run in this file goes through the real CLI
entry point (``cli.main(["review-harness", ...])``), because the demo
claim is about the operator's command, not the library call.

Fixture strategy (the MEM033 pattern of tests/test_review_explorer_e2e.py
and tests/test_review_harness.py): a REAL export is built through the
real CLI with the transport stubbed (``crawl.discover_form`` /
``crawl.search_all_categories`` / ``crawl.fetch_document`` monkeypatched
-- the orchestrator runs against stub transport, the logic under test is
never mocked), with the register document surfaced for Lydia Steinmark
so register-derived person facts and the register parent-child edge are
verdict-able.  Verdicts are filed with the REAL store API
(``review_verdicts.VerdictStore``): five incorrect with comments across
all three fact kinds plus three correct.  Synthetic pool names only
(INV-05).

The flip demo, in both directions:

- baseline (engine unchanged) -> every incorrect verdict still-wrong,
  every correct verdict still derived: the harness reproduces the
  export's own derivation from the stored text;
- refinement (a wrapper on ``extraction.extract_relatives`` that stops
  deriving one stored wrong fact) -> that case flips to fixed, the
  still-wrong count drops by exactly one, and the --json counts reflect
  the drop;
- deliberately broken (from the refined state, a regression of the
  refinement that re-emits the exact wrong fact) -> the case flips back
  to still-wrong and the counts return to baseline;
- measurable refinement shape (a refinement that changes the derived
  value rather than suppressing it) -> the old verdict is fixed and
  ``derived_now`` carries the new value.
"""

from __future__ import annotations

import json
import logging
import types
from pathlib import Path

import pytest

from odessa_tool import cli, crawl, extraction
from odessa_tool import review_harness as rh
from odessa_tool.models import SearchHit
from odessa_tool.review_verdicts import VerdictStore

_FGS_URL = "https://example.invalid/flip_fgs_doc.txt"
_REG_URL = "https://example.invalid/flip_reg_doc.txt"
_PROSE_URL = "https://example.invalid/flip_prose_doc.txt"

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


# A columnar vital register with the parser's required minimum of 5 data
# rows.  Subject-relevant row: Lydia Steinmark (father Sterbweiderich, mother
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
# search (a prose-pattern relationship fact, pattern en_married) -- this
# is what queues Lydia for her own search, whose search then surfaces the
# register document.
_PROSE_TEXT = "Heinrich Gruneberg married Lydia Steinmark in 1926.\n"

_INDEX_NAME = "GruneWoltdamm_Wilhelm_review.json"

_COMMENT_P1 = "flip demo: birth year off by a decade"
_COMMENT_MARRIAGE = "flip demo: married 1923, not 1922"
_COMMENT_REG_EDGE = "flip demo: wrong father for Lydia"
_COMMENT_P6 = "flip demo: should be 1905"
_COMMENT_PROSE_EDGE = "flip demo: Heinrich did not marry Lydia"

_BASELINE_COUNTS = {
    "incorrect": 5, "still_wrong": 5, "fixed": 0, "unreplayable": 0,
    "correct": 3, "regressions": 0, "unknown": 0,
}

_REFINED_COUNTS = {
    "incorrect": 5, "still_wrong": 4, "fixed": 1, "unreplayable": 0,
    "correct": 3, "regressions": 0, "unknown": 0,
}


# ----------------------------------------------------------------------
# Stub transport + fixture
# ----------------------------------------------------------------------


def _stub_transport(monkeypatch) -> None:
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Wilhelm", "Gruneberg"):
            return [
                SearchHit(document_url=_FGS_URL, snippet=_FGS_TEXT),
                SearchHit(document_url=_REG_URL, snippet=_REG_TEXT),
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
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)


@pytest.fixture()
def reviewed(monkeypatch, tmp_path: Path, capsys) -> types.SimpleNamespace:
    """A real review export built through the real CLI with stubbed
    transport, with the fixture's verdict corpus filed through the REAL
    store API: five incorrect (with comments) across all three fact kinds
    plus three correct.

    The CLI's DEBUG log-file handler is detached afterwards (the MEM103
    gotcha): the review-harness path never calls setup_logging (it
    dispatches before it, like review-serve), so a real harness invocation
    runs with no file handler.  The crawl leg's captured console output is
    consumed here so each test's readouterr sees only its own
    review-harness invocation."""
    _stub_transport(monkeypatch)
    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "review", "--yes",
    ]) == 0
    odessa_logger = logging.getLogger("odessa")
    for handler in list(odessa_logger.handlers):
        odessa_logger.removeHandler(handler)
        handler.close()
    capsys.readouterr()  # drop the crawl leg's console output

    index_path = tmp_path / _INDEX_NAME
    assert index_path.is_file(), "the CLI run must produce the review index"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    p1 = _person(index, given="Wilhelm", surname="Gruneberg", birth_year="15 Dec 1895")
    p6 = _person(index, given="Lydia", surname="Steinmark")
    comments, correct_ids = _file_reviewed_corpus(index, index_path)
    return types.SimpleNamespace(
        index_path=index_path,
        index=index,
        comments=comments,
        correct_ids=correct_ids,
        p1_birth_year=_fact_id(index, p1, "birth_year"),
        p6_birth_year=_fact_id(index, p6, "birth_year"),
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
    assert len(index["marriages"]) == 1, "the fixture has exactly one marriage"
    return next(f["fact_id"] for f in index["marriages"][0]["facts"] if f["field"] == field)


def _file_reviewed_corpus(index: dict, index_path: Path) -> tuple[dict[str, str], list[str]]:
    """File the flip-demo corpus with the REAL store API: five incorrect
    (with comments) across all three fact kinds plus three correct.
    Returns ({incorrect fact_id: comment}, [correct fact_id, ...])."""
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
    store = VerdictStore.for_index(index_path)
    for fact_id, person_id, comment in incorrect:
        store.record(
            fact_id=fact_id, verdict="incorrect", comment=comment,
            person_id=person_id, fact_kind="person",
        )
    for fact_id, person_id in correct:
        store.record(
            fact_id=fact_id, verdict="correct", comment="",
            person_id=person_id, fact_kind="person",
        )
    return {fact_id: comment for fact_id, _, comment in incorrect}, [
        fact_id for fact_id, _ in correct
    ]


# ----------------------------------------------------------------------
# CLI-level runners and report readers
# ----------------------------------------------------------------------


def _run_harness(capsys, index_path: Path, *, json_mode: bool = False) -> str:
    """One real ``cli.main(["review-harness", ...])`` run: exit 0, silent
    stderr, the report on stdout."""
    argv = ["review-harness", str(index_path)] + (["--json"] if json_mode else [])
    exit_code = cli.main(argv)
    captured = capsys.readouterr()
    assert exit_code == 0, f"review-harness exited {exit_code}"
    assert captured.err == "", f"happy-path stderr must stay silent: {captured.err!r}"
    return captured.out


def _case_line(out: str, fact_id: str) -> str:
    """The one human-report line for a fact id (report lines start with
    the name-free fact id, then a space)."""
    lines = [line for line in out.splitlines() if line.startswith(f"{fact_id} ")]
    assert len(lines) == 1, f"expected exactly one report line for {fact_id}: {lines}"
    return lines[0]


def _json_case(payload: dict, fact_id: str) -> dict:
    matches = [case for case in payload["cases"] if case["fact_id"] == fact_id]
    assert len(matches) == 1, f"expected exactly one --json case for {fact_id}"
    return matches[0]


# ----------------------------------------------------------------------
# Engine-change wrappers -- each is a monkeypatch of the REAL
# extract_relatives through the module namespace, the exact seam the
# harness's call-time dispatch picks up with zero harness changes.
# ----------------------------------------------------------------------


def _install_refinement(monkeypatch) -> None:
    """A refinement that stops deriving one stored wrong fact: the
    misparsed Wilhelm Gruneberg birth-year row is dropped from every
    extraction result, so the engine no longer emits that exact fact
    from any stored document."""
    original = extraction.extract_relatives

    def refined(document_text, subject_given, subject_surname, document_url):
        result = original(document_text, subject_given, subject_surname, document_url)
        result.person_facts = [
            pf for pf in result.person_facts
            if not (pf.raw_name == "Wilhelm Gruneberg" and pf.birth_year == "15 Dec 1895")
        ]
        return result

    monkeypatch.setattr(extraction, "extract_relatives", refined)


def _install_broken_refinement(monkeypatch) -> None:
    """From the refined state, the deliberately broken change: the next
    iteration of the refinement reintroduces the misparse, and the exact
    wrong fact is emitted again."""
    original = extraction.extract_relatives

    def broken(document_text, subject_given, subject_surname, document_url):
        result = original(document_text, subject_given, subject_surname, document_url)
        result.person_facts = [
            pf for pf in result.person_facts
            if not (pf.raw_name == "Wilhelm Gruneberg" and pf.birth_year == "15 Dec 1895")
        ]
        # The regression: the wrong value is emitted again.
        result.person_facts.append(extraction.PersonFact(
            raw_name="Wilhelm Gruneberg", birth_year="15 Dec 1895",
            document_url=document_url,
        ))
        return result

    monkeypatch.setattr(extraction, "extract_relatives", broken)


def _install_changed_value_refinement(monkeypatch) -> None:
    """A refinement of the other measurable shape: it does not suppress
    the wrong fact, it changes the derived value (the register row's year
    is now read correctly).  The old value is no longer derived and the
    new value takes its place."""
    original = extraction.extract_relatives

    def refined(document_text, subject_given, subject_surname, document_url):
        result = original(document_text, subject_given, subject_surname, document_url)
        for pf in result.person_facts:
            if pf.raw_name == "Lydia Steinmark" and pf.birth_year == "20 Oct 1904":
                pf.birth_year = "1905"
        return result

    monkeypatch.setattr(extraction, "extract_relatives", refined)


# ----------------------------------------------------------------------
# The flip demo
# ----------------------------------------------------------------------


def test_baseline_engine_unchanged_every_incorrect_verdict_still_wrong(reviewed, capsys):
    """Baseline honesty at the product surface: with the engine unchanged
    since the export, every incorrect verdict reports still-wrong and
    every correct verdict is still derived -- the export's own derivation
    reproduced, with exact counts in both report forms."""
    human = _run_harness(capsys, reviewed.index_path)
    assert human.splitlines()[0] == (
        "review harness: 5 incorrect verdict(s): 5 still-wrong, 0 fixed, 0 unreplayable; "
        "3 correct verdict(s): 0 no-longer-derived; 0 unknown fact id(s)"
    )
    for fact_id, comment in reviewed.comments.items():
        line = _case_line(human, fact_id)
        assert f"-> {rh.STATUS_STILL_DERIVED}" in line, (
            f"{fact_id} should still be derived at baseline: {line}"
        )
        assert f"comment: {comment}" in line, "the human report keeps the reviewer's comment"
    for fact_id in reviewed.correct_ids:
        assert f"-> {rh.STATUS_STILL_DERIVED}" in _case_line(human, fact_id)

    json_out = _run_harness(capsys, reviewed.index_path, json_mode=True)
    payload = json.loads(json_out)
    assert payload["schema_version"] == 1
    assert payload["counts"] == _BASELINE_COUNTS
    assert [case["status"] for case in payload["cases"]] == [
        rh.STATUS_STILL_DERIVED
    ] * len(payload["cases"])
    for comment in reviewed.comments.values():
        assert comment not in json_out, "--json is comment-free"


def test_refinement_drops_exactly_one_still_wrong_case(reviewed, monkeypatch, capsys):
    """A refinement that stops deriving one stored wrong fact: that case
    flips to fixed, the still-wrong count drops by exactly one, every
    other verdict keeps its baseline classification, and the --json
    counts reflect the drop."""
    baseline = json.loads(_run_harness(capsys, reviewed.index_path, json_mode=True))
    assert baseline["counts"] == _BASELINE_COUNTS

    _install_refinement(monkeypatch)
    refined = json.loads(_run_harness(capsys, reviewed.index_path, json_mode=True))
    assert refined["counts"] == _REFINED_COUNTS, "the still-wrong count drops by exactly one"

    target = _json_case(refined, reviewed.p1_birth_year)
    assert target["status"] == rh.STATUS_FIXED
    assert target["verdict"] == "incorrect"
    # The engine derives no other birth-year value for this identity key,
    # so there is no derived_now to show.
    assert target["derived_now"] is None
    for fact_id in reviewed.comments:
        if fact_id != reviewed.p1_birth_year:
            other = _json_case(refined, fact_id)
            assert other["status"] == rh.STATUS_STILL_DERIVED, (
                f"{fact_id} must be untouched by the refinement: {other}"
            )
    for case in refined["cases"]:
        if case["verdict"] == "correct":
            assert case["status"] == rh.STATUS_STILL_DERIVED

    # The human form of the same refined run shows the flip.
    human = _run_harness(capsys, reviewed.index_path)
    assert human.splitlines()[0] == (
        "review harness: 5 incorrect verdict(s): 4 still-wrong, 1 fixed, 0 unreplayable; "
        "3 correct verdict(s): 0 no-longer-derived; 0 unknown fact id(s)"
    )
    assert f"-> {rh.STATUS_FIXED}" in _case_line(human, reviewed.p1_birth_year)
    for fact_id in reviewed.comments:
        if fact_id != reviewed.p1_birth_year:
            assert f"-> {rh.STATUS_STILL_DERIVED}" in _case_line(human, fact_id)


def test_deliberately_broken_engine_returns_the_counts_to_baseline(reviewed, monkeypatch, capsys):
    """From the refined state, a deliberately broken extraction change
    re-emits the exact wrong fact: the case flips back to still-wrong and
    the counts return to baseline -- the harness measures the engine in
    both directions."""
    baseline = json.loads(_run_harness(capsys, reviewed.index_path, json_mode=True))
    assert baseline["counts"] == _BASELINE_COUNTS

    _install_refinement(monkeypatch)
    refined = json.loads(_run_harness(capsys, reviewed.index_path, json_mode=True))
    assert refined["counts"] == _REFINED_COUNTS

    _install_broken_refinement(monkeypatch)
    broken = json.loads(_run_harness(capsys, reviewed.index_path, json_mode=True))
    assert broken["counts"] == baseline["counts"], (
        "the broken change must return every count to the baseline"
    )
    flipped_back = _json_case(broken, reviewed.p1_birth_year)
    assert flipped_back["status"] == rh.STATUS_STILL_DERIVED
    assert flipped_back["derived_now"] is None

    human = _run_harness(capsys, reviewed.index_path)
    assert human.splitlines()[0] == (
        "review harness: 5 incorrect verdict(s): 5 still-wrong, 0 fixed, 0 unreplayable; "
        "3 correct verdict(s): 0 no-longer-derived; 0 unknown fact id(s)"
    )
    assert f"-> {rh.STATUS_STILL_DERIVED}" in _case_line(human, reviewed.p1_birth_year)


def test_changed_value_refinement_reports_derived_now(reviewed, monkeypatch, capsys):
    """A refinement that changes the derived value rather than
    suppressing it: the old verdict is fixed and ``derived_now`` carries
    the new value -- visible in --json and on the human case line."""
    baseline = json.loads(_run_harness(capsys, reviewed.index_path, json_mode=True))
    assert baseline["counts"] == _BASELINE_COUNTS
    target = _json_case(baseline, reviewed.p6_birth_year)
    assert target["value"] == "20 Oct 1904", "the fixture pins the wrong register value"

    _install_changed_value_refinement(monkeypatch)
    refined = json.loads(_run_harness(capsys, reviewed.index_path, json_mode=True))
    assert refined["counts"] == _REFINED_COUNTS

    case = _json_case(refined, reviewed.p6_birth_year)
    assert case["status"] == rh.STATUS_FIXED
    assert case["verdict"] == "incorrect"
    assert case["derived_now"] == "1905", "derived_now carries the new derived value"
    for fact_id in reviewed.comments:
        if fact_id != reviewed.p6_birth_year:
            other = _json_case(refined, fact_id)
            assert other["status"] == rh.STATUS_STILL_DERIVED, (
                f"{fact_id} must be untouched by the changed-value refinement: {other}"
            )

    human = _run_harness(capsys, reviewed.index_path)
    assert human.splitlines()[0] == (
        "review harness: 5 incorrect verdict(s): 4 still-wrong, 1 fixed, 0 unreplayable; "
        "3 correct verdict(s): 0 no-longer-derived; 0 unknown fact id(s)"
    )
    line = _case_line(human, reviewed.p6_birth_year)
    assert f"-> {rh.STATUS_FIXED}" in line
    assert "derived_now=1905" in line