"""Docs-vs-code consistency for --strategy and the search ordering.

Documentation written once drifts: the milestone's docs contract (README
describes the tiered ordering, the flag, and the default) is only durable
if a test fails when README stops matching the code. The expected
--strategy choices are built from ``odessa_tool.search_order.STRATEGIES``
-- never from a hardcoded list -- so adding a strategy fails this suite
loudly instead of silently leaving the docs stale.

Style notes:
- README quoting follows tests/test_invariants.py: assert the load-bearing
  short phrases (tier words, key terms), never whole sentences, so ordinary
  wording edits do not break the suite.
- The parser is built from ``odessa_tool.cli`` (as in tests/test_cli.py),
  never by re-parsing help text.
- Docs are read with an explicit repo-root path derived from ``__file__``,
  never from the cwd.
"""

from __future__ import annotations

from pathlib import Path

from odessa_tool import cli
from odessa_tool.config import CrawlConfig
from odessa_tool.search_order import STRATEGIES

_REPO_ROOT = Path(__file__).resolve().parent.parent
_README_PATH = _REPO_ROOT / "README.md"
_CLAUDE_PATH = _REPO_ROOT / "CLAUDE.md"


def _readme() -> str:
    return _README_PATH.read_text(encoding="utf-8")


def _claude_md() -> str:
    return _CLAUDE_PATH.read_text(encoding="utf-8")


def _key_options_table() -> str:
    """The Key options table block: from the 'Key options:' line to the
    next markdown heading.  Raising here means the table itself was
    restructured or the row deleted -- exactly the drift this suite pins."""
    lines = _readme().splitlines()
    start = next(
        (i for i, line in enumerate(lines) if line.strip() == "Key options:"),
        None,
    )
    assert start is not None, "README.md no longer has a 'Key options:' table header"
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("###")),
        len(lines),
    )
    table = "\n".join(lines[start + 1 : end])
    assert "|" in table, "README.md's Key options block no longer holds a table"
    return table


def _strategy_row() -> str:
    """The Key options table's --strategy row as one line."""
    for line in _key_options_table().splitlines():
        if line.lstrip().startswith("| `--strategy`"):
            return line
    raise AssertionError(
        "README.md's Key options table has no `--strategy` row -- the flag "
        f"is documented as offering {STRATEGIES!r} and the row must exist"
    )


def _search_order_section() -> str:
    """The '#### Search order' README section, or a loud failure."""
    text = _readme()
    assert "#### Search order" in text, (
        "README.md lost its '#### Search order' section -- the tiered "
        "ordering is no longer documented at all"
    )
    return text.split("#### Search order", 1)[1]


def _strategy_action():
    """The argparse action behind --strategy, built from cli (as
    tests/test_cli.py reaches the parser), not from help text."""
    parser = cli.build_arg_parser()
    for action in parser._actions:
        if "--strategy" in action.option_strings:
            return action
    raise AssertionError(
        "odessa_tool.cli's parser no longer defines a --strategy argument"
    )


def _code_default() -> str:
    """CrawlConfig.search_strategy's default (given_name/surname are the
    config's only required fields; the synthetic fixture subject keeps the
    construction INV-05-clean)."""
    return CrawlConfig(given_name="Otto", surname="Brenner").search_strategy


# ---------------------------------------------------------------------------
# 1. README documents the flag, with every shipped choice named
# ---------------------------------------------------------------------------


def test_key_options_table_has_a_strategy_row_naming_every_shipped_choice():
    row = _strategy_row()
    # Built from the module, never hardcoded: adding a strategy to
    # search_order.STRATEGIES without documenting it fails here loudly.
    for strategy in STRATEGIES:
        assert strategy in row, (
            f"README.md's --strategy row does not document shipped choice "
            f"{strategy!r} (search_order.STRATEGIES = {STRATEGIES!r})"
        )


def test_argparse_choices_match_the_module():
    action = _strategy_action()
    assert action.choices is not None, "--strategy must constrain its values"
    assert list(action.choices) == list(STRATEGIES), (
        f"cli --strategy choices {action.choices!r} drifted from "
        f"search_order.STRATEGIES {STRATEGIES!r}"
    )


# ---------------------------------------------------------------------------
# 2. The documented default matches the code (CrawlConfig and argparse)
# ---------------------------------------------------------------------------


