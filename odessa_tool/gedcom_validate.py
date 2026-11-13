"""Read-only structural validation of a written GEDCOM file.

The writer (``gedcom_export.py``) is hand-rolled, so nothing except the
exported file itself proves that every cross-reference it emits resolves.
This module reads a file back and reports what is structurally wrong with
it -- it never writes, rewrites or repairs the file. That keeps the
validator usable as an acceptance check on an export someone already has:
a failing check names the record and the reference, and the file is still
byte-for-byte what was written.

Two classes of finding, because they mean different things:

* **errors** make the file structurally unusable -- a ``FAMC``/``FAMS``
  pointing at a missing ``FAM``, a ``HUSB``/``WIFE``/``CHIL`` pointing at a
  missing ``INDI``, a citation pointing at a missing ``SOUR``, a ``FAM``
  with no members, an ``INDI`` without the unique ``_SID`` record identity
  (M052/S03), a duplicate or ambiguous ``_SID``, a duplicate level-0 xref, a
  malformed line. An error is a defect; the report's ``ok`` is false.
* **warnings** are allowed-but-notable. The only one today is a repeated
  ``_STID``: that tag is the *content* binding (``person_stable_id``), so
  two same-named people with no disambiguating birth/death data legitimately
  share one. A consumer that wants to address one exact record must use
  ``_SID`` instead. Reporting the group -- rather than failing on it -- is
  what lets the check stay on in CI without re-failing a correct split
  same-name export.

The report shape is a plain dict::

    {
        "ok": bool,
        "errors": [{"code": ..., "message": ..., "record": ...}, ...],
        "warnings": [...],
        "counts": {
            "indi": int,                  # INDI records
            "fam": int,                   # FAM records
            "sour": int,                  # SOUR records
            "unique_sid": int,            # distinct non-empty _SID values
            "duplicate_stid_groups": int, # _STID values shared by >1 INDI
        },
        "path": str,
    }

Parsing is deliberately tolerant (a malformed line becomes an error and
the rest of the file is still read, undecodable bytes are replaced) because
a validator that raises halfway through is less useful than one that
reports every problem it can see. ``path`` itself is the one thing that
raises: a missing/unreadable file is the caller's error, not a finding
about the GEDCOM.

GEDCOM 5.5.1 grammar used here::

    level [xref] tag [value]        # xref is "@X@" and only on level 0

References are xref pointers: a value that starts with ``@`` (and is not
``@@``, the writer's escape for a literal ``@``) names another record.
``0 @S1@ SOUR``/``1 SOUR odessa_tool`` in HEAD shows why the leading ``@``
test matters -- a bare source name is not a pointer and is not checked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

# level is 0-99 in GEDCOM; tag names are alphanumeric plus the custom "_".
_LINE_RE = re.compile(
    r"^(?P<level>\d{1,2})"
    r"(?: (?P<xref>@[^@ ]+@))?"
    r" (?P<tag>[A-Za-z0-9_]+)"
    r"(?: ?(?P<value>.*))?$"
)
_XREF_RE = re.compile(r"^@[^@ ]+@$")

# The reference tags checked, and where each must resolve to.
_INDI_TO_FAM_TAGS = ("FAMC", "FAMS")
_FAM_TO_INDI_TAGS = ("HUSB", "WIFE", "CHIL")


@dataclass(frozen=True)
class ValidationIssue:
    """One finding. ``record`` is the level-0 xref it belongs to, if any."""

    code: str
    message: str
    record: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {"code": self.code, "message": self.message, "record": self.record}


@dataclass
class _Record:
    """A level-0 record and its subordinate lines, in file order."""

    tag: str
    xref: str | None
    line_no: int
    lines: list[tuple[int, int, str, str]] = field(default_factory=list)

    def values(self, tag: str) -> list[str]:
        return [value for _, _, line_tag, value in self.lines if line_tag == tag]

    def label(self) -> str:
        return f"{self.tag} {self.xref}" if self.xref else self.tag


def _parse(text: str) -> tuple[list[_Record], list[ValidationIssue]]:
    """Split the file into level-0 records, collecting parse findings.

    A line that does not match the grammar, or a subordinate line before
    any level-0 record, is an error but never aborts the parse -- one bad
    line must not hide the rest of the report."""
    records: list[_Record] = []
    issues: list[ValidationIssue] = []
    current: _Record | None = None

    # A UTF-8 BOM is not part of the first line's grammar.
    text = text.lstrip("\ufeff")

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        match = _LINE_RE.match(line)
        if match is None:
            issues.append(ValidationIssue(
                "malformed_line",
                f"line {line_no} does not match the GEDCOM level/tag grammar: {line!r}",
            ))
            continue
        level = int(match.group("level"))
        tag = match.group("tag").upper()
        value = (match.group("value") or "").strip()
        if level == 0:
            current = _Record(tag=tag, xref=match.group("xref"), line_no=line_no)
            records.append(current)
            continue
        if current is None:
            issues.append(ValidationIssue(
                "orphan_line",
                f"line {line_no} is at level {level} but no level-0 record precedes it",
            ))
            continue
        current.lines.append((line_no, level, tag, value))

    return records, issues


def _index(
    records: list[_Record],
) -> tuple[dict[str, _Record], dict[str, _Record], dict[str, _Record], list[ValidationIssue]]:
    """Map xref -> record per record type, flagging duplicate xrefs.

    GEDCOM xrefs share one namespace, so a duplicate is an error even when
    the two records are of different types. The first record wins the map
    entry, which keeps the rest of the report deterministic."""
    by_xref: dict[str, _Record] = {}
    indi: dict[str, _Record] = {}
    fam: dict[str, _Record] = {}
    sour: dict[str, _Record] = {}
    issues: list[ValidationIssue] = []
    for record in records:
        if record.xref is None:
            continue
        if record.xref in by_xref:
            first = by_xref[record.xref]
            issues.append(ValidationIssue(
                "duplicate_xref",
                f"xref {record.xref} is reused by {record.tag} at line "
                f"{record.line_no} (first defined by {first.tag} at line "
                f"{first.line_no})",
                record.xref,
            ))
            continue
        by_xref[record.xref] = record
        if record.tag == "INDI":
            indi[record.xref] = record
        elif record.tag == "FAM":
            fam[record.xref] = record
        elif record.tag == "SOUR":
            sour[record.xref] = record
    return indi, fam, sour, issues


def _check_sids(
    indi: dict[str, _Record],
) -> tuple[dict[str, list[str]], list[ValidationIssue]]:
    """Collect ``_SID`` ownership and report missing/duplicated ids.

    ``_SID`` is the unique within-file record identity, so a missing one
    leaves a record a consumer cannot address and a repeated one (across
    records, or twice in one record) makes the identity ambiguous. Both are
    errors. ``_STID`` is *not* checked for uniqueness here -- see
    :func:`_check_stids`."""
    owners: dict[str, list[str]] = {}
    errors: list[ValidationIssue] = []
    for xref, record in indi.items():
        sids = [value for value in record.values("_SID") if value]
        if not sids:
            errors.append(ValidationIssue(
                "missing_sid",
                f"{record.label()} has no _SID (unique record identity)",
                xref,
            ))
            continue
        if len(set(sids)) > 1:
            errors.append(ValidationIssue(
                "multiple_sid",
                f"{record.label()} carries more than one _SID: "
                f"{', '.join(sorted(set(sids)))}",
                xref,
            ))
        for sid in sids:
            owners.setdefault(sid, []).append(xref)

    for sid in sorted(owners):
        holders = owners[sid]
        if len(holders) > 1:
            where = ", ".join(sorted(set(holders)))
            errors.append(ValidationIssue(
                "duplicate_sid",
                f"_SID {sid} is not unique: shared by {where}",
                holders[0],
            ))
    return owners, errors


def _check_stids(indi: dict[str, _Record]) -> tuple[int, list[ValidationIssue]]:
    """Report repeated ``_STID`` values as warnings, not errors.

    ``_STID`` is content-derived and may legitimately repeat (two distinct
    Person nodes whose names and vital data are identical). The count is the
    number of values carried by more than one record -- the size of the
    "split same-name identity" set, which is exactly what a reviewer wants
    to see."""
    owners: dict[str, list[str]] = {}
    for xref, record in indi.items():
        for stid in record.values("_STID"):
            if stid:
                owners.setdefault(stid, []).append(xref)

    warnings: list[ValidationIssue] = []
    groups = 0
    for stid in sorted(owners):
        holders = sorted(set(owners[stid]))
        if len(holders) > 1:
            groups += 1
            warnings.append(ValidationIssue(
                "duplicate_stid",
                f"_STID {stid} is shared by {', '.join(holders)} "
                f"(allowed: it is the content binding; use _SID to address a record)",
                holders[0],
            ))
    return groups, warnings


def _check_indi_to_fam_refs(
    indi: dict[str, _Record], fam: dict[str, _Record],
) -> list[ValidationIssue]:
    """Every ``FAMC``/``FAMS`` must point at a ``FAM`` record in the file.

    A missing target means the file claims a family link it cannot show --
    a child with no parents, or a marriage that vanished. It is an error
    rather than a dropped line (INV-03's shape: reject the edge, never
    silently accept it)."""
    errors: list[ValidationIssue] = []
    for xref, record in indi.items():
        for line_no, _level, tag, value in record.lines:
            if tag not in _INDI_TO_FAM_TAGS:
                continue
            problem = _resolve(value, fam, "FAM")
            if problem is None:
                continue
            errors.append(ValidationIssue(
                "dangling_fam",
                f"{record.label()} {tag} at line {line_no} {problem}",
                xref,
            ))
    return errors


def _check_fam_refs(
    fam: dict[str, _Record], indi: dict[str, _Record],
) -> list[ValidationIssue]:
    """``HUSB``/``WIFE``/``CHIL`` must resolve to an ``INDI``, and a
    ``FAM`` with no members at all is an error."""
    errors: list[ValidationIssue] = []
    for xref, record in fam.items():
        member_values = [
            value
            for tag in _FAM_TO_INDI_TAGS
            for value in record.values(tag)
            if value
        ]
        if not member_values:
            errors.append(ValidationIssue(
                "empty_fam",
                f"{record.label()} has no members (no HUSB/WIFE/CHIL)",
                xref,
            ))
        for tag in _FAM_TO_INDI_TAGS:
            for value in record.values(tag):
                problem = _resolve(value, indi, "INDI")
                if problem is not None:
                    errors.append(ValidationIssue(
                        "dangling_indi",
                        f"{record.label()} {tag} {problem}",
                        xref,
                    ))
    return errors


def _check_sour_refs(
    records: dict[str, _Record], sour: dict[str, _Record],
) -> list[ValidationIssue]:
    """Every ``SOUR`` line whose value is an xref pointer must resolve.

    The test is the value shape, not the presence of the tag alone: HEAD's
    ``1 SOUR odessa_tool`` names a source instead of pointing at one, and a
    value starting with the writer's ``@@`` escape is literal text. Only a
    single-``@`` value is a pointer, so ``2 SOUR @S9@`` is caught while a
    bare source name is not."""
    errors: list[ValidationIssue] = []
    for xref, record in records.items():
        for line_no, _level, tag, value in record.lines:
            if tag != "SOUR":
                continue
            if not value.startswith("@") or value.startswith("@@"):
                continue
            problem = _resolve(value, sour, "SOUR")
            if problem is not None:
                errors.append(ValidationIssue(
                    "dangling_sour",
                    f"{record.label()} {tag} at line {line_no} {problem}",
                    xref,
                ))
    return errors


def _resolve(value: str, targets: dict[str, _Record], kind: str) -> str | None:
    """Return a problem description for one reference value, or ``None``.

    Empty/malformed values are reported separately from dangling ones so
    the message says which it is; both block the reference."""
    if not value:
        return f"has an empty {kind} reference"
    if not _XREF_RE.match(value):
        return f"has a malformed {kind} reference {value!r} (expected @X@)"
    if value not in targets:
        return f"references missing {kind} {value}"
    return None


def _check_scope(
    indi: dict[str, _Record], only_person_ids: set[str],
) -> list[ValidationIssue]:
    """Optional scope check: every exported ``INDI``'s ``_SID`` must be in
    the requested person set.

    A dangling check cannot catch an out-of-scope person (the person *is*
    in the file), so a scoped export is verified by its own id set. This
    is the ``only_person_ids`` half of ``write_gedcom``'s contract; the
    other half -- a ``HUSB``/``WIFE``/``CHIL`` naming a person who has no
    INDI record -- is already a dangling-reference error, so it needs no
    separate check. A requested id that is absent from the file is not an
    error: a scope may legitimately name someone the graph never had
    (the kinship closure degenerates to an empty scope for an unknown
    origin)."""
    errors: list[ValidationIssue] = []
    allowed = {str(pid) for pid in only_person_ids}
    for xref, record in indi.items():
        sids = [value for value in record.values("_SID") if value]
        for sid in sids:
            if sid not in allowed:
                errors.append(ValidationIssue(
                    "out_of_scope_indi",
                    f"{record.label()} has _SID {sid}, which is outside the "
                    f"requested person set",
                    xref,
                ))
    return errors


def validate_gedcom(
    path: str | Path,
    only_person_ids: set[str] | None = None,
) -> dict:
    """Validate the GEDCOM file at ``path`` and return the report dict.

    Read-only: the file is opened for reading exactly once and nothing is
    written. ``only_person_ids``, when given, additionally asserts that
    every ``INDI`` in the file carries a ``_SID`` from that set (see
    :func:`_check_scope`).

    Raises ``FileNotFoundError``/``OSError`` for an unreadable path -- that
    is a caller error, not a finding about the file's structure."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    records, errors = _parse(text)
    indi, fam, sour, index_errors = _index(records)
    errors.extend(index_errors)

    sid_owners, sid_errors = _check_sids(indi)
    errors.extend(sid_errors)

    duplicate_stid_groups, warnings = _check_stids(indi)

    errors.extend(_check_indi_to_fam_refs(indi, fam))
    errors.extend(_check_fam_refs(fam, indi))
    # Citations live on INDI and FAM records alike; one pass over both keeps
    # the "every pointer resolves" rule in a single place.
    errors.extend(_check_sour_refs({**indi, **fam}, sour))
    if only_person_ids is not None:
        errors.extend(_check_scope(indi, only_person_ids))

    counts = {
        "indi": len(indi),
        "fam": len(fam),
        "sour": len(sour),
        "unique_sid": len(sid_owners),
        "duplicate_stid_groups": duplicate_stid_groups,
    }
    return {
        "ok": not errors,
        "errors": [issue.as_dict() for issue in errors],
        "warnings": [issue.as_dict() for issue in warnings],
        "counts": counts,
        "path": str(path),
    }
