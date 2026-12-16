"""Data models shared across the crawl/extraction/graph/export pipeline."""

from __future__ import annotations

import hashlib
import unicodedata
from dataclasses import dataclass, field, replace
from typing import Literal, Optional

RelationType = Literal["parent-child", "spouse", "sibling"]


@dataclass
class SearchHit:
    """One result entry from an ODESSA search."""

    search_name: str = ""
    category: str = ""
    title: str = ""
    snippet: str = ""
    document_url: str = ""
    places_found: str = ""
    dates_found: str = ""
    names_found: str = ""
    source_query: str = ""
    retrieved_at: str = ""


@dataclass(frozen=True)
class DeathContext:
    """A war-death context parsed out of a remark (M045/S01).

    A remark such as ``d. in WW`` or ``vermisst im 1. Weltkrieg`` states
    more than a date: it says the person died, was killed, or went
    missing in a particular war, sometimes with a year or range.  This
    value object carries that reading without pretending it is a dated
    death -- ``year`` is the stated year/range string (``None`` when the
    remark states none) and is deliberately never merged into
    ``Person.death_year``: a ``missing`` remark is a disappearance, not
    a dated death.

    ``war`` is ``"World War I"`` or ``"World War II"``, or the honest
    ``"unstated"`` sentinel for a death/disappearance remark that names no
    war (``parse_plain_death``); ``kind`` is ``"died"``, ``"killed"``,
    ``"missing"`` or ``"captivity"``.
    Frozen so a parsed context can be shared verbatim between documents
    and merge attempts without one subject's reading leaking into
    another's.
    """

    war: str
    kind: str
    year: Optional[str] = None

    def display_value(self) -> str:
        """The canonical, name-free serialization of this context.

        ``"<war>|<kind>|<year or empty>"`` -- e.g.
        ``"World War I|killed|1918"`` or ``"World War I|missing|"``.
        The review index exports exactly this string as the
        ``death_context`` fact's value, and the harness derives the same
        string when replaying, so a recorded verdict's value compares
        byte-for-byte against the replayed derivation.  Carries no
        given/surname and no verbatim remark (INV-05 review discipline).
        """
        return f"{self.war}|{self.kind}|{self.year or ''}"


#: The scalar fields whose value is DERIVED from the statement store
#: (``Person.statements`` + ``Person.winner``) rather than stored on the
#: Person.  ``death_kind`` is deliberately absent: it is a plain field
#: beside the derived ``death_context`` (it duplicates
#: ``death_context.kind`` for the consumers that want the bare kind).
#: Every write to one of these fields must go through
#: :meth:`Person._append_statement` (or the source-less constructor /
#: ``_assign_scalar`` path that funnels into it) -- a direct attribute
#: assignment outside ``models.py`` is rejected by the source scan in
#: ``tests/test_fact_statements.py``.
#:
#: ``emigration_destination`` (M062/S01) joins the vital fields: a
#: children-row remark shaped ``to Canada`` / ``nach Caucasus`` states
#: where the child went, not where they were born, so it needs a
#: statement slot of its own beside ``birth_place`` rather than being
#: folded into it.  Its value is the destination text as the document
#: wrote it; the matched row is the statement's evidence, exactly like
#: every other claim.
#:
#: ``name`` and ``name_surname`` (M005/T001) are the first non-vital kinds:
#: a document's own claim about who a person is.  ``name`` carries the
#: stated given-name text and ``name_surname`` the stated full
#: "given surname" text; both mint through the same funnel and carry the
#: same per-statement citation as every vital claim.  They are appended
#: (never inserted) so every serializer that iterates this tuple in order
#: keeps the eight vital kinds first, exactly as it read them before.
#: Names compare by NFC code points, case-sensitive (E1): the funnel
#: normalizes these two kinds to NFC before dedup and id derivation, so
#: the encoding a source used never changes a claim's identity.
STATEMENT_FIELDS: tuple[str, ...] = (
    "birth_year",
    "birth_place",
    "death_year",
    "death_place",
    "sex",
    "death_context",
    "emigration_destination",
    "emigration_year",
    "name",
    "name_surname",
)

#: The appended name kinds (M005/T001).  Only these two statement values are
#: NFC-normalized by the funnel: names compare by NFC code points,
#: case-sensitive (E1), while every vital kind keeps its source spelling
#: byte-for-byte.
_NAME_STATEMENT_FIELDS: frozenset[str] = frozenset({"name", "name_surname"})


