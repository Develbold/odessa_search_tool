"""Measure the death-only-discrepancy identity disposition census
(M047/S03 T03).

The P3531-beside-P798 defect: two documents agree on a person's name, birth
date and birth place and disagree only on a death datapoint. Pre-M047/S03
that death-year disagreement was surfaced through ``_describe_conflict`` as
"Possible distinct person merged: conflicting death year ... -- likely two
different same-named people", and the resolve path had a death-derived
suffix fallback -- either could mint a hollow duplicate next to the real
node. Since M047/S03 a death-only discrepancy keeps ONE node and records a
reviewable "Sources disagree on death year/place: ..." note, while a name or
birth conflict still splits (the M032 death-before-birth split is untouched).

This script is the milestone's operational acceptance record: a **name-free**
census of how the REAL crawl (``odessa_tool.crawl.run_crawl`` -- its own
resolution loop and ``PersonGraph.merge_person_attrs``, nothing
reimplemented here) disposes of a synthetic corpus of two disposition shapes:

  merged_one_node_with_note  death-only discrepancy -> one node + death note
  split                      birth conflict        -> a second same-named node

Every case is one ``run_crawl`` over stubbed transport (the same
``discover_form`` / ``search_all_categories`` / ``fetch_document`` seam the
crawl tests use), so the graph's own node count and notes are the evidence,
not a script-side re-derivation of the identity rules. Each case's observed
disposition is compared against the corpus's designed category -- a mismatch
is a loud non-zero exit, never a plausible-looking count.

A name conflict is deliberately not a corpus shape: identity resolution is
keyed on (given, surname), so a genuinely different name routes to a
different identity key outright rather than "splitting" one (INV-02). The
name dimension of the split contract is pinned at graph level by
``tests/test_identity_death_only_split.py``.

OFFLINE and NETWORK-FREE by construction: no socket is opened, no
``.odessa_cache`` is touched (``use_cache=False``), and every measured run
carries ``max_requests=0``. That budget is the structural guard: transport
patching removes every request path this script exercises, so any unpatched
live-path call would raise ``RequestBudgetExceeded`` before a byte could
leave the process rather than quietly reaching the network.

INV-05 (name-free): the corpus uses letter-coded synthetic
``Givenabc``/``Surnameabc`` tokens (letters, not digits -- the real extraction
layer rejects any name cell containing a digit as a misparsed date) and the
committed reviewed place vocabulary (``Wittenberg`` and ``Tarutino`` from
``place_groups``) only. The printed record carries counts, fixed category
names and fixed shape names -- never a name, a place, a document path or a
timestamp -- so it is safe to paste into a tracked file. Deterministic: no
RNG, no date, no environment read beyond argv; two runs print identical
output.

Measured record (synthetic corpus, deterministic -- these are corpus counts,
not machine-specific timings; the record's home is this docstring and the
census the script prints): 8 cases -> 5 merged_one_node_with_note (3 death
year, 2 death place), 3 split (2 birth year, 1 birth place).

Usage::

    python scripts/measure_death_only_identity_split.py
    python scripts/measure_death_only_identity_split.py --keep-temp

Exit codes: 0 = census recorded; 1 = a case's observed disposition disagreed
with its designed category (the loud gate regression).
"""

import argparse
import logging
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

# Run directly (``python scripts/measure_death_only_identity_split.py``) or
# via an editable install -- the repo's other measurement scripts do the same.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from odessa_tool import crawl  # noqa: E402
from odessa_tool.config import CrawlConfig  # noqa: E402
from odessa_tool.models import SearchHit  # noqa: E402

#: The two dispositions identity resolution can produce for this corpus.
#: Fixed order: the printed record and the returned dict both follow it, so
#: output is deterministic.
MERGED_ONE_NODE_WITH_NOTE = "merged_one_node_with_note"
SPLIT = "split"
CATEGORIES = (MERGED_ONE_NODE_WITH_NOTE, SPLIT)

#: Corpus shapes. Fixed names (never a source's wording) so the printed
#: per-case lines stay name-free and comparable run to run.
SHAPE_DEATH_YEAR = "death_year"
SHAPE_DEATH_PLACE = "death_place"
SHAPE_BIRTH_YEAR = "birth_year"
SHAPE_BIRTH_PLACE = "birth_place"
SHAPE_MERGED_NOTE = {
    SHAPE_DEATH_YEAR: "death year",
    SHAPE_DEATH_PLACE: "death place",
}

#: Committed reviewed place vocabulary (``place_groups`` in
#: odessa_tool/data/name_variants.json) -- not a real family's places.
_PLACE = "Wittenberg"
_OTHER_PLACE = "Tarutino"

_DEATH_NOTE_PREFIX = "Sources disagree on death"
_MERGED_IDENTITY_MARKER = "Possible distinct person merged"
_SPLIT_NOTE_MARKER = "Identity kept distinct"

