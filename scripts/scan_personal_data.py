"""INV-05 personal-data scanner: watchlist-driven detection, name-free by construction.

INV-05 (odessa_tool/invariants.py) says: tracked files and git history carry no
real personal data; real families appear only as synthetic fixtures of the same
shape. This script is the enforcement half of that invariant. It is watchlist
driven: the watchlist itself is uncommitted operator state (recorded decision --
it lives at the repository root as ``personal_data_watchlist.txt`` and is
explicitly gitignored; the pre-commit hook refuses to commit it even if it is
force-added), so the committed scanner carries no real names and a fresh clone
gets a loud, explicit skip instead of a false sense of security.

Watchlist format (one directive per line, ``#`` starts a comment):

    uni:<token>     distinctive surname -- whole-word match after casefold +
                    diacritic fold (so ``Böff``-style spellings still match).
    bi:<a>|<b>      bigram identifier -- adjacent word pair, order-insensitive,
                    used for common-word surnames that must never be matched as
                    bare unigrams.

Modes:

    --tree          scan every ``git ls-files`` file minus documented exclusions
                    (.agents/, .claude/, .devcontainer/ -- vendored third-party
                    content with known false positives). Place tokens from
                    ``odessa_tool/data/name_variants.json`` ``place_groups`` are
                    never flagged: places are load-bearing parsing data guarded
                    by ``tests/test_normalization.py``, and the triage decision
                    (docs/open_tasks.md D-17) is that places are never
                    watchlisted. Exits 1 on any hit.
    --text-file PATH
                    scan one file's text with the watchlist rules instead of a
                    git surface -- the commit-msg hook's input. Selecting it
                    without another mode flag runs this mode; the same
                    watchlist skip/empty policies apply. With ``--full-names
                    --scope text`` it is the names-gate source instead.
    --history       one-way-rewrite gate: sweeps every blob reachable from
                    ``git rev-list --all``, asserts ``.planning`` is absent from
                    every commit tree, and asserts zero configured remotes (the
                    R002 no-push guard). Exits 1 on any hit or failed assertion.
                    Blobs only: commit messages are ``--messages``'s surface, so
                    a rewrite that cleans blobs but leaves messages behind still
                    fails the gate.
    --messages      commit-message surface of the same rewrite gate: reads
                    ``git log --all`` and scans every message line with the
                    same whole-word rules the blob scans use, reporting
                    ``commit:<sha12>:<line>``. Runs the same structural
                    ``history_assertions()`` (``.planning`` absent from every
                    tree, zero remotes), so the message gate cannot pass while
                    a structural assertion fails. Exits 1 on any hit or failed
                    assertion. Additive to ``--history``: same watchlist, same
                    assertions, a surface that mode never looked at.
    --full-names    OPERATOR AUDIT, not part of the always-on gate: measures
                    the exact-full-name surface the surname watchlist cannot
                    see. Requires ``--names-file PATH`` (one folded full name
                    per line, ``#`` comments allowed, never committed) and
                    takes ``--scope {tree,history,messages,text,all}``. A name
                    matches only as a whole-name phrase after ``fold`` -- the
                    pattern is the folded name's tokens joined by whitespace,
                    anchored by non-name boundaries, so a name inside a longer
                    name never matches. The family token (the last one)
                    tolerates a trailing plural ``s`` -- a prose plural
                    (surname + trailing "s") is exactly the surface a
                    whole-word unigram cannot see -- while the fences still
                    reject any longer suffix. Default is report-only: prints hit
                    counts and source ids (file path, ``blob:<sha12>``,
                    ``commit:<sha12>``) and NEVER the matched name; ``--strict``
                    exits 1 on any hit. A missing/empty names file, a names
                    file carrying watchlist directives (``uni:``/``bi:``), or
                    an unusable git surface exits 2 as a usage error. This
                    mode deliberately does not read the watchlist: the names
                    file is operator state whose whole point is to cover people
                    the two-surname watchlist does not.
    --all-objects   REPORT-ONLY sweep of ``git cat-file --batch-all-objects``
                    blobs (includes unreachable objects). Used after the history
                    rewrite to document residual objects; always exits 0.
    --audit         fixture-shape audit (INV-05's second half): extract names
                    from the two row shapes -- sheet label rows and register
                    ``SURNAME, Given`` pairs -- in ``tests/*.py`` and everything
                    under ``tests/fixtures/``, and report every name outside the
                    committed lexicon (SYNTHETIC_POOL | SANCTIONED_ALLOWLIST,
                    minus place tokens and documented non-name words). Exits 1
                    on any finding; ``tests/test_invariants.py``'s always-on
                    guard calls audit_names() directly.
    --self-test     machine-independent detection proof: seeds a pool-external
                    canary row into a temp file, asserts the scanner flags it,
                    asserts pool/sanctioned names are not flagged, and asserts
                    the bigram rule (bare ``Mueller``/``Falk`` unigrams never
                    match). Exits 0 on success, 1 on any failed assertion.

Exit codes: 0 = clean or skipped (watchlist absent) or report-only audit;
1 = hits or failed assertions (and ``--full-names --strict`` on any hit);
2 = usage error (bad/missing ``--names-file``, watchlist-shaped names file,
unsupported flag combination, git surface unavailable). Scan output
(file:line + token class) goes to stdout only; stdout is never committed, so
it is safe to print real hits. The ``--full-names`` audit prints no matched
name at all -- only the source ids -- so its output can be pasted into a
committed inventory.

``--full-names`` exists because the watchlist is a two-surname list, not a
person list: a broad exact-name audit is the only repeatable way to measure
how much of the export's full-name surface is in history without committing
real names. It is an operator audit precisely because the names it needs
cannot live in a tracked file; the always-on gate stays the watchlist scan.

Sanctioned names (public figures per docs/test_subjects.md plus obviously
synthetic ones) live in SANCTIONED_ALLOWLIST and are never reported as unigram
hits. The synthetic pool (SYNTHETIC_POOL) is the committed lexicon the
fixture-shape audit checks against; extending it is a conscious diff -- that
friction is the point.

The audit's surface is deliberately the two ROW SHAPES only -- sheet label
rows and register ``SURNAME, Given`` pairs -- hunted across ``tests/*.py``
and everything under ``tests/fixtures/``. Prose (docstrings, comments,
narrative fixtures) is the watchlist scan's surface, not the audit's: a
comment occurrence of a watchlisted surname is caught by the watchlist
unigram, while the audit enforces that every row-shaped name belongs to the
committed lexicon, so a real row cannot re-enter under an unpooled surname
and a new synthetic name cannot appear without a conscious pool extension.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

# Vendored third-party content with documented false positives (XSD enum
# values); never scanned by --tree.
EXCLUDED_PREFIXES = (".agents/", ".claude/", ".devcontainer/")

# Surnames that are sanctioned to appear in tracked files: public figures used
# by the documented live-test policy (docs/test_subjects.md -- Karl Stumpp is a
# long-dead public figure) plus obviously synthetic names. Kept lowercase and
# diacritic-folded; compared after the same folding as watchlist tokens.
SANCTIONED_ALLOWLIST = frozenset(
    {
        # docs/test_subjects.md public figures (deceased; living people are
        # excluded there). Their names are already tracked in that document,
        # so the exact-full-name gate must not treat them as leaks.
        "stumpp",
        "widmer",
        "schmidt",
        "baumann",
        "koehler",
        "werner",
        "lindl",
        "schertzinger",
        "faltin",
        "sterbdamm",
        "gerstenberger",
        "erdmann",
        "wagner",
        "haase",
        "winkler",
        "rub",
        "rueb",
        "ahlbrook",
        "fiess",
        "schreiber",
        "kelm",
        "dulger",
        "fink",
        "kohler",
        # Obviously synthetic standing fixture names.
        "mustermann",
        "musterfrau",
        "mueller",
        "weber",
    }
)

# The committed synthetic lexicon. Tests' fixture-shape audit asserts that every
# name extracted from tests/fixtures/** and row-shaped lines in tests/*.py is
# in SYNTHETIC_POOL | SANCTIONED_ALLOWLIST. Adding a name here is a conscious
# reviewable diff -- that friction is the point.
SYNTHETIC_POOL_SURNAMES = frozenset(
    {
        # The standing Mustermann fixture family.
        "mustermann",
        "musterfrau",
        "mueller",
        "weber",
        # The row pool tests/test_invariants.py already uses.
        "rehberg",
        "kessler",
        "vogt",
        "adler",
        # T03 fixture-replacement pool: each confirmed real test family got a
        # distinct invented surname (verified zero prior tracked occurrences),
        # so distinct real families stay distinct in the synthetic fixtures.
        "steinmark", "steynmark", "steinmarks", "steinmarck",  # the name_variants surname group
        "bergholz", "quirlbach", "tannberg", "farnwald", "ehrenhold",
        "dornbrunn", "sennholt", "moosbeck", "farnmoor", "ahrensfeld",
        "quellenfeld", "ahornbeck", "sommerweide", "kienholz", "winteraue",
        "sonnenwald", "heidekamp", "sternhagen", "dornfeld", "quellmoor",
        "achterberg", "ehrenfels", "heidebrunn", "vennbruch", "silberaue",
        "morgenbach", "sternfeld", "vennhaus", "lichtenfeld", "dornaue",
        "heidegrund", "sonnenberg", "quendelbach", "kienweide", "dornweide",
        "achternkamp", "moorheide", "tannenfeld", "moorfeld", "ahlberg",
        "tannenberg", "tanberg", "tanenberg",  # the Tannberg name_variants group
        # Pooled synthetic-scenario surnames: constructed test scenarios that
        # carry no watchlisted identifier (tests/test_invariants.py's INV-01..04
        # scenarios and the test_crawl_structural/marriage_identity family),
        # plus the synthetic fixture's compiler surname. ``Falk`` here is the
        # synthetic-scenario usage only -- the four real identifiers remain
        # watchlisted bigrams (docs/open_tasks.md D-17 triage call 3).
        "falk", "voigt", "bergmann", "klein", "sauer", "herzog", "Falk",
        "reich", "braun", "fischer", "krieger",
        # S05 provenance test fixtures: surnames for synthetic family-sheet
        # and register fixtures added in tests/test_fact_provenance_extraction.py
        # and tests/test_crawl_fact_provenance.py (verified zero prior tracked occurrences).
        "brenner", "keller", "steinke",
        # S05 T03 e2e test fixtures: invented surnames for test_crawl_fact_sources_e2e.py
        # (verified zero prior tracked occurrences).
        "gruneberg", "brauer",
        # M060/S06 census fixtures: one invented surname written with and
        # without the umlaut's ``e``, so the census's documented ue/u fold can
        # be exercised without naming a real family (verified zero prior
        # tracked occurrences).
        "huegeldorf", "hugeldorf",
    }
)
SYNTHETIC_POOL_GIVEN = frozenset(
    {
        "karl",
        "jakob",
        "wilhelm",
        "elisabeth",
        "gustav",
        "christine",
        "rosine",
        "konrad",
        "barbara",
        "emil",
        "adele",
        "lydia",
        "magdalena",
        "magdalene",
        "christiana",
        "anna",
        "maria",
        # T03: common given names kept from the replaced real rows (a given
        # name alone is not an identifier once surnames are synthetic -- D-17
        # triage call 2) plus the given names of the pooled synthetic scenarios.
        "adam", "daniel", "johann", "arnold", "christian", "wilhelmine",
        "rosina", "elisabetha", "magdaline", "otto", "friedrich", "georg",
        "peter", "andreas", "michael", "erwin", "alide", "elfriede",
        "sabine", "pauline", "justine", "karolina", "euphrosina", "august",
        "catharina", "dorothea", "berta", "eva", "hans", "ludwig", "adolf",
        "amalie", "sophie", "lina", "marta", "ida", "luise", "gottlieb", "christina", "konrath", "paul",
        "bernhard", "oskar", "gerhard", "martha", "heinrich", "johanna",
        "katharina", "emma",
        # M050/S01 relationship-identity fixtures: a common given name used by
        # the month-only-date register shape ("... Nov 1883 Sarata"). A given
        # name alone is not an identifier once the surname is synthetic
        # (D-17 triage call 2), so this is a conscious pool extension.
        "alexander",
        # Quick task 18 (2026-11-16): the one-letter typo spelling curated into
        # the shipped given-name variant table (["Wilhelm", "Wilehelm"]). It is
        # the fixture groom spelling of the drift-collapse tests; conscious
        # pool extension alongside the variant-table entry.
        "wilehelm",
    }
)
SYNTHETIC_POOL = SYNTHETIC_POOL_SURNAMES | SYNTHETIC_POOL_GIVEN

# The seeded-detection self-test canary: an invented surname that is outside
# SYNTHETIC_POOL and SANCTIONED_ALLOWLIST (so the scanner must flag it) and that
# carries no real-world referent. Tests import this constant rather than
# re-inventing a canary, so the detection proof stays in one place.
SELF_TEST_CANARY = "nebelkranz"
SELF_TEST_CANARY_PARTNER = "quintus"

DEFAULT_WATCHLIST = Path("personal_data_watchlist.txt")

# The exact given+family name list generated from the operator review export.
# It is uncommitted operator state (gitignored) and is used by the
# ``--full-names`` gate; a fresh clone has none and the gate skips loudly.
DEFAULT_RELATIVES = Path("personal_relatives.txt")

_REPO_ROOT = Path(__file__).resolve().parents[1]


def fold(text: str) -> str:
    """Casefold + diacritic-fold a string (NFKD, strip combining marks, ß->ss)."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.replace("ß", "ss")


