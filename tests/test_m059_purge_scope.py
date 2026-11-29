"""Guard for the M059 purge-scope contract (``docs/m059-purge-scope.md``).

The scope document is the rewrite's boundary: it says exactly what the M059
INV-05 history rewrite may remove (watchlist-confirmed hits plus one confirmed
full-name blob), what it must leave alone (unconfirmed exact-name collisions,
the committed synthetic lexicon), which surfaces must be clean afterwards, and
which operator gates stand between the plan and execution.

What is pinned here, and why each pin exists:

* the document exists and declares its four sections -- a doc without
  ``In scope`` / ``Out of scope`` / ``Validation surfaces`` / ``Operator
  gates`` cannot be a contract;
* the validation section names all four scanner surfaces plus the confirmed
  full-name probe -- dropping one silently narrows the acceptance gate;
* the out-of-scope section keeps unconfirmed exact-name collisions
  report-only -- this is the whole reason the scope exists (purging them would
  destroy history for unrelated people);
* the operator gates keep the fresh-bundle/park backup, the dry-run map, the
  explicit go-ahead and the no-push rule -- a rewrite that starts without them
  is out of contract;
* the document is name-free: it carries no watchlist token and no operator
  export full name. Both probes read **operator** state (the uncommitted
  watchlist, the gitignored review export) *only to assert absence*, skip
  loudly when that state is absent (a fresh clone carries none -- the same
  convention ``tests/test_invariants.py`` and the tracked pre-commit hook use),
  and never print a matched token or name;
* every 12-hex object id the document quotes is an id already recorded in
  ``docs/m059-purge-inventory.md`` -- a hand-typed or smuggled id fails here;
* the section detector, the name matcher and the register-pair matcher are all
  proven to bite on seeded input, so the absence assertions cannot pass
  vacuously.

No test in this file writes to the repository, and no test prints a matched
watchlist token or export name.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Sequence

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCOPE_PATH = REPO_ROOT / "docs" / "m059-purge-scope.md"
INVENTORY_PATH = REPO_ROOT / "docs" / "m059-purge-inventory.md"
OPEN_TASKS_PATH = REPO_ROOT / "docs" / "open_tasks.md"
SCANNER_PATH = REPO_ROOT / "scripts" / "scan_personal_data.py"

REQUIRED_SECTIONS = ("in scope", "out of scope", "validation surfaces", "operator gates")

# Surface 1-4 are scanner modes; surface 5 is the confirmed full-name probe.
REQUIRED_SURFACES = ("--tree", "--history", "--messages", "--all-objects")
CONFIRMED_PROBE_PHRASE = "confirmed full-name probe"

BACKUP_REF = "pre-history-rewrite-backup"
M074_REF = "milestone/M074"

HEX12_RE = re.compile(r"\b[0-9a-f]{12}\b")
# "**125** hits across **40**" -- a measured count pair quoted in the scope.
COUNT_PAIR_RE = re.compile(r"\*\*(\d+)\*\*\s+hits?\s+across\s+\*\*(\d+)\*\*")
# Register row shape: ``SURNAME, Given`` -- the scanner's own extraction shape.
REGISTER_PAIR_RE = re.compile(
    r"\b[A-ZÄÖÜ][a-zäöüß]{2,},\s+[A-ZÄÖÜ][a-zäöüß]{2,}\b"
)
_SECTION_RE = re.compile(r"^##\s+\d+\.\s*(?P<name>[^\n]+)$", re.MULTILINE)


def _load_scanner():
    """Load scripts/scan_personal_data.py by path (scripts/ is not importable)."""
    spec = importlib.util.spec_from_file_location(
        "scan_personal_data_purge_scope_under_test", SCANNER_PATH
    )
    assert spec is not None and spec.loader is not None, (
        f"the INV-05 scanner must exist at {SCANNER_PATH}"
    )
    module = importlib.util.module_from_spec(spec)
    # Register before exec: dataclass resolution needs sys.modules on 3.12+.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scanner = _load_scanner()


# ------------------------------------------------------------------ helpers


def _scope_text() -> str:
    assert SCOPE_PATH.is_file(), (
        f"the M059 purge scope must exist at {SCOPE_PATH} -- the rewrite has no "
        "contract without it"
    )
    text = SCOPE_PATH.read_text(encoding="utf-8")
    assert text.strip(), f"{SCOPE_PATH} must not be empty"
    return text


def _sections(text: str) -> dict[str, str]:
    """Map ``## N. Name`` headings (lowercased name) to their body text."""
    matches = list(_SECTION_RE.finditer(text))
    bodies: dict[str, str] = {}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        bodies[match.group("name").strip().lower()] = text[match.end() : end]
    return bodies