def split_person_name(raw: str) -> tuple[str, str]:
    """Heuristically split 'Given [Middle] Surname' or 'Surname, Given'
    into (given, surname). Assumes Western given-then-surname ordering
    when no comma is present; wrong for patronymics/compound surnames,
    which is a documented limitation, not a bug. A None or blank raw
    (a family-sheet row can carry an absent spouse cell) is unsplittable
    and yields ("", ""), the marker callers already skip on.

    Lives beside the name statement kinds so the extractor and the graph
    mint a name from the same split (the graph has only the candidate's
    composed ``raw_name`` at mint time).
    """
    if not raw:
        return "", ""
    raw = raw.strip().rstrip(".")
    if not raw:
        return "", ""
    if "," in raw:
        surname, _, given = raw.partition(",")
        return given.strip(), surname.strip()
    words = raw.split()
    if len(words) == 1:
        return "", words[0]
    return " ".join(words[:-1]), words[-1]


def stated_name_parts(raw_name: str) -> tuple[str, str]:
    """The (given, full stated name) text a mention's source states.

    The full form is the source's two name parts joined as the rest of the
    engine composes display names; a mention that yields only one part has
    no complete name and returns two empty strings, so it never mints a
    half name (M005/T001, N2).  The source's wording rides through
    unchanged -- :meth:`Person._append_statement` is where names are
    NFC-normalized (E1), not the caller.
    """
    given, surname = split_person_name(raw_name)
    if not given or not surname:
        return "", ""
    return given, f"{given} {surname}"


#: Process-wide write tally for the funnel (M065/S01/T04).  The crawl resets
#: it when a run starts and logs one summary line when the run ends, so the
#: question "did this run grow the statement store, and how much of the write
#: traffic was deduped re-reads?" is answerable without naming a person or a
#: value.  Counts only (INV-05 review discipline).
_statement_write_counts: dict[str, int] = {"appended": 0, "deduped": 0}


def reset_statement_write_counts() -> None:
    """Zero the process-wide funnel tally (called once per crawl run)."""
    _statement_write_counts["appended"] = 0
    _statement_write_counts["deduped"] = 0


def statement_write_counts() -> tuple[int, int]:
    """``(appended, deduped)`` since the last reset.

    ``appended`` counts claims new to their person's store; ``deduped``
    counts calls whose ``(field, value, document_url)`` key already existed
    -- a re-read, including one that only grows the claim's evidence tuple.
    """
    return _statement_write_counts["appended"], _statement_write_counts["deduped"]


def statement_value_text(value: object) -> str:
    """The name-free text form of a statement value.

    Strings are returned verbatim; a :class:`DeathContext` uses its
    canonical ``display_value()`` serialization, the same string the
    review export writes as the ``death_context`` fact's value.  This is
    the form ``FactStatement``'s stable id hashes and the form later
    export slices render.
    """
    if isinstance(value, DeathContext):
        return value.display_value()
    return str(value)


@dataclass(frozen=True)
class FactStatement:
    """One document's claim about one vital field (M065/S01, D195).

    A statement is one distinct ``(field, value, document_url)`` claim --
    the grain settled in D195: re-reading a document appends nothing (the
    claim already exists), while a second document restating the same
    value is a new statement, and two different values from one document
    remain two statements so a within-document disagreement cannot be
    lost.

    ``evidence`` collects that document's matched rows for this claim: a
    tuple of the existing :class:`FactSource` payloads (never a second
    evidence vocabulary), deduped on ``(evidence_text, note)``.  A
    re-parse that isolates another row for the same claim grows the tuple
    in place instead of appending a statement.

    ``statement_id`` is the in-run handle (unique within one graph: the
    person's own id prefix plus a per-person serial, so a statement moved
    by an identity merge keeps its id and cannot collide); ``stable_id``
    is the run-independent content id of the CLAIM -- derived only from
    ``(field, value, document_url)``, so it survives evidence growth and
    matches across a re-crawl.  Two different people citing the same
    document for the same field/value share a ``stable_id``: the claim is
    the same claim.

    ``value`` is the model's value for the field (for the two place
    fields that is the caller-canonicalized spelling the export already
    uses -- canonicalization stays a merge-policy concern, not a model
    one).  Frozen: a statement is a record of what a document said, never
    an editable slot.
    """

    field: str
    value: object
    document_url: str
    evidence: tuple[FactSource, ...] = ()
    statement_id: str = ""
    stable_id: str = ""

    def value_text(self) -> str:
        """The value as name-free text (see :func:`statement_value_text`)."""
        return statement_value_text(self.value)


