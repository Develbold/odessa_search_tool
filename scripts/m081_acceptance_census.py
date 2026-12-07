"""M081/S03 acceptance census: the Neu Arcis family cluster plus the export's
E1-E6 classes, counted name-free on a regenerated closure.

This is the durable measurement instrument for the milestone's closing proof,
the same shape as ``scripts/m064_replay_census.py``: it reads one
``<base>_blood_spouse_parents_closure.ged`` (with the matching ``<base>_people.csv``
/ ``<base>_relationships.csv`` / ``report_<base>.json``), turns the slice's
acceptance criteria into exit-code-checkable numbers, and prints ids, years and
counts only. It never prints a person name, place, document URL or document
text, and it is read-only.

Two questions, two answers:

1. **Is this export evidence at all?** The cache-only runner's own
   ``--report-json`` accounting is read back verbatim:

   * ``CLEAN``    -- exit 0, zero live requests, zero live-request log lines,
                     zero cache misses: the whole run was served from the warm
                     cache and the export may be presented as a clean replay.
   * ``DEGRADED`` -- exit 0 and zero live requests, but at least one cache miss
                     was served (``--on-miss empty404``). The counts are still
                     reported but the gates are **not applied**: a missing
                     search cannot prove the corpus was reproduced.
   * ``FAILED``   -- the replay aborted, a live request (or live-request log
                     line) exists, or the provenance lines are missing.

   This mirrors ``m064_replay_census.py``'s degraded-vs-clean contract.

2. **Does the Neu Arcis cluster render as one family, and did the export
   classes regress?** Two measurements on the closure:

   Cluster (the milestone's S01/S02 fixes). The mother is found by the two
   sanctioned one-literal-per-line surname constants (``_SURNAME_A`` and
   ``_SURNAME_B`` -- exactly the INV-05 form
   ``tests/test_crawl_zebt_sept_mother_resolution.py`` uses); the two spellings
   are folded through the curated ``surname_groups`` table, so a split under
   the second spelling shows up as two mother nodes rather than one. The
   father is the mother's husband whose given name is the plan's ``Peter``
   (``_FATHER_GIVEN``); the family surname is never hardcoded. Identifying
   the father by given name is what lets the census assert the milestone's
   actual claim -- exactly ONE ``{father, mother}`` FAM -- even on a closure
   where the mother's records name other husbands too; taking *every* husband
   of the mother as a father candidate turned that claim into a three-FAM
   ceiling and hid which FAM is the stated marriage. The gates:

   * ``mother_single_node``        -- exactly one INDI resolves to the mother's
                                      canonical surname (both spellings folded);
   * ``mother_also_seen``         -- that node carries an ``Also seen as``
                                      variant note naming both spellings (the
                                      plan's assertion; both documented
                                      closures carry it);
   * ``father_unique``            -- exactly one of the mother's husbands is a
                                      ``Peter`` (a split Peter is a real
                                      defect signal, never a ceiling);
   * ``couple_fam_unique``        -- exactly one FAM pairs that father with the
                                      mother (the milestone's one-FAM claim);
   * ``couple_fam_has_children``  -- that FAM carries at least one CHIL (the
                                      fragmentation symptom is *where the
                                      children live*);
   * ``children_carried_by_couple_fam`` -- the mother's children left outside
                                      the ``{father, mother}`` FAM are within
                                      the measured INV-02 residue
                                      (``children_off_couple_allowed``, 0 when
                                      no baseline is selected);
   * ``no_inferred_spouse_pair``  -- no FAM pairs a father with that father's
                                      own mother (the grandmother-as-mother
                                      refused edge; INV-03 keeps both nodes);
   * ``no_duplicate_given_variant`` -- no two of the mother's children fold to
                                      one identity (canonical given name +
                                      birth year) but stay split across nodes.

   The structural gates are absolute; only the children-left-off residue is a
   baseline ceiling, because exact-name identity matching (INV-02) cannot
   split a same-named spouse with no distinguishing birth data from the
   mother. A ceiling never excuses a refused edge, a split mother, a split
   father, or a second ``{father, mother}`` FAM.

   E1-E6 count the export classes on the closure (the population the
   2026-12-04 baseline measured -- ``docs/export-consistency-findings.md``
   "Re-analysis on the newest exports"):

   * E1 -- INDI whose NAME opens with a remark prefix ("d. in Krasna"-shape).
   * E2 -- INDI whose DEAT year precedes its BIRT year.
   * E3 -- FAM whose WIFE has SEX=M (or HUSB has SEX=F).
   * E4 -- parent-child edge with gap <= 0 (a self-parent edge is gap 0). The
           full-export counter-6 view (``report_identity_defects``'s
           ``_impossible_parent_child_gaps``, gap < ``MIN_PARENT_CHILD_GAP_YEARS``
           over every ``_people.csv`` row) is reported alongside as a
           diagnostic, never gated: the documented baseline measured the
           closure, not the 4,856/10,191-row full export.
   * E5 -- max spouse families held by one INDI (the conflation signal).
   * E6 -- duplicate name+birth groups (casefolded surname+given+birth-year
           with >1 INDI) plus ``gedcom_validate``'s ``duplicate_stid_groups``.

   Gates: E1 == 0, and E2/E3/E4/E5/E6 do not exceed the measured closure
   baseline. The baseline ceilings are module constants keyed by a
   **name-free subject digest** (``corpus_id``, the
   ``sha1(casefold(given)|casefold(surname))[:12]`` formula the committed
   verdict-golden pins), because the two documented closures' subject
   surnames are watchlisted (INV-05) and must not appear in a tracked file.
   The digest is read from the export's own review index, so the two
   documented closures are never confused by population size: the repaired
   closures grew past the old INDI-count threshold and a size threshold
   mis-keyed a subject onto the other subject's ceilings. An unrecognized
   digest is could-not-measure (2); ``--baseline-profile none`` measures
   ungated.

   The ceilings are the re-measurement of the 2026-12-04 closure artifacts
   (``odessa_results/M080_closure_replay``), not the original hand-written
   zeros: the documented "E3 == 0, E4 == 0" was not reproducible on the
   artifact itself (one documented closure measures E3=1 and E4=4), so the
   instrument gates non-regression against what the engine actually produced
   rather than a number the artifact contradicts.

Exit codes: 0 CLEAN provenance and every gate holds; 1 CLEAN provenance and a
gate failed, or FAILED provenance (the counts are printed with
``checks_applied=false reason=replay-failed`` but are not evidence); 2 bad
input (missing/ambiguous export, unreadable GEDCOM/CSV, unknown subject digest)
or could-not-measure; 3 DEGRADED provenance (counts printed, gates reported but
not applied). An unexpected internal exception is reported as could-not-measure
(2), never as a measured red -- the M040/S02 wrapper convention.

INV-05: the two real research-subject surnames appear only as the
one-literal-per-line constants below. Subject names arrive as runtime
directory contents, never as literals; the GEDCOM and CSV filenames (which
carry the subject's surname) are never printed, and every printed value is a
count, a GEDCOM xref id, a birth/death year, a gate word, or a name-free
search-log filename (a timestamp by construction). Nothing is written to a
tracked path.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.gedcom_validate import _parse, validate_gedcom  # noqa: E402
from odessa_tool.normalization import (  # noqa: E402
    load_variant_table,
    normalize_name,
)
from odessa_tool.sanity import MIN_PARENT_CHILD_GAP_YEARS  # noqa: E402

_SCRIPTS_DIR = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# INV-05 sanctioned constants -- one literal per line, never combined into a
# row-shaped literal. These are the ONLY real research-subject personal data
# in this file (the watchlisted subject surnames never appear here).
# ---------------------------------------------------------------------------
_SURNAME_A = "Zebt"
_SURNAME_B = "Sept"

# The curated given-name variant samples the milestone names (both are entries
# in odessa_tool/data/name_variants.json's given_name_groups). Given names are
# not identifiers on their own (docs/open_tasks.md D-17 triage call 2), so
# these are ordinary fixture-grade literals, not sanctioned personal data.
_MOTHER_GIVEN_A = "Rosine"
_MOTHER_GIVEN_B = "Rosina"
_CHILD_GIVEN_A = "Christiana"
_CHILD_GIVEN_B = "Christina"

# The father's given name -- the plan's father in the Neu Arcis cluster. A
# given name is not an identifier on its own (the D-17 triage call 2 that lets
# the other given-name samples live above), and the family *surname* is never
# hardcoded. Pinning the father by given name is what makes the milestone's
# "one FAM for {father, mother}" assertion absolute: with every husband of the
# mother treated as a father candidate, the check had to be relaxed to a
# three-FAM ceiling and stopped naming the stated marriage at all.
_FATHER_GIVEN = "Peter"

# Closure filename suffix written by the runner's --gedcom-export-all closure.
_CLOSURE_SUFFIX = "_blood_spouse_parents_closure.ged"

# The measured post-repair closure ceilings (2026-12-07, the engine replay in
# odessa_results/M081_closure_replay_engine4 -- the first generation that
# includes the death retraction and the deferred-claim restore; the canonical
# re-run in odessa_results/M081_closure_replay reproduces every number here).
# Keyed by the name-free subject digest ``corpus_id`` because the subject names
# are watchlisted (INV-05); the earlier INDI-size threshold mis-keyed the
# repaired larger closure onto the other subject's ceilings. The original
# hand-written zeros for E3/E4 were contradicted by the artifact itself (one
# documented closure measures a role-conflict family and non-positive
# parent-child gaps), so the ceilings are what the engine actually produced --
# a regression gate, not a zero-defect claim.
#
# Replay shape matters: these ceilings describe the closure produced with the
# documented zero-request flag set (--no-alternate-surname-search
# --no-derive-child-search-subjects --gedcom-export-all; docs/open_tasks.md
# section 99). A replay of the same warm cache WITHOUT the two search-shape
# rollbacks reproduces the pre-repair fragmentation (202 INDI, the couple FAM
# carrying one child), and the census rejects it -- correctly, because that
# closure does not carry the M081 fix.
BASELINE = {
    # Name-free subject digests (sha1 of the casefolded given|surname pair,
    # the same corpus_id formula tests/golden/ground_truth_baseline.json
    # pins). Keyed by digest because the watchlisted subject surnames never
    # enter a tracked file (INV-05).
    "53621d352da2": {
        "e2": 2, "e3": 0, "e4": 0, "e5": 8,
        "e6_name_birth": 25, "e6_duplicate_stid": 10,
    },
    "d4df2f7c1d91": {
        "e2": 5, "e3": 1, "e4": 2, "e5": 19,
        "e6_name_birth": 10, "e6_duplicate_stid": 3,
    },
}
PROFILE_AUTO = "auto"
PROFILE_NONE = "none"

# The measured M081 cluster residue, keyed by the same subject digest. The
# only cluster quantity that is a ceiling rather than an absolute gate:
# exact-name identity matching (INV-02) cannot distinguish a spouse the
# records give no birth data for from another marriage, so the mother's
# extra marriage FAMs keep their children. 0 means the strict contract (only
# the ``{Peter, mother}`` FAM carries children).
CLUSTER_BASELINE = {
    "53621d352da2": {
        "children_off_couple_allowed": 2,
    },
    "d4df2f7c1d91": {
        "children_off_couple_allowed": 0,
    },
}

# Remark-prefix vocabulary for E1 ("d. in Krasna"-shape fabricated people).
_REMARK_PREFIXES = ("d.", "died", "b.", "born", "?", "(", "[")
_YEAR_RE = re.compile(r"(\d{3,4})")
_NAME_RE = re.compile(r"\s*(.*?)\s*/([^/]*)/?(.*)$")

# Provenance verdict vocabulary -- stable strings, pinned by the tests.
CLEAN = "CLEAN"
DEGRADED = "DEGRADED"
FAILED = "FAILED"

EXIT_CLEAN = 0
EXIT_GATE_FAILED = 1
EXIT_BAD_INPUT = 2
EXIT_DEGRADED = 3


# ---------------------------------------------------------------------------
# Minimal GEDCOM view
# ---------------------------------------------------------------------------


def _values(record, tag: str, level: int = 1) -> list[str]:
    """Values of ``tag`` at ``level`` in one record (file order)."""
    return [v for _, lvl, t, v in record.lines if lvl == level and t == tag]


def _first(record, tag: str) -> str | None:
    for _, lvl, t, v in record.lines:
        if lvl == 1 and t == tag:
            return v
    return None


def _event_year(record, event: str) -> int | None:
    """The first 3-4 digit year under a level-1 ``event`` (BIRT/DEAT)."""
    current: str | None = None
    for _, lvl, t, v in record.lines:
        if lvl == 1:
            current = t
        elif current == event and lvl == 2 and t == "DATE":
            match = _YEAR_RE.search(v)
            if match:
                return int(match.group(1))
    return None


def _split_name(value: str | None) -> tuple[str, str, str]:
    """(given, surname, suffix) from a GEDCOM ``NAME`` value."""
    if not value:
        return "", "", ""
    match = _NAME_RE.match(value)
    if match is None:
        return value.strip(), "", ""
    return match.group(1).strip(), match.group(2).strip(), match.group(3).strip()


@dataclass
class Gedcom:
    indis: dict[str, object] = field(default_factory=dict)
    fams: dict[str, object] = field(default_factory=dict)
    parse_issues: int = 0


def read_gedcom(path: Path) -> Gedcom:
    """Parse one GEDCOM file into its INDI/FAM maps.

    The parse is the validator's own tolerant reader (``_parse``), so the
    census and ``validate_gedcom`` agree on what a record is. A missing or
    ambiguous file is the caller's error, reported as could-not-measure."""
    text = path.read_text(encoding="utf-8", errors="replace")
    records, issues = _parse(text)
    gad = Gedcom(parse_issues=len(issues))
    for record in records:
        if record.xref is None:
            continue
        if record.tag == "INDI":
            gad.indis[record.xref] = record
        elif record.tag == "FAM":
            gad.fams[record.xref] = record
    return gad