def _missing_required_sections(text: str) -> list[str]:
    """Return the required sections a document does not declare."""
    present = _sections(text)
    return [
        name
        for name in REQUIRED_SECTIONS
        if not any(name in heading for heading in present)
    ]


def _section_body(text: str, name: str) -> str:
    """Body of the section whose heading contains ``name``; fail loudly if absent."""
    for heading, body in _sections(text).items():
        if name in heading:
            return body
    raise AssertionError(
        f"the M059 purge scope must declare a section containing {name!r}; "
        f"found headings: {sorted(_sections(text))}"
    )


def _operator_export_paths() -> list[Path]:
    """The gitignored operator review exports, if this checkout has any."""
    return sorted((REPO_ROOT / "odessa_results").glob("*_review.json"))


def _export_names(paths: Sequence[Path]) -> tuple[list[str], list[str]]:
    """Fold every export person's full name; also report unreadable exports.

    Folding is ``scanner.fold`` (casefold + diacritic fold, whitespace
    collapsed), matching what ``load_names`` does for the operator names file,
    so a name this helper yields is the same phrase the committed matcher
    searches for. No name is ever printed by the caller.
    """
    names: set[str] = set()
    problems: list[str] = []
    for path in paths:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            problems.append(f"{path.name}: {type(exc).__name__}")
            continue
        people = payload.get("people") if isinstance(payload, dict) else None
        if not isinstance(people, list):
            problems.append(f"{path.name}: no people list")
            continue
        for person in people:
            if not isinstance(person, dict):
                continue
            given = person.get("primary_given")
            surname = person.get("primary_surname")
            if not given or not surname:
                continue
            folded = " ".join(scanner.fold(f"{given} {surname}").split())
            if folded:
                names.add(folded)
    return sorted(names), problems


# ------------------------------------------------------------------ structure


def test_scope_document_exists_and_is_not_empty():
    assert _scope_text().strip(), f"{SCOPE_PATH} must carry the purge contract"


def test_scope_declares_the_four_required_sections():
    missing = _missing_required_sections(_scope_text())
    assert not missing, (
        f"{SCOPE_PATH} is missing required section(s) {missing} -- the rewrite "
        "contract must state in-scope items, out-of-scope items, validation "
        "surfaces and operator gates"
    )


def test_section_detector_rejects_an_incomplete_document():
    """Negative: the section guard must bite when a section is dropped."""
    complete = "\n".join(f"## {i}. {name}" for i, name in enumerate(REQUIRED_SECTIONS, 1))
    assert _missing_required_sections(complete) == []
    for dropped in REQUIRED_SECTIONS:
        partial = "\n".join(
            f"## {i}. {name}"
            for i, name in enumerate(REQUIRED_SECTIONS, 1)
            if name != dropped
        )
        assert dropped in _missing_required_sections(partial), (
            f"dropping the {dropped!r} section must be detected"
        )


def test_scope_changes_no_history_and_names_its_baseline():
    text = _scope_text()
    folded = text.casefold()
    assert "changes no git history" in folded, (
        "the scope must state explicitly that writing it changes no history"
    )
    assert "docs/m059-purge-inventory.md" in text, (
        "the scope must cite the measured inventory baseline it derives from"
    )


# ------------------------------------------------------------------ content


def test_validation_section_names_every_surface():
    validation = _section_body(_scope_text(), "validation surfaces").casefold()
    for surface in REQUIRED_SURFACES:
        assert surface in validation, (
            f"the validation surfaces section must name the {surface} scanner mode"
        )
    assert CONFIRMED_PROBE_PHRASE in validation, (
        "the validation surfaces section must name the confirmed full-name probe "
        "(the confirmed blob is not reachable-proof unless probed directly)"
    )
    assert "0 hits" in validation, (
        "the validation surfaces section must state the post-rewrite expectation "
        "(0 hits), not just the mode names"
    )


def test_in_scope_names_the_message_only_contract_and_every_containing_ref():
    in_scope = _section_body(_scope_text(), "in scope")
    # The M060 contract: the anchor is retired and the pass is message-only.
    assert "The anchor at this baseline: none." in in_scope, (
        "the scope must declare that the confirmed-blob anchor is retired"
    )
    assert "message-only" in in_scope, (
        "the scope must declare the message-only contract"
    )
    assert M074_REF in in_scope, (
        "the integrated line's ref must be named in scope (it is a required "
        "ref the pass must re-point)"
    )
    assert BACKUP_REF in in_scope, (
        "the operator backup ref must be named in scope (it carries a "
        "message-hit commit the other refs do not reach)"
    )
    folded = in_scope.casefold()
    for surface in ("tracked files", "reachable blobs", "commit messages"):
        assert surface in folded, (
            f"the in-scope set must cover {surface}; a message-only purge that "
            "forgets a surface cannot prove it clean"
        )


