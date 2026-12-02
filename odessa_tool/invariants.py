"""The five architectural invariants named, in one place.

`CLAUDE.md` describes five invariants that hold the crawl's design
together, and the soft-budget bound in particular was written out in
prose three times over (`CLAUDE.md`, `config.py`, `http_client.py`) with
nothing keeping the copies in sync. This module gives the five statements
-- and the arithmetic that quantifies the fourth (INV-04's soft budget) --
exactly one home, so `tests/test_invariants.py`'s guards have one source
of truth to quote and a failing guard can print the statement and
consequence rather than an ad-hoc string.

Nothing in this package calls anything here at runtime. In particular,
`soft_budget_overshoot` is not wired into `PoliteSession` -- doing so
would turn the deliberately soft request budget into an enforced cap,
relocating budget policy from `crawl.py` into `site.py`, which
`PROJECT.md` lists Out of Scope.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Invariant:
    id: str
    statement: str
    consequence: str


INV_01 = Invariant(
    id="INV-01",
    statement=(
        "Extraction is subject-relative: a family-sheet document only yields facts "
        "relative to whichever subject is currently being searched, so the same "
        "document must be re-read for every subject whose search turns it up, "
        "rather than consumed once by whoever finds it first -- and within a sheet "
        "holding several families, a subject's facts come from the subject's own "
        "couple (its own husband/wife rows and the grandparent pair whose stated "
        "surnames reconcile to that couple), never from another couple on the same "
        "sheet."
    ),
    consequence=(
        "Consuming a document once, for whoever found it first, drops the rest of "
        "that document's families -- every person named only on a later-matched "
        "sheet silently never reaches the graph or the export. And without "
        "per-couple grouping, a subject on a multi-family compilation sheet "
        "inherits the first family's slots: other couples' wives arrive as spouse "
        "candidates and other men's grandparent pairs attach to the first "
        "husband/wife pair, all silently plausible."
    ),
)

INV_02 = Invariant(
    id="INV-02",
    statement=(
        "Identity matching is name-only and never fuzzy: normalization handles "
        "case, diacritics, punctuation and the curated name-variant groups, but no "
        "edit distance or other fuzzy comparison ever decides whether two names "
        "are the same person -- and the same exact-comparison rule governs both "
        "directions of a repeated name: same-named people are split apart by "
        "conflicting birth data, and a repeat mention whose stated birth data "
        "positively agrees with exactly one already-split-off identity is "
        "rejoined to it (the split suffix canonicalized to the stated year when "
        "a year is parseable, the normalized place otherwise), and a fact stating "
        "its OWN birth data that exactly names an existing canonical identity key "
        "-- the same canonical suffix an earlier split-off minted -- rejoins that "
        "identity too, an exact index-key match and never the within-threshold "
        "tolerance, so birth data decides both the split and the rejoin and no "
        "fuzzy comparison ever does. The one merge that is not name-keyed is "
        "structural and post-crawl: PersonGraph._merge_cross_document_same_rows "
        "may treat two identities whose parent-child documents are disjoint as "
        "two transcriptions of one family row, and only when they share a "
        "recorded parent pair, an identical full birth date and at least two "
        "co-children, and no document records both -- and it may never compare "
        "names by similarity, distance or phonetic key."
    ),
    consequence=(
        "Introducing edit-distance or otherwise fuzzy identity matching silently "
        "merges two real people into one node -- worse than leaving duplicates for "
        "a human to merge by hand in Gramps, and not reversible from the export "
        "alone. The rejoin direction is equally exposed: routing a repeat mention "
        "to a split-off identity on anything looser than exact data comparison "
        "(a within-threshold year gap alone, or a fuzzy place match) merges two "
        "real same-named people just as silently -- while ambiguity must stay "
        "conservative: zero or multiple positively agreeing variants keep minting "
        "a separate node, because the duplicate a human merges by hand beats a "
        "wrong merge. The structural merge is the third and last exposed "
        "direction: relaxing any clause -- accepting a year-only date, a "
        "same-document co-listing (twins, or two same-dated siblings), a longer "
        "second given name, or a name-similarity shortcut -- merges two real "
        "children of one family into a single node with the same silent, "
        "export-only-reversible damage."
    ),
)

INV_03 = Invariant(
    id="INV-03",
    statement=(
        "A failed sanity or structural check rejects the edge, never the person: "
        "chronological implausibility (sanity.py) and structural conflicts "
        "(PersonGraph.check_structural_integrity) both leave the person in the "
        "graph with a node and an explanatory note, and simply do not link or "
        "walk further from the rejected relationship."
    ),
    consequence=(
        "A sanity or structural check that drops the person instead of the edge "
        "silently loses that individual from the export entirely, with no note "
        "explaining why -- a missing person is much harder for a human reviewer to "
        "notice than an unlinked one."
    ),
)

INV_04 = Invariant(
    id="INV-04",
    statement=(
        "The request budget is deliberately soft: when it runs out mid-person, the "
        "crawl finishes searching and fetching for the person it is currently on "
        "rather than abandoning them half-searched, at a cost of up to "
        "`soft_budget_overshoot(categories_searched, max_docs_per_person)` requests "
        "over `max_requests` -- and never starts a new person afterward."
    ),
    consequence=(
        "Abandoning the current person when the budget runs out leaves them "
        "half-searched -- some of their relatives discovered, others silently "
        "missing, with nothing in the export distinguishing a thorough search from "
        "a cut-off one."
    ),
)


INV_05 = Invariant(
    id="INV-05",
    statement=(
        "Tracked files and git history carry no real personal data: real families "
        "appear only as synthetic fixtures of the same shape, enforced by the "
        "watchlist-driven scan plus the fixture-shape audit, both halves of "
        "scripts/scan_personal_data.py."
    ),
    consequence=(
        "A real row that silently re-enters tracked files re-exposes the family "
        "the history rewrite removed -- and re-committing it after the one-way "
        "rewrite cannot be undone by another local rewrite, because the original "
        "objects are gone and only the backup bundle still carries them."
    ),
)


INVARIANTS: dict[str, Invariant] = {
    inv.id: inv for inv in (INV_01, INV_02, INV_03, INV_04, INV_05)
}


def soft_budget_overshoot(
    categories_searched: int,
    max_docs_per_person: int,
    queries_per_category: int = 3,
) -> int:
    """The number of requests a run may issue past ``max_requests`` while
    finishing the person it is mid-way through (INV_04).

    Three queries are searched per category by default -- the given-first
    and surname-first exact phrases plus ODESSA's proximity query
    (``Given w/175 Surname``) -- so restarting the finish-the-person pass
    after the budget already ran out costs ``3 * categories_searched``
    search requests, plus up to ``max_docs_per_person`` document fetches.
    ``--no-proximity-search`` restores the two-query search exactly; pass
    ``queries_per_category=2`` for that rollback shape. This is the same
    arithmetic already stated in prose in ``CrawlConfig``'s docstring and
    ``PoliteSession.allow_over_budget``'s comment -- here it is asserted
    rather than restated.

    Pure integer arithmetic: one multiply, one add. No division anywhere
    in it, so there is no rounding, tie-breaking or overflow contract to
    state, and it has no runtime call site by design (see module
    docstring): wiring it into ``PoliteSession`` would turn the soft
    budget into an enforced cap, relocating budget policy out of
    ``crawl.py``, which ``PROJECT.md`` lists Out of Scope.
    """
    return queries_per_category * categories_searched + max_docs_per_person
