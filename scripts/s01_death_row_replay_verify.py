"""Verify the corrected death-attribution shape on the cached review corpus.

M094/S01 (R165) acceptance check for SC1, extended by M094/S04 (T01) to
cover SC2. It replays a reviewed subject entirely from the on-disk response
cache through ``scripts/reexport_cache_only.py`` -- whose session replaces
the network transport with a raising sentinel, so a live request is
structurally impossible -- and then reads the produced
``<base>_blood_relatives.ged``.

The checked shape (all assertions are structural; the script embeds no
person name, only the birth data that identifies the two same-named
identities in the reference export):

* SC1 -- the younger identity born 15 May 1844 in Neu Arcis carries NO
  ``DEAT`` event dated 28 Dec 1864 and no death row naming Portland 1973;
* SC1 -- the elder identity born 1809 in Poland carries the 28 Dec 1864
  death and a name-free corroboration note from the attribution-time guard
  or the post-crawl backstop;
* SC2 -- each of the four sibling infants exports exactly once, as a single
  ``INDI`` carrying both the pinned ``BIRT`` and the pinned ``DEAT`` date;
* SC2 -- no FOLDABLE b-less death-only phantom (an ``INDI`` with a ``DEAT``
  but no ``BIRT`` while a same-named birth identity sits inside the fold's
  own lifespan window at the same recorded place -- the class ``@I4@``/
  ``@I116@`` represented). A person known only from a death record is a
  legitimate export shape and is not refused, and neither is a same-named
  death whose own parent cells name a different household: there the split
  is the engine's deliberate INV-03 outcome, not a fold the pass missed;
* SC2 -- no father-only ``FAM`` (``HUSB`` without ``WIFE``) holds an infant
  as a ``CHIL`` (the ``@F20@`` phantom father-only-family shape);
* SC2 -- every infant is structured as a child of a family that records a
  ``WIFE`` (the recorded-mother family, not a lone node).

The reference export the roadmap quotes numbers the younger identity
``@I118@``; GEDCOM xrefs are assigned by position inside the filtered
``blood_relatives`` subset, so a fresh replay may number it differently.
The assertion therefore anchors on the birth data, never on the ordinal.

INV-05: the subject and contact arrive as runtime arguments only. The
single finding line carries xrefs, counts and a verdict -- never a name,
place or document text. The replay output goes to a gitignored directory.

Fresh-clone convention (SAFE-02): when the cache is absent the script
loud-skips with exit 0 and a clear message -- it never reports a silent
pass. A cache present but not covering the replay is a loud failure (the
cache-only runner is invoked with ``--on-miss abort``).

Usage:
  python scripts/s01_death_row_replay_verify.py \
      --given <given> --surname <surname> --contact <contact>

Optional:
  --verify-only-gedcom PATH   skip the replay and inspect an existing export
  --output-dir PATH           parent for the fresh replay output directory
  --cache-dir PATH            response cache (default .odessa_cache)
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent

# The two identities the guard separates, identified by birth data only.
_YOUNGER_BIRTH_YEAR = "1844"
_YOUNGER_BIRTH_PLACE_FRAGMENTS = ("neu arcis", "neu arzis")
_ELDER_BIRTH_YEAR = "1809"
_ELDER_BIRTH_PLACE_FRAGMENTS = ("poland", "polen")

# The two dated death rows that must no longer sit on the younger identity.
_WITHHELD_DEATH_MARKERS = ("1864", "1973", "portland")
_ELDER_DEATH_DAY = re.compile(r"\b28\s+DEC\s+1864\b", re.IGNORECASE)
_CORROBORATION_NOTE = "Death attributed from a same-named identity"

# The four sibling infants the fold must unite, anchored on the register's
# own birth/death data (never a GEDCOM xref ordinal).
_INFANT_PAIRS = (
    ("31 AUG 1866", "20 OCT 1867"),
    ("23 JAN 1870", "28 JAN 1870"),
    ("25 FEB 1871", "27 FEB 1871"),
    ("22 JAN 1874", "23 JAN 1874"),
)

_INDI_HEADER = re.compile(r"^0 @(I\d+)@ INDI\s*$")
_FAM_HEADER = re.compile(r"^0 @(F\d+)@ FAM\s*$")


def _indi_blocks(text: str) -> dict[str, list[str]]:
    """Split a GEDCOM into ``{xref: lines}`` keyed by the INDI xref."""
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        header = _INDI_HEADER.match(line)
        if header:
            current = f"@{header.group(1)}@"
            blocks[current] = [line]
            continue
        if line.startswith("0 ") and not _INDI_HEADER.match(line):
            current = None
            continue
        if current is not None:
            blocks[current].append(line)
    return blocks


def _fam_blocks(text: str) -> dict[str, list[str]]:
    """Split a GEDCOM into ``{xref: lines}`` keyed by the FAM xref."""
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        header = _FAM_HEADER.match(line)
        if header:
            current = f"@{header.group(1)}@"
            blocks[current] = [line]
            continue
        if line.startswith("0 ") and not _FAM_HEADER.match(line):
            current = None
            continue
        if current is not None:
            blocks[current].append(line)
    return blocks


def _has_tag(lines: list[str], tag: str) -> bool:
    """True when the record carries a level-1 tag (value or bare)."""
    pattern = re.compile(rf"^1 {tag}(\s|$)")
    return any(pattern.match(line) for line in lines)


def _tag_values(lines: list[str], tag: str) -> list[str]:
    """Every value of a level-1 tag (e.g. all ``CHIL`` xrefs)."""
    pattern = re.compile(rf"^1 {tag}\s+(.+?)\s*$")
    values: list[str] = []
    for line in lines:
        match = pattern.match(line)
        if match:
            values.append(match.group(1))
    return values


def _sub_tag_values(lines: list[str], tag: str, sub: str) -> list[str]:
    """Every ``2 <sub>`` value under every occurrence of ``1 <tag>``."""
    header = re.compile(rf"^1 {tag}(\s|$)")
    value = re.compile(rf"^2 {sub}\s+(.+?)\s*$")
    values: list[str] = []
    inside = False
    for line in lines:
        if header.match(line):
            inside = True
            continue
        if re.match(r"^1 ", line):
            inside = False
            continue
        if inside:
            match = value.match(line)
            if match:
                values.append(match.group(1))
    return values


def _normalized_date(value: str) -> str:
    return " ".join(value.split()).upper()


def _event_block(lines: list[str], tag: str) -> list[str]:
    """The lines under a level-1 event tag, up to the next level-1 tag."""
    collected: list[str] = []
    inside = False
    for line in lines:
        if line.startswith(f"1 {tag}"):
            inside = True
            collected.append(line)
            continue
        if inside and re.match(r"^1 ", line):
            break
        if inside:
            collected.append(line)
    return collected


def _event_value(event_lines: list[str], tag: str) -> str:
    for line in event_lines:
        if line.startswith(f"2 {tag}"):
            return line.split(" ", 2)[2].strip() if len(line.split(" ", 2)) > 2 else ""
    return ""


def _first_birth(lines: list[str]) -> tuple[str, str]:
    event = _event_block(lines, "BIRT")
    return _event_value(event, "DATE"), _event_value(event, "PLAC")


def _death_lines(lines: list[str]) -> list[str]:
    return _event_block(lines, "DEAT")


def _notes_text(lines: list[str]) -> str:
    return "\n".join(line for line in lines if re.match(r"^[12] (NOTE|CONT)", line))


def _has_fragment(value: str, fragments: tuple[str, ...]) -> bool:
    lowered = value.lower()
    return any(fragment in lowered for fragment in fragments)


def _find_identity(blocks: dict[str, list[str]], *, birth_year: str,
                   place_fragments: tuple[str, ...]) -> str | None:
    matches: list[str] = []
    for xref, lines in blocks.items():
        date, place = _first_birth(lines)
        if birth_year in date and _has_fragment(place, place_fragments):
            matches.append(xref)
    if len(matches) == 1:
        return matches[0]
    if not matches:
        return None
    raise SystemExit(
        "s01_death_row_replay_verify: REFUSED -- the export has "
        f"{len(matches)} identities matching the birth anchor ({birth_year}); "
        "the fixture no longer names exactly one person"
    )


def _read_export(gedcom_path: Path) -> str:
    if not gedcom_path.is_file():
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the GEDCOM export does "
            f"not exist ({gedcom_path.name})"
        )
    return gedcom_path.read_text(encoding="utf-8", errors="replace")


def verify_gedcom(gedcom_path: Path) -> dict[str, object]:
    """Return the name-free SC1 verification result for one GEDCOM export.

    Raises ``SystemExit`` with a name-free failure message when the shape
    does not hold; a caller treats the return as a pass.
    """
    text = _read_export(gedcom_path)
    blocks = _indi_blocks(text)
    if not blocks:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the export contains no "
            "INDI records"
        )

    younger = _find_identity(
        blocks, birth_year=_YOUNGER_BIRTH_YEAR,
        place_fragments=_YOUNGER_BIRTH_PLACE_FRAGMENTS,
    )
    if younger is None:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- no identity born "
            f"{_YOUNGER_BIRTH_YEAR} in the expected place is present"
        )
    elder = _find_identity(
        blocks, birth_year=_ELDER_BIRTH_YEAR,
        place_fragments=_ELDER_BIRTH_PLACE_FRAGMENTS,
    )
    if elder is None:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- no identity born "
            f"{_ELDER_BIRTH_YEAR} in the expected place is present"
        )

    younger_death = _death_lines(blocks[younger])
    younger_death_text = "\n".join(younger_death)
    offending = [
        marker for marker in _WITHHELD_DEATH_MARKERS
        if marker.lower() in younger_death_text.lower()
    ]
    if offending:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the younger identity "
            f"({younger}) still carries a withheld death row ({len(offending)} "
            "matching marker(s))"
        )

    elder_death = _death_lines(blocks[elder])
    if not elder_death:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the elder identity "
            f"({elder}) carries no death event"
        )
    elder_death_date = _event_value(elder_death, "DATE")
    if not _ELDER_DEATH_DAY.search(elder_death_date):
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the elder identity "
            f"({elder}) does not carry the expected dated death"
        )
    if _CORROBORATION_NOTE not in _notes_text(blocks[elder]):
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the elder identity "
            f"({elder}) carries no name-free corroboration note"
        )

    return {
        "verdict": "pass",
        "younger_xref": younger,
        "elder_xref": elder,
        "younger_death_lines": len(younger_death),
        "elder_death_lines": len(elder_death),
        "individuals": len(blocks),
        "corroboration_note": True,
    }


_MAX_CHILD_LINK_YEARS = 18


def _identity_name_key(lines: list[str]) -> tuple[str, str] | None:
    """The INDI's normalized (given, surname) key, or None."""
    for line in lines:
        if line.startswith("1 NAME"):
            value = line[len("1 NAME"):].strip()
            match = re.match(r"(.*?)\s*/(.*?)/", value)
            if match:
                return (
                    match.group(1).strip().casefold(),
                    match.group(2).strip().casefold(),
                )
    return None