def test_out_of_scope_keeps_unclassified_exact_names_report_only():
    out_of_scope = _section_body(_scope_text(), "out of scope")
    folded = out_of_scope.casefold()
    assert "report-only" in folded, (
        "unconfirmed exact-name collisions must be recorded as report-only"
    )
    assert "not automatically purged" in folded, (
        "the scope must state that exact-name collisions are not automatically "
        "purged"
    )
    assert "unless separately confirmed" in folded, (
        "the scope must state the only condition that promotes a collision into "
        "the purge set: separate human confirmation"
    )
    # Measured baseline counts (the slice plan's 20/13 are stale; T03 measured
    # 16 unclassified / 10 synthetic-pool strings).
    assert "16" in out_of_scope and "10" in out_of_scope, (
        "the out-of-scope section must quote the measured collision counts "
        "(16 unclassified, 10 synthetic-pool), not the stale plan figures"
    )


def test_operator_gates_state_the_backup_park_and_no_push():
    gates = _section_body(_scope_text(), "operator gates").casefold()
    for phrase in (
        "fresh bundle",
        "park",
        "dry-run",
        "explicit go-ahead",
        "no push",
    ):
        assert phrase in gates, (
            f"the operator gates must include {phrase!r}; the rewrite is parked "
            "behind a verified backup, a dry-run map, an explicit go-ahead and a "
            "local-only rule"
        )


def test_scope_ids_are_recorded_in_the_inventory():
    """Every 12-hex id quoted here must already exist in the inventory."""
    text = _scope_text()
    inventory = INVENTORY_PATH.read_text(encoding="utf-8")
    quoted = sorted(set(HEX12_RE.findall(text)))
    assert quoted, "the scope should quote at least the confirmed blob id"
    unrecorded = [sha for sha in quoted if sha not in inventory]
    assert not unrecorded, (
        f"{SCOPE_PATH} quotes object id(s) {unrecorded} that "
        f"{INVENTORY_PATH} does not record -- ids must come from the measured "
        "inventory, never be hand-typed"
    )


def test_scope_hit_counts_match_the_cited_inventory():
    """The scope's quoted counts must be the inventory's measured counts.

    Cheap drift pin: if someone edits a count in the scope, the inventory row
    it came from must move with it. Both documents are tracked, so this runs on
    a fresh clone and needs no git sweep.
    """
    in_scope = _section_body(_scope_text(), "in scope")
    inventory = INVENTORY_PATH.read_text(encoding="utf-8")
    pairs = COUNT_PAIR_RE.findall(in_scope)
    assert len(pairs) >= 2, (
        "the in-scope section must quote measured hit/source counts (blobs and "
        "commit messages), not just prose"
    )
    for hits, sources in pairs:
        row = re.search(
            rf"\|\s*`?--(?:tree|history|messages|all-objects)`?[^|]*\|\s*{hits}\s*\|\s*{sources}\b",
            inventory,
        )
        assert row, (
            f"the scope quotes {hits} hits across {sources} sources, but the "
            f"inventory's table has no matching row -- the scope must not drift "
            "from the measured baseline"
        )
    # Out-of-scope collision counts (16 unclassified, 10 synthetic-pool).
    out_of_scope = _section_body(_scope_text(), "out of scope")
    for count in ("16", "10"):
        assert count in out_of_scope and count in inventory, (
            f"the measured collision count {count} must be recorded in both the "
            "scope and the inventory it cites"
        )


def test_inventory_and_open_tasks_link_the_scope():
    inventory = INVENTORY_PATH.read_text(encoding="utf-8")
    assert "docs/m059-purge-scope.md" in inventory, (
        "the inventory must link the purge scope derived from it"
    )
    open_tasks = OPEN_TASKS_PATH.read_text(encoding="utf-8")
    assert "docs/m059-purge-scope.md" in open_tasks, (
        "docs/open_tasks.md must link the purge scope from its inventory section"
    )


# --------------------------------------------------- name-free assertions


def test_scope_carries_no_watchlisted_token():
    """The committed scope must carry no watchlist token (probe on operator state).

    The watchlist is uncommitted operator state by design: a fresh clone has
    none and must skip loudly rather than pass silently. Nothing here prints a
    matched token, and the failure message reports only line numbers.
    """
    watchlist = scanner.load_watchlist()
    if watchlist is None or watchlist.is_empty:
        pytest.skip(
            "LOUD: no operator watchlist at "
            f"{scanner.DEFAULT_WATCHLIST} -- the M059 purge scope is derived from "
            "it and can only be proven token-free where the watchlist exists. "
            "Expected on fresh clones; the structural assertions in this file "
            "still ran."
        )
    text = _scope_text()
    hits = scanner.scan_text(text, watchlist, SCOPE_PATH.name)
    assert not hits, (
        f"{SCOPE_PATH.name} carries {len(hits)} watchlist hit(s) at line(s) "
        f"{sorted({hit.line for hit in hits})} -- the committed scope must stay "
        "name-free; run `python3 scripts/scan_personal_data.py --tree` for the "
        "operator view"
    )

    # Non-vacuity: the same matcher must bite on a seeded canary line.
    canary = scanner.parse_watchlist(f"uni:{scanner.SELF_TEST_CANARY}")
    seeded = scanner.scan_text(f"x {scanner.SELF_TEST_CANARY} y", canary, "seeded")
    assert len(seeded) == 1, "the watchlist probe must detect a seeded canary line"


