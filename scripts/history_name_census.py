"""INV-05 history name census: every name in git history, cross-checked
against the operator corpus, producing the removal list.

Scope (2026-11-26): research only. This tool is read-only over the
repository — it never mutates history, refs, or the watchlist. It writes two
UNTRACKED reports (default under ``.gsd/``; the operator watchlist lives at
the repository root) carrying real names: a human census (markdown sections
A-E) plus a machine sidecar (JSONL) for the eventual rewrite tooling.

Name-free by construction: this source commits no real identifier.
* ``--corpus`` is a REQUIRED CLI argument with no default and the docstrings
  use placeholder names — the operator corpus filename is itself a real
  identifier (the underscore-joined form), so it must never be committed.
* ``--watchlist`` is likewise required; a missing watchlist is a loud
  SystemExit, never a silent skip (a census without the watchlist cannot
  classify already-gated directives).

Matching model (mirrors scripts/scan_personal_data.py so the census's
watchlist-token hits reconcile exactly with the ``--history`` gate):

* watchlist passes are delegated to the scanner's own ``scan_text`` — parity
  with the gate by construction;
* corpus distinctive surnames match as whole words AND as underscore-joined
  subtokens (closing ``docs/open_tasks.md``'s documented underscore-join
  blind spot; hyphens already split at the word regex);
* common-pool surnames only match as adjacent full-name identifiers
  ("Given Surname" / "Surname, Given" / underscore-joined), never as bare
  unigrams (D-17 triage call 3);
* row-shaped names use the scanner's own row regexes (the fixture audit's
  canonical models), so row extraction cannot drift from the enforcement
  tool.

Import discipline: the scanner module is loaded by path (the same pattern
the tests use). Four private scanner attributes are reused deliberately —
``_iter_blobs_from_batch`` (the batch parser the gate itself runs) and the
audited row models ``_SHEET_LABEL_RE`` / ``_REGISTER_NAME_PAIR_RE`` /
``_ROW_WORD_RE`` (plus ``_CHILDREN_LABEL``). Two independent copies of
INV-05's matching surface would drift silently; reuse is the point.
``tests/test_history_name_census.py`` imports the scanner module too, so any
rename fails both suites loudly.

Passes (each recorded in the sidecar):

1. corpus inventory from the review index (+ people.csv enrichment, +
   marriage-name parsing, + document basename list);
2. reachable sweep: ``git rev-list --objects --all`` → chunked
   ``cat-file --batch``; per blob: path classification (corpus payload vs
   other), structured person extraction for corpus-shaped blobs (review
   JSON / people CSV / GED), watchlist pass, corpus-name matching,
   row-shaped name inventory, document-text rollup;
3. commit-message scan for every reachable commit;
4. per-ref membership for every ref in ``git show-ref`` (branches, GSD
   checkpoint refs, stashes, remote-tracking refs);
5. fingerprint (sorted refs hash) taken before and after the sweep —
   a mismatch is reported loudly: GSD auto-snapshots may commit mid-sweep;
6. unreachable-object residue scan (report-only) — blobs still in the
   object database after earlier cleanups but no longer reachable;
7. optional bare-origin comparison (--origin): which dirty blobs the
   configured origin also carries. Any push decision is R002 consent
   territory, never automatic.

Removal list semantics (section C): a corpus person is "in history" when an
exact structured extraction, a corpus-name match, a row-name match, or a
watchlist directive attributed to them occurs in any reachable blob. The
list is FULL — already-gated people are included with their gating noted,
because the eventual rewrite removes them identically; "net-new" is a
filter the report applies, not a different sweep. Row-pair matches carry
provenance (blob + path) in the sidecar so fixture-synthetic look-alikes
are triaged by hand, not silently trusted.

Introductions are mapped by a per-commit ``diff-tree`` walk (non-merge
diffs); dirty blobs without one fall back to ``git log --find-object``.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path


def _import_scanner():
    """Load scripts/scan_personal_data.py by path (cwd-independent)."""
    path = Path(__file__).resolve().parent / "scan_personal_data.py"
    spec = importlib.util.spec_from_file_location("census_scan_personal_data", path)
    assert spec is not None and spec.loader is not None, path
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


spd = _import_scanner()

fold = spd.fold
parse_watchlist = spd.parse_watchlist
load_watchlist = spd.load_watchlist

TIER_GATED_UNI = "gated-uni"
TIER_GATED_PAIR = "gated-pair"
TIER_COMMON = "common"
TIER_DISTINCTIVE = "distinctive"

# The D-17 triage call 3 common-token surnames that the committed
# SYNTHETIC_POOL does not already carry (fischer, voigt, reich, braun,
# sauer, herzog, falk and friends live there). These are ordinary words, not
# personal identifiers: bare unigram matching must never fire for them, so
# the census treats them exactly like pooled surnames.
COMMON_WORD_SURNAMES = frozenset({"zimmer", "wahl", "roth"})

_CHUNK_DEFAULT = 400
_SHA12 = 12

_WORD_RE = re.compile(r"[a-z0-9_]+")
_GED_NAME_RE = re.compile(r"1 NAME ([^\n/]*)/([^\n/]*)/")

# The one tracked file that carries real names on purpose: the public-figure
# test-subject policy document (docs/test_subjects.md, per project policy).
# Corpus people whose only history presence is this file's prose are not
# contamination targets; their hits are labeled sanctioned, never attributed
# to the removal list. Path only — no name is baked into this source.
SANCTIONED_PROSE_PATHS = ("docs/test_subjects.md",)

# Mirrors the scanner's documented --tree exclusions: vendored third-party
# content with known name-like false positives. Third-party text can
# coincide with a corpus surname without carrying any operator data, so the
# census attributes nothing inside these prefixes (same triage as D-17).
VENDORED_PREFIXES = (".agents/", ".claude/", ".devcontainer/")


def is_vendored_path(path: str) -> bool:
    """True inside the documented vendored-content prefixes (D-17 --tree)."""
    folded = fold(path)
    return any(folded.startswith(fold(prefix)) for prefix in VENDORED_PREFIXES)


def is_sanctioned_prose_path(path: str) -> bool:
    """True when a path is the tracked sanctioned-prose document itself."""
    folded = fold(path)
    return folded in {fold(entry) for entry in SANCTIONED_PROSE_PATHS}


# ---------------------------------------------------------------- data model


@dataclass
class PersonEntry:
    """One corpus person: folded name sets plus report fields."""

    id: str
    primary_given: str
    primary_surname: str
    givens: set = field(default_factory=set)
    surnames: set = field(default_factory=set)
    given_display: dict = field(default_factory=dict)
    surname_display: dict = field(default_factory=dict)
    # Vital values live in a dict, not in attributes named like models.py's
    # STATEMENT_FIELDS: the fact-statement guard fails any production module
    # that writes such attribute names, and this type is report data, never
    # a Person — a ``vitals["birth_year"]`` subscript cannot bypass any
    # funnel because no funnel exists on this type.
    vitals: dict = field(default_factory=dict)


@dataclass
class CorpusInventory:
    """The operator corpus for comparison: people, subject, document names."""

    stem: str  # display stem (e.g. "<CorpusBase>"; no real name is documented here)
    base: str  # folded stem used for payload-path matching
    people: dict
    subject: tuple
    doc_names: list


@dataclass
class SurnameInfo:
    """Per-surname tier, corpus frequency, and directive proposal."""

    display: str
    tier: str
    corpus_count: int
    directive: str = ""


@dataclass
class Match:
    """One name match inside one text: class, display, person ids, line."""

    token_class: str  # watch-uni | watch-bi | uni | bi
    display: str
    person_ids: frozenset
    source: str
    line: int = 0


@dataclass
class CensusResult:
    """Paths of the two written reports plus headline counters."""

    report_path: str
    sidecar_path: str
    counts: dict


# --------------------------------------------------------------- corpus load


def _add_name(person: PersonEntry, display: str, kind: str) -> None:
    """Record one name variant (given or surname) on a person.

    Tokens shorter than three letters and tokens made only of word-chars
    that are not letters (e.g. ``____`` placeholder artifacts from register
    parsing) are dropped: a standalone initial or an underscore run is not a
    person identifier, and uni-matching either floods the census with junk.
    """
    folded = fold(display)
    if len(folded) < 3 or not any(ch.isalpha() for ch in folded):
        return
    if kind == "given":
        person.givens.add(folded)
        person.given_display.setdefault(folded, display)
    else:
        person.surnames.add(folded)
        person.surname_display.setdefault(folded, display)


def _names_from_fullname(fullname: str) -> list[str]:
    """Tokens of a free-form full name (e.g. a marriage name)."""
    return re.findall(r"[A-Za-zÄÖÜäöüß-]+", fullname or "")


def load_corpus(review_path, people_csv=None, docs_dir=None) -> CorpusInventory:
    """Build the corpus inventory from the operator review index.

    ``review_path`` is the review-index JSON. ``people_csv`` (optional)
    enriches each person with other surnames/given names and vital fields;
    ``docs_dir`` (optional) lists stored document basenames. When omitted,
    the sibling default paths of the review index are used, mirroring the
    corpus directory's own layout.
    """
    review_path = Path(review_path)
    if not review_path.is_file():
        raise SystemExit(f"census: corpus review index not found: {review_path}")
    name = review_path.name
    stem = name[: -len("_review.json")] if name.endswith("_review.json") else review_path.stem
    if people_csv is None:
        candidate = review_path.parent / f"{stem}_people.csv"
        people_csv = candidate if candidate.is_file() else None
    if docs_dir is None:
        candidate = review_path.parent / f"{stem}_review_documents"
        docs_dir = candidate if candidate.is_dir() else None

    raw = json.loads(review_path.read_text(encoding="utf-8"))
    people: dict[str, PersonEntry] = {}
    for person in raw.get("people", []):
        entry = PersonEntry(
            id=str(person.get("id", "") or ""),
            primary_given=str(person.get("primary_given", "") or ""),
            primary_surname=str(person.get("primary_surname", "") or ""),
        )
        if not entry.id:
            continue
        _add_name(entry, entry.primary_given, "given")
        _add_name(entry, entry.primary_surname, "surname")
        for given in person.get("given_names") or []:
            _add_name(entry, given, "given")
        for surname in person.get("surnames") or []:
            _add_name(entry, surname, "surname")
        for fact in person.get("facts") or []:
            if not isinstance(fact, dict) or fact.get("value") is None:
                continue
            field_name = str(fact.get("field", ""))
            value = str(fact.get("value"))
            if field_name == "birth_year" and "birth_year" not in entry.vitals:
                entry.vitals["birth_year"] = value
            elif field_name == "death_year" and "death_year" not in entry.vitals:
                entry.vitals["death_year"] = value
        people[entry.id] = entry

    subject_raw = raw.get("subject") or {}
    subject = (
        fold(str(subject_raw.get("given", "") or "")),
        fold(str(subject_raw.get("surname", "") or "")),
    )

    # Marriage names carry variants (e.g. a married surname) beyond the
    # person records themselves.
    for marriage in raw.get("marriages") or []:
        for side in ("a", "b"):
            entry = people.get(str(marriage.get(f"person_{side}") or ""))
            if entry is None:
                continue
            tokens = _names_from_fullname(str(marriage.get(f"person_{side}_name") or ""))
            if len(tokens) < 2:
                continue
            for given_token in tokens[:-1]:
                _add_name(entry, given_token, "given")
            _add_name(entry, tokens[-1], "surname")

    if people_csv is not None:
        _merge_people_csv(people, Path(people_csv))

    doc_names = (
        sorted(item.name for item in Path(docs_dir).glob("*.json")) if docs_dir else []
    )
    return CorpusInventory(
        stem=stem, base=fold(stem), people=people, subject=subject, doc_names=doc_names
    )


def _merge_people_csv(people: dict, csv_path: Path) -> None:
    """Fold people.csv rows into the inventory (other names, vital fields)."""
    with csv_path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            person_id = (row.get("id") or "").strip()
            if not person_id:
                continue
            entry = people.get(person_id)
            if entry is None:
                entry = PersonEntry(
                    id=person_id,
                    primary_given=(row.get("given_name") or "").strip(),
                    primary_surname=(row.get("surname") or "").strip(),
                )
                _add_name(entry, entry.primary_given, "given")
                _add_name(entry, entry.primary_surname, "surname")
                people[person_id] = entry
            for column, kind in (
                ("other_given_names", "given"),
                ("other_surnames", "surname"),
            ):
                for token in re.split(r"[;,]", (row.get(column) or "").strip()):
                    token = token.strip()
                    if token:
                        for part in token.split():
                            _add_name(entry, part, kind)
            for key, column in (
                ("birth_year", "birth_year"),
                ("death_year", "death_year"),
                ("birth_place", "birth_place"),
                ("death_place", "death_place"),
            ):
                value = (row.get(column) or "").strip()
                entry.vitals.setdefault(key, value)


# ------------------------------------------------------------------- tiering


def build_surname_tiers(inv: CorpusInventory, watchlist) -> dict[str, SurnameInfo]:
    """Classify every corpus surname into the four INV-05 tiers.

    gated-uni: a watchlist unigram covers the surname outright.
    gated-pair: no unigram, but an existing watchlist bigram covers at least
    one corpus (given, surname) pair for this surname.
    common: a committed SYNTHETIC_POOL / sanctioned-allowlist surname (D-17
    triage call 3 — such surnames must never be unigram directives).
    distinctive: everything else — the net-new unigram candidates.
    """
    counts: dict[str, int] = {}
    display_counts: dict[str, dict[str, int]] = {}
    corpus_pairs: dict[str, list[frozenset]] = {}
    for entry in inv.people.values():
        for folded_surname in entry.surnames:
            counts[folded_surname] = counts.get(folded_surname, 0) + 1
            display = entry.surname_display.get(folded_surname, folded_surname)
            per_display = display_counts.setdefault(folded_surname, {})
            per_display[display] = per_display.get(display, 0) + 1
        for folded_given in entry.givens:
            for folded_surname in entry.surnames:
                corpus_pairs.setdefault(folded_surname, []).append(
                    frozenset((folded_given, folded_surname))
                )

    tiers: dict[str, SurnameInfo] = {}
    for folded_surname, count in sorted(counts.items()):
        display = max(display_counts[folded_surname], key=display_counts[folded_surname].get)
        if folded_surname in watchlist.unigrams:
            info = SurnameInfo(
                display=display,
                tier=TIER_GATED_UNI,
                corpus_count=count,
                directive=f"{watchlist.unigram_display[folded_surname]} (existing uni directive)",
            )
        else:
            surname_pairs = set(corpus_pairs.get(folded_surname, ()))
            covered_pairs = sorted(
                display
                for pair, display in watchlist.bigram_display.items()
                if pair in surname_pairs
            )
            if covered_pairs:
                info = SurnameInfo(
                    display=display,
                    tier=TIER_GATED_PAIR,
                    corpus_count=count,
                    directive=", ".join(covered_pairs) + " (existing bi directive)",
                )
            elif (
                folded_surname in spd.SYNTHETIC_POOL_SURNAMES
                or folded_surname in spd.SANCTIONED_ALLOWLIST
                or folded_surname in COMMON_WORD_SURNAMES
            ):
                info = SurnameInfo(display=display, tier=TIER_COMMON, corpus_count=count)
            else:
                info = SurnameInfo(
                    display=display,
                    tier=TIER_DISTINCTIVE,
                    corpus_count=count,
                    directive=f"uni:{display} (net-new proposal)",
                )
        tiers[folded_surname] = info
    _demote_corpus_ambiguous(tiers, counts, inv, watchlist)
    return tiers


def _demote_corpus_ambiguous(
    tiers: dict[str, SurnameInfo],
    counts: dict[str, int],
    inv: CorpusInventory,
    watchlist,
) -> None:
    """Force pair-only matching for surnames a bare unigram would over-match.

    D-17 triage call 3 already pools the committed synthetic surnames; two
    further mechanical demotions keep the net-new table honest:

    1. a token that is a watchlist bigram partner (the operator has already
       triaged it as a common-token surname — bare unigrams would false-
       positive on ordinary prose, e.g. the English auxiliary "Siedkamp");
    2. a token that is given-dominant in the corpus (at least 15 people carry
       it as a given name and the given/surname people ratio is >= 3 — e.g.
       "Wilhelm" at 65 given vs 14 surname people): uni matching would
       attribute every register mention of the given name to the family
       whose surname collides.

    In both cases full-name adjacency matching still attributes people.
    People-based counts (not pair counts) drive rule 2, so extra surname
    variants cannot inflate the given side.
    """
    partner_surnames = {
        fold(part)
        for pair in watchlist.bigram_display
        for part in pair
    }
    given_people: dict[str, int] = {}
    for entry in inv.people.values():
        for folded_given in entry.givens:
            given_people[folded_given] = given_people.get(folded_given, 0) + 1
    for folded_surname, info in tiers.items():
        given_people_count = given_people.get(folded_surname, 0)
        as_surname = counts.get(folded_surname, 0)
        if (
            folded_surname in partner_surnames
            or (given_people_count >= 15 and given_people_count >= 3 * as_surname)
        ) and info.tier in (TIER_DISTINCTIVE, TIER_GATED_PAIR):
            tiers[folded_surname] = SurnameInfo(
                display=info.display,
                tier=TIER_COMMON,
                corpus_count=as_surname,
                directive=info.directive if info.tier == TIER_GATED_PAIR else "",
            )


# ------------------------------------------------------------------- matcher


class CensusMatcher:
    """Watchlist-parity plus corpus-name matching over one text.

    The watchlist pass delegates to the scanner's own ``scan_text``; its hit
    classes are re-labelled ``watch-uni`` / ``watch-bi``. The corpus passes
    add: distinctive surnames as whole words or underscore-joined subtokens,
    and full-name adjacency for every corpus (given, surname) pair.
    """

    def __init__(self, tiers, watchlist, inv: CorpusInventory) -> None:
        self.tiers = tiers
        self.watchlist = watchlist
        self.inv = inv
        self.distinctive = {
            folded
            for folded, info in tiers.items()
            if info.tier == TIER_DISTINCTIVE
        }
        self.surname_ids: dict[str, set[str]] = {}
        self.pair_ids: dict[frozenset, set[str]] = {}
        for person_id, entry in inv.people.items():
            for folded_surname in entry.surnames:
                self.surname_ids.setdefault(folded_surname, set()).add(person_id)
            for folded_given in entry.givens:
                for folded_surname in entry.surnames:
                    pair = frozenset((folded_given, folded_surname))
                    self.pair_ids.setdefault(pair, set()).add(person_id)

    def match_line(self, line: str, source: str, line_no: int = 0) -> list[Match]:
        """Corpus uni/bi matching for one line."""
        folded = fold(line)
        tokens = _WORD_RE.findall(folded)
        hits: list[Match] = []
        if not tokens:
            return hits
        found_uni: dict[str, set[str]] = {}
        for token in tokens:
            candidates = [token] if "_" not in token else [token, *token.split("_")]
            for candidate in candidates:
                if candidate in self.distinctive and candidate not in found_uni:
                    found_uni[candidate] = set(self.surname_ids.get(candidate, set()))
        for folded_name, person_ids in found_uni.items():
            hits.append(
                Match(
                    token_class="uni",
                    display=self.tiers[folded_name].display,
                    person_ids=frozenset(person_ids),
                    source=source,
                    line=line_no,
                )
            )
        found_bi: dict[frozenset, set[str]] = {}
        for index in range(len(tokens) - 1):
            pair = frozenset((tokens[index], tokens[index + 1]))
            if pair in self.pair_ids:
                found_bi.setdefault(pair, set()).update(self.pair_ids[pair])
        for token in tokens:
            if "_" in token:
                parts = token.split("_")
                for index in range(len(parts) - 1):
                    pair = frozenset((parts[index], parts[index + 1]))
                    if pair in self.pair_ids:
                        found_bi.setdefault(pair, set()).update(self.pair_ids[pair])
        for pair, person_ids in found_bi.items():
            hits.append(
                Match(
                    token_class="bi",
                    display="/".join(sorted(pair)),
                    person_ids=frozenset(person_ids),
                    source=source,
                    line=line_no,
                )
            )
        return hits

    def match_text(self, text: str, source: str) -> tuple[list[Match], list[dict]]:
        """Watchlist pass (scanner parity) + per-line corpus matching.

        Returns (hits, gate_rows); gate_rows carries the scanner's own
        display/line pairs so the sidecar can reconcile with ``--history``.
        """
        hits: list[Match] = []
        gate_rows: list[dict] = []
        for hit in spd.scan_text(text, self.watchlist, source=source):
            token_class = "watch-uni" if hit.token_class == "uni" else "watch-bi"
            hits.append(
                Match(
                    token_class=token_class,
                    display=hit.display,
                    person_ids=frozenset(
                        self._watchlist_person_ids(hit.token_class, hit.display)
                    ),
                    source=source,
                    line=hit.line,
                )
            )
            gate_rows.append({"class": token_class, "display": hit.display, "line": hit.line})
        seen: set[tuple[str, str, int]] = set()
        for line_no, line in enumerate(text.splitlines(), start=1):
            for found in self.match_line(line, source, line_no):
                key = (found.token_class, found.display, line_no)
                if key in seen:
                    continue
                seen.add(key)
                hits.append(found)
        return hits, gate_rows

    def match_row_line(self, line: str) -> tuple[set[str], list[str]]:
        """Row-shape pass over one line using the scanner's audited regexes.

        Returns (corpus person ids matched by row pairs, row-shaped name
        singles). The regexes are the module docstring's justified private
        imports: two copies of INV-05's row model would drift.
        """
        person_ids: set[str] = set()
        singles: list[str] = []
        label_match = spd._SHEET_LABEL_RE.search(line)
        if label_match:
            label = label_match.group(1).lower()
            tokens = spd._ROW_WORD_RE.findall(label_match.group(2))
            name_tokens: list[str] = []
            for token in tokens:
                if any(char.isdigit() for char in token):
                    break
                name_tokens.append(token)
                if len(name_tokens) == 2:
                    break
            if label == spd._CHILDREN_LABEL:
                name_tokens = name_tokens[:1]
            singles.extend(fold(token) for token in name_tokens)
            if label != spd._CHILDREN_LABEL and len(name_tokens) == 2:
                pair = frozenset((fold(name_tokens[0]), fold(name_tokens[1])))
                person_ids.update(self.pair_ids.get(pair, set()))
        for surname, given in spd._REGISTER_NAME_PAIR_RE.findall(line):
            singles.append(fold(surname))
            singles.append(fold(given))
            pair = frozenset((fold(given), fold(surname)))
            person_ids.update(self.pair_ids.get(pair, set()))
        return person_ids, singles

    def _watchlist_person_ids(self, token_class: str, display: str) -> set[str]:
        """Map one gate hit (class + unprefixed display) to corpus persons.

        The scanner's Hit display carries no class prefix — the ``uni:`` /
        ``bi:`` prefixes exist only in its printed form — so class and
        display travel together here.
        """
        if token_class == "uni":
            return set(self.surname_ids.get(fold(display), set()))
        if token_class == "bi":
            pair = frozenset(fold(part) for part in display.split("|"))
            return set(self.pair_ids.get(pair, set()))
        return set()


# ------------------------------------------------------ structured payloads


def extract_review_json_people(text: str, inv: CorpusInventory) -> set[str]:
    """Exact corpus person ids found inside a review-index JSON blob."""
    try:
        raw = json.loads(text)
    except ValueError:
        return set()
    people = raw.get("people") if isinstance(raw, dict) else None
    if not isinstance(people, list):
        return set()
    return {
        str(person["id"])
        for person in people
        if isinstance(person, dict) and str(person.get("id", "")) in inv.people
    }


def extract_people_csv(text: str, inv: CorpusInventory) -> set[str]:
    """Exact corpus person ids found inside a people CSV blob."""
    found: set[str] = set()
    try:
        for row in csv.DictReader(io.StringIO(text)):
            person_id = (row.get("id") or "").strip()
            if person_id in inv.people:
                found.add(person_id)
    except csv.Error:
        return found
    return found


def extract_ged_people(text: str, inv: CorpusInventory) -> set[str]:
    """Corpus person ids matching a GED NAME line.

    INV-02 discipline: exact names only, no fuzzy matching — a same-named
    line attributes every same-named corpus person (conservative presence).
    """
    found: set[str] = set()
    for given, surname in _GED_NAME_RE.findall(text):
        folded_given = fold(given.strip())
        folded_surname = fold(surname.strip())
        for person_id, entry in inv.people.items():
            if folded_given in entry.givens and folded_surname in entry.surnames:
                found.add(person_id)
    return found


def path_kind(path: str, inv: CorpusInventory) -> str:
    """Classify one history path against the folded corpus base stem."""
    folded_base = fold(Path(path).name)
    folded_path = fold(path)
    if is_vendored_path(path):
        return "vendored"
    if folded_base == f"{inv.base}_review.json":
        return "review-json"
    if folded_base == f"{inv.base}_people.csv":
        return "people-csv"
    if folded_base.endswith(".ged") and folded_base.startswith(inv.base):
        return "ged"
    if f"{inv.base}_review_documents" in folded_path:
        return "document"
    if folded_base.startswith(f"{inv.base}_") or folded_base.startswith(f"{inv.base}."):
        return "payload-text"
    return "other"


# -------------------------------------------------------------- git plumbing


def _git(repo: str, *args: str, input_bytes: bytes | None = None) -> bytes:
    result = subprocess.run(
        ["git", "-C", repo, *args], input=input_bytes, capture_output=True, check=True
    )
    return result.stdout


def fingerprint(repo: str) -> str:
    """SHA-256 over the sorted (ref, sha) pairs of ``git show-ref``."""
    listing = _git(repo, "show-ref").decode("utf-8", "replace")
    return hashlib.sha256(
        "\n".join(sorted(listing.splitlines())).encode("utf-8")
    ).hexdigest()


def all_refs(repo: str) -> list[dict]:
    """Every ref from show-ref (branches, GSD checkpoints, stashes, tracking)."""
    listing = _git(repo, "show-ref").decode("utf-8", "replace")
    refs = []
    for line in listing.splitlines():
        sha, _, ref = line.partition(" ")
        if sha and ref:
            refs.append({"ref": ref, "sha": sha})
    return refs


def ref_membership(repo: str, refs: list[dict]) -> dict[str, set[str]]:
    """Object shas reachable from each ref (rev-list --objects)."""
    membership: dict[str, set[str]] = {}
    for ref in refs:
        listing = _git(repo, "rev-list", "--objects", ref["sha"]).decode(
            "utf-8", "replace"
        )
        membership[ref["ref"]] = {
            line.split(" ", 1)[0] for line in listing.splitlines() if line.strip()
        }
    return membership


def reachable_objects(repo: str) -> dict[str, list[str]]:
    """Object shas from rev-list --objects --all, each with its paths."""
    listing = _git(repo, "rev-list", "--objects", "--all").decode("utf-8", "replace")
    objects: dict[str, list[str]] = {}
    for line in listing.splitlines():
        if not line.strip():
            continue
        sha, _, path = line.partition(" ")
        objects.setdefault(sha, [])
        if path:
            objects[sha].append(path)
    return objects


def read_blob_batch(repo: str, shas: list[str]) -> list[tuple[str, str]]:
    """Decode one chunk of blobs via cat-file --batch (scanner's parser)."""
    payload = ("\n".join(shas) + "\n").encode("utf-8")
    return spd._iter_blobs_from_batch(
        _git(repo, "cat-file", "--batch", input_bytes=payload)
    )


def batch_check(repo: str, shas: list[str]) -> dict[str, bool]:
    """Which of the shas exist in the given repository (--batch-check)."""
    if not shas:
        return {}
    payload = ("\n".join(shas) + "\n").encode("utf-8")
    result = subprocess.run(
        ["git", "-C", repo, "cat-file", "--batch-check"],
        input=payload,
        capture_output=True,
        check=True,
    )
    present = {}
    for line in result.stdout.decode("utf-8", "replace").splitlines():
        sha, _, rest = line.partition(" ")
        present[sha] = "missing" not in rest
    return present


def commit_messages(repo: str) -> dict[str, str]:
    """Commit sha -> full message body for every reachable commit."""
    output = _git(repo, "log", "--all", "-z", "--format=%H%x00%B").decode(
        "utf-8", "replace"
    )
    messages: dict[str, str] = {}
    parts = output.split("\x00")
    index = 0
    while index < len(parts):
        sha = parts[index].strip()
        if len(sha) == 40 and all(char in "0123456789abcdef" for char in sha):
            if index + 1 < len(parts):
                messages[sha] = parts[index + 1]
            index += 2
        else:
            index += 1
    return messages


def blob_introductions(repo: str) -> dict[str, tuple[str, str, str]]:
    """For each blob sha, the oldest-first first commit that adds it.

    Returns blob -> (commit sha, date, subject) via one ``diff-tree`` per
    commit (non-merge diffs); callers fall back to ``--find-object`` for
    blobs that stay unmapped (merge-introduced content).
    """
    commits = _git(repo, "rev-list", "--all", "--reverse").decode().split()
    introductions: dict[str, tuple[str, str, str]] = {}
    for commit in commits:
        meta = _git(repo, "show", "-s", "--format=%ci%x01%s", commit).decode(
            "utf-8", "replace"
        )
        date, _, subject = meta.partition("\x01")
        diff = _git(
            repo, "diff-tree", "-r", "--root", "--no-commit-id", commit
        ).decode("utf-8", "replace")
        for line in diff.splitlines():
            if not line.startswith(":"):
                continue
            fields = line.partition("\t")[0].split()
            if len(fields) < 4:
                continue
            new_sha = fields[3]
            if new_sha != "0" * len(new_sha) and new_sha not in introductions:
                introductions[new_sha] = (commit, date.strip(), subject.strip())
    return introductions


def list_all_object_blobs(repo: str) -> list[tuple[str, int]]:
    """Every blob object in the database (reachable or not): (sha, size)."""
    output = _git(repo, "cat-file", "--batch-all-objects", "--batch-check").decode(
        "utf-8", "replace"
    )
    blobs = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1] == "blob":
            blobs.append((parts[0], int(parts[2])))
    return blobs


