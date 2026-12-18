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

``parse_plain_death`` covers the war-less, date-less death remark (``died``,
``died as child``, ``vermisst``): it is a death context with the honest
``UNSTATED_WAR`` sentinel, never a birth place.
"""

from __future__ import annotations

import re

from .models import DeathContext

WORLD_WAR_I = "World War I"
WORLD_WAR_II = "World War II"

# A death remark that states a death/disappearance but names no war (and no
# date).  ``DeathContext`` models a death reading without inventing a war;
# this honest sentinel keeps the existing three-part display shape
# ("unstated|died|") while making clear the record named no war.  Exporters
# must not print it as a CAUS war (see gedcom_export).
UNSTATED_WAR = "unstated"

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


# A remark that states ONLY a death/disappearance, with no date and no war:
# "died", "died as child", "gestorben", "vermisst", "missing", "†".  Anchored
# at the start on a word boundary so a place such as "Diedenhofen" can never
# match, and the caller passes one comma-separated remark part at a time.
# A dated tail ("died 1890") is handled by the caller as a dated death, not
# here.
_BARE_DEATH_RE = re.compile(
    r"^(?:(?:died|gest\.?|gestorben|verstorben|vermisst|missing|killed|"
    r"gefallen)\b|\u2020)",
    re.IGNORECASE,
)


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


def parse_plain_death(remark: str) -> DeathContext | None:
    """Read a war-less, date-less death remark as an unstated-war context.

    ``"died"``, ``"died as child"``, ``"gestorben"``, ``"vermisst"`` and
    ``"missing"`` state that the person died or disappeared but name neither
    a war nor a date.  Such a remark is a death context, never a birth
    place; the dated ``d.`` form and war remarks are handled elsewhere.  A
    remark naming a war returns ``None`` here (``parse_war_death`` owns it).
    """
    if not remark or not remark.strip() or _war(remark) is not None:
        return None
    if not _BARE_DEATH_RE.match(remark.strip()):
        return None
    if re.match(r"(?i)^(?:vermisst|missing)\b", remark.strip()):
        kind = "missing"
    elif re.match(r"(?i)^(?:killed|gefallen)\b", remark.strip()):
        kind = "killed"
    else:
        kind = "died"
    return DeathContext(war=UNSTATED_WAR, kind=kind)


def _war(remark: str) -> str | None:
    """Return the explicitly named war, or None."""
    if _WWII_RE.search(remark):
        return WORLD_WAR_II
    if _WWI_RE.search(remark):
        return WORLD_WAR_I
    return None


def war_reference(text: str) -> str | None:
    """Return the war named in ``text``, or None -- the name-only half of
    :func:`parse_war_death`, for a caller that already knows the death verb.

    ``extraction._parse_remarks`` reads a dated death remark ("d. 1917 in
    WWI") through its dated ``d.`` path; the tail after ``in`` is a war
    reference, not a place, and this helper lets the caller route it to a
    death context instead of a fabricated place.  Pure: no I/O, no caches.
    """
    return _war(text)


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