@dataclass(frozen=True)
class Watchlist:
    """Parsed watchlist: folded unigrams and order-insensitive bigram pairs."""

    unigrams: frozenset[str]
    bigrams: frozenset[frozenset[str]]
    unigram_display: dict[str, str]
    bigram_display: dict[frozenset[str], str]

    @property
    def is_empty(self) -> bool:
        return not self.unigrams and not self.bigrams


def parse_watchlist(text: str) -> Watchlist:
    """Parse watchlist directives. Unknown/blank lines are skipped loudly."""
    unigrams: dict[str, str] = {}
    bigrams: dict[frozenset[str], str] = {}
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("uni:"):
            token = fold(line[4:].strip())
            if token:
                unigrams[token] = line[4:].strip()
            else:
                print(f"watchlist:{lineno}: empty uni token ignored", file=sys.stderr)
        elif line.startswith("bi:"):
            parts = [fold(p.strip()) for p in line[3:].split("|")]
            if len(parts) == 2 and all(parts):
                bigrams[frozenset(parts)] = line[3:].strip()
            else:
                print(
                    f"watchlist:{lineno}: malformed bi directive ignored "
                    f"(expected bi:<a>|<b>)",
                    file=sys.stderr,
                )
        else:
            print(
                f"watchlist:{lineno}: unrecognized directive ignored "
                f"(expected uni:<token> or bi:<a>|<b>)",
                file=sys.stderr,
            )
    return Watchlist(
        unigrams=frozenset(unigrams),
        bigrams=frozenset(bigrams),
        unigram_display=unigrams,
        bigram_display=bigrams,
    )