def _claim_stable_id(field_name: str, value: object, document_url: str) -> str:
    """The run-independent content id of a ``(field, value, document)``
    claim.  Deliberately excludes the evidence tuple: a re-parse that
    adds a matched row to an existing claim must not change the id a
    previous run bound to."""
    payload = "\x1f".join((field_name, statement_value_text(value), document_url))
    return "F" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _merge_statement_evidence(
    existing: tuple[FactSource, ...], incoming: tuple[FactSource, ...],
) -> tuple[FactSource, ...]:
    """Union two evidence tuples, deduped on ``(evidence_text, note)``
    (D195).  Returns ``existing`` unchanged when nothing new arrived, so
    a re-read can be detected by identity."""
    if not incoming:
        return existing
    merged = list(existing)
    seen = {(item.evidence_text, item.note) for item in merged}
    for item in incoming:
        key = (item.evidence_text, item.note)
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    if len(merged) == len(existing):
        return existing
    return tuple(merged)


@dataclass(init=False)
class Person:
    """A person node in the family graph.

    A person may accumulate multiple given-name/surname spellings as more
    sources are found; ``primary_given``/``primary_surname`` are the
    spelling used when the person was first created.

    Vital values are DERIVED (M065/S01).  ``statements`` is the one source
    of truth for a stated value -- keyed by ``(field, value,
    document_url)`` and holding a :class:`FactStatement` per distinct
    claim -- and ``winner`` maps each field to the ``statement_id`` that
    currently supplies the scalar.  The fields in
    :data:`STATEMENT_FIELDS` are properties resolving through that
    pointer (their setters exist only for the provenance-less compatibility
    path below); ``death_kind`` stays a plain field beside them.  One
    mutation funnel (:meth:`_append_statement`) keeps the pointer, the
    dedup key and the memoized reads consistent, so a value exists once
    and every citing document survives the merge.

    ``__init__`` keeps accepting the vital fields as keyword arguments
    (the graph's provenance-less copy sites pass them) and translates each
    into a SOURCE-LESS statement (``document_url`` empty): a copy states
    no new document, exactly like today's provenance-less copy semantics.
    """

    id: str
    primary_given: str
    primary_surname: str
    given_names: set[str] = field(default_factory=set)
    surnames: set[str] = field(default_factory=set)
    # Structured war-death reading of a remark, when one was recognized
    # (M045).  ``death_kind`` duplicates ``death_context.kind`` for the
    # common case where a consumer wants the bare kind; both stay None
    # for a plain death, so existing output is unchanged.  First-wins
    # merge provenance lives in ``fact_provenance`` via crawl.py.
    death_kind: Optional[str] = None
    # M094/S01 T03: the origin a death register's ``Birthplace``/``Born``
    # column stated for the death this identity carries (the register's
    # origin signal, ``PersonFact.origin_birth_place``).  A plain field
    # beside the derived death vitals, like ``death_kind``: it is
    # corroboration provenance for the death, not a vital claim of its own,
    # so it has no statement slot and never reaches an exporter.  It
    # travels with the death facts (split copy, duplicate merge, the
    # post-crawl death moves) and is what makes the order-independent
    # parent-origin backstop able to compare the DEATH'S origin against a
    # parent's recorded birth place instead of the event place.
    death_origin_place: Optional[str] = None
    notes: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    depth_discovered: int = 0
    # Per vital-fact field (birth_year, birth_place, death_year,
    # death_place, sex, death_context): which document supplied the value
    # that won the merge, and the matched source text that states it
    # (R015/R016).  Kept as the winning-value citation (unchanged through
    # S01); the full per-document statement list lives in ``statements``.
    # Populated only through PersonGraph.merge_person_attrs' fact_sources
    # argument, exactly when a value actually wins the merge; a field
    # whose winning value arrived without provenance is simply absent
    # from here (never fabricated).
    fact_provenance: dict[str, FactSource] = field(default_factory=dict)
    # The statement store (M065/S01, D195): one FactStatement per distinct
    # (field, value, document_url) claim, in arrival order.  Mutate only
    # through _append_statement / _forget_statements, which keep the id
    # index and the memo counter in lockstep.
    statements: dict[tuple[str, object, str], FactStatement] = field(
        default_factory=dict
    )
    # Per field: the statement_id that supplies the derived scalar.
    winner: dict[str, str] = field(default_factory=dict)
    _statement_by_id: dict[str, FactStatement] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _value_cache: dict[str, tuple[tuple[Optional[str], int], object]] = field(
        default_factory=dict, init=False, repr=False, compare=False
    )
    _statement_version: int = field(default=0, init=False, repr=False, compare=False)
    _next_statement_serial: int = field(default=0, init=False, repr=False, compare=False)

    def __init__(
        self,
        id: str,
        primary_given: str,
        primary_surname: str,
        given_names: Optional[set[str]] = None,
        surnames: Optional[set[str]] = None,
        *,
        sex: Optional[str] = None,
        birth_year: Optional[str] = None,
        birth_place: Optional[str] = None,
        death_year: Optional[str] = None,
        death_place: Optional[str] = None,
        death_context: Optional[DeathContext] = None,
        death_kind: Optional[str] = None,
        death_origin_place: Optional[str] = None,
        emigration_destination: Optional[str] = None,
        emigration_year: Optional[str] = None,
        notes: Optional[list[str]] = None,
        sources: Optional[list[str]] = None,
        depth_discovered: int = 0,
        fact_provenance: Optional[dict[str, FactSource]] = None,
        statements: Optional[dict[tuple[str, object, str], FactStatement]] = None,
        winner: Optional[dict[str, str]] = None,
    ) -> None:
        self.id = id
        self.primary_given = primary_given
        self.primary_surname = primary_surname
        self.given_names = set(given_names) if given_names else set()
        self.surnames = set(surnames) if surnames else set()
        self.death_kind = death_kind
        self.death_origin_place = death_origin_place
        self.notes = list(notes) if notes else []
        self.sources = list(sources) if sources else []
        self.depth_discovered = depth_discovered
        self.fact_provenance = dict(fact_provenance) if fact_provenance else {}
        self.statements = dict(statements) if statements else {}
        self.winner = dict(winner) if winner else {}
        self._statement_by_id = {}
        self._value_cache = {}
        self._statement_version = 0
        self._next_statement_serial = 0
        self._reindex_statements()
        # The graph's provenance-less copy sites pass the vital values as
        # keywords; each becomes a source-less statement (no document), so
        # a copy never fabricates a citation and keeps today's exact
        # copy-the-value semantics.
        for field_name, value in (
            ("sex", sex),
            ("birth_year", birth_year),
            ("birth_place", birth_place),
            ("death_year", death_year),
            ("death_place", death_place),
            ("death_context", death_context),
            ("emigration_destination", emigration_destination),
            ("emigration_year", emigration_year),
        ):
            if value is not None and value != "":
                self._assign_scalar(field_name, value)

    # -- derived scalar reads -------------------------------------------

    def _derived(self, field_name: str):
        """Resolve a statement-backed field through the winner pointer.

        Memoized on ``(winner statement id, statement version)``: any
        append, evidence growth, removal or winner change moves at least
        one of the two keys, so a stale answer is impossible even when a
        caller writes ``winner`` directly (a new statement id is a
        different cache key).  A field with no winner reads ``None``; the
        statements themselves are never silently dropped by a read.
        """
        statement_id = self.winner.get(field_name)
        cache_key = (statement_id, self._statement_version)
        cached = self._value_cache.get(field_name)
        if cached is not None and cached[0] == cache_key:
            return cached[1]
        statement = (
            self._statement_by_id.get(statement_id) if statement_id else None
        )
        value = statement.value if statement is not None else None
        self._value_cache[field_name] = (cache_key, value)
        return value

    @property
    def statement_version(self) -> int:
        """Monotone counter bumped by every statement-store change; the
        memoized derived reads are keyed on it.  Read-only."""
        return self._statement_version

    @property
    def sex(self) -> Optional[str]:
        return self._derived("sex")

    @sex.setter
    def sex(self, value: Optional[str]) -> None:
        self._assign_scalar("sex", value)

    @property
    def birth_year(self) -> Optional[str]:
        return self._derived("birth_year")

    @birth_year.setter
    def birth_year(self, value: Optional[str]) -> None:
        self._assign_scalar("birth_year", value)

    @property
    def birth_place(self) -> Optional[str]:
        return self._derived("birth_place")

    @birth_place.setter
    def birth_place(self, value: Optional[str]) -> None:
        self._assign_scalar("birth_place", value)

    @property
    def death_year(self) -> Optional[str]:
        return self._derived("death_year")

    @death_year.setter
    def death_year(self, value: Optional[str]) -> None:
        self._assign_scalar("death_year", value)

    @property
    def death_place(self) -> Optional[str]:
        return self._derived("death_place")

    @death_place.setter
    def death_place(self, value: Optional[str]) -> None:
        self._assign_scalar("death_place", value)

    @property
    def death_context(self) -> Optional[DeathContext]:
        return self._derived("death_context")

    @death_context.setter
    def death_context(self, value: Optional[DeathContext]) -> None:
        self._assign_scalar("death_context", value)

    @property
    def emigration_destination(self) -> Optional[str]:
        """Where a children-row emigration remark says the child went
        (M062/S01): the destination text the document stated, or None.
        A distinct field from ``birth_place`` -- a row shaped
        ``to Canada`` is a migration remark, never a birthplace."""
        return self._derived("emigration_destination")

    @emigration_destination.setter
    def emigration_destination(self, value: Optional[str]) -> None:
        self._assign_scalar("emigration_destination", value)

    @property
    def emigration_year(self) -> Optional[str]:
        """The year a dated emigration remark ("m. <name>, 1910 to
        <destination>") states, as its own literal -- or None. A distinct
        field from ``emigration_destination``: the whole-cell "to Canada"
        shape has a destination but no year."""
        return self._derived("emigration_year")

    @emigration_year.setter
    def emigration_year(self, value: Optional[str]) -> None:
        self._assign_scalar("emigration_year", value)

    @property
    def name(self) -> Optional[str]:
        """The given-name text a document stated for this person
        (M005/T001), or None.

        ``name`` and ``name_surname`` are the first name-backed statement
        kinds: every stating document keeps its own claim in
        ``statements``, and this derived read resolves the first one that
        won.  Names compare by NFC code points, case-sensitive (E1); the
        statement funnel stores the NFC form, so the source's encoding
        never changes which claim a read resolves."""
        return self._derived("name")

    @name.setter
    def name(self, value: Optional[str]) -> None:
        self._assign_scalar("name", value)

    @property
    def name_surname(self) -> Optional[str]:
        """The full stated "given surname" text a document stated for this
        person (M005/T001), or None.

        ``name`` carries the given-name part and this field the complete
        stated name, exactly as the source's cells read (NFC).  Neither is
        the person's identity: identity stays the opaque stable id (E1)."""
        return self._derived("name_surname")

    @name_surname.setter
    def name_surname(self, value: Optional[str]) -> None:
        self._assign_scalar("name_surname", value)

    # -- the one statement funnel ---------------------------------------

    def _reindex_statements(self) -> None:
        """Rebuild the statement-id index and the per-person serial from
        ``statements``.  Used by ``__init__`` after a pre-populated store
        arrives (a copy) so the next minted id cannot collide."""
        self._statement_by_id = {
            statement.statement_id: statement
            for statement in self.statements.values()
        }
        prefix = f"{self.id}:S"
        serial = 0
        for statement_id in self._statement_by_id:
            if statement_id.startswith(prefix):
                tail = statement_id[len(prefix):]
                if tail.isdigit():
                    serial = max(serial, int(tail))
        self._next_statement_serial = serial

    def _append_statement(
        self,
        field_name: str,
        value: object,
        *,
        document_url: str = "",
        evidence: tuple[FactSource, ...] = (),
    ) -> FactStatement:
        """The single mutation funnel for the statement store.

        Dedups on ``(field, value, document_url)`` (D195): an existing
        claim keeps its id and stable id, and its evidence tuple grows in
        place with the rows this call brought (deduped on
        ``(evidence_text, note)``).  A new claim gets a fresh in-run
        ``statement_id`` and a content-derived ``stable_id``.

        Returns the statement that now represents the claim, and bumps
        ``statement_version`` only when the store actually changed, so a
        re-read that appends nothing also invalidates nothing.  Appending
        never moves the winner; the caller sets the pointer separately
        (see :meth:`_set_winner`) so a losing statement is still recorded.
        Every call also tallies into the process-wide appended/deduped
        counters the crawl's one-per-run summary line reports.
        """
        if field_name not in STATEMENT_FIELDS:
            raise ValueError(
                f"{field_name!r} is not a statement-backed field; "
                f"expected one of {STATEMENT_FIELDS}"
            )
        if field_name in _NAME_STATEMENT_FIELDS and isinstance(value, str):
            # E1: names compare by NFC code points, case-sensitive.  Two
            # encodings of the same name (composed / decomposed) are one
            # claim and one stable id; case differences stay distinct.
            value = unicodedata.normalize("NFC", value)
        if value is None or value == "":
            raise ValueError(
                f"a statement must state a value (field {field_name!r})"
            )
        key = (field_name, value, document_url)
        existing = self.statements.get(key)
        if existing is not None:
            _statement_write_counts["deduped"] += 1
            merged_evidence = _merge_statement_evidence(existing.evidence, evidence)
            if merged_evidence is not existing.evidence:
                updated = replace(existing, evidence=merged_evidence)
                self.statements[key] = updated
                self._statement_by_id[updated.statement_id] = updated
                self._statement_version += 1
                return updated
            return existing
        self._next_statement_serial += 1
        _statement_write_counts["appended"] += 1
        statement = FactStatement(
            field=field_name,
            value=value,
            document_url=document_url,
            evidence=_merge_statement_evidence((), evidence),
            statement_id=f"{self.id}:S{self._next_statement_serial}",
            stable_id=_claim_stable_id(field_name, value, document_url),
        )
        self.statements[key] = statement
        self._statement_by_id[statement.statement_id] = statement
        self._statement_version += 1
        return statement

    def _set_winner(self, field_name: str, statement_id: str) -> None:
        """Point a field's derived value at one of its statements."""
        if self.winner.get(field_name) == statement_id:
            return
        self.winner[field_name] = statement_id
        self._statement_version += 1

    def _clear_winner(self, field_name: str) -> None:
        """Forget which statement supplies a field (the field reads None).

        The statements themselves stay: they record what documents said.
        Removing them is an explicit act (:meth:`_forget_statements`), used
        by the withholder so a withdrawn value cannot reappear."""
        if self.winner.pop(field_name, None) is not None:
            self._statement_version += 1

    def _forget_statements(self, field_name: str) -> tuple[FactStatement, ...]:
        """Remove every statement for one field, returning them.

        Used where the model must stop asserting a value at all (the
        withholder): demoting the winner is not enough, because a later
        derived read of a lower-priority statement would resurrect a
        value the graph proved wrong."""
        removed = tuple(
            statement
            for key, statement in self.statements.items()
            if key[0] == field_name
        )
        for statement in removed:
            del self.statements[(statement.field, statement.value, statement.document_url)]
            self._statement_by_id.pop(statement.statement_id, None)
        self._clear_winner(field_name)
        if removed:
            self._statement_version += 1
        return removed

    def _assign_scalar(self, field_name: str, value: object) -> None:
        """Provenance-less scalar assignment: append a SOURCE-LESS statement
        (empty ``document_url``) and point the field at it, or clear the
        pointer when ``value`` is empty.

        This is the compatibility path for the constructor's vital keywords
        and for code that copies a derived scalar without stating a new
        document.  The graph's merge/plurality/identity paths are being
        converted to append real statements and set the winner; until a
        path is converted it keeps today's exact value semantics through
        here.
        """
        if value is None or value == "":
            self._clear_winner(field_name)
            return
        statement = self._append_statement(field_name, value)
        self._set_winner(field_name, statement.statement_id)

    # -- statement queries ----------------------------------------------

    def statements_for(self, field_name: str) -> list[FactStatement]:
        """Every statement for one field, in arrival order."""
        return [
            statement
            for statement in self.statements.values()
            if statement.field == field_name
        ]

    def winner_statement(self, field_name: str) -> Optional[FactStatement]:
        """The statement the derived value comes from, or None."""
        statement_id = self.winner.get(field_name)
        return self._statement_by_id.get(statement_id) if statement_id else None

    def display_name(self) -> str:
        return f"{self.primary_given} {self.primary_surname}".strip()


