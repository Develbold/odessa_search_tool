"""M062/S04 real-corpus emigration census: destination classes and the
``to <Destination>`` birth-place leak check, over a replay's review export.
Read-only, name-free output (INV-05).

The milestone claims that children-row migration remarks ("to Canada",
"nach Caucasus") became first-class emigration facts and stopped leaking
into ``birth_place``. This instrument measures that claim on a replay's own
export instead of asserting it:

* **Destination class distribution.** Every ``emigration_destination``
  statement in the review index is classified through one documented map
  (:data:`DESTINATION_CLASS_MAP`) into the six classes the M062 roadmap
  measured corpus-wide (America 97, Caucasus 14, Canada 12, USA 11,
  Siberia 6, Brazil 5 of ~159 shaped rows) plus an ``unmapped`` bucket for
  destinations the map does not know. Printed per class: statement, person
  and document counts. The raw destination strings are never printed -- an
  unmapped bucket is a count, so a wording the map misses shows up as an
  ``unmapped`` number to triage instead of as a guessed class.

* **The zero-birth-place check.** Every ``birth_place`` value on every
  surface the export offers is scanned for the migration marker
  (``to <Dest>`` / ``nach <Dest>``): the review index's statements and
  derived facts, the people CSV's ``birth_place`` column when present, and
  the GEDCOM's ``2 PLAC`` values when present. The check is
  ``total == 0``; a surface that is absent is reported ``n/a`` and is not
  counted, never silently treated as clean.

* **The replay's own provenance.** Cache hits, cache misses, the sentinel
  session's live-request count and the search log's live-request line count
  come from the cache-only runner's ``--report-json`` payload (or its
  captured stdout), read through the project's existing provenance
  instrument (``scripts/m064_replay_census.py``'s ``Replay``): the verdict
  vocabulary is not re-implemented here. ``CLEAN`` means exit 0, zero live
  requests, zero live-request log lines and zero cache misses. ``DEGRADED``
  means the run completed with at least one cache miss served
  (``--on-miss empty404``). ``FAILED`` means the replay aborted, a live
  request exists, or the provenance is incomplete/unreadable.

**DEGRADED and FAILED print the miss count and suppress every measurement.**
A replay that served misses searched a partial corpus; its destination
distribution would look exactly like a corpus figure while being an artifact
of the missing searches. The slice contract says the degraded run reports its
miss count rather than a plausible number, so ``emigration`` and
``birth_place_leaks`` are reported as suppressed (`null` in ``--json``) and
the operator's documented clean replay is what produces the census in
docs/open_tasks.md. This is deliberate, not an omission: the corpus figure
must never be fabricated.

The ``--expected-total`` comparison (default 159, the roadmap's measured
shape count) is reported, never gated: a replay's population depends on its
subject and request budget, so equality is not a sound gate and a delta is
information for the closeout record, not a defect signal. The roadmap's
distribution per class (:data:`MEASURED_CLASS_DISTRIBUTION`) is printed
beside the measured class counts for the same reason -- a reference for the
closeout comparison, never a gate.

The closeout record that consumes this instrument is
docs/open_tasks.md section 74 (M062/S04).

Usage (the operator's two documented steps -- replay, then census):

  # 1. cache-only replay that writes its own provenance report
  python3 scripts/reexport_cache_only.py --given <given> --surname <surname> \\
      --contact <contact> --output-dir odessa_results/M062_replay \\
      --cache-dir .odessa_cache --max-tree-search-depth 2 \\
      --max-generations 5 --max-requests 5000 \\
      --on-miss empty404 --report-json odessa_results/M062_replay/m062_replay_provenance.json

  # 2. the census over that replay's review export
  python3 scripts/m062_emigration_census.py \\
      --export-dir odessa_results/M062_replay \\
      --replay-json odessa_results/M062_replay/m062_replay_provenance.json

Exit codes: 0 CLEAN and every check held; 1 FAILED provenance, or CLEAN with
a failed check; 2 bad input (unusable/missing review index); 3 DEGRADED
(measurements suppressed, miss count reported).

INV-05: this script embeds no real name. Every printed line is a class name
(a place), a count, a reason string or a search-log filename (a timestamp by
construction). Person names, document URLs, file paths and raw unmapped
destination strings are read but never printed or written.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

_SCRIPTS_DIR = Path(__file__).resolve().parent

# The project's existing replay-provenance instrument (M064/S04): its Replay
# dataclass and report/stdout readers are reused verbatim so this census and
# that one can never disagree about what "clean" means.
_PROVENANCE_SCRIPT = _SCRIPTS_DIR / "m064_replay_census.py"

# Verdict vocabulary mirrors the reused provenance instrument.
CLEAN = "CLEAN"
DEGRADED = "DEGRADED"
FAILED = "FAILED"

EXIT_CLEAN = 0
EXIT_CHECK_FAILED = 1
EXIT_BAD_INPUT = 2
EXIT_DEGRADED = 3

EMIGRATION_FIELD = "emigration_destination"
BIRTH_PLACE_FIELD = "birth_place"

#: The six classes the M062 roadmap measured corpus-wide, in the order the
#: recorded distribution names them (America 97, Caucasus 14, Canada 12,
#: USA 11, Siberia 6, Brazil 5). The class vocabulary is data, not inference:
#: a destination the map does not know lands in ``unmapped`` and is triaged,
#: never guessed into a class.
MEASURED_CLASS_ORDER: tuple[str, ...] = (
    "America",
    "Caucasus",
    "Canada",
    "USA",
    "Siberia",
    "Brazil",
)
UNMAPPED_CLASS = "unmapped"
CLASS_ORDER: tuple[str, ...] = MEASURED_CLASS_ORDER + (UNMAPPED_CLASS,)

#: Written destination wording -> measured class. Keys are compared after
#: :func:`normalize_destination` (whitespace collapsed, casefolded, trailing
#: periods stripped). The map is deliberately explicit and small: S01 kept the
#: destination text unnormalized ("Kaukasus"/"Caucasus" stay as written), so
#: the class distribution needs a reviewed mapping rather than a live guess.
#: Extending it is a conscious diff, exactly like extending a fixture pool.
DESTINATION_CLASS_MAP: dict[str, str] = {
    # America -- the roadmap's largest class (97) and its "South America"
    # spelling (S01's multi-word destination example).
    "america": "America",
    "amerika": "America",
    "north america": "America",
    "nordamerika": "America",
    "south america": "America",
    "sudamerika": "America",
    "suedamerika": "America",
    # USA -- kept distinct from America exactly as the recorded distribution
    # does (97 America + 11 USA).
    "usa": "USA",
    "u.s.a": "USA",
    "u.s": "USA",
    "us": "USA",
    "united states": "USA",
    "united states of america": "USA",
    "vereinigte staaten": "USA",
    "vereinigten staaten": "USA",
    # Canada
    "canada": "Canada",
    "kanada": "Canada",
    # Caucasus -- the legitimate "<Village>, Caucasus" birth places keep that
    # reading; only a stated destination lands here.
    "caucasus": "Caucasus",
    "kaukasus": "Caucasus",
    "kaukasien": "Caucasus",
    # Siberia -- a stated migration destination, never the "d. NN in Siberia"
    # death place (which is a death statement and is not read here).
    "siberia": "Siberia",
    "sibirien": "Siberia",
    "sibiria": "Siberia",
    # Brazil
    "brazil": "Brazil",
    "brasil": "Brazil",
    "brasilien": "Brazil",
}

#: The migration marker a surviving birth place would carry. Word boundaries
#: keep "Toronto" and "Nachod" out; the whole-cell anchor the extractor uses
#: is wrong for this check -- a leaked cell may carry a date prefix
#: ("1855 to Canada"), so the marker is searched anywhere in the value.
_BIRTH_PLACE_LEAK_RE = re.compile(r"\b(?:to|nach)\s+\S", re.IGNORECASE)

_GEDCOM_PLAC_RE = re.compile(r"^\s*2\s+PLAC\s+(.*\S)\s*$")

#: The roadmap's measured per-class distribution over the ~159 shaped corpus
#: rows (America 97, Caucasus 14, Canada 12, USA 11, Siberia 6, Brazil 5).
#: Printed beside the replayed counts as an informational reference, exactly
#: like ``--expected-total``: never gated, because a replay's population
#: depends on its subject and request budget. The six named classes sum to
#: 145; the roadmap's ~159 shaped-row total leaves room for wordings the map
#: does not name, which the census reports as ``unmapped``.
MEASURED_CLASS_DISTRIBUTION: dict[str, int] = {
    "America": 97,
    "Caucasus": 14,
    "Canada": 12,
    "USA": 11,
    "Siberia": 6,
    "Brazil": 5,
}
MEASURED_CLASS_DISTRIBUTION_TOTAL = sum(MEASURED_CLASS_DISTRIBUTION.values())

_DEFAULT_EXPECTED_TOTAL = 159


class CensusInputError(Exception):
    """Unusable or missing input: exit 2, never a measured red."""


# ---------------------------------------------------------------------------
# Sibling script loading (the repository's by-path convention)
# ---------------------------------------------------------------------------


def _load_script(module_name: str, path: Path):
    """Import a sibling script by path, registering it before execution.

    ``m064_replay_census`` declares a dataclass, so it must be in
    ``sys.modules`` while it executes (dataclasses resolves annotations
    through ``sys.modules[cls.__module__]``).
    """
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _provenance_module():
    """The reused M064 provenance instrument (loaded once)."""
    existing = sys.modules.get("_m062_m064_replay_census")
    if existing is not None:
        return existing
    return _load_script("_m062_m064_replay_census", _PROVENANCE_SCRIPT)


# ---------------------------------------------------------------------------
# Review index discovery and loading
# ---------------------------------------------------------------------------


def discover_review_index(export_dir: Path) -> Path:
    """The one ``*_review.json`` under ``export_dir``.

    A replay output directory holds exactly one review index; more than one
    means an earlier run's export is still there, and picking by mtime would
    let a stale file masquerade as this replay's. The refusal names only the
    count (the filenames carry the subject's own name, INV-05).
    """
    matches = sorted(
        path for path in Path(export_dir).glob("*_review.json") if path.is_file()
    )
    if not matches:
        raise CensusInputError(
            f"no *_review.json under the export directory ({len(matches)} found)"
        )
    if len(matches) > 1:
        raise CensusInputError(
            f"expected exactly one *_review.json under the export directory, "
            f"found {len(matches)} -- pass --review-index explicitly"
        )
    return matches[0]


def load_review_index(path: Path) -> dict:
    """Parse a review index, refusing anything that is not one."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CensusInputError(f"cannot read the review index: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("people"), list):
        raise CensusInputError(
            "the review index has no people list -- not a review export"
        )
    return data


