"""Recognize war-death remarks and read them as a structured DeathContext.

ODESSA family-group sheets and registers keep free text in a remarks
column, and a war death is stated there rather than as a dated ``d.``
event: ``d. in WW``, ``missing in WW``, ``vermisst im 1. Weltkrieg``,
``gefallen``.  ``extraction._parse_remarks`` only reads *dated* ``d.``/
``m.`` remarks, so today those tails are silently dropped.  This module
is the pure, side-effect-free parsing core that recognizes the war-death
forms and maps them to (war, kind, year); extraction and the crawl wire
the result onto the Person (M045/S01/T02).

Recognition deliberately requires **both** a death verb and a
resolvable war, so prose that merely mentions war does not match: the
surname ``Krieg``, ``his father fought in the war`` and ``the war ended
in 1918`` all return ``None``, as does a plain dated death ``d. 1927``.
When no war is named, the stated year/range resolves it (1914-1918 is
World War I, 1939-1945 is World War II); a year outside both periods
leaves the war unresolved and the remark unparsed rather than guessed.

Year text is normalized to an ASCII hyphen for ranges (``1914-1918``)
so downstream export does not have to cope with en/em dashes.
"""

from __future__ import annotations

import re

from .models import DeathContext

WORLD_WAR_I = "World War I"
WORLD_WAR_II = "World War II"

# War references.  World War II is tested first: the ``WW`` alternative
# would otherwise be a tempting prefix, and ``World War II`` must never
# be read as ``World War I``.
_WWII_RE = re.compile(
    r"\b(?:WWII|WW2|World\s+War\s+II|Second\s+World\s+War|"
    r"2\.\s*Weltkrieg|Zweiter\s+Weltkrieg)\b",
    re.IGNORECASE,
)
_WWI_RE = re.compile(
    r"\b(?:WWI|WW1|WW|World\s+War\s+(?:I|1)|First\s+World\s+War|"
    r"Great\s+War|1\.\s*Weltkrieg|Erster\s+Weltkrieg)\b",
    re.IGNORECASE,
)

# Death kinds, most specific first.  "died in captivity" contains
# "died in" and "missing in action" contains "missing in", so captivity
# and missing are tested before the bare died/killed verbs.
_CAPTIVITY_RE = re.compile(
    r"\b(?:died\s+in\s+captivity|d\.\s*in\s+captivity|prisoner\s+of\s+war|"
    r"in\s+Gefangenschaft|Kriegsgefangener|Kriegsgefangene)\b",
    re.IGNORECASE,
)
_KILLED_RE = re.compile(
    r"\b(?:killed\s+in|fell\s+in|gefallen)\b",
    re.IGNORECASE,
)
_MISSING_RE = re.compile(
    r"\b(?:missing\s+in|vermisst)\b",
    re.IGNORECASE,
)
_DIED_RE = re.compile(
    r"\b(?:d\.\s*in|died\s+in|gestorben|verstorben)\b",
    re.IGNORECASE,
)

# A four-digit year, or a four-digit range joined by a dash.  The
# lookarounds keep a year out of a longer run of digits.
_RANGE_RE = re.compile(
    r"(?<!\d)(1[89]\d{2}|20\d{2})\s*[-\u2013\u2014]\s*(1[89]\d{2}|20\d{2})(?!\d)"
)
_YEAR_RE = re.compile(r"(?<!\d)(1[89]\d{2}|20\d{2})(?!\d)")

_WWI_YEARS = (1914, 1918)
_WWII_YEARS = (1939, 1945)


def _kind(remark: str) -> str | None:
    """Return the death kind stated by ``remark``, or None."""
    if _CAPTIVITY_RE.search(remark):
        return "captivity"
    if _KILLED_RE.search(remark):
        return "killed"
    if _MISSING_RE.search(remark):
        return "missing"
    if _DIED_RE.search(remark):
        return "died"
    return None


def _war(remark: str) -> str | None:
    """Return the explicitly named war, or None."""
    if _WWII_RE.search(remark):
        return WORLD_WAR_II
    if _WWI_RE.search(remark):
        return WORLD_WAR_I
    return None


def _year_span(remark: str) -> tuple[str, int, int] | None:
    """Return (display text, start year, end year) for the first year or
    range in ``remark``.  A single year spans itself."""
    match = _RANGE_RE.search(remark)
    if match:
        start, end = int(match.group(1)), int(match.group(2))
        return f"{match.group(1)}-{match.group(2)}", start, end
    match = _YEAR_RE.search(remark)
    if match:
        year = int(match.group(1))
        return match.group(1), year, year
    return None


def _war_from_years(start: int, end: int) -> str | None:
    """Resolve a war from a stated year/range, when it falls inside one
    of the two world-war periods."""
    if start <= _WWI_YEARS[1] and end >= _WWI_YEARS[0]:
        return WORLD_WAR_I
    if start <= _WWII_YEARS[1] and end >= _WWII_YEARS[0]:
        return WORLD_WAR_II
    return None


def parse_war_death(remark: str) -> DeathContext | None:
    """Read ``remark`` as a war-death statement, or return None.

    Pure: no I/O, no logging, no caches.  Both a death kind and a
    resolvable war are required, so a remark that only mentions war (or
    only a year) is not classified as a war death.
    """
    if not remark or not remark.strip():
        return None
    kind = _kind(remark)
    if kind is None:
        return None
    war = _war(remark)
    span = _year_span(remark)
    if war is None and span is not None:
        war = _war_from_years(span[1], span[2])
    if war is None:
        return None
    return DeathContext(war=war, kind=kind, year=span[0] if span else None)