def _year_of(value: str) -> int | None:
    years = re.findall(r"\b(\d{3,4})\b", value)
    return int(years[-1]) if years else None


def _parent_keys(
    xref: str, blocks: dict[str, list[str]],
    families: dict[str, list[str]],
) -> tuple[set[str], set[str]]:
    """This individual's recorded parents as (every parent given key, the
    stated-father given keys), read from its ``FAMC`` families' ``HUSB``/
    ``WIFE`` links. Read-only; no name leaves this function."""
    every: set[str] = set()
    fathers: set[str] = set()
    for family in _tag_values(blocks.get(xref, []), "FAMC"):
        lines = families.get(family, [])
        for parent_xref in _tag_values(lines, "HUSB"):
            key = _identity_name_key(blocks.get(parent_xref, []))
            if key is not None:
                fathers.add(key[0])
                every.add(key[0])
        for parent_xref in _tag_values(lines, "WIFE"):
            key = _identity_name_key(blocks.get(parent_xref, []))
            if key is not None:
                every.add(key[0])
    return every, fathers


def _parent_cells_name_another_household(
    birth_xref: str, death_xref: str,
    blocks: dict[str, list[str]], families: dict[str, list[str]],
) -> bool:
    """Do the death identity's parent cells positively name a DIFFERENT
    household than the birth identity's?

    The engine folds only where the parent cells corroborate one child, so a
    death-only identity whose recorded father is a different man than the
    birth's recorded parent names a different family: its split is the
    deliberate INV-03 outcome, not a fold the pass missed. Both sides must
    state names for the contradiction to hold -- a silent side is missing
    data, never evidence of a different family.
    """
    birth_every, birth_fathers = _parent_keys(birth_xref, blocks, families)
    death_every, death_fathers = _parent_keys(death_xref, blocks, families)
    if death_fathers and birth_fathers:
        return not (death_fathers & birth_fathers)
    if death_every and birth_every:
        return not (death_every & birth_every)
    return False