#: How many synthetic cases each disposition (and shape) contributes.
#: Deliberately uneven so a real count cannot be mistaken for a per-category
#: constant.
_CASE_PLAN = (
    (MERGED_ONE_NODE_WITH_NOTE, SHAPE_DEATH_YEAR, 3),
    (MERGED_ONE_NODE_WITH_NOTE, SHAPE_DEATH_PLACE, 2),
    (SPLIT, SHAPE_BIRTH_YEAR, 2),
    (SPLIT, SHAPE_BIRTH_PLACE, 1),
)


@dataclass(frozen=True)
class Case:
    """One synthetic discrepancy shape: the ordered documents its root
    search returns and the disposition the corpus designs it to produce."""

    index: int
    expected: str
    shape: str
    root: tuple[str, str]  # the person token pair the crawl starts from
    hits: tuple[tuple[str, str], ...]  # (document_url, text), processing order


def _letter_token(index: int) -> str:
    """A stable alphabetic token for a numbered index (1 -> a, 27 -> aa).

    Letters, not digits: the real extraction layer's ``_looks_like_name``
    rejects any name cell containing a digit (a digit there is the tell of a
    date or film number swept into the name column), so a digit-bearing
    ``Given000001`` token would produce an empty document. The token is still
    unmistakably synthetic and carries no personal data (INV-05).
    """
    letters = ""
    remaining = index
    while remaining > 0:
        remaining, offset = divmod(remaining - 1, 26)
        letters = chr(ord("a") + offset) + letters
    return letters or "a"


def _person(index: int) -> tuple[str, str]:
    """A letter-coded name token pair (INV-05: no real name anywhere)."""
    token = _letter_token(index)
    return f"Given{token}", f"Surname{token}"


def _line(
    given: str,
    surname: str,
    birth: str,
    death_year: str | None = None,
    death_place: str | None = None,
) -> str:
    """One family-sheet husband row in the sheet's own column layout.

    ``birth`` already includes the place, so a case can vary the birth place
    independently of the death data."""
    remark = ""
    if death_year and death_place:
        remark = f"   d. {death_year} in {death_place}"
    elif death_year:
        remark = f"   d. {death_year}"
    return f"husband:   {surname}      {given}          {birth}{remark}\n"


def _build_cases() -> list[Case]:
    """The deterministic corpus: eight discrepancy shapes."""
    cases: list[Case] = []
    index = 0
    for expected, shape, count in _CASE_PLAN:
        for _ in range(count):
            index += 1
            given, surname = _person(index)
            sheet_a = f"https://example.invalid/case_{index}_a.txt"
            sheet_b = f"https://example.invalid/case_{index}_b.txt"

            if shape == SHAPE_DEATH_YEAR:
                # Same name, birth date and birth place; the death year is
                # 50 years apart -- far beyond CONFLICTING_YEAR_GAP_THRESHOLD.
                first = _line(given, surname, f"2 Feb 1862 {_PLACE}", "1900", _PLACE)
                second = _line(given, surname, f"2 Feb 1862 {_PLACE}", "1950", _PLACE)
            elif shape == SHAPE_DEATH_PLACE:
                # Same name, birth date, birth place and death year; only
                # the death place differs (two reviewed villages).
                first = _line(given, surname, f"2 Feb 1862 {_PLACE}", "1900", _PLACE)
                second = _line(given, surname, f"2 Feb 1862 {_PLACE}", "1900", _OTHER_PLACE)
            elif shape == SHAPE_BIRTH_YEAR:
                # A birth-year conflict beyond the noise threshold: the
                # ordinary M032 identity split (not a death-only shape).
                first = _line(given, surname, f"2 Feb 1862 {_PLACE}", "1900", _PLACE)
                second = _line(given, surname, f"2 Feb 1790 {_PLACE}", "1900", _PLACE)
            elif shape == SHAPE_BIRTH_PLACE:
                # A birth-place conflict: normalize_place-unequal under the
                # curated groups, so the split still fires.
                first = _line(given, surname, f"2 Feb 1862 {_PLACE}")
                second = _line(given, surname, f"2 Feb 1862 {_OTHER_PLACE}")
            else:  # pragma: no cover - the plan and the builder stay in sync
                raise AssertionError(f"unknown shape {shape!r}")

            cases.append(Case(
                index=index,
                expected=expected,
                shape=shape,
                root=(given, surname),
                hits=((sheet_a, first), (sheet_b, second)),
            ))
    return cases


def _run_case(case: Case, workdir: Path, logger: logging.Logger):
    """Run the real crawl over this case's stubbed documents.

    The three patches are the repo's standard crawl-test transport seam. They
    are installed for this run only and always restored, so repeated cases
    cannot leak a stub into the next run.
    """
    documents = dict(case.hits)
    hits = [SearchHit(document_url=url, snippet=text) for url, text in case.hits]

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        return list(hits)

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    saved = (
        crawl.discover_form, crawl.search_all_categories, crawl.fetch_document,
    )
    crawl.discover_form = fake_discover_form
    crawl.search_all_categories = fake_search_all_categories
    crawl.fetch_document = fake_fetch_document
    try:
        config = CrawlConfig(
            given_name=case.root[0],
            surname=case.root[1],
            max_tree_search_depth=2,
            # The structural offline guard: with the transport stubbed no
            # request is ever issued, so any live-path call would raise
            # RequestBudgetExceeded instead of reaching the network. The
            # crawl finishes the root person, then stops on this budget.
            max_requests=0,
            use_cache=False,
            output_dir=workdir,
            contact="measure@example.invalid",
        )
        return crawl.run_crawl(config, logger)
    finally:
        crawl.discover_form, crawl.search_all_categories, crawl.fetch_document = saved


def _same_named(graph, case: Case) -> list:
    """Every node carrying this case's exact synthetic name."""
    given, surname = case.root
    return [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]


def _observed_disposition(graph, case: Case) -> str:
    """Classify one case's real crawl result into a disposition.

    Merged: exactly one same-named node, carrying the death-disagreement note
    for this case's shape -- and no merged-identity or split-identity claim
    anywhere in the graph (a death-only discrepancy is never identity
    evidence).

    Split: exactly two same-named nodes, one carrying the split-identity note,
    with the M032 birth-conflict "Possible distinct person merged" note still
    present on the graph.
    """
    same_named = _same_named(graph, case)
    all_notes = [note for person in graph.people() for note in person.notes]

    if len(same_named) == 1:
        person = same_named[0]
        expected_note = SHAPE_MERGED_NOTE[case.shape]
        death_notes = [
            note for note in person.notes if note.startswith(_DEATH_NOTE_PREFIX)
        ]
        if not death_notes:
            raise AssertionError(
                f"case {case.index}: the one node carries no death-disagreement note"
            )
        if not any(expected_note in note for note in death_notes):
            raise AssertionError(
                f"case {case.index}: no {expected_note!r} note on the one node"
            )
        if any(_MERGED_IDENTITY_MARKER in note for note in all_notes):
            raise AssertionError(
                f"case {case.index}: a death-only discrepancy still claims a merged identity"
            )
        if any(_SPLIT_NOTE_MARKER in note for note in all_notes):
            raise AssertionError(
                f"case {case.index}: a death-only discrepancy still split an identity"
            )
        return MERGED_ONE_NODE_WITH_NOTE

    if len(same_named) == 2:
        if not any(
            note.startswith(_SPLIT_NOTE_MARKER)
            for person in same_named
            for note in person.notes
        ):
            raise AssertionError(
                f"case {case.index}: two nodes but no split-identity note"
            )
        if not any(_MERGED_IDENTITY_MARKER in note for note in all_notes):
            raise AssertionError(
                f"case {case.index}: the birth conflict lost its merged-identity note"
            )
        return SPLIT

    raise AssertionError(
        f"case {case.index}: expected one or two same-named nodes, found {len(same_named)}"
    )


def measure(keep_temp: bool = False) -> dict[str, int]:
    """Run every corpus case and return the disposition counts.

    Raises AssertionError when an observed disposition disagrees with the
    one the corpus designed -- the gate-regression signal.
    """
    logger = logging.getLogger("measure_death_only_identity_split")
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    logger.setLevel(logging.CRITICAL)

    counts = {category: 0 for category in CATEGORIES}
    tmpdir = tempfile.TemporaryDirectory()
    try:
        workdir = Path(tmpdir.name)
        for case in _build_cases():
            graph = _run_case(case, workdir, logger)
            observed = _observed_disposition(graph, case)
            if observed != case.expected:
                raise AssertionError(
                    f"case {case.index}: designed {case.expected!r}, observed {observed!r}"
                )
            counts[observed] += 1
        counts["cases"] = sum(counts[category] for category in CATEGORIES)
    finally:
        if keep_temp:
            print(f"temp workdir kept at {tmpdir.name}", file=sys.stderr)
        else:
            tmpdir.cleanup()
    return counts


def render_record(counts: dict[str, int], cases: list[Case] | None = None) -> str:
    """The fixed-order, name-free record text (deterministic by construction)."""
    total = counts["cases"]
    lines = [
        "death-only identity disposition census (M047/S03)",
        "surface: odessa_tool.crawl.run_crawl over a synthetic offline corpus",
        "names: letter-coded synthetic tokens only (INV-05); places: reviewed only",
        f"cases: {total}",
    ]
    for category in CATEGORIES:
        lines.append(f"{category}: {counts[category]}")
    lines.append(
        "note: every case's observed disposition matched its designed category"
    )
    if cases is None:
        cases = _build_cases()
    for case in cases:
        lines.append(f"case {case.index}: {case.expected} [{case.shape}]")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> dict[str, int]:
    parser = argparse.ArgumentParser(
        description=(
            "Name-free death-only-discrepancy merge-vs-split census (offline, "
            "deterministic)."
        ),
    )
    parser.add_argument(
        "--keep-temp", action="store_true",
        help="keep the synthetic corpus workdir and print its path on stderr",
    )
    args = parser.parse_args(argv)

    cases = _build_cases()
    counts = measure(keep_temp=args.keep_temp)
    sys.stdout.write(render_record(counts, cases))
    return counts


if __name__ == "__main__":
    try:
        main()
    except AssertionError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)