def _chunks(items: list, size: int):
    for index in range(0, len(items), size):
        yield items[index : index + size]


# ------------------------------------------------------------------ sweep


@dataclass
class SweepState:
    """Accumulator for one census run (JSON-serializable at write time)."""

    persons: dict = field(default_factory=dict)
    row_inventory: dict = field(default_factory=dict)
    docs: dict = field(default_factory=dict)
    blobs: dict = field(default_factory=dict)
    commit_hits: list = field(default_factory=list)
    gate_hits_by_directive: dict = field(default_factory=dict)
    net_new_hits: dict = field(default_factory=dict)
    pair_hits: dict = field(default_factory=dict)
    sanctioned_hits: dict = field(default_factory=dict)
    residue: dict = field(default_factory=dict)


def _empty_person_record(entry: PersonEntry, gated_by: list[str]) -> dict:
    return {
        "id": entry.id,
        "primary_given": entry.primary_given,
        "primary_surname": entry.primary_surname,
        "names": sorted(entry.given_display.values()),
        "surnames": sorted(entry.surname_display.values()),
        "birth_year": entry.vitals.get("birth_year", ""),
        "death_year": entry.vitals.get("death_year", ""),
        "birth_place": entry.vitals.get("birth_place", ""),
        "death_place": entry.vitals.get("death_place", ""),
        "payload_blobs": [],
        "payload_blob_count": 0,
        "prose_hits": 0,
        "prose_samples": [],
        "row_hits": 0,
        "row_samples": [],
        "watchlist_hits": 0,
        "watchlist_samples": [],
        "other_hits": 0,
        "in_history": False,
        "already_gated": bool(gated_by),
        "gated_by": gated_by,
    }