def _phantom_b_less_deaths(
    blocks: dict[str, list[str]], families: dict[str, list[str]],
) -> list[str]:
    """B-less DEAT identities the infant fold could still have placed.

    The M094/S02 phantom class is NOT every death-only individual: a person
    known only from a death record is a legitimate export shape. A phantom
    is a b-less death identity that shares its name with an exported BIRT
    identity inside the fold's own lifespan window (``birth < death <= birth
    + 18`` -- the engine's ``MAX_CHILD_EVENT_LINK_YEARS``) at the same
    recorded place AND whose parent cells do not name a different household.
    That is exactly the pairing the fold makes, so one still standing means
    the fold missed it; a death whose recorded father differs from the
    birth's parent belongs to another family and is correctly its own person
    (INV-03: a failed check rejects the edge, never the person).
    """
    births: list[tuple[str, tuple[str, str], int, set[str]]] = []
    for xref, lines in blocks.items():
        key = _identity_name_key(lines)
        if key is None or not _has_tag(lines, "BIRT"):
            continue
        places = {
            _normalized_date(value)
            for value in _sub_tag_values(lines, "BIRT", "PLAC")
        }
        for value in _sub_tag_values(lines, "BIRT", "DATE"):
            year = _year_of(value)
            if year is not None:
                births.append((xref, key, year, places))
    phantoms: set[str] = set()
    for xref, lines in blocks.items():
        if not (_has_tag(lines, "DEAT") and not _has_tag(lines, "BIRT")):
            continue
        key = _identity_name_key(lines)
        if key is None:
            continue
        death_years = [
            year for year in (
                _year_of(value)
                for value in _sub_tag_values(lines, "DEAT", "DATE")
            ) if year is not None
        ]
        death_places = {
            _normalized_date(value)
            for value in _sub_tag_values(lines, "DEAT", "PLAC")
        }
        if not death_years or not death_places:
            continue
        for birth_xref, birth_key, birth_year, birth_places in births:
            if birth_key != key or not birth_places:
                continue
            if not any(
                birth_year < death_year <= birth_year + _MAX_CHILD_LINK_YEARS
                for death_year in death_years
            ):
                continue
            if not (death_places & birth_places):
                continue
            if _parent_cells_name_another_household(
                birth_xref, xref, blocks, families,
            ):
                continue
            phantoms.add(xref)
            break
    return sorted(phantoms)


