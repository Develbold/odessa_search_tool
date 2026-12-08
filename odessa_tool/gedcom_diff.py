"""Semantic diff between two GEDCOM exports of the same crawl.

The hand-rolled writer is deterministic and sorted, and every ``INDI``
carries ``_STID`` (the content-derived stable id) alongside ``_SID`` (the
file-internal ``P<n>`` handle that renumbers on every re-crawl). A semantic
diff keys on ``_STID`` so that renumbering -- which a plain text diff reports
as spurious changes -- is ignored, and only real additions/removals/changes
surface.

Keying:
- **INDI** by ``_STID``. When the same ``_STID`` repeats *within one file*
  (two same-named people with no disambiguating birth/death data), those
  records are disambiguated by ``_SID`` -- a documented limitation: such
  ambiguous people cannot be matched across a renumbering, so they show as
  added/removed rather than silently collapsing into one record.
- **FAM** by its parent pair (``HUSB``+``WIFE`` ``_STID``s), not its ``@F..@``
  xref and not its full member set, so "a child was added" reads as a ``CHIL``
  field change on one stable family rather than one family vanishing and
  another appearing.

Identity resolution is **per file**: ``HUSB``/``WIFE``/``CHIL`` xrefs resolve
through the xref map of the file the record came from. Merging the two files'
maps would resolve a renumbered before side through the after file's
identities and report handle noise (e.g. a spouse swap) as content change.
For the same reason ``HUSB``/``WIFE`` are excluded from FAM field deltas --
they define the key, so a shared key names the same two people, and a
differing handle is renumbering, never a content change.

``_SID``/``FAMC``/``FAMS`` are ignored in field deltas
  (renumbering; family structure is the FAM diff's job). The producing-code
  stamp is a ``1 NOTE`` in the HEAD record, which is never diffed, so it
  needs no ignore rule.
Event tags (``BIRT``/``DEAT``/``EMIG``/...) are compared as presence flags, so
  a person gaining a ``DEAT`` line reads as "DEAT added", not an empty-string
  text change. Remaining FAM members (``CHIL``) are reported by name, not raw
  xref.
Parsing is strict: :func:`parse_gedcom` raises :class:`GedcomParseError` on a
  line outside the grammar. A failing line is never silently skipped, because
  a silently dropped line would read as a spurious removal in a diff.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

#: Tags whose *presence* is the fact, not their (usually empty) value.
_EVENT_TAGS = frozenset({"BIRT", "DEAT", "EMIG", "CHR", "BURI", "MARR", "DIV"})

#: Fields that legitimately differ between two versions and are not real
#: content changes. ``_SID`` renumbers every re-crawl; ``FAMC``/``FAMS`` are
#: family pointers that renumber and whose content is the FAM diff's job.
_IGNORED_FIELDS = frozenset({"_SID", "FAMC", "FAMS"})

#: The FAM field deltas that are pure xref-slot noise. ``HUSB`` and ``WIFE``
#: define the parent-pair key, so a shared key names the same two people and
#: a differing handle is renumbering, never a content change.
_FAM_KEY_TAGS = frozenset({"HUSB", "WIFE"})


class GedcomParseError(ValueError):
    """A line outside GEDCOM's grammar, from :func:`parse_gedcom`.

    Raised rather than silently skipped: a dropped line would read as a
    spurious removal in a diff. Command-line callers catch it and report it
    as a usage/IO error instead of an unhandled traceback.
    """


@dataclass
class Record:
    xref: str
    tag: str
    fields: dict[str, list[str]] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)

    def name(self) -> str:
        names = self.fields.get("NAME", [])
        return names[0] if names else ""


@dataclass
class FieldChange:
    tag: str
    before: list[str] | None
    after: list[str] | None


@dataclass
class RecordChange:
    key: str | tuple[str, ...]  # INDI: _STID; FAM: parent-pair _STIDs
    kind: str  # "added" | "removed" | "changed"
    label: str
    fields: list[FieldChange] = field(default_factory=list)


@dataclass
class GedcomDiff:
    indis: list[RecordChange] = field(default_factory=list)
    fams: list[RecordChange] = field(default_factory=list)


def parse_gedcom(text: str) -> list[Record]:
    """Parse a GEDCOM file into level-0 records (sub-records as tag->values).

    Raises :class:`GedcomParseError` on a line outside the grammar -- a level
    token that is not an integer, a bare level token with no tag, or a
    sub-line arriving before any level-0 record.
    """
    records: list[Record] = []
    cur: Record | None = None
    for raw in text.splitlines():
        if not raw.strip():
            continue
        parts = raw.split(" ", 2)
        try:
            level = int(parts[0])
        except ValueError as exc:
            raise GedcomParseError(f"level is not an integer, in line {raw!r}") from exc
        if len(parts) < 2:
            raise GedcomParseError(f"no tag, in line {raw!r}")
        if level == 0:
            if len(parts) >= 3 and parts[1].startswith("@"):
                xref, tag = parts[1], parts[2]
            else:
                xref, tag = "", parts[1]
            cur = Record(xref, tag)
            records.append(cur)
        else:
            if cur is None:
                raise GedcomParseError(f"line before any level-0 record: {raw!r}")
            tag = parts[1]
            value = parts[2] if len(parts) > 2 else ""
            cur.fields.setdefault(tag, []).append(value)
        cur.lines.append(raw)
    return records


def _stid(rec: Record) -> str:
    vals = rec.fields.get("_STID")
    return vals[0] if vals else ""


def _display_name(rec: Record) -> str:
    """The NAME value with GEDCOM surname slashes stripped: ``Anna /Stumpp/``
    -> ``Anna Stumpp``."""
    return rec.name().replace("/", "").strip()


def _duplicate_stids(records: list[Record]) -> set[str]:
    counts = Counter(_stid(rec) for rec in records)
    return {stid for stid, count in counts.items() if stid and count > 1}


def _indi_key(rec: Record, duplicate_stids: set[str]) -> str:
    stid = _stid(rec)
    if not stid:
        return rec.fields.get("_SID", [rec.xref])[0]
    if stid in duplicate_stids:
        sid = rec.fields.get("_SID", [rec.xref])[0]
        return f"{stid}@{sid}"
    return stid


def _field_delta(
    before: Record,
    after: Record,
    resolve_before=None,
    resolve_after=None,
    ignore_tags: frozenset = frozenset(),
) -> list[FieldChange]:
    """Field-level changes between two same-key records.

    ``resolve_before``/``resolve_after`` map a field value to its display
    form (family members: handle -> name). They are applied per file: the two
    exports use their own xref maps, so a renumbered before side never
    resolves through the after file's identities.
    """
    changes: list[FieldChange] = []
    for tag in sorted(set(before.fields) | set(after.fields)):
        if tag in _IGNORED_FIELDS or tag in ignore_tags:
            continue
        if tag in _EVENT_TAGS:
            b_present = tag in before.fields
            a_present = tag in after.fields
            if b_present != a_present:
                changes.append(FieldChange(
                    tag,
                    ["present"] if b_present else None,
                    ["present"] if a_present else None,
                ))
        else:
            bv = before.fields.get(tag)
            av = after.fields.get(tag)
            if resolve_before is not None and bv is not None:
                bv = [resolve_before(v) for v in bv]
            if resolve_after is not None and av is not None:
                av = [resolve_after(v) for v in av]
            if bv != av:
                changes.append(FieldChange(tag, bv, av))
    return changes


def _diff_records(
    before: dict[str, Record],
    after: dict[str, Record],
    resolve_before=None,
    resolve_after=None,
    ignore_tags: frozenset = frozenset(),
) -> list[RecordChange]:
    changes: list[RecordChange] = []
    for key in sorted(set(before) - set(after)):
        rec = before[key]
        changes.append(RecordChange(key, "removed", _display_name(rec) or key))
    for key in sorted(set(after) - set(before)):
        rec = after[key]
        changes.append(RecordChange(key, "added", _display_name(rec) or key))
    for key in sorted(set(before) & set(after)):
        delta = _field_delta(
            before[key], after[key],
            resolve_before, resolve_after, ignore_tags,
        )
        if delta:
            rec = after[key]
            changes.append(RecordChange(key, "changed", _display_name(rec) or key, delta))
    return changes


def diff_gedcom(before_text: str, after_text: str) -> GedcomDiff:
    """Diff two GEDCOM exports, returning the semantic changes.

    ``before`` and ``after`` are the raw file contents. The result separates
    individual (``indis``) and family (``fams``) changes, each an
    added/removed/changed entry.
    """
    before = parse_gedcom(before_text)
    after = parse_gedcom(after_text)

    # Per-file identity maps: the same handle can denote different people in
    # each file once renumbering happens, so a shared map would resolve the
    # before side through the after file's identities and turn handle noise
    # into reported content changes.
    xref_name_b = {
        rec.xref: _display_name(rec)
        for rec in before
        if rec.tag == "INDI" and rec.xref
    }
    xref_name_a = {
        rec.xref: _display_name(rec)
        for rec in after
        if rec.tag == "INDI" and rec.xref
    }
    stid_of_b = {
        rec.xref: _stid(rec) for rec in before
        if rec.tag == "INDI" and rec.xref and _stid(rec)
    }
    stid_of_a = {
        rec.xref: _stid(rec) for rec in after
        if rec.tag == "INDI" and rec.xref and _stid(rec)
    }
    # ``_STID`` is content-derived, so one _STID means one identity across
    # both files; the map is safe to share. Before is read first so a removed
    # family labels with the name its own file gave.
    stid_name: dict[str, str] = {}
    for rec in before + after:
        if rec.tag == "INDI" and _stid(rec) and _stid(rec) not in stid_name:
            stid_name[_stid(rec)] = _display_name(rec)

    indis_b = [r for r in before if r.tag == "INDI"]
    indis_a = [r for r in after if r.tag == "INDI"]
    dup_b = _duplicate_stids(indis_b)
    dup_a = _duplicate_stids(indis_a)
    indis = _diff_records(
        {_indi_key(r, dup_b): r for r in indis_b},
        {_indi_key(r, dup_a): r for r in indis_a},
    )

    fams_b = [r for r in before if r.tag == "FAM"]
    fams_a = [r for r in after if r.tag == "FAM"]

    def fam_key(rec: Record, stid_of: dict[str, str]) -> tuple[str, ...]:
        parents = []
        for tag in ("HUSB", "WIFE"):
            for xref in rec.fields.get(tag, []):
                parents.append(stid_of.get(xref, xref))
        return tuple(sorted(parents))

    def fam_label(key: tuple[str, ...]) -> str:
        return " & ".join(stid_name.get(s, s) for s in key)

    fams = _diff_records(
        {fam_key(r, stid_of_b): r for r in fams_b},
        {fam_key(r, stid_of_a): r for r in fams_a},
        resolve_before=lambda v: xref_name_b.get(v, v),
        resolve_after=lambda v: xref_name_a.get(v, v),
        ignore_tags=_FAM_KEY_TAGS,
    )
    # _diff_records used the raw FAM xref/empty as label; replace with the
    # parent-pair names (FAM records have no NAME of their own).
    for change in fams:
        change.label = fam_label(change.key) if isinstance(change.key, tuple) else change.label

    return GedcomDiff(indis=indis, fams=fams)