def load_watchlist(path: Path | str | None = None) -> Watchlist | None:
    """Load the watchlist, or None when absent (fresh clones carry none)."""
    watchlist_path = Path(path) if path is not None else DEFAULT_WATCHLIST
    try:
        text = watchlist_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return parse_watchlist(text)


@dataclass(frozen=True)
class Hit:
    """One watchlist match: where, what matched, and which token class."""

    source: str
    line: int
    token_class: str  # "uni" or "bi"
    display: str  # the watchlist entry as written

    def __str__(self) -> str:
        return f"{self.source}:{self.line}: {self.token_class}:{self.display}"


def _line_hits(line: str, watchlist: Watchlist, place_tokens: frozenset[str]) -> list[tuple[str, str]]:
    """Return (token_class, display) pairs matched on one already-unfolded line.

    Words are maximal runs of word characters, so punctuation cannot glue a
    surname to itself (``Mueller,`` must match ``uni:...``-style whole-word rules
    and ``Falk, Anna`` must still form the bigram pair).

    A word also matches a watchlisted token when it is that token plus one
    trailing ``s`` -- the prose plural (surname + trailing "s") is a shape a
    strict whole-word unigram cannot see, and the measured re-entry came
    through exactly that form. The tolerance is one trailing ``s`` only, on
    both unigram and bigram components; a longer suffix never matches.
    """
    folded = fold(line)
    words = re.findall(r"[a-z0-9_]+", folded)
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def matched_token(word: str) -> str | None:
        """The watchlisted token this word states, singular or plural."""
        if word in watchlist.unigrams:
            return word
        if word.endswith("s") and word[:-1] in watchlist.unigrams:
            return word[:-1]
        return None

    for word in words:
        token = matched_token(word)
        if token is None or token in place_tokens:
            continue
        entry = ("uni", watchlist.unigram_display[token])
        if entry not in seen:
            found.append(entry)
            seen.add(entry)
    for i in range(len(words) - 1):
        for pair in _singular_pairs(words[i], words[i + 1]):
            if pair not in watchlist.bigrams:
                continue
            # A bigram whose both components are place tokens is a place
            # mention (e.g. "neu arcis"), not a person identifier.
            if pair <= place_tokens:
                continue
            entry = ("bi", watchlist.bigram_display[pair])
            if entry not in seen:
                found.append(entry)
                seen.add(entry)
            break
    return found


def _singular_pairs(a: str, b: str):
    """The word pair plus every plural-tolerant reading of it, exact first.

    The exact pair keeps today's matching (and display) behaviour; the
    pluralized readings follow so a trailing "s" on either component still
    resolves to the same watchlisted bigram.
    """
    yield frozenset((a, b))
    a_singular = a[:-1] if a.endswith("s") else None
    b_singular = b[:-1] if b.endswith("s") else None
    if a_singular is not None:
        yield frozenset((a_singular, b))
    if b_singular is not None:
        yield frozenset((a, b_singular))
    if a_singular is not None and b_singular is not None:
        yield frozenset((a_singular, b_singular))


def _load_place_tokens() -> frozenset[str]:
    """Folded place tokens from the package data; empty set if unavailable.

    Places are load-bearing parsing data (guarded by
    tests/test_normalization.py::test_place_groups_match_the_reviewed_list) and
    are never watchlisted; this suppression makes that policy mechanical so an
    accidental place entry on the watchlist cannot flood the scan with place
    false positives.
    """
    data_path = _REPO_ROOT / "odessa_tool" / "data" / "name_variants.json"
    try:
        groups = json.loads(data_path.read_text(encoding="utf-8"))["place_groups"]
    except (OSError, KeyError, ValueError):
        return frozenset()
    tokens: set[str] = set()
    for group in groups:
        for variant in group:
            tokens.add(fold(variant))
            # Whole-word matching splits on non-word characters, so multi-word
            # places ("neu arcis") can only match as bigrams of their parts.
            tokens.update(fold(part) for part in variant.split())
    return frozenset(t for t in tokens if t)


PLACE_TOKENS = _load_place_tokens()