def verify_infant_fold(gedcom_path: Path) -> dict[str, object]:
    """Return the name-free SC2 (infant fold + family) verification result.

    Parses BOTH ``INDI`` and ``FAM`` records. Every assertion anchors on the
    register's birth/death data or on GEDCOM structure -- never on an xref
    ordinal and never on a name. Raises ``SystemExit`` with a name-free
    failure message when the corrected shape does not hold.
    """
    text = _read_export(gedcom_path)
    blocks = _indi_blocks(text)
    if not blocks:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the export contains no "
            "INDI records"
        )
    families = _fam_blocks(text)

    # (2) No FOLDABLE b-less death-only phantom identity (the @I116@/@I4@
    # class): a death-only individual is a legitimate export shape, but a
    # death-only identity a same-named birth identity could still absorb
    # inside the fold's window at the same place is exactly what the fold
    # must have placed.
    b_less_death = sorted(
        xref for xref, lines in blocks.items()
        if _has_tag(lines, "DEAT") and not _has_tag(lines, "BIRT")
    )
    phantom_b_less = _phantom_b_less_deaths(blocks, families)
    if phantom_b_less:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- "
            f"{len(phantom_b_less)} individual(s) carry a DEAT but no BIRT "
            "while a same-named birth identity sits inside the fold's window "
            "at the same place (the foldable b-less death-only phantom class)"
        )

    # (1) Each pinned infant exports exactly once, with BIRT and DEAT.
    infant_xrefs: list[str] = []
    for birth, death in _INFANT_PAIRS:
        want_birth = _normalized_date(birth)
        want_death = _normalized_date(death)
        birth_matches = sorted(
            xref for xref, lines in blocks.items()
            if want_birth in (
                _normalized_date(value)
                for value in _sub_tag_values(lines, "BIRT", "DATE")
            )
        )
        if len(birth_matches) != 1:
            raise SystemExit(
                "s01_death_row_replay_verify: FAILED -- an infant birth "
                f"anchor ({birth}) exports {len(birth_matches)} time(s); "
                "the fold must leave exactly one identity"
            )
        death_matches = sorted(
            xref for xref, lines in blocks.items()
            if want_death in (
                _normalized_date(value)
                for value in _sub_tag_values(lines, "DEAT", "DATE")
            )
        )
        if not death_matches:
            raise SystemExit(
                "s01_death_row_replay_verify: FAILED -- no individual "
                f"carries the infant's pinned death date ({death})"
            )
        if death_matches != birth_matches:
            raise SystemExit(
                "s01_death_row_replay_verify: FAILED -- an infant's birth "
                f"({birth_matches[0]}) and death ({death_matches[0]}) sit "
                "on different identities (the birth+death split persisted)"
            )
        infant_xrefs.append(birth_matches[0])

    infant_set = set(infant_xrefs)

    # (3) No father-only family holds an infant (the @F20@ shape). A family
    # that recorded only the father while listing the four infants is the
    # phantom shape; the b-less phantoms it used to hold are refused above.
    phantom_families: list[str] = []
    for xref, lines in families.items():
        children = _tag_values(lines, "CHIL")
        if not children or _has_tag(lines, "WIFE"):
            continue
        if not _has_tag(lines, "HUSB"):
            continue
        if infant_set.intersection(children):
            phantom_families.append(xref)
    if phantom_families:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- "
            f"{len(phantom_families)} father-only family(ies) hold an infant "
            "child (the phantom father-only-family shape)"
        )

    # (4) Every infant is a child of a family that records its mother.
    for xref in infant_xrefs:
        mother_families = [
            family for family, lines in families.items()
            if xref in _tag_values(lines, "CHIL") and _has_tag(lines, "WIFE")
        ]
        if not mother_families:
            raise SystemExit(
                "s01_death_row_replay_verify: FAILED -- an infant "
                f"({xref}) is not structured under a mother-bearing family"
            )

    return {
        "verdict": "pass",
        "infants": len(infant_xrefs),
        "infant_xrefs": infant_xrefs,
        "infant_deat": len(infant_xrefs),
        "b_less_deat": len(b_less_death),
        "phantom_b_less": len(phantom_b_less),
        "father_only_infant_fams": len(phantom_families),
        "individuals": len(blocks),
        "families": len(families),
    }