# ---------------------------------------------------------------------------
# Destination classification
# ---------------------------------------------------------------------------


def normalize_destination(value: str) -> str:
    """Collapse whitespace, casefold, drop trailing periods.

    Applied to both map keys and stated values so "Amerika." and "amerika"
    classify the same; nothing else is rewritten (S01 keeps the destination
    text unnormalized on the way out).
    """
    return " ".join((value or "").split()).casefold().rstrip(".")


def classify_destination(value: str) -> str:
    """One stated destination -> a measured class, or ``unmapped``."""
    return DESTINATION_CLASS_MAP.get(normalize_destination(value), UNMAPPED_CLASS)


# ---------------------------------------------------------------------------
# The census
# ---------------------------------------------------------------------------


def emigration_census(index: dict) -> dict:
    """Count emigration statements by destination class.

    One statement is one document's claim; a person can carry two conflicting
    claims, so persons and documents are distinct sets rather than statement
    counts. Derived facts are counted separately (the winning value per
    person) so a reader can see statements > facts when documents disagree.
    """
    class_statements: Counter[str] = Counter({name: 0 for name in CLASS_ORDER})
    class_persons: dict[str, set] = defaultdict(set)
    class_documents: dict[str, set] = defaultdict(set)
    persons: set = set()
    documents: set = set()
    distinct_values: set[str] = set()
    undocumented = 0
    winners = 0
    derived_facts = 0
    statements_total = 0

    for person in index.get("people") or []:
        if not isinstance(person, dict):
            continue
        pid = person.get("id")
        for statement in person.get("statements") or []:
            if not isinstance(statement, dict):
                continue
            if statement.get("field") != EMIGRATION_FIELD:
                continue
            statements_total += 1
            if pid is not None:
                persons.add(pid)
            if statement.get("winner"):
                winners += 1
            value = statement.get("value") or ""
            distinct_values.add(normalize_destination(value))
            klass = classify_destination(value)
            class_statements[klass] += 1
            if pid is not None:
                class_persons[klass].add(pid)
            document = statement.get("document_url") or statement.get("document")
            if document:
                documents.add(document)
                class_documents[klass].add(document)
            else:
                undocumented += 1
        for fact in person.get("facts") or []:
            if isinstance(fact, dict) and fact.get("field") == EMIGRATION_FIELD:
                derived_facts += 1

    classes = {
        name: {
            "statements": class_statements[name],
            "persons": len(class_persons[name]),
            "documents": len(class_documents[name]),
        }
        for name in CLASS_ORDER
    }
    return {
        "statements": statements_total,
        "persons": len(persons),
        "documents": len(documents),
        "undocumented_statements": undocumented,
        "winner_statements": winners,
        "derived_facts": derived_facts,
        "distinct_destinations": len(distinct_values),
        "unmapped_statements": classes[UNMAPPED_CLASS]["statements"],
        "classes": classes,
    }