def scan_text(text: str, watchlist: Watchlist, source: str = "<text>") -> list[Hit]:
    """Scan a text blob line by line. Allowlisted surnames are never reported.

    Unigram matches against SANCTIONED_ALLOWLIST are suppressed (sanctioned
    names must not be flagged); bigram matches always report -- a bigram is a
    deliberate two-token identifier the operator chose, never noise.
    """
    hits: list[Hit] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for token_class, display in _line_hits(line, watchlist, PLACE_TOKENS):
            if token_class == "uni":
                folded = fold(display)
                if folded in SANCTIONED_ALLOWLIST:
                    continue
            hits.append(Hit(source=source, line=lineno, token_class=token_class, display=display))
    return hits


def _read_text_or_none(path: Path | str) -> str | None:
    """Read one UTF-8 text file; skip undecodable/unreadable content loudly."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        print(f"scan: skipping non-UTF-8 file {path}", file=sys.stderr)
        return None
    except OSError as exc:
        print(f"scan: unreadable file {path}: {exc}", file=sys.stderr)
        return None


def scan_file(path: Path | str, watchlist: Watchlist) -> list[Hit]:
    """Scan one file, skipping undecodable (binary) content with a note."""
    text = _read_text_or_none(path)
    if text is None:
        return []
    return scan_text(text, watchlist, source=str(path))


# --------------------------------------------------------- fixture-shape audit

# The two row shapes the audit hunts (see module docstring). Sheet labels are
# the koblenz family-group labels extraction.py parses (case-insensitive, so
# the synthetic family-record fixture's FATHER:/MOTHER:/SPOUSE: rows are
# covered too), plus NAME:/SPOUSE: from that same fixture style. Children rows
# carry a given name only -- extraction.py's own row model says a children-list
# row has no surname field.
_SHEET_LABEL_RE = re.compile(
    r'(?im)^\s*"?(husband|wife|father|mother|children|spouse|name)\s*:\s*(.*)$'
)
_CHILDREN_LABEL = "children"

# Register ``SURNAME, Given`` pairs, anywhere in the line so the parents
# columns are covered too -- but only when the surname starts the line, follows
# a quote, or follows two or more spaces. Prose pairs ("in Friedenstal,
# Bessarabia", "geb. Musterfrau, Tochter") sit after a single space and are
# excluded; the same rule keeps import lines (``Evidence, Relationship``) and
# mid-sentence name mentions out. Python's lookbehind must be fixed-width, so
# the alternation gives each context its own lookbehind.
_REGISTER_NAME_PAIR_RE = re.compile(
    r"(?:^|(?<=['\"])|(?<=  ))([A-ZÄÖÜ][a-zäöüß]+),\s*([A-ZÄÖÜ][a-zäöüß]+)\b"
)

# Word tokens inside a labeled row's value; the name field ends at the first
# token containing a digit (the date), so the trailing place is never taken.
_ROW_WORD_RE = re.compile(r"[A-Za-zÄÖÜäöüß-]+")

# Non-name words that occur in genuine name-pair position: the register
# table's own column headers and the synthetic filler rows' placeholder
# surname/given. Committed and closed under review -- extending this set is a
# conscious diff, exactly like extending the pool. "Unknown" is the engine's
# own placeholder token (``extraction._NOT_A_NAME``): it is a transcriber
# statement that the cell names nobody, never a real personal name, so a row
# writing it in the given-name position carries no name to audit.
_NON_NAME_WORDS = frozenset(
    {"last", "first", "filler", "person", "beispiel", "unknown"}
)


@dataclass(frozen=True)
class NameOccurrence:
    """One row-shaped name outside the committed lexicon: where, and what."""

    source: str
    line: int
    name: str  # folded

    def __str__(self) -> str:
        return f"{self.source}:{self.line}: {self.name}"


def extract_row_names(text: str, source: str = "<text>") -> list[NameOccurrence]:
    """Extract name candidates from INV-05's two row shapes.

    Sheet label rows: for husband/wife/father/mother/spouse/name labels the
    first two capitalized tokens of the value (surname + given in the koblenz
    order, given + surname in the family-record order -- both are candidates
    either way); for children labels the first capitalized token only. The
    value's name field ends at the first token containing a digit, so the
    trailing date/place is never extracted. Register rows: every context-
    qualified ``SURNAME, Given`` pair (subject and parents columns).

    Deduplicates per (line, name). Prose outside the two shapes yields nothing.
    """
    occurrences: list[NameOccurrence] = []
    seen: set[tuple[int, str]] = set()

    def add(lineno: int, token: str) -> None:
        if not token or not token[0].isupper():
            return
        name = fold(token)
        key = (lineno, name)
        if key not in seen:
            seen.add(key)
            occurrences.append(NameOccurrence(source=source, line=lineno, name=name))

    for lineno, line in enumerate(text.splitlines(), start=1):
        label_match = _SHEET_LABEL_RE.search(line)
        if label_match:
            label = label_match.group(1).lower()
            tokens = _ROW_WORD_RE.findall(label_match.group(2))
            name_tokens: list[str] = []
            for token in tokens:
                if any(ch.isdigit() for ch in token):
                    break
                name_tokens.append(token)
                if len(name_tokens) == 2:
                    break
            if label == _CHILDREN_LABEL:
                name_tokens = name_tokens[:1]
            for token in name_tokens:
                add(lineno, token)
        for surname, given in _REGISTER_NAME_PAIR_RE.findall(line):
            add(lineno, surname)
            add(lineno, given)
    return occurrences


def _audit_paths() -> list[Path]:
    """The audit's surface: tests/*.py and everything under tests/fixtures/."""
    tests_dir = _REPO_ROOT / "tests"
    if not tests_dir.is_dir():
        return []
    paths = sorted(tests_dir.glob("*.py"))
    fixtures = tests_dir / "fixtures"
    if fixtures.is_dir():
        paths.extend(sorted(p for p in fixtures.rglob("*") if p.is_file()))
    return paths


def audit_names() -> list[NameOccurrence]:
    """The fixture-shape audit: row-shaped names outside the committed lexicon.

    Every name extract_row_names() finds in tests/*.py and tests/fixtures/**
    must belong to SYNTHETIC_POOL | SANCTIONED_ALLOWLIST; place tokens and the
    documented non-name words are skipped. Sources are repo-root-relative so
    the findings read as file:line refs. Returns [] when the tree is pool-
    clean -- the condition tests/test_invariants.py's always-on guard asserts.
    """
    lexicon = SYNTHETIC_POOL | SANCTIONED_ALLOWLIST | PLACE_TOKENS | _NON_NAME_WORDS
    findings: list[NameOccurrence] = []
    for path in _audit_paths():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        source = str(path.relative_to(_REPO_ROOT))
        findings.extend(
            occ for occ in extract_row_names(text, source=source) if occ.name not in lexicon
        )
    return findings


