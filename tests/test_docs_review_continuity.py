"""Docs-vs-code consistency for the M056 re-crawl operator procedure.

README.md must keep one operator-facing statement of what a re-crawl does
to a review: re-crawling into the same ``--output-dir`` overwrites the
review index while the verdict sidecar survives; the explorer reattaches
labels automatically by the three-tier order (``stable_fact_id`` ->
drift-safe ``fact_id`` -> unambiguous ``stable_key``) with no migration
script on the happy path; ``?person=sid:<40-hex>`` is the durable link and
``?person=P<n>`` the in-run alias; a residual same-name/same-data
collision stays a disambiguation list; a genuinely-gone fact stays a
stale, clearable row; a legacy label is backfilled from a snapshot; and
stable person/fact ids are pure functions of exported content, so any
traversal order or ``--strategy`` keeps them.

Style notes (mirroring ``tests/test_docs_review_explorer.py``): assert
load-bearing short phrases, never whole sentences; read README.md from an
explicit repo-root path derived from ``__file__``, never the cwd.  The
code anchors (the ``sid:`` URL prefix and the two Facts-tab note codes)
are imported/read from ``odessa_tool.review_explorer`` itself, so a rename
on either side fails this suite.
"""

from __future__ import annotations

import inspect
from pathlib import Path

from odessa_tool import review_explorer

_REPO_ROOT = Path(__file__).resolve().parent.parent
_README_PATH = _REPO_ROOT / "README.md"
_BACKFILL_SCRIPT = _REPO_ROOT / "scripts" / "backfill_verdicts_from_snapshot.py"

_HEADING = "#### Re-crawling without losing your review"


def _readme() -> str:
    return _README_PATH.read_text(encoding="utf-8")


def _flat(text: str) -> str:
    """Collapse whitespace so line wrapping never breaks a phrase assert."""
    return " ".join(text.split())


def _section() -> str:
    """The re-crawl operator-procedure block (to the next #### or ###)."""
    text = _readme()
    assert _HEADING in text, (
        "README.md lost the re-crawl operator procedure heading "
        f"{_HEADING!r} -- the M056 re-crawl contract is no longer documented "
        "in one operator-facing place"
    )
    start = text.index(_HEADING)
    end = text.find("\n#### ", start + 1)
    if end == -1:
        end = text.find("\n### ", start + 1)
    section = text[start:] if end == -1 else text[start:end]
    return _flat(section)


def _review_explorer_source() -> str:
    return inspect.getsource(review_explorer)


def test_readme_states_the_sidecar_survives_a_recrawl_into_the_same_output_dir():
    section = _section()
    for phrase in (
        "same `--output-dir`",
        "overwrites the review index",
        "verdict sidecar",
        "survives",
    ):
        assert phrase in section, (
            f"README.md's re-crawl procedure no longer says {phrase!r}; an "
            "operator cannot know a re-crawl replaces the index but not their "
            "labels"
        )


def test_readme_states_the_three_tier_reattachment_order_and_no_script_happy_path():
    section = _section()
    for phrase in (
        "no migration script on the happy path",
        "`stable_fact_id`",
        "drift-safe `fact_id`",
        "unambiguous `stable_key`",
    ):
        assert phrase in section, (
            f"README.md's re-crawl procedure no longer names {phrase!r} -- the "
            "three-tier reattachment order documented elsewhere and the "
            "no-script re-crawl promise must stay in one place"
        )


def test_readme_names_the_durable_stable_link_and_the_in_run_alias():
    section = _section()
    for phrase in (
        "`?person=sid:<40-hex>`",
        "durable link",
        "`?person=P<n>`",
        "in-run alias",
    ):
        assert phrase in section, (
            f"README.md's re-crawl procedure no longer names {phrase!r}; the "
            "durable-vs-in-run link distinction is load-bearing for operators"
        )


def test_readme_keeps_same_name_collisions_a_disambiguation_list():
    section = _section()
    for phrase in ("disambiguation list", "never an automatic pick"):
        assert phrase in section, (
            f"README.md's re-crawl procedure no longer says {phrase!r} -- "
            "INV-02's residual duplicate must never be documented as an "
            "automatic pick"
        )


def test_readme_keeps_genuinely_gone_facts_stale_and_clearable():
    section = _section()
    for phrase in ("genuinely gone", "`stale`, clearable row"):
        assert phrase in section, (
            f"README.md's re-crawl procedure no longer says {phrase!r}; a "
            "fact the export dropped must stay a visible, retireable row"
        )


def test_readme_cross_references_the_legacy_backfill_script():
    section = _section()
    assert "scripts/backfill_verdicts_from_snapshot.py" in section, (
        "README.md's re-crawl procedure no longer cross-references "
        "scripts/backfill_verdicts_from_snapshot.py -- the only path for a "
        "stranded legacy label is undocumented"
    )
    assert "Backfilling a legacy label from a backup snapshot" in section, (
        "README.md's re-crawl procedure no longer links to its own backfill "
        "section"
    )
    assert _BACKFILL_SCRIPT.is_file(), (
        f"README.md documents {_BACKFILL_SCRIPT} but the script is missing"
    )


def test_readme_states_the_two_order_continuity_guarantee():
    section = _section()
    for phrase in (
        "Two-order continuity guarantee",
        "pure functions of the exported content",
        "traversal orders",
        "`--strategy`",
        "`direct-first`",
        "`bfs`",
        "keeps every id identical",
    ):
        assert phrase in section, (
            f"README.md's re-crawl procedure no longer states {phrase!r}; the "
            "cross-order identity guarantee is M056's central promise"
        )


def test_documented_facts_tab_note_codes_exist_in_the_explorer():
    section = _section()
    source = _review_explorer_source()
    for code in ("reattached_verdict_records", "drifted_verdict_records"):
        assert code in section, (
            f"README.md's re-crawl procedure no longer quotes the {code!r} "
            "Facts-tab note it tells operators to look for"
        )
        assert code in source, (
            f"README.md tells operators to look for the {code!r} note but "
            "review_explorer no longer emits it"
        )


def test_documented_stable_person_url_prefix_matches_the_explorer():
    section = _section()
    assert "`?person=sid:<40-hex>`" in section
    assert 'var STABLE_PERSON_PREFIX = "sid:";' in review_explorer._SHELL_HTML, (
        "README.md documents the ?person=sid: durable link but "
        "review_explorer's shell no longer parses the sid: prefix"
    )
