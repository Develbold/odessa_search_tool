"""Identity-suffix keys and name-statement minting for the person graph (INV-02: exact name keys, never fuzzy)."""

from __future__ import annotations

import hashlib
from functools import lru_cache

from .graph_vital_agreement import (
    _extract_year,
)
from .models import (
    FactSource,
    ParentStatement,
    Person,
    RelationCandidate,
    stated_name_parts,
)
from .normalization import (
    PersonKey,
    VariantTable,
    load_variant_table,
    normalize_display_casing,
    normalize_name,
    normalize_place,
    person_identity_key,
)


@lru_cache(maxsize=1)
def _shipped_variant_table() -> VariantTable:
    """The shipped variant table, read once per process.

    ``_duplicate_merge_allowed`` accepts an explicit table from the crawl (the
    only production caller); a direct test call that omits it still reads the
    same curated spelling authority rather than silently falling back to a
    narrower rule. Cached here so a per-pair predicate never re-reads the JSON.
    """
    return load_variant_table()


def _canonical_identity_suffix(value: str | None) -> str | None:
    """The identity index's one canonical form for an identity suffix.

    Suffixes reach get_or_create_person from several producers -- a raw
    birth-year string from extraction's same-sheet collision handling,
    the raw birth_year or birth_place resolve_identity_suffix falls back
    to, the "distinct-from-Pn" fallback -- which can state the same
    person's disambiguating data at different shapes: a full date vs the
    bare year, a noisy year, a place with case/punctuation noise.
    Indexing the raw string would mint one Person per stated shape for
    one real person.

    The comparison vocabulary is the machinery's own, not a new
    primitive: a year is compared through _extract_year (which reads one
    3-4 digit run out of any date text -- the same extraction the
    conflict checks use), and a place through normalize_place (which
    folds case/punctuation noise and the curated place groups). The
    suffix simply joins them: the stated year when the value contains
    one, the normalized place otherwise, so two mentions of the same
    person hash to the same index key no matter which shape their facts
    arrived in. No edit distance, ever (INV-02): canonicalization only
    ever merges suffixes whose underlying birth data was already equal
    under exactly these comparisons, and it is idempotent --
    canonicalizing twice yields the same string."""
    if value is None:
        return None
    year = _extract_year(value)
    if year is not None:
        return str(year)
    return normalize_place(value)


def _statement_identity_suffix(statements: frozenset[ParentStatement]) -> str:
    """A stable, year-free identity suffix for one complete parent-pair
    STATEMENT set (M068/S03).

    Before S03 a statement-differing split was keyed on the parents'
    canonical NAMES alone (``parents-<name1>-<name2>``), so two genuinely
    different same-named couples -- the same canonical parent names stated
    with different birth data -- collided on that suffix and folded into
    one identity. The roadmap's criterion #3 wants the split keyed on the
    whole statement, so this token is derived from the statement set
    itself.

    The token must never look like a birth year: ``_canonical_identity_suffix``
    reads the first 3-4 digit run of any suffix as a birth year
    (``_YEAR_RE``), so a numeric hash prefix or the stated years appended
    directly would make the split identity collide with a real year suffix
    (MEM1167). The digest is therefore re-encoded into lowercase letters
    only (``chr(97 + byte % 26)``), which both keeps ``_YEAR_RE`` from ever
    matching and leaves the canonical form (``normalize_name`` folds case
    and strips the hyphen) digit-free, so it can never be read as a birth
    year or a place. Serialization is the sorted statement values --
    given|surname|birth_year|birth_place, None as empty, fields and records
    separated by control characters that cannot appear in a canonical name
    or place -- so the encoding is deterministic across processes (no
    PYTHONHASHSEED dependence) and never compares None with an int (the
    parts are sorted as strings). Not reversible and never exported
    (INV-05): it is an internal identity-index key only."""
    parts = sorted(
        "\x1f".join((
            statement.given or "",
            statement.surname or "",
            "" if statement.birth_year is None else str(statement.birth_year),
            statement.birth_place or "",
        ))
        for statement in statements
    )
    digest = hashlib.sha256("\x1e".join(parts).encode("utf-8")).digest()
    return "statement-" + "".join(chr(97 + byte % 26) for byte in digest[:16])


# The token a composite split suffix starts with (M080/S01). Kept as a
# constant so the rejoin paths and the mint-side ledger line can recognise
# the form without re-deriving it from the digest.
_COMPOSITE_SUFFIX_PREFIX = "composite"