def run_census(
    repo: str,
    corpus,
    watchlist,
    out_dir: str,
    docs_dir=None,
    people_csv=None,
    origin=None,
    chunk: int = _CHUNK_DEFAULT,
) -> CensusResult:
    """Run every pass and write the two reports. Read-only over the repo."""
    started = time.monotonic()
    if watchlist is None:
        raise SystemExit(
            "census: --watchlist is required; without the operator watchlist "
            "the census cannot classify already-gated directives"
        )
    if isinstance(watchlist, (str, Path)):
        watchlist = load_watchlist(watchlist)
    if isinstance(corpus, (str, Path)):
        corpus = load_corpus(corpus, people_csv=people_csv, docs_dir=docs_dir)
    inv = corpus
    tiers = build_surname_tiers(inv, watchlist)
    matcher = CensusMatcher(tiers, watchlist, inv)

    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    state = SweepState()
    for person_id, entry in sorted(inv.people.items()):
        state.persons[person_id] = _empty_person_record(
            entry, _person_gating(entry, tiers, watchlist)["gated_by"]
        )

    fingerprint_before = fingerprint(repo)
    refs = all_refs(repo)
    membership = ref_membership(repo, refs)
    objects = reachable_objects(repo)
    ref_sha12 = {
        ref["ref"]: {sha[:_SHA12] for sha in membership.get(ref["ref"], set())}
        for ref in refs
    }

    blobs_read = 0
    for batch in _chunks(list(objects.keys()), max(chunk, 1)):
        for sha, text in read_blob_batch(repo, batch):
            blobs_read += 1
            _process_blob(state, sha, text, objects.get(sha, []), matcher)
            if blobs_read % 500 == 0:
                print(f"[census] blobs read: {blobs_read}", flush=True)
    if docs_dir is not None:
        _process_docs_dir(state, Path(docs_dir), matcher)

    fingerprint_after = fingerprint(repo)
    fingerprint_same = fingerprint_before == fingerprint_after

    for commit_sha, message in commit_messages(repo).items():
        hits, _gate = matcher.match_text(message, source=f"commit:{commit_sha[:_SHA12]}")
        significant = [hit for hit in hits if hit.token_class in ("uni", "bi")]
        if significant:
            state.commit_hits.append(
                {
                    "commit": commit_sha[:_SHA12],
                    "message_first_line": message.splitlines()[0] if message else "",
                    "net_new": len(significant),
                    "displays": sorted({hit.display for hit in significant}),
                }
            )

    introductions = blob_introductions(repo)
    dirty_records = {sha: record for sha, record in state.blobs.items() if record["dirty"]}
    introduced = _introduce_dirty(repo, introductions, dirty_records)

    origin_carried: list[str] | None = None
    if origin:
        check = batch_check(origin, [record["sha_full"] for record in dirty_records.values()])
        origin_carried = [
            sha for sha in dirty_records if check.get(dirty_records[sha]["sha_full"])
        ]

    residue_shas = [
        sha for sha, _size in list_all_object_blobs(repo) if sha not in objects
    ]
    state.residue = _scan_residue(repo, residue_shas, matcher, chunk)

    for record in state.persons.values():
        record["other_hits"] = record["prose_hits"] + record["row_hits"]
        record["directive_proposals"] = sorted(_directive_proposals(tiers, record))

    meta = {
        "type": "meta",
        "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "repo": str(Path(repo).resolve()),
        "corpus_stem": inv.stem,
        "corpus_people": len(inv.people),
        "docs_dir_files": len(inv.doc_names),
        "watchlist_unigrams": len(watchlist.unigrams),
        "watchlist_bigrams": len(watchlist.bigrams),
        "fingerprint_before": fingerprint_before[:16],
        "fingerprint_after": fingerprint_after[:16],
        "fingerprint_same": fingerprint_same,
        "refs": len(refs),
        "objects_enumerated": len(objects),
        "blobs_read": blobs_read,
        "dirty_blobs": len(dirty_records),
        "residue_blobs": len(residue_shas),
        "origin": origin or None,
        "runtime_seconds": round(time.monotonic() - started, 1),
    }

    sidecar_path = out_path / "inv05_history_census.jsonl"
    report_path = out_path / "inv05_history_census.md"
    _write_sidecar(
        sidecar_path,
        meta=meta,
        tiers=tiers,
        refs=refs,
        ref_sha12=ref_sha12,
        state=state,
        introduced=introduced,
        origin_carried=origin_carried,
    )
    counts = _write_report(
        report_path,
        meta=meta,
        tiers=tiers,
        refs=refs,
        ref_sha12=ref_sha12,
        dirty_records=dirty_records,
        state=state,
        inv=inv,
        introduced=introduced,
        origin_carried=origin_carried,
        watchlist=watchlist,
    )
    return CensusResult(
        report_path=str(report_path), sidecar_path=str(sidecar_path), counts=counts
    )