def verify_export(gedcom_path: Path) -> dict[str, object]:
    """Single verdict covering SC1 (identity) and SC2 (infant fold/family)."""
    sc1 = verify_gedcom(gedcom_path)
    sc2 = verify_infant_fold(gedcom_path)
    return {**sc1, **sc2, "verdict": "pass"}


def _fresh_output_dir(base: Path) -> Path:
    """A replay directory with no pre-existing review verdicts sidecar.

    A reused output dir holding ``*_review_verdicts.jsonl`` makes the crawl
    seed reviewer recalls as extra search subjects, which a warm cache
    cannot serve (D076). Reusing an empty path is safe; otherwise a fresh
    timestamped child is created under the configured parent.
    """
    if not base.exists():
        base.mkdir(parents=True)
        return base
    if base.is_dir() and not any(base.iterdir()):
        return base
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    child = base / f"run-{stamp}"
    counter = 1
    while child.exists():
        child = base / f"run-{stamp}-{counter}"
        counter += 1
    child.mkdir(parents=True)
    return child


def _run_replay(args: argparse.Namespace, output_dir: Path) -> Path:
    """Run the cache-only re-export and return the produced GEDCOM path."""
    runner = _REPO_ROOT / "scripts" / "reexport_cache_only.py"
    if not runner.is_file():
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the cache-only re-export "
            "runner is missing from this checkout"
        )
    report_path = output_dir / "replay_report.json"
    argv = [
        sys.executable, str(runner),
        "--given", args.given,
        "--surname", args.surname,
        "--contact", args.contact,
        # The reviewed corpus is warmed at depth 1; a deeper replay asks the
        # cache for searches it never stored and aborts on the first miss.
        "--max-tree-search-depth", str(args.max_tree_search_depth),
        "--max-generations", "5",
        "--max-requests", "5000",
        "--max-docs-per-person", "10",
        "--gedcom-export-all",
        "--on-miss", "abort",
        "--output-dir", str(output_dir),
        "--cache-dir", str(args.cache_dir),
        "--report-json", str(report_path),
    ]
    log_path = output_dir / "replay_runner.log"
    with open(log_path, "w", encoding="utf-8") as log:
        completed = subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT)
    if completed.returncode != 0:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the cache-only replay "
            f"exited {completed.returncode}; see the runner log in the "
            "gitignored output directory (a cache miss aborts loudly)"
        )
    if not report_path.is_file():
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the replay wrote no "
            "provenance report"
        )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report.get("degraded") or report.get("cache_misses"):
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the replay is degraded "
            "(cache misses were served); a degraded export is not evidence"
        )
    if report.get("live_requests") or report.get("search_log_live_request_lines"):
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the replay recorded a "
            "live request; the sentinel session must make that impossible"
        )

    exports = sorted(
        output_dir.glob("*_blood_relatives.ged"),
        key=lambda path: path.stat().st_mtime,
    )
    if not exports:
        raise SystemExit(
            "s01_death_row_replay_verify: FAILED -- the replay wrote no "
            "blood-relatives GEDCOM export"
        )
    return exports[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify the corrected death-attribution shape on a "
                    "cache-only replay (M094/S01 SC1 + S04 SC2).")
    parser.add_argument("--given", required=True)
    parser.add_argument("--surname", required=True)
    parser.add_argument("--contact", required=True,
                        help="User-Agent contact string; never stored")
    parser.add_argument("--output-dir", type=Path,
                        default=Path("tmp") / "s01_death_replay",
                        help="parent for the fresh, gitignored replay output")
    parser.add_argument("--cache-dir", type=Path, default=Path(".odessa_cache"),
                        help="warm response cache (default .odessa_cache)")
    parser.add_argument("--max-tree-search-depth", type=int, default=1,
                        help="depth matching the warmed corpus (default 1)")
    parser.add_argument("--verify-only-gedcom", type=Path, default=None,
                        help="inspect an existing export instead of replaying")
    args = parser.parse_args(argv)

    if args.verify_only_gedcom is not None:
        result = verify_export(args.verify_only_gedcom)
        counts = "source=verify-only"
    else:
        if not args.cache_dir.is_dir():
            print(
                "s01_death_row_replay_verify: SKIPPED -- no response cache at "
                f"{args.cache_dir}; the replay cannot be served and a live "
                "request is not permitted. Nothing was verified (fresh-clone "
                "loud skip)."
            )
            return 0
        output_dir = _fresh_output_dir(args.output_dir)
        gedcom_path = _run_replay(args, output_dir)
        result = verify_export(gedcom_path)
        report = json.loads((output_dir / "replay_report.json").read_text(encoding="utf-8"))
        counts = (
            f"cache_hits={report.get('cache_hits')} "
            f"cache_misses={report.get('cache_misses')} "
            f"live_requests={report.get('live_requests')}"
        )

    print(
        "s01_death_row_replay_verify: "
        f"verdict={result['verdict']} "
        f"younger={result['younger_xref']} "
        f"younger_deat_lines={result['younger_death_lines']} "
        f"elder={result['elder_xref']} "
        f"elder_deat_lines={result['elder_death_lines']} "
        f"corroboration_note={'yes' if result['corroboration_note'] else 'no'} "
        f"individuals={result['individuals']} "
        f"families={result['families']} "
        f"infants={result['infants']} "
        f"infant_deat={result['infant_deat']} "
        f"infant_xrefs={','.join(result['infant_xrefs'])} "
        f"b_less_deat={result['b_less_deat']} "
        f"phantom_b_less={result['phantom_b_less']} "
        f"father_only_infant_fams={result['father_only_infant_fams']} {counts}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