def _is_birth_place_leak(value: object) -> bool:
    return bool(value) and bool(_BIRTH_PLACE_LEAK_RE.search(str(value)))


def _csv_birth_place_count(path: Path) -> dict:
    """Scan a people CSV's ``birth_place`` column; ``measured`` is False when
    the file has no such column (an unmeasurable surface, not clean)."""
    try:
        with Path(path).open(newline="", encoding="utf-8", errors="replace") as handle:
            reader = csv.DictReader(handle)
            fields = reader.fieldnames or []
            if BIRTH_PLACE_FIELD not in fields:
                return {"available": True, "measured": False, "rows": 0, "leaks": 0}
            rows = 0
            leaks = 0
            for row in reader:
                rows += 1
                if _is_birth_place_leak(row.get(BIRTH_PLACE_FIELD)):
                    leaks += 1
    except OSError as exc:
        raise CensusInputError(f"cannot read the people CSV: {exc}") from exc
    return {"available": True, "measured": True, "rows": rows, "leaks": leaks}


def _gedcom_plac_count(path: Path) -> dict:
    """Count ``2 PLAC`` values carrying the migration marker.

    Only PLAC is read: the EMIG ``2 TYPE`` line legitimately says
    "Emigration to <destination>" and the ``2 NOTE`` legitimately quotes the
    verbatim row, so neither is a leak. A birth place that leaked the remark
    is the ``2 PLAC`` value this check exists to find.
    """
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise CensusInputError(f"cannot read the GEDCOM: {exc}") from exc
    plac = 0
    leaks = 0
    for line in text.splitlines():
        match = _GEDCOM_PLAC_RE.match(line)
        if match is None:
            continue
        plac += 1
        if _is_birth_place_leak(match.group(1)):
            leaks += 1
    return {"available": True, "measured": True, "plac_values": plac, "leaks": leaks}