@dataclass
class Evidence:
    """The source text/location a relationship claim was extracted from.

    ``note`` carries a parser-added provenance annotation that is NOT
    part of ``snippet_text`` -- the snippet stays a plain substring of
    the stored response text, the note is display-only context.
    """

    document_url: str
    search_name: str
    category: str
    snippet_text: str
    pattern_name: str
    note: str = ""
    # Same-name spouse-endpoint provenance (M060/S03). On a spouse edge
    # built from a RelationCandidate, these carry the candidate's OWN
    # stated reading -- which person the mention resolved onto and the
    # birth data its row stated for that person. They are identity
    # provenance only: never merged into person attributes, never cited
    # as a fact, never exported as evidence text. The post-crawl
    # ``reconcile_family_consistency`` spouse repair reads them to decide
    # whether the endpoint the edge was resolved onto still matches the
    # row, after a later document has split the same-name group further.
    # ``candidate_person_id`` is the endpoint the mention resolved onto
    # when the edge was built (so the repair never has to guess which side
    # of the symmetric edge the row describes); the two data fields are
    # the candidate's own birth data only -- record-context data (D074) is
    # deliberately excluded because it states nothing about this row.
    candidate_person_id: str | None = None
    candidate_birth_year: str | None = None
    candidate_birth_place: str | None = None
    # The register row's OTHER parent cell, carried on a parent-child edge
    # built from a ``register_child`` candidate. The crawl only records it;
    # ``crawl._complete_register_parent_pairs`` reads it after the queue is
    # drained to complete the row's parent pair (see that function for why
    # the edge must not be added during the walk). None for every other
    # edge, including the completed edge itself.
    co_parent_name: str | None = None