def _stated_identity_datums(
    birth_year: str | None,
    birth_place: str | None,
    death_year: str | None,
    death_place: str | None,
) -> list[tuple[str, str]]:
    """The canonical, stated vital datums of one fact, field-labelled.

    Each value goes through the machinery's own canonical form -- the same
    one ``_canonical_identity_suffix`` applies to a single-datum suffix: a
    year (``_extract_year``) or a normalized place (``normalize_place``).
    A datum that is absent or unparseable is omitted, never represented as
    an empty string, so the count of returned entries is the number of
    real datums the fact states. Field labels are kept because the
    composite digest must distinguish the same value in different fields
    (a death year equal to the birth year is not the same statement as two
    birth years). No comparison and no similarity measure is involved
    (INV-02)."""
    stated: list[tuple[str, str]] = []
    birth_year_value = _extract_year(birth_year)
    if birth_year_value is not None:
        stated.append(("birth_year", str(birth_year_value)))
    if birth_place:
        normalized_place = normalize_place(birth_place)
        if normalized_place:
            stated.append(("birth_place", normalized_place))
    death_year_value = _extract_year(death_year)
    if death_year_value is not None:
        stated.append(("death_year", str(death_year_value)))
    if death_place:
        normalized_death_place = normalize_place(death_place)
        if normalized_death_place:
            stated.append(("death_place", normalized_death_place))
    return stated


def _composite_identity_suffix(
    birth_year: str | None,
    birth_place: str | None,
    death_year: str | None,
    death_place: str | None,
) -> str | None:
    """A stable, year-free identity suffix derived from EVERY vital datum
    one fact states, or None when fewer than two datums are stated
    (M080/S01, the E5 seam).

    Before M080 ``resolve_identity_suffix`` fell back to the FIRST stated
    value (birth year, else birth place, else death year, else death
    place) as the split key. Two same-named people born in the same year
    but in different villages therefore collided on one year suffix --
    the Johann Mueller 17-FAMS conflation (E5). The composite key hashes
    the whole stated datum set instead, so both the birth place and the
    death data separate them.

    Only facts stating at least two datums get a composite key. A
    single-datum fact keeps the single-datum canonical suffix exactly as
    before (``_canonical_identity_suffix``): there is nothing extra to
    hash, and staying on the old form keeps every existing single-datum
    rejoin path byte-identical.

    The token must never look like a birth year: ``_canonical_identity_suffix``
    reads the first 3-4 digit run of any suffix as a birth year
    (``_YEAR_RE``), so the digest is re-encoded into lowercase letters
    only (``chr(97 + byte % 26)``), exactly as ``_statement_identity_suffix``
    does. The prefix is letters only too, and the canonical form
    (``normalize_place`` on a digit-free lowercase token) is a no-op, so
    the suffix the caller returns is the form the identity index stores.

    Serialization is field-label + canonical value for every stated datum
    in fixed field order, records separated by control characters that
    cannot appear in a normalized place or a year, so the encoding is
    deterministic across processes (no PYTHONHASHSEED dependence) and
    never compares missing data. Not reversible and never exported
    (INV-05): it is an internal identity-index key only."""
    stated = _stated_identity_datums(
        birth_year, birth_place, death_year, death_place,
    )
    if len(stated) < 2:
        return None
    payload = "\x1e".join(
        f"{label}\x1f{value}" for label, value in stated
    )
    digest = hashlib.sha256(payload.encode("utf-8")).digest()
    return _COMPOSITE_SUFFIX_PREFIX + "".join(
        chr(97 + byte % 26) for byte in digest[:16]
    )


def build_parent_statement(
    given: str,
    surname: str,
    birth_year: str | None,
    birth_place: str | None,
    variant_table: VariantTable,
) -> ParentStatement | None:
    """One parent cell of a record row as a comparable ``ParentStatement``
    (M068/S02), or None when its name cannot be matched at all.

    The name is canonicalized exactly as identity resolution canonicalizes
    it -- ``normalize_display_casing`` then ``person_identity_key`` (INV-02:
    the same variant-table vocabulary, no similarity measure) -- so the two
    sides of the guard's comparison are statement-vs-statement.  A name
    missing either part is not matchable (D-08) and yields None: the caller
    then treats that side as incomplete and the pre-M068 id-based path is
    kept exactly.

    The vital data is the ROW's statement, through the machinery's own
    extraction: the 3-4 digit year from any date text (``_extract_year``)
    and the normalized place (``normalize_place``, absent for an empty
    value).  Never a node's stored data -- that is what drifts when a
    parent node is later merged."""
    key = person_identity_key(
        normalize_display_casing(given), normalize_display_casing(surname),
        variant_table,
    )
    if not key.is_matchable:
        return None
    return ParentStatement(
        given=key.given,
        surname=key.surname,
        birth_year=_extract_year(birth_year) if birth_year else None,
        birth_place=normalize_place(birth_place) if birth_place else None,
    )