def birth_place_leaks(
    index: dict,
    *,
    people_csv: Path | None = None,
    gedcom: Path | None = None,
) -> dict:
    """The "zero ``to <Destination>`` birth places anywhere" check.

    The review index (statements + derived facts) is always measurable. The
    people CSV and the GEDCOM are measured when the export carries them; an
    absent surface is ``n/a`` and excluded from the total, never counted as
    clean. The same leaked value can be seen on two index surfaces (the
    statement and its derived fact), so the total is a count of sightings --
    the gate is ``total == 0`` either way.
    """
    from_statements = 0
    from_facts = 0
    for person in index.get("people") or []:
        if not isinstance(person, dict):
            continue
        for statement in person.get("statements") or []:
            if (
                isinstance(statement, dict)
                and statement.get("field") == BIRTH_PLACE_FIELD
                and _is_birth_place_leak(statement.get("value"))
            ):
                from_statements += 1
        for fact in person.get("facts") or []:
            if (
                isinstance(fact, dict)
                and fact.get("field") == BIRTH_PLACE_FIELD
                and _is_birth_place_leak(fact.get("value"))
            ):
                from_facts += 1

    csv_block = (
        _csv_birth_place_count(people_csv)
        if people_csv is not None
        else {"available": False, "measured": False, "rows": 0, "leaks": 0}
    )
    gedcom_block = (
        _gedcom_plac_count(gedcom)
        if gedcom is not None
        else {"available": False, "measured": False, "plac_values": 0, "leaks": 0}
    )

    surfaces = {
        "review_statements": from_statements,
        "review_facts": from_facts,
        "people_csv": csv_block["leaks"],
        "gedcom_plac": gedcom_block["leaks"],
    }
    total = sum(surfaces.values())
    return {
        "surfaces": surfaces,
        "total": total,
        "people_csv": csv_block,
        "gedcom_plac": gedcom_block,
        "surfaces_measured": [
            "review",
            *(["people_csv"] if csv_block["measured"] else []),
            *(["gedcom_plac"] if gedcom_block["measured"] else []),
        ],
    }


