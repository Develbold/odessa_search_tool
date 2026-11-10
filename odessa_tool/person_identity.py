"""Path-independent person identity: the content key and its stable id.

``P<n>`` ids come from :meth:`PersonGraph._new_id` -- they are
discovery-order handles that a re-crawl renumbers and recycles onto a
different person, which is M048's root cause.  This module defines the
cross-crawl identity instead: the INV-02 name key extended with the
person's disambiguating birth/death data, rendered as a deterministic
sha1 content digest (D150).

The contract, part by part:

- **Name**: :func:`normalization.person_identity_key` -- normalization
  plus the curated variant table, exact match only, never edit distance
  (INV-02).  Display casing is irrelevant: the key normalizes case on
  its own.
- **Disambiguating data**: each of ``birth_year``, ``birth_place``,
  ``death_year``, ``death_place`` canonicalized exactly the way
  ``graph._canonical_identity_suffix`` canonicalizes an identity suffix
  -- a 3-4 digit year run read out of any date text, otherwise the
  place folded through :func:`normalization.normalize_place`.  That
  helper is *pinned* here as a copy rather than imported, so this
  module does not need networkx and ``graph.py`` is not edited in this
  slice; the S03 test battery (T02, ``tests/test_person_identity.py``)
  pins the copy in agreement with the graph helper (S04 promotes the
  real helper).
- **Stable id**: sha1 over a NUL-joined, version-tagged payload of
  those canonical parts -- a pure function of the person's exported
  content (primary given/surname, birth year/place, death year/place),
  never of discovery order.

Boundaries: this module is deliberately **not** imported by crawl,
export or review -- S04 wires the stable id in.  It has no side effects
and never touches the network.  The only file it reads is the shipped
``name_variants.json``, loaded once and memoized, when the caller does
not supply a ``variant_table``; :func:`normalization.normalize_place`
makes the same read for places.

Residual limit, stated rather than hidden: two genuinely different
people with the same name *and* the same stated birth/death data, or
two same-named people with no birth/death data at all, derive the same
stable id.  Duplicates for a human to merge are INV-02's deliberate
choice (never guess a split); S03's census measures this rate on a
corpus instead of asserting it away.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache

from .normalization import (
    VariantTable,
    load_variant_table,
    normalize_place,
    person_identity_key,
)

__all__ = [
    "PersonIdentityKey",
    "canonical_identity_datum",
    "identity_key",
    "stable_person_id",
]

#: Version tag folded into every digest payload.  Bump only when the
#: meaning of the canonical parts changes -- a bump deliberately re-mints
#: every stable id (and therefore invalidates every cross-crawl binding).
_IDENTITY_PAYLOAD_VERSION = "person-identity-v1"

#: The machinery's own year reader, pinned from ``graph._extract_year``:
#: one 3-4 digit run out of any date text.  Deliberately identical, so a
#: bare year, a full date and a noisy year stated for one person's birth
#: all canonicalize to the same datum.
_YEAR_RE = re.compile(r"(\d{3,4})")


def _extract_year(text: str | None) -> int | None:
    if not text:
        return None
    match = _YEAR_RE.search(text)
    return int(match.group(1)) if match else None


@lru_cache(maxsize=1)
def _shipped_variant_table() -> VariantTable:
    """The shipped variant table, loaded once and memoized.

    The same data :class:`normalization.VariantTable` and
    ``graph.get_or_create_person`` key on, so a stable id derived without
    an explicit table still folds the curated name spellings the crawl
    folds.  Cached separately from ``normalization``'s own memo because
    that one is private and this module must not depend on a private
    symbol; the parsed payload is ~25 KB, so the duplication is bounded.
    """
    return load_variant_table()


def canonical_identity_datum(value: str | None) -> str | None:
    """One disambiguating datum in the identity's one canonical form.

    Mirrors ``graph._canonical_identity_suffix``: a year is compared
    through the machinery's own extraction (one 3-4 digit run out of any
    date text), a place through :func:`normalization.normalize_place`
    (case/punctuation folding plus the curated place groups), and the
    result is the stated year when there is one, the normalized place
    otherwise.  No edit distance, ever (INV-02).

    One deliberate refinement over the graph helper: blank or valueless
    input (``""``, whitespace, pure punctuation) is reported as
    "not stated" (``None``) instead of an empty string, so an exported
    empty CSV cell and a missing value are one identity rather than two.
    For every value that carries information the two agree.
    """
    if value is None:
        return None
    year = _extract_year(value)
    if year is not None:
        return str(year)
    return normalize_place(value) or None


@dataclass(frozen=True)
class PersonIdentityKey:
    """The full content key behind a stable person id.

    ``given``/``surname`` are already normalized and variant-resolved
    (the INV-02 name key); the four remaining fields are each in
    :func:`canonical_identity_datum` form, or ``None`` when not stated.
    Frozen and value-comparable, so two mentions of one person produce
    equal keys -- and therefore equal :attr:`stable_id` -- regardless of
    which crawl order surfaced them.
    """

    given: str
    surname: str
    birth_year: str | None = None
    birth_place: str | None = None
    death_year: str | None = None
    death_place: str | None = None

    @property
    def name_key(self) -> tuple[str, str]:
        """The INV-02 ``(given, surname)`` key, before disambiguation."""
        return (self.given, self.surname)

    @property
    def is_matchable(self) -> bool:
        """D-08: a key missing either name part must never be used for
        identity matching (two rows sharing only a surname are not one
        person).  The stable id is still derivable, so measuring tools
        can count these rows, but a caller that merges by identity must
        check this first."""
        return bool(self.given) and bool(self.surname)

    def payload(self) -> str:
        """The exact digest input.

        NUL-joined and positional: normalization strips every character
        but letters/digits/space, so a NUL can never occur inside a part
        and the encoding is unambiguous.  Positional keeps ``birth_year``
        and ``birth_place`` distinct even when both canonicalize to the
        same year text.  The version tag makes a future meaning change
        re-mint ids instead of silently reusing old ones.
        """
        return "\x00".join(
            (
                _IDENTITY_PAYLOAD_VERSION,
                self.given,
                self.surname,
                self.birth_year or "",
                self.birth_place or "",
                self.death_year or "",
                self.death_place or "",
            )
        )

    @property
    def stable_id(self) -> str:
        """The full sha1 hex digest of :meth:`payload` (40 lowercase chars).

        Full rather than truncated: truncation saves bytes at the cost of
        collision probability, and this id is the cross-crawl identity.
        Not a security boundary -- the same non-adversarial content-id
        role sha1 already plays elsewhere in this package.
        """
        return hashlib.sha1(self.payload().encode("utf-8")).hexdigest()


def identity_key(
    given: str,
    surname: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
    variant_table: VariantTable | None = None,
) -> PersonIdentityKey:
    """Derive the path-independent identity key for one person.

    Pure: the result depends only on the arguments plus the shipped
    variant data.  ``variant_table=None`` means the shipped table (so
    the result matches what the crawl's identity index would key),
    loaded once and memoized; pass an explicit table to vary it.
    """
    table = _shipped_variant_table() if variant_table is None else variant_table
    name = person_identity_key(given, surname, table)
    return PersonIdentityKey(
        given=name.given,
        surname=name.surname,
        birth_year=canonical_identity_datum(birth_year),
        birth_place=canonical_identity_datum(birth_place),
        death_year=canonical_identity_datum(death_year),
        death_place=canonical_identity_datum(death_place),
    )


def stable_person_id(
    given: str,
    surname: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
    variant_table: VariantTable | None = None,
) -> str:
    """The deterministic, path-independent id for one person's content.

    Two calls with identical content return the identical id; a differing
    birth year (or a differing name, or a differing place) returns a
    different id.  The id never depends on ``P<n>`` numbering, discovery
    order, crawl strategy, or which document mentioned the person first.
    """
    return identity_key(
        given,
        surname,
        birth_year=birth_year,
        birth_place=birth_place,
        death_year=death_year,
        death_place=death_place,
        variant_table=variant_table,
    ).stable_id
