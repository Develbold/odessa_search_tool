"""Docs-vs-code consistency for the M049 review explorer and kinship DOT.

README.md and docs/open_tasks.md must quote the renamed Facts tab, its seven
state chips (``open``, ``still-missing recall``, ``correct``, ``incorrect``,
``unsure``, ``stale``, ``cleared``), the folded-recall rule, the Verdict
summary drill-down and the subject-perspective spokes-only DOT with the
measured 407/406 shape.  This suite fails when the docs drift from
``odessa_tool.review_explorer``'s ``OPEN_CHIP_LABELS`` /
``OPEN_CHIP_EXPLANATIONS`` (parsed from the embedded shell, never hardcoded)
or from ``kinship.write_kinship_dot``'s spokes-only writer.

M066/S04 adds the review-progress contract: README's "Review progress: the
states, the scope and the finish line" section and docs/open_tasks.md
section 76 must name the states, the default scope (read from
``review_explorer.DEFAULT_PROGRESS_SCOPE``, never hardcoded), the finish line
``open + unsure = 0``, the warnings-as-debug-metric rule and the
migration-on-recrawl policy, so the prose cannot drift from the payload.

Style notes (mirroring tests/test_docs_search_order.py): assert load-bearing
short phrases, never whole sentences; read docs from an explicit repo-root
path derived from ``__file__``, never the cwd.  Both files are tracked.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from odessa_tool.review_explorer import (
    ALL_FACTS_SCOPE,
    DEFAULT_PROGRESS_SCOPE,
    _SHELL_HTML,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_README_PATH = _REPO_ROOT / "README.md"
_OPEN_TASKS_PATH = _REPO_ROOT / "docs" / "open_tasks.md"

_PAIR_RE = re.compile(r'(\w+):\s*"([^"]*)"')

_PROGRESS_HEADING = (
    "#### Review progress: the states, the scope and the finish line"
)


def _readme() -> str:
    return _README_PATH.read_text(encoding="utf-8")


def _open_tasks() -> str:
    return _OPEN_TASKS_PATH.read_text(encoding="utf-8")


def _js_object(name: str) -> dict[str, str]:
    """Parse a one-level ``var NAME = {key: "value", ...};`` block from the
    embedded review-explorer shell.  Deriving the expected strings from the
    code is what makes drift loud: a renamed chip label the docs do not
    follow fails here."""
    match = re.search(r"var " + name + r" = \{([^}]*)\};", _SHELL_HTML)
    assert match is not None, (
        f"review_explorer's shell no longer defines {name} -- the docs "
        "contract has no code to pin"
    )
    pairs = _PAIR_RE.findall(match.group(1))
    assert len(pairs) == 7, f"{name} no longer carries the seven states: {pairs!r}"
    return dict(pairs)


def _section_45() -> str:
    """docs/open_tasks.md's section 45 block (to the next top-level ##)."""
    text = _open_tasks()
    assert "## 45." in text, (
        "docs/open_tasks.md lost section 45 -- the M049 measured baselines "
        "(Facts-tab vocabulary, Facts rename, Verdict drill-down, 407/406 DOT) "
        "are no longer recorded"
    )
    start = text.index("## 45.")
    end = text.find("\n## ", start + 1)
    return text[start:] if end == -1 else text[start:end]


def _flat(text: str) -> str:
    """Collapse whitespace so line wrapping never breaks a phrase assert."""
    return " ".join(text.split())


def _readme_progress_section() -> str:
    """README.md's M066/S04 review-progress block (to the next #### or ###)."""
    text = _readme()
    assert _PROGRESS_HEADING in text, (
        "README.md lost the review-progress heading "
        f"{_PROGRESS_HEADING!r} -- the states/scope/finish-line definitions "
        "are no longer documented in one operator-facing place"
    )
    start = text.index(_PROGRESS_HEADING)
    end = text.find("\n#### ", start + 1)
    if end == -1:
        end = text.find("\n### ", start + 1)
    section = text[start:] if end == -1 else text[start:end]
    return _flat(section)


def _section_76() -> str:
    """docs/open_tasks.md's section 76 block (to the next top-level ##)."""
    text = _open_tasks()
    assert "## 76." in text, (
        "docs/open_tasks.md lost section 76 -- the M066/S04 progress "
        "definitions, measured before-numbers and repair command are no "
        "longer recorded"
    )
    start = text.index("## 76.")
    end = text.find("\n## ", start + 1)
    section = text[start:] if end == -1 else text[start:end]
    return _flat(section)