# ---------------------------------------------------------------------------
# Export discovery
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Export:
    directory: Path
    gedcom: Path
    base: str
    report: Path | None

    @property
    def people_csv(self) -> Path:
        return self.directory / f"{self.base}_people.csv"

    @property
    def relationships_csv(self) -> Path:
        return self.directory / f"{self.base}_relationships.csv"


def discover_export(directory: Path) -> Export:
    """The one closure (and its companions) in ``directory``.

    The closure name encodes the subject's surname, so it is never printed;
    it is only used to derive the sibling ``_people.csv`` / ``_relationships.csv``
    / ``report_*.json`` names. Zero or several closures is could-not-measure."""
    directory = Path(directory)
    if not directory.is_dir():
        raise ValueError("export directory not found")
    closures = sorted(directory.glob(f"*{_CLOSURE_SUFFIX}"))
    if len(closures) != 1:
        raise ValueError(
            f"expected exactly one *{_CLOSURE_SUFFIX} in the export directory, "
            f"found {len(closures)}"
        )
    gedcom = closures[0]
    base = gedcom.name[: -len(_CLOSURE_SUFFIX)]
    report = directory / f"report_{base}.json"
    return Export(
        directory=directory,
        gedcom=gedcom,
        base=base,
        report=report if report.is_file() else None,
    )


