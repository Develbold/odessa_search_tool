"""Read-only audit: classify every named missing person at the pipeline
stage that dropped them (M014/S01 T01).

The audit answers the M014 question -- "a current search still shows
people as missing -- verify the algorithm" -- per person, offline, with
zero live site requests, and without writing anything but its own
report JSON under --output-dir.

1. **List derivation** -- live person-kind missing-person recalls from
   the D081 base-scoped verdicts sidecar (``store_path_for_index`` on
   this run's own review index; live last-line-wins records only, so
   cleared tombstones drop out), deduped by canonical
   ``person_identity_key`` (variant table resolved, first filing kept),
   merged with names from the OPTIONAL operator additions file
   (default ``odessa_results/missing_persons.txt``; --additions
   overrides; the file and sidecar are read at run time, so late
   operator additions need no re-plan). Recalls that cannot bear a
   list entry -- fact-kind recalls, one-part names, canonical identity
   equal to the export subject (the root-anchor exclusion,
   MEM256/pattern P009) -- are reported as non-list-bearing notes.

2. **Presence check** against the export's review-index person list:
   first the exact variant-resolved key, then recorded alternate
   spellings for ``present-under-related-identity`` (evidence cites the
   matched node and spelling; nothing is ever merged -- INV-02). An
   exact-key node carrying no facts and no edges ("bare") is not
   presence: a bare node is the searched-but-empty shape the recall
   loop exists to answer, so it stays on the trace.

3. **Stage trace**, fixed order (a) staleness, (b) recall seeding,
   (c) search, (d) documents, (e) parse/registers withholding,
   (f) INV-01 extraction replay, (g) INV-02 identity notes,
   (h) INV-03 edge-rejection notes, (i) export mechanism -- each stage
   stamped with evidence or a reason it cannot be evaluated. The ONE
   verdict per person is the first stage that explains the miss:

   - ``stale-export`` the export predates evidence that exists now (a
     run log that wrote no review index and postdates it, or cache
     writes postdating it); ``recall-no-rerun`` no crawl run after the
     filing exists; ``seed-never-ran`` runs after filing exist but the
     D090 seeding mechanics never produced an executed search for the
     name (replayed honestly by calling ``crawl._recall_search_subjects``
     over a snapshot of the sidecar at that run's read time);
     ``policy-traced-escalation-flag`` the seed was enqueued but the
     run's budget lines show it stopped before the seed was served
     (the INV-04 soft budget's deliberate shape); ``seed-ran-searched-
     bare`` the seed ran and the name was searched and no document in
     the audit's reading holds their name; ``no-document`` (additions
     route); ``withheld-row`` a standing parse rule (register refusal
     codes, non-name father cell D017/R010, two-word surname rule
     D044) provably held back the row naming them; ``not-extracted``
     documents exist and nothing emitted for them at replay with no
     standing rule; ``edge-rejected`` the person is derivable but an
     INV-03 note explains their family edges were refused; ``export-
     mechanism`` the person is present in a fresh replay graph (built
     through the real engine, including other-subject documents via the
     INV-01 free re-read) with derived content while the export carries
     them only bare or not at all; ``unclassified-evidence-gap`` the
     trace could not complete -- recorded explicitly, never a silent
     skip.

4. **Output** -- a name-free console table (P-keys, class names,
   evidence pointers, counts; never a name) plus the full report JSON
   written ONLY under --output-dir (default: next to the export in
   gitignored space, INV-05-safe: real names, comments and evidence
   quotes live only there). ``--self-test`` replays EMBEDDED synthetic
   fixtures through the real writers (``scan_personal_data.py
   --self-test`` precedent) and asserts the verdict classes land.

Read-only guarantee: the audit writes nothing but its own report JSON:
sidecar, review index, documents store and cache stay byte-identical
(pinned by tests/test_audit_missing_people.py, mirroring M012's pins).
The in-memory replay builds its own empty ``PersonGraph`` through the
D046 seam (``crawl.process_search_hit`` with ``queue=None``) and writes
nothing anywhere.

Zero-network guarantee: the script never imports a request-issuing path
and never constructs a session. The only fetch-shaped call hands
``site.fetch_document`` a stub response carrier already holding bytes
from disk, so no ``requests`` object exists in this process and no
request can be issued by construction (the explorer's stdlib-pin
discipline; the replay seam's offline imports are covered by the same
guarantee test).

**--verify-present** (M014/S03 T01): the per-person presence checklist
over a FRESH export. For every named person -- the sidecar's live
person-kind recalls plus the operator additions file, the FULL named
population (its P-keys number everyone named, unlike the audit mode's
traced survivors) -- it confirms, per person: present in the review
index (exact key or recorded alternate spelling; a bare exact-key node
is NOT presence), facts whose ``evidence_text`` is a verbatim substring
of the held stored documents (R036, ``_assert_facts_cite_held_text``
semantics over person facts, incident relationships and marriage
citations), stamped ``linked_gedcom`` honestly where the export
supports the linked GEDCOM (component members recomputed from the
export's own relationship entries must be True; a review-only export's
missing stamps are honest absence), and a family-graph file or the
honest ``no-family-edges`` reason (M007's entry vocabulary;
``render-failed`` and unknown reasons fail). The ONE verdict per person
is ``recovered`` or ``fix-insufficient`` -- a fix-insufficient person
stays on the open list, never declared recovered -- and every recalled
still-missing person carries a loop-integrity answer (seed ran or not,
searched or bare) replayed through the audit's own stage-(b)/(c)
machinery. The console table stays name-free; the report JSON lands
next to the audit's own as ``<base>_presence_missing_audit.json``.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    # Ensure the worktree source is found before the editable install, which
    # points to the main checkout and may be an older version (the
    # scripts/compare_search_order.py precedent).
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool import crawl, registers, site  # noqa: E402
from odessa_tool.cache_store import iter_entries, read_entry  # noqa: E402
from odessa_tool.config import CrawlConfig  # noqa: E402
from odessa_tool.graph import PersonGraph  # noqa: E402
from odessa_tool.normalization import (  # noqa: E402
    VariantTable,
    load_variant_table,
    normalize_name,
    person_identity_key,
)
from odessa_tool.review_harness import load_review_export  # noqa: E402
from odessa_tool.review_replay import (  # noqa: E402
    KIND_IDENTITY_NOTE,
    parse_warning_note,
)
from odessa_tool.review_verdicts import VerdictStore, store_path_for_index  # noqa: E402

AUDIT_REPORT_SCHEMA_VERSION = 1
REPORT_SUFFIX = "_missing_audit.json"
AUDIT_REPORT_SUFFIX = REPORT_SUFFIX
DEFAULT_ADDITIONS = Path("odessa_results/missing_persons.txt")
DEFAULT_CACHE_DIR = Path(".odessa_cache")
SEARCH_LOG_GLOB = "search_log_*.txt"

# The fixed verdict vocabulary (T01 step 4). Exactly one per person.
VERDICT_STALE_EXPORT = "stale-export"
VERDICT_RECALL_NO_RERUN = "recall-no-rerun"
VERDICT_SEED_NEVER_RAN = "seed-never-ran"
VERDICT_SEED_RAN_SEARCHED_BARE = "seed-ran-searched-bare"
VERDICT_NO_DOCUMENT = "no-document"
VERDICT_WITHHELD_ROW = "withheld-row"
VERDICT_NOT_EXTRACTED = "not-extracted"
VERDICT_PRESENT_UNDER_RELATED_IDENTITY = "present-under-related-identity"
VERDICT_EDGE_REJECTED = "edge-rejected"
VERDICT_EXPORT_MECHANISM = "export-mechanism"
VERDICT_POLICY_TRACED = "policy-traced-escalation-flag"
VERDICT_UNCLASSIFIED = "unclassified-evidence-gap"

VERDICT_ORDER = (
    VERDICT_STALE_EXPORT,
    VERDICT_RECALL_NO_RERUN,
    VERDICT_SEED_NEVER_RAN,
    VERDICT_POLICY_TRACED,
    VERDICT_SEED_RAN_SEARCHED_BARE,
    VERDICT_NO_DOCUMENT,
    VERDICT_WITHHELD_ROW,
    VERDICT_NOT_EXTRACTED,
    VERDICT_PRESENT_UNDER_RELATED_IDENTITY,
    VERDICT_EDGE_REJECTED,
    VERDICT_EXPORT_MECHANISM,
    VERDICT_UNCLASSIFIED,
)

# Offline withholding evidence kinds (stage (e)): the parser's own
# refusal codes travel through the run logs; the two-word surname rule
# is never logged (a two-word cell is name-shaped -- ambiguity, not
# non-name content), so offline row inspection is the only source for it.
WITHHOLDING_NON_NAME_FATHER = "non-name-father-cell"  # D017/R010
WITHHOLDING_TWO_WORD_FATHER = "two-word-surname-rule"  # D044
WITHHOLDING_MOTHER_CELL = "mother-cell-unparsable"
WITHHOLDING_DOC_REFUSAL = "register-refused"  # D079/layout codes

SEED_NOTE_PREFIX = "Directly searched: a live review missing-person recall"


def _quiet_logger(name: str) -> logging.Logger:
    """A private logger with only a buffer handler: lines the engine logs
    during a replay are collected, never echoed (replay warnings carry
    display names -- INV-05) and never reach stderr's lastResort."""
    lg = logging.getLogger(name)
    lg.setLevel(logging.DEBUG)
    lg.handlers = [logging.NullHandler()]
    return lg


def _name_key_from_display(display: str, variant_table: VariantTable) -> tuple[str, str]:
    """A display name ("Given [Middle] Surname") to its canonical key.

    Same split rule as ``review_replay._name_key``: the last word is the
    surname. Exact normalization only (INV-02) -- a logged name matches
    a filed one only when they are the same identity in the engine's
    own vocabulary.
    """
    name = display.strip()
    if not name:
        return ("", "")
    if " " in name:
        given, surname = name.rsplit(" ", 1)
    else:
        given, surname = "", name
    key = person_identity_key(given, surname, variant_table)
    return (key.given, key.surname)


