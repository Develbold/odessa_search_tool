"""Measure the provenance-aware marriage/death gate's kept-vs-rejected census
(M047/S01 T05, D047).

Pre-M047 every marriage whose year fell after a spouse's recorded death year
was thrown away, which silently deleted a real wife from an otherwise fully
extracted family sheet. Since D047 only a *same-document* contradiction (or a
too-young marriage, or a death with no usable provenance) keeps the pre-M047
skip; an *external* death year -- provenance on a different document than the
marriage fact -- keeps the marriage with a reviewable
``Marriage to ... kept with death/marriage conflict:`` note on both spouses.

This script is the milestone's operational acceptance record: a **name-free**
census of how the REAL crawl (``odessa_tool.crawl.run_crawl``, its own
marriage loop and ``sanity.check_marriage`` -- nothing reimplemented here)
disposes of a synthetic corpus of four conflict shapes:

  kept_with_conflict        external death document -> marriage kept + note
  rejected_too_young        spouse under MIN_MARRIAGE_AGE_YEARS -> rejected
  rejected_same_document    death and marriage on one document -> rejected
  rejected_no_provenance    death year with no document URL -> rejected

Every case is one ``run_crawl`` over stubbed transport (the same
``discover_form`` / ``search_all_categories`` / ``fetch_document`` seam the
crawl tests use), so the graph's own notes and ``recorded_marriages()`` are
the evidence, not a script-side re-derivation of the gate. Each case's
observed disposition is compared against the corpus's designed category --
a mismatch is a loud non-zero exit, never a plausible-looking count.

OFFLINE and NETWORK-FREE by construction: no socket is opened, no
``.odessa_cache`` is touched (``use_cache=False``), and every measured run
carries ``max_requests=0``. That budget is the structural guard: transport
patching removes every request path this script exercises, so any unpatched
live-path call would raise ``RequestBudgetExceeded`` before a byte could leave
the process rather than quietly reaching the network.

INV-05 (name-free): the corpus uses letter-coded synthetic
``Givenabc``/``Surnameabc`` tokens (letters, not digits -- the real extraction
layer rejects any name cell containing a digit as a misparsed date) and the
committed reviewed place vocabulary (``Wittenberg`` from ``place_groups``)
only. The printed record carries counts and the fixed
category names -- never a name, a place, a document path or a timestamp --
so it is safe to paste into a tracked file. Deterministic: no RNG, no date,
no environment read beyond argv; two runs print identical output.

Measured record (synthetic corpus, deterministic -- these are corpus counts,
not machine-specific timings; the record's home is this docstring and the
census the script prints): 12 cases -> 4 kept_with_conflict, 3
rejected_too_young, 2 rejected_same_document, 3 rejected_no_provenance.

Usage::

    python scripts/measure_marriage_death_conflicts.py
    python scripts/measure_marriage_death_conflicts.py --keep-temp

Exit codes: 0 = census recorded; 1 = a case's observed disposition disagreed
with its designed category (the loud gate regression).
"""

import argparse
import logging
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

# Run directly (``python scripts/measure_marriage_death_conflicts.py``) or
# via an editable install -- the repo's other measurement scripts do the same.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from odessa_tool import crawl  # noqa: E402
from odessa_tool.config import CrawlConfig  # noqa: E402
from odessa_tool.models import SearchHit  # noqa: E402

#: The four dispositions the gate can produce. Fixed order: the printed
#: record and the returned dict both follow it, so output is deterministic.
KEPT_WITH_CONFLICT = "kept_with_conflict"
REJECTED_TOO_YOUNG = "rejected_too_young"
REJECTED_SAME_DOCUMENT = "rejected_same_document"
REJECTED_NO_PROVENANCE = "rejected_no_provenance"
CATEGORIES = (
    KEPT_WITH_CONFLICT,
    REJECTED_TOO_YOUNG,
    REJECTED_SAME_DOCUMENT,
    REJECTED_NO_PROVENANCE,
)

#: Committed reviewed place vocabulary (``place_groups`` in
#: odessa_tool/data/name_variants.json) -- not a real family's place.
_PLACE = "Wittenberg"