def test_documented_default_matches_crawl_config():
    default = _code_default()
    assert default == "ancestors-first", (
        "CrawlConfig.search_strategy's default drifted from the documented "
        "ancestors-first default"
    )
    row = _strategy_row()
    assert default in row, "README.md's --strategy row does not name the default value"
    assert "default" in row, (
        "README.md's --strategy row no longer marks which choice is the default"
    )


def test_argparse_default_matches_crawl_config():
    action = _strategy_action()
    assert action.default == _code_default(), (
        "cli's --strategy default drifted from CrawlConfig.search_strategy"
    )


# ---------------------------------------------------------------------------
# 3. README describes the ordering semantics (phrase-tolerant)
# ---------------------------------------------------------------------------


def test_readme_search_order_section_names_all_tiers():
    section = _search_order_section()
    for tier in ("self", "ancestor", "descendant", "collateral", "unconnected"):
        assert tier in section, (
            f"README.md's Search order section no longer names the {tier!r} tier"
        )


def test_readme_documents_repromotion():
    section = _search_order_section()
    assert "Re-promoted" in section, (
        "README.md's Search order section no longer documents re-promotion "
        "(pop-time tier recomputation)"
    )


def test_readme_documents_the_durable_per_pop_log_line():
    section = _search_order_section()
    assert "[depth" in section, (
        "README.md's Search order section no longer shows the per-pop depth log line"
    )
    assert "(tier:" in section, (
        "README.md's Search order section no longer shows the per-pop tier segment"
    )


def test_readme_documents_the_eligibility_difference():
    section = _search_order_section()
    # The load-bearing eligibility claim: ancestors-first searches MORE
    # people than the rollbacks (an eligibility expansion), while
    # direct-first and bfs search exactly the same people as each other.
    assert "eligibility" in section, (
        "README.md's Search order section no longer names the eligibility "
        "difference between ancestors-first and the rollbacks"
    )
    assert (
        "same people" in section
        or "identical" in section
        or "does not add or remove anyone" in section
    ), (
        "README.md's Search order section no longer states that direct-first "
        "and bfs search the same people as each other"
    )


def test_readme_states_both_bounds_still_apply():
    section = _search_order_section()
    assert "--max-tree-search-depth" in section and "--max-generations" in section, (
        "README.md's Search order section no longer states that both bounds "
        "still apply under --strategy"
    )


# ---------------------------------------------------------------------------
# 4. CLAUDE.md names the module
# ---------------------------------------------------------------------------


def test_claude_md_names_search_order_module():
    text = _claude_md()
    assert "search_order.py" in text, (
        "CLAUDE.md no longer names search_order.py in its architecture notes"
    )


# ---------------------------------------------------------------------------
# 5. README's Key options table documents the review-only export flag
#    (M011 S01 T04): the loud inverse of "skip the review export".
# ---------------------------------------------------------------------------


def _review_only_row() -> str:
    """The Key options table's --review-only row as one line."""
    for line in _key_options_table().splitlines():
        if line.lstrip().startswith("| `--review-only`"):
            return line
    raise AssertionError(
        "README.md's Key options table has no `--review-only` row -- the "
        "flag's review-only outcome must stay documented where the other "
        "options are"
    )


def test_key_options_table_has_a_review_only_row_naming_the_equivalent_formats():
    row = _review_only_row()
    # Load-bearing short phrases only (see the module style notes): the row
    # must pin the outcome (only the review export) and its equivalence to
    # the explicit --formats list, since that equivalence is the operator's
    # mental model for what the flag actually sends to CrawlConfig.
    assert "review export" in row and "only" in row, (
        f"README.md's --review-only row no longer states the outcome: {row!r}"
    )
    assert "`--formats review`" in row, (
        f"README.md's --review-only row no longer names the equivalent "
        f"--formats review list: {row!r}"
    )


def test_readme_review_only_row_documents_a_flag_the_parser_defines():
    """Docs-vs-code consistency: the row documents a flag the parser
    actually defines (built from odessa_tool.cli, as in tests/test_cli.py
    and the --strategy helpers above)."""
    review_only = [
        action for action in cli.build_arg_parser()._actions
        if "--review-only" in action.option_strings
    ]
    assert review_only, (
        "README.md still documents --review-only but odessa_tool.cli's "
        "parser no longer defines it -- the flag or the docs drifted"
    )
    assert not review_only[0].required and not review_only[0].default, (
        "--review-only stays optional with a false default (a flag that "
        "would be required or truthy by default is a different contract)"
    )