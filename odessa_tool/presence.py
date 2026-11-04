"""Presence seam: identity-true "is this person present in the previous
export" lookups, shared by S02 (held-text recovery) and S03
(presence-avoidant seeding).

The seam reuses ``review_harness.load_review_export`` (which validates
the index, resolves the documents dir, and computes ``person_keys`` via
``normalization.person_identity_key``) and answers one question -- is a
person genuinely present, under an exact identity key -- without ever
guessing.

Identity is exact throughout (INV-02, D-08): the key is the
variant-table-resolved ``(given, surname)`` pair from
``person_identity_key``, never a fuzzy match.  Birth-data splits are
honored structurally: two same-key persons differ only by an identity
suffix, and both appear under the shared key; the caller disambiguates
which split a recall names by their own vital facts (birth_year /
birth_place), never by edit distance.

Presence means the person carries at least one vital fact OR at least one
relationship/marriage edge.  A bare exact-key node -- the
searched-but-empty shape: a person the run seeded and searched but from
whom no fact or edge survived -- is NOT presence (MEM320, MEM309):
presence alone is never recovery, and a present-but-empty node is not a
person the previous run actually learned anything about.

This module is read-only: it imports the review stack, reads the export,
and returns values.  It writes nothing.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from . import review_harness
from .normalization import PersonKey

if TYPE_CHECKING:
    # Imported under TYPE_CHECKING only: presence is imported by crawl, and
    # crawl is imported by review_replay, which review_harness imports --
    # importing ReviewExport at runtime here would close that cycle and
    # raise ImportError. The name is used in annotations only (string under
    # ``from __future__ import annotations``), never at runtime.
    from .review_harness import ReviewExport


def load_previous_export(output_dir, export_base_name: str) -> ReviewExport | None:
    """Load the previous review export, or None on a cold run.

    The previous export is ``<output_dir>/<export_base_name>_review.json``
    (the same path the exporter writes).  An absent index is a clean "no
    previous export" sentinel -- never an exception: a cold run has no held
    text to recover from and no presence to seed against, so the seam
    answers None and the caller short-circuits to byte-identical cold
    behavior.
    """
    index_path = Path(output_dir) / f"{export_base_name}_review.json"
    if not index_path.exists():
        return None
    return review_harness.load_review_export(index_path)


def present_person_ids(export: ReviewExport) -> set[str]:
    """The person ids genuinely present in the export.

    A person counts as present when they carry at least one vital fact OR
    appear as an endpoint of at least one relationship/marriage edge.  A
    bare exact-key node (empty facts, no edges) is NOT presence (MEM320,
    MEM309): a node with nothing to show is not a person the previous run
    actually learned about.
    """
    index = export.index
    edge_endpoints: set[str] = set()
    for rel in index["relationships"]:
        edge_endpoints.add(rel["person_a"])
        edge_endpoints.add(rel["person_b"])
    for marriage in index["marriages"]:
        edge_endpoints.add(marriage["person_a"])
        edge_endpoints.add(marriage["person_b"])

    present: set[str] = set()
    for person in index["people"]:
        pid = person["id"]
        if person.get("facts") or pid in edge_endpoints:
            present.add(pid)
    return present


def presence_by_identity_key(export: ReviewExport) -> dict[tuple[str, str], list[str]]:
    """Map each variant-resolved identity key to the present person ids
    carrying it, so S03's seed gate can test a name in one lookup.

    The key is the ``(given, surname)`` pair of the export's own
    ``person_keys`` (``person_identity_key``: normalize + variant table,
    D-08 exact, never fuzzy -- INV-02).  Same-named split identities share
    one key and both appear in its list; the caller disambiguates them by
    their own vital facts, never by edit distance.

    Only present persons are indexed (a bare exact-key node is not
    presence), so a name maps to present ids only.
    """
    present = present_person_ids(export)
    by_key: dict[tuple[str, str], list[str]] = {}
    for person in export.index["people"]:
        pid = person["id"]
        if pid not in present:
            continue
        key = export.person_keys[pid]
        by_key.setdefault((key.given, key.surname), []).append(pid)
    return by_key


def identity_key_for(export: ReviewExport, person_id: str) -> PersonKey:
    """The ``(given, surname)`` PersonKey for a present person.

    The same exact-key machinery the crawl used to attach facts
    (``person_identity_key``: normalize + variant table, D-08 exact, never
    fuzzy -- INV-02), read straight from the export's computed
    ``person_keys``.
    """
    return export.person_keys[person_id]


def audit_failing_keys(output_dir, export_base_name: str) -> set[tuple[str, str]]:
    """The still-failing loop-integrity bucket keys from the previous run's
    verify-present audit JSON.

    Reads ``<output_dir>/<export_base_name>_presence_missing_audit.json``
    (the §31 --verify-present report) and returns the set of
    ``(canonical_given, canonical_surname)`` keys whose verdict is
    ``fix-insufficient`` -- the bucket that subsumes escalated / policy-traced
    loop readings: a person present in the export but whose facts fail to
    cite held text, linked-gedcom is false, or the family graph is missing.

    Best-effort by design: an absent or corrupt JSON returns an empty set,
    never raises -- the caller's presence-avoidant gate then falls back to
    presence-seam-only (present -> suppress, absent -> seed).

    The keys are already lowercased canonical identity keys from
    ``person_identity_key``, so they compare directly against the gate's
    canonical tuples (no normalization here -- D-08 exact, never fuzzy).
    """
    audit_path = Path(output_dir) / f"{export_base_name}_presence_missing_audit.json"
    try:
        text = audit_path.read_text(encoding="utf-8")
    except OSError:
        return set()
    try:
        report = json.loads(text)
    except ValueError:
        return set()

    failing: set[tuple[str, str]] = set()
    for person in report.get("persons") or []:
        if person.get("verdict") != "fix-insufficient":
            continue
        given = person.get("canonical_given")
        surname = person.get("canonical_surname")
        if isinstance(given, str) and isinstance(surname, str):
            failing.add((given, surname))
    return failing