def _person_gating(entry: PersonEntry, tiers: dict, watchlist) -> dict:
    """Is this person already covered by an existing watchlist directive?"""
    gated_by: list[str] = []
    for folded_surname in entry.surnames:
        info = tiers.get(folded_surname)
        if info is not None and info.tier == TIER_GATED_UNI:
            gated_by.append(info.directive.split(" (existing")[0] or info.display)
    seen_pairs = set()
    for pair in (
        frozenset((given, surname))
        for given in entry.givens
        for surname in entry.surnames
    ):
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        display = watchlist.bigram_display.get(pair)
        if display:
            gated_by.append(display)
    return {"gated": bool(gated_by), "gated_by": sorted(set(gated_by))}


def _directive_proposals(tiers: dict, record: dict) -> list[str]:
    """Watchlist extensions this person's history presence motivates."""
    proposals: list[str] = []
    for folded_surname in record["surnames"]:
        info = tiers.get(folded_surname)
        if info is not None and info.tier == TIER_DISTINCTIVE and info.directive:
            proposals.append(info.directive)
    for sample in record["prose_samples"]:
        if sample.get("pair"):
            proposals.append(f"bi:{sample['pair'].replace('/', '|')} (net-new proposal)")
    return sorted(set(proposals))


def _record_prose_hits(
    state: SweepState, sha12: str, paths: list[str], matches: list[Match], matcher: CensusMatcher
) -> None:
    """Attribute uni/bi matches to corpus persons and aggregate counters.

    A bi match whose pair is already covered by a watchlist bigram is
    gate-attributed, not net-new: counting it as prose would double-count
    the same occurrence in the removal list.
    """
    for found in matches:
        if found.token_class not in ("uni", "bi"):
            continue
        if found.token_class == "bi":
            pair = frozenset(fold(part) for part in found.display.split("/"))
            if pair in matcher.watchlist.bigrams:
                continue
        key = "net_new_hits" if found.token_class == "uni" else "pair_hits"
        aggregate = state.__dict__[key].setdefault(
            found.display, {"count": 0, "blobs": set(), "tier": found.token_class}
        )
        aggregate["count"] += 1
        aggregate["blobs"].add(sha12)
        for person_id in found.person_ids:
            record = state.persons.get(person_id)
            if record is None:
                continue
            record["prose_hits"] += 1
            record["in_history"] = True
            if len(record["prose_samples"]) < 10:
                record["prose_samples"].append(
                    {
                        "blob": sha12,
                        "line": found.line,
                        "class": found.token_class,
                        "display": found.display,
                        "path": paths[0] if paths else "",
                        "pair": found.display if found.token_class == "bi" else "",
                    }
                )