def index_shape(index: dict) -> dict:
    """Counts describing the export itself (never a name or a path)."""
    return {
        "schema_version": index.get("schema_version"),
        "people": len(index.get("people") or []),
        "documents": len(index.get("documents") or []),
        "relationships": len(index.get("relationships") or []),
        "marriages": len(index.get("marriages") or []),
    }


# ---------------------------------------------------------------------------
# Replay provenance (reused instrument + the producer's own degraded flag)
# ---------------------------------------------------------------------------


def provenance_from_report(payload: dict) -> "Provenance":
    """Build the reused ``Replay`` from the runner's report payload.

    The runner now writes its own ``degraded`` boolean (producer-side truth).
    When it is present and disagrees with the verdict derived from the counts,
    the report is internally inconsistent and cannot be evidence -- the census
    refuses it rather than trusting either half. Older reports without the
    field are read as before.
    """
    module = _provenance_module()
    replay = module.replay_from_json(payload)
    inconsistencies: list[str] = []
    if isinstance(payload.get("degraded"), bool):
        derived_degraded = replay.verdict()[0] == module.DEGRADED
        if payload["degraded"] != derived_degraded:
            inconsistencies.append("degraded-flag-mismatch")
    return Provenance(replay=replay, inconsistencies=tuple(inconsistencies))


def provenance_from_stdout(text: str) -> "Provenance":
    module = _provenance_module()
    return Provenance(replay=module.replay_from_stdout(text))


@dataclass(frozen=True)
class Provenance:
    """The reused Replay plus this census's own consistency verdict."""

    replay: Any
    inconsistencies: tuple[str, ...] = ()

    def verdict(self) -> tuple[str, tuple[str, ...]]:
        module = _provenance_module()
        verdict, failures = self.replay.verdict()
        if self.inconsistencies:
            return module.FAILED, tuple(failures) + self.inconsistencies
        return verdict, tuple(failures)

    def as_dict(self) -> dict:
        payload = dict(self.replay.as_dict())
        verdict, failures = self.verdict()
        payload["verdict"] = verdict
        payload["failures"] = list(failures)
        if self.inconsistencies:
            payload["inconsistencies"] = list(self.inconsistencies)
        return payload