def _parse_iso(value) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _file_mtime(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    except OSError:
        return None


def _iso_or_none(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


# ---------------------------------------------------------------------------
# Run logs (stages b, c, e evidence)
# ---------------------------------------------------------------------------

_SEEDING_RE = re.compile(
    r"Recall seeding: (?P<live>\d+) live recall\(s\) in (?P<sidecar>\S+) -> "
    r"(?P<seeded>\d+) seeded search subject\(s\)"
)
_SEARCHING_RE = re.compile(
    r"\[depth (?P<depth>\d+)\] Searching for (?P<name>.+?) \(tier: (?P<tier>.+?)\)$"
)
_REFUSED_RE = re.compile(r"register refused \((?P<reason>[^)]+)\): (?P<url>\S+)$")
_WITHHELD_FATHER_RE = re.compile(
    r"register withheld (?P<count>\d+) father edge\(s\) \((?P<reason>[^)]+)\): (?P<url>\S+)$"
)
_WROTE_REVIEW_INDEX_RE = re.compile(r"Wrote review index: (?P<path>.+)$")
_FINISHED_RE = re.compile(
    r"Crawl finished: (?P<people>\d+) people, (?P<rels>\d+) relationships, "
    r"(?P<requests>\d+) requests used"
)
_BUDGET_RE = re.compile(
    r"Request budget (?:reached \(\d+\); ending crawl with partial results|"
    r"exhausted (?:while searching for .*?|while fetching documents .*?))"
)


@dataclass
class LogLine:
    lineno: int
    level: str
    text: str


@dataclass
class RunLog:
    """One parsed run log (``search_log_*.txt``) under the audit's dir."""

    path: Path
    mtime: datetime  # UTC-aware (lines carry time-of-day only, so the file mtime is the date)
    wrote_review_index: bool  # a "Wrote review index:" line names the audited index
    seeding_sidecar_name: str | None  # the sidecar the run's "Recall seeding:" line read
    searching: list[tuple[int, str, str]]  # (lineno, display name, tier)
    budget_lines: list[tuple[int, str]]
    refusals: list[tuple[int, str, str]]  # (lineno, reason code, url)
    withheld_father: list[tuple[int, int, str]]  # (lineno, count, url)
    finished_counts: tuple[int, int, int] | None
    lines: list[LogLine]
    error: str | None = None


def parse_run_log(path: Path, our_index: Path) -> RunLog:
    """Parse one run log into the evidence shapes the trace reads.

    Never echoes a log line's content into the report's console output:
    log lines carry real names (INV-05), so the report holds them only
    in the gitignored report JSON.
    """
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return RunLog(
            path=path, mtime=_file_mtime(path) or datetime.now(timezone.utc),
            wrote_review_index=False, seeding_sidecar_name=None, searching=[],
            budget_lines=[], refusals=[], withheld_father=[], finished_counts=None,
            lines=[], error=f"unreadable: {exc}",
        )
    search: list[tuple[int, str, str]] = []
    budget: list[tuple[int, str]] = []
    refusals: list[tuple[int, str, str]] = []
    withheld: list[tuple[int, int, str]] = []
    seeding_sidecar = None
    wrote_line = None
    finished = None
    lines: list[LogLine] = []
    for lineno, raw_line in enumerate(raw, start=1):
        body = raw_line.strip()
        if not body:
            continue
        match = re.match(r"^\d\d:\d\d:\d\d\s+(INFO|DEBUG|WARNING|ERROR)\s+(.*)$", body)
        if not match:
            lines.append(LogLine(lineno, "", body))
            continue
        level, message = match.group(1), match.group(2).strip()
        lines.append(LogLine(lineno, level, message))
        m = _SEEDING_RE.search(message)
        if m is not None:
            seeding_sidecar = Path(m.group("sidecar")).name
        m = _SEARCHING_RE.match(message)
        if m is not None:
            search.append((lineno, m.group("name").strip(), m.group("tier").strip()))
            continue
        m = _REFUSED_RE.match(message)
        if m is not None:
            refusals.append((lineno, m.group("reason").strip(), m.group("url").strip()))
        m = _WITHHELD_FATHER_RE.match(message)
        if m is not None:
            withheld.append((lineno, int(m.group("count")), m.group("url").strip()))
        if _BUDGET_RE.search(message):
            budget.append((lineno, message))
        m = _WROTE_REVIEW_INDEX_RE.search(message)
        if m is not None and wrote_line is None:
            wrote_line = m.group("path").strip()
        m = _FINISHED_RE.search(message)
        if m is not None:
            finished = (int(m.group("people")), int(m.group("rels")), int(m.group("requests")))

    wrote_ours = False
    if wrote_line is not None:
        printed = Path(wrote_line)
        wrote_ours = printed.name == our_index.name and (
            printed.parent == our_index.parent
            or printed.parent.name == our_index.parent.name
        )
    return RunLog(
        path=path,
        mtime=_file_mtime(path) or datetime.now(timezone.utc),
        wrote_review_index=wrote_ours,
        seeding_sidecar_name=seeding_sidecar,
        searching=search,
        budget_lines=budget,
        refusals=refusals,
        withheld_father=withheld,
        finished_counts=finished,
        lines=lines,
    )


# ---------------------------------------------------------------------------
# Sidecar state (T01 step 1) -- read-only, tolerant
# ---------------------------------------------------------------------------


@dataclass
class SidecarState:
    """The audited sidecar's current state plus its raw filing history."""

    path: Path
    exists: bool
    malformed_lines: int
    unparsable_records: int
    live_person_recalls: dict[str, dict]  # fact_id -> live record (last line wins)
    live_fact_recalls: list[dict]
    first_filing_by_id: dict[str, str | None]  # fact_id -> first line's recorded_at


def read_sidecar(path: Path) -> SidecarState:
    """Read the append-only sidecar, read-only, silently tolerant.

    Same tolerate-and-count discipline as ``VerdictStore.load``: a
    malformed line counts into ``malformed_lines`` and valid rows serve
    unchanged; the M013 precedent is ONE aggregate report note, never
    per-line stderr output and never echoing a line's content (INV-05).
    A missing file is a fresh export with no verdicts (empty store).
    """
    state = SidecarState(
        path=path, exists=False, malformed_lines=0, unparsable_records=0,
        live_person_recalls={}, live_fact_recalls=[], first_filing_by_id={},
    )
    if not path.exists():
        return state
    state.exists = True
    # Last-line-wins per fact_id over EVERY record (the same read shape as
    # VerdictStore.load): the LIVE buckets derive only after the file is
    # read, so a cleared/other-vetted last record for an id makes the
    # recall dead -- tombstones were appended after the recall, not before.
    # (Pinned by the battery: a cleared recall must drop out of the list.)
    last_record_by_id: dict[str, dict] = {}
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            raw = raw.rstrip("\n")
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError:
                state.malformed_lines += 1
                continue
            if not isinstance(rec, dict) or not rec.get("fact_id"):
                state.unparsable_records += 1
                continue
            fact_id = str(rec["fact_id"])
            state.first_filing_by_id.setdefault(fact_id, rec.get("recorded_at"))
            last_record_by_id[fact_id] = rec
    for fact_id, rec in last_record_by_id.items():
        if rec.get("verdict") != "missing":
            continue
        if rec.get("recall_kind") == "person":
            state.live_person_recalls[fact_id] = rec
        elif rec.get("recall_kind") == "fact":
            state.live_fact_recalls.append(rec)
    return state


# ---------------------------------------------------------------------------
# The missing list (T01 step 1)
# ---------------------------------------------------------------------------


@dataclass
class AuditPerson:
    """One audited missing person: their filings, trace and ONE verdict."""

    audit_key: str = ""
    key: tuple[str, str] = ("", "")  # canonical (given, surname), variant-resolved
    filed_spellings: list[tuple[str, str]] = field(default_factory=list)
    sources: set[str] = field(default_factory=set)  # "sidecar-recall" | "additions"
    recall_ids: list[str] = field(default_factory=list)
    first_filed_at: datetime | None = None
    live_recorded_at: datetime | None = None
    relation: str | None = None
    anchor_person_id: str | None = None
    comment: str = ""
    stages: dict[str, dict] = field(default_factory=dict)
    verdict: str = VERDICT_UNCLASSIFIED
    loop_reading: str = ""
    present_under: dict | None = None


def parse_additions_file(path: Path) -> tuple[list[tuple[str, str]], int]:
    """The OPTIONAL operator additions file (T01 step 1).

    One person per line, either ``Given Surname`` (the last whitespace
    token is the surname) or TAB-separated parts; ``#`` lines and blanks
    are skipped. A missing file contributes nothing (not an error). The
    second return value counts unparsable lines (aggregate note).
    INV-05: names arrive only at run time and land only in gitignored
    space (this file, the report JSON).
    """
    if not path.exists():
        return [], 0
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return [], 0
    out: list[tuple[str, str]] = []
    unparsable = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "\t" in line:
            parts = [p.strip() for p in line.split("\t")]
            given = parts[0]
            surname = parts[1] if len(parts) > 1 else ""
        elif " " in line:
            given, surname = (p.strip() for p in line.rsplit(" ", 1))
        else:
            given, surname = "", line
        if given and surname:
            out.append((given, surname))
        else:
            unparsable += 1
    return out, unparsable


def derive_persons(
    sidecar: SidecarState,
    additions_path: Path,
    subject_canonical: tuple[str, str],
    variant_table: VariantTable,
) -> tuple[list[AuditPerson], list[dict]]:
    """Build the audited list (T01 step 1) plus non-list-bearing notes.

    Live person-kind recalls with both name parts usable, deduped by
    canonical identity (first filing wins -- the same same-key semantics
    the D090 seed derivation uses), merged with the OPTIONAL additions
    file. Root-anchored recalls, fact-kind recalls, one-part names:
    reported as notes, never silent.
    """
    notes: list[dict] = []
    by_key: dict[tuple[str, str], AuditPerson] = {}
    persons: list[AuditPerson] = []

    for fact_id, rec in sidecar.live_person_recalls.items():
        given = rec.get("given")
        surname = rec.get("surname")
        if not (isinstance(given, str) and isinstance(surname, str)):
            notes.append({
                "kind": "non-list-bearing-recall",
                "reason": "malformed name parts (both name parts must be strings)",
                "fact_id": fact_id,
            })
            continue
        given, surname = given.strip(), surname.strip()
        if not (given and surname):
            notes.append({
                "kind": "non-list-bearing-recall",
                "reason": "one-part name (a one-part report can never match an identity key, D-08)",
                "fact_id": fact_id,
                **({"given": given} if given else {"surname": surname}),
            })
            continue
        key = person_identity_key(given, surname, variant_table)
        canonical = (key.given, key.surname)
        if canonical == subject_canonical:
            notes.append({
                "kind": "root-anchor-excluded-recall",
                "reason": "canonical identity equals the export subject (the root is already a direct subject; MEM256/P009)",
                "fact_id": fact_id,
                "given": given,
                "surname": surname,
            })
            continue
        person = by_key.get(canonical)
        if person is None:
            person = AuditPerson(
                key=canonical,
                filed_spellings=[(given, surname)],
                sources={"sidecar-recall"},
                recall_ids=[fact_id],
                first_filed_at=_parse_iso(rec.get("recorded_at")),
                live_recorded_at=_parse_iso(rec.get("recorded_at")),
                relation=rec.get("relation") if isinstance(rec.get("relation"), str) else None,
                anchor_person_id=rec.get("anchor_person_id") if isinstance(rec.get("anchor_person_id"), str) else None,
                comment=rec.get("comment") if isinstance(rec.get("comment"), str) else "",
            )
            by_key[canonical] = person
            persons.append(person)
        else:
            if (given, surname) not in person.filed_spellings:
                person.filed_spellings.append((given, surname))
            person.sources.add("sidecar-recall")
            person.recall_ids.append(fact_id)
            live_ts = _parse_iso(rec.get("recorded_at"))
            if live_ts is not None and (person.live_recorded_at is None or live_ts > person.live_recorded_at):
                person.live_recorded_at = live_ts

    additions_names, unparsable_lines = parse_additions_file(additions_path)
    for given, surname in additions_names:
        key = person_identity_key(given, surname, variant_table)
        canonical = (key.given, key.surname)
        if canonical == subject_canonical:
            notes.append({
                "kind": "root-anchor-excluded-addition",
                "reason": "the addition's canonical identity equals the export subject (MEM256/P009)",
                "given": given,
                "surname": surname,
            })
            continue
        person = by_key.get(canonical)
        if person is None:
            person = AuditPerson(
                key=canonical,
                filed_spellings=[(given, surname)],
                sources={"additions"},
            )
            by_key[canonical] = person
            persons.append(person)
        else:
            person.sources.add("additions")
            if (given, surname) not in person.filed_spellings:
                person.filed_spellings.append((given, surname))

    if sidecar.live_fact_recalls:
        notes.append({
            "kind": "fact-kind-recalls",
            "reason": "missing-fact reports claim vital values for people the export already carries; not name-searchable, not list entries",
            "records": [
                {
                    "fact_id": rec.get("fact_id"),
                    "person_id": rec.get("person_id"),
                    "field": rec.get("field"),
                    "value": rec.get("value"),
                }
                for rec in sidecar.live_fact_recalls
            ],
        })
    if unparsable_lines:
        notes.append({
            "kind": "additions-unparsable-lines",
            "reason": "lines in the additions file yielded no usable name parts",
            "count": unparsable_lines,
        })
    if sidecar.exists and sidecar.malformed_lines:
        notes.append({
            "kind": "malformed-sidecar-lines",
            "reason": "one aggregate note for the M013 malformed-sidecar precedent; valid rows serve unchanged",
            "count": sidecar.malformed_lines,
        })
    if sidecar.exists and sidecar.unparsable_records:
        notes.append({
            "kind": "sidecar-records-without-fact-id",
            "reason": "records without a fact_id are skipped with one aggregate note; valid rows serve unchanged",
            "count": sidecar.unparsable_records,
        })

    persons.sort(key=lambda p: (p.key[0], p.key[1], p.filed_spellings[0]))
    for index, person in enumerate(persons, start=1):
        person.audit_key = f"P{index}"
    return persons, notes


# ---------------------------------------------------------------------------
# Presence check (T01 step 2)
# ---------------------------------------------------------------------------


@dataclass
class ExportPersonView:
    """An export person entry pre-shaped for the presence check."""

    person_id: str
    key: tuple[str, str]
    given_spellings: frozenset[str]
    surname_spellings: frozenset[str]
    has_content: bool
    facts: list[dict]
    notes: list[str]
    warnings: list[dict]


def build_export_views(export) -> tuple[dict[tuple[str, str], list[ExportPersonView]], dict[str, ExportPersonView]]:
    """Index person entries keyed by canonical identity key (and by id).

    ``has_content`` = the node carries facts, relationships or recorded
    marriages; bare nodes never count as presence.
    """
    edge_count: Counter = Counter()
    for rel in export.index.get("relationships") or []:
        edge_count[rel.get("person_a", "")] += 1
        edge_count[rel.get("person_b", "")] += 1
    for marriage in export.index.get("marriages") or []:
        edge_count[marriage.get("person_a", "")] += 1
        edge_count[marriage.get("person_b", "")] += 1

    by_key: dict[tuple[str, str], list[ExportPersonView]] = {}
    by_id: dict[str, ExportPersonView] = {}
    for person_id, person in export.people_by_id.items():
        pkey = export.person_keys[person_id]
        given_parts = {person.get("primary_given", "")}
        surname_parts = {person.get("primary_surname", "")}
        if isinstance(person.get("given_names"), list):
            given_parts |= {s for s in person["given_names"] if isinstance(s, str)}
        if isinstance(person.get("surnames"), list):
            surname_parts |= {s for s in person["surnames"] if isinstance(s, str)}
        view = ExportPersonView(
            person_id=person_id,
            key=(pkey.given, pkey.surname),
            given_spellings=frozenset(normalize_name(s) for s in given_parts if s),
            surname_spellings=frozenset(normalize_name(s) for s in surname_parts if s),
            has_content=bool(person.get("facts")) or edge_count.get(person_id, 0) > 0,
            facts=person.get("facts") or [],
            notes=list(person.get("notes") or []),
            warnings=list(person.get("warnings") or []),
        )
        by_key.setdefault(view.key, []).append(view)
        by_id[person_id] = view
    return by_key, by_id


def presence_check(
    person: AuditPerson,
    by_key: dict[tuple[str, str], list[ExportPersonView]],
    by_id: dict[str, ExportPersonView],
) -> tuple[str | None, dict | None]:
    """Presence (T01 step 2): exact key, then recorded alternate spellings.

    Returns (outcome | None, evidence dict). ``exact-present`` drops the
    person from the audit list entirely; ``related-identity`` becomes the
    person's verdict ``present-under-related-identity`` (evidence cited,
    never merged, INV-02). Bare exact-key nodes are not presence.
    """
    matches = by_key.get(person.key) or []
    content = next((view for view in matches if view.has_content), None)
    if content is not None:
        return "exact-present", {
            "person_id": content.person_id,
            "how": "exact person_identity_key match (variant table resolved both sides)",
        }
    bare = [view.person_id for view in matches]
    if bare:
        return None, {
            "kind": "export-bare-node",
            "person_ids": bare,
            "how": "exact-key node(s) present with no facts and no edges (searched-but-empty shape)",
        }
    filed_given = set()
    for given, _surname in person.filed_spellings:
        filed_given.add(normalize_name(given))
    filed_surname = set()
    for _given, surname in person.filed_spellings:
        filed_surname.add(normalize_name(surname))
    variants: list[dict] = []
    for person_id in sorted(by_id):
        view = by_id[person_id]
        if not view.has_content:
            continue
        if view.given_spellings & filed_given and view.surname_spellings & filed_surname:
            variants.append({
                "person_id": person_id,
                "given": sorted(view.given_spellings & filed_given),
                "surnames": sorted(view.surname_spellings & filed_surname),
                "primary": view.key,
            })
    if variants:
        return "related-identity", {
            "how": "the filed name equals an alternate recorded spelling of one export person (exact normalization, never merged -- INV-02)",
            "matches": variants,
        }
    return None, None


# ---------------------------------------------------------------------------
# Cache scan (T01 step 3d) -- one read-only pass, aggregates only
# ---------------------------------------------------------------------------


@dataclass
class CacheScan:
    """Aggregates from one read-only pass over the cache directory.

    Entry texts are never retained (the real cache is ~500MB): only
    per-person search coverage, per-person document-mention entry keys,
    the newest write timestamp and aggregate counts are kept.
    """

    dir_exists: bool = False
    entries_seen: int = 0
    corrupt_entries: int = 0
    search_entries: int = 0
    document_entries: int = 0
    newest_write: datetime | None = None
    search_counts: Counter = field(default_factory=Counter)  # person index -> hits
    newest_search_at: dict[int, datetime] = field(default_factory=dict)
    doc_keys: dict[int, list[str]] = field(default_factory=dict)  # person index -> cache keys
    doc_counts: Counter = field(default_factory=Counter)


def _person_tokens(person: AuditPerson) -> set[str]:
    tokens: set[str] = set()
    for given, surname in person.filed_spellings:
        for part in (given, surname):
            norm = normalize_name(part)
            if norm:
                tokens.add(norm)
    return tokens


def scan_cache(
    cache_dir: Path | None, persons: list[AuditPerson]
) -> CacheScan:
    """One read-only pass over the cache for coverage (T01 step 3d) and
    the staleness input (the newest write timestamp).

    ``read_entry``/``iter_entries`` read only. A missing dir means
    cache stages stamp "not evaluable", never guessed coverage. Search
    entries are matched by their recorded search phrase in BOTH name
    orders (site.search_all_categories's exact phrases), normalized
    exact (INV-02, never fuzzy); document entries are token-matched --
    the exact identity answering happens in the stage-(f) replay, never
    in this scan.
    """
    scan = CacheScan(dir_exists=bool(cache_dir is not None and cache_dir.is_dir()))
    if not scan.dir_exists or not persons:
        return scan
    token_sets = [_person_tokens(person) for person in persons]
    for path, entry in iter_entries(cache_dir):
        scan.entries_seen += 1
        mtime = _file_mtime(path)
        if mtime is not None and (scan.newest_write is None or mtime > scan.newest_write):
            scan.newest_write = mtime
        if entry is None or not isinstance(entry, dict):
            scan.corrupt_entries += 1
            continue
        request = entry.get("request") if isinstance(entry.get("request"), dict) else {}
        search_name = (request.get("search_name") or "").strip()
        text = entry.get("text")
        casefolded = text.casefold() if isinstance(text, str) else ""
        if search_name:
            scan.search_entries += 1
            phrase = normalize_name(search_name)
            if not phrase:
                continue
            for index, person in enumerate(persons):
                hit = False
                for given, surname in person.filed_spellings:
                    for candidate in (f"{given} {surname}", f"{surname} {given}"):
                        if phrase == normalize_name(candidate):
                            hit = True
                            break
                    if hit:
                        break
                if hit:
                    scan.search_counts[index] += 1
                    if mtime is not None and (
                        scan.newest_search_at.get(index) is None
                        or mtime > scan.newest_search_at[index]
                    ):
                        scan.newest_search_at[index] = mtime
            continue
        scan.document_entries += 1
        if not casefolded:
            continue
        for index, tokens in enumerate(token_sets):
            if tokens and all(t in casefolded for t in tokens):
                scan.doc_keys.setdefault(index, []).append(path.stem)
                scan.doc_counts[index] += 1
    return scan

# ---------------------------------------------------------------------------
# Offline replay (T01 steps 3e-3i): the D046 seam, queue=None, zero network
# ---------------------------------------------------------------------------


class _CaptureHandler(logging.Handler):
    """Buffers log records in memory for the duration of one replay."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.records: list[tuple[str, str, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(("odessa" if record.name == "odessa" else record.name, record.levelname, record.getMessage()))


@dataclass
class ReplayReading:
    """What a fresh replayed graph says about one missing person."""

    replayed_docs: list[str]  # urls replayed with the person as subject
    replayed_anchor_pair_count: int
    derived_facts: list[dict]  # field/value shapes derived for their key
    derived_edges: list[dict]  # relationship shapes on their edges
    recorded_marriages: list[dict]
    inv03_notes: list[dict]  # parsed judgments (owner or endpoint = their key)
    identity_notes: list[dict]  # INV-02 identity-layer notes naming their split shapes
    splits: int  # replayed persons carrying their identity key
    content_derived: bool
    captured_lines: list[tuple[str, str, str]]  # (name, level, message) from the engine


class _StubResponse:
    """The ``_CachedResponse`` read surface minus any requests object.

    site.fetch_document reads status_code/url/text/headers.get/raise_for
    _status only; this carrier holds bytes already on disk. No session,
    no transport, no request -- the fetch-shaped call cannot issue one.
    """

    def __init__(self, text: str, content_type: str) -> None:
        self.status_code = 200
        self.url = ""
        self.text = text
        self.headers = {"Content-Type": content_type}

    def raise_for_status(self) -> None:
        return None


class _StubSession:
    """Serves one stub response to ``site.fetch_document``; nothing here
    touches the network."""

    def __init__(self, response: _StubResponse) -> None:
        self._response = response

    def get(self, url: str, **kwargs):
        return self._response


def cached_document_text(entry: dict, url: str, logger: logging.Logger) -> str | None:
    """Engine text for a cached page, through the real fetch path.

    The cache stores the RAW response; review stores hold the
    ``fetch_document``-extracted text. Calling ``site.fetch_document``
    with a stub carrier keeps the real code path (never a harness-side
    copy of the extraction step) with zero network ability.
    """
    headers = entry.get("headers") if isinstance(entry.get("headers"), dict) else {}
    carrier = _StubResponse(entry.get("text") or "", (headers or {}).get("Content-Type", ""))
    return site.fetch_document(_StubSession(carrier), url, logger)


def replay_for_person(
    person: AuditPerson,
    covering: dict[str, str],  # url -> engine text (store + cache documents)
    export_people_spellings: list[tuple[str, str]],
    variant_table: VariantTable,
    silent_logger_name: str,
) -> ReplayReading:
    """Replay the person through the real engine seam and read the fresh
    replayed graph back (T01 steps 3f-3i).

    The subject set is the missing person's filed spellings over every
    covering document (their own subject-relative row emission, the INV-01
    route that never ran because nobody searched them as a direct
    subject) PLUS an anchor-side pass: the same covering documents
    replayed under export persons whose tokens they carry (the (subject,
    document) pairs the crawl never reached). One empty PersonGraph,
    deterministic order, ``queue=None`` and ``config=None`` throughout:
    no BFS growth, no generation assignment, no request.

    Everything reads memory built from files already on the audit disk;
    nothing is written anywhere; the buffer handler swallows the engine's
    own lines as replay evidence instead of leaking names to stderr.
    """
    capture = _CaptureHandler()
    logger = logging.getLogger(silent_logger_name)
    logger.setLevel(logging.DEBUG)
    logger.addHandler(capture)
    odessa_logger = logging.getLogger("odessa")
    odessa_handlers = odessa_logger.handlers[:]
    odessa_level = odessa_logger.level
    odessa_logger.addHandler(capture)
    odessa_logger.setLevel(logging.DEBUG)
    try:
        graph = PersonGraph()
        ordered_docs = sorted(covering.items())
        subject_spellings = sorted(set(person.filed_spellings))

        for given, surname in subject_spellings:
            subject = graph.get_or_create_person(given, surname, variant_table, 0)
            for url, text in ordered_docs:
                crawl.process_search_hit(
                    graph, subject, given, surname, text, url, 0,
                    config=None, variant_table=variant_table, logger=logger,
                    queue=None,
                )

        # Anchor-side pass: the covering documents under every export
        # person whose name tokens the document carries (subject-relative
        # gates require the subject's name in the document, so the token
        # filter is the honest bound on which pairs can emit).
        anchor_subjects: set[tuple[str, str]] = set()
        anchor_pairs = 0
        if ordered_docs:
            for (given, surname), tokens in export_people_spellings:
                hit_any = False
                for url, text in ordered_docs:
                    casefolded = text.casefold()
                    if tokens and all(t in casefolded for t in tokens):
                        hit_any = True
                        break
                if hit_any:
                    anchor_subjects.add((given, surname))
                    anchor_pairs = len(anchor_subjects)
            for given, surname in sorted(anchor_subjects):
                subject = graph.get_or_create_person(given, surname, variant_table, 0)
                for url, text in ordered_docs:
                    crawl.process_search_hit(
                        graph, subject, given, surname, text, url, 0,
                        config=None, variant_table=variant_table, logger=logger,
                        queue=None,
                    )

        reading = ReplayReading(
            replayed_docs=[],
            replayed_anchor_pair_count=len(anchor_subjects),
            derived_facts=[], derived_edges=[], recorded_marriages=[],
            inv03_notes=[], identity_notes=[], splits=0, content_derived=False,
            captured_lines=list(capture.records),
        )
        reading.replayed_docs = sorted(url for url, _text in ordered_docs)

        replay_keys: dict[str, tuple[str, str]] = {}
        for p in graph.people():
            key = person_identity_key(p.primary_given, p.primary_surname, variant_table)
            replay_keys[p.id] = (key.given, key.surname)
        their_ids = {
            pid for pid, rkey in replay_keys.items() if rkey == person.key
        }
        reading.splits = len(their_ids)
        for pid in sorted(their_ids):
            p = graph.get_person(pid)
            for field_name in ("birth_year", "birth_place", "death_year", "death_place", "sex"):
                value = getattr(p, field_name)
                if value:
                    reading.derived_facts.append({"field": field_name, "value": str(value)})
            for note in p.notes:
                parsed = parse_warning_note(note, variant_table)
                if parsed is None:
                    continue
                if parsed.kind == KIND_IDENTITY_NOTE:
                    reading.identity_notes.append({"note": note})
                else:
                    reading.inv03_notes.append({"note": note, "kind": parsed.kind})
        for rel in graph.relationships():
            pair_keys = {replay_keys.get(rel.person_a), replay_keys.get(rel.person_b)}
            if person.key in pair_keys:
                others = [k for k in pair_keys if k is not None and k != person.key]
                other_desc = f"{others[0][0]} {others[0][1]}".strip() if others else ""
                reading.derived_edges.append({
                    "type": rel.type,
                    "other": other_desc,
                })
        for person_a, person_b, year, place, _sources in graph.recorded_marriages():
            pair_keys = {replay_keys.get(person_a), replay_keys.get(person_b)}
            if person.key in pair_keys:
                others = [k for k in pair_keys if k is not None and k != person.key]
                other_desc = f"{others[0][0]} {others[0][1]}".strip() if others else ""
                reading.recorded_marriages.append({"other": other_desc, "year": year or "", "place": place or ""})
        reading.content_derived = bool(
            reading.derived_facts or reading.derived_edges or reading.recorded_marriages
        )
        return reading
    finally:
        odessa_logger.removeHandler(capture)
        odessa_logger.setLevel(odessa_level)
        odessa_logger.handlers[:] = odessa_handlers
        logger.removeHandler(capture)


def registers_evidence(
    person: AuditPerson,
    covering: dict[str, str],  # url -> engine text
) -> list[dict]:
    """Offline row-withholding inspection of the covering documents.

    Reads the parser's own row shapes via the real code path's private
    helpers (the survey_register_refusals.py precedent: the audit
    measures the real rules, never a copy) and attributes each withheld
    shape to this person when their name is the withheld content:

    - ``register-refused`` a REGISTER-CLASS document that the parser
      refuses (a code from registers._refusal_reason -- D079/kind and
      layout codes). Register class is the engine's own D053 classifier
      (``registers.is_columnar_register``): a Koblenz family sheet or a
      prose document is not a register at all -- its extraction lives in
      the sheet/replay paths (stages f-i), so refusing to parse it as a
      register is not a withheld row and must not be credited here;
    - ``non-name-father-cell`` a father cell that fails the R010
      name-shape check (digit artefact / dotted abbreviation -- D017);
      the cell cannot carry a name, so attribution requires the person's
      surname to match the row's own surname column;
    - ``two-word-surname-rule`` a name-shaped two-word father cell whose
      second word does not state the row's surname (the D044 ambiguity
      rule, never logged by the parser); attributed when the person's
      surname equals the row's surname column and their given name is in
      the cell;
    - ``mother-cell-unparsable`` a nonempty mother cell that carries no
      "Surname, Given" comma shape (attributed when their surname is
      the cell's first token).

    Returns one evidence dict per attributed shape, name-free (the
    report JSON carries the cell text under the evidence quote).
    """
    events: list[dict] = []
    for url in sorted(covering):
        text = covering[url]
        sha1 = _doc_pointer(url)
        rows = registers._parse_rows(text)
        if not rows:
            reason = registers._refusal_reason(text)
            if reason and registers.is_columnar_register(text):
                events.append({
                    "kind": WITHHOLDING_DOC_REFUSAL,
                    "code": reason,
                    "url": url,
                    "sha1": sha1,
                    "quote": "",
                    "detail": "the covering document is refused by the parser's own refusal rules",
                })
            continue
        for row_index, row in enumerate(rows, start=1):
            father_cell = row.father.strip()
            if father_cell and not registers._father_cell_is_name(father_cell):
                if person.key[1] == _surname_key_from_row(row) and person.key[0] in _row_candidate_givens(
                    father_cell, row.mother_name(), None
                ):
                    events.append({
                        "kind": WITHHOLDING_NON_NAME_FATHER,
                        "code": registers.REFUSAL_NON_NAME_FATHER,
                        "url": url,
                        "sha1": sha1,
                        "row": row_index,
                        "quote": father_cell,
                        "detail": "a non-name father cell sits on a row of this person's surname (nothing name-shaped to extract)",
                    })
                continue
            father_name = row.father_name()
            if father_name is None and father_cell:
                if person.key[1] == _surname_key_from_row(row) and person.key[0] in _row_candidate_givens(
                    father_cell, row.mother_name(), None
                ):
                    events.append({
                        "kind": WITHHOLDING_TWO_WORD_FATHER,
                        "code": "two-word-surname-rule",
                        "url": url,
                        "sha1": sha1,
                        "row": row_index,
                        "quote": father_cell,
                        "detail": "a name-shaped two-word father cell whose second word is not the row's surname (the D044 ambiguity rule withheld it)",
                    })
            mother_cell = row.mother.strip()
            if mother_cell and row.mother_name() is None:
                if person.key[1] == _surname_key_from_row(row) and person.key[0] in _row_candidate_givens(
                    "", mother_cell, None
                ):
                    events.append({
                        "kind": WITHHOLDING_MOTHER_CELL,
                        "code": "mother-cell-unparsable",
                        "url": url,
                        "sha1": sha1,
                        "row": row_index,
                        "quote": mother_cell,
                        "detail": "a mother cell without the Surname-Given comma shape (nothing to extract)",
                    })
    return events


def _doc_pointer(url: str) -> str:
    import hashlib

    return f"sha1:{hashlib.sha1(url.encode('utf-8')).hexdigest()[:12]}"


def _surname_key_from_row(row) -> str:
    return normalize_name(row.surname or "")


def _row_candidate_givens(father_cell: str, mother_cell: str | None, _unused) -> set[str]:
    """The candidate given-name tokens a register row's parent cells carry.

    Attribution token sets only; identity answering stays INV-02 exact
    in the replay, never here.
    """
    givens: set[str] = set()
    for cell in (father_cell, mother_cell):
        if not cell:
            continue
        cell = cell.split(",")[0].strip() if "," in cell else cell
        for token in cell.split():
            norm = normalize_name(token)
            if norm:
                givens.add(norm)
    return givens


# ---------------------------------------------------------------------------
# D090 seed history replay (T01 step 3b)
# ---------------------------------------------------------------------------


def seeds_at_run(
    run: RunLog,
    sidecar: SidecarState,
    subject_given: str,
    subject_surname: str,
    variant_table: VariantTable,
    tmp_root: Path,
    capture_logger: logging.Logger,
) -> tuple[set[tuple[str, str]], list[tuple[str, str, str]]]:
    """The seeds D090's real mechanics would have derived at this run.

    Runs ``crawl._recall_search_subjects`` (the REAL derivation, never a
    harness-side copy) over a SNAPSHOT of the sidecar's raw lines as of
    the run's read time: records whose recorded_at is parseable and
    predate the run's mtime, in file order; records that carry no
    parseable timestamp are included (they cannot be ordered, so the
    conservative history keeps them). The snapshot is written to a
    system-temp path the audit owns; the audited sidecar file itself is
    never touched. The capture logger keeps the derivation's own INFO
    lines (skip reasons carry fact_ids -- name-free digests).
    """
    config = CrawlConfig(
        given_name=subject_given,
        surname=subject_surname,
        output_dir=tmp_root,
    )
    sidecar_path = store_path_for_index(tmp_root / f"{config.export_base_name}_review.json")
    snapshot_lines: list[str] = []
    if sidecar.path.exists():
        with open(sidecar.path, encoding="utf-8") as fh:
            for raw in fh:
                raw = raw.rstrip("\n")
                if not raw:
                    continue
                try:
                    rec = json.loads(raw)
                except json.JSONDecodeError:
                    snapshot_lines.append(raw)
                    continue
                if not isinstance(rec, dict) or not rec.get("fact_id"):
                    snapshot_lines.append(raw)
                    continue
                ts = _parse_iso(rec.get("recorded_at"))
                if ts is None:
                    snapshot_lines.append(raw)
                elif ts <= run.mtime:
                    snapshot_lines.append(raw)
    sidecar_path.parent.mkdir(parents=True, exist_ok=True)
    with open(sidecar_path, "w", encoding="utf-8") as fh:
        for line in snapshot_lines:
            fh.write(line + "\n")

    capture = _CaptureHandler()
    capture_logger.addHandler(capture)
    try:
        seeds, _stats = crawl._recall_search_subjects(config, variant_table, capture_logger)
    finally:
        capture_logger.removeHandler(capture)
    canonical_seeds = set()
    for given, surname in seeds:
        key = person_identity_key(given, surname, variant_table)
        canonical_seeds.add((key.given, key.surname))
    return canonical_seeds, list(capture.records)


@dataclass
class SeedHistory:
    """Per-run seed derivation results, computed once per audit run."""

    by_run: dict[str, tuple[set[tuple[str, str]], list[tuple[str, str, str]]]] = field(default_factory=dict)

    def for_run(self, run: RunLog) -> tuple[set[tuple[str, str]], list[tuple[str, str, str]]]:
        return self.by_run.get(run.path.name, (set(), []))


def replay_seed_history(
    sidecar: SidecarState,
    run_logs: list[RunLog],
    subject_given: str,
    subject_surname: str,
    variant_table: VariantTable,
    tmp_root: Path,
    capture_logger: logging.Logger,
) -> SeedHistory:
    """Seed derivation per run log, once per run (not per person)."""
    history = SeedHistory()
    if not sidecar.path.exists():
        return history
    for run in run_logs:
        if run.seeding_sidecar_name is None:
            # A run with no seeding event: the derivation may still name
            # seedable recalls (the log simply predates the feature or
            # read an empty, pre-filing sidecar) -- replay the snapshot
            # anyway; the per-person trace reads the log's own truth.
            pass
        history.by_run[run.path.name] = seeds_at_run(
            run, sidecar, subject_given, subject_surname, variant_table,
            tmp_root, capture_logger,
        )
    return history


# ---------------------------------------------------------------------------
# The stage trace (T01 step 3) and the verdict cascade
# ---------------------------------------------------------------------------


def _stage(status: str, evidence: list, verdict_candidate: str | None = None) -> dict:
    return {"status": status, "evidence": evidence, "verdict_candidate": verdict_candidate}


def _stage_fired(stage: dict, verdicts: tuple[str, ...]) -> bool:
    candidate = stage.get("verdict_candidate")
    return candidate is not None and candidate in verdicts


def _covering_documents(
    person: AuditPerson,
    export,
    cache_scan: CacheScan,
    cache_dir: Path | None,
    silent_logger: logging.Logger,
) -> tuple[dict[str, str], list[dict]]:
    """The covering documents for one person: stored documents carrying
    their name tokens (the INV-01 free re-read set) plus cached pages
    carrying them (read via cache_store's read side, engine text through
    the real fetch path with a stub carrier). Never a request.
    """
    covering: dict[str, str] = {}
    store_sources: list[dict] = []
    person_tokens = _person_tokens(person)
    for url in export.documents.stored_urls():
        text = export.documents.text(url)
        if text is None:
            continue
        casefolded = text.casefold()
        if person_tokens and all(t in casefolded for t in person_tokens):
            covering[url] = text
            store_sources.append({
                "kind": "store-document-mentions",
                "document": _doc_pointer(url),
                "url": url,
            })
    cache_sources: list[dict] = []
    if cache_scan.dir_exists:
        for key in cache_scan.doc_keys.get(_index_of(person), []):
            entry = read_entry(cache_dir, key)
            if entry is None or not isinstance(entry, dict):
                continue
            url = entry.get("url") or ""
            text = cached_document_text(entry, url, silent_logger)
            if text and all(t in text.casefold() for t in person_tokens):
                covering[url] = text
                cache_sources.append({
                    "kind": "cache-document-mentions",
                    "document": f"cache:{key[:12]}",
                    "url": url,
                })
    return covering, store_sources + cache_sources


def trace_recall_seeding(
    person: AuditPerson,
    run_logs: list[RunLog],
    seed_history: SeedHistory,
    our_sidecar_name: str,
    variant_table: VariantTable,
) -> dict:
    """Stage (b): the recall loop's seeding mechanics read from run logs.

    Replays the D090 seed derivation per run via the REAL code path
    (see seeds_at_run); per-person answers ride the canonical identity
    the D090 dedup keys on (a variant-linked spelling of the same
    identity IS the same seed). Also the never-searched outcomes:
    seeded-but-never-served separates an INV-04 budget stop (deliberate
    policy, an escalation record) from an unattributed never-searched
    run (seed-never-ran).
    """
    if person.live_recorded_at is None:
        return _stage(
            "not-evaluable",
            [{"reason": "the live recall record carries no parseable recorded_at; runs-after-filing cannot be ordered"}],
            None,
        )
    runs_after = [run for run in run_logs if run.mtime > person.live_recorded_at]
    runs_after.sort(key=lambda run: run.mtime)
    if not runs_after:
        return _stage(
            "evaluated",
            [{
                "kind": "runs-after-filing",
                "value": 0,
                "latest-filing": _iso_or_none(person.live_recorded_at),
                "logs": len(run_logs),
                "detail": "no run after this filing exists in this output directory",
            }],
            VERDICT_RECALL_NO_RERUN,
        )
    evidence: list[dict] = [{
        "kind": "runs-after-filing",
        "value": len(runs_after),
        "latest-filing": _iso_or_none(person.live_recorded_at),
        "runs": [run.path.name for run in runs_after],
    }]
    seeded_in: list[str] = []
    skip_reasons: list[dict] = []
    foreign_runs: list[str] = []
    for run in runs_after:
        if run.seeding_sidecar_name is not None and run.seeding_sidecar_name != our_sidecar_name:
            foreign_runs.append(run.path.name)
            evidence.append({
                "kind": "seeding-read-different-sidecar",
                "run": run.path.name,
                "sidecar": run.seeding_sidecar_name,
            })
            continue
        seeds, capture_lines = seed_history.for_run(run)
        if person.key in seeds:
            seeded_in.append(run.path.name)
            evidence.append({"kind": "seeded", "run": run.path.name})
            continue
        # Not seeded in this run: attribute from the derivation's own
        # skip lines (their fact_id appears in the INFO skip reason) or
        # from the log's own truth (no seeding event recorded).
        for rec in capture_lines:
            if any(fact_id in rec[2] for fact_id in person.recall_ids):
                skip_reasons.append({"reason": rec[2], "run": run.path.name})
        if run.seeding_sidecar_name is None and seeds:
            evidence.append({
                "kind": "no-seeding-event-in-log",
                "run": run.path.name,
                "detail": "the D090 replay derives seedable recalls at this run's read time, but the log records no seeding event",
            })
    evidence.extend({"kind": "seed-skip-reason", "reason": r["reason"], "run": r["run"]} for r in skip_reasons)

    if not seeded_in:
        return _stage("evaluated", evidence, VERDICT_SEED_NEVER_RAN)

    # Seeded at least once: did the seeded runs execute the name's search?
    searched_in: list[str] = []
    for run in runs_after:
        seeds, _lines = seed_history.for_run(run)
        if person.key not in seeds:
            continue
        for lineno, display, _tier in run.searching:
            if _name_key_from_display(display, variant_table) == person.key:
                searched_in.append(run.path.name)
                break
    if searched_in:
        evidence.extend({"kind": "seed-searched", "run": name} for name in searched_in)
        return _stage("evaluated", evidence, None)
    # Seeded but never searched. Budget evidence in a seeding run means
    # the run's own budget statement stopped before the seed was served:
    # the INV-04 soft budget's deliberate shape.
    budget_runs = [run.path.name for run in runs_after if run.budget_lines and run.path.name in seeded_in]
    if budget_runs:
        evidence.extend(
            {
                "kind": "budget-stop-before-seed",
                "run": name,
                "detail": "the run's budget statements stop before this seed's search (INV-04 soft budget: deliberate policy)",
            }
            for name in budget_runs
        )
        return _stage("evaluated", evidence, VERDICT_POLICY_TRACED)
    evidence.append({
        "kind": "seeded-but-never-searched",
        "runs": seeded_in,
        "detail": "enqueued as a D090 terminal seed but no log line ever served this identity's search",
    })
    return _stage("evaluated", evidence, VERDICT_SEED_NEVER_RAN)


def search_stage_for(
    person: AuditPerson,
    run_logs: list[RunLog],
    variant_table: VariantTable,
    export,
    by_id: dict[str, ExportPersonView],
) -> dict:
    """Stage (c): was the name ever a searched subject? Log lines matched
    canonically (display name -> identity key, exact normalization), plus
    the export's own seed note when a run wrote it onto the person's
    node."""
    evidence: list[dict] = []
    searched = False
    for run in run_logs:
        for lineno, display, tier in run.searching:
            display_key = _name_key_from_display(display, variant_table)
            if display_key == person.key:
                searched = True
                evidence.append({
                    "kind": "search-line",
                    "pointer": f"{run.path.name}:{lineno}",
                    "tier": tier,
                })
    for person_id, view in sorted(by_id.items()):
        for note in view.notes:
            for recall_id in person.recall_ids:
                if recall_id and recall_id in note and note.startswith(SEED_NOTE_PREFIX):
                    searched = True
                    evidence.append({
                        "kind": "export-seed-note",
                        "person_id": person_id,
                        "recall_id": recall_id,
                        "pointer": f"index:{person_id}",
                    })
    if not run_logs:
        return _stage("evaluated-with-no-run-logs", [{"reason": "no run logs found under the audit directory"}], None)
    return _stage(
        "evaluated",
        evidence or [{"reason": "no search line names this identity in any run log"}],
        None,
    )


def _index_of(person: AuditPerson) -> int:
    """The person's int index, parsed back from their P-key (P3 -> 3)."""
    return int(person.audit_key[1:])


def trace_person(
    person: AuditPerson,
    export,
    by_key,
    by_id,
    run_logs: list[RunLog],
    sidecar: SidecarState,
    cache_scan: CacheScan,
    cache_dir: Path | None,
    run_logs_dir: Path,
    seed_history: SeedHistory,
    our_sidecar_name: str,
    global_stale: str | None,
    variant_table: VariantTable,
    silent_logger: logging.Logger,
    silent_logger_name: str,
) -> None:
    """Stamp stages a..i and assign the ONE verdict: the first stage
    whose evidence explains the miss, walking the fixed stage order."""
    stages = person.stages

    # ---- (a) staleness -------------------------------------------------
    evidence: list[dict] = [
        {"kind": "export-mtime", "value": _iso_or_none(_file_mtime(export.index_path))},
        {
            "kind": "sidecar-last-recorded-at",
            "value": _iso_or_none(
                _sidecar_last_recorded_at(sidecar)
            ),
        },
        {"kind": "runs-after-filing", "value": 0, "detail": "per-person count lives in the recall stage"},
    ]
    if not run_logs:
        evidence.append({"kind": "run-logs", "note": f"no run logs found under {run_logs_dir.name}"})
    for run in run_logs:
        evidence.append({
            "kind": "run-log",
            "pointer": run.path.name,
            "mtime": _iso_or_none(run.mtime),
            "wrote_review_index": run.wrote_review_index,
        })
    if cache_scan.dir_exists:
        evidence.append({
            "kind": "cache-newest-write",
            "value": _iso_or_none(cache_scan.newest_write),
            "entries": cache_scan.entries_seen,
            "corrupt": cache_scan.corrupt_entries,
        })
    else:
        evidence.append({"kind": "cache-newest-write", "note": "cache dir not found; cache comparisons not evaluable"})
    stages["stale"] = _stage("evaluated", evidence, global_stale)

    # ---- (b) recall seeding --------------------------------------------
    stages["recall_seeding"] = trace_recall_seeding(
        person, run_logs, seed_history, our_sidecar_name, variant_table,
    )

    # ---- (c) search ------------------------------------------------------
    stages["search"] = search_stage_for(person, run_logs, variant_table, export, by_id)
    searched_anywhere = any(
        row.get("kind") in ("search-line", "export-seed-note") for row in stages["search"]["evidence"]
    )

    # ---- (d) documents ---------------------------------------------------
    try:
        covering, covering_sources = _covering_documents(
            person, export, cache_scan, cache_dir, silent_logger,
        )
        coverage_status = "evaluated"
    except Exception as exc:  # noqa: BLE001 -- degrade, never swallow the row
        covering, covering_sources = {}, []
        coverage_status = "error"
        covering_sources.append({"kind": "coverage-build-failed", "detail": f"{type(exc).__name__}: {exc}"})
    doc_evidence = list(covering_sources)
    doc_evidence.insert(
        0,
        {
            "kind": "cache-search-entries",
            "count": cache_scan.search_counts.get(_index_of(person), 0),
        },
    )
    doc_verdict = None
    if coverage_status == "evaluated":
        coverage_none = not covering and cache_scan.search_counts.get(_index_of(person), 0) == 0
        if coverage_none:
            if searched_anywhere and "sidecar-recall" in person.sources:
                doc_verdict = VERDICT_SEED_RAN_SEARCHED_BARE
            elif not searched_anywhere and "sidecar-recall" not in person.sources:
                doc_verdict = VERDICT_NO_DOCUMENT
    stages["documents"] = _stage(coverage_status, doc_evidence, doc_verdict)

    # ---- (e) parse / registers withholding, (f) extraction replay,
    # ---- (g) identity, (h) edges, (i) export mechanism --------------------
    try:
        reading = replay_for_person(
            person, covering, export_people_spellings(export), variant_table,
            silent_logger_name,
        )
        withholding = registers_evidence(person, covering)
        replay_ok = True
        replay_error = ""
    except Exception as exc:  # noqa: BLE001 -- the trace degrades per INV-03's shape
        reading_empty: ReplayReading = ReplayReading(
            replayed_docs=[], replayed_anchor_pair_count=0,
            derived_facts=[], derived_edges=[], recorded_marriages=[],
            inv03_notes=[], identity_notes=[], splits=0, content_derived=False,
            captured_lines=[],
        )
        reading = reading_empty
        withholding = []
        replay_ok = False
        replay_error = f"{type(exc).__name__}: {exc}"

    stages["registers"] = _stage(
        "evaluated" if replay_ok else "error",
        [
            {
                "kind": ev["kind"],
                "code": ev.get("code"),
                "document": ev.get("sha1"),
                "row": ev.get("row"),
                "detail": ev.get("detail", ""),
            }
            for ev in withholding
        ] or [{"reason": "no withholding evidence for this person's covering documents"}],
        VERDICT_WITHHELD_ROW if withholding else None,
    )
    stages["extraction_replay"] = _stage(
        "evaluated" if replay_ok else "error",
        [
            {"kind": "replayed-docs", "count": len(reading.replayed_docs)},
            {"kind": "anchor-side-pairs", "count": reading.replayed_anchor_pair_count},
            {"kind": "derived-facts", "count": len(reading.derived_facts)},
            {"kind": "derived-edges", "count": len(reading.derived_edges)},
            {"kind": "recorded-marriages", "count": len(reading.recorded_marriages)},
            {"kind": "inv03-notes", "count": len(reading.inv03_notes)},
        ],
        None,
    )
    stages["identity"] = _stage(
        "evaluated" if replay_ok else "not-evaluable",
        (
            [
                {"kind": "identity-splits", "count": reading.splits},
                *[{"note": note["note"]} for note in reading.identity_notes],
            ]
            or [{"reason": "no INV-02 identity-layer notes in the replayed graph for this identity"}]
        ) if replay_ok else [{"reason": f"replay failed: {replay_error}"}],
        None,
    )

    own_ids = [view.person_id for view in by_key.get(person.key) or []]
    export_rejection_notes = []
    for person_id in own_ids:
        for note in by_id[person_id].notes:
            parsed = parse_warning_note(note, variant_table)
            if parsed is not None and parsed.kind != KIND_IDENTITY_NOTE:
                export_rejection_notes.append({
                    "person_id": person_id,
                    "note": note,
                    "kind": parsed.kind,
                })
    stages["edges"] = _stage(
        "evaluated" if replay_ok else "not-evaluable",
        [
            {"kind": "inv03-note", "source": "replay", "note": n["note"]}
            for n in reading.inv03_notes
        ]
        + [
            {"kind": "inv03-note", "source": "export", "note": n["note"]}
            for n in export_rejection_notes
        ]
        or [{"reason": "no INV-03 rejection notes name or carry this identity in the export or the replay"}],
        VERDICT_EDGE_REJECTED if (reading.inv03_notes or export_rejection_notes) else None,
    )

    has_export_content = any(view.has_content for view in by_key.get(person.key) or [])
    stages["export"] = _stage(
        "evaluated" if replay_ok else "not-evaluable",
        [
            {"kind": "export-node", "person_ids": own_ids, "bare": not has_export_content},
            {"kind": "replay-content-derived", "value": reading.content_derived},
        ],
        (
            VERDICT_EXPORT_MECHANISM
            if reading.content_derived and not has_export_content
            else None
        ),
    )

    # ---- the ONE verdict: first firing stage in the fixed order ---------
    stage_sequence = (
        ("stale", stages["stale"]),
        ("recall_seeding", stages["recall_seeding"]),
        ("documents", stages["documents"]),
        ("registers", stages["registers"]),
        ("edges", stages["edges"]),
        ("export", stages["export"]),
    )
    verdict = None
    for _name, stage in stage_sequence:
        candidate = stage.get("verdict_candidate")
        if candidate is not None:
            verdict = candidate
            break
    if verdict is None:
        verdict = VERDICT_UNCLASSIFIED if not replay_ok else VERDICT_NOT_EXTRACTED
    person.verdict = verdict

    # Loop-integrity reading (T03 item 4 reads this per person).
    if "sidecar-recall" not in person.sources:
        person.loop_reading = "not-applicable (operator addition)"
    else:
        person.loop_reading = _loop_reading(stages)


def _loop_reading(stages: dict[str, dict]) -> str:
    candidate = stages["recall_seeding"].get("verdict_candidate")
    if candidate == VERDICT_RECALL_NO_RERUN:
        return "no-post-filing-run"
    if candidate == VERDICT_SEED_NEVER_RAN:
        return "not-seeded-in-post-filing-runs"
    if candidate == VERDICT_POLICY_TRACED:
        return "seeded-but-never-searched (budget stop)"
    if stages["documents"].get("verdict_candidate") == VERDICT_SEED_RAN_SEARCHED_BARE:
        return "seeded-and-searched (documents stage)"
    seed_searched = any(
        row.get("kind") in ("seed-searched", "export-seed-note", "search-line")
        for row in stages["recall_seeding"]["evidence"] + stages["search"]["evidence"]
    )
    return "seeded-and-searched" if seed_searched else "not-seeded"


def _sidecar_last_recorded_at(sidecar: SidecarState) -> datetime | None:
    last: datetime | None = None
    for ts in sidecar.first_filing_by_id.values():
        parsed = _parse_iso(ts)
        if parsed and (last is None or parsed > last):
            last = parsed
    return last


def export_people_spellings(export) -> list[tuple[tuple[str, str], set[str]]]:
    """Export persons' (spelling, token set) for the anchor-side replay,
    deduped by exact spelling."""
    seen: set[tuple[str, str]] = set()
    out = []
    for person_id in sorted(export.people_by_id):
        entry = export.people_by_id[person_id]
        given = entry.get("primary_given") or ""
        surname = entry.get("primary_surname") or ""
        if not given or not surname or (given, surname) in seen:
            continue
        seen.add((given, surname))
        tokens = {
            normalize_name(t)
            for t in (given, *(entry.get("given_names") or []), *(entry.get("surnames") or [("")] if surname else []))
            if isinstance(t, str) and normalize_name(t)
        }
        tokens.add(normalize_name(surname) or "")
        tokens.discard("")
        out.append(((given, surname), tokens))
    out.sort(key=lambda pair: pair[0])
    return out


# ---------------------------------------------------------------------------
# Orchestration (run_audit), console and report writing
# ---------------------------------------------------------------------------


def run_audit(
    index_path: Path,
    *,
    additions_path: Path = DEFAULT_ADDITIONS,
    cache_dir: Path | None = DEFAULT_CACHE_DIR,
    run_logs_dir: Path | None = None,
    output_dir: Path | None = None,
    write_report: bool = True,
    silent_logger_name: str = "odessa.audit_missing_replay",
) -> dict:
    """Run the whole audit (T01 steps 1-5) and return the report dict.

    ``index_path`` is the ``<base>_review.json`` export to audit; the
    sidecar derives from it via ``store_path_for_index`` (D081
    base-scoped). ``additions_path`` is the operator additions file
    (optional by nature). ``cache_dir`` defaults to ``.odessa_cache``;
    absent, every cache-derived stage stamps not-evaluable. Run logs
    default to the index's own directory (the run's output dir is where
    ``search_log_*.txt`` files live). The report JSON is written under
    ``output_dir`` (default: the index's parent -- next to the export,
    gitignored INV-05 space); ``write_report=False`` returns the report
    without writing anything at all.

    Raises (loudly, like the explorer's loader): a missing/unreadable
    index, a corrupt/future-schema index, and a documents store the
    index names but that is missing.
    """
    index_path = Path(index_path)
    export = load_review_export(index_path)
    sidecar_path = store_path_for_index(index_path)
    sidecar = read_sidecar(sidecar_path)
    run_logs_dir = run_logs_dir if run_logs_dir is not None else index_path.parent
    run_logs = sorted(
        (parse_run_log(path, index_path) for path in sorted(run_logs_dir.glob(SEARCH_LOG_GLOB))),
        key=lambda run: (run.mtime, run.path.name),
    )
    variant_table = load_variant_table()
    by_key, by_id = build_export_views(export)
    subject = export.index.get("subject") or {}
    subject_key = person_identity_key(
        subject.get("given") or "", subject.get("surname") or "", variant_table,
    )
    subject_canonical = (subject_key.given, subject_key.surname)

    persons, notes = derive_persons(sidecar, additions_path, subject_canonical, variant_table)
    # Presence first: exact-key content drops the person (a note);
    # variant spelling becomes their verdict present-under-related-identity.
    dropped: list[dict] = []
    traced: list[AuditPerson] = []
    for person in persons:
        outcome, ev = presence_check(person, by_key, by_id)
        if outcome == "exact-present":
            dropped.append({"filed": person.filed_spellings, "key": person.key, "evidence": ev})
            notes.append({"kind": "already-present", "reason": "present under the exact identity key", **ev})
            continue
        if outcome == "related-identity":
            person.present_under = ev
            person.verdict = VERDICT_PRESENT_UNDER_RELATED_IDENTITY
            traced.append(person)
            continue
        traced.append(person)
    persons = traced
    for index, person in enumerate(persons, start=1):
        person.audit_key = f"P{index}"

    cache_scan = scan_cache(cache_dir, persons)

    # The global staleness verdict (stage (a) fires it per person): the
    # export predates a run that did not regenerate the review index, or
    # cache writes postdate it.
    global_stale = None
    stale_reasons: list[str] = []
    export_mtime = _file_mtime(index_path)
    for run in run_logs:
        if (
            export_mtime is not None
            and run.mtime > export_mtime
            and not run.wrote_review_index
        ):
            global_stale = VERDICT_STALE_EXPORT
            stale_reasons.append(
                f"run log {run.path.name} postdates the export and wrote no review index"
            )
    if (
        cache_scan.dir_exists
        and cache_scan.newest_write is not None
        and export_mtime is not None
        and cache_scan.newest_write > export_mtime
    ):
        global_stale = VERDICT_STALE_EXPORT
        stale_reasons.append("the cache holds writes newer than the export")

    silent_logger = _quiet_logger(silent_logger_name)
    logger = silent_logger
    tmp_root = Path(tempfile.mkdtemp(prefix="odessa_missing_audit_"))
    try:
        seed_history = replay_seed_history(
            sidecar, run_logs,
            subject.get("given") or "", subject.get("surname") or "",
            variant_table, tmp_root, logger,
        )
        for person in persons:
            if person.present_under is not None:
                # The verdict is already the presence answer; stamp the
                # remaining stages so the report still carries the full
                # trace for every person.
                person.stages = {
                    "stale": _stage("not-reached", [], None),
                    "recall_seeding": _stage("not-reached", [], None),
                    "search": _stage("not-reached", [], None),
                    "documents": _stage("not-reached", [], None),
                    "registers": _stage("not-reached", [], None),
                    "extraction_replay": _stage("not-reached", [], None),
                    "identity": _stage("not-reached", [], None),
                    "edges": _stage("not-reached", [], None),
                    "export": _stage("not-reached", [], None),
                }
                continue
            try:
                trace_person(
                    person, export, by_key, by_id, run_logs, sidecar, cache_scan,
                    cache_dir, run_logs_dir, seed_history, sidecar_path.name,
                    global_stale, variant_table, silent_logger, silent_logger_name,
                )
            except Exception as exc:  # noqa: BLE001 -- the trace never silently drops a person
                person.verdict = VERDICT_UNCLASSIFIED
                person.loop_reading = "trace-error"
                person.stages["trace-error"] = {
                    "status": "error",
                    "evidence": [{"reason": f"{type(exc).__name__}: {exc}"}],
                    "verdict_candidate": VERDICT_UNCLASSIFIED,
                }
    finally:
        _cleanup_tmp(tmp_root)

    report = _build_report(
        export=export,
        index_path=index_path,
        sidecar=sidecar,
        run_logs=run_logs,
        cache_scan=cache_scan,
        cache_dir=cache_dir,
        persons=persons,
        notes=notes,
        dropped=dropped,
        stale_reasons=stale_reasons,
        global_stale=global_stale,
        variant_table=variant_table,
    )
    if write_report:
        output_dir = output_dir if output_dir is not None else index_path.parent
        output_dir.mkdir(parents=True, exist_ok=True)
        stem = sidecar_path.name
        stem = stem[: -len("_review_verdicts.jsonl")] if stem.endswith("_review_verdicts.jsonl") else Path(stem).stem
        report_path = output_dir / f"{stem}{REPORT_SUFFIX}"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        report["report_path"] = str(report_path)
    return report


def _cleanup_tmp(tmp_root: Path) -> None:
    import shutil

    shutil.rmtree(tmp_root, ignore_errors=True)


def _build_report(
    *,
    export,
    index_path: Path,
    sidecar: SidecarState,
    run_logs: list[RunLog],
    cache_scan: CacheScan,
    cache_dir: Path | None,
    persons: list[AuditPerson],
    notes: list[dict],
    dropped: list[dict],
    stale_reasons: list[str],
    global_stale: str | None,
    variant_table: VariantTable,
) -> dict:
    """Assemble the report JSON (names/quotes allowed: gitignored space)."""
    counts = Counter(person.verdict for person in persons)
    loop_counts = Counter(person.loop_reading.split(" (")[0] for person in persons if person.loop_reading)
    subject = export.index.get("subject") or {}
    return {
        "schema_version": AUDIT_REPORT_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "index": str(index_path),
        "subject": {"given": subject.get("given"), "surname": subject.get("surname")},
        "sidecar": {
            "path": str(sidecar.path),
            "exists": sidecar.exists,
            "malformed_lines": sidecar.malformed_lines,
            "records_without_fact_id": sidecar.unparsable_records,
            "live_person_recalls": len(sidecar.live_person_recalls),
            "live_fact_recalls": len(sidecar.live_fact_recalls),
        },
        "runtime": {
            "zero_requests_by_construction": True,
            "read_only": True,
            "cache_dir": str(cache_dir) if cache_dir is not None else None,
            "cache_entries_seen": cache_scan.entries_seen,
            "cache_search_entries": cache_scan.search_entries,
            "cache_document_entries": cache_scan.document_entries,
            "cache_corrupt_entries": cache_scan.corrupt_entries,
            "run_logs": [
                {
                    "name": run.path.name,
                    "mtime": _iso_or_none(run.mtime),
                    "wrote_review_index": run.wrote_review_index,
                    "seeding_sidecar": run.seeding_sidecar_name,
                    "search_lines": len(run.searching),
                    "budget_lines": len(run.budget_lines),
                    "refusals": len(run.refusals),
                    "withheld_father_lines": len(run.withheld_father),
                    "finished": run.finished_counts,
                    "error": run.error,
                }
                for run in run_logs
            ],
        },
        "export_counts": {
            "people": len(export.people_by_id),
            "relationships": len(export.index.get("relationships") or []),
            "marriages": len(export.index.get("marriages") or []),
            "documents": len(export.index.get("documents") or []),
        },
        "staleness": {
            "verdict": global_stale,
            "reasons": stale_reasons,
        },
        "persons": [_person_report(person) for person in persons],
        "dropped_present": dropped,
        "notes": notes,
        "counts": {"persons": len(persons), "verdicts": dict(counts), "loop_readings": dict(loop_counts)},
        "verdict_vocabulary": list(VERDICT_ORDER),
    }


def _person_report(person: AuditPerson) -> dict:
    return {
        "audit_key": person.audit_key,
        "filed_given": person.filed_spellings[0][0],
        "filed_surname": person.filed_spellings[0][1],
        "filed_spellings": [list(pair) for pair in person.filed_spellings],
        "canonical_given": person.key[0],
        "canonical_surname": person.key[1],
        "sources": sorted(person.sources),
        "recall_ids": person.recall_ids,
        "first_filed_at": _iso_or_none(person.first_filed_at),
        "live_recorded_at": _iso_or_none(person.live_recorded_at),
        "relation": person.relation,
        "anchor_person_id": person.anchor_person_id,
        "comment": person.comment,
        "verdict": person.verdict,
        "loop_reading": person.loop_reading,
        "present_under": person.present_under,
        "stages": person.stages,
    }


def print_audit_report(report: dict) -> str:
    """The name-free console table (T01 step 4): P-keys, class names,
    evidence pointers and counts only -- never a name, never a log quote.

    Returns the text so tests can assert the name-free guarantee."""
    out: list[str] = []
    counts = report["counts"]["verdicts"]
    out.append("audit: missing-person stage trace (0 network requests by construction; read-only)")
    out.append(f"missing persons listed: {report['counts']['persons']}")
    if report["staleness"]["verdict"]:
        out.append(
            "  staleness: " + "; ".join(report["staleness"]["reasons"])
        )
    note_kinds = Counter(note.get("kind") for note in report["notes"])
    for kind, count in sorted(note_kinds.items()):
        out.append(f"  note: {kind}: {count}")
    out.append("")
    out.append(f"{'key':<5} {'verdict':<30} {'loop':<24} {'logs_search':<11} {'cache_search':<12} {'store_docs':<10} {'replay_facts':<12}")
    for index, person_report in enumerate(report["persons"], start=1):
        stages = person_report["stages"]
        search = stages.get("search", {})
        docs = stages.get("documents", {})
        replay = stages.get("extraction_replay", {})
        cache_search = next(
            (row.get("count", 0) for row in docs.get("evidence", []) if row.get("kind") == "cache-search-entries"),
            0,
        )
        store_docs = sum(
            1 for row in docs.get("evidence", []) if row.get("kind") in ("store-document-mentions", "cache-document-mentions")
        )
        replay_facts = next(
            (row.get("count", 0) for row in replay.get("evidence", []) if row.get("kind") == "derived-facts"),
            0,
        )
        pointers = []
        for row in search.get("evidence", [])[:2]:
            if row.get("pointer"):
                pointers.append(row["pointer"])
        out.append(
            f"{person_report['audit_key']:<5} {person_report['verdict']:<30} "
            f"{(person_report['loop_reading'] or '-')[:24]:<24} "
            f"{'yes' if any(r.get('kind') in ('search-line', 'export-seed-note') for r in search.get('evidence', [])) else 'no':<11} "
            f"{cache_search:<12} {store_docs:<10} {replay_facts:<12} "
            f"{'; '.join(pointers)}"
        )
    out.append("")
    out.append("verdict counts: " + ", ".join(f"{name}={count}" for name, count in sorted(counts.items())))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Verify-present checklist mode (M014/S03 T01): recovered / fix-insufficient
# ---------------------------------------------------------------------------

# The verify report is a distinct file next to the audit's own (both end
# in REPORT_SUFFIX, so any skip logic keyed on that suffix sees both).
VERIFY_REPORT_STEM_SUFFIX = "_presence"
VERDICT_RECOVERED = "recovered"
VERDICT_FIX_INSUFFICIENT = "fix-insufficient"
VERIFY_VERDICT_ORDER = (VERDICT_RECOVERED, VERDICT_FIX_INSUFFICIENT)

# The fixed checklist vocabulary (T01 step 1). Per person: one presence
# verdict plus the three per-entry checks, each pass/fail/not-applicable/
# not-evaluable.
CHECK_INDEX_PRESENT = "index-present"
CHECK_FACTS_CITE_HELD_TEXT = "facts-cite-held-text"
CHECK_LINKED_GEDCOM = "linked-gedcom"
CHECK_FAMILY_GRAPH = "family-graph"
CHECK_VOCABULARY = (
    CHECK_INDEX_PRESENT,
    CHECK_FACTS_CITE_HELD_TEXT,
    CHECK_LINKED_GEDCOM,
    CHECK_FAMILY_GRAPH,
)


def _subject_component_ids(
    export, subject_canonical: tuple[str, str], by_key
) -> tuple[set[str] | None, str]:
    """The subject's connected component, recomputed from the export's own
    relationship entries -- the ``graph.connected_people`` mirror that
    judges ``linked_gedcom`` honesty.

    ``self.g.edges`` is the one edge set both ``relationships()`` and
    ``connected_people`` walk, so the export's relationship person pairs
    reproduce the engine's component faithfully; recorded marriages are
    deliberately NOT edges (``record_marriage`` writes ``_marriages``
    only). Returns (component | None, reason): None when the export
    carries zero or several persons under the subject's canonical key --
    the component root is then ambiguous or absent, so the membership
    sub-check stamps not-evaluable instead of guessing (INV-03's shape:
    an unanswerable check is recorded, never faked).
    """
    candidates = by_key.get(subject_canonical) or []
    if len(candidates) != 1:
        return None, (
            f"{len(candidates)} index persons under the subject's canonical key; "
            "the component root is ambiguous or absent -- membership not evaluable"
        )
    root_id = candidates[0].person_id
    adjacency: dict[str, set[str]] = {}
    for rel in export.index.get("relationships") or []:
        person_a = rel.get("person_a") or ""
        person_b = rel.get("person_b") or ""
        if not person_a or not person_b:
            continue
        adjacency.setdefault(person_a, set()).add(person_b)
        adjacency.setdefault(person_b, set()).add(person_a)
    component: set[str] = {root_id}
    stack = [root_id]
    while stack:
        node = stack.pop()
        for neighbor in sorted(adjacency.get(node, ())):
            if neighbor not in component:
                component.add(neighbor)
                stack.append(neighbor)
    return component, ""


def _check_facts_cite_held_text(export, person_id: str) -> dict:
    """R036 (``_assert_facts_cite_held_text`` semantics): every cited
    ``evidence_text`` is a verbatim substring of the held stored text.

    The same citation-shape rules as the e2e guard, restated over the
    loaded export: person facts plus the person's incident relationship
    and marriage citations; a citation whose store entry is absent or
    unlisted is not asserted (nothing is guessed); only truthy evidence
    text is asserted against ``documents.text(url)``.
    """
    entry = export.people_by_id.get(person_id) or {}
    citations: list[tuple[str, str | None, str | None, str | None]] = []
    for fact in entry.get("facts") or []:
        citations.append((
            "person-fact", fact.get("fact_id"),
            fact.get("document_url"), fact.get("evidence_text"),
        ))
    incident_relationships = 0
    for rel in export.index.get("relationships") or []:
        if person_id in (rel.get("person_a"), rel.get("person_b")):
            incident_relationships += 1
            evidence = rel.get("evidence") if isinstance(rel.get("evidence"), dict) else {}
            citations.append((
                "relationship", rel.get("fact_id"),
                evidence.get("document_url"), evidence.get("evidence_text"),
            ))
    incident_marriages = 0
    for marriage in export.index.get("marriages") or []:
        if person_id in (marriage.get("person_a"), marriage.get("person_b")):
            incident_marriages += 1
            for fact in marriage.get("facts") or []:
                citations.append((
                    "marriage-fact", fact.get("fact_id"),
                    fact.get("document_url"), fact.get("evidence_text"),
                ))
    checked = 0
    violations: list[dict] = []
    for owner, fact_id, url, evidence_text in citations:
        if not isinstance(url, str) or not url:
            continue
        kind = export.documents.kind(url)
        if kind is None or kind == "absent":
            continue  # a citation the store cannot answer: not asserted, never guessed
        checked += 1
        if not evidence_text:
            continue  # "" stays "" -- a visible gap, exported without a citation
        text = export.documents.text(url)
        if text is None:
            violations.append({
                "owner": owner, "fact_id": fact_id, "document_url": url,
                "reason": "stored-document-unreadable",
            })
        elif evidence_text not in text:
            violations.append({
                "owner": owner, "fact_id": fact_id, "document_url": url,
                "reason": "evidence-not-in-stored-text",
            })
    return {
        "status": "fail" if violations else "pass",
        "evidence": {
            "cited-checked": checked,
            "incident_relationships": incident_relationships,
            "incident_marriages": incident_marriages,
            "violations": violations,
            "semantics": (
                "R036 _assert_facts_cite_held_text: cited evidence_text must be a "
                "verbatim substring of the held stored document text; absent or "
                "unlisted store entries are not asserted, never guessed"
            ),
        },
    }


def _check_linked_gedcom(person_entry: dict, component: set[str] | None, stamps_present: bool) -> dict:
    """The linked-GEDCOM stamp check: stamped where the export's records
    support the linked GEDCOM.

    When the fresh export stamps ``linked_gedcom`` at all (the run wrote a
    linked GEDCOM), every person entry -- linked and unlinked alike -- must
    carry a bool stamp; a person whose records put them in the subject's
    connected component (recomputed from the export's own relationship
    entries) must be stamped True, and a True stamp on a person outside
    the component contradicts the exporter's own membership rule. A
    review-only export (no stamps) is honest absence: not-applicable.
    """
    if not stamps_present:
        return {
            "status": "not-applicable",
            "evidence": {
                "reason": (
                    "the export stamps no linked_gedcom key anywhere (a review-only "
                    "run wrote no linked GEDCOM); the field is honestly absent"
                ),
            },
        }
    stamp = person_entry.get("linked_gedcom")
    if not isinstance(stamp, bool):
        return {
            "status": "fail",
            "evidence": {
                "reason": (
                    "the export carries linked-gedcom stamps but this person's entry "
                    "carries no bool stamp"
                ),
            },
        }
    person_id = person_entry.get("id") or ""
    membership = None if component is None else ("member" if person_id in component else "outside")
    if membership == "member" and stamp is False:
        return {
            "status": "fail",
            "evidence": {
                "stamp": stamp, "component": membership,
                "reason": (
                    "the person is in the subject's connected component (recomputed "
                    "from the export's own relationship entries) but stamped "
                    "linked_gedcom false"
                ),
            },
        }
    if membership == "outside" and stamp is True:
        return {
            "status": "fail",
            "evidence": {
                "stamp": stamp, "component": membership,
                "reason": (
                    "stamped linked_gedcom true while outside the recomputed subject "
                    "component (the exporter's membership rule is connected_people)"
                ),
            },
        }
    return {
        "status": "pass",
        "evidence": {"stamp": stamp, "component": membership, "component_evaluable": component is not None},
    }


def _check_family_graph(export, person_entry: dict) -> dict:
    """The family-graph entry check (M007's entry vocabulary): a graph
    file that exists in the store, or the honest no-family-edges reason.

    ``render-failed`` is not the honest absence the reviewer relies on
    (the exporter owes the person a render), an unknown reason is outside
    the M007 vocabulary, and a recorded file that is missing from the
    graphs store is a broken pointer -- all failures. An index without a
    graphs_dir key (pre-M007 shape) stamps not-evaluable.
    """
    graphs_dir_name = export.index.get("graphs_dir")
    if not graphs_dir_name:
        return {
            "status": "not-evaluable",
            "evidence": {"reason": "the index carries no graphs_dir key (pre-M007 export shape)"},
        }
    graph_entry = person_entry.get("graph")
    if not isinstance(graph_entry, dict):
        return {
            "status": "fail",
            "evidence": {
                "reason": "no per-person graph entry: the exporter owes an absence entry (M007 vocabulary)",
            },
        }
    file_name = graph_entry.get("file")
    reason = graph_entry.get("reason")
    if file_name:
        svg_path = export.index_path.parent / graphs_dir_name / file_name
        if svg_path.is_file():
            return {"status": "pass", "evidence": {"file": file_name}}
        return {
            "status": "fail",
            "evidence": {"file": file_name, "reason": "graph file missing from the store"},
        }
    if reason == "no-family-edges":
        return {
            "status": "pass",
            "evidence": {"reason": reason, "how": "the honest no-family-edges absence (M007 entry vocabulary)"},
        }
    if reason == "render-failed":
        return {
            "status": "fail",
            "evidence": {
                "reason": reason,
                "how": "render-failed is not the honest absence; the exporter owes this person's render",
            },
        }
    return {
        "status": "fail",
        "evidence": {
            "reason": reason,
            "how": "graph-entry reason outside the M007 vocabulary (file, no-family-edges, render-failed)",
        },
    }


def _entry_checks(export, person_id: str, component: set[str] | None, stamps_present: bool) -> dict:
    """The three per-entry checks for one matched index person."""
    person_entry = export.people_by_id[person_id]
    return {
        CHECK_FACTS_CITE_HELD_TEXT: _check_facts_cite_held_text(export, person_id),
        CHECK_LINKED_GEDCOM: _check_linked_gedcom(person_entry, component, stamps_present),
        CHECK_FAMILY_GRAPH: _check_family_graph(export, person_entry),
    }


def _verify_person(person: AuditPerson, export, by_key, by_id, component, stamps_present: bool) -> dict:
    """One person's checklist row: presence plus the per-entry checks.

    Bare exact-key nodes stay failures (a searched-but-empty shape is not
    presence); related-identity matches pass presence (recorded alternate
    spellings, never merged -- INV-02) and carry their checks per match,
    recovered when ANY match's checks all land.
    """
    outcome, ev = presence_check(person, by_key, by_id)
    if outcome is None:
        if ev is not None and ev.get("kind") == "export-bare-node":
            presence = {
                "status": "fail", "outcome": "bare-node",
                "person_ids": list(ev.get("person_ids") or []), "evidence": ev,
            }
        else:
            presence = {
                "status": "fail", "outcome": "absent",
                "person_ids": [], "evidence": None,
            }
        return {"presence": presence, "entry_checks": None, "verdict": VERDICT_FIX_INSUFFICIENT}
    if outcome == "exact-present":
        ids = [ev["person_id"]]
    else:
        ids = [match["person_id"] for match in ev["matches"]]
    presence = {"status": "pass", "outcome": outcome, "person_ids": ids, "evidence": ev}
    checks_by_id = {
        person_id: _entry_checks(export, person_id, component, stamps_present)
        for person_id in ids
    }
    recovered = any(
        all(check["status"] != "fail" for check in checks.values())
        for checks in checks_by_id.values()
    )
    return {
        "presence": presence,
        "entry_checks": checks_by_id,
        "verdict": VERDICT_RECOVERED if recovered else VERDICT_FIX_INSUFFICIENT,
    }


def _verify_loop_reading(person: AuditPerson, seeding_stage: dict, search_stage: dict) -> str:
    """The loop-integrity answer for a recalled-still-missing person:
    what the recall loop did or did not do (seed ran or not, searched or
    bare), in the audit's own reading vocabulary.

    Reuses the audit's stages (b) and (c) verbatim (``trace_recall_seeding``
    and ``search_stage_for``): the candidate mapping is the same cascade
    ``_loop_reading`` runs, minus the documents stage the checklist does
    not walk.
    """
    if "sidecar-recall" not in person.sources:
        return "not-applicable (operator addition)"
    status = seeding_stage.get("status")
    candidate = seeding_stage.get("verdict_candidate")
    if status == "not-evaluable":
        return "not-evaluable (the recall record carries no parseable recorded_at)"
    if candidate == VERDICT_RECALL_NO_RERUN:
        return "no-post-filing-run"
    if candidate == VERDICT_SEED_NEVER_RAN:
        return "not-seeded-in-post-filing-runs"
    if candidate == VERDICT_POLICY_TRACED:
        return "seeded-but-never-searched (budget stop)"
    if candidate is None and status == "evaluated":
        return "seeded-and-searched"
    return "not-seeded"


def run_verify_present(
    index_path: Path,
    *,
    additions_path: Path = DEFAULT_ADDITIONS,
    run_logs_dir: Path | None = None,
    output_dir: Path | None = None,
    write_report: bool = True,
) -> dict:
    """The S03/T01 per-person presence-verify checklist over a FRESH export.

    For every named person -- the sidecar's live person-kind recalls plus
    the operator additions file, the FULL named population (unlike the
    audit mode, whose P-keys number only the traced survivors, the
    checklist's P-keys number everyone the additions file and sidecar
    name) -- confirm in the export that the person is present in the
    review index (exact key or recorded alternate spelling; a bare
    exact-key node is not presence), carries facts citing held stored
    text (R036 semantics), is stamped linked_gedcom honestly where the
    export supports the linked GEDCOM, and carries a family-graph file or
    the honest no-family-edges reason (M007's entry vocabulary). The ONE
    verdict per person is ``recovered`` when presence passes and no check
    fails, ``fix-insufficient`` otherwise -- a fix-insufficient person
    stays on the open list, never declared recovered.

    Every recalled still-missing person additionally carries a
    loop-integrity answer (seed ran or not, searched or bare) replayed
    through the audit's own stage-(b)/(c) machinery. Zero network by
    construction (no session exists; the cache is not consulted in this
    mode and the documents store is read from disk), read-only except its
    own report JSON (written next to the export as
    ``<base>_presence_missing_audit.json``), and the console table is
    name-free like the audit's.

    Raises loudly exactly like ``run_audit``: a missing/unreadable index,
    a corrupt/future-schema index, a documents store the index names but
    that is missing.
    """
    index_path = Path(index_path)
    export = load_review_export(index_path)
    sidecar_path = store_path_for_index(index_path)
    sidecar = read_sidecar(sidecar_path)
    run_logs_dir = run_logs_dir if run_logs_dir is not None else index_path.parent
    run_logs = sorted(
        (parse_run_log(path, index_path) for path in sorted(run_logs_dir.glob(SEARCH_LOG_GLOB))),
        key=lambda run: (run.mtime, run.path.name),
    )
    variant_table = load_variant_table()
    by_key, by_id = build_export_views(export)
    subject = export.index.get("subject") or {}
    subject_key = person_identity_key(
        subject.get("given") or "", subject.get("surname") or "", variant_table,
    )
    subject_canonical = (subject_key.given, subject_key.surname)

    persons, notes = derive_persons(sidecar, additions_path, subject_canonical, variant_table)

    stamps_present = any(
        isinstance(entry.get("linked_gedcom"), bool) for entry in export.people_by_id.values()
    )
    component, component_reason = _subject_component_ids(export, subject_canonical, by_key)

    # Staleness is recorded, never hidden (stage (a)'s run-log half; the
    # checklist does not consult the cache, so that half rides out in the
    # re-export runner's own zero-request log assertion).
    export_mtime = _file_mtime(index_path)
    stale_reasons: list[str] = []
    for run in run_logs:
        if (
            export_mtime is not None
            and run.mtime > export_mtime
            and not run.wrote_review_index
        ):
            stale_reasons.append(
                f"run log {run.path.name} postdates the export and wrote no review index"
            )

    results: list[tuple[AuditPerson, dict]] = [
        (person, _verify_person(person, export, by_key, by_id, component, stamps_present))
        for person in persons
    ]

    # Loop-integrity answers for every recalled still-missing person:
    # replayed only when needed (the seed derivation is per run, never
    # per person), through the audit's own read-only machinery.
    still_missing = [
        (person, result) for person, result in results
        if result["verdict"] == VERDICT_FIX_INSUFFICIENT and "sidecar-recall" in person.sources
    ]
    if still_missing:
        silent_logger = _quiet_logger("odessa.audit_missing_replay.verify")
        tmp_root = Path(tempfile.mkdtemp(prefix="odessa_presence_verify_"))
        try:
            seed_history = replay_seed_history(
                sidecar, run_logs,
                subject.get("given") or "", subject.get("surname") or "",
                variant_table, tmp_root, silent_logger,
            )
            for person, result in still_missing:
                seeding = trace_recall_seeding(
                    person, run_logs, seed_history, sidecar_path.name, variant_table,
                )
                search = search_stage_for(person, run_logs, variant_table, export, by_id)
                result["loop_reading"] = _verify_loop_reading(person, seeding, search)
                result["loop_trace"] = {"recall_seeding": seeding, "search": search}
        finally:
            _cleanup_tmp(tmp_root)
    for person, result in results:
        if result["verdict"] == VERDICT_RECOVERED:
            result["loop_reading"] = "not-needed (person present in the fresh export)"
        elif "sidecar-recall" not in person.sources:
            result.setdefault("loop_reading", "not-applicable (operator addition)")
        else:
            result.setdefault("loop_reading", "not-recorded")
        result.setdefault("loop_trace", None)

    report = _build_verify_report(
        export=export,
        index_path=index_path,
        sidecar=sidecar,
        run_logs=run_logs,
        results=results,
        notes=notes,
        stamps_present=stamps_present,
        component=component,
        component_reason=component_reason,
        stale_reasons=stale_reasons,
    )
    if write_report:
        output_dir = output_dir if output_dir is not None else index_path.parent
        output_dir.mkdir(parents=True, exist_ok=True)
        stem = sidecar_path.name
        stem = stem[: -len("_review_verdicts.jsonl")] if stem.endswith("_review_verdicts.jsonl") else Path(stem).stem
        report_path = output_dir / f"{stem}{VERIFY_REPORT_STEM_SUFFIX}{REPORT_SUFFIX}"
        report_path.write_text(
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        report["report_path"] = str(report_path)
    return report


def _verify_person_report(person: AuditPerson, result: dict) -> dict:
    """One result row for the report JSON (names allowed: gitignored space)."""
    entry_checks = result["entry_checks"]
    checks: dict[str, dict] = {CHECK_INDEX_PRESENT: result["presence"]}
    if entry_checks is None:
        for name in CHECK_VOCABULARY[1:]:
            checks[name] = {
                "status": "not-evaluable",
                "evidence": {
                    "reason": "the index-presence check failed; the per-entry checks have no node to check",
                },
            }
    elif len(entry_checks) == 1:
        checks.update(next(iter(entry_checks.values())))
    else:
        # Several related-identity matches: each match carries its own
        # checks; the per-check status passes when ANY match lands (the
        # person is present under each recorded spelling, never merged).
        for name in CHECK_VOCABULARY[1:]:
            per_person = {
                person_id: person_checks[name]
                for person_id, person_checks in entry_checks.items()
            }
            landed = any(check["status"] != "fail" for check in per_person.values())
            checks[name] = {
                "status": "pass" if landed else "fail",
                "per_person": per_person,
            }
    return {
        "audit_key": person.audit_key,
        "filed_given": person.filed_spellings[0][0],
        "filed_surname": person.filed_spellings[0][1],
        "filed_spellings": [list(pair) for pair in person.filed_spellings],
        "canonical_given": person.key[0],
        "canonical_surname": person.key[1],
        "sources": sorted(person.sources),
        "recall_ids": person.recall_ids,
        "live_recorded_at": _iso_or_none(person.live_recorded_at),
        "relation": person.relation,
        "anchor_person_id": person.anchor_person_id,
        "comment": person.comment,
        "checks": checks,
        "verdict": result["verdict"],
        "loop_reading": result["loop_reading"],
        "loop_trace": result["loop_trace"],
    }


def _build_verify_report(
    *,
    export,
    index_path: Path,
    sidecar: SidecarState,
    run_logs: list[RunLog],
    results: list[tuple[AuditPerson, dict]],
    notes: list[dict],
    stamps_present: bool,
    component: set[str] | None,
    component_reason: str,
    stale_reasons: list[str],
) -> dict:
    """Assemble the verify-present report JSON (names allowed: gitignored)."""
    counts = Counter(result["verdict"] for _person, result in results)
    subject = export.index.get("subject") or {}
    return {
        "schema_version": AUDIT_REPORT_SCHEMA_VERSION,
        "mode": "verify-present",
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "index": str(index_path),
        "subject": {"given": subject.get("given"), "surname": subject.get("surname")},
        "sidecar": {
            "path": str(sidecar.path),
            "exists": sidecar.exists,
            "malformed_lines": sidecar.malformed_lines,
            "records_without_fact_id": sidecar.unparsable_records,
            "live_person_recalls": len(sidecar.live_person_recalls),
            "live_fact_recalls": len(sidecar.live_fact_recalls),
        },
        "runtime": {
            "zero_requests_by_construction": True,
            "read_only": True,
            "cache_consulted": False,
            "run_logs": [
                {
                    "name": run.path.name,
                    "mtime": _iso_or_none(run.mtime),
                    "wrote_review_index": run.wrote_review_index,
                    "seeding_sidecar": run.seeding_sidecar_name,
                    "search_lines": len(run.searching),
                    "budget_lines": len(run.budget_lines),
                    "finished": run.finished_counts,
                    "error": run.error,
                }
                for run in run_logs
            ],
        },
        "export_counts": {
            "people": len(export.people_by_id),
            "relationships": len(export.index.get("relationships") or []),
            "marriages": len(export.index.get("marriages") or []),
            "documents": len(export.index.get("documents") or []),
        },
        "staleness": {
            "verdict": VERDICT_STALE_EXPORT if stale_reasons else None,
            "reasons": stale_reasons,
        },
        "linked_gedcom": {
            "stamps_present": stamps_present,
            "component_evaluable": component is not None,
            "component_reason": component_reason or None,
            "component_size": len(component) if component is not None else None,
        },
        "persons": [_verify_person_report(person, result) for person, result in results],
        "notes": notes,
        "counts": {"persons": len(results), "verdicts": dict(counts)},
        "verdict_vocabulary": list(VERIFY_VERDICT_ORDER),
        "check_vocabulary": list(CHECK_VOCABULARY),
    }


def print_verify_report(report: dict) -> str:
    """The verify-present console table -- P-keys, verdicts, check statuses
    and loop readings only: never a name, never a document quote (INV-05).

    Returns the text so tests can assert the name-free guarantee."""
    out: list[str] = []
    counts = report["counts"]["verdicts"]
    linked = report["linked_gedcom"]
    out.append("verify-present: per-person recovery checklist (0 network requests by construction; read-only)")
    out.append(f"named population: {report['counts']['persons']} (sidecar live recalls + additions file)")
    if report["staleness"]["verdict"]:
        out.append("  staleness: " + "; ".join(report["staleness"]["reasons"]))
    out.append(
        "  linked-gedcom: stamps "
        + ("present" if linked["stamps_present"] else "absent (review-only export)")
        + ", subject component "
        + (f"evaluable ({linked['component_size']} people)" if linked["component_evaluable"] else "not evaluable")
    )
    note_kinds = Counter(note.get("kind") for note in report["notes"])
    for kind, count in sorted(note_kinds.items()):
        out.append(f"  note: {kind}: {count}")
    out.append("")
    out.append(
        f"{'key':<5} {'verdict':<16} {'presence':<9} {'facts':<8} {'stamp':<7} "
        f"{'graph':<8} {'loop':<40}"
    )
    for row in report["persons"]:
        checks = row["checks"]

        def _cell(check: dict) -> str:
            status = check.get("status", "")
            if status == "fail":
                violations = len((check.get("evidence") or {}).get("violations") or [])
                return f"FAIL({violations})" if violations else "FAIL"
            if status == "pass":
                return "ok"
            if status == "not-applicable":
                return "n/a"
            if status == "not-evaluable":
                return "n.e."
            return status[:7]

        outcome = (row["checks"][CHECK_INDEX_PRESENT].get("outcome") or "-")[:8]
        out.append(
            f"{row['audit_key']:<5} {row['verdict']:<16} {outcome:<9} "
            f"{_cell(checks[CHECK_FACTS_CITE_HELD_TEXT]):<8} "
            f"{_cell(checks[CHECK_LINKED_GEDCOM]):<7} "
            f"{_cell(checks[CHECK_FAMILY_GRAPH]):<8} "
            f"{(row['loop_reading'] or '-')[:40]:<40}"
        )
    out.append("")
    out.append("verdict counts: " + ", ".join(f"{name}={count}" for name, count in sorted(counts.items())))
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only audit classifying every named missing person at the "
            "pipeline stage that dropped them (M014/S01 T01), or the S03 "
            "per-person presence checklist (--verify-present); zero network "
            "requests by construction; writes only its own report JSON."
        )
    )
    parser.add_argument(
        "--index", type=Path,
        metavar="PATH",
        help="the review export to audit (<base>_review.json); the verdicts sidecar "
             "derives from it via store_path_for_index (<base>_review_verdicts.jsonl)",
    )
    parser.add_argument(
        "--additions", type=Path, default=DEFAULT_ADDITIONS,
        metavar="PATH",
        help="the OPTIONAL operator additions file naming extra missing persons "
             f"(default: {DEFAULT_ADDITIONS}; one person per line as 'Given Surname' "
             "or 'Given<TAB>Surname'; missing file = no additions; read at run time)",
    )
    parser.add_argument(
        "--cache-dir", type=Path, default=DEFAULT_CACHE_DIR,
        metavar="PATH",
        help="the HTTP response cache to read (read-only; default .odessa_cache; "
             "absent dir = cache stages stamp not-evaluable)",
    )
    parser.add_argument(
        "--run-logs-dir", type=Path, default=None,
        metavar="PATH",
        help="directory holding search_log_*.txt run logs (default: the index's own directory)",
    )
    parser.add_argument(
        "--output-dir", type=Path, default=None,
        metavar="PATH",
        help="where the report JSON is written (default: next to the export)",
    )
    parser.add_argument(
        "--self-test", action="store_true",
        help="run the embedded self-test: synthetic fixtures classified end to end "
             "through the real writers; proves the trace and its verdict classes",
    )
    parser.add_argument(
        "--verify-present", action="store_true",
        help="run the S03/T01 per-person presence checklist over the FRESH export "
             "instead of the stage-trace audit: for every named person (sidecar "
             "live recalls + additions file) verify index presence, facts citing "
             "held stored text (R036), linked-gedcom stamp honesty, and the "
             "family-graph entry (file or the honest no-family-edges reason); "
             "recovered/fix-insufficient per person. Not read with --self-test. "
             "The cache is not consulted in this mode (--cache-dir is ignored).",
    )
    args = parser.parse_args(argv)

    if args.self_test:
        # The self-test carries its own embedded fixtures; no index needed.
        # (--index stays required for every audit run, asserted below.)
        return 0 if self_test() else 1
    if args.index is None:
        parser.error("the following arguments are required: --index")

    try:
        if args.verify_present:
            report = run_verify_present(
                args.index,
                additions_path=args.additions,
                run_logs_dir=args.run_logs_dir,
                output_dir=args.output_dir,
            )
        else:
            report = run_audit(
                args.index,
                additions_path=args.additions,
                cache_dir=args.cache_dir,
                run_logs_dir=args.run_logs_dir,
                output_dir=args.output_dir,
            )
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    console = print_verify_report(report) if args.verify_present else print_audit_report(report)
    print(console)
    if report.get("report_path"):
        print(f"report JSON: {report['report_path']}")
    return 0


# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Embedded self-test (T01 step 4; the scan_personal_data.py precedent)
# ---------------------------------------------------------------------------

_SELF_TEST_URL_SHEET = "https://example.invalid/audit_selftest_sheet.txt"
_SELF_TEST_SHEET = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1922\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
)
_SELF_TEST_ROOT = ("Wilhelm", "Gruneberg")
_SEED_NOTE_FORMAT = (
    "Directly searched: a live review missing-person recall ({fact_id}) "
    "in this run's output directory named this person."
)