_KEPT_NOTE_MARKER = " kept with death/marriage conflict: "
_REFUSED_NOTE_MARKER = " not recorded: "

#: How many synthetic cases each disposition contributes. Deliberately
#: uneven so a real count cannot be mistaken for a per-category constant.
_CASE_PLAN = (
    (KEPT_WITH_CONFLICT, 4),
    (REJECTED_TOO_YOUNG, 3),
    (REJECTED_SAME_DOCUMENT, 2),
    (REJECTED_NO_PROVENANCE, 3),
)


@dataclass(frozen=True)
class Case:
    """One synthetic conflict shape: the ordered documents its root search
    returns and the disposition the corpus designs it to produce."""

    index: int
    expected: str
    root: tuple[str, str]  # the husband token pair the crawl starts from
    hits: tuple[tuple[str, str], ...]  # (document_url, text), processing order
    marriage_url: str  # the document that states the marriage year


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


def _husband_line(given: str, surname: str, marriage_year: str | None) -> str:
    remark = f"   m. {marriage_year} in {_PLACE}" if marriage_year else ""
    return f"husband:   {surname}      {given}          2 Feb 1862 {_PLACE}{remark}\n"


def _wife_line(
    given: str, surname: str, birth_year: str = "1872", death_year: str | None = None,
) -> str:
    remark = f"   d. {death_year} in {_PLACE}" if death_year else ""
    return f"wife:      {surname}      {given}          5 Apr {birth_year} {_PLACE}{remark}\n"


def _build_cases() -> list[Case]:
    """The deterministic corpus: four conflict shapes, twelve cases."""
    cases: list[Case] = []
    index = 0

    def _next() -> tuple[str, str, str, str]:
        nonlocal index
        index += 1
        h_given, h_surname = _person(2 * index)
        w_given, w_surname = _person(2 * index + 1)
        return h_given, h_surname, w_given, w_surname

    for expected, count in _CASE_PLAN:
        for _ in range(count):
            h_given, h_surname, w_given, w_surname = _next()
            death_url = f"https://example.invalid/case_{index}_death.txt"
            sheet_url = f"https://example.invalid/case_{index}_sheet.txt"

            if expected == KEPT_WITH_CONFLICT:
                # Doc A states the wife's 1890 death and no marriage; doc B is
                # the family sheet stating the 1900 marriage. Different
                # documents -> external death -> keep with a conflict note.
                death_text = (
                    _husband_line(h_given, h_surname, None)
                    + _wife_line(w_given, w_surname, death_year="1890")
                )
                sheet_text = (
                    _husband_line(h_given, h_surname, "12 Jun 1900")
                    + _wife_line(w_given, w_surname)
                )
                cases.append(Case(
                    index, expected, (h_given, h_surname),
                    ((death_url, death_text), (sheet_url, sheet_text)),
                    sheet_url,
                ))
            elif expected == REJECTED_TOO_YOUNG:
                # The wife is 4 years old at the 1875 marriage: the age check
                # fires before the death check and the marriage is skipped.
                text = (
                    _husband_line(h_given, h_surname, "10 Mar 1875")
                    + _wife_line(w_given, w_surname, birth_year="1870")
                )
                cases.append(Case(
                    index, expected, (h_given, h_surname), ((sheet_url, text),), sheet_url,
                ))
            elif expected == REJECTED_SAME_DOCUMENT:
                # One sheet states both the 1890 death and the 1900 marriage:
                # the sheet's own contradiction keeps the pre-M047 skip.
                text = (
                    _husband_line(h_given, h_surname, "12 Jun 1900")
                    + _wife_line(w_given, w_surname, death_year="1890")
                )
                cases.append(Case(
                    index, expected, (h_given, h_surname), ((sheet_url, text),), sheet_url,
                ))
            elif expected == REJECTED_NO_PROVENANCE:
                # Doc A carries no URL at all (a snippet-only hit), so the
                # death year has no usable provenance; doc B states the
                # marriage. "Unknown, therefore not external" -> reject.
                death_text = (
                    _husband_line(h_given, h_surname, None)
                    + _wife_line(w_given, w_surname, death_year="1890")
                )
                sheet_text = (
                    _husband_line(h_given, h_surname, "12 Jun 1900")
                    + _wife_line(w_given, w_surname)
                )
                cases.append(Case(
                    index, expected, (h_given, h_surname),
                    (("", death_text), (sheet_url, sheet_text)),
                    sheet_url,
                ))
    return cases