def _record_payload_ids(
    state: SweepState, sha12: str, paths: list[str], payload_ids: set[str]
) -> None:
    """Attribute exact structured-payload presence to corpus persons."""
    path = paths[0] if paths else ""
    for person_id in payload_ids:
        record = state.persons.get(person_id)
        if record is None:
            continue
        record["payload_blob_count"] += 1
        record["in_history"] = True
        if len(record["payload_blobs"]) < 20:
            record["payload_blobs"].append({"sha": sha12, "path": path})


def _record_watchlist_hits(state: SweepState, matches: list[Match], sha12: str) -> None:
    """Attribute gate (already-gated) matches to directives and persons."""
    for found in matches:
        if not found.token_class.startswith("watch-"):
            continue
        directive = f"{found.token_class}:{found.display}"
        aggregate = state.gate_hits_by_directive.setdefault(
            directive, {"count": 0, "blobs": set()}
        )
        aggregate["count"] += 1
        aggregate["blobs"].add(sha12)
        for person_id in found.person_ids:
            record = state.persons.get(person_id)
            if record is None:
                continue
            record["watchlist_hits"] += 1
            record["in_history"] = True
            if len(record["watchlist_samples"]) < 6:
                record["watchlist_samples"].append(
                    {"blob": sha12, "line": found.line, "display": directive}
                )