def _build_scene(
    tmp_root: Path,
    name: str,
    *,
    searched_subjects: list[tuple[str, str]] = (),
    notes_by_spelling: dict[tuple[str, str], list[str]] | None = None,
    alias_surnames: dict[tuple[str, str], list[str]] | None = None,
    linked_ids: object | None = None,
) -> Path:
    """One scene: a real review export built through the real seam (the
    D046 replay over the fixture sheet) plus the engine's own alias merge;
    returns the scene directory.

    ``linked_ids="component"`` stamps the linked-GEDCOM membership with
    the REAL call-path shape: the exported graph's own
    ``connected_people(root)`` (what cli.py hands write_gedcom), so the
    verify-present stamp check has an honest True/False stamp field to
    read; ``None`` keeps every existing scene's review-only shape.
    """
    scene = tmp_root / name
    variant_table = load_variant_table()
    graph = PersonGraph()
    doc_texts: dict[str, str] = {_SELF_TEST_URL_SHEET: _SELF_TEST_SHEET}
    odessa_logger = logging.getLogger("odessa")
    saved_handlers = odessa_logger.handlers[:]
    saved_level = odessa_logger.level
    odessa_logger.handlers = [logging.NullHandler()]
    odessa_logger.setLevel(logging.CRITICAL + 1)
    try:
        root_person = None
        for given, surname in searched_subjects:
            person = graph.get_or_create_person(given, surname, variant_table, 0)
            if root_person is None:
                root_person = person
            for url, text in sorted(doc_texts.items()):
                crawl.process_search_hit(
                    graph, person, given, surname, text, url, 0,
                    config=None, variant_table=variant_table,
                    logger=logging.getLogger("odessa.audit_selftest"), queue=None,
                )
    finally:
        odessa_logger.handlers = saved_handlers
        odessa_logger.setLevel(saved_level)

    for spelling, surnames in (alias_surnames or {}).items():
        alias_person = graph.get_or_create_person(*spelling, variant_table, 0)
        graph.merge_person_attrs(alias_person.id, surnames=list(surnames))
    for spelling, notes in (notes_by_spelling or {}).items():
        noted = graph.get_or_create_person(*spelling, variant_table, 0)
        graph.merge_person_attrs(noted.id, notes=list(notes))

    import odessa_tool.review_export as _review_export

    base = f"{_SELF_TEST_ROOT[1]}_{_SELF_TEST_ROOT[0]}"
    if linked_ids == "component":
        assert root_person is not None, ("linked_ids='component' needs a searched subject")
        linked_ids_arg: object | None = frozenset(graph.connected_people(root_person.id))
    else:
        linked_ids_arg = None
    _review_export.export_review(
        graph, doc_texts, {}, scene / f"{base}_review.json",
        scene / f"{base}_review_documents",
        subject_given=_SELF_TEST_ROOT[0], subject_surname=_SELF_TEST_ROOT[1],
        linked_ids=linked_ids_arg, review_graphs_dir=scene / f"{base}_review_graphs",
        logger=logging.getLogger("odessa.audit_selftest"),
    )
    return scene