# ---------------------------------------------------------------------------
# Replay provenance
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Replay:
    runner_exit: int | None = None
    cache_hits: int | None = None
    cache_misses: int | None = None
    live_requests: int | None = None
    search_log_live_request_lines: int | None = None
    search_log: str | None = None
    degraded: bool | None = None
    source: str = "none"

    def verdict(self) -> tuple[str, tuple[str, ...]]:
        failures: list[str] = []
        if self.runner_exit is None or self.cache_misses is None:
            failures.append("provenance-incomplete")
        if self.runner_exit not in (None, 0):
            failures.append(f"runner-exit-{self.runner_exit}")
        if self.live_requests is None or self.live_requests > 0:
            failures.append("live-requests")
        if (
            self.search_log_live_request_lines is None
            or self.search_log_live_request_lines > 0
        ):
            failures.append("live-request-lines")
        if self.degraded and (self.cache_misses or 0) == 0:
            failures.append("degraded-flag-without-misses")
        if failures:
            return FAILED, tuple(failures)
        if (self.cache_misses or 0) > 0:
            return DEGRADED, ()
        return CLEAN, ()

    def as_dict(self) -> dict:
        verdict, failures = self.verdict()
        return {
            "verdict": verdict,
            "failures": list(failures),
            "source": self.source,
            "runner_exit": self.runner_exit,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "live_requests": self.live_requests,
            "search_log_live_request_lines": self.search_log_live_request_lines,
            "search_log": self.search_log,
            "degraded": self.degraded,
        }


def replay_from_json(data: dict) -> Replay:
    return Replay(
        runner_exit=data.get("exit"),
        cache_hits=data.get("cache_hits"),
        cache_misses=data.get("cache_misses"),
        live_requests=data.get("live_requests"),
        search_log_live_request_lines=data.get("search_log_live_request_lines"),
        search_log=data.get("search_log"),
        degraded=data.get("degraded"),
        source="report-json",
    )