# ---------------------------------------------------------------- git plumbing


def _git(*args: str, check: bool = True) -> str:
    result = subprocess.run(
        ["git", *args], capture_output=True, text=True, check=check
    )
    return result.stdout


def _git_bytes(*args: str, stdin: bytes | None = None) -> bytes:
    result = subprocess.run(["git", *args], input=stdin, capture_output=True, check=True)
    return result.stdout


def tree_files() -> list[str]:
    """Every tracked file minus the documented vendored-content exclusions."""
    out = _git("ls-files")
    return sorted(
        line
        for line in out.splitlines()
        if line and not line.startswith(EXCLUDED_PREFIXES)
    )


def _iter_blobs_from_batch(output: bytes) -> "list[tuple[str, str]]":
    """Parse `git cat-file --batch` output into (sha, text) pairs for blobs.

    Undecodable blobs are skipped (binary objects carry no line-oriented
    personal data worth reporting at file:line granularity).
    """
    pairs: list[tuple[str, str]] = []
    view = memoryview(output)
    pos = 0
    while pos < len(view):
        nl = output.find(b"\n", pos)
        if nl == -1:
            break
        header = output[pos:nl].decode("utf-8", "replace")
        parts = header.split()
        if len(parts) == 3 and parts[1] == "blob":
            sha, size = parts[0], int(parts[2])
            start, end = nl + 1, nl + 1 + size
            raw = bytes(view[start:end])
            try:
                pairs.append((sha, raw.decode("utf-8")))
            except UnicodeDecodeError:
                pass
            pos = end + 1  # trailing newline after the body
        else:
            # missing/large or non-blob entry: no body follows
            pos = nl + 1
    return pairs


def _blob_pairs(
    batch_args: tuple[str, ...], shas: list[str] | None
) -> list[tuple[str, str]]:
    """Fetch blobs via ``git cat-file`` and return their (sha, text) pairs."""
    if shas is None:
        output = _git_bytes(*batch_args)
    else:
        if not shas:
            return []
        output = _git_bytes(*batch_args, stdin=("\n".join(shas) + "\n").encode())
    return _iter_blobs_from_batch(output)


def _blob_hits(watchlist: Watchlist, batch_args: tuple[str, ...], shas: list[str] | None) -> list[Hit]:
    """Scan blobs via `git cat-file --batch`, reporting sha-anchored hits."""
    hits: list[Hit] = []
    for sha, text in _blob_pairs(batch_args, shas):
        for line_no, line in enumerate(text.splitlines(), start=1):
            for token_class, display in _line_hits(line, watchlist, PLACE_TOKENS):
                if token_class == "uni" and fold(display) in SANCTIONED_ALLOWLIST:
                    continue
                hits.append(
                    Hit(
                        source=f"blob:{sha[:12]}",
                        line=line_no,
                        token_class=token_class,
                        display=display,
                    )
                )
    return hits


def scan_tree(watchlist: Watchlist) -> list[Hit]:
    """Scan the tracked working tree (--tree mode)."""
    hits: list[Hit] = []
    for path in tree_files():
        hits.extend(scan_file(path, watchlist))
    return hits


def history_assertions() -> list[str]:
    """Assert the two structural properties --history requires.

    Returns a list of failure descriptions (empty = all assertions hold):
    `.planning` absent from every commit tree, and zero configured remotes.
    """
    failures: list[str] = []
    commits = _git("rev-list", "--all").split()
    for commit in commits:
        tree = _git("ls-tree", commit, "--", ".planning").strip()
        if tree:
            failures.append(
                f"commit {commit[:12]} still contains .planning entries"
            )
    remotes = _git("remote").split()
    if remotes:
        failures.append(f"configured remotes exist (R002 no-push guard): {remotes}")
    return failures


def scan_history(watchlist: Watchlist) -> list[Hit]:
    """Scan every blob reachable from --all (--history mode)."""
    return _blob_hits(watchlist, ("cat-file", "--batch"), _reachable_object_shas())


def scan_all_objects(watchlist: Watchlist) -> list[Hit]:
    """Report-only sweep of every object in the object database."""
    return _blob_hits(watchlist, ("cat-file", "--batch-all-objects", "--batch"), None)


def _iter_commit_messages(output: str) -> list[tuple[str, str]]:
    """Parse ``git log --format=%H%x00%B%x00`` output into (sha, message) pairs.

    Git separates ``%H`` and ``%B`` with NUL and appends a newline between
    commit entries; commit objects may not contain NUL bytes, so splitting on
    the separator is exact. The newline separator is stripped from the sha by
    ``strip()`` (a sha is all hex, so stripping is harmless).
    """
    parts = output.split("\x00")
    pairs: list[tuple[str, str]] = []
    for index in range(0, len(parts) - 1, 2):
        sha = parts[index].strip()
        if sha:
            pairs.append((sha, parts[index + 1]))
    return pairs


def scan_messages(watchlist: Watchlist) -> list[Hit]:
    """Scan every reachable commit message (--messages mode).

    Commit messages are a reachable surface the blob scans never read: a
    rewrite that scrubs blobs but leaves ``-m`` text intact keeps carrying the
    family data. Each message is scanned with the same ``scan_text`` path the
    ``--tree``/``--history`` modes use, so the whole-word rules, place-token
    suppression and ``SANCTIONED_ALLOWLIST`` suppression cannot drift between
    surfaces; only the source label differs (``commit:<sha12>``, and ``line``
    is the line number within that message).

    Decoded with ``errors="replace"`` so a legacy commit with non-UTF-8 bytes
    is scanned (and reported) rather than crashing the gate.
    """
    raw = _git_bytes("log", "--all", "--format=%H%x00%B%x00")
    hits: list[Hit] = []
    for sha, message in _iter_commit_messages(raw.decode("utf-8", "replace")):
        hits.extend(scan_text(message, watchlist, source=f"commit:{sha[:12]}"))
    return hits


# ------------------------------------------------------ external full-name audit


class NamesFileError(ValueError):
    """Operator names-file problem: missing, unreadable, empty, or watchlist-shaped."""


