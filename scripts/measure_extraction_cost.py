"""Measure the per-subject extraction re-scan tail that M011/S02's
shared per-document parse/scan/index pass targets, and carry the
slice's before/after wall-clock record for it (T01's pre-refactor
baseline side by side with T05's post-refactor re-measure).

This script is OFFLINE and CACHE-FREE by construction: it never touches
.odessa_cache, never constructs PoliteSession or any HTTP session, and
never opens a network connection (tests/test_measure_extraction_cost.py
pins both by monkeypatching socket and by asserting no cache/http
import).  It builds two deterministic synthetic corpora with NUMBERED
synthetic names (the sibling measure_review_graphs_cost.py script's
Given####/Surname#### convention -- no real names, INV-05), sweeps
N=10 subjects through the REAL extract_relatives per document, and
records per-corpus wall time plus call counts through seam-stable
call-through proxies.

The two corpora mirror the two extraction shapes S02's refactor builds a
shared per-document pass for (the M011 vision's real-run shapes: the big
multi-family compilations whose every block re-parses per subject, and
the 3.1M-char Koblenz registers re-scanned per subject):

* corpus 1 -- a family-group-sheet collection: --sheets (default 15,000:
  the plan's ~15-20k-block, ~3-4M-char corpus range)
  koblenz blocks of five labelled rows (husband, wife, children, father,
  mother, each with the 2+ space field gutters _split_fields requires).
  The sweep subjects sit in the father rows, one block in every
  --subjects block (9000+ numbered names), with the block's husband
  carrying the subject's family surname so the father row reconciles to
  the husband's couple side exactly the way real koblenz compilation
  sheets reconcile a patriarch row -- each subject's mention and
  subject-relative emission is real work across thousands of blocks of
  one document.
* corpus 2 -- a REG-FM register: --rows (default 30,000) fixed-width
  rows built on the header geometry tests/test_memoization.py's
  _REGISTER_DOC literal documents (the column starts and cell widths
  that actually parse; rows keep the template's mixed 1/2-digit day
  widths exactly because the safe-gutter derivation needs them). A row
  in every 48 is one of the sweep subjects' names (625 rows per subject
  -> ~1,875 person facts per subject: the row's own fact plus the
  father-cell and mother-cell mention, the plan-time probe's exact
  shape), so the register matcher scans the full row set per subject
  with real matching work at the end of it.

The sweep emulates the crawl's memo state across subjects exactly
(D-02): the document-level parse memos
(_segment_family_group_sheets, _parsed_family_sheets,
_record_context_birth_data, registers._parse_rows,
registers._refusal_reason) pay ONE cold pass on subject 1 and then
serve hits --
what the crawl's document_texts re-reads produce -- while every module
memo is cleared before AND after each corpus so a run is self-contained
and two runs measure the same work (the T04 shared register identity
map, registers._identity_index, is one of them -- keyed on the document
text exactly like _parse_rows).

Call counts run through call-through proxies wrapping three seam-stable
entry points, all of which exist today AND survive the refactor (the
shared builders keep calling them, once per document):

  extraction._parse_family_group_sheet_block
      pre-refactor: (1 + subjects) x blocks per document (the
      record-context builder parses every block once, then every
      subject's subject-relative pass re-parses every block);
      post-refactor: 1 x blocks.
  registers._identity
      pre-refactor: (rows + 1) x subjects (the matcher normalizes every
      row per subject); post-refactor: rows x 1 + one want lookup per
      subject (the shared register identity map normalizes each row once
      per document; the subject-relative comparison keeps its own
      resolved-identity lookup).
  parsing.split_paragraphs
      pre-refactor: 1 x subjects (every subject's _context_windows
      re-splits); post-refactor: 1 x document.

The refactor's proof is the counter DROP against byte-identical
extraction output (tests/test_extraction_golden.py is the byte pin;
this script is the wall record). The split seam is wired double (the
parsing module global AND extraction's imported binding, which resolve
through different namespaces) so the counter stays stable against the
refactor changing where the per-document split is called from.

Measured numbers -- THE COMPLETE BEFORE/AFTER WALL RECORD, M011/S02.
The before half is T01's PRE-REFACTOR BASELINE (M011/S02 T01), the
after half is T05's POST-REFACTOR RE-MEASURE (M011/S02 T05); both from
THIS script on THESE corpora, on
the same machine and the same day (2026-10-12 -- the MEM273/L021
same-machine same-day discipline: wall numbers do not compare across
days, so a further re-measure re-records BOTH sides fresh rather than
carrying either column forward), system python3 = CPython 3.12.3,
Linux, the same machine as every earlier section-24 entry (see
docs/open_tasks.md section 24). Corpora: 15,000 blocks (4,505,880
chars) and 30,000 rows (3,300,168 chars); 10 subjects.

  corpus                       side     wall s   mean s/subj   block parses  identity calls  splits
  family-group sheets          pre       6.44    0.64 (max 1.53)     165,000               0      10
  family-group sheets          post      4.00    0.40 (max 1.92)      15,000               0       1
  REG-FM register              pre       1.89    0.19 (max 0.81)           0         300,010      10
  REG-FM register              post      1.48    0.15 (max 0.83)           0          30,010       1

  Repeat runs, same day (the noise bands, one per side): pre sheets
  6.27 s, register 1.86 s; post sheets 3.89-4.17 s across four
  repeats, register 1.48-1.58 s. The counters are byte-identical on
  every run -- 165,000 / 300,010 / 10 pre, 15,000 / 30,010 / 1 post --
  exact by construction; the walls carry a ~0.2-0.3 s band on this
  machine.

  The seam-stable counter drops -- the refactor's proof, each against
  byte-identical extraction output (the 12-entry golden battery in
  tests/test_extraction_golden.py passes unchanged with the two
  original entries byte-identical; the subject-relative fact counts are
  byte-identical on both sides: 30,070 sheet / 18,750 register per
  10-subject sweep -- 3,007 per sheet subject; 625 matching rows per
  register subject x 3 facts per matching row, the plan-time probe's
  exact per-row shape; no pair of a subject's same-named rows is
  in-separable here, so INV-03's parentage withholding never fires on
  this corpus):

    block parses  (1 + subjects) x blocks -> 1 x blocks       165,000 -> 15,000 (11x)
    identity      (rows + 1) x subjects  -> rows + subjects   300,010 -> 30,010 (10x)
    splits        subjects x document    -> 1 x document      10 -> 1 (10x)

  Reading the post-refactor walls honestly: the cold subject now pays
  the one-time per-document shared builds instead of a private re-parse
  (sheet corpus subject-1 wall 1.92 s -- the eager _scan_blocks line
  normalization, MEM278/L023; register subject-1 wall 0.83 s -- the
  cold identity-index build costing ~rows _identity calls once), while
  warm subjects drop to ~0.23-0.25 s (sheets) and ~0.07-0.08 s
  (register) from the pre-refactor ~0.55 s and ~0.12 s -- every
  subject's subject-relative floor is reached in less wall, and the
  one-time builds are memoized for later subjects (D-06, maxsize=1024;
  eager-vs-lazy is a known future lever, deliberately not taken).

  The residual -- what the drops do NOT cover, measured not assumed
  (cProfile over this script's full-scale sheet sweep, same
  machine/day, gsd_exec 99970c77): extract_relatives self-time is the
  per-subject window pattern scan -- the PATTERNS regex loop over each
  subject's mention windows (the `for window in windows: for pattern
  in PATTERNS:` loop in extract_relatives; 1.06 s of the sweep's
  instrumented cum this day) -- deliberately NOT shared and remains
  the per-subject floor, alongside the per-subject selection over the
  shared per-block entries (_family_sheet_candidates self-time 0.45 s,
  _matches_subject 0.28 s) and the emission. That per-subject
  selection cost is INV-01's own work, not overhead: subject-relative
  cost is what the invariant demands; only the subject-independent
  re-scans were removed.

  The real-corpus before/after over the private 243MB .odessa_cache
  stays the operator's scripts/compare_extraction.py job (D-09: its
  subject-list inputs and snapshot outputs hold real personal data and
  are never committed; the worktree cannot reach the gitignored
  cache) -- an operator run, never fabricated as done by the executor;
  the record this docstring carries is the synthetic-corpus
  same-machine same-day record only.

  Plan-time probe cross-check (recorded in T01, unchanged): gsd_exec
  93baa109: a ~4.47M-char / ~20k-block remark-heavier sheet corpus
  swept 24.95 s with _parse_family_group_sheet_block 220,000 calls /
  15.18 s cum = 61%; gsd_exec 4bdc8afa: a ~3.29M-char register swept
  4.21 s with the same 300,010 _identity calls. Those probe corpora
  were remark-heavier per block, so their walls are higher -- the
  counters, not the walls, are the cross-corpus-comparable part, and
  both the baseline and the re-measure above compare through THIS
  script on THESE corpora.

Usage:
  python scripts/measure_extraction_cost.py
  python scripts/measure_extraction_cost.py --sheets 40 --rows 60 --subjects 2  # quick smoke-check
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

# Always import the odessa_tool that ships next to this script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import odessa_tool.extraction as extraction
import odessa_tool.normalization as normalization
import odessa_tool.parsing as parsing
import odessa_tool.registers as registers
from odessa_tool.extraction import extract_relatives

# Deterministic corpora -------------------------------------------------------
#
# Every name is a LETTER-NUMBERED synthetic token (Givenaaaa/Surnameaaaa):
# a base-26 four-letter encoding of a person index. Why letters and not the
# S01 script's digit convention (Given####/Surname####): extraction's own
# name-shape check (_looks_like_name) rejects any name carrying a digit, so
# a digit-numbered subject would silently suppress the sheet corpus's
# subject-relative person-fact work while still scanning it -- letter
# numbers keep the numbering deterministic AND the emitted work real
# (INV-05-clean by construction: the tokens carry no real names). Person
# number ranges are disjoint so a sweep subject's name can never accidentally
# equal a filler's name: in the sheet corpus husbands' given names are 20000+
# (their surnames are the sweep subjects' own for the blocks that name them
# -- the patriarch-row shape), wives are 60000+, children 80000+,
# grandmothers 95000+; the sweep subjects are 9000+. In the register corpus
# row people are 1000..5999; the sweep subjects are 9000+. Mention counts
# are exactly reproducible.

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
# Place tokens from the reviewed place lexicon, so this script's text stays
# inside the same vocabulary the fixtures use (INV-05).
_PLACES = ("Neu Arcis", "Sterbweideenstal", "Arzis", "Kulm", "Sarata", "Kandel")


def _num(k: int) -> str:
    """Base-26 zero-padded four-letter rendering of a person index: 0 =
    'aaaa'. Deterministic, digit-free (extraction's name-shape check
    rejects digits), and unique across the whole index range."""
    s = ""
    for _ in range(4):
        s = chr(97 + (k % 26)) + s
        k //= 26
    return s


def _sn(k: int) -> str:
    return f"Surname{_num(k)}"


def _gv(k: int) -> str:
    return f"Given{_num(k)}"


def build_sheet_corpus(n_sheets: int, n_subjects: int) -> str:
    """A family-group-sheet collection: n_sheets koblenz blocks, each five
    labelled rows (husband, wife, children, father, mother) with 2+ space
    field gutters. The sweep subjects sit in the father rows, one block in
    every n_subjects, and the father row reconciles to the husband's side
    exactly the way real koblenz sheets do (the patriarch row carries the
    family's surname), so the subject-relative emission is real per-block
    work. Person number ranges are disjoint so no filler name can ever
    equal a sweep subject's name."""
    blocks: list[str] = []
    for u in range(n_sheets):
        place = _PLACES[u % len(_PLACES)]
        day = (u % 28) + 1
        month_h, month_w = _MONTHS[(u // 3) % 12], _MONTHS[(u // 5) % 12]
        month_c, month_f = _MONTHS[(u // 7) % 12], _MONTHS[(u // 11) % 12]
        month_m = _MONTHS[(u // 13) % 12]
        y_h, y_w = 1810 + (u % 60), 1810 + (u % 60)
        y_c, y_f, y_m = 1880 + (u % 20), 1810 + (u % 40), 1820 + (u % 40)
        s_j = u % n_subjects  # which sweep subject this block's family carries
        h_k, w_k, m_k = 20_000 + u, 60_000 + u, 95_000 + (u % 25)
        # The husband carries the SUBJECT's family surname (the patriarch's
        # children's sheets: the father row reconciles to the husband's
        # side, INV-02 exact surname match), with a given name distinct
        # from the subject's own.
        blocks.append(
            f"husband:   {_sn(9000 + s_j)}  {_gv(h_k)}  {day} {month_h} {y_h} {place}\n"
            f"wife:      {_sn(w_k)}  {_gv(w_k)}  {day} {month_w} {y_w} {place} m. 9 Jun 1883 in {place}\n"
            f"children:                 {_gv(80_000 + (u % 10))}  {day} {month_c} {y_c} {place}\n"
            f"father:    {_sn(9000 + s_j)}  {_gv(9000 + s_j)}  {day} {month_f} {y_f} {place}\n"
            f"mother:    {_sn(m_k)}  {_gv(m_k)}  {day} {month_m} {y_m} {place}\n"
        )
    return "\n".join(blocks) + "\n"


# The register template: the reviewed REG-FM geometry that actually parses
# (tests/test_memoization.py's _REGISTER_DOC). Rows are built by writing
# same-width cells onto this template's column starts: name [0:41-len(date)],
# the mixed-width date, place [42:56], father [56:72], mother [72:97], the
# film/pge tail [97:109]. The mixed 1/2-digit day widths are part of the
# geometry (the safe-gutter derivation needs them to keep the Date column
# from being cut inside a cell).
_TEMPLATE_ROW = (
    "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Sterbweiderich       "
    "Quellenfeld, Christiana  2766533/1 14"
)


def build_register_corpus(n_rows: int, n_subjects: int) -> str:
    """A REG-FM register: n_rows fixed-width rows on the header geometry the
    _REGISTER_DOC literal documents. A row in every 48 is one of the sweep
    subjects' names; the rest rotate a 5,000-identity filler pool."""
    header = (
        "Last, First                   Date   Year Place         Father          "
        "Mother                   Film/It   Pge"
    )
    title = "Neu Arcis Birth Records, 1850-1920 (synthetic register)"
    lines = [title, "", header]
    for i in range(n_rows):
        if i % 48 < 10:
            j = (i % 48) % n_subjects  # the sweep subject named in this row
            surname, given = _sn(9000 + j), _gv(9000 + j)
        else:
            fill = 1000 + ((i * 37) % 5000)
            surname, given = _sn(fill), _gv(fill)
        # Date and place encode the row's block ordinal r = i // 48, so a
        # same-named subject's rows (stride 48, one per r) get pairwise
        # distinct (year, place) pairs: the identity guards keep every pair
        # separable (INV-03's withholding never fires at this scale), which
        # is the plan-time probe's measured per-row shape (the row's own
        # fact plus the two parent-cell mentions per matching row).
        r_block = i // 48
        date = f"{(r_block % 28) + 1} {_MONTHS[(r_block // 28) % 12]} {1850 + (r_block % 130)}"
        place = _PLACES[(r_block // 130) % len(_PLACES)]
        father = _gv((i // 3) % 90)
        mother = f"{_sn(100 + ((i // 3) % 90))}, {_gv(100 + ((i // 3) % 90))}"
        film = f"{1766533 + (i % 3)}/1 {((i // 20) % 90) + 10:02d}"
        row = (
            f"{surname}, {given}".ljust(41 - len(date))
            + date
            + " " + place.ljust(14)
            + father.ljust(16)
            + mother.ljust(25)
            + film
        )
        assert len(row) == len(_TEMPLATE_ROW), (len(row), row)
        lines.append(row)
    return "\n".join(lines) + "\n"


# Memo state + seam proxies ---------------------------------------------------

def _clear_module_memos() -> None:
    """Reset every module-level memo the extraction path reads, so each
    corpus measurement starts from a cold document state and two runs of
    this script in one process do identical work."""
    extraction._segment_family_group_sheets.cache_clear()
    extraction._parsed_family_sheets.cache_clear()
    extraction._record_context_birth_data.cache_clear()
    extraction._scan_blocks.cache_clear()
    registers._parse_rows.cache_clear()
    registers._refusal_reason.cache_clear()
    # T04: the shared register identity index is part of the same
    # text-keyed stack -- without this clear, a second run over the same
    # corpus would hit run 1's index and report a zero row pass.
    registers._identity_index.cache_clear()
    # R083: the sibling/spouse relationship index is the same text-keyed
    # stack -- without this clear, a second run would hit run 1's index
    # and report a zero parent-cell identity pass.
    registers._relationship_index.cache_clear()
    normalization.normalize_name.cache_clear()


class _Seam:
    """Call-through proxies over the three seam-stable entry points,
    counting calls with per-subject attribution."""

    NAMES = ("block_parses", "identity", "splits")

    def __init__(self) -> None:
        self.subject = -1
        self.counts: dict[str, list[int]] = {name: [] for name in self.NAMES}
        self._originals: tuple = ()

    def install(self) -> None:
        self.subject = -1
        self.counts = {name: [] for name in self.NAMES}
        real_block = extraction._parse_family_group_sheet_block
        real_identity = registers._identity
        real_splits = parsing.split_paragraphs

        def _counting_block(lines):
            self.counts["block_parses"].append(self.subject)
            return real_block(lines)

        def _counting_identity(given, surname):
            self.counts["identity"].append(self.subject)
            return real_identity(given, surname)

        def _counting_splits(text):
            self.counts["splits"].append(self.subject)
            return real_splits(text)

        extraction._parse_family_group_sheet_block = _counting_block
        registers._identity = _counting_identity
        # Double-bind the split seam: parsing's module global AND the name
        # extraction imported (its call site resolves from its own
        # namespace) -- both delegate to the one real function, so the
        # counter is stable against the refactor changing which module
        # owns the call.
        parsing.split_paragraphs = _counting_splits
        extraction.split_paragraphs = _counting_splits
        self._originals = (real_block, real_identity, real_splits)

    def uninstall(self) -> None:
        real_block, real_identity, real_splits = self._originals
        extraction._parse_family_group_sheet_block = real_block
        registers._identity = real_identity
        parsing.split_paragraphs = real_splits
        extraction.split_paragraphs = real_splits
        self._originals = ()


def _counts_by_subject(seam: _Seam, name: str, n_subjects: int) -> list[int]:
    per = [0] * n_subjects
    for subject in seam.counts[name]:
        if 0 <= subject < n_subjects:
            per[subject] += 1
    return per


# The measurement -------------------------------------------------------------

def _measure_corpus(label: str, document_text: str, url: str, subjects: list[tuple[str, str]]) -> dict:
    """Sweep the subjects through the REAL extract_relatives over one
    document, with the crawl's memo state across subjects (one cold parse
    on subject 1, memo hits afterwards) and the seam proxy installed.
    Wall times are wall; counters carry per-subject attribution."""
    n_subjects = len(subjects)
    seam = _Seam()
    _clear_module_memos()
    walls: list[float] = []
    fact_counts: list[int] = []
    seam.install()
    try:
        for index, (given, surname) in enumerate(subjects):
            seam.subject = index
            t0 = time.monotonic()
            result = extract_relatives(document_text, given, surname, url)
            walls.append(time.monotonic() - t0)
            fact_counts.append(len(result.person_facts))
    finally:
        seam.subject = -1
        seam.uninstall()
        _clear_module_memos()
    first = _counts_by_subject(seam, "block_parses", n_subjects)[0]
    return {
        "label": label,
        "chars": len(document_text),
        "wall_s": sum(walls),
        "mean_s": statistics.mean(walls),
        "max_s": max(walls),
        "facts_total": sum(fact_counts),
        "facts_min": min(fact_counts),
        "facts_max": max(fact_counts),
        "block_parses": len(seam.counts["block_parses"]),
        "identity": len(seam.counts["identity"]),
        "splits": len(seam.counts["splits"]),
        # Which subject paid the cold per-document pass (subject 1) vs
        # the re-scan subjects -- the shape the refactor changes.
        "block_parses_first_subject": first,
    }


def _measure(documents: dict[str, tuple[str, str, str]], n_subjects: int) -> list[dict]:
    """documents: label -> (text, url); the subject sweep per document."""
    subjects = [(_gv(9000 + j), _sn(9000 + j)) for j in range(n_subjects)]
    return [_measure_corpus(label, text, url, subjects) for label, (text, url) in documents.items()]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Measure the per-subject extraction re-scan tail (M011/S02) and "
            "hold the pre-refactor baseline. Offline, cache-free, synthetic "
            "numbered names, nothing written to disk."
        ),
    )
    parser.add_argument(
        "--sheets", type=int, default=15_000,
        help="family-group-sheet blocks in corpus 1 (default 15,000: the "
             "plan's ~15-20k-block, ~3-4M-char corpus range)",
    )
    parser.add_argument(
        "--rows", type=int, default=30_000,
        help="REG-FM rows in corpus 2 (default 30,000)",
    )
    parser.add_argument(
        "--subjects", type=int, default=10,
        help="subjects swept through each document (default 10)",
    )
    args = parser.parse_args(argv)

    sheet_text = build_sheet_corpus(args.sheets, args.subjects)
    register_text = build_register_corpus(args.rows, args.subjects)
    url = "https://example.invalid/synth-extraction-corpus.txt"  # never fetched

    print(
        f"Synthetic corpora: {args.sheets:,} sheet blocks "
        f"({len(sheet_text):,} chars), {args.rows:,} register rows "
        f"({len(register_text):,} chars); {args.subjects} subjects swept "
        "through the real extract_relatives per document"
    )
    print()

    header = (
        f"{'corpus':<22}  {'wall s':>8}  {'mean s/subj':>11}  "
        f"{'block parses':>12}  {'identity':>8}  {'splits':>6}  {'facts':>10}"
    )
    print(header)
    print("-" * len(header))
    results = _measure(
        {
            "family-group sheets": (sheet_text, url),
            "REG-FM register": (register_text, url),
        },
        args.subjects,
    )
    for r in results:
        print(
            f"{r['label']:<22}  "
            f"{r['wall_s']:>8.2f}  "
            f"{r['mean_s']:>11.2f}  "
            f"{r['block_parses']:>12,}  "
            f"{r['identity']:>8,}  "
            f"{r['splits']:>6,}  "
            f"{r['facts_total']:>10,}"
        )

    print()
    print("Per-subject wall spread (the cold-parse subject vs re-scan subjects):")
    for r in results:
        print(
            f"  {r['label']}: mean {r['mean_s']:.2f}s, max {r['max_s']:.2f}s, "
            f"facts per subject {r['facts_min']:,}-{r['facts_max']:,}, "
            f"block parses on subject 1: {r['block_parses_first_subject']:,}"
        )

    print()
    print("Seam expectations (M011/S02 shared per-document pass; INV-01 untouched):")
    print(
        "  block parses (extraction._parse_family_group_sheet_block): "
        "pre (1+subjects) x blocks -> post 1 x blocks"
    )
    print(
        "  identity (registers._identity): "
        "pre (rows+1) x subjects -> post rows x 1 + subjects want lookups"
    )
    print(
        "  splits (parsing.split_paragraphs): "
        "pre subjects x doc -> post 1 x doc"
    )
    print()
    print(
        "Reading rule: byte-identical extraction output (tests/test_extraction_golden.py) "
        "plus these counters DROPPING is the refactor's proof; wall times compare "
        "same-machine same-day only (the docstring record)."
    )


if __name__ == "__main__":
    main()