@dataclass
class FactSource:
    """The document a vital-fact value came from and the matched source
    text that states it (R015/R016).

    ``evidence_text`` is the matched row when the parser could isolate
    one (a family-sheet or register row), the block snippet where it
    could not (D030: row where isolable, block snippet elsewhere), and
    the empty string when the layer that supplied the value had no text
    to attribute -- an honest gap, exported as an empty TEXT line rather
    than a fabricated citation.

    ``note`` carries parser-added provenance annotations that are NOT
    part of the source text (e.g. a surname-inference marker): it is
    exported and displayed next to the evidence, but never participates
    in matching the snippet against the stored document text.
    """

    document_url: str
    evidence_text: str
    note: str = ""


@dataclass(frozen=True, order=True)
class ParentStatement:
    """What one record's own row states about one parent cell (M068/S02).

    The identity split's parent-pair comparison used to read node ids, so a
    repeat mention whose pair differed only by *which duplicate node*
    resolved minted a new identity even though the row said exactly the
    same thing (the Alide failure: three re-reads resolved one row's parent
    names to three different node sets).  A statement is the row's own
    reading, never a node's: the parent's canonical (variant-table
    resolved) name -- ``person_identity_key``'s comparison vocabulary, so
    INV-02's name-only matching still decides -- plus the birth year/place
    as *this row* states them.

    Deliberately pure data: no normalization imports here, so ``graph`` can
    build statements without a circular import.  Frozen and orderable so a
    frozenset of statements is the whole comparison; equality is the
    statement-vs-statement test the guard needs.

    ``birth_year`` is the extracted 3-4 digit year (never a date string) and
    ``birth_place`` the normalized place; both are None when the row states
    nothing for that parent.
    """

    given: str
    surname: str
    birth_year: int | None = None
    birth_place: str | None = None


