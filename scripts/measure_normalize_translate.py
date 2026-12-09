"""Before/after wall-clock for the M090/S02 ``normalize_name`` rewrite.

``normalize_name`` replaced its per-character combining-mark genexpr with an
ASCII fast-path (``raw.isascii()`` skips NFKD + mark-stripping entirely) plus a
``str.translate`` deletion table on the non-ASCII path. The rewrite is
cost-only: ``tests/test_normalize_translate.py`` is the byte-identity pin. This
script answers the other half of the question -- did it actually remove the
profile's hot loop? -- by measuring the OLD genexpr pipeline and the NEW
implementation in-process on the same synthetic load and printing both walls
plus the speed-up factor.

Because the rewrite replaced the old implementation in place, the before half
is a verbatim inline copy of the pre-M090/S02 body (``_reference_normalize``),
not an import. Both sides therefore run in this process, on this machine, in
this one invocation -- the only comparison the numbers support.

The load is synthetic and name-free by construction (INV-05): numbered
``Surname####``/``Given####`` tokens in fixed-width register-row-shaped strings
(the profile's ~105-char load), seeded deterministically, with a small accented
fraction so the non-ASCII path is exercised too. Nothing is read from disk, no
HTTP/cache layer is constructed, and no name, timestamp or path is printed --
only integer counts, walls in milliseconds and the derived factor.

Each timed pass clears ``normalize_name``'s memo first and calls the function on
unique strings, so the NEW side pays the same recompute work as the memo-free
OLD side: an apples-to-apples function-body comparison rather than a memo-hit
measurement. Every load string is checked against ``_reference_normalize``
before timing (a byte-identical guard); the script exits 0 only when that guard
passes and the measured factor is greater than 1.0.

Run:  python scripts/measure_normalize_translate.py
      python scripts/measure_normalize_translate.py --rows 4000 --repeats 2
"""

from __future__ import annotations

import argparse
import random
import re
import sys
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from odessa_tool.normalization import normalize_name

#: Fixed-width register rows in the profile measured ~105 chars.
_ROW_WIDTH = 105

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

#: One accented row in every this-many exercises the non-ASCII path without
#: steering the ASCII-dominated profile load.
_ACCENT_EVERY = 20


def _reference_normalize(raw: str) -> str:
    """The pre-M090/S02 implementation, verbatim.

    NFKD -> per-character combining-mark genexpr -> lowercase -> the two
    ``re.sub`` tail steps. A local copy on purpose: importing the rewritten
    internals would stop this from being an independent before/after pin.
    """
    if not raw:
        return ""
    decomposed = unicodedata.normalize("NFKD", raw)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    lowered = stripped.lower()
    cleaned = re.sub(r"[^a-z0-9\s]", "", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


def _build_load(rows: int, seed: int) -> list[str]:
    """A deterministic, name-free, register-row-shaped load.

    Numbered tokens only (the sibling measure scripts' ``Given####``/
    ``Surname####`` convention, INV-05): no real personal data can appear, and
    the counter in every row keeps the strings distinct so the memo cannot
    turn a pass into repeated hits.
    """
    rng = random.Random(seed)
    load: list[str] = []
    for index in range(rows):
        day = rng.randint(1, 28)
        month = _MONTHS[rng.randrange(len(_MONTHS))]
        year = rng.randint(1850, 1910)
        accent = "ä" if index % _ACCENT_EVERY == 0 else ""
        row = (
            f"{day:02d} {month} {year}   "
            f"Surname{index:05d}   Given{index:05d}{accent}   "
            f"Place{index % 97:03d}   ev   Bl. {index:06d}   ledig"
        )
        load.append(row.ljust(_ROW_WIDTH))
    return load


def _speedup_factor(old_wall: float, new_wall: float) -> float:
    """``old/new``, clamped to 1.0 for degenerate or non-improving timings.

    A zero/negative measurement, or a run where the new implementation is not
    faster, must not report a fabricated multi-x factor: it reports 1.0, which
    also fails the exit condition below.
    """
    if new_wall <= 0 or old_wall <= new_wall:
        return 1.0
    return old_wall / new_wall


def _time(function, load: list[str], repeats: int, clear_memo: bool = False) -> float:
    """Best-of-``repeats`` wall for one full pass over ``load``.

    The best (minimum) wall is the least noise-prone single number; the memo is
    cleared before every NEW-side repeat so each pass is a cold recompute.
    """
    walls: list[float] = []
    for _ in range(repeats):
        if clear_memo:
            normalize_name.cache_clear()
        started = time.perf_counter()
        for value in load:
            function(value)
        walls.append(time.perf_counter() - started)
    return min(walls)


def _exit_code(byte_identical: bool, speedup: float) -> int:
    """0 only when the byte-identity guard passed and the speed-up is real."""
    return 0 if byte_identical and speedup > 1.0 else 1


def _measure(rows: int = 20000, seed: int = 90, repeats: int = 3) -> dict:
    """Run the guard plus both timed passes and return the name-free record."""
    load = _build_load(rows, seed)
    byte_identical = all(normalize_name(s) == _reference_normalize(s) for s in load)
    normalize_name.cache_clear()
    if load:
        old_wall = _time(_reference_normalize, load, repeats)
        new_wall = _time(normalize_name, load, repeats, clear_memo=True)
        speedup = _speedup_factor(old_wall, new_wall)
    else:
        # No rows means no work: an empty timed window is pure noise, so it is
        # an honest non-measurement rather than a fabricated factor.
        old_wall = new_wall = 0.0
        speedup = 1.0
    normalize_name.cache_clear()
    accented = sum(1 for s in load if not s.isascii())
    return {
        "rows": len(load),
        "accent_rows": accented,
        "byte_identical": byte_identical,
        "old_wall": old_wall,
        "new_wall": new_wall,
        "speedup": speedup,
        "exit_code": _exit_code(byte_identical, speedup),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rows", type=int, default=20000)
    parser.add_argument("--seed", type=int, default=90)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args(argv)

    record = _measure(rows=args.rows, seed=args.seed, repeats=args.repeats)
    # Every line is label + number: name-free and paste-safe (INV-05).
    print("measure: normalize_name_translate")
    print(f"rows: {record['rows']}")
    print(f"accent_rows: {record['accent_rows']}")
    print(f"byte_identical_guard: {1 if record['byte_identical'] else 0}")
    print(f"old_wall_ms: {record['old_wall'] * 1000:.1f}")
    print(f"new_wall_ms: {record['new_wall'] * 1000:.1f}")
    print(f"speedup: {record['speedup']:.2f}")
    return record["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