def _write_log(scene: Path, lines: list[str], mtime_offset_seconds: float, name: str) -> Path:
    """A hand-shaped run log with a forward/backdated mtime: the trace's
    timestamp comparisons see the fixture's intended history."""
    body = "".join(f"19:45:{12 + i:02d}  INFO     {line}\n" for i, line in enumerate(lines))
    path = scene / name
    path.write_text(body, encoding="utf-8")
    stamp = datetime.now(timezone.utc).timestamp() + mtime_offset_seconds
    os.utime(path, (stamp, stamp))
    return path


def _dir_snapshot(root: Path) -> list:
    return sorted(
        (str(p.relative_to(root)), p.stat().st_size, p.stat().st_mtime_ns)
        for p in root.rglob("*") if p.is_file() and not p.name.endswith(AUDIT_REPORT_SUFFIX)
    )


def self_test() -> bool:
    """Classify EMBEDDED synthetic shapes end to end (T01 step 4).

    Three scenes, each a real review export (built through the real seam)
    plus real-writer sidecar recalls and hand-shaped run logs; asserts
    the distinct verdict classes and the read-only guarantee (the export
    dir byte-identical across the audit; the console table name-free).
    """
    ok = True

    def check(condition: bool, description: str) -> None:
        nonlocal ok
        status = "ok" if condition else "FAIL"
        print(f"  self-test: {status} -- {description}")
        if not condition:
            ok = False

    with tempfile.TemporaryDirectory(prefix="odessa_audit_selftest_") as tmp:
        tmp_root = Path(tmp)
        base = f"{_SELF_TEST_ROOT[1]}_{_SELF_TEST_ROOT[0]}"

        # -------- Scenario A: one run; recalls filed after it
        scene_a = _build_scene(
            tmp_root, "scene_a", searched_subjects=[_SELF_TEST_ROOT],
            alias_surnames={("Anna", "Brauer"): ["Kessler"]},
        )
        index_a = scene_a / f"{base}_review.json"
        _write_log(scene_a, [
            "Starting crawl from Wilhelm Gruneberg (tree search depth 2, 5 generations up, request budget 100)",
            "[depth 0] Searching for Wilhelm Gruneberg (tier: self)",
            "Crawl finished: 3 people, 2 relationships, 4 requests used (4 served from cache).",
            f"Wrote review index: {index_a}",
            "Wrote review documents store: docs (2 stored, 0 snippet, 0 absent)",
            "Wrote review graphs: graphs (3 present, 0 absent, 3 rendered, 0 unchanged)",
        ], -3600.0, "search_log_20261012_103000.txt")
        store = VerdictStore.for_index(index_a)
        index_json = json.loads(index_a.read_text(encoding="utf-8"))
        wife = next(e["id"] for e in index_json["people"] if e["primary_given"] == "Anna")
        store.record_recall_person(given="Heinrich", surname="Gruneberg", comment="fixture: the export already carries them with facts")
        store.record_recall_person(given="Karl", surname="Stumpp", comment="fixture: filed, no run ever since")
        store.record_recall_person(given="Anna", surname="Kessler", comment="fixture: recorded under an alternate spelling")
        store.record_recall_person(given="Heinrich", surname="", comment="fixture one-part")
        store.record_recall_fact(person_id=wife, field="birth_year", value="1901", comment="fixture fact recall")
        store.record_recall_person(given="Wilhelm", surname="Gruneberg", comment="fixture root recall")
        before = _dir_snapshot(scene_a)
        report_a = run_audit(index_a, additions_path=tmp_root / "absent_additions.txt")
        after = _dir_snapshot(scene_a)
        check(before == after, "read-only: the export dir byte-identical across the audit")
        verdicts_a = {p["filed_surname"]: p["verdict"] for p in report_a["persons"]}
        check(verdicts_a.get("Stumpp") == VERDICT_RECALL_NO_RERUN, "recall-no-rerun classifies")
        check(
            verdicts_a.get("Kessler") == VERDICT_PRESENT_UNDER_RELATED_IDENTITY,
            "present-under-related-identity classifies (node read, never merged)",
        )
        kinds = {note.get("kind") for note in report_a["notes"]}
        check("root-anchor-excluded-recall" in kinds, "root-anchored recall reported as a note")
        check("fact-kind-recalls" in kinds, "fact-kind recall reported as a note")
        check(
            any(n.get("kind") == "non-list-bearing-recall" for n in report_a["notes"]),
            "one-part recall reported as a note",
        )
        check(
            any(n.get("kind") == "already-present" for n in report_a["notes"]),
            "exact-present person dropped with a note, never silently",
        )
        console_a = print_audit_report(report_a)
        check(
            all(token not in console_a for token in ("Stumpp", "Gruneberg", "Kessler", "Brauer")),
            "console output name-free",
        )

        # -------- Scenario B: later runs; the loop went looking
        scene_b = _build_scene(tmp_root, "scene_b", searched_subjects=[_SELF_TEST_ROOT])
        index_b = scene_b / f"{base}_review.json"
        _write_log(scene_b, [
            "[depth 0] Searching for Wilhelm Gruneberg (tier: self)",
            "Request budget reached (100); ending crawl with partial results.",
            "Crawl finished: 3 people, 2 relationships, 4 requests used (4 served from cache).",
            f"Wrote review index: {index_b}",
            "Wrote review documents store: docs (2 stored, 0 snippet, 0 absent)",
            "Wrote review graphs: graphs (3 present, 0 absent, 3 rendered, 0 unchanged)",
        ], -7200.0, "search_log_20261012_100000.txt")
        store_b = VerdictStore.for_index(index_b)
        karl_recall = store_b.record_recall_person(
            given="Karl", surname="Stumpp", comment="fixture: seed searched, nothing came back",
        )
        store_b.record_recall_person(
            given="Otto", surname="Rehberg", comment="fixture: budget stopped before the seed",
        )
        foreign_sidecar = tmp_root / "foreign" / "Brenner_Otto_review_verdicts.jsonl"
        foreign_sidecar.parent.mkdir(parents=True, exist_ok=True)
        _write_log(scene_b, [
            f"Recall seeding: 1 live recall(s) in {foreign_sidecar} -> 1 seeded search subject(s) (0 fact-kind skipped, 0 partial-name skipped)",
            "[depth 2] Searching for Otto Brenner (tier: unconnected)",
            "Crawl finished: 2 people, 1 relationships, 3 requests used (3 served from cache).",
        ], 1800.0, "search_log_20261013_090000.txt")
        our_sidecar_path = store_path_for_index(index_b)
        _write_log(scene_b, [
            f"Recall seeding: 2 live recall(s) in {our_sidecar_path} -> 2 seeded search subject(s) (0 fact-kind skipped, 0 partial-name skipped)",
            "[depth 2] Searching for Karl Stumpp (tier: unconnected)",
            "Request budget reached (3); ending crawl with partial results.",
            "Crawl finished: 3 people, 0 relationships, 2 requests used (2 served from cache).",
            f"Wrote review index: {index_b}",
            "Wrote review documents store: docs (1 stored, 0 snippet, 0 absent)",
            "Wrote review graphs: graphs (0 present, 1 absent, 1 rendered, 0 unchanged)",
        ], 3600.0, "search_log_20261013_093000.txt")
        # Run 3's own export: the root + Karl (searched: bare node + seed
        # note); Rehberg never popped (budget stop) so the export lacks them.
        scene_b = _build_scene(
            tmp_root, "scene_b",
            searched_subjects=[_SELF_TEST_ROOT, ("Karl", "Stumpp")],
            notes_by_spelling={("Karl", "Stumpp"): [_SEED_NOTE_FORMAT.format(fact_id=karl_recall["fact_id"])]},
        )
        index_stamp = datetime.now(timezone.utc).timestamp() + 7200
        os.utime(index_b, (index_stamp, index_stamp))
        report_b = run_audit(
            index_b, additions_path=tmp_root / "scene_b_missing_persons.txt",
            cache_dir=tmp_root / "empty_cache",
        )
        (tmp_root / "scene_b_missing_persons.txt").write_text(
            " Heinrich   Falk \n\n# a comment line\n", encoding="utf-8"
        )
        report_b = run_audit(
            index_b, additions_path=tmp_root / "scene_b_missing_persons.txt",
            cache_dir=tmp_root / "empty_cache",
        )
        verdicts_b = {p["filed_surname"]: p["verdict"] for p in report_b["persons"]}
        check(
            verdicts_b.get("Stumpp") == VERDICT_SEED_RAN_SEARCHED_BARE,
            "seed-ran-searched-bare classifies (seeded, searched, no documents)",
        )
        check(
            verdicts_b.get("Rehberg") == VERDICT_POLICY_TRACED,
            "policy-traced-escalation-flag classifies (budget stop before the seed)",
        )
        check(
            verdicts_b.get("Falk") == VERDICT_NO_DOCUMENT,
            "no-document classifies for an additions entry (late addition picked up with no re-plan)",
        )

        # -------- Scenario C: a newer run wrote no review index
        scene_c = _build_scene(tmp_root, "scene_c", searched_subjects=[_SELF_TEST_ROOT])
        index_c = scene_c / f"{base}_review.json"
        _write_log(scene_c, [
            "[depth 0] Searching for Wilhelm Gruneberg (tier: self)",
            "Crawl finished: 3 people, 2 relationships, 4 requests used (4 served from cache).",
            f"Wrote review index: {index_c}",
            "Wrote review documents store: docs (2 stored, 0 snippet, 0 absent)",
            "Wrote review graphs: graphs (3 present, 0 absent, 3 rendered, 0 unchanged)",
        ], -3600.0, "search_log_20261012_103000.txt")
        store_c = VerdictStore.for_index(index_c)
        store_c.record_recall_person(given="Karl", surname="Stumpp", comment="fixture stale case")
        _write_log(scene_c, [
            "[depth 0] Searching for Wilhelm Gruneberg (tier: self)",
            "Crawl finished: 1 people, 0 relationships, 3 requests used (3 served from cache).",
        ], 1800.0, "search_log_20261013_120000.txt")
        report_c = run_audit(index_c, additions_path=tmp_root / "absent_additions.txt")
        verdicts_c = [p["verdict"] for p in report_c["persons"]]
        check(
            verdicts_c == [VERDICT_STALE_EXPORT],
            "stale-export classifies (the export predates a run that wrote no review index)",
        )

        # -------- Scenario D: the S03 verify-present checklist over a clean scene
        scene_d = _build_scene(
            tmp_root, "scene_d", searched_subjects=[_SELF_TEST_ROOT],
            linked_ids="component",
        )
        index_d = scene_d / f"{base}_review.json"
        store_d = VerdictStore.for_index(index_d)
        store_d.record_recall_person(
            given="Heinrich", surname="Gruneberg", comment="fixture: in the export with facts",
        )
        store_d.record_recall_person(
            given="Karl", surname="Stumpp", comment="fixture: absent from the export",
        )
        additions_d = tmp_root / "scene_d_additions.txt"
        additions_d.write_text("Otto Brenner\n", encoding="utf-8")
        before_d = _dir_snapshot(scene_d)
        verify_d = run_verify_present(index_d, additions_path=additions_d)
        after_d = _dir_snapshot(scene_d)
        check(
            before_d == after_d,
            "verify-present read-only: the export dir byte-identical across the checklist run",
        )
        check(
            verify_d["report_path"].endswith("_presence_missing_audit.json"),
            "the verify report is a distinct file next to the audit's own",
        )
        rows_d = {row["filed_surname"]: row for row in verify_d["persons"]}
        check(
            set(rows_d) == {"Gruneberg", "Stumpp", "Brenner"},
            "the checklist population is the full named set (sidecar recalls + additions)",
        )
        check(
            rows_d["Gruneberg"]["verdict"] == VERDICT_RECOVERED
            and rows_d["Gruneberg"]["checks"]["index-present"]["outcome"] == "exact-present",
            "a present-with-facts person is recovered under the exact key",
        )
        check(
            rows_d["Gruneberg"]["checks"]["facts-cite-held-text"]["status"] == "pass"
            and rows_d["Gruneberg"]["checks"]["facts-cite-held-text"]["evidence"]["cited-checked"] > 0,
            "facts cite held stored text (R036 semantics asserted, not vacuous)",
        )
        check(
            rows_d["Gruneberg"]["checks"]["linked-gedcom"]["status"] == "pass"
            and rows_d["Gruneberg"]["checks"]["linked-gedcom"]["evidence"]["stamp"] is True,
            "a component member is stamped linked_gedcom true",
        )
        check(
            rows_d["Gruneberg"]["checks"]["family-graph"]["status"] == "pass"
            and isinstance(rows_d["Gruneberg"]["checks"]["family-graph"]["evidence"].get("file"), str),
            "the family-graph check accepts a file that exists in the store",
        )
        check(
            rows_d["Gruneberg"]["loop_reading"] == "not-needed (person present in the fresh export)",
            "a recovered person carries no loop-integrity answer",
        )
        check(
            rows_d["Stumpp"]["verdict"] == VERDICT_FIX_INSUFFICIENT
            and rows_d["Stumpp"]["checks"]["index-present"]["outcome"] == "absent"
            and rows_d["Stumpp"]["loop_reading"] == "no-post-filing-run",
            "an absent person stays fix-insufficient with the no-post-filing-run reading",
        )
        check(
            rows_d["Brenner"]["verdict"] == VERDICT_FIX_INSUFFICIENT
            and rows_d["Brenner"]["loop_reading"] == "not-applicable (operator addition)"
            and rows_d["Brenner"]["checks"]["linked-gedcom"]["status"] == "not-evaluable",
            "an additions-only miss keeps the operator-addition reading and the honest not-evaluable rows",
        )
        check(
            verify_d["counts"]["verdicts"].get(VERDICT_RECOVERED) == 1
            and verify_d["counts"]["verdicts"].get(VERDICT_FIX_INSUFFICIENT) == 2,
            "the verify counts land per verdict class",
        )
        console_d = print_verify_report(verify_d)
        check(
            all(token not in console_d for token in (
                "Stumpp", "Gruneberg", "Brauer", "Brenner", "Heinrich", "Karl", "Otto",
            )),
            "verify-present console output name-free",
        )

        # -------- Scenario E: the checklist's teeth on a corrupted entry
        scene_e = _build_scene(
            tmp_root, "scene_e", searched_subjects=[_SELF_TEST_ROOT],
            linked_ids="component",
        )
        index_e = scene_e / f"{base}_review.json"
        index_json = json.loads(index_e.read_text(encoding="utf-8"))
        wife = next(e for e in index_json["people"] if e["primary_given"] == "Anna")
        child = next(e for e in index_json["people"] if e["primary_given"] == "Heinrich")
        wife["facts"][0]["evidence_text"] = "fixture: fabricated evidence text"
        wife["graph"] = {"file": None, "reason": "render-failed"}
        child.pop("linked_gedcom")
        index_e.write_text(
            json.dumps(index_json, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        store_e = VerdictStore.for_index(index_e)
        store_e.record_recall_person(
            given="Anna", surname="Brauer", comment="fixture: entry with two corrupted rows",
        )
        store_e.record_recall_person(
            given="Heinrich", surname="Gruneberg", comment="fixture: stamp dropped from the entry",
        )
        verify_e = run_verify_present(index_e, additions_path=tmp_root / "absent_additions.txt")
        rows_e = {row["filed_given"]: row for row in verify_e["persons"]}
        wife_row = rows_e["Anna"]
        check(
            wife_row["verdict"] == VERDICT_FIX_INSUFFICIENT
            and wife_row["checks"]["index-present"]["status"] == "pass",
            "a present person with corrupted rows stays fix-insufficient (presence alone is not recovery)",
        )
        check(
            wife_row["checks"]["facts-cite-held-text"]["status"] == "fail"
            and [
                violation["reason"]
                for violation in wife_row["checks"]["facts-cite-held-text"]["evidence"]["violations"]
            ] == ["evidence-not-in-stored-text"],
            "the R036 check bites on evidence text not held in the stored document",
        )
        check(
            wife_row["checks"]["family-graph"]["status"] == "fail",
            "render-failed is not the honest no-family-edges absence",
        )
        check(
            wife_row["checks"]["linked-gedcom"]["status"] == "pass",
            "the untouched stamp of a corrupted-but-present member still lands",
        )
        child_row = rows_e["Heinrich"]
        check(
            child_row["verdict"] == VERDICT_FIX_INSUFFICIENT
            and child_row["checks"]["linked-gedcom"]["status"] == "fail",
            "a component member without a bool stamp fails the stamp check",
        )
        check(
            child_row["checks"]["facts-cite-held-text"]["status"] == "pass"
            and child_row["checks"]["family-graph"]["status"] == "pass",
            "only the corrupted check fails; the intact rows stay green",
        )

        all_verdicts = {
            *verdicts_a.values(), *verdicts_b.values(), *verdicts_c,
        }
        required = {
            VERDICT_RECALL_NO_RERUN,
            VERDICT_PRESENT_UNDER_RELATED_IDENTITY,
            VERDICT_SEED_RAN_SEARCHED_BARE,
            VERDICT_POLICY_TRACED,
            VERDICT_NO_DOCUMENT,
            VERDICT_STALE_EXPORT,
        }
        missing = required - all_verdicts
        check(not missing, f"the required distinct verdict classes all landed (missing: {sorted(missing)})")
        check(
            sorted(report_a["verdict_vocabulary"]) == sorted(VERDICT_ORDER),
            "the report carries the fixed verdict vocabulary",
        )
    print(
        f"  self-test: {'ok' if ok else 'FAIL'} -- the audit trace classifies its embedded "
        "synthetic fixtures end to end, and verify-present classifies its recovery checklist shapes"
    )
    return ok


if __name__ == "__main__":
    raise SystemExit(main())