def _record_rows(
    state: SweepState,
    sha12: str,
    path: str,
    line_no: int,
    person_ids: set[str],
    singles: list[str],
) -> None:
    """One row-shape line: person attribution + the all-names inventory."""
    for person_id in person_ids:
        record = state.persons.get(person_id)
        if record is None:
            continue
        record["row_hits"] += 1
        record["in_history"] = True
        if len(record["row_samples"]) < 10:
            record["row_samples"].append({"blob": sha12, "line": line_no, "path": path})
    for single in singles:
        inventory = state.row_inventory.setdefault(
            single, {"display": single, "count": 0, "blobs": set(), "first": set()}
        )
        inventory["count"] += 1
        inventory["blobs"].add(sha12)
        if len(inventory["first"]) < 5:
            inventory["first"].add(f"{sha12}:{line_no}")


def _process_blob(
    state: SweepState,
    sha: str,
    text: str,
    paths: list[str],
    matcher: CensusMatcher,
) -> None:
    """All matching for one decoded blob."""
    sha12 = sha[:_SHA12]
    if paths and all(is_vendored_path(path) for path in paths):
        state.blobs[sha12] = {
            "sha_full": sha,
            "sha": sha12,
            "paths": paths[:12],
            "path_count": len(paths),
            "kinds": ["vendored"],
            "payload_ids": 0,
            "payload_sample": [],
            "watchlist": 0,
            "watchlist_displays": [],
            "uni": 0,
            "bi": 0,
            "dirty": False,
        }
        return
    kinds = sorted({path_kind(path, matcher.inv) for path in paths}) or ["<no-path>"]
    if paths and all(is_sanctioned_prose_path(path) for path in paths):
        matches, _gate_rows = matcher.match_text(text, source=f"sanctioned:{sha12}")
        for found in matches:
            key = f"{found.token_class}:{found.display}"
            aggregate = state.sanctioned_hits.setdefault(key, {"count": 0})
            aggregate["count"] += 1
        state.blobs[sha12] = {
            "sha_full": sha,
            "sha": sha12,
            "paths": paths[:12],
            "path_count": len(paths),
            "kinds": ["sanctioned-prose"],
            "payload_ids": 0,
            "payload_sample": [],
            "watchlist": 0,
            "watchlist_displays": [],
            "uni": 0,
            "bi": 0,
            "dirty": False,
        }
        return
    payload_ids: set[str] = set()
    for path in paths:
        kind = path_kind(path, matcher.inv)
        if kind == "review-json":
            payload_ids.update(extract_review_json_people(text, matcher.inv))
        elif kind == "people-csv":
            payload_ids.update(extract_people_csv(text, matcher.inv))
        elif kind == "ged":
            payload_ids.update(extract_ged_people(text, matcher.inv))

    matches, _gate_rows = matcher.match_text(text, source=f"blob:{sha12}")
    uni_hits = [found for found in matches if found.token_class == "uni"]
    bi_hits = [found for found in matches if found.token_class == "bi"]
    watchlist_hits = [
        found for found in matches if found.token_class.startswith("watch-")
    ]
    dirty = bool(payload_ids or uni_hits or bi_hits or watchlist_hits)

    state.blobs[sha12] = {
        "sha_full": sha,
        "sha": sha12,
        "paths": paths[:12],
        "path_count": len(paths),
        "kinds": kinds,
        "payload_ids": len(payload_ids),
        "payload_sample": sorted(payload_ids)[:30],
        "watchlist": len(watchlist_hits),
        "watchlist_displays": sorted({found.display for found in watchlist_hits}),
        "uni": len(uni_hits),
        "bi": len(bi_hits),
        "dirty": dirty,
    }
    _record_watchlist_hits(state, watchlist_hits, sha12)
    _record_prose_hits(state, sha12, paths, matches, matcher)
    _record_payload_ids(state, sha12, paths, payload_ids)

    for line_no, line in enumerate(text.splitlines(), start=1):
        person_ids, singles = matcher.match_row_line(line)
        if person_ids or singles:
            path = paths[0] if paths else ""
            _record_rows(state, sha12, path, line_no, person_ids, singles)

    for path in paths:
        if path_kind(path, matcher.inv) != "document":
            continue
        doc_record = state.docs.setdefault(
            Path(path).name,
            {"doc": Path(path).name, "names": {}, "corpus_ids": set(), "blobs": set()},
        )
        doc_record["blobs"].add(sha12)
        try:
            payload = json.loads(text)
            doc_text = payload.get("text", "") if isinstance(payload, dict) else ""
        except ValueError:
            doc_text = ""
        doc_matches, _gate = matcher.match_text(doc_text, source=f"doc:{Path(path).name}")
        for person_id in _doc_person_ids(matcher, doc_text):
            doc_record["corpus_ids"].add(person_id)
            record = state.persons.get(person_id)
            if record is not None:
                record["row_hits"] += 1
                record["in_history"] = True
                if len(record["row_samples"]) < 10:
                    record["row_samples"].append({"blob": sha12, "line": 0, "path": path})
        for found in doc_matches:
            if found.token_class in ("uni", "bi"):
                doc_record["corpus_ids"].update(found.person_ids)
        for line in doc_text.splitlines():
            row_ids, singles = matcher.match_row_line(line)
            for single in singles:
                doc_record["names"][single] = doc_record["names"].get(single, 0) + 1


def _doc_person_ids(matcher: CensusMatcher, doc_text: str) -> set[str]:
    """Corpus person ids whose row shapes occur inside a stored document."""
    ids: set[str] = set()
    for line in doc_text.splitlines():
        row_ids, _singles = matcher.match_row_line(line)
        ids.update(row_ids)
    return ids


def _process_docs_dir(state: SweepState, docs_dir: Path, matcher: CensusMatcher) -> None:
    """Disk-side document rollup: presence context, never person attribution.

    Documents on disk are operator state, not git history — the sidecar
    records which stored documents are MISSING from reachable history.
    """
    for json_path in sorted(Path(docs_dir).glob("*.json")):
        record = state.docs.setdefault(
            json_path.name,
            {"doc": json_path.name, "names": {}, "corpus_ids": set(), "blobs": set()},
        )
        record["from_dir"] = True
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
            doc_text = payload.get("text", "") if isinstance(payload, dict) else ""
        except (ValueError, OSError):
            doc_text = ""
        record["corpus_ids"].update(_doc_person_ids(matcher, doc_text))
        for line in doc_text.splitlines():
            _row_ids, singles = matcher.match_row_line(line)
            for single in singles:
                record["names"][single] = record["names"].get(single, 0) + 1


def _introduce_dirty(repo: str, introductions: dict, dirty_records: dict) -> dict:
    """Map dirty blobs to their introducing commits, with a fallback pass."""
    introduced: dict[str, tuple[str, str, str]] = {}
    missing = []
    for sha12, record in dirty_records.items():
        meta = introductions.get(record["sha_full"])
        if meta:
            introduced[sha12] = (meta[0][:_SHA12], meta[1], meta[2])
        else:
            missing.append(record["sha_full"])
    for sha_full in missing:
        found = _introduce_by_find(repo, sha_full)
        if found:
            introduced[sha_full[:_SHA12]] = found
    return introduced


def _introduce_by_find(repo: str, sha_full: str) -> tuple[str, str, str] | None:
    output = _git(
        repo,
        "log",
        "--all",
        "--find-object",
        sha_full,
        "-1",
        "--format=%h%x01%ci%x01%s",
    ).decode("utf-8", "replace")
    if not output.strip():
        return None
    parts = output.strip().split("\x01")
    if len(parts) == 3:
        return (parts[0], parts[1], parts[2])
    return None


def _scan_residue(
    repo: str, residue_shas: list[str], matcher: CensusMatcher, chunk: int
) -> dict:
    """Report-only scan of blobs no longer reachable (object-database residue)."""
    watchlist_hits = 0
    corpus_hits = 0
    samples: list[dict] = []
    for batch in _chunks(residue_shas, max(chunk, 1)):
        for sha, text in read_blob_batch(repo, batch):
            hits, gate_rows = matcher.match_text(text, source=f"residue:{sha[:_SHA12]}")
            if not hits:
                continue
            watch = sum(1 for hit in hits if hit.token_class.startswith("watch-"))
            corpus = sum(1 for hit in hits if hit.token_class in ("uni", "bi"))
            watchlist_hits += watch
            corpus_hits += corpus
            if len(samples) < 40:
                samples.append(
                    {
                        "blob": sha[:_SHA12],
                        "watchlist": watch,
                        "corpus": corpus,
                        "displays": sorted({hit.display for hit in hits})[:8],
                        "gate_lines": sorted(
                            {
                                f"{row['display']}:{row['line']}"
                                for row in gate_rows[:4]
                            }
                        ),
                    }
                )
    return {
        "blobs_total": len(residue_shas),
        "blobs_with_hits": len(samples),
        "watchlist_hits": watchlist_hits,
        "corpus_hits": corpus_hits,
        "samples": samples,
    }


