"""Tests for the family-sheet evidence snippet covering every row it cites.

Root cause (extraction.py:1949): the family-sheet block snippet is sliced to
an arbitrary 400-character budget, ``snippet = "\\n".join(block_lines)[:400]``.
A Koblenz family-group sheet with a handful of children rows runs past 400
characters, so every fact parsed from the deeper rows ships with a quoted
"proof" that does not contain the row the fact came from. The fact itself is
still true (the row is in the parsed block), but the provenance attached to
it is silently truncated -- the exact gap a fact-vs-proof audit surfaces as
"the linked free text does not contain the fact".

The 400 budget is arbitrary: the block itself is the natural bound, so the
snippet carries the whole block. The prose context windows are bounded by
construction (a paragraph under ``_MAX_PARAGRAPH_LINES``, or a 5-line
per-line window), so their snippet cap is lifted the same way.

The sheet used here is entirely synthetic: all names are drawn from
``SYNTHETIC_POOL`` (scripts/scan_personal_data.py) and carry no real personal
data.
"""

from odessa_tool.extraction import extract_relatives


_URL = "https://example.invalid/snippet_covers_rows.txt"

# The subject is the husband; the block carries nine children rows so that
# the last rows sit beyond the 400-character prefix the old budget kept.
DEEP_FAMILY = (
    "husband:   Quellenfeld      Georg             1 Jan 1900 Arzis\n"
    "wife:      Dornbrunn         Anna              2 Feb 1902 Arzis\n"
    "children:                  Karl              1 Jan 1925 Arzis\n"
    "                          Gustav            2 Jan 1925 Arzis\n"
    "                          Otto              3 Jan 1925 Arzis\n"
    "                          Ernst             4 Jan 1925 Arzis\n"
    "                          August            5 Jan 1925 Arzis\n"
    "                          Paul              6 Jan 1925 Arzis\n"
    "                          Hugo              7 Jan 1925 Arzis\n"
    "                          Friedrich         8 Jan 1925 Arzis\n"
    "                          Wilhelm           9 Jan 1925 Arzis\n"
)

_DEEPEST_ROW = "Wilhelm           9 Jan 1925 Arzis"


def test_parent_child_facts_carry_the_deep_rows_in_their_snippet():
    """Every parent-child fact's evidence snippet must contain its child's
    own row text -- including rows that sit beyond any 400-character
    prefix of the block."""
    result = extract_relatives(DEEP_FAMILY, "Georg", "Quellenfeld", _URL)
    deep_facts = [
        f for f in result.parent_child_facts
        if f.child_name == "Wilhelm Quellenfeld"
    ]
    assert deep_facts, (
        "expected a parent-child fact for the deep child row; got "
        + repr([f.child_name for f in result.parent_child_facts])
    )
    for fact in deep_facts:
        assert _DEEPEST_ROW in fact.evidence_snippet, (
            f"the evidence snippet for the deep child row was truncated:\n{fact.evidence_snippet!r}"
        )


def test_person_facts_carry_the_deep_rows_in_their_per_field_evidence():
    """A PersonFact built from a deep children row must carry that row's own
    line in its per-field evidence, not a snippet that stops at the block's
    400-character prefix."""
    result = extract_relatives(DEEP_FAMILY, "Georg", "Quellenfeld", _URL)
    deep_facts = [f for f in result.person_facts if f.raw_name == "Wilhelm Quellenfeld"]
    assert deep_facts, (
        "expected a PersonFact for the deep child row; got "
        + repr([f.raw_name for f in result.person_facts])
    )
    for fact in deep_facts:
        for field, text in fact.evidence.items():
            assert _DEEPEST_ROW in text, (
                f"per-field evidence for {field} lost the fact's own row:\n{text!r}"
            )