def _run_case(case: Case, workdir: Path, logger: logging.Logger):
    """Run the real crawl over this case's stubbed documents.

    The three patches are the repo's standard crawl-test transport seam. They
    are installed for this run only and always restored, so repeated cases
    cannot leak a stub into the next run.
    """
    documents = {url: text for url, text in case.hits if url}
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


def _observed_disposition(graph, marriage_url: str) -> str:
    """Classify one case's real crawl result into a disposition.

    Kept: a recorded marriage plus the conflict note on BOTH spouses.
    Rejected: no recorded marriage, one ``not recorded:`` note, split by the
    reason text (too young) and by the death provenance's document URL
    (same-document vs no usable provenance).
    """
    recorded = list(graph.recorded_marriages())
    notes = [(person, note) for person in graph.people() for note in person.notes]

    if recorded:
        person_a, person_b = recorded[0][0], recorded[0][1]
        by_id = {person.id: person for person in graph.people()}
        for owner_id, other_id in ((person_a, person_b), (person_b, person_a)):
            owner = by_id[owner_id]
            prefix = f"Marriage to {by_id[other_id].display_name()}{_KEPT_NOTE_MARKER}"
            if not any(note.startswith(prefix) for note in owner.notes):
                raise AssertionError(
                    "a recorded marriage is missing its conflict note on one spouse"
                )
        return KEPT_WITH_CONFLICT

    refused = [
        note for _person, note in notes
        if note.startswith("Marriage to ") and _REFUSED_NOTE_MARKER in note
    ]
    if not refused:
        raise AssertionError("no recorded marriage and no 'not recorded:' note")
    reason = refused[0].split(_REFUSED_NOTE_MARKER, 1)[1]
    if "years old at marriage" in reason:
        return REJECTED_TOO_YOUNG
    death_urls = {
        person.fact_provenance["death_year"].document_url
        for person in graph.people()
        if "death_year" in person.fact_provenance
    }
    if marriage_url and marriage_url in death_urls:
        return REJECTED_SAME_DOCUMENT
    return REJECTED_NO_PROVENANCE


def measure(keep_temp: bool = False) -> dict[str, int]:
    """Run every corpus case and return the disposition counts.

    Raises AssertionError when an observed disposition disagrees with the
    one the corpus designed -- the gate-regression signal.
    """
    logger = logging.getLogger("measure_marriage_death_conflicts")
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
            observed = _observed_disposition(graph, case.marriage_url)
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


def render_record(counts: dict[str, int]) -> str:
    """The fixed-order, name-free record text (deterministic by construction)."""
    total = counts["cases"]
    lines = [
        "marriage chronology gate census (M047/S01, D047)",
        "surface: odessa_tool.crawl.run_crawl over a synthetic offline corpus",
        "names: letter-coded synthetic tokens only (INV-05); places: reviewed only",
        f"cases: {total}",
    ]
    for category in CATEGORIES:
        lines.append(f"{category}: {counts[category]}")
    rejected = sum(
        counts[category] for category in CATEGORIES if category.startswith("rejected_")
    )
    lines.append(f"rejected_total: {rejected}")
    lines.append(f"kept_with_conflict_total: {counts[KEPT_WITH_CONFLICT]}")
    lines.append(
        "note: every case's observed disposition matched its designed category"
    )
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> dict[str, int]:
    parser = argparse.ArgumentParser(
        description=(
            "Name-free kept-vs-rejected census of the provenance-aware "
            "marriage/death chronology gate (offline, deterministic)."
        ),
    )
    parser.add_argument(
        "--keep-temp", action="store_true",
        help="keep the synthetic corpus workdir and print its path on stderr",
    )
    args = parser.parse_args(argv)

    counts = measure(keep_temp=args.keep_temp)
    sys.stdout.write(render_record(counts))
    return counts


if __name__ == "__main__":
    try:
        main()
    except AssertionError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)