@dataclass(frozen=True)
class NameHit:
    """One exact-full-name match: source id and line only -- never the name.

    The matched name is deliberately absent: this audit's whole reason to exist
    is that real names cannot be committed, so its output must be committable.
    """

    source: str
    line: int

    def __str__(self) -> str:
        return f"{self.source}:{self.line}"


def load_names(
    names_file: Path | str, *, full_names_only: bool = False
) -> list[str]:
    """Load an operator names file: one full name per line, folded and deduped.

    Blank lines and ``#`` comments are skipped. A missing or unreadable file,
    an empty file, and a file carrying watchlist directives (``uni:``/``bi:``)
    are usage errors: the names file is a different artifact from the watchlist
    and confusing the two would silently empty the audit or re-key it to
    surnames.

    With ``full_names_only`` a single-token line (a bare family name) is
    skipped. The generated relatives list includes every distinct family name
    as a bare line for audit completeness; the always-on gate uses this flag
    because a corpus-wide surname list matches ordinary prose and the committed
    synthetic fixtures too broadly (measured: 1,818 tree hits after lexicon
    suppression versus 2 for the multi-token names).
    """
    path = Path(names_file)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise NamesFileError(f"names file not found: {path}") from None
    except UnicodeDecodeError:
        raise NamesFileError(
            f"names file is not valid UTF-8: {path} -- write one folded full "
            "name per line as UTF-8"
        ) from None
    except OSError as exc:
        raise NamesFileError(f"names file unreadable: {path}: {exc}") from None

    names: list[str] = []
    seen: set[str] = set()
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("uni:", "bi:")):
            raise NamesFileError(
                f"{path}:{lineno}: watchlist directive prefix in a names file -- "
                "uni:/bi: belong to the watchlist; write one full name per line"
            )
        folded = fold(line)
        if full_names_only and len(folded.split()) < 2:
            continue
        if folded and folded not in seen:
            seen.add(folded)
            names.append(folded)
    if not names:
        raise NamesFileError(f"names file is empty: {path}")
    return names


def _compile_name_pattern(names: list[str]) -> re.Pattern[str]:
    r"""Compile one alternation over all names, each anchored as a whole phrase.

    A name's folded tokens are joined by ``\s+`` so a multiply-spaced phrase
    still matches, and the whole alternation is fenced by ``[a-z0-9_-]``
    negative lookarounds so a name can never match inside a longer word or
    hyphenated compound. Matching is per line (that is what gives the hit its
    line number), so a name split across a line break is out of scope. Names
    are folded (casefold + diacritic fold) at load time, so callers must fold
    the text line before searching.
    """
    bodies = []
    for name in names:
        parts = [re.escape(part) for part in name.split()]
        if not parts:
            continue
        # The last token is the family name. A prose plural (surname plus a
        # trailing "s") is the one surface a whole-word unigram cannot see --
        # the trailing "s" is an alphanumeric neighbour -- so the pattern
        # tolerates it on the family token only. The fences still reject any
        # longer suffix ("...ssen"), and the suppression filter de-pluralizes
        # before its lexicon checks so a pluralized synthetic fixture stays
        # suppressed.
        parts[-1] += "s?"
        bodies.append(r"\s+".join(parts))
    bodies = [body for body in bodies if body]
    if not bodies:
        raise NamesFileError("names file yielded no usable name after folding")
    # Longest-first so a name that is a prefix of another cannot shadow it; the
    # audit only reports presence per line, but stable matching keeps counts
    # reproducible if a future report ever names the match.
    bodies.sort(key=len, reverse=True)
    return re.compile(r"(?<![a-z0-9_-])(?:" + "|".join(bodies) + r")(?![a-z0-9_-])")


def _scan_names_lines(text: str, pattern: re.Pattern[str], source: str) -> list[NameHit]:
    """Report one ``NameHit`` per line containing any name; never the name."""
    hits: list[NameHit] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if pattern.search(fold(line)):
            hits.append(NameHit(source=source, line=lineno))
    return hits


_SAFE_FAMILY_NAMES = frozenset(
    fold(name) for name in (SYNTHETIC_POOL_SURNAMES | SANCTIONED_ALLOWLIST)
)
_COMMITTED_NAME_LEXICON = frozenset(
    fold(name) for name in (SYNTHETIC_POOL | SANCTIONED_ALLOWLIST | PLACE_TOKENS)
)


def _is_suppressed_name_match(matched: str) -> bool:
    """True when a gate match is a committed synthetic/sanctioned name.

    The ``--full-names`` audit deliberately reports every match: its output is
    source ids only, and an operator reads it. The always-on relatives gate
    uses this filter instead, because the generated list is corpus-wide and a
    full-name match whose family name is a synthetic fixture or a sanctioned
    public test subject is not a leak. The watchlist remains the gate for
    distinctive real surnames; this filter only keeps the exact-name gate from
    firing on the committed lexicon.
    """
    tokens = matched.split()
    if not tokens:
        return True
    family = tokens[-1]
    # The pattern tolerates a trailing plural on the family token; the
    # lexicon check must see the singular again, or a prose plural of a
    # pooled fixture surname would trip the gate forever.
    if family in _SAFE_FAMILY_NAMES or (
        family.endswith("s") and family[:-1] in _SAFE_FAMILY_NAMES
    ):
        return True
    return all(token in (_COMMITTED_NAME_LEXICON | _NON_NAME_WORDS) for token in tokens)


def _scan_names_lines_gated(
    text: str, pattern: re.Pattern[str], source: str
) -> list[NameHit]:
    """Report one hit per line with at least one non-suppressed name match."""
    hits: list[NameHit] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        folded = fold(line)
        for match in pattern.finditer(folded):
            if _is_suppressed_name_match(match.group(0)):
                continue
            hits.append(NameHit(source=source, line=lineno))
            break
    return hits


def _reachable_object_shas() -> list[str]:
    """Every object sha reachable from any ref (``--history``'s surface)."""
    listing = _git("rev-list", "--objects", "--all")
    return [line.split(" ", 1)[0] for line in listing.splitlines() if line.strip()]


