"""Docs-vs-code consistency for the M049 review explorer and kinship DOT.

README.md and docs/open_tasks.md must quote the renamed Facts tab, its six
state chips (``open``, ``still-missing recall``, ``correct``, ``incorrect``,
``stale``, ``cleared``), the folded-recall rule, the Verdict summary
drill-down and the subject-perspective spokes-only DOT with the measured
407/406 shape.  This suite fails when the docs drift from
``odessa_tool.review_explorer``'s ``OPEN_CHIP_LABELS`` /
``OPEN_CHIP_EXPLANATIONS`` (parsed from the embedded shell, never hardcoded)
or from ``kinship.write_kinship_dot``'s spokes-only writer.

Style notes (mirroring tests/test_docs_search_order.py): assert load-bearing
short phrases, never whole sentences; read docs from an explicit repo-root
path derived from ``__file__``, never the cwd.  Both files are tracked.
"""

from __future__ import annotations

import re
from pathlib import Path

from odessa_tool.review_explorer import _SHELL_HTML

_REPO_ROOT = Path(__file__).resolve().parent.parent
_README_PATH = _REPO_ROOT / "README.md"
_OPEN_TASKS_PATH = _REPO_ROOT / "docs" / "open_tasks.md"

_PAIR_RE = re.compile(r'(\w+):\s*"([^"]*)"')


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
    assert len(pairs) == 6, f"{name} no longer carries the six states: {pairs!r}"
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