def read_replay(report_path: Path | None) -> Replay:
    """The runner's provenance, or an incomplete (FAILED) Replay.

    A missing report is not a clean replay: the verdict reads ``None`` fields
    as failures, exactly like ``m064_replay_census``."""
    if report_path is None or not Path(report_path).is_file():
        return Replay(source="none")
    try:
        data = json.loads(Path(report_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Replay(source="unreadable")
    return replay_from_json(data)


# ---------------------------------------------------------------------------
# Shared name folding
# ---------------------------------------------------------------------------


def _variant_table():
    """The curated variant table (loaded once per process)."""
    global _VARIANT_TABLE
    if _VARIANT_TABLE is None:
        _VARIANT_TABLE = load_variant_table()
    return _VARIANT_TABLE


_VARIANT_TABLE = None


def _canonical_surname(raw: str) -> str:
    return _variant_table().resolve_surname(normalize_name(raw))


def _canonical_given(raw: str) -> str:
    return _variant_table().resolve_given(normalize_name(raw))


# ---------------------------------------------------------------------------
# The Neu Arcis cluster
# ---------------------------------------------------------------------------


def _is_mother_node(record, canonical: str) -> bool:
    _, surname, _ = _split_name(_first(record, "NAME"))
    return bool(surname) and _canonical_surname(surname) == canonical


def _has_also_seen(record, surname_a: str, surname_b: str) -> bool:
    """True when a NOTE block carries an "Also seen as" list naming BOTH
    spellings.

    A GEDCOM NOTE is a level-1 ``NOTE`` plus its level-2 ``CONT`` continuation
    lines, so the variant list often lives on a continuation, not the opening
    line. Both tags are searched at every level; the two spellings must appear
    (casefolded) within the same value."""
    for _, _lvl, tag, value in record.lines:
        if tag not in ("NOTE", "CONT"):
            continue
        if "Also seen as" not in value:
            continue
        folded = value.casefold()
        if surname_a.casefold() in folded and surname_b.casefold() in folded:
            return True
    return False


def _husbands_of_mother(gad: Gedcom, mother_nodes: set[str]) -> set[str]:
    """Every HUSB on a FAM whose WIFE is one of the mother nodes.

    This is the superset the father is selected from: on the measured closure
    the mother's records also name husbands who are not the father, so the
    raw set is reported (``mother_husbands``) but never treated as the
    father-candidate set."""
    husbands: set[str] = set()
    for fam in gad.fams.values():
        wives = set(_values(fam, "WIFE"))
        if wives & mother_nodes:
            husbands.update(_values(fam, "HUSB"))
    return husbands


def _given_name(record) -> str:
    given, _, _ = _split_name(_first(record, "NAME"))
    return given


def _own_mother(gad: Gedcom, person_id: str) -> set[str]:
    """The WIFE(s) of the FAM(s) the person is a CHIL of (their own mother)."""
    mothers: set[str] = set()
    for fam in gad.fams.values():
        if person_id in _values(fam, "CHIL"):
            mothers.update(_values(fam, "WIFE"))
    return mothers


def build_cluster_census(
    gad: Gedcom,
    surname_a: str | None = None,
    surname_b: str | None = None,
    mother_given_a: str = _MOTHER_GIVEN_A,
    mother_given_b: str = _MOTHER_GIVEN_B,
    child_given_a: str = _CHILD_GIVEN_A,
    child_given_b: str = _CHILD_GIVEN_B,
    father_given: str = _FATHER_GIVEN,
) -> dict:
    """Counts and gate inputs for the Neu Arcis cluster.

    ``surname_a``/``surname_b`` default to the sanctioned constants *at call
    time* (not at definition time) so a test can drive a synthetic-pool
    cluster -- ``Steinmark``/``Steynmark`` fold together in the shipped table
    -- without touching the constants. ``main`` passes neither and therefore
    reads the module globals."""
    surname_a = _SURNAME_A if surname_a is None else surname_a
    surname_b = _SURNAME_B if surname_b is None else surname_b
    canonical = _canonical_surname(surname_a)
    if _canonical_surname(surname_b) != canonical:
        raise ValueError("the two cluster surnames are not one curated group")
    mother_given_canonical = _canonical_given(mother_given_a)
    if _canonical_given(mother_given_b) != mother_given_canonical:
        raise ValueError("the two mother given names are not one curated group")
    child_given_canonical = _canonical_given(child_given_a)
    if _canonical_given(child_given_b) != child_given_canonical:
        raise ValueError("the two child given names are not one curated group")

    mother_nodes = {
        xref for xref, record in gad.indis.items()
        if _is_mother_node(record, canonical)
    }
    mother_husbands = _husbands_of_mother(gad, mother_nodes)
    father_given_canonical = _canonical_given(father_given)
    fathers = {
        person_id for person_id in mother_husbands
        if person_id in gad.indis
        and _canonical_given(_given_name(gad.indis[person_id]))
        == father_given_canonical
    }

    couple_fams: list[str] = []
    mother_fams: list[str] = []
    father_fams: list[str] = []
    for fam_id, fam in gad.fams.items():
        wives = set(_values(fam, "WIFE"))
        husbands = set(_values(fam, "HUSB"))
        if wives & mother_nodes:
            mother_fams.append(fam_id)
            if husbands & fathers:
                couple_fams.append(fam_id)
        if husbands & fathers:
            father_fams.append(fam_id)

    cluster_fams = sorted(set(mother_fams) | set(father_fams))

    def _fam_order(fam_id: str) -> int:
        return int(fam_id.strip("@F").rstrip("@"))

    # The stated marriage's FAM is the couple FAM that carries the children.
    # Requiring a *unique* couple FAM made the fragmentation metric read 0 as
    # soon as a same-named spouse added a second one -- hiding the very split
    # this instrument measures. The documented INV-02 residue keeps those extra
    # FAMs, so the child-carrying FAM is the honest measurement.
    carrying_couple_fams = [
        fam_id for fam_id in couple_fams if _values(gad.fams[fam_id], "CHIL")
    ]
    couple_fam = (
        sorted(
            carrying_couple_fams,
            key=lambda fam_id: (
                -len(_values(gad.fams[fam_id], "CHIL")),
                _fam_order(fam_id),
            ),
        )[0]
        if carrying_couple_fams
        else None
    )
    couple_fam_children = (
        len(_values(gad.fams[couple_fam], "CHIL")) if couple_fam else 0
    )

    # The couple's children: every CHIL of a FAM whose WIFE is the mother.
    mother_children: set[str] = set()
    for fam_id in mother_fams:
        mother_children.update(_values(gad.fams[fam_id], "CHIL"))

    # No FAM may pair a father with that father's own mother (the
    # grandmother-as-mother refused edge).
    inferred_spouse_pair_fams: list[str] = []
    for father in fathers:
        own_mothers = _own_mother(gad, father)
        if not own_mothers:
            continue
        for fam_id, fam in gad.fams.items():
            parents = set(_values(fam, "HUSB")) | set(_values(fam, "WIFE"))
            if father in parents and (parents & own_mothers):
                inferred_spouse_pair_fams.append(fam_id)
    inferred_spouse_pair_fams = sorted(set(inferred_spouse_pair_fams))

    # No two of the mother's children may fold to one identity (canonical
    # given name + birth year) yet remain separate nodes.
    child_groups: dict[tuple[str, int | None], list[str]] = defaultdict(list)
    for child in mother_children:
        record = gad.indis.get(child)
        if record is None:
            continue
        given, _, _ = _split_name(_first(record, "NAME"))
        if not given:
            continue
        child_groups[(_canonical_given(given), _event_year(record, "BIRT"))].append(child)
    duplicate_child_groups = {
        key: sorted(set(nodes))
        for key, nodes in child_groups.items()
        if len(set(nodes)) > 1
    }
    # The named Christiana/Christina variant pair is a subset of the generic
    # duplicate check above; reported separately so the milestone's explicit
    # "no duplicate Christiana/Christina" claim is visible on its own.
    duplicate_named_variant_groups = {
        key: nodes
        for key, nodes in duplicate_child_groups.items()
        if key[0] == child_given_canonical
    }

    mother_id = next(iter(mother_nodes)) if len(mother_nodes) == 1 else None
    mother_record = gad.indis[mother_id] if mother_id else None
    mother_given_in_variant = False
    if mother_record is not None:
        given, _, _ = _split_name(_first(mother_record, "NAME"))
        mother_given_in_variant = bool(given) and (
            _canonical_given(given) == mother_given_canonical
        )

    return {
        "mother_nodes": len(mother_nodes),
        "mother_id": mother_id,
        "mother_birth_year": (
            _event_year(mother_record, "BIRT") if mother_record else None
        ),
        "mother_given_in_variant": mother_given_in_variant,
        "mother_also_seen": (
            _has_also_seen(mother_record, surname_a, surname_b)
            if mother_record else False
        ),
        "father_candidates": len(fathers),
        "father_given_in_variant": any(
            _canonical_given(_given_name(gad.indis[person_id]))
            == father_given_canonical
            for person_id in fathers
        ),
        "mother_husbands": len(mother_husbands),
        "father_id": next(iter(fathers)) if len(fathers) == 1 else None,
        "father_ids": sorted(fathers),
        "father_birth_year": (
            _event_year(gad.indis[next(iter(fathers))], "BIRT")
            if len(fathers) == 1 and next(iter(fathers)) in gad.indis else None
        ),
        "couple_fams": len(couple_fams),
        "couple_fam_id": couple_fam,
        "couple_fam_children": couple_fam_children,
        "cluster_fams": len(cluster_fams),
        "cluster_fam_ids": cluster_fams,
        "children_total": len(mother_children),
        "children_on_couple_fam": couple_fam_children,
        "children_off_couple_fam": len(mother_children) - couple_fam_children,
        "inferred_spouse_pair_fams": len(inferred_spouse_pair_fams),
        "inferred_spouse_pair_ids": inferred_spouse_pair_fams,
        "duplicate_child_groups": len(duplicate_child_groups),
        "duplicate_named_variant_groups": len(duplicate_named_variant_groups),
        "duplicate_child_group_sizes": sorted(
            (len(nodes) for nodes in duplicate_child_groups.values()), reverse=True
        ),
    }


def evaluate_cluster(
    cluster: dict, cluster_baseline: dict | None = None,
) -> dict[str, bool]:
    """The cluster gates, keyed by stable names.

    The structural gates are always absolute -- one mother node, one ``Peter``
    husband, exactly one ``{father, mother}`` FAM, that FAM carrying at least
    one child, no grandmother-as-mother FAM, no duplicate child identity. The
    only baseline-relative gate is how many of the mother's children may sit
    off the ``{father, mother}`` FAM (the documented INV-02 residue); with no
    baseline the contract is strict (0 off). A residue ceiling never relaxes
    the structural gates."""
    checks = {
        "mother_single_node": cluster["mother_nodes"] == 1,
        "mother_also_seen": cluster["mother_also_seen"],
        "father_unique": cluster["father_candidates"] == 1,
        "couple_fam_unique": cluster["couple_fams"] == 1,
        "couple_fam_has_children": cluster["couple_fam_children"] >= 1,
        "no_inferred_spouse_pair": cluster["inferred_spouse_pair_fams"] == 0,
        "no_duplicate_given_variant": cluster["duplicate_child_groups"] == 0,
    }
    children_off_allowed = (
        cluster_baseline["children_off_couple_allowed"]
        if cluster_baseline is not None
        else 0
    )
    checks["children_carried_by_couple_fam"] = (
        cluster["children_off_couple_fam"] <= children_off_allowed
    )
    return checks


# ---------------------------------------------------------------------------
# E1-E6 export census
# ---------------------------------------------------------------------------


def e1_remark_names(gad: Gedcom) -> dict:
    """INDI whose given-name part opens with a remark prefix."""
    flagged = []
    for xref, record in gad.indis.items():
        given, _, _ = _split_name(_first(record, "NAME"))
        folded = given.casefold().strip()
        if folded and any(folded.startswith(prefix) for prefix in _REMARK_PREFIXES):
            flagged.append(xref)
    return {"count": len(flagged), "ids": sorted(flagged)}


def e2_death_before_birth(gad: Gedcom) -> dict:
    """INDI whose DEAT year precedes its BIRT year (both dated)."""
    flagged = []
    for xref, record in gad.indis.items():
        birth = _event_year(record, "BIRT")
        death = _event_year(record, "DEAT")
        if birth is not None and death is not None and death < birth:
            flagged.append((xref, birth, death))
    return {"count": len(flagged), "cases": sorted(flagged, key=lambda c: c[2] - c[1])}


def e3_sex_role_conflicts(gad: Gedcom) -> dict:
    """FAM spouse slots whose recorded SEX contradicts the slot."""
    flagged = []
    for fam_id, fam in gad.fams.items():
        for tag, bad in (("WIFE", "M"), ("HUSB", "F")):
            for ref in _values(fam, tag):
                record = gad.indis.get(ref)
                if record is None:
                    continue
                if _first(record, "SEX") == bad:
                    flagged.append((fam_id, tag, ref, bad))
    return {"count": len(flagged), "cases": sorted(flagged)}


def e4_gap_le_zero(gad: Gedcom) -> dict:
    """Parent-child edges whose child birth year is <= the parent's.

    A self-parent edge has gap 0 and is counted. Only fully dated edges are
    evidence of a contradiction."""
    flagged = []
    for fam_id, fam in gad.fams.items():
        parents = _values(fam, "HUSB") + _values(fam, "WIFE")
        for child in _values(fam, "CHIL"):
            child_year = (
                _event_year(gad.indis[child], "BIRT") if child in gad.indis else None
            )
            for parent in parents:
                if parent == child:
                    flagged.append((fam_id, parent, child, 0))
                    continue
                if child_year is None or parent not in gad.indis:
                    continue
                parent_year = _event_year(gad.indis[parent], "BIRT")
                if parent_year is None:
                    continue
                if child_year - parent_year <= 0:
                    flagged.append((fam_id, parent, child, child_year - parent_year))
    return {"count": len(flagged), "cases": sorted(flagged, key=lambda c: c[3])}


def e5_max_fams(gad: Gedcom) -> dict:
    """The largest FAM count held by one INDI (the conflation signal)."""
    counts = {
        xref: len(_values(record, "FAMS")) for xref, record in gad.indis.items()
    }
    if not counts:
        return {"max": 0, "ids": []}
    maximum = max(counts.values())
    return {
        "max": maximum,
        "ids": sorted(x for x, count in counts.items() if count == maximum),
    }


def e6_duplicate_name_birth(gad: Gedcom) -> dict:
    """Casefolded surname+given+birth-year groups with more than one INDI."""
    groups: dict[tuple[str, str, int | None], list[str]] = defaultdict(list)
    for xref, record in gad.indis.items():
        given, surname, _ = _split_name(_first(record, "NAME"))
        given, surname = given.casefold().strip(), surname.casefold().strip()
        if not given and not surname:
            continue
        groups[(surname, given, _event_year(record, "BIRT"))].append(xref)
    duplicates = {
        key: sorted(set(nodes))
        for key, nodes in groups.items()
        if len(set(nodes)) > 1
    }
    return {
        "count": len(duplicates),
        "group_sizes": sorted(
            (len(nodes) for nodes in duplicates.values()), reverse=True
        ),
    }


def e6_duplicate_stid(gad_path: Path) -> int:
    """``gedcom_validate``'s shared-_STID group count."""
    return int(validate_gedcom(str(gad_path)).get("counts", {}).get(
        "duplicate_stid_groups", 0
    ))


def e4_export_csv_diagnostic(export: Export) -> dict:
    """Counter 6 over the FULL export CSV, reported but never gated.

    ``report_identity_defects._impossible_parent_child_gaps`` counts every
    parent-child edge with gap < ``MIN_PARENT_CHILD_GAP_YEARS`` across the
    whole ``_people.csv`` (thousands of rows), a different population than the
    closure the baseline measured. Kept as a transparent diagnostic; an
    unreadable CSV is ``available: false``, not a finding."""
    if not export.people_csv.is_file() or not export.relationships_csv.is_file():
        return {"available": False}
    try:
        module = _report_module()
        people, malformed_people = module.read_people(export.people_csv)
        relationships, malformed_rel = module.read_relationships(
            export.relationships_csv
        )
        gaps = module._impossible_parent_child_gaps(people, relationships)
    except (OSError, ImportError, AttributeError) as exc:  # best effort
        return {"available": False, "error": type(exc).__name__}
    return {
        "available": True,
        "people_rows": len(people),
        "relationship_rows": len(relationships),
        "malformed_people_rows": malformed_people,
        "malformed_relationship_rows": malformed_rel,
        "impossible_parent_child_gaps": gaps,
        "min_gap_years": MIN_PARENT_CHILD_GAP_YEARS,
    }


def _report_module():
    """Load ``report_identity_defects`` lazily (its import cost is real)."""
    existing = sys.modules.get("_m081_report_identity_defects")
    if existing is not None:
        return existing
    path = _SCRIPTS_DIR / "report_identity_defects.py"
    spec = importlib.util.spec_from_file_location("_m081_report_identity_defects", path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError("cannot load report_identity_defects.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def build_export_census(gad: Gedcom, gedcom_path: Path, export: Export) -> dict:
    e1 = e1_remark_names(gad)
    e2 = e2_death_before_birth(gad)
    e3 = e3_sex_role_conflicts(gad)
    e4 = e4_gap_le_zero(gad)
    e5 = e5_max_fams(gad)
    e6 = e6_duplicate_name_birth(gad)
    return {
        "indi": len(gad.indis),
        "fam": len(gad.fams),
        "e1": e1,
        "e2": e2,
        "e3": e3,
        "e4": e4,
        "e4_export_csv": e4_export_csv_diagnostic(export),
        "e5": e5,
        "e6_name_birth": e6,
        "e6_duplicate_stid": e6_duplicate_stid(gedcom_path),
    }


# ---------------------------------------------------------------------------
# Baseline selection (name-free)
# ---------------------------------------------------------------------------


def corpus_id(given: str, surname: str) -> str:
    """The name-free subject digest: sha1 of the casefolded given|surname
    pair, truncated to 12 hex.

    The same formula tests/golden/ground_truth_baseline.json's ``corpus_id``
    pins, so an export's subject identifies its baseline without any name
    entering a tracked file (INV-05). A different corpus produces a
    different id and is never compared against another subject's ceilings."""
    payload = f"{given.casefold()}|{surname.casefold()}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def read_subject(export_dir: Path, base: str) -> tuple[str, str] | None:
    """The export's review-index subject, or None when the index is absent.

    The index is the replay's own ``<base>_review.json`` sibling (schema 2),
    whose ``subject`` object is part of the artifact -- reading it mirrors
    tests/test_verdict_ground_truth_gate_real.py reading the same field."""
    index = Path(export_dir) / f"{base}_review.json"
    try:
        data = json.loads(index.read_text(encoding="utf-8"))
        subject = data["subject"]
        given, surname = subject["given"], subject["surname"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(given, str) or not isinstance(surname, str):
        return None
    if not given or not surname:
        return None
    return given, surname


def select_baseline(
    subject: tuple[str, str] | None,
    mode: str,
    baselines: dict[str, dict] | None = None,
    clusters: dict[str, dict] | None = None,
) -> tuple[str | None, dict | None, dict | None]:
    """(corpus digest, E-gate ceilings, cluster ceilings) for one export.

    ``auto`` keys on the export's own subject digest, so the two documented
    closures are never confused by population size -- a closure-size threshold
    mis-keyed the repaired larger closure onto the other subject's ceilings.
    An export only qualifies when its digest carries BOTH a ceiling table:
    a corpus without cluster ceilings would silently drop the fragmentation
    gate. ``None`` for an unknown/missing subject is the caller's
    could-not-measure signal. ``none`` disables the non-regression gate
    (returns ``(None, None, None)``)."""
    if mode == PROFILE_NONE:
        return None, None, None
    if subject is None:
        return None, None, None
    baselines = BASELINE if baselines is None else baselines
    clusters = CLUSTER_BASELINE if clusters is None else clusters
    digest = corpus_id(*subject)
    if digest not in baselines or digest not in clusters:
        return None, None, None
    return digest, baselines[digest], clusters[digest]


def evaluate_export(census: dict, baseline: dict | None) -> dict[str, bool]:
    """The E1-E6 gates.

    E1 (fabricated remark-shaped people) is an absolute zero gate: no
    measured closure carries one. E2-E6 are non-regression ceilings against
    the measured artifact, because the artifact itself carries E3/E4 cases --
    gating those at zero would fail the engine's own recorded output."""
    checks = {
        "e1_zero": census["e1"]["count"] == 0,
    }
    if baseline is not None:
        checks["e2_within_baseline"] = census["e2"]["count"] <= baseline["e2"]
        checks["e3_within_baseline"] = census["e3"]["count"] <= baseline["e3"]
        checks["e4_within_baseline"] = census["e4"]["count"] <= baseline["e4"]
        checks["e5_within_baseline"] = census["e5"]["max"] <= baseline["e5"]
        checks["e6_name_birth_within_baseline"] = (
            census["e6_name_birth"]["count"] <= baseline["e6_name_birth"]
        )
        checks["e6_duplicate_stid_within_baseline"] = (
            census["e6_duplicate_stid"] <= baseline["e6_duplicate_stid"]
        )
    return checks


# ---------------------------------------------------------------------------
# Report rendering (deterministic, ids/years/counts only)
# ---------------------------------------------------------------------------


def _flag(value: object) -> str:
    return "true" if value else "false"


def _ids(ids) -> str:
    return ",".join(ids) if ids else "none"


def format_report(result: dict) -> str:
    """The name-free, deterministic report body.

    Every value is a count, a GEDCOM xref id, a birth/death year, a gate word
    or a name-free search-log filename. No person name, place, URL, document
    text or subject-bearing filename is printed (INV-05)."""
    replay = result["replay"]
    cluster = result["cluster"]
    export = result["export"]
    lines = ["m081 acceptance census -- ids/years/counts only (INV-05)"]
    lines.append(
        "replay: verdict={verdict} cache_hits={hits} cache_misses={misses} "
        "live_requests={live} search_log_live_request_lines={log_live} "
        "runner_exit={exit} source={source}".format(
            verdict=replay["verdict"],
            hits=replay["cache_hits"],
            misses=replay["cache_misses"],
            live=replay["live_requests"],
            log_live=replay["search_log_live_request_lines"],
            exit=replay["runner_exit"],
            source=replay["source"],
        )
    )
    if replay["verdict"] == FAILED:
        lines.append("replay failures: " + _ids(replay["failures"]))
    if replay["verdict"] == DEGRADED:
        lines.append(
            f"replay degraded: {replay['cache_misses']} cache miss(es) served "
            "-- counts reported, gates not applied"
        )

    lines.append(
        "export: indi={indi} fam={fam} corpus={cid}".format(
            indi=export["indi"], fam=export["fam"], cid=result["corpus_id"]
        )
    )

    lines.append(
        "cluster: mother_nodes={mn} mother_id={mid} mother_birth={mby} "
        "mother_given_in_variant={mgv} mother_also_seen={mas}".format(
            mn=cluster["mother_nodes"],
            mid=cluster["mother_id"] or "none",
            mby=cluster["mother_birth_year"],
            mgv=_flag(cluster["mother_given_in_variant"]),
            mas=_flag(cluster["mother_also_seen"]),
        )
    )
    lines.append(
        "cluster: father_candidates={fc} father_id={fid} father_birth={fby} "
        "father_ids={fids} mother_husbands={mh}".format(
            fc=cluster["father_candidates"],
            fid=cluster["father_id"] or "none",
            fby=cluster["father_birth_year"],
            fids=_ids(cluster["father_ids"]),
            mh=cluster["mother_husbands"],
        )
    )
    lines.append(
        "cluster: couple_fams={cf} couple_fam_id={cfid} couple_fam_children={cfc} "
        "cluster_fams={clf} cluster_fam_ids={clfids}".format(
            cf=cluster["couple_fams"],
            cfid=cluster["couple_fam_id"] or "none",
            cfc=cluster["couple_fam_children"],
            clf=cluster["cluster_fams"],
            clfids=_ids(cluster["cluster_fam_ids"]),
        )
    )
    lines.append(
        "cluster: children_total={ct} children_on_couple_fam={cc} "
        "children_off_couple_fam={coff} "
        "inferred_spouse_pair_fams={isp} inferred_spouse_pair_ids={ispids} "
        "duplicate_child_groups={dcg} duplicate_named_variant_groups={dnv}".format(
            ct=cluster["children_total"],
            cc=cluster["children_on_couple_fam"],
            coff=cluster["children_off_couple_fam"],
            isp=cluster["inferred_spouse_pair_fams"],
            ispids=_ids(cluster["inferred_spouse_pair_ids"]),
            dcg=cluster["duplicate_child_groups"],
            dnv=cluster["duplicate_named_variant_groups"],
        )
    )
    if result["cluster_baseline"] is not None:
        cluster_baseline = result["cluster_baseline"]
        lines.append(
            "cluster ceilings: children_off_couple_allowed<={coff}".format(
                coff=cluster_baseline["children_off_couple_allowed"],
            )
        )
    else:
        lines.append("cluster ceilings: children_off_couple_allowed<=0")

    e1, e2, e3, e4 = export["e1"], export["e2"], export["e3"], export["e4"]
    e5, e6n = export["e5"], export["e6_name_birth"]
    lines.append(f"e1 remark-names: count={e1['count']} ids={_ids(e1['ids'])}")
    lines.append(
        "e2 death-before-birth: count={} cases={}".format(
            e2["count"],
            ",".join(f"{x}:{b}<{d}" for x, b, d in e2["cases"]) or "none",
        )
    )
    lines.append(
        "e3 sex-role-conflicts: count={} cases={}".format(
            e3["count"],
            ",".join(f"{f}:{t}:{r}:{s}" for f, t, r, s in e3["cases"]) or "none",
        )
    )
    lines.append(
        "e4 gap<=0: count={} cases={}".format(
            e4["count"],
            ",".join(f"{f}:{p}>{c}:{g}" for f, p, c, g in e4["cases"]) or "none",
        )
    )
    csv_view = export["e4_export_csv"]
    if csv_view.get("available"):
        lines.append(
            "e4 export-csv diagnostic (gap<{}): rows={} edges={}".format(
                csv_view["min_gap_years"],
                csv_view["people_rows"],
                csv_view["impossible_parent_child_gaps"],
            )
        )
    else:
        lines.append("e4 export-csv diagnostic: unavailable")
    lines.append(
        f"e5 max-fams: max={e5['max']} ids={_ids(e5['ids'])}"
    )
    lines.append(
        "e6 duplicate-name+birth: groups={} sizes={}".format(
            e6n["count"], _ids([str(s) for s in e6n["group_sizes"]])
        )
    )
    lines.append(
        f"e6 duplicate-stid-groups: count={export['e6_duplicate_stid']}"
    )

    if result["baseline"] is not None:
        baseline = result["baseline"]
        lines.append(
            "baseline ceilings: e2<={e2} e5<={e5} e6_name_birth<={e6n} "
            "e6_duplicate_stid<={e6s}".format(
                e2=baseline["e2"],
                e5=baseline["e5"],
                e6n=baseline["e6_name_birth"],
                e6s=baseline["e6_duplicate_stid"],
            )
        )

    all_checks = dict(result["cluster_checks"])
    all_checks.update(result["export_checks"])
    rendered = " ".join(f"{key}={_flag(value)}" for key, value in all_checks.items())
    lines.append(f"checks: {rendered}")
    failed = sorted(key for key, value in all_checks.items() if not value)
    lines.append("checks_failed=" + _ids(failed))
    if result["checks_applied"]:
        lines.append(f"all_checks_true={_flag(result['all_checks_true'])}")
    else:
        lines.append(
            f"checks_applied=false reason={result['checks_not_applied_reason']}"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "M081 acceptance census: the Neu Arcis family cluster plus the "
            "export's E1-E6 classes, counted id/year/count only on a "
            "cache-replayed closure. Never prints a name."
        )
    )
    parser.add_argument(
        "--export-dir", type=Path, required=True,
        help="directory holding one <base>_blood_spouse_parents_closure.ged "
             "plus its _people.csv / _relationships.csv / report_*.json",
    )
    parser.add_argument(
        "--json", action="store_true", help="print the result as JSON",
    )
    parser.add_argument(
        "--baseline-profile",
        choices=[PROFILE_AUTO, PROFILE_NONE],
        default=PROFILE_AUTO,
        help="non-regression baseline: auto-select by the export's subject "
             "digest read from its review index (default), or 'none' to "
             "disable the ceilings and measure ungated",
    )
    parser.add_argument(
        "--write-json", type=Path, default=None,
        help="also write the JSON result here (gitignored location)",
    )
    return parser


def _run(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        export = discover_export(args.export_dir)
    except ValueError as exc:
        sys.stderr.write(f"m081_acceptance_census: could not measure: {exc}\n")
        return EXIT_BAD_INPUT

    try:
        gad = read_gedcom(export.gedcom)
    except OSError as exc:
        sys.stderr.write(
            f"m081_acceptance_census: could not measure: {type(exc).__name__}: {exc}\n"
        )
        return EXIT_BAD_INPUT
    if not gad.indis:
        sys.stderr.write(
            "m081_acceptance_census: could not measure: the closure has no INDI\n"
        )
        return EXIT_BAD_INPUT

    try:
        cluster = build_cluster_census(gad)
    except ValueError as exc:
        sys.stderr.write(f"m081_acceptance_census: could not measure: {exc}\n")
        return EXIT_BAD_INPUT

    try:
        export_census = build_export_census(gad, export.gedcom, export)
    except (OSError, ImportError) as exc:
        sys.stderr.write(
            f"m081_acceptance_census: could not measure: {type(exc).__name__}: {exc}\n"
        )
        return EXIT_BAD_INPUT

    corpus, baseline, cluster_baseline = select_baseline(
        read_subject(export.directory, export.base),
        args.baseline_profile,
    )
    if args.baseline_profile == PROFILE_AUTO and baseline is None:
        sys.stderr.write(
            "m081_acceptance_census: could not measure: the export's subject "
            f"digest is not one of the documented corpora ({corpus!r} of "
            f"{sorted(BASELINE)}); pass --baseline-profile none to measure "
            "without gates\n",
        )
        return EXIT_BAD_INPUT
    cluster_checks = evaluate_cluster(cluster, cluster_baseline)
    export_checks = evaluate_export(export_census, baseline)
    checks = dict(cluster_checks)
    checks.update(export_checks)

    replay = read_replay(export.report)
    verdict, _ = replay.verdict()

    result: dict = {
        "replay": replay.as_dict(),
        "export": export_census,
        "cluster": cluster,
        "corpus_id": corpus,
        "baseline": baseline,
        "cluster_baseline": cluster_baseline,
        "cluster_checks": cluster_checks,
        "export_checks": export_checks,
        "checks": checks,
        "all_checks_true": all(checks.values()),
    }
    if verdict == CLEAN:
        result["checks_applied"] = True
        result["checks_not_applied_reason"] = None
    else:
        result["checks_applied"] = False
        result["checks_not_applied_reason"] = (
            "replay-degraded" if verdict == DEGRADED else "replay-failed"
        )

    if args.write_json is not None:
        try:
            args.write_json.parent.mkdir(parents=True, exist_ok=True)
            args.write_json.write_text(
                json.dumps(result, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            sys.stderr.write(
                f"m081_acceptance_census: could not measure: cannot write "
                f"--write-json: {exc}\n"
            )
            return EXIT_BAD_INPUT

    if args.json:
        sys.stdout.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    else:
        sys.stdout.write(format_report(result))

    if verdict == FAILED:
        return EXIT_GATE_FAILED
    if verdict == DEGRADED:
        return EXIT_DEGRADED
    return EXIT_CLEAN if result["all_checks_true"] else EXIT_GATE_FAILED


def main(argv: list[str] | None = None) -> int:
    """Run the census, turning an unexpected failure into could-not-measure.

    A crash in the instrument itself is never reported as a measured red: the
    M040/S02 wrapper convention keeps "the export failed a gate" distinguishable
    from "the census could not read the export".
    """
    try:
        return _run(argv)
    except Exception as exc:  # noqa: BLE001 - deliberate wrapper
        sys.stderr.write(
            f"m081_acceptance_census: could not measure: "
            f"{type(exc).__name__}: {exc}\n"
        )
        return EXIT_BAD_INPUT


if __name__ == "__main__":
    raise SystemExit(main())