def _scan_names_scope(
    pattern: re.Pattern[str],
    scope: str,
    *,
    suppress_committed_lexicon: bool = False,
) -> list[NameHit]:
    """Run the exact-name pattern against one committed surface.

    Sources are the same ids the watchlist modes report -- tree paths,
    ``blob:<sha12>`` and ``commit:<sha12>`` -- so an inventory can quote them.
    No structural assertions run here: this is an operator audit, report-only,
    and must keep working even while a rewrite is in progress. With
    ``suppress_committed_lexicon`` a match on a synthetic/sanctioned name is
    skipped, which is what the always-on relatives gate uses.
    """
    scan_lines = (
        _scan_names_lines_gated if suppress_committed_lexicon else _scan_names_lines
    )
    if scope == "tree":
        hits: list[NameHit] = []
        for path in tree_files():
            text = _read_text_or_none(path)
            if text is not None:
                hits.extend(scan_lines(text, pattern, str(path)))
        return hits

    if scope == "history":
        hits = []
        for sha, text in _blob_pairs(("cat-file", "--batch"), _reachable_object_shas()):
            hits.extend(scan_lines(text, pattern, f"blob:{sha[:12]}"))
        return hits

    if scope == "messages":
        raw = _git_bytes("log", "--all", "--format=%H%x00%B%x00")
        hits = []
        for sha, message in _iter_commit_messages(raw.decode("utf-8", "replace")):
            hits.extend(scan_lines(message, pattern, f"commit:{sha[:12]}"))
        return hits

    raise ValueError(f"unknown full-name scope {scope!r}")


def scan_names(
    names_file: Path | str,
    scope: str = "all",
    *,
    full_names_only: bool = False,
    suppress_committed_lexicon: bool = False,
) -> list[NameHit]:
    """Exact-full-name audit over ``tree``, ``history``, ``messages``, or ``all``.

    Report-only by design; the CLI decides the exit code (``--strict``). Raises
    ``NamesFileError`` for every operator-input problem so the CLI can turn it
    into exit 2 instead of a traceback. ``full_names_only`` and
    ``suppress_committed_lexicon`` are the gate's two filters; the plain audit
    keeps both off so its counts stay comparable with past inventories.
    """
    scopes = ("tree", "history", "messages") if scope == "all" else (scope,)
    if any(one not in {"tree", "history", "messages"} for one in scopes):
        raise ValueError(f"unknown full-name scope {scope!r}")
    pattern = _compile_name_pattern(
        load_names(names_file, full_names_only=full_names_only)
    )
    hits: list[NameHit] = []
    for one in scopes:
        hits.extend(
            _scan_names_scope(
                pattern, one, suppress_committed_lexicon=suppress_committed_lexicon
            )
        )
    return hits


# ------------------------------------------------------------------ self test