def test_readme_quotes_the_facts_tab_and_distinctive_chip_labels():
    text = _readme()
    assert "Facts tab" in text, (
        "README.md no longer names the renamed visible tab 'Facts tab' "
        "(the route stays ?tab=open, but the rendered label is Facts)"
    )
    labels = _js_object("OPEN_CHIP_LABELS")
    for state in ("recall", "correct", "incorrect"):
        assert labels[state] in text, (
            f"README.md no longer quotes the {state} chip label "
            f"{labels[state]!r} from review_explorer.OPEN_CHIP_LABELS"
        )


def test_readme_quotes_the_folded_recall_rule():
    assert "folded still-missing recall" in _readme(), (
        "README.md no longer explains that a 'recall on judged fact' row is a "
        "folded still-missing recall whose export fact was later adjudicated"
    )


def test_docs_quote_every_chip_label_including_unsure():
    """M066/S01: the new ``unsure`` chip is documented in README and
    docs/open_tasks.md section 45 like every other live state."""
    labels = _js_object("OPEN_CHIP_LABELS")
    assert labels["unsure"] == "unsure"
    assert labels["unsure"] in _readme()
    assert labels["unsure"] in _section_45()


def test_readme_quotes_the_verdict_summary_drill_down():
    text = _readme()
    assert "Verdict summary" in text, (
        "README.md no longer names the 'Verdict summary' tab"
    )
    assert "list the adjudicated facts" in text, (
        "README.md no longer says the correct/incorrect counts list the "
        "adjudicated facts behind the count in place"
    )


def test_readme_quotes_the_subject_perspective_dot_shape():
    text = _readme()
    assert "407" in text and "406" in text, (
        "README.md no longer records the measured reference-corpus kinship shape "
        "(407 nodes / 406 spokes)"
    )
    assert "spokes-only" in text, (
        "README.md no longer describes the kinship DOT as a spokes-only star"
    )


def test_open_tasks_section_45_records_the_facts_vocabulary():
    section = _section_45()
    for label in _js_object("OPEN_CHIP_LABELS").values():
        assert label in section, (
            f"docs/open_tasks.md section 45 no longer quotes chip label "
            f"{label!r} from review_explorer.OPEN_CHIP_LABELS"
        )
    for meaning in _js_object("OPEN_CHIP_EXPLANATIONS").values():
        assert meaning in section, (
            f"docs/open_tasks.md section 45 no longer quotes the chip "
            f"meaning {meaning!r} from review_explorer.OPEN_CHIP_EXPLANATIONS"
        )
    assert "folded" in section, (
        "docs/open_tasks.md section 45 no longer records the folded-recall rule"
    )


def test_open_tasks_section_45_records_the_dot_baseline():
    section = _section_45()
    assert "407" in section and "406" in section, (
        "docs/open_tasks.md section 45 no longer records the measured "
        "407-node / 406-spoke subject-perspective DOT baseline"
    )
    assert "spokes" in section, (
        "docs/open_tasks.md section 45 no longer describes the DOT as spokes"
    )
    assert "section 44" in section, (
        "docs/open_tasks.md section 45 no longer cross-references section 44 "
        "as the historical M043 relationship-edge baseline"
    )


def test_kinship_dot_writer_stays_spokes_only():
    from odessa_tool import kinship

    source = Path(kinship.__file__).read_text(encoding="utf-8")
    assert "spokes-only" in source, (
        "kinship.write_kinship_dot no longer describes the chart as a "
        "spokes-only star -- README's measured 407/406 claim is now stale"
    )


# -- M066/S04: the scoped finish line, pinned against the payload ----------


def test_readme_progress_section_names_the_default_scope_from_the_code():
    """The manual must name the scope the payload actually defaults to.

    The expectation is imported from ``review_explorer``, so renaming
    ``DEFAULT_PROGRESS_SCOPE`` without updating README fails here instead of
    leaving a doc that points at a scope the code no longer counts.
    """
    section = _readme_progress_section()
    assert DEFAULT_PROGRESS_SCOPE in section, (
        f"README.md's review-progress section no longer names the default "
        f"scope {DEFAULT_PROGRESS_SCOPE!r} that "
        "review_explorer.DEFAULT_PROGRESS_SCOPE resolves an unnamed call to"
    )
    assert ALL_FACTS_SCOPE in section, (
        f"README.md's review-progress section no longer names the unscoped "
        f"view {ALL_FACTS_SCOPE!r} the payload reports instead of null"
    )


def test_readme_progress_section_lists_the_states_and_cleared_as_undo():
    section = _readme_progress_section()
    for state in ("**open**", "**unsure**", "**correct**", "**incorrect**", "**cleared**"):
        assert state in section, (
            f"README.md's review-progress section no longer lists the {state} "
            "state -- the four live states and the cleared tombstone are the "
            "vocabulary the payload counts"
        )
    assert "undo" in section, (
        "README.md's review-progress section no longer says cleared is an "
        "undo rather than a judgment (the S01 vocabulary rule)"
    )


def test_readme_progress_section_states_the_finish_line_and_people_done():
    section = _readme_progress_section()
    assert "open + unsure = 0" in section, (
        "README.md's review-progress section no longer states the finish line "
        "'open + unsure = 0' (D203/R113)"
    )
    for phrase in ("every fact touching them", "not-done", "people done"):
        assert phrase in section, (
            f"README.md's review-progress section no longer says {phrase!r}; "
            "the person-done rule and its printed pair must stay beside the "
            "finish line"
        )
    assert "finish line: open " in _SHELL_HTML, (
        "README.md documents the printed finish line but the summary shell no "
        "longer renders 'finish line: open ...'"
    )


def test_readme_progress_section_keeps_warnings_a_debug_metric():
    section = _readme_progress_section()
    for phrase in ("debug metric", "never judged", "never in the denominator"):
        assert phrase in section, (
            f"README.md's review-progress section no longer says warnings are "
            f"{phrase!r}; D203/memory MEM126 make them a debug metric that "
            "creates no review obligation"
        )


def test_readme_progress_section_states_the_migration_on_recrawl_policy():
    section = _readme_progress_section()
    for phrase in (
        "re-anchors the verdict sidecar by default",
        "`--no-verdict-migration`",
        "second run appends nothing",
        "Carrying verdicts across a re-crawl",
    ):
        assert phrase in section, (
            f"README.md's review-progress section no longer states {phrase!r}; "
            "a re-crawl must not silently drop a judgment from the finish line"
        )


def test_open_tasks_section_76_records_the_progress_definitions():
    section = _section_76()
    assert DEFAULT_PROGRESS_SCOPE in section, (
        f"docs/open_tasks.md section 76 no longer names the default scope "
        f"{DEFAULT_PROGRESS_SCOPE!r}"
    )
    assert ALL_FACTS_SCOPE in section, (
        "docs/open_tasks.md section 76 no longer names the unscoped view"
    )
    assert "open + unsure = 0" in section, (
        "docs/open_tasks.md section 76 no longer states the finish line"
    )
    assert "undo" in section and "debug metric" in section, (
        "docs/open_tasks.md section 76 no longer records cleared-as-undo and "
        "warnings-as-a-debug-metric"
    )


def test_open_tasks_section_76_records_the_measured_before_numbers():
    section = _section_76()
    for phrase in ("527", "31,123", "1,803", "16 of 165", "226 verdicts/day"):
        assert phrase in section, (
            f"docs/open_tasks.md section 76 no longer records the measured "
            f"before-number {phrase!r} from D203 -- the 'before' baseline "
            "cannot be reconstructed without it"
        )


def test_open_tasks_section_76_records_the_repair_command():
    section = _section_76()
    assert "review-migrate --index odessa_results/<base>_review.json" in section, (
        "docs/open_tasks.md section 76 no longer names the dry-run repair "
        "command an operator needs after a recrawl renumbers fact ids"
    )
    assert "--no-verdict-migration" in section and "unmatched" in section, (
        "docs/open_tasks.md section 76 no longer records the rollback switch "
        "and the residue bucket of the repair"
    )


def test_documented_progress_names_match_the_payload(tmp_path):
    """The prose's scope and finish-signal names are the payload's own.

    The docs suite otherwise pins prose to constants; this leg builds one
    real progress payload and asserts the two names README and the ledger
    quote are present in it, so a payload rename cannot leave the prose
    describing fields that no longer exist.
    """
    from tests.test_review_progress_rollup import _progress_session

    payload = _progress_session(tmp_path).progress_payload()
    totals = payload["totals"]
    assert payload["scope"] == DEFAULT_PROGRESS_SCOPE, (
        "the documented default scope is not the scope an unnamed progress "
        "payload reports"
    )
    assert payload["default_scope"] == DEFAULT_PROGRESS_SCOPE
    assert totals["finish_signal"] == totals["open"] + totals["unsure"], (
        "the documented finish line 'open + unsure = 0' is not the payload's "
        "finish_signal arithmetic"
    )
    assert "people_done" in totals and "people_total" in totals, (
        "README and the ledger document the people-done pair but the payload "
        "no longer carries it"
    )
    assert "odd gap" not in json.dumps(payload), (
        "a warning message entered the progress payload -- warnings are a "
        "debug metric, never in a progress denominator"
    )