def test_watchlist_probe_skips_when_operator_state_is_absent(tmp_path):
    """Negative: an absent watchlist is a loud skip, never a silent pass."""
    assert scanner.load_watchlist(tmp_path / "absent_watchlist.txt") is None


def test_scope_carries_no_operator_export_full_name(tmp_path):
    """The committed scope must carry no export full name (operator-state probe).

    Reads the gitignored review export only to assert absence, skips loudly
    when the checkout has none, and never prints a matched name -- the failure
    message carries line numbers and counts only.
    """
    export_paths = _operator_export_paths()
    if not export_paths:
        pytest.skip(
            "LOUD: no operator review export under "
            f"{REPO_ROOT / 'odessa_results'} -- the exact-name half of the M059 "
            "scope can only be proven name-free where the export exists. "
            "Expected on fresh clones; the structural assertions in this file "
            "still ran."
        )
    names, problems = _export_names(export_paths)
    if problems or not names:
        pytest.skip(
            "LOUD: operator review export unreadable or nameless "
            f"(problems: {problems or 'no folded names'}) -- the exact-name "
            "probe cannot run"
        )

    pattern = scanner._compile_name_pattern(names)
    hits = scanner._scan_names_lines(_scope_text(), pattern, SCOPE_PATH.name)
    assert not hits, (
        f"{SCOPE_PATH.name} carries {len(hits)} export full-name line hit(s) at "
        f"line(s) {[hit.line for hit in hits]} -- the committed scope must stay "
        "name-free"
    )

    # Non-vacuity: the compiled pattern must bite on a line built from this
    # names file. The name itself is never printed.
    probe = scanner._scan_names_lines(f"prefix {names[0]} suffix", pattern, "probe")
    assert len(probe) == 1, (
        "the export-name probe must detect a seeded line built from the names "
        "file it compiled"
    )


def test_export_name_loader_reports_malformed_exports(tmp_path):
    """Negative: a corrupt or people-less export is reported, never silently ok."""
    corrupt = tmp_path / "corrupt_review.json"
    corrupt.write_text("{not json", encoding="utf-8")
    nameless = tmp_path / "nameless_review.json"
    nameless.write_text(json.dumps({"documents": []}), encoding="utf-8")

    names, problems = _export_names([corrupt, nameless])
    assert names == []
    assert len(problems) == 2, f"both unusable exports must be reported: {problems}"
    assert all("corrupt_review.json" in p or "nameless_review.json" in p for p in problems)


def test_export_name_loader_folds_and_dedupes(tmp_path):
    """Positive control for the loader: folds case/diacritics and dedupes."""
    payload = {
        "people": [
            {"primary_given": "Quintus", "primary_surname": "Nebelkranz"},
            {"primary_given": "quintus", "primary_surname": "NEBELKRANZ"},
            {"primary_given": "", "primary_surname": "NoGiven"},
            {"primary_given": "Böff", "primary_surname": "Müller"},
        ]
    }
    export = tmp_path / "sample_review.json"
    export.write_text(json.dumps(payload), encoding="utf-8")

    names, problems = _export_names([export])
    assert problems == []
    assert names == ["boff muller", "quintus nebelkranz"]


def test_scope_carries_no_register_row_name_pair():
    """Always-on structural guard: no ``SURNAME, Given`` register row in prose."""
    text = _scope_text()
    assert not REGISTER_PAIR_RE.search(text), (
        f"{SCOPE_PATH.name} contains a register-row-shaped name pair -- the "
        "scope must not quote a row name, not even as an example"
    )
    # Non-vacuity: the same shape must be detected when it is present. The
    # seeded row is built by concatenation so this source file carries no
    # register-row-shaped literal -- the always-on INV-05 fixture audit reads
    # source text, not runtime values, and a literal here would be a false hit.
    seeded = (
        f"{scanner.SELF_TEST_CANARY.capitalize()}, "
        f"{scanner.SELF_TEST_CANARY_PARTNER.capitalize()}"
    )
    assert REGISTER_PAIR_RE.search(seeded), (
        "the register-pair guard must bite on a seeded row"
    )