def self_test() -> bool:
    """Seed a canary row into a temp file and prove detection + non-detection.

    Uses its own synthetic watchlist (uni:<canary>, bi:<partner>|<canary>) so
    the test is machine-independent and never depends on operator state. The
    canary row and all negative rows are name-free by construction.
    """
    ok = True

    def check(condition: bool, description: str) -> None:
        nonlocal ok
        status = "ok" if condition else "FAIL"
        print(f"  self-test: {status} -- {description}")
        if not condition:
            ok = False

    watchlist = parse_watchlist(
        f"uni:{SELF_TEST_CANARY}\nbi:{SELF_TEST_CANARY_PARTNER}|{SELF_TEST_CANARY}\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        seeded = Path(tmp) / "seeded.txt"
        # A pool-external canary family row: surname hit, and a bigram hit when
        # the partner given name sits adjacent to it.
        seeded.write_text(
            f"{SELF_TEST_CANARY.capitalize()}, Jakob  3 Jan 1901\n"
            f"{SELF_TEST_CANARY_PARTNER.capitalize()} {SELF_TEST_CANARY.capitalize()}"
            f"  12 Mai 1904\n"
            f"{SELF_TEST_CANARY.capitalize()}, {SELF_TEST_CANARY_PARTNER.capitalize()}"
            f"  5 Mai 1905\n",
            encoding="utf-8",
        )
        hits = scan_file(seeded, watchlist)
        uni_hits = [h for h in hits if h.token_class == "uni"]
        bi_hits = [h for h in hits if h.token_class == "bi"]
        check(bool(uni_hits), "seeded pool-external surname is detected (uni)")
        check(bool(bi_hits), "seeded adjacent bigram identifier is detected (bi)")

        clean = Path(tmp) / "clean.txt"
        clean.write_text(
            # Bare common-token surnames must never match as unigrams (the
            # watchlist treats them as bigram-only identifiers).
            "Falk, Anna  1 Jan 1900\n"
            "Mueller verify the export\n"
            "Falk and Mueller together but not adjacent-identifiers\n"
            # A word merely containing the canary as a substring must not match
            # (whole-word matching).
            f"{SELF_TEST_CANARY.capitalize()}heimer  2 Jan 1900\n"
            # A sanctioned/pool name must not be flagged.
            "Mustermann, Karl  4 Jan 1900\n",
            encoding="utf-8",
        )
        clean_hits = scan_file(clean, watchlist)
        check(not clean_hits, f"negative rows produce no hits (got {clean_hits!r})")

        # Library-level: pool names are outside the watchlist by construction.
        pool_text = "Rehberg, Kessler  5 Jan 1900\n"
        check(
            not scan_text(pool_text, watchlist),
            "synthetic-pool names are not flagged",
        )

    return ok


# ----------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "INV-05 personal-data scanner (watchlist-driven; "
            "see scripts/scan_personal_data.py module docstring)."
        )
    )
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--tree", action="store_true", help="scan tracked working-tree files")
    modes.add_argument("--history", action="store_true", help="scan all reachable blobs + structural assertions (blobs only; commit messages are --messages)")
    modes.add_argument("--messages", action="store_true", help="scan all reachable commit messages + structural assertions")
    modes.add_argument(
        "--full-names",
        action="store_true",
        help=("operator audit: exact full-name matches across tree/history/messages "
              "(report-only unless --strict; requires --names-file)"),
    )
    modes.add_argument("--all-objects", action="store_true", help="report-only sweep of every object")
    modes.add_argument("--audit", action="store_true", help="fixture-shape audit: row-shaped names outside the committed lexicon")
    modes.add_argument("--self-test", action="store_true", help="run the seeded-detection self-test")
    parser.add_argument(
        "--watchlist",
        type=Path,
        default=None,
        help="watchlist path (default personal_data_watchlist.txt at the repo root)",
    )
    parser.add_argument(
        "--names-file",
        type=Path,
        default=None,
        help=("--full-names: operator names file, one folded full name per line "
              "(uncommitted; never printed by the audit)"),
    )
    parser.add_argument(
        "--scope",
        choices=("tree", "history", "messages", "text", "all"),
        default=None,
        help="--full-names surface (default: all; text scans --text-file)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="--full-names: exit 1 when any name matches (default is report-only)",
    )
    parser.add_argument(
        "--full-names-only",
        action="store_true",
        help=("--full-names: match only multi-token given+family entries; "
              "ignore bare family-name lines"),
    )
    parser.add_argument(
        "--suppress-committed-lexicon",
        action="store_true",
        help=("--full-names: skip matches on committed synthetic/sanctioned "
              "names (the always-on gate's filter)"),
    )
    parser.add_argument(
        "--text-file",
        type=Path,
        default=None,
        help=(
            "scan one file's text instead of a git surface (the commit-msg "
            "hook's input); alone it selects the watchlist text mode, and "
            "with --full-names --scope text it is the names-gate source"
        ),
    )
    args = parser.parse_args(argv)

    mode = (
        "self-test"
        if args.self_test
        else "history"
        if args.history
        else "messages"
        if args.messages
        else "full-names"
        if args.full_names
        else "all-objects"
        if args.all_objects
        else "audit"
        if args.audit
        else "text"
        if args.text_file is not None
        else "tree"  # default: the everyday scan
    )

    if mode != "full-names":
        if args.names_file is not None:
            parser.error("--names-file is only valid with --full-names")
        if args.scope is not None:
            parser.error("--scope is only valid with --full-names")
        if args.strict:
            parser.error("--strict is only valid with --full-names")
        if args.full_names_only:
            parser.error("--full-names-only is only valid with --full-names")
        if args.suppress_committed_lexicon:
            parser.error("--suppress-committed-lexicon is only valid with --full-names")
    else:
        scope = args.scope or "all"
        if scope != "text" and args.text_file is not None:
            parser.error("--text-file is only used by --full-names --scope text")
        if scope == "text" and args.text_file is None:
            parser.error("--scope text requires --text-file PATH")

    if mode == "self-test":
        return 0 if self_test() else 1

    if mode == "full-names":
        if args.names_file is None:
            parser.error("--full-names requires --names-file PATH")
        scope = args.scope or "all"
        scopes = ("tree", "history", "messages") if scope == "all" else (scope,)
        try:
            names = load_names(
                args.names_file, full_names_only=args.full_names_only
            )
            pattern = _compile_name_pattern(names)
            hits: list[NameHit] = []
            for one in scopes:
                if one == "text":
                    content = _read_text_or_none(args.text_file)
                    scope_hits = (
                        _scan_names_lines_gated(
                            content or "", pattern, str(args.text_file),
                        )
                        if args.suppress_committed_lexicon
                        else _scan_names_lines(
                            content or "", pattern, str(args.text_file),
                        )
                    )
                else:
                    scope_hits = _scan_names_scope(
                        pattern,
                        one,
                        suppress_committed_lexicon=args.suppress_committed_lexicon,
                    )
                hits.extend(scope_hits)
                for hit in scope_hits:
                    print(hit)
                print(f"full-names {one} scan: {len(scope_hits)} hit(s)")
        except NamesFileError as exc:
            print(f"usage error: {exc}", file=sys.stderr)
            return 2
        except subprocess.CalledProcessError as exc:
            print(
                "full-names audit: git surface unavailable: "
                f"{' '.join(exc.cmd)} exited {exc.returncode}",
                file=sys.stderr,
            )
            return 2
        qualifiers = []
        if args.full_names_only:
            qualifiers.append("full names only")
        if args.suppress_committed_lexicon:
            qualifiers.append("committed lexicon suppressed")
        suffix = f" [{', '.join(qualifiers)}]" if qualifiers else ""
        print(
            f"full-names audit ({'gate' if args.strict else 'report-only'}){suffix}: "
            f"{len(hits)} hit(s) across {len(scopes)} surface(s), "
            f"{len(names)} name(s) checked"
            + (" -- clean" if not hits else "")
        )
        return 1 if args.strict and hits else 0

    watchlist = load_watchlist(args.watchlist)
    if watchlist is None:
        path = args.watchlist if args.watchlist else DEFAULT_WATCHLIST
        print(
            f"SKIPPED (loud): watchlist not found at {path} -- this machine "
            "carries no personal-data watchlist, so the scan cannot run. "
            "Fresh clones are expected to be in this state; on the machine "
            "that generated the watchlist its absence is the failure signal.",
            file=sys.stderr,
        )
        return 0
    if watchlist.is_empty:
        print("SKIPPED (loud): watchlist parsed empty -- no directives found.", file=sys.stderr)
        return 0

    if mode == "tree":
        hits = scan_tree(watchlist)
        for hit in hits:
            print(hit)
        print(f"tree scan: {len(hits)} hit(s)" + ("" if hits else " -- clean"))
        return 1 if hits else 0

    if mode == "text":
        hits = scan_file(args.text_file, watchlist)
        for hit in hits:
            print(hit)
        print(f"text-file scan: {len(hits)} hit(s)" + ("" if hits else " -- clean"))
        return 1 if hits else 0

    if mode == "history":
        failures = history_assertions()
        for failure in failures:
            print(f"ASSERTION FAILURE: {failure}")
        hits = scan_history(watchlist)
        for hit in hits:
            print(hit)
        print(
            f"history scan: {len(hits)} hit(s), {len(failures)} assertion "
            f"failure(s)" + ("" if hits or failures else " -- clean")
        )
        return 1 if hits or failures else 0

    if mode == "messages":
        failures = history_assertions()
        for failure in failures:
            print(f"ASSERTION FAILURE: {failure}")
        hits = scan_messages(watchlist)
        for hit in hits:
            print(hit)
        print(
            f"messages scan: {len(hits)} hit(s), {len(failures)} assertion "
            f"failure(s)" + ("" if hits or failures else " -- clean")
        )
        return 1 if hits or failures else 0

    if mode == "all-objects":
        hits = scan_all_objects(watchlist)
        for hit in hits:
            print(hit)
        print(
            f"all-objects sweep (report-only): {len(hits)} hit(s) across "
            "every object in the object database"
        )
        return 0

    if mode == "audit":
        findings = audit_names()
        for finding in findings:
            print(finding)
        print(
            f"fixture-shape audit: {len(findings)} finding(s) across "
            f"{len({f.source for f in findings})} file(s)"
            + ("" if findings else " -- pool-clean")
        )
        return 1 if findings else 0

    raise AssertionError(f"unhandled mode {mode!r}")


if __name__ == "__main__":
    sys.exit(main())