# -------------------------------------------------------------- report writing


def _jsonable(value):
    if isinstance(value, set):
        return sorted(value)
    return value


def _fmt_list(items, cap: int = 8) -> str:
    items = list(items)
    if not items:
        return "—"
    shown = ", ".join(str(item) for item in items[:cap])
    if len(items) > cap:
        shown += f" … (+{len(items) - cap})"
    return shown


def _write_sidecar(
    sidecar_path: Path,
    *,
    meta,
    tiers,
    refs,
    ref_sha12,
    state,
    introduced,
    origin_carried,
) -> None:
    with sidecar_path.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(meta, default=_jsonable) + "\n")
        handle.write(
            json.dumps(
                {
                    "type": "tiers",
                    "surnames": [
                        {
                            "surname": info.display,
                            "tier": info.tier,
                            "corpus_count": info.corpus_count,
                            "directive": info.directive,
                        }
                        for info in tiers.values()
                    ],
                }
            )
            + "\n"
        )
        handle.write(
            json.dumps(
                {
                    "type": "refs",
                    "refs": [
                        {
                            "ref": ref["ref"],
                            "sha": ref["sha"][:_SHA12],
                            "dirty_blobs": sum(
                                1
                                for sha12 in dirty_keys(state)
                                if sha12 in ref_sha12.get(ref["ref"], set())
                            ),
                        }
                        for ref in refs
                    ],
                },
                default=_jsonable,
            )
            + "\n"
        )
        for sha12 in sorted_dirty_keys(state):
            payload = dict(state.blobs[sha12])
            payload["type"] = "blob"
            payload["refs"] = [ref_name for ref_name, shas in ref_sha12.items() if sha12 in shas]
            payload["introduced_by"] = list(introduced.get(sha12, (None, None, None)))
            payload["carried_by_origin"] = origin_carried is not None and sha12 in origin_carried
            handle.write(json.dumps(payload, default=_jsonable) + "\n")
        for person_id in sorted(state.persons):
            payload = dict(state.persons[person_id])
            payload["type"] = "person"
            handle.write(json.dumps(payload, default=_jsonable) + "\n")
        handle.write(
            json.dumps(
                {
                    "type": "rows",
                    "count": len(state.row_inventory),
                    "names": [
                        {
                            "name": row["display"],
                            "count": row["count"],
                            "blobs": sorted(row["blobs"])[:40],
                            "first": sorted(row["first"]),
                        }
                        for row in sorted(
                            state.row_inventory.values(), key=lambda row: -row["count"]
                        )
                    ],
                },
                default=_jsonable,
            )
            + "\n"
        )
        handle.write(
            json.dumps(
                {
                    "type": "docs",
                    "docs": [
                        {
                            "doc": record["doc"],
                            "distinct_names": len(record["names"]),
                            "corpus_ids": sorted(record["corpus_ids"])[:40],
                            "blobs": sorted(record["blobs"]),
                            "from_dir": record.get("from_dir", False),
                        }
                        for record in sorted(
                            state.docs.values(), key=lambda item: item["doc"]
                        )
                    ],
                },
                default=_jsonable,
            )
            + "\n"
        )
        handle.write(
            json.dumps(
                {
                    "type": "net_new_hits",
                    "hits": [
                        {"display": display, **data}
                        for display, data in sorted(state.net_new_hits.items())
                    ],
                    "pairs": [
                        {"display": display, **data}
                        for display, data in sorted(state.pair_hits.items())
                    ],
                },
                default=_jsonable,
            )
            + "\n"
        )
        handle.write(json.dumps({"type": "commits", "hits": state.commit_hits}) + "\n")
        handle.write(json.dumps({"type": "residue", **state.residue}) + "\n")
        handle.write(json.dumps({"type": "origin", "carried_blobs": origin_carried}) + "\n")


def dirty_keys(state) -> list[str]:
    return [sha12 for sha12, record in state.blobs.items() if record["dirty"]]


def sorted_dirty_keys(state) -> list[str]:
    return sorted(dirty_keys(state))