def _candidate_name_row(candidate: RelationCandidate, stated_name_surname: str) -> str:
    """The candidate's row-isolated name text where its own row states every
    part of the name, else the block snippet (D030).

    A family-sheet row's name cells are columns, so the row spells the name
    with different spacing and order than the composed ``raw_name``; the
    test is token membership, not a raw substring.  A row that does not
    contain every part of the stated name (a spouse-remark mention quoting
    a different row) is not the row that states the name, so the block
    snippet is the honest citation instead.
    """
    row = candidate.birth_evidence_text
    row_tokens = set(normalize_name(row).split())
    name_tokens = normalize_name(stated_name_surname).split()
    if row and name_tokens and all(token in row_tokens for token in name_tokens):
        return row
    return candidate.evidence_snippet


def _mint_name_statements(relative: Person, candidate: RelationCandidate) -> None:
    """Record the name the candidate's own source states as two statements
    (M005/T001).

    ``name`` carries the given-name text and ``name_surname`` the full
    stated "given surname" text, both split from the candidate's own raw
    mention.  Both ride the one :class:`FactStatement` funnel, so the id is
    the content id of the ``(field, value, document)`` claim, the claim
    dedups per document, and the evidence is that document's own row
    (row-isolated where the row states the name, else the block snippet --
    D030).  A mention whose source states no document, no complete name, or
    no quotation mints nothing (N2/N4).
    """
    if not candidate.document_url:
        return
    given_name, full_name = stated_name_parts(candidate.raw_name)
    if not given_name or not full_name:
        return
    evidence_text = _candidate_name_row(candidate, full_name)
    if not evidence_text:
        return
    source = FactSource(candidate.document_url, evidence_text)
    for field_name, value in (
        ("name", given_name),
        ("name_surname", full_name),
    ):
        statement = relative._append_statement(
            field_name,
            value,
            document_url=candidate.document_url,
            evidence=(source,),
        )
        # First stated spelling supplies the derived read, exactly like the
        # vital kinds' first-set winner; every later spelling stays in the
        # statement store with its own citation.
        if relative.winner.get(field_name) is None:
            relative._set_winner(field_name, statement.statement_id)


def _fold_umlaut_surname(surname: str) -> str:
    """The census's only widening of the engine's surname key: the corpus
    writes a German umlaut both ways -- with an ``e`` after the ``u`` or
    without it -- so ``Gruenwald`` and ``Grunwald`` name one family.

    Deliberately mirrors ``scripts/report_identity_defects.py``'s
    ``_fold_umlaut_surname`` (``surname.replace("ue", "u")``) so the
    M063/S02 surname-harvest guard reads the same legitimate set its S01
    counter does. This is the only widening the guard applies; no edit
    distance, phonetic key or other similarity measure is used (INV-02).
    """
    return surname.replace("ue", "u")


def _same_identity_name(
    first: Person, second: Person, variant_table: VariantTable | None,
) -> bool:
    """Are two people recorded under the same canonical name key?

    With a variant table the key is the identity machinery's own
    ``person_identity_key`` (normalization plus the curated, hand-reviewed
    surname/given-name groups -- an INV-02-sanctioned route, never a
    similarity measure). Without one it is ``normalize_name`` equality on
    both parts. Either way a name missing a part is never matchable, exactly
    like the identity index (D-08)."""
    if variant_table is not None:
        first_key = person_identity_key(
            first.primary_given, first.primary_surname, variant_table,
        )
        second_key = person_identity_key(
            second.primary_given, second.primary_surname, variant_table,
        )
    else:
        first_key = PersonKey(
            given=normalize_name(first.primary_given),
            surname=normalize_name(first.primary_surname),
        )
        second_key = PersonKey(
            given=normalize_name(second.primary_given),
            surname=normalize_name(second.primary_surname),
        )
    return first_key.is_matchable and first_key == second_key