@dataclass
class Relationship:
    """A typed edge between two people.

    For ``parent-child``, ``person_a`` is the parent and ``person_b`` is
    the child. For ``spouse``/``sibling`` the edge is symmetric.

    ``parent_statement`` is the record's own statement about this parent
    cell (M068/S02), persisted on the parent-child index edge at record
    time so it cannot drift when the parent node is later merged.  It is
    only meaningful for ``parent-child`` edges and defaults to None so
    every existing positional construction stays valid.
    """

    type: RelationType
    person_a: str
    person_b: str
    confidence: float
    evidence: Evidence
    parent_statement: ParentStatement | None = None


@dataclass
class RelationCandidate:
    """A relative mention pulled out of document text by extraction.py,
    before it has been resolved into a Person / Relationship pair."""

    raw_name: str
    relation_type: RelationType
    role: str
    confidence: float
    pattern_name: str
    evidence_snippet: str
    document_url: str
    # The named relative's own birth data, when the source directly
    # provides it (e.g. a family-group-sheet spouse row) -- lets identity
    # matching split two different same-named people apart instead of
    # blending them, the same way it already does for parent-child
    # facts. None for prose-pattern matches, which never carry this.
    birth_year: str | None = None
    birth_place: str | None = None
    # The row the named relative's own birth data was read from, where
    # the source has one: a family-sheet husband:/wife: row, or the sheet
    # row a child's marriage remark takes its spouse's data from. The
    # crawl cites it for the relative's birth data (R015), because
    # ``evidence_snippet`` is the whole block the mention was found in.
    # Empty when ``evidence_snippet`` is itself the text that states the
    # data (a register row, a prose window, a non-Bessarabian record
    # line), which the crawl then cites.
    birth_evidence_text: str = ""
    # D074 record-context birth data, identity-resolution ONLY: the birth
    # data stated for this canonical name elsewhere in the same record,
    # attached at emission when the mention's own row states none (own
    # data always wins). Never merged into person attributes, never cited
    # as evidence, never exported. None for prose-pattern matches (which
    # carry no sheet/row to key a record-context lookup against).
    context_birth_year: str | None = None
    context_birth_place: str | None = None
    # A register child row's own birth year when this candidate is the
    # row's parent-couple spouse derivation (register_spouse). It lets the
    # crawl apply the same parent-vs-child sanity check that already
    # rejects the row's register_child edge, so an impossible parent is
    # not still married to the other parent (M046/S01). None for every
    # other pattern, including family-sheet spouse rows.
    register_child_birth_year: str | None = None
    # Explicit endpoint identity for the named relative (M050/S03). Folded
    # into get_or_create_person exactly like PersonFact.identity_suffix:
    # the crawl prefers it over resolving identity from the candidate's
    # birth data, so a date-less register row still lands on the identity
    # its stable signal (the resolved parent pair) describes instead of
    # fusing onto whichever same-named node is the default. Never
    # displayed, exported, or merged into person attributes -- resolution
    # only, like every other identity suffix. None for prose-pattern
    # matches and for rows whose own birth data is the identity signal.
    identity_suffix: str | None = None
    # Provenance of ``identity_suffix``: "birth-data" | "parent-pair" |
    # "birth-data-conflict". Diagnostic only (the ledger line and tests
    # read it); it never selects an identity by itself.
    identity_source: str | None = None
    # How a register parent-cell candidate matched the subject's name
    # (M050/S04). "exact" means the cell's resolved full name normalizes
    # to the subject's full name byte-for-byte (``normalize_name``, no
    # variant-table folding); "variant" means it only matched through the
    # variant table, so the edge still needs corroboration before crawl
    # admits it. None for every non-register-parent-cell candidate.
    parent_match_mode: str | None = None
    # The row's OTHER parent cell. A register parent-cell candidate always
    # carries it: for a ``variant`` match crawl's corroboration gate reads
    # it, and for every match the crawl completes the row's parent pair from
    # it (see ``crawl._complete_register_parent_pair``) so one register row's
    # child keeps BOTH stated parents instead of only the visited one. None
    # for prose-pattern matches, which carry no parent columns.
    co_parent_name: str | None = None
    # Every full-name spelling the SOURCE itself states for this named
    # relative, when it states more than one (M070/S04). A family-sheet
    # children row's ``m. <Given> (<AltGiven>)<Surname>`` remark states two
    # spellings of one person, so identity reconciliation may key on either
    # -- the record's own words, never a similarity comparison (INV-02).
    # Empty for every candidate whose source states a single spelling.
    alternate_names: tuple[str, ...] = ()
    # True when this candidate is a mention that may only RECONCILE -- it can
    # never mint a person or an edge on its own (M070/S04). A children row's
    # remark-only ``m. <name>`` mention is such a one: the sheet's own spouse
    # row is the authority for that person, so the remark either reopens a
    # node already recorded for the subject or is dropped. This is what
    # makes a bare spelling structurally unable to mint a false wife.
    reconciliation_only: bool = False


@dataclass
class FamilyGroup:
    """A derived GEDCOM-shaped family unit: zero or one husband, zero or
    one wife, zero or more children. Partial families (missing a spouse)
    are valid and expected given messy source data."""

    id: str
    husb_id: Optional[str] = None
    wife_id: Optional[str] = None
    child_ids: list[str] = field(default_factory=list)
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)
    marriage_year: Optional[str] = None
    marriage_place: Optional[str] = None
    # Per marriage field (marriage_year, marriage_place): which document
    # supplied the value that won the merge, and the matched source text
    # that states it (R016/R031) -- the family-level analogue of
    # Person.fact_provenance, carried from PersonGraph._marriage_provenance
    # so the GEDCOM MARR path can emit SOUR/PAGE/TEXT citations.
    # Populated only for fields whose winning value actually recorded
    # provenance; a field absent from here is an honest gap.
    marriage_provenance: dict[str, FactSource] = field(default_factory=dict)