def _write_report(
    report_path: Path,
    *,
    meta,
    tiers,
    refs,
    ref_sha12,
    dirty_records,
    state,
    inv,
    introduced,
    origin_carried,
    watchlist,
) -> dict:
    """Render the human census (sections A-E). Real names allowed (untracked)."""
    people_in_history = {
        person_id: record
        for person_id, record in state.persons.items()
        if record["in_history"]
    }
    people_absent = set(state.persons) - set(people_in_history)
    distinctive_tiers = {
        folded: info for folded, info in tiers.items() if info.tier == TIER_DISTINCTIVE
    }
    lines: list[str] = []
    lines.append("# INV-05 history name census")
    lines.append("")
    lines.append(
        f"Generated: {meta['date_utc']} by `scripts/history_name_census.py` "
        "(read-only research; reports live untracked under `.gsd/`)."
    )
    lines.append("")
    lines.append(
        f"Repo: `{meta['repo']}` · corpus stem `{meta['corpus_stem']}` · "
        f"{meta['corpus_people']} people · {meta['refs']} refs · "
        f"{meta['objects_enumerated']} reachable objects · {meta['blobs_read']} blobs decoded · "
        f"runtime {meta['runtime_seconds']}s"
    )
    lines.append("")
    lines.append(
        f"Fingerprint: before `{meta['fingerprint_before']}` / after `{meta['fingerprint_after']}` / "
        f"same: **{meta['fingerprint_same']}**"
        + (
            ""
            if meta["fingerprint_same"]
            else " — **refs moved DURING the sweep; re-run before deciding removal scope**"
        )
    )
    lines.append("")

    # A. blast radius ---------------------------------------------------------
    lines.append("## A. Blast radius (dirty blobs per ref, introducing commits)")
    lines.append("")
    lines.append("| ref | dirty blobs |")
    lines.append("| --- | --- |")
    for ref in refs:
        dirty = sum(1 for sha12, record in dirty_records.items() if sha12 in ref_sha12.get(ref["ref"], set()) and record["dirty"])
        lines.append(f"| `{ref['ref']}` | {dirty} |")
    lines.append("")
    lines.append("### Introducing commits (oldest-first walk, first adder of each dirty blob)")
    lines.append("")
    lines.append("| commit | date | subject | dirty blobs introduced |")
    lines.append("| --- | --- | --- | --- |")
    commits_table: dict[str, list[str]] = {}
    for sha12, (commit, _date, _subject) in introduced.items():
        commits_table.setdefault(commit, []).append(sha12)
    for commit, blob_list in sorted(
        commits_table.items(), key=lambda item: -len(item[1])
    ):
        lines.append(
            f"| `{commit}` | {introduced[blob_list[0]][1]} | "
            f"{introduced[blob_list[0]][2]} | {len(blob_list)} |"
        )
    lines.append("")
    if origin_carried is not None:
        lines.append(
            f"### Bare origin comparison: {len(origin_carried)} of {len(dirty_records)} "
            f"dirty blobs also exist in `{meta['origin']}`"
        )
    else:
        lines.append("### Bare origin comparison: skipped (no --origin given)")
    lines.append("")

    # B. names in history -----------------------------------------------------
    lines.append("## B. Names found in git history")
    lines.append("")
    lines.append("### B.1 Watchlist-token hits (already-gated; parity with the `--history` gate)")
    lines.append("")
    lines.append(
        f"Total watchlist hits: {sum(item['count'] for item in state.gate_hits_by_directive.values())}"
    )
    lines.append("")
    lines.append("| directive | hits | blobs (first) |")
    lines.append("| --- | --- | --- |")
    for display, item in sorted(
        state.gate_hits_by_directive.items(), key=lambda item: -item[1]["count"]
    ):
        lines.append(
            f"| `{display}` | {item['count']} | {_fmt_list(sorted(item['blobs']), 6)} |"
        )
    lines.append("")
    lines.append(
        "### B.2 Net-new corpus-name hits (distinctive surnames not yet watchlisted)"
    )
    lines.append("")
    if state.net_new_hits:
        lines.append("| surname (net-new) | hits | blobs (first) | proposed directive |")
        lines.append("| --- | --- | --- | --- |")
        for display, item in sorted(
            state.net_new_hits.items(), key=lambda item: -item[1]["count"]
        ):
            folded_display = fold(display)
            tiers_info = distinctive_tiers.get(folded_display)
            lines.append(
                f"| {display} | {item['count']} | {_fmt_list(sorted(item['blobs']), 6)} | "
                f"{tiers_info.directive if tiers_info else '—'} |"
            )
    else:
        lines.append("None.")
    lines.append("")
    if state.pair_hits:
        lines.append("### B.2b Full-name (bigram) hits for corpus people")
        lines.append("")
        lines.append("| pair | hits | blobs (first) |")
        lines.append("| --- | --- | --- |")
        for display, item in sorted(
            state.pair_hits.items(), key=lambda item: -item[1]["count"]
        ):
            lines.append(
                f"| {display} | {item['count']} | {_fmt_list(sorted(item['blobs']), 6)} |"
            )
        lines.append("")
    rows_sorted = sorted(
        state.row_inventory.values(), key=lambda row: -row["count"]
    )
    lines.append("### B.3 Row-shaped name inventory (every row-model name in history)")
    lines.append("")
    lines.append(f"Distinct row-shaped names: {len(rows_sorted)}")
    lines.append("")
    lines.append("| name | occurrences | distinct blobs | first seen |")
    lines.append("| --- | --- | --- | --- |")
    for row in rows_sorted:
        lines.append(
            f"| {row['display']} | {row['count']} | {len(row['blobs'])} | "
            f"{_fmt_list(sorted(row['first']), 3)} |"
        )
    lines.append("")

    # C. removal list ---------------------------------------------------------
    lines.append("## C. Removal list — corpus people whose names are in git history")
    lines.append("")
    lines.append(
        f"{len(people_in_history)} of {meta['corpus_people']} corpus people are present in "
        f"reachable history across {len(dirty_records)} dirty blobs. Per-hit detail "
        "(blob:line) is in the JSONL sidecar; the table below is the full list."
    )
    lines.append("")
    lines.append(
        "| id | name | birth | death | present via | already gated | blob count | directive |"
    )
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for person_id in sorted(
        people_in_history,
        key=lambda pid: (inv.people[pid].primary_surname, inv.people[pid].primary_given),
    ):
        record = people_in_history[person_id]
        via = []
        if record["payload_blob_count"]:
            via.append(f"payload×{record['payload_blob_count']}")
        if record["prose_hits"]:
            via.append(f"prose×{record['prose_hits']}")
        if record["row_hits"]:
            via.append(f"rows×{record['row_hits']}")
        if record["watchlist_hits"]:
            via.append(f"gate×{record['watchlist_hits']}")
        proposals = ", ".join(record["directive_proposals"][:2]) or "—"
        gated = (
            "yes (" + ", ".join(record["gated_by"][:2]) + ")"
            if record["already_gated"]
            else "no"
        )
        lines.append(
            f"| {person_id} | {record['primary_given']} {record['primary_surname']} | "
            f"{record['birth_year'] or '—'} | {record['death_year'] or '—'} | "
            f"{', '.join(via)} | {gated} | {record['payload_blob_count']} | {proposals} |"
        )
    lines.append("")

    # D. document rollup ------------------------------------------------------
    lines.append("## D. Document-text people rollup (stored corpus documents)")
    lines.append("")
    lines.append(
        f"{len(state.docs)} distinct stored-document basenames were inspected "
        "(payload copies found in reachable history plus the disk-side check)."
    )
    lines.append("")
    lines.append("| document | distinct row names | corpus person ids (sample) |")
    lines.append("| --- | --- | --- |")
    for record in sorted(
        state.docs.values(), key=lambda item: (-len(item["corpus_ids"]), item["doc"])
    ):
        lines.append(
            f"| {record['doc']} | {len(record['names'])} | "
            f"{_fmt_list(sorted(record['corpus_ids']), 6)} |"
        )
    lines.append("")

    # E. appendix -------------------------------------------------------------
    lines.append("## E. Appendix")
    lines.append("")
    lines.append(
        f"Unreachable residue: {state.residue['blobs_total']} blob objects exist beyond the "
        f"reachable set ({state.residue['blobs_with_hits']} carry matches); watchlist-token "
        f"hits in residue: {state.residue['watchlist_hits']}; net-new corpus-name hits: "
        f"{state.residue['corpus_hits']}. Residue disappears at the next prune; it is "
        "documented so the rewrite knows what `--all-objects` Siedkamp still see."
    )
    lines.append("")
    lines.append("### Commit-message hits (net-new names in reachable commit messages)")
    lines.append("")
    if state.commit_hits:
        lines.append("| commit | first line | hits | displays |")
        lines.append("| --- | --- | --- | --- |")
        for hit in state.commit_hits:
            lines.append(
                f"| `{hit['commit']}` | {hit['message_first_line'][:60]} | {hit['net_new']} | "
                f"{_fmt_list(hit['displays'], 4)} |"
            )
    else:
        lines.append(
            "None: no reachable commit message matches corpus names (watchlist-only "
            "message hits would surface in the gate, and the gate's subject scan is "
            "outside its blob surface by design)."
        )
    lines.append("")
    lines.append("### Corpus people NOT found in history (clean set)")
    lines.append("")
    if people_absent:
        lines.append(
            " | ".join(sorted(person_id for person_id in people_absent))[:4000]
        )
    else:
        lines.append("Every corpus person appears in reachable history.")
    lines.append("")
    lines.append("### Watchlist directives that match no corpus person")
    lines.append("")
    known_surnames = set(tiers)
    unmatched = [
        f"uni:{display}"
        for display in watchlist.unigram_display.values()
        if fold(display) not in known_surnames
    ]
    lines.append(_fmt_list(unmatched) if unmatched else "None — every directive maps to corpus people.")
    lines.append("")
    lines.append(
        "Underscore-joined forms (`<surname>_...`) are matched by this census and were "
        "never matched by the watchlist gate — tracked files containing such forms are "
        "reported as net-new hits in B.2/C with their paths."
    )
    lines.append("")
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "dirty_blobs": len(dirty_records),
        "people_in_history": len(people_in_history),
        "people_absent": len(people_absent),
        "row_names": len(rows_sorted),
        "net_new_surnames": len(state.net_new_hits),
        "residue_wl": state.residue["watchlist_hits"],
        "residue_corpus": state.residue["corpus_hits"],
        "origin_carried": len(origin_carried) if origin_carried is not None else None,
    }


# ----------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "INV-05 history name census (read-only). The operator corpus path "
            "is itself a personal-data identifier: it is a REQUIRED argument "
            "with no committed default, exactly like the watchlist."
        )
    )
    parser.add_argument("--repo", default=".")
    parser.add_argument("--corpus", required=True, help="operator review-index JSON path")
    parser.add_argument("--people-csv", default=None)
    parser.add_argument("--docs-dir", default=None)
    parser.add_argument("--watchlist", required=True, help="operator watchlist path")
    parser.add_argument(
        "--origin", default=None, help="bare origin git-dir for the carried-blob comparison"
    )
    parser.add_argument("--out-dir", default=".gsd")
    parser.add_argument("--chunk", type=int, default=_CHUNK_DEFAULT)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    result = run_census(
        repo=args.repo,
        corpus=args.corpus,
        watchlist=args.watchlist,
        out_dir=args.out_dir,
        docs_dir=args.docs_dir,
        people_csv=args.people_csv,
        origin=args.origin,
        chunk=args.chunk,
    )
    counts = result.counts
    origin_text = "n/a" if counts["origin_carried"] is None else counts["origin_carried"]
    print(
        "census done: "
        f"dirty blobs {counts['dirty_blobs']}, "
        f"people in history {counts['people_in_history']} "
        f"(clean {counts['people_absent']}), "
        f"row names {counts['row_names']}, net-new surnames {counts['net_new_surnames']}, "
        f"residue gate/corpus {counts['residue_wl']}/{counts['residue_corpus']}, "
        f"origin carried {origin_text}"
    )
    print(f"report: {result.report_path}")
    print(f"sidecar: {result.sidecar_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