def load_provenance(
    *, report_json: Path | None, report_log: Path | None
) -> Provenance:
    """Read one captured provenance source; no source is a FAILED replay.

    An unreadable file is bad input (exit 2); a readable file whose content
    cannot be parsed as a report is not provenance and stays FAILED.
    """
    if report_json is not None and report_log is not None:
        raise CensusInputError(
            "--replay-json and --replay-log are alternatives; pass one"
        )
    if report_json is not None:
        try:
            payload = json.loads(Path(report_json).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CensusInputError(f"cannot read --replay-json: {exc}") from exc
        if not isinstance(payload, dict):
            raise CensusInputError("--replay-json is not a JSON object")
        return provenance_from_report(payload)
    if report_log is not None:
        try:
            text = Path(report_log).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise CensusInputError(f"cannot read --replay-log: {exc}") from exc
        return provenance_from_stdout(text)
    # No provenance at all: a census of this export is not evidence.
    return Provenance(replay=_provenance_module().Replay(source="none"))


# ---------------------------------------------------------------------------
# Report rendering
# ---------------------------------------------------------------------------


def _signed(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def _flag(value: object) -> str:
    return "true" if value else "false"


def format_report(result: dict) -> str:
    """The name-free, deterministic report body."""
    lines = ["m062 emigration census -- counts only (INV-05)"]
    index = result["index"]
    lines.append(
        "index: schema={schema} people={people} documents={documents} "
        "relationships={relationships}".format(
            schema=index["schema_version"],
            people=index["people"],
            documents=index["documents"],
            relationships=index["relationships"],
        )
    )
    replay = result["replay"]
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

    verdict = replay["verdict"]
    if verdict == FAILED:
        lines.append("replay failures: " + ",".join(replay["failures"]))
    if verdict == DEGRADED:
        lines.append(
            f"replay degraded: {replay['cache_misses']} cache miss(es) served "
            "-- measurements suppressed, never reported as a corpus figure"
        )

    if not result["checks_applied"]:
        lines.append(
            "emigration: suppressed (reason={reason})".format(
                reason=result["checks_not_applied_reason"]
            )
        )
        lines.append("birth_place_leaks: suppressed")
        lines.append(
            "checks: not applied (reason={reason})".format(
                reason=result["checks_not_applied_reason"]
            )
        )
        lines.append("checks_failed=none")
        return "\n".join(lines) + "\n"

    emigration = result["emigration"]
    lines.append(
        "emigration: statements={statements} persons={persons} "
        "documents={documents} derived_facts={facts} "
        "winner_statements={winners} distinct_destinations={distinct} "
        "undocumented_statements={undocumented}".format(
            statements=emigration["statements"],
            persons=emigration["persons"],
            documents=emigration["documents"],
            facts=emigration["derived_facts"],
            winners=emigration["winner_statements"],
            distinct=emigration["distinct_destinations"],
            undocumented=emigration["undocumented_statements"],
        )
    )
    for name in CLASS_ORDER:
        block = emigration["classes"][name]
        label = "unmapped" if name == UNMAPPED_CLASS else name
        lines.append(
            f"emigration class {label}: statements={block['statements']} "
            f"persons={block['persons']} documents={block['documents']}"
        )
    if emigration["statements"] == 0:
        lines.append(
            "warning: a CLEAN export with zero emigration statements -- confirm "
            "the replay covered the measured corpus before recording a zero"
        )

    leaks = result["birth_place_leaks"]
    surfaces = leaks["surfaces"]
    lines.append(
        "birth_place_leaks: review_statements={review_statements} "
        "review_facts={review_facts} people_csv={people_csv} "
        "gedcom_plac={gedcom_plac} total={total}".format(
            review_statements=surfaces["review_statements"],
            review_facts=surfaces["review_facts"],
            people_csv=(
                surfaces["people_csv"]
                if leaks["people_csv"]["measured"] else "n/a"
            ),
            gedcom_plac=(
                surfaces["gedcom_plac"]
                if leaks["gedcom_plac"]["measured"] else "n/a"
            ),
            total=leaks["total"],
        )
    )
    lines.append("birth_place_leaks surfaces: " + ",".join(leaks["surfaces_measured"]))

    expected = result["expected"]
    lines.append(
        "expected_rows: expected={expected} measured={measured} "
        "delta={delta} (informational; the replay's population depends on its "
        "subject and budget)".format(
            expected=expected["expected_total"],
            measured=expected["measured_total"],
            delta=_signed(expected["measured_total"] - expected["expected_total"]),
        )
    )
    reference = expected["class_reference"]
    lines.append(
        "expected_class_reference: "
        + " ".join(f"{name}={reference[name]}" for name in MEASURED_CLASS_ORDER)
        + " named_total={total} (the roadmap's ~{shaped} shaped rows; the "
        "residual lands in unmapped; informational, never gated)".format(
            total=expected["class_reference_total"],
            shaped=expected["expected_total"],
        )
    )
    lines.append(
        "class_delta_vs_reference: "
        + " ".join(
            f"{name}={_signed(emigration['classes'][name]['statements'] - reference[name])}"
            for name in MEASURED_CLASS_ORDER
        )
        + " unmapped={unmapped} (informational)".format(
            unmapped=emigration["classes"][UNMAPPED_CLASS]["statements"]
        )
    )
    checks = " ".join(
        f"{key}={_flag(value)}" for key, value in result["checks"].items()
    )
    lines.append(f"checks: {checks}")
    failed = sorted(key for key, value in result["checks"].items() if not value)
    lines.append("checks_failed=" + (",".join(failed) if failed else "none"))
    lines.append(f"all_checks_true={_flag(result['all_checks_true'])}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _resolve_side_paths(
    index_path: Path, args: argparse.Namespace
) -> tuple[Path | None, Path | None]:
    """The people CSV and GEDCOM belonging to the index's export.

    The crawl writes ``<base>_review.json``, ``<base>_people.csv`` and
    ``<base>.ged`` as one set, so the stem derives each default. Explicit
    flags win; a missing default is ``None`` (reported n/a, never counted).
    """
    stem = index_path.name[: -len("_review.json")]
    if args.people_csv is not None:
        people_csv: Path | None = Path(args.people_csv)
    else:
        candidate = index_path.parent / f"{stem}_people.csv"
        people_csv = candidate if candidate.is_file() else None
    if args.gedcom is not None:
        gedcom: Path | None = Path(args.gedcom)
    else:
        candidate = index_path.parent / f"{stem}.ged"
        gedcom = candidate if candidate.is_file() else None
    return people_csv, gedcom


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "M062/S04 real-corpus emigration census: destination classes and "
            "the zero-to-Destination-birth-place check over a replay's review "
            "export, with the replay's own CLEAN/DEGRADED/FAILED provenance. "
            "Counts only; never prints a name."
        )
    )
    parser.add_argument("--export-dir", type=Path, required=True,
                        help="the replayed export directory (holds the review index)")
    parser.add_argument("--review-index", type=Path, default=None,
                        help="the review index to read (default: the one "
                             "*_review.json in --export-dir)")
    parser.add_argument("--replay-json", type=Path, default=None,
                        help="the cache-only runner's --report-json payload "
                             "(default: <export-dir>/m062_replay_provenance.json "
                             "when that file exists)")
    parser.add_argument("--replay-log", type=Path, default=None,
                        help="the cache-only runner's captured stdout "
                             "(alternative to --replay-json)")
    parser.add_argument("--people-csv", type=Path, default=None,
                        help="people CSV for the birth_place column scan "
                             "(default: <base>_people.csv beside the index)")
    parser.add_argument("--gedcom", type=Path, default=None,
                        help="GEDCOM for the 2 PLAC scan "
                             "(default: <base>.ged beside the index)")
    parser.add_argument("--expected-total", type=int, default=_DEFAULT_EXPECTED_TOTAL,
                        help="the roadmap's measured shaped-row count, reported "
                             f"for comparison and never gated (default {_DEFAULT_EXPECTED_TOTAL})")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument("--write-json", type=Path, default=None,
                        help="also write the JSON result here (a gitignored location)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    export_dir = Path(args.export_dir)
    if not export_dir.is_dir():
        parser.error(f"export directory not found: {export_dir}")

    if args.replay_json is not None and args.replay_log is not None:
        parser.error("--replay-json and --replay-log are alternatives; pass one")

    try:
        index_path = (
            Path(args.review_index)
            if args.review_index is not None
            else discover_review_index(export_dir)
        )
        index = load_review_index(index_path)
        people_csv, gedcom = _resolve_side_paths(index_path, args)

        report_json = args.replay_json
        if report_json is None and args.replay_log is None:
            # The documented operator command writes this name; reading it by
            # default keeps the second step a one-flag invocation.
            candidate = export_dir / "m062_replay_provenance.json"
            report_json = candidate if candidate.is_file() else None
        provenance = load_provenance(
            report_json=report_json, report_log=args.replay_log
        )
        # The reused provenance instrument is a tracked sibling; a checkout
        # that cannot load it is unusable input (2), never a measured red
        # (the M064 wrapper convention for could-not-measure).
        verdict, _failures = provenance.verdict()
    except (CensusInputError, ImportError) as exc:
        sys.stderr.write(f"m062_emigration_census: BAD INPUT: {exc}\n")
        return EXIT_BAD_INPUT

    shape = index_shape(index)

    result: dict = {
        "index": shape,
        "replay": provenance.as_dict(),
        "expected": {
            "expected_total": args.expected_total,
            "measured_total": None,
            "class_reference": {
                name: MEASURED_CLASS_DISTRIBUTION[name]
                for name in MEASURED_CLASS_ORDER
            },
            "class_reference_total": MEASURED_CLASS_DISTRIBUTION_TOTAL,
        },
        "emigration": None,
        "birth_place_leaks": None,
        "checks": {},
        "checks_applied": False,
        "checks_not_applied_reason": None,
        "all_checks_true": False,
    }

    if verdict != CLEAN:
        result["checks_not_applied_reason"] = (
            "replay-degraded" if verdict == DEGRADED else "replay-failed"
        )
    else:
        try:
            emigration = emigration_census(index)
            leaks = birth_place_leaks(
                index, people_csv=people_csv, gedcom=gedcom
            )
        except CensusInputError as exc:
            sys.stderr.write(f"m062_emigration_census: BAD INPUT: {exc}\n")
            return EXIT_BAD_INPUT
        checks = {"birth_place_leaks_zero": leaks["total"] == 0}
        result["emigration"] = emigration
        result["birth_place_leaks"] = leaks
        result["expected"]["measured_total"] = emigration["statements"]
        result["checks"] = checks
        result["checks_applied"] = True
        result["all_checks_true"] = all(checks.values())

    if args.write_json is not None:
        try:
            args.write_json.parent.mkdir(parents=True, exist_ok=True)
            args.write_json.write_text(
                json.dumps(result, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            sys.stderr.write(
                f"m062_emigration_census: BAD INPUT: cannot write --write-json: {exc}\n"
            )
            return EXIT_BAD_INPUT

    if args.json:
        sys.stdout.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    else:
        sys.stdout.write(format_report(result))

    if verdict == FAILED:
        return EXIT_CHECK_FAILED
    if verdict == DEGRADED:
        return EXIT_DEGRADED
    return EXIT_CLEAN if result["all_checks_true"] else EXIT_CHECK_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
