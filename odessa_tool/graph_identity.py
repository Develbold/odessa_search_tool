"""Identity-suffix resolution for the person graph: which same-named people are one identity (INV-02)."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from .graph_identity_keys import (
    _COMPOSITE_SUFFIX_PREFIX,
    _canonical_identity_suffix,
    _composite_identity_suffix,
    _stated_identity_datums,
    _statement_identity_suffix,
)
from .graph_records import MAX_PARENTS_PER_CHILD, logger
from .graph_vital_agreement import (
    _birth_within_child_lifespan_of_death,
    _date_less_died_vs_dated_death,
    _death_precedes_birth,
    _describe_conflict,
    _distinct_dated_death_events,
    _extract_year,
    _fact_parents_agree_with_existing,
    _fact_positively_agrees_with_variant,
    _fact_states_the_same_vitals,
)
from .models import DeathContext, ParentStatement, Person
from .normalization import (
    PersonKey,
    VariantTable,
    normalize_display_casing,
    normalize_name,
    normalize_place,
    person_identity_key,
)

if TYPE_CHECKING:
    import networkx as nx


class IdentityResolutionMixin:
    # Annotation-only declarations of the state ``PersonGraph.__init__``
    # creates: this mixin reads them off ``self``, and nothing here binds a
    # value (no runtime effect). Keep the types in step with ``graph.py``.
    _composite_suffixes: dict[tuple[str, str], list[str]]
    _identity_index: dict[tuple[str, str, str | None], str]
    _parent_child_graph: nx.DiGraph
    _people: dict[str, Person]
    agreeing_suffix_rejoin: bool
    exact_suffix_identity_route: bool
    parent_statement_identity_guard: bool
    source_less_mint_guard: bool

    def identity_index_snapshot(
        self,
    ) -> dict[tuple[str, str, str | None], str]:
        """A read-only copy of the canonical identity index.

        The index is the one ``get_or_create_person`` writes and reads:
        ``(canonical given, canonical surname, canonical identity suffix)
        -> person id`` (M070/S01). The review replay mirrors it so a
        split/rejoin question can be answered against exactly the
        population the live crawl built -- never a replay-side
        reconstruction of the same rule.

        A copy is returned on purpose: callers may read and compare it but
        cannot mutate the graph's identity routing. Non-matchable names
        (D-08) are absent because ``get_or_create_person`` never indexes
        them."""
        return dict(self._identity_index)

    def identity_index_key_for_person(
        self, person_id: str,
    ) -> tuple[str, str, str | None] | None:
        """The canonical identity-index key a person is registered under.

        The inverse of ``identity_index_snapshot`` for one person id, used
        by the crawl's same-content spouse reconciliation (M070/S04): when
        a mention names an already-recorded spouse, passing that spouse's
        own index suffix to ``get_or_create_person`` returns the SAME node
        instead of minting a second one under a freshly resolved suffix.
        ``None`` when the person has no matchable index key (a D-08 partial
        name, or a node minted outside the index)."""
        for index_key, indexed_id in self._identity_index.items():
            if indexed_id == person_id:
                return index_key
        return None

    def resolve_extraction_suffix(
        self, given: str, surname: str, variant_table: VariantTable,
        birth_year: str | None, birth_place: str | None,
        identity_suffix: str | None,
    ) -> str | None:
        """Drop a document-derived identity suffix when the unsuffixed
        DEFAULT identity already is this person (M069/S01).

        Extraction's within-document same-name split is graph-free: it
        suffixes one same-named row of a document from that row's own birth
        data so two same-named rows of one document cannot merge. The suffix
        is a *document-local* disambiguator, not a claim that an identity
        already recorded from another subject's pass is a different person.
        When a document is re-parsed under a second subject (subject
        matching is name-only across the whole document), the first-listed
        same-named row wins the unsuffixed slot and a later row -- possibly
        the one the graph already holds as its default -- receives a
        birth-data suffix, minting a duplicate node for one real person (the
        measured Alide shape: 4 exported records for 3 people).

        The guard is positive evidence only, using the machinery's own
        comparison (INV-02, no heuristic): if the default identity under
        (given, surname) exists and ``_fact_positively_agrees_with_variant``
        holds against the fact's OWN stated birth data, the suffix is
        dropped and the caller routes to the default. A differing year, a
        differing place, no stated data on either side, or no default
        identity keeps the suffix exactly as before. ``agreeing_suffix_rejoin``
        False restores the pre-M069 pass-through.

        The fact's record-context (D074) birth data is deliberately NOT
        consulted: context is identity-routing metadata, not what the row
        states, and this guard is a same-person decision. Parent-pair
        suffixes (register identities keyed on the parent couple) are not
        birth-data disambiguators and callers must not pass them here."""
        if not identity_suffix or not self.agreeing_suffix_rejoin:
            return identity_suffix
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return identity_suffix
        default_id = self._identity_index.get((key.given, key.surname, None))
        if default_id is None:
            return identity_suffix
        default = self._people[default_id]
        if not _fact_states_the_same_vitals(default, birth_year, birth_place):
            return identity_suffix
        logger.debug(
            "[agreeing-suffix] action=drop-suffix reason=default-agrees "
            "person=%s",
            default_id,
        )
        return None

    def resolve_identity_suffix(
        self, given: str, surname: str, variant_table: VariantTable,
        birth_year: str | None, birth_place: str | None,
        death_year: str | None = None, death_place: str | None = None,
        death_context: DeathContext | None = None,
        fact_parent_names: tuple[tuple[str, str], ...] | None = None,
        fact_is_parent: bool = False,
        *, source_less: bool = False,
    ) -> str | None:
        """Would merging a fact with this birth_year/birth_place into the
        *existing* default (unsuffixed) person under (given, surname)
        create the same kind of conflict merge_person_attrs would flag
        with a note? If so, return an identity suffix for the caller to
        pass to get_or_create_person instead -- routing this fact, and
        any relationship built from the same document, to a distinct Person
        rather than silently blending two different same-named people
        across unrelated source documents (a note alone doesn't stop
        their families' relationships from merging into one node).

        The returned suffix is always canonical
        (_canonical_identity_suffix), so repeat mentions of the same
        split-off person hash to the same index key however their birth
        data happens to be stated -- the full date "22 Sep 1899" and the
        bare year "1899", or a place stated with case/punctuation noise,
        are one split identity, not one node per stated shape. A fact
        stating at least two vital datums instead receives the composite
        digest (_composite_identity_suffix) built from every datum it
        states -- birth year + birth place + death year + death place --
        which is canonical by construction (digit-free, so
        _canonical_identity_suffix leaves it unchanged). That is the E5
        seam's key: two same-named same-year people from different
        villages no longer collide on the single year suffix.

        Before minting a Woltbrook-new suffix on the conflict path, the
        split-off variants already recorded under this (given, surname)
        are consulted with the machinery's own predicates
        (_fact_positively_agrees_with_variant -- no new comparison, no
        edit distance, INV-02): a variant positively agrees when every
        stated pair is conflict-free and at least one stated pair is
        EQUAL under the machinery's own comparison (same extracted year,
        or same normalized place) -- the within-threshold tolerance
        alone never routes a rejoin, because a genuinely different
        second person sits inside it too. Exactly one variant
        positively agreeing with the fact's stated data means this fact
        is a repeat mention of that same person: it rejoins that
        variant's identity (logged at INFO as [identity-rejoined])
        instead of minting a fragment node. With zero, or two or more,
        agreeing variants the engine keeps minting a new identity -- a
        conservative duplicate a human merges in Gramps is the lesser
        evil (INV-02's own rationale); a silent pick between two real
        people is not. The same consultation runs when no default
        identity exists at all (extraction's same-sheet collision
        suffixes can leave a name with split-off variants only): exactly
        one agreeing variant rejoins it -- otherwise the fact would
        mint a fresh competing default node for a person who already
        exists -- and anything else keeps the current behaviour. When
        the default identity exists and the fact does NOT conflict with
        it, the fact routes to the default identity, with one exception
        (M060/S03): an EXACT-suffix rejoin. If the fact states its own
        birth data (birth_year and/or birth_place, never record-context
        data) and an already-split-off identity is indexed under exactly
        the canonical form of that stated data, the fact rejoins it --
        that index key is positive, exact evidence, the same data that
        split the person off in the first place, not the within-threshold
        tolerance (which alone never routes anything). The lookup is one
        identity-index dict get, never a variant scan; a stated year that
        merely falls inside the tolerance without naming an existing key
        keeps the historic default routing. Zero exact matches (the
        normal case) keeps the current behaviour; the index key is unique
        by construction, so there is no "multiple exact matches" case to
        resolve. Without such an exact key there is still no signal that
        a non-conflicting fact belongs to anyone else, and that residual
        stays conservative, deliberately recorded as open work in
        docs/open_tasks.md. ``exact_suffix_identity_route=False`` on the
        graph restores the pre-M060 default routing exactly (the rollback
        switch, plumbed from ``CrawlConfig`` by ``crawl.run_crawl``).

        Death data splits on three signals. Death-before-birth is
        physically impossible for one person (M032). Two distinct dated
        death events -- different years, when neither identity states a
        birth year -- are two people, the P240/P249 shape (R099,
        M050/S03): a death register is the identity's only dated anchor,
        so a second death record for the same name at a different year
        cannot be the same person with a source error. A date-less
        "died" context on one side against a dated death on the other
        (M091) is the third: the two records are DISJOINT (the child
        states a birth, the adult states a dated death), so no field-level
        conflict can see them -- gated on no positive birth agreement, so
        a shared birth datum still reads the pair as one person (the
        M047/S03 shape). A same-year
        day/month difference is one event reported twice and stays a
        note-level disagreement. When either identity is birth-anchored
        the M047/S03 policy still applies: name + birth data already
        agree, so a death datapoint disagreement is a reviewable note,
        never a split.

        M070/S02 narrows that birth-anchored policy at one boundary:
        death-before-birth OVERRIDES a birth-PLACE-only agreement when
        both sides state a birth year and those years differ. The shared
        village no longer suppresses a physical impossibility for two
        provably distinct people (the extraction same-sheet merge already
        splits on it without a place guard). Equal stated years, or a
        missing year on either side, keep the M047/S03 data-error reading
        exactly -- the override is not a general death conflict.

        ``source_less`` (M064/S03) marks a fact that carries NO source
        document of its own for the vital data it states -- the caller's
        ``FactSource``/``document_url`` is absent, so the datapoint is a
        claim nothing in the record evidences. With the graph's
        ``source_less_mint_guard`` on (the default) such a fact may not
        mint a competing identity: on the conflict path it stays on the
        existing default identity, that identity receives an INV-03 note
        explaining the withheld split, and one name-free DEBUG ledger line
        records the two ids. ``source_less_mint_guard=False`` restores the
        pre-M064 minting exactly (the fact splits off its own node). A
        sourced fact (``source_less=False``, every existing caller) is
        untouched. The D074 record-context data is deliberately NOT
        source-less: the record does state it, in another block, and its
        routing/minting behaviour is the reviewed M010 contract.

        The same guard covers the AGREEING fact (M064/S03 T02), keyed on
        data rather than provenance: when the fact's stated birth data
        positively agrees with the default identity
        (``_fact_positively_agrees_with_variant`` -- every stated pair
        conflict-free, at least one equal) that agreement is evidence of
        the same person, so no competing identity is minted. The one
        reachable shape is a name with no birth year on either side and a
        shared birth place whose dated death events differ (the R099
        shape): birth agreement and the death event disagree, so the
        agreement is ambiguous, the split is withheld with an INV-03 note
        and the disagreement lands as the ordinary M047/S03 reviewable
        note. R099's death-register reach (no birth data stated on either
        side, nothing to agree on) is untouched. This mirrors M032's
        precedent, where a positively agreeing birth datum already gates
        the death-before-birth split off. A fact whose birth data merely
        agrees in the no-conflict sense keeps its historic routing (the
        default identity, silently -- the guard has nothing to withhold).
        ``source_less_mint_guard=False`` restores the pre-M064 split for
        this half as well."""
        if not birth_year and not birth_place and not death_year and not death_place:
            return None
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            # D-08: a key missing either name part is never indexed (see
            # ``get_or_create_person``), so there is no default or variant
            # this fact could conflict with. A partially-named identity is
            # identified by its source anchor instead, never by a
            # birth-data suffix; return before any variant scan.
            return None
        existing_id = self._identity_index.get((key.given, key.surname, None))
        if existing_id is None:
            # No default identity under this name -- e.g. a name that
            # only ever appeared inside a same-sheet collision, which
            # carries its own suffix. Without a default to conflict
            # against, exactly one positively agreeing variant is the
            # only thing that stops this fact minting a fresh competing
            # default node for a person who already exists. (This is a
            # split decision, so scanning the identity index here is
            # acceptable -- see the comment on _split_off_variants.)
            agreeing = [
                (suffix, person)
                for suffix, person in self._split_off_variants(key.given, key.surname)
                if _fact_positively_agrees_with_variant(
                    person, birth_year, birth_place, death_year, death_place,
                )
            ]
            if len(agreeing) == 1:
                self._log_composite_rejoin(
                    agreeing[0],
                    len(_stated_identity_datums(
                        birth_year, birth_place, death_year, death_place,
                    )),
                )
                return self._log_identity_rejoined(agreeing[0])
            # the tolerance beside an equal place agrees with both, which is
            # the measured split-identity shape (a register-parent-pair
            # variant and a stated-year variant of the same name). Among
            # variants that already agree, prefer the one whose recorded
            # birth year is EXACTLY the fact's own -- the same positive,
            # exact evidence class as the exact-suffix rejoin below, and the
            # only thing that keeps a repeat mention of the split person from
            # minting a fresh competing default node. Still no preference when
            # zero or two-plus variants state that year: an ambiguous year is
            # not a routing signal (INV-02).
            stated_year = _extract_year(birth_year)
            if stated_year is not None:
                exact = [
                    agreed for agreed in agreeing
                    if _extract_year(agreed[1].birth_year) == stated_year
                ]
                if len(exact) == 1:
                    self._log_composite_rejoin(
                        exact[0],
                        len(_stated_identity_datums(
                            birth_year, birth_place, death_year, death_place,
                        )),
                    )
                    return self._log_identity_rejoined(exact[0])
            return None
        existing = self._people[existing_id]
        # Death-before-birth is the physical-impossibility split signal: a
        # fact whose stated death year precedes the default's birth year (or
        # whose birth year postdates the default's recorded death) is
        # impossible for one person, so they are two different same-named
        # people -- the fused-spouse defect's signal, invisible to the
        # birth-data-only check when the infant's own birth year sits inside
        # CONFLICTING_YEAR_GAP_THRESHOLD of the adult's.
        #
        # Two distinct dated death events are the second death split signal
        # (R099, the P240/P249 shape): two death records for the same name
        # years apart are two people, not one with a source error. This is
        # deliberately NARROWER than "any death-year disagreement": it fires
        # only when NEITHER side states a birth year, i.e. the death event is
        # the only dated identity anchor either identity has. A birth-anchored
        # identity keeps the M047/S03 policy -- its name + birth data already
        # agree with the other document, so a death-datapoint disagreement
        # stays a reviewable note. See
        # tests/test_identity_death_only_split.py (birth-anchored, note only)
        # and tests/test_identity_death_event_split.py (death-event-anchored,
        # split), plus tests/test_review_replay.py's Heinrich fixture.
        #
        # M064/S03 T02: the split fires as this signal says, but the mint guard
        # down the conflict path may withhold it when the fact's birth data
        # positively agrees with the default (a shared birth place, no birth
        # year on either side) -- see _withhold_agreeing_mint. A death-register
        # fact stating no birth data at all has nothing to agree on, so R099's
        # own reach is untouched.
        birth_agrees_with_default = _fact_positively_agrees_with_variant(
            existing, birth_year, birth_place,
        )
        death_before_birth = (
            _death_precedes_birth(death_year, existing.birth_year)
            or _death_precedes_birth(existing.death_year, birth_year)
        )
        # M070/S02: death-before-birth overrides a PLACE-ONLY agreement.
        # Two same-named people from one village (equal birth place) whose
        # birth years differ and whose death precedes the other's birth are
        # provably distinct -- the extraction same-sheet merge already
        # splits on that impossibility without a place guard. The override
        # is deliberately narrow: BOTH sides must state a birth year and
        # the years must differ. When the years are equal (or either side
        # states none) a death before birth is a lifespan data error on one
        # person, and the M047/S03 note-only policy stays exactly as it was
        # (tests/test_identity_death_only_split.py pins that half).
        stated_birth_year = _extract_year(birth_year)
        existing_birth_year = _extract_year(existing.birth_year)
        distinct_stated_birth_years = (
            stated_birth_year is not None
            and existing_birth_year is not None
            and stated_birth_year != existing_birth_year
        )
        death_before_birth_overrides_agreement = (
            birth_agrees_with_default
            and death_before_birth
            and distinct_stated_birth_years
        )
        death_event_split = (
            birth_year is None
            and existing.birth_year is None
            and _distinct_dated_death_events(death_year, existing.death_year)
        )
        died_vs_dated_death_split = (
            not birth_agrees_with_default
            and not _fact_parents_agree_with_existing(
                self, existing_id, fact_parent_names, variant_table,
            )
            and _date_less_died_vs_dated_death(
                death_context, death_year, existing.death_context, existing.death_year,
            )
        )
        # M091: a birth-stating PARENT (grandparent/mother) against a
        # dated-death default that died within a child lifespan of that birth
        # cannot be one person -- the parent is an adult, the default died
        # young. This is the order-independence half: the grandparent sheet
        # may arrive before the children sheet that mints the b.1885 identity.
        parent_birth_vs_dated_death_split = (
            not birth_agrees_with_default
            and fact_is_parent
            and not _fact_parents_agree_with_existing(
                self, existing_id, fact_parent_names, variant_table,
            )
            and _birth_within_child_lifespan_of_death(birth_year, existing.death_year)
        )
        conflicts_with_default = (
            (
                death_before_birth
                and (
                    not birth_agrees_with_default
                    or death_before_birth_overrides_agreement
                )
            )
            or death_event_split
            or died_vs_dated_death_split
            or parent_birth_vs_dated_death_split
            or any(
                new_value and existing_value
                and _describe_conflict(field_name, existing_value, new_value)
                for field_name, new_value, existing_value in (
                    ("birth_year", birth_year, existing.birth_year),
                    ("birth_place", birth_place, existing.birth_place),
                )
            )
        )
        if not conflicts_with_default:
            # Exact-suffix rejoin (M060/S03). The fact's OWN stated data can
            # itself be the disambiguator an already-split-off identity is
            # indexed under: when that exact index key exists and names a
            # different person, this fact is a repeat mention of that
            # person, and returning the suffix rejoins it. This is positive,
            # EXACT evidence -- one identity is indexed under exactly the
            # canonical form of the data this fact states -- not a relaxation
            # of the within-threshold tolerance, which still never routes
            # anything on its own (a near-miss year like 1883 against an 1888
            # identity stays on the default; see
            # tests/test_identity_exact_suffix.py).
            #
            # M080/S01 T02: the split key can now be the composite form
            # (_composite_identity_suffix), so the lookup tries the composite
            # key first and the historic single-datum canonical key second,
            # keeping the pre-M080 form working byte-identically. Either way
            # it is a bounded number of dict gets on the identity index: no
            # variant scan, no new identity minted, and a missing key keeps
            # the historic default routing. A data-less mention states no
            # suffix at all and is untouched. The keys are canonical
            # (_canonical_identity_suffix leaves the digit-free composite
            # token unchanged), the same form get_or_create_person indexed,
            # so this compares the machinery's own vocabulary and never an
            # edit distance (INV-02). ``exact_suffix_identity_route=False``
            # skips the lookup entirely, restoring the pre-M060 default path
            # exactly (the field rollback switch; see config.CrawlConfig).
            if self.exact_suffix_identity_route and (birth_year or birth_place):
                exact_suffixes: list[str] = []
                composite_suffix = _composite_identity_suffix(
                    birth_year, birth_place, death_year, death_place,
                )
                if composite_suffix:
                    exact_suffixes.append(composite_suffix)
                single_suffix = _canonical_identity_suffix(
                    birth_year or birth_place,
                )
                if single_suffix and single_suffix not in exact_suffixes:
                    exact_suffixes.append(single_suffix)
                for exact_suffix in exact_suffixes:
                    exact_id = self._identity_index.get(
                        (key.given, key.surname, exact_suffix),
                    )
                    if exact_id is None or exact_id == existing_id:
                        continue
                    if self._prefer_default_over_exact_suffix(
                        existing, exact_id, birth_year, birth_place,
                        death_year, death_place,
                    ):
                        return None
                    self._log_composite_rejoin(
                        (exact_suffix, self._people[exact_id]),
                        len(_stated_identity_datums(
                            birth_year, birth_place, death_year, death_place,
                        )),
                    )
                    return self._log_identity_rejoined(
                        (exact_suffix, self._people[exact_id]),
                    )
                # A partial repeat mention of a composite split identity
                # states only a subset of the datums the digest encodes, so
                # it cannot recompute the key. If exactly one composite
                # identity exists for this name, and its recorded data is
                # EXACTLY what the fact states for every pair both sides
                # state (_fact_states_the_same_vitals, never the tolerance),
                # that is the same exact-evidence class as the key hit and
                # the fact rejoins it. Two or more composite identities are
                # ambiguous and route nowhere (INV-02's conservative side).
                composite_variants = self._composite_variants(
                    key.given, key.surname,
                )
                if len(composite_variants) == 1:
                    variant_suffix, variant_id = composite_variants[0]
                    if variant_id != existing_id and (
                        not self._prefer_default_over_exact_suffix(
                            existing, variant_id, birth_year, birth_place,
                            death_year, death_place,
                        )
                        and _fact_states_the_same_vitals(
                            self._people[variant_id], birth_year, birth_place,
                            death_year, death_place,
                        )
                    ):
                        logger.debug(
                            "[identity-composite] action=rejoin "
                            "reason=exact-partial person=%s",
                            variant_id,
                        )
                        return self._log_identity_rejoined(
                            (variant_suffix, self._people[variant_id]),
                        )
            # Otherwise the fact belongs to the default identity exactly as
            # before. Still no variant PREFERENCE here: a stated year that
            # merely falls inside the tolerance is not a signal this fact is
            # anyone but the default person (see
            # tests/test_identity_split_rejoin.py's guards). This is the hot
            # path (an ordinary repeat mention), so it must not pay for the
            # variant scan below.
            return None
        # Split-off variants under this name. Scanning the identity index
        # is acceptable here: this only runs once a conflict against the
        # default made a split decision necessary -- the ordinary dedup
        # path never reaches it.
        agreeing = [
            (suffix, person)
            for suffix, person in self._split_off_variants(key.given, key.surname)
            if _fact_positively_agrees_with_variant(
                person, birth_year, birth_place, death_year, death_place,
            )
        ]
        if len(agreeing) == 1:
            self._log_composite_rejoin(
                agreeing[0],
                len(_stated_identity_datums(
                    birth_year, birth_place, death_year, death_place,
                )),
            )
            return self._log_identity_rejoined(agreeing[0])
        # M080/S01 (E5 seam 1): a fact stating at least two vital datums
        # splits on the composite of ALL of them (birth year + birth place +
        # death year + death place), not on the first one available. Two
        # same-named same-year people from different villages used to share
        # the year suffix and fuse; the composite key separates them on the
        # place and the death data while staying year-free (a digit-free
        # digest, so it can never be read back as a birth year). A
        # single-datum fact (or a fact whose only parseable datum is one
        # value) keeps the historic canonical suffix exactly -- there is
        # nothing extra to hash.
        composite_suffix = _composite_identity_suffix(
            birth_year, birth_place, death_year, death_place,
        )
        minted_suffix = composite_suffix or _canonical_identity_suffix(
            birth_year or birth_place or death_year or death_place
        )
        # The agreeing-fact half (M064/S03 T02). ``birth_agrees_with_default``
        # is exactly ``_fact_positively_agrees_with_variant`` against the
        # default identity -- the M032 precedent's own predicate. It is the
        # primary decision: a fact whose stated birth data positively agrees
        # with the default identity is not evidence of a second person, so it
        # may not mint a competing identity even when some other stated datum
        # pulls the other way. Checked before the provenance signal because
        # the data agreement would withhold the split for a sourced fact too;
        # the source-less case only ever adds provenance to the same refusal.
        if (
            self.source_less_mint_guard
            and birth_agrees_with_default
            and not death_before_birth_overrides_agreement
        ):
            return self._withhold_agreeing_mint(
                key, existing, minted_suffix, birth_year, death_year,
            )
        if self.source_less_mint_guard and source_less:
            return self._withhold_source_less_mint(
                key, existing, minted_suffix, birth_year, death_year,
            )
        if composite_suffix is not None:
            # One name-free ledger line per composite mint (INV-05): the
            # datum COUNT and the conflicting default identity's id only --
            # never a name, a place value or any document text. The split
            # person does not exist yet, so there is no created id to name
            # either. Countable from the log without trusting a name.
            logger.debug(
                "[identity-composite] action=mint datums=%d person=%s",
                len(_stated_identity_datums(
                    birth_year, birth_place, death_year, death_place,
                )),
                existing.id,
            )
        return minted_suffix

    def _prefer_default_over_exact_suffix(
        self,
        default: Person,
        exact_id: str,
        birth_year: str | None,
        birth_place: str | None,
        death_year: str | None = None,
        death_place: str | None = None,
    ) -> bool:
        """Should an exact-suffix hit yield to the unsuffixed default?

        The M069/S01 guard, extracted so the single-datum key hit and the
        composite-form hit share one rule (M080/S01 T02): a split variant
        indexed under exactly this data must not shadow a DEFAULT identity
        that states the same data. If the default states the fact's vitals
        exactly (``_fact_states_the_same_vitals``, all four datums now that
        the composite key encodes death data), the suffix is not
        disambiguating vitals at all -- it is the residue of a
        within-document split that already duplicated this person -- so the
        fact belongs to the default. Without agreement the historic rejoin
        is unchanged (the variant states data the default does not).

        ``agreeing_suffix_rejoin=False`` restores the pre-M069 behaviour (no
        default preference), exactly as before."""
        if not self.agreeing_suffix_rejoin:
            return False
        if not _fact_states_the_same_vitals(
            default, birth_year, birth_place, death_year, death_place,
        ):
            return False
        logger.debug(
            "[agreeing-suffix] action=prefer-default reason=default-agrees "
            "variant=%s person=%s",
            exact_id,
            default.id,
        )
        return True

    def _withhold_agreeing_mint(
        self,
        key: PersonKey,
        existing: Person,
        minted_suffix: str | None,
        birth_year: str | None,
        death_year: str | None = None,
    ) -> str | None:
        """The M064/S03 agreeing-fact mint guard's decision, in one place.

        The fact's stated birth data positively agrees with the default
        identity -- every pair both sides state is conflict-free under
        ``_describe_conflict`` and at least one stated pair is EQUAL under the
        machinery's own comparison (the same extracted year, or
        ``normalize_place``-equal place). That agreement is evidence of the
        SAME person, so the competing identity the conflict would have minted
        is withheld and the fact stays on the default.

        The one reachable shape is the R099 death-event disagreement: a name
        that states no birth year on either side and the same birth place, but
        two differently dated death events. Two signals point opposite ways --
        the birth datum agrees, the dated death event does not -- so the
        agreement is AMBIGUOUS, and this method withholds the split with an
        INV-03 note rather than guessing either way (M032's precedent: a
        positively agreeing birth datum already gates the death-before-birth
        split off the same way). The death disagreement then lands as the
        ordinary M047/S03 reviewable note through ``merge_person_attrs``.
        R099's own reach is untouched where the two identities state no
        positively agreeing birth datum at all (the death-register shape: no
        birth data on either side): there is nothing to agree on, so the
        death event stays the only anchor and the split stands.

        The note names the withheld split only (stated years never appear in
        it), and one DEBUG ledger line reports the reason and the two ids --
        ``person`` is the identity that keeps the fact, ``related`` the
        already-existing identity (if any) the mint would have landed on.
        The note is appended once (a repeat mention leaves it single) while
        the ledger line is emitted once per suppressed mint.

        Returns ``None`` -- the routing decision, not a suffix: the caller
        lands on the default identity. INV-03's shape (the rejected split,
        never the person) and INV-02's: no name comparison and no similarity
        measure is involved, only the machinery's own data comparisons."""
        related_id = (
            self._identity_index.get((key.given, key.surname, minted_suffix))
            if minted_suffix
            else None
        )
        related_id = related_id if related_id != existing.id else None
        note = (
            "A birth datapoint positively agrees with this identity while "
            "another stated datum disagrees; the competing same-name split it "
            "would have minted was withheld and the fact kept here -- verify "
            "against the source documents."
        )
        if note not in existing.notes:
            existing.notes.append(note)
        logger.debug(
            "[identity-mint-guard] action=route reason=ambiguous-birth-agreement "
            "person=%s related=%s birth=%s death=%s",
            existing.id,
            related_id or "-",
            _extract_year(birth_year) or "-",
            _extract_year(death_year) or "-",
        )
        return None

    def _withhold_source_less_mint(
        self,
        key: PersonKey,
        existing: Person,
        minted_suffix: str | None,
        birth_year: str | None,
        death_year: str | None = None,
    ) -> str | None:
        """The M064/S03 source-less mint guard's decision, in one place.

        A conflict against the default identity would split the fact off
        onto a fresh canonical suffix. When that fact carries no source
        document, the split is withheld: the fact routes to the default
        identity exactly as it would without the conflict, the default gets
        an INV-03 note naming the withheld split (ids and stated years
        only, never a name, a place value or source text), and one DEBUG
        ledger line reports the reason and the two ids -- ``person`` is the
        identity that keeps the fact, ``related`` the already-existing
        identity (if any) the mint would have landed on. The note is appended
        once (a repeat mention leaves it single) while the ledger line is
        emitted once per suppressed mint, so the number of withheld splits
        stays directly countable from the log.

        Returns ``None`` -- the routing decision, not a suffix: the caller
        lands on the default identity. This is INV-03's shape (the rejected
        split, never the person) and INV-02's: no name comparison and no
        similarity measure is involved, only the fact's missing source."""
        related_id = (
            self._identity_index.get((key.given, key.surname, minted_suffix))
            if minted_suffix
            else None
        )
        related_id = related_id if related_id != existing.id else None
        note = (
            "A source-less birth datapoint (no citing document) conflicted with "
            "this identity; the competing same-name split it would have minted "
            "was withheld and the fact kept here -- verify against the source "
            "documents."
        )
        if note not in existing.notes:
            existing.notes.append(note)
        logger.debug(
            "[identity-mint-guard] action=route reason=source-less-mint "
            "person=%s related=%s birth=%s death=%s",
            existing.id,
            related_id or "-",
            _extract_year(birth_year) or "-",
            _extract_year(death_year) or "-",
        )
        return None

    def _rebuild_composite_suffix_index(self) -> None:
        """Recompute ``_composite_suffixes`` from ``_identity_index``
        (M080/S01 T02).

        Only the post-crawl identity merge rewrites the name index in bulk
        (it may drop one of two composite keys), so this O(index) rebuild
        runs once per merge, never on the ordinary resolution path."""
        self._composite_suffixes = {}
        for (given_key, surname_key, suffix), _person_id in self._identity_index.items():
            if suffix is None or not suffix.startswith(_COMPOSITE_SUFFIX_PREFIX):
                continue
            siblings = self._composite_suffixes.setdefault(
                (given_key, surname_key), [],
            )
            if suffix not in siblings:
                siblings.append(suffix)

    def _composite_variants(
        self, given_key: str, surname_key: str,
    ) -> list[tuple[str, str]]:
        """The (composite suffix, person id) pairs already split off under
        this canonical (given, surname), one dict get (M080/S01 T02).

        A partial repeat mention of a composite split identity states only
        some of the datums the composite digest encodes, so it cannot
        recompute the key. The per-name list lets the exact-suffix route ask
        whether exactly ONE composite identity exists for the name and, if
        so, whether its recorded data exactly agrees with the fact's (the
        caller's ``_fact_states_the_same_vitals`` -- exact equality, never the
        within-threshold tolerance). Two or more composite identities are
        ambiguous and route nowhere, exactly the conservative shape the
        conflict-path variant scan uses."""
        return [
            (suffix, self._identity_index[(given_key, surname_key, suffix)])
            for suffix in self._composite_suffixes.get((given_key, surname_key), ())
            if (given_key, surname_key, suffix) in self._identity_index
        ]

    def _split_off_variants(self, given_key: str, surname_key: str) -> list[tuple[str, Person]]:
        """The (canonical suffix, person) pairs of every split-off identity
        already recorded under this canonical (given, surname) -- a scan
        of the identity index, acceptable because only a split decision
        (a conflict with the default, or no default at all) consults it."""
        return [
            (suffix, self._people[person_id])
            for (v_given, v_surname, suffix), person_id in self._identity_index.items()
            if v_given == given_key and v_surname == surname_key and suffix is not None
        ]

    def identity_variants(
        self, given: str, surname: str, variant_table: VariantTable,
    ) -> tuple[Person, ...]:
        """The split-off identities already recorded under this canonical
        (given, surname), the default identity excluded. Read-only.

        Exposed for the crawl's endpoint-identity decision (M050/S03): a
        candidate that states neither birth data nor an explicit identity
        suffix can only be routed to the default identity, and when this
        returns anything the default is a guess between real people -- the
        edge must be withheld rather than attached to whichever node the
        name happened to create first (INV-02: a withheld edge, never a
        wrong one).

        The identity index scan is acceptable for the same reason
        ``_split_off_variants`` documents: this only runs on the
        identity-less branch, never the ordinary dedup path."""
        key = person_identity_key(
            normalize_display_casing(given), normalize_display_casing(surname), variant_table,
        )
        return tuple(
            person for _suffix, person in self._split_off_variants(key.given, key.surname)
        )

    def _recorded_parents(self, person_id: str) -> frozenset[str]:
        """The parents currently recorded for one person, or the empty set
        when the person is not a node of the parent-child graph.

        ``_parent_child_graph`` only gains a node when a parent-child edge
        touches it. A split-off identity is added to ``_people`` (and the
        identity index) before its first parent-child edge exists, so
        asking the graph directly can raise NetworkXError for a perfectly
        valid Person. Absence of a node means absence of recorded parents,
        not an unknown person -- exactly the reading the callers need."""
        if not self._parent_child_graph.has_node(person_id):
            return frozenset()
        return frozenset(self._parent_child_graph.predecessors(person_id))

    def _recorded_parent_statements(
        self, person_id: str,
    ) -> frozenset[ParentStatement] | None:
        """The row-statements persisted on one child's parent edges, or
        None when the statement side is not complete (M068/S02).

        The comparison the identity guard needs is statement-vs-statement,
        so the recorded side must be the statement captured at record time
        -- never re-derived from the parent nodes, which is exactly what
        drifted in the Alide failure (three re-reads resolved one row's
        parent names to three different node sets).

        None means "unknown/incomplete", never "no parents":

        - the person is not a node of the parent-child graph at all (the
          same absent-node reading ``_recorded_parents`` documents: a
          split-off identity exists in ``_people`` before its first
          parent-child edge does), or
        - any recorded parent edge lacks a statement (an edge recorded
          before statements were persisted, or one whose row's parent name
          was not matchable -- D-08).

        In both cases the caller keeps the pre-M068 id-based comparison
        exactly.  An empty parents set is the caller's own concern, not
        this method's."""
        if not self._parent_child_graph.has_node(person_id):
            return None
        statements: set[ParentStatement] = set()
        for parent_id in self._parent_child_graph.predecessors(person_id):
            statement = self._parent_child_graph.edges[
                parent_id, person_id
            ].get("parent_statement")
            if statement is None:
                return None
            statements.add(statement)
        return frozenset(statements)

    def _is_split_identity(self, person_id: str) -> bool:
        """Is this Person an indexed split-off identity (its key carries a
        canonical suffix), rather than the default identity for its name?

        Used by merge_person_attrs' C1 guard (M042/S05): a person kept
        distinct because a record's own birth data contradicted the default
        must keep the place that split established, never have it replaced by
        a later document's conflicting value. The scan is acceptable here
        because it only runs on a place-field conflict (the rare path, never
        the ordinary merge). Deliberately does not count the
        split_fused_spouses/post-crawl clusters, which are not indexed under a
        suffix (they have no canonical identity key)."""
        return any(
            pid == person_id and suffix is not None
            for (_given, _surname, suffix), pid in self._identity_index.items()
        )

    def _log_identity_rejoined(self, agreed: tuple[str, Person]) -> str:
        """Emit the [identity-rejoined] INFO line and return the agreed
        variant's canonical suffix (already the index's stored form), so
        both rejoin paths share one log format."""
        suffix, person = agreed
        logger.info(
            "[identity-rejoined] %s (split-off identity suffix %r): repeat birth fact "
            "rejoins the existing person instead of minting a new identity",
            person.display_name(), suffix,
        )
        return suffix

    def _log_composite_rejoin(
        self, agreed: tuple[str, Person], datums: int,
    ) -> None:
        """One name-free DEBUG ledger line when a COMPOSITE-suffix rejoin
        routes (M080/S01 T02), mirroring the mint-side ledger line.

        ``datums`` is the number of vital datums the fact states -- a count,
        never a value -- and the line carries only the person id. Safe to
        paste into a bug report verbatim (INV-05), and countable without
        trusting a display name. Non-composite (single-datum) rejoins keep
        their historic [identity-rejoined] line only."""
        suffix, person = agreed
        if suffix is None or not suffix.startswith(_COMPOSITE_SUFFIX_PREFIX):
            return
        logger.debug(
            "[identity-composite] action=rejoin datums=%d person=%s",
            datums,
            person.id,
        )

    def resolve_exact_birth_year_variant(
        self,
        given: str,
        surname: str,
        variant_table: VariantTable,
        birth_year: str | None,
    ) -> str | None:
        """The identity suffix of the split-off same-name identity that states
        EXACTLY this birth year (M060/S05).

        ``resolve_identity_suffix`` keeps its no-conflict path scan-free: a
        row whose stated year sits inside ``CONFLICTING_YEAR_GAP_THRESHOLD``
        of the default is treated as the default person, because a stated
        year difference alone is ordinary calendar/typo drift. That is right
        for a repeat mention and wrong for a row that STATES the year of a
        person the crawl has already split off: the 1888 groom row whose
        1882-looking default is really his same-named relative.

        This is the caller-selectable companion for those rows. It is
        deliberately NOT part of ``resolve_identity_suffix``: it scans the
        split-off variants, so only the low-volume callers (a document's
        marriages and parent-child pairs, which are a handful per document)
        may use it, never the per-mention hot path.

        The evidence is exact and positive: the row's own stated year must
        equal the variant's recorded birth year, compared through the
        machinery's own ``_extract_year`` (no tolerance, no edit distance,
        INV-02). Zero matches (the normal case) and two-plus matches both
        return ``None`` -- an ambiguous year is not a routing signal, and the
        historic default routing stands. ``exact_suffix_identity_route=False``
        disables it with the rest of the M060/S03 route (the field rollback).
        """
        if not self.exact_suffix_identity_route:
            return None
        stated_year = _extract_year(birth_year)
        if stated_year is None:
            return None
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return None
        matches = [
            (suffix, person)
            for suffix, person in self._split_off_variants(key.given, key.surname)
            if _extract_year(person.birth_year) == stated_year
        ]
        if len(matches) != 1:
            return None
        suffix, person = matches[0]
        logger.info(
            "[identity-exact-year] %s states birth year %s, the recorded year of the "
            "split-off identity %r; routing this row there instead of the default",
            person.display_name(), stated_year, suffix,
        )
        return suffix

    def identity_year_differs(
        self,
        given: str,
        surname: str,
        variant_table: VariantTable,
        birth_year: str | None,
        *,
        identity_suffix: str | None = None,
    ) -> bool:
        """Does the identity this row would otherwise join state a
        DIFFERENT birth year from the row's own? (M060/S05)

        The cheap, one-dict-get precheck for
        ``resolve_stated_family_identity_suffix``: only a row whose stated
        year DISAGREES with the identity it is being routed onto can be
        evidence of a second same-named person, so the caller derives the
        row's stated family -- the expensive half, which walks the document's
        own parent-child facts -- only for those rows. A missing year on
        either side, an unstated target, and an equal year all answer False;
        the per-mention hot path never reaches this method.

        ``identity_suffix`` names the identity the row would otherwise join:
        ``None`` (the default) for the ordinary case, or the suffix
        ``resolve_identity_suffix`` just returned. The real corpus's measured
        shape has no unsuffixed default at all -- every same-named row rejoins
        a register-parent-pair variant -- so a precheck that only read the
        default key could never fire there.
        """
        stated_year = _extract_year(birth_year)
        if stated_year is None:
            return False
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return False
        existing_id = self._identity_index.get(
            (key.given, key.surname, _canonical_identity_suffix(identity_suffix)),
        )
        if existing_id is None:
            return False
        target_year = _extract_year(self._people[existing_id].birth_year)
        return target_year is not None and target_year != stated_year

    def resolve_stated_family_identity_suffix(
        self,
        given: str,
        surname: str,
        variant_table: VariantTable,
        birth_year: str | None,
        *,
        couple_members: Iterable[tuple[str, str]] = (),
        identity_suffix: str | None = None,
    ) -> str | None:
        """The identity suffix a row mints for itself when the record states
        a family for its own birth year that the identity it would otherwise
        join does not have (M060/S05).

        The measured defect: two same-named people state 1882 and 1888 (six
        years apart, inside ``CONFLICTING_YEAR_GAP_THRESHOLD``) and the same
        birth place. ``resolve_identity_suffix`` sees no conflict, so the
        1888 row's fact -- and the family the same record states for it --
        merges onto the 1882 default: the wrong wife, the wrong children, and
        a borrowed 1913 union. Stopping the loss after the fact (the merge
        guard and the exact-year reroute) is not enough; the split identity
        has to be MINTED from the row that states the other year.

        The evidence is the record's own family, row-scoped: the caller
        passes only the members the SAME record states for this row
        (``crawl`` derives them from the parent-child facts sharing the
        row's evidence snippet), never a name+year sweep across the whole
        document -- a compilation document repeats a name in many unrelated
        sheets, and sweeping it is how one row collects thirteen spouses.

        ``couple_members`` are the co-parent and the children the record
        places under the row's own pair -- the family the row FORMS. That is
        the row's own stated parent pair (the row plus its co-parent) plus the
        children the same record places under exactly that pair.
        ``crawl`` derives them pair-scoped, never block- or document-wide, and
        a row stated with more than one co-parent contributes nothing.

        Deliberately NOT included: the pair the row was BORN into (a child
        row's father/mother cells). That pair is already the evidence of the
        existing parent-pair split (``resolve_child_identity_suffix_for_parent_conflict``,
        which acts on a full stated pair against recorded parents), and
        re-deciding it here minted identities on every register row whose
        parent cells merely spelled a recorded parent differently -- measured
        on the warm cache. One signal, one home.

        ``identity_suffix`` names the identity the row would otherwise join
        -- ``None`` for the default, or the suffix ``resolve_identity_suffix``
        returned for this row. The measured corpus has both shapes: a row that
        lands on the unsuffixed default, and (far more often) a row that
        rejoins a register-parent-pair variant because that variant is the
        only identity the name has. Both must be able to mint, otherwise the
        row's own stated year never becomes evidence at all.

        A suffix is minted only when ALL of these hold:

        - the row states its own birth year, the join target exists and
          states a DIFFERENT birth year (an equal year is not two people; a
          missing year on either side is no evidence);
        - the record states a family for the row (a non-empty
          ``couple_members``); and
        - the join target positively HAS a recorded family to be different
          from (parents, spouses or children), and it shares no member with
          the stated family.

        Sharing a member, an empty stated family, or a target with no
        recorded family all return ``None``: absence of a recorded family is
        not a statement that the target lacks this one, so the historic
        routing stands (INV-02's conservative side). A near-miss year is
        deliberately untouched here -- this method only answers the
        "different year AND a different stated family" question, and the
        within-threshold tolerance by itself never routes anything.

        The stated-year difference is deliberately allowed to be small: this
        is the split direction, and the repo's rule for the irreversible
        direction (merging two real people) is that it may not lean on the
        drift tolerance (``_duplicate_merge_allowed``). A real person whose
        year drifts between documents AND whose family is first recorded in
        the later document can therefore be split into two nodes for a human
        to merge -- the safe direction, and the one the merge guard already
        requires.

        Rejoin before mint: an already-existing split-off identity stating
        exactly this year is returned through
        ``resolve_exact_birth_year_variant`` (the same exact-year evidence, no
        second variant scan of our own). Otherwise the suffix is the row's
        stated year in canonical form -- the same shape
        ``resolve_identity_suffix`` mints -- so repeat
        mentions of the same split person land on one node.

        ``exact_suffix_identity_route=False`` disables this with the rest of
        the M060/S03 routing (the field rollback): no identity is minted and
        no family evidence is consulted, restoring pre-M060 routing exactly.
        """
        if not self.exact_suffix_identity_route:
            return None
        stated_year = _extract_year(birth_year)
        if stated_year is None:
            return None
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return None
        target_id = self._identity_index.get(
            (key.given, key.surname, _canonical_identity_suffix(identity_suffix)),
        )
        if target_id is None:
            return None
        target_year = _extract_year(self._people[target_id].birth_year)
        if target_year is None or target_year == stated_year:
            return None

        def member_keys(names: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
            keys: set[tuple[str, str]] = set()
            for member_given, member_surname in names:
                member_key = person_identity_key(
                    normalize_display_casing(member_given),
                    normalize_display_casing(member_surname),
                    variant_table,
                )
                if member_key.is_matchable:
                    keys.add((member_key.given, member_key.surname))
            return keys

        couple_keys = member_keys(couple_members) - {(key.given, key.surname)}
        if not couple_keys:
            return None
        recorded = self._recorded_family_keys(target_id, variant_table)
        if not recorded or (couple_keys & recorded):
            return None
        existing = self.resolve_exact_birth_year_variant(
            given, surname, variant_table, birth_year,
        )
        if existing is not None:
            return existing
        suffix = _canonical_identity_suffix(birth_year)
        logger.info(
            "[identity-family-split] %s states birth year %s with a family the "
            "identity it would otherwise join (b. %s) does not have; minting the "
            "distinct same-named identity %r instead of merging the families",
            self._people[target_id].display_name(), stated_year, target_year, suffix,
        )
        return suffix

    def _recorded_family_keys(
        self, person_id: str, variant_table: VariantTable,
    ) -> set[tuple[str, str]]:
        """The canonical name keys of every family member already recorded
        for one Person -- its parents, spouses and children.

        Used only by ``resolve_stated_family_identity_suffix`` to ask whether
        a record's stated family shares a member with what the join target
        already has. Read-only; the edge walks are the O(edges) reads
        ``spouses_of``/``children_of`` already document, acceptable because
        this runs only for a row that already passed the cheap
        year/different-target checks."""
        if person_id not in self._people:
            return set()
        member_ids = (
            set(self.parents_of(person_id))
            | set(self.spouses_of(person_id))
            | set(self.children_of(person_id))
        )
        keys: set[tuple[str, str]] = set()
        for member_id in member_ids:
            member = self._people.get(member_id)
            if member is None:
                continue
            member_key = person_identity_key(
                normalize_display_casing(member.primary_given),
                normalize_display_casing(member.primary_surname),
                variant_table,
            )
            if member_key.is_matchable:
                keys.add((member_key.given, member_key.surname))
        return keys

    def resolve_child_identity_suffix_for_parent_conflict(
        self, given: str, surname: str, variant_table: VariantTable,
        parent_id: str, birth_year: str | None, birth_place: str | None,
        parent_pair_ids: tuple[str, ...] | None = None,
        parent_pair_statements: tuple[ParentStatement, ...] | None = None,
    ) -> str | None:
        """A child-specific companion to resolve_identity_suffix, catching
        a case that check alone misses: two different children sharing a
        name (e.g. cousins both named after the same grandparent) whose
        birth years happen to fall within CONFLICTING_YEAR_GAP_THRESHOLD
        of each other -- close enough that the birth-year/place check
        alone treats them as the same person and merges them, even though
        the *existing* default (given, surname) identity already has
        MAX_PARENTS_PER_CHILD recorded parents, neither of which is
        parent_id.

        Real-world bug found reviewing Gramps imports: Gottlieb Rehberg
        and Lydia Kessler's daughter Adele (b. 15 Oct 1932) absorbed
        Bernhard Rehberg and Rosina Fischer's unrelated daughter, also
        named Adele Rehberg (b. 24 Sep 1934) -- a 2-year gap, well
        under the typo/calendar-drift tolerance -- so Bernhard's Adele
        was silently discarded rather than split off, with no note (the
        gap wasn't wide enough for merge_person_attrs to flag it either).

        Deliberately requires this fact's own birth_year/birth_place to
        actually *differ* from what's already recorded (no gap tolerance
        -- any difference counts), not merely that a 3rd distinct parent
        showed up: when the two facts' vital data agree (or neither has
        any), a 3rd distinct parent is ambiguous on its own -- it may
        still be the same child compiled from two overlapping records --
        and the existing would_exceed_max_parents rejection already
        handles that case correctly by leaving the extra parent unlinked
        without splitting the identity (see
        test_crawl_structural.test_run_crawl_rejects_a_third_distinct_parent,
        which deliberately keeps both sheets' Otto identical for this
        reason). It's only once the vital data itself disagrees that a
        3rd distinct parent becomes real evidence of a different person,
        which is what this method adds on top of would_exceed_max_parents
        (itself reused here, since "a 3rd distinct parent is essentially
        always a name collision" is exactly the judgment already made at
        that check -- this just applies it at identity-resolution time
        instead of after the wrong merge already happened and
        relationships built from this document were left with nothing to
        attach to).

        M042/S04 adds the record's own parent PAIR as a second, equally
        non-heuristic signal (``parent_pair_ids``: the distinct parent ids
        the fact's own sheet/row states for this child). When that pair is
        provably different from the parents already recorded on the default
        identity (every id is a resolved, distinct Person), the fact is a
        different family's statement about this name -- the pair itself is
        the evidence, exactly as a register's Father/Mother columns already
        split same-named rows (registers._parent_pair_suffix). A pair that
        is merely incomplete (one resolvable parent) is never a pair and
        keeps the old rejection (absence of evidence). When both signals
        are absent the method returns None, so the caller keeps today's
        would_exceed_max_parents rejection unchanged (no guessing).

        The split is bounded to one identity per (name, parent statement):
        an already-minted split-off identity whose recorded parent set
        equals the fact's pair is preferred and its suffix returned,
        otherwise the suffix is keyed on the statement set itself in
        statement mode (``_statement_identity_suffix`` -- a year-free
        digest, so two different same-named couples no longer collide) or
        on the parents' canonical names under the rollback. Either way
        repeat mentions rejoin the split and no recursive split can occur.

        M091/S02 makes the ENTRY GATE pair-atomic.  The historic gate is
        single-parent (``would_exceed_max_parents(existing_id, parent_id)``):
        a register row emits two facts about ONE child -- a father-side fact
        and a mother-side fact, each carrying the row's whole parent pair --
        and the father-side fact's own ``parent_id`` is already a recorded
        parent of the default identity, so the gate returned False and that
        fact kept the default identity while the mother-side fact (whose
        single parent was not recorded) split onto a pair-keyed identity.
        The row's couple therefore landed on two same-named child nodes
        (the ``parent_pair_scatter_pairs`` census, counter 19).  A COMPLETE
        fact pair (>= ``MAX_PARENTS_PER_CHILD`` distinct ids) that differs
        from the default identity's COMPLETE recorded parent set is itself
        the evidence, so it falls through to the pair-keyed split below even
        when the single ``parent_id`` is already recorded; an absent or
        incomplete pair (fewer than two distinct ids) keeps the single-parent
        gate and returns None, and so does a pair that names a parent set the
        default identity has only partly recorded -- there the row is
        completing the same child, not contradicting a completed couple.
        Both halves of one row's pair thus resolve to the SAME suffix,
        because both land on the pair/statement comparison that already keys
        the split -- no new comparison vocabulary (INV-02).

        M091/S03 makes the entry gate STATEMENT-atomic as well.  The
        resolved-ID pair is asymmetric across one register row's two facts:
        the co-parent cell can resolve on one fact and be withheld on the
        other (``co_parent_person`` None -> no ``parent_pair_ids``), so one
        fact fell through to the pair-keyed split while the other kept the
        default identity -- the residual scatter (docs/open_tasks.md
        section 109, "co-parent never resolved into the pair" and
        "complete id pair with incomplete statement pair").  The STATEMENT
        pair is symmetric: both facts carry the row's same two parent-cell
        names, so both build the same ``fact_parent_pair_statements``.  A
        COMPLETE stated pair that differs from the recorded statement pair
        therefore falls through to the statement-keyed split even when the
        resolved-ID pair is incomplete.  The gate still fires only against a
        COMPLETE recorded parent set (by statement when both sides carry
        one, else by node ids), so a complete stated pair completing a child
        that records fewer than two parents still merges -- it never mints a
        duplicate.  An absent or incomplete stated pair keeps the historic
        single-parent gate exactly, and the ``parent_statement_identity_guard``
        rollback keeps the pre-M068 node-id comparison when it is off.

        M068/S02 moves the pair comparison from node ids to parent
        STATEMENTS whenever both sides are complete: ``parent_pair_statements``
        is the record row's own reading of its two parent cells (canonical
        name + the row's stated birth year/place, built by
        ``build_parent_statement``), and the recorded side is the statement
        persisted on the child's parent edges at record time
        (``_recorded_parent_statements``) -- never re-derived from the
        parent nodes, which is exactly what drifted in the Alide failure
        (three re-reads resolved one row's parent names to three different
        node sets).  Equal statements are a node-only difference: the row
        says exactly what is already recorded, so no identity is minted
        (a name-free DEBUG line records the refusal and the caller's
        existing third-parent rejection + INV-03 note carries it).  Any
        incompleteness -- fewer than two matchable statements on either
        side, an edge recorded before statements were persisted, or the
        ``parent_statement_identity_guard`` rollback -- keeps the pre-M068
        node-id comparison exactly: absence of evidence must never become
        a refusal."""
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        existing_id = self._identity_index.get((key.given, key.surname, None))
        if existing_id is None:
            return None
        # Only ids that are actual Person nodes can form a pair: an id this
        # graph has never minted is not a resolved parent statement, so it
        # must shrink the pair (absence of evidence) instead of raising at
        # the name-key construction below.
        fact_pair = frozenset(
            pid for pid in (parent_pair_ids or ()) if pid in self._people
        )
        fact_statements = frozenset(parent_pair_statements or ())
        recorded_statements = (
            self._recorded_parent_statements(existing_id)
            if self.parent_statement_identity_guard
            else None
        )
        if not self.would_exceed_max_parents(existing_id, parent_id):
            # Pair-atomic gate (M091/S02, statement-atomic since M091/S03): a
            # complete stated pair that differs from the default identity's
            # COMPLETE recorded parent set is the row's own evidence of a
            # different family, even when the single parent id it is being
            # resolved against happens to already be recorded.  Without this,
            # one register row's father-side fact merges while its
            # mother-side fact splits, scattering the couple.  The statement
            # pair is the symmetric signal (both facts of one row build the
            # same one); the resolved-id pair is the fallback for the
            # pre-M068 edges and the guard-off rollback.  An absent or
            # incomplete pair is not a pair, and a partly recorded identity is
            # a child still missing a parent (the row completes it) rather
            # than one contradicting a recorded couple: both keep the historic
            # single-parent rejection exactly (absence of evidence, INV-02).
            id_pair_complete = len(fact_pair) >= MAX_PARENTS_PER_CHILD
            statement_pair_complete = (
                self.parent_statement_identity_guard
                and len(fact_statements) >= MAX_PARENTS_PER_CHILD
            )
            if not (id_pair_complete or statement_pair_complete):
                return None
            recorded_parents = self._recorded_parents(existing_id)
            if len(recorded_parents) < MAX_PARENTS_PER_CHILD:
                return None
            statements_comparable = (
                statement_pair_complete
                and recorded_statements is not None
                and len(recorded_statements) >= MAX_PARENTS_PER_CHILD
            )
            if statements_comparable:
                # Statement-vs-statement is the comparison whenever both
                # sides are complete; the node-id equality is only the
                # "states exactly what is recorded" case where nothing new
                # is stated at all (the vital tail below may still split on
                # the child's own differing birth data, as it always has).
                if (
                    fact_statements == recorded_statements
                    and id_pair_complete
                    and fact_pair == recorded_parents
                ):
                    return None
            elif id_pair_complete:
                if fact_pair == recorded_parents:
                    return None
            else:
                # A complete stated pair whose recorded side carries no
                # complete statement cannot be compared by statement, and an
                # incomplete id pair is not a pair: the historic single-parent
                # gate stands (absence of evidence, never a refusal).
                return None
        existing = self._people[existing_id]
        existing_year, new_year = _extract_year(existing.birth_year), _extract_year(birth_year)
        year_differs = existing_year is not None and new_year is not None and existing_year != new_year
        existing_place = normalize_place(existing.birth_place) if existing.birth_place else None
        new_place = normalize_place(birth_place) if birth_place else None
        place_differs = existing_place is not None and new_place is not None and existing_place != new_place

        # Statement mode needs BOTH sides complete: the fact must state two
        # matchable parent cells and the child's recorded edges must all
        # carry a statement.  Anything less cannot prove the rows agree, so
        # the pre-M068 node-id comparison runs unchanged (no refusal from
        # absence of evidence).
        statement_mode = (
            self.parent_statement_identity_guard
            and len(fact_statements) >= MAX_PARENTS_PER_CHILD
            and recorded_statements is not None
            and len(recorded_statements) >= MAX_PARENTS_PER_CHILD
        )
        pair_differs = False
        if statement_mode:
            if fact_statements != recorded_statements:
                pair_differs = True
            elif not (year_differs or place_differs):
                # Same statement, different node ids: the row states exactly
                # what is already recorded and only the duplicate node a
                # re-read resolved to differs -- no new identity.  Name-free
                # ledger line (INV-05); the caller's would_exceed_max_parents
                # rejection and its INV-03 note carry the refusal.
                logger.debug(
                    "[parent-statement] action=refuse-mint reason=node-only "
                    "person=%s parent=%s",
                    existing_id,
                    parent_id,
                )
                return None
        elif len(fact_pair) >= MAX_PARENTS_PER_CHILD:
            recorded = self._recorded_parents(existing_id)
            pair_differs = fact_pair != recorded

        if not (year_differs or place_differs or pair_differs):
            return None
        if pair_differs:
            # Bound the split to one identity per (name, parent pair): an
            # existing split-off identity already carrying exactly this
            # pair is the same child mentioned again, not a new one.  In
            # statement mode the match is statement-vs-statement; the
            # fallback keeps the node-id rejoin.  A statement-differing pair
            # with no complete id set (M091/S03) still mints the
            # statement-keyed identity: the statement pair is the row's
            # symmetric, name-derived evidence, and it is what makes both
            # facts of one register row resolve to the same child.
            for suffix, person in self._split_off_variants(key.given, key.surname):
                if statement_mode:
                    matched = (
                        self._recorded_parent_statements(person.id) == fact_statements
                    )
                else:
                    matched = self._recorded_parents(person.id) == fact_pair
                if matched:
                    return suffix
            # Key the split on the record's own STATEMENT (M068/S03) so two
            # different same-named couples -- same canonical parent names,
            # different stated birth data -- mint distinct identities instead
            # of colliding on a name-only suffix.  The token is a year-free
            # digest (``_statement_identity_suffix``): stated years must
            # never reach the suffix because ``_canonical_identity_suffix``
            # reads a 3-4 digit run as a birth year.  The pre-S03 name-only
            # suffix (the registers' "register-parents ..." vocabulary) stays
            # the rollback: ``parent_statement_identity_guard`` off never
            # gets here in statement mode and keeps the name key exactly.
            if statement_mode:
                return _statement_identity_suffix(fact_statements)
            pair_names = sorted(
                normalize_name(
                    f"{self._people[pid].primary_given} {self._people[pid].primary_surname}"
                )
                for pid in fact_pair
            )
            return "parents-" + "-".join(pair_names)
        return birth_year or birth_place or f"distinct-from-{existing_id}"

    def resolve_parent_identity_suffix_for_co_parent(
        self, given: str, surname: str, variant_table: VariantTable,
        co_parent_id: str,
    ) -> str | None:
        """The parent-side companion to the child split (M042/S04, D1).

        A family sheet can name a parent with nothing but a bare name
        while the record's own other parent row is fully resolved. When
        the bare name's default identity is chronologically impossible as
        the child's parent (e.g. it died before the child was born) and
        exactly one OTHER same-named identity is already recorded as the
        co-parent's spouse, that other identity is the one the record's
        own parent PAIR names -- return its suffix so the caller can
        re-attempt the edge on it instead of rejecting the right parent
        for the wrong node's data.

        Deliberately conservative (INV-02): only a split-off identity
        already linked to the co-parent is a candidate; zero candidates
        (nothing proves another person), two or more (ambiguous), or the
        default itself already being the co-parent's spouse all return
        None, which leaves today's rejection untouched. No name
        heuristics, no edit distance -- the record's stated couple is the
        whole signal."""
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        default_id = self._identity_index.get((key.given, key.surname, None))
        if default_id is None or default_id == co_parent_id:
            return None
        co_spouses = set(self.spouses_of(co_parent_id))
        if default_id in co_spouses:
            return None  # the default already is the record's pair
        candidates = [
            (suffix, person)
            for suffix, person in self._split_off_variants(key.given, key.surname)
            if person.id in co_spouses and person.id != co_parent_id
        ]
        if len(candidates) != 1:
            return None
        return candidates[0][0]

    def resolve_sibling_identity_suffix_for_parent_collision(
        self, given: str, surname: str, variant_table: VariantTable,
        other_id: str, current_id: str,
    ) -> str | None:
        """Resolve a sibling-side same-name collision (M042/S04, D2).

        The caller has a stated SIBLING fact between ``other_id`` and a
        person the sibling side resolved to (``current_id``), but the two
        are already recorded as parent-child -- the bare sibling name
        collapsed onto the parent instead of onto this family's child.
        The record itself states the sibling pair, and the pcf loop has
        already minted (or can find) the distinct same-named child; this
        method returns that child's suffix.

        A candidate must be a same-named identity other than
        ``current_id``/``other_id`` that shares at least one recorded
        parent with ``other_id`` -- the parent-pair data, not a guess,
        supports it being the stated sibling. Exactly one candidate
        returns its suffix; zero or several return None, leaving the
        caller's existing rejection path untouched (INV-02/INV-03)."""
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return None
        pcg = self._parent_child_graph
        other_parents = set(pcg.predecessors(other_id)) if pcg.has_node(other_id) else set()
        if not other_parents:
            return None
        candidates: list[tuple[str, Person]] = []
        for suffix, person in self._split_off_variants(key.given, key.surname):
            if person.id in (current_id, other_id):
                continue
            person_parents = set(pcg.predecessors(person.id)) if pcg.has_node(person.id) else set()
            if not (person_parents & other_parents):
                continue
            candidates.append((suffix, person))
        if len(candidates) != 1:
            return None
        return candidates[0][0]

    def resolve_degenerate_same_name_child_suffix(
        self, parent_id: str, given: str, surname: str, variant_table: VariantTable,
    ) -> str | None:
        """The degenerate same-name parent-child split's suffix (T02).

        The caller has already established one of the record's own
        parent-child facts collapsed: both its sides resolved to the same
        Person node (crawl.py's pcf loop), or the fact side resolved to
        the same default node the parent side resolved to (crawl.py's
        person_facts loop). A person cannot be their own parent, so the
        collapse is NOT discardable noise -- it is the record's positive
        structural statement that two distinct people are in play: a
        same-named child (typically an infant whose row carries only its
        death data) and the adult it was named after. This method answers
        the only question the caller still needs answered: is the collapse
        actually a same-name one (this identity's canonical key equals the
        child names' canonical key under person_identity_key -- the same
        resolution every identity decision uses)? When it is, return the
        machinery's existing "distinct-from-{id}" vocabulary so the child
        side re-resolves onto its own identity; when it is not, return
        None and the caller keeps the old skip.

        No data predicates, no chronology, no new comparison vocabulary --
        the name equality plus the caller's established same-node collapse
        is the whole signal (INV-02: a stated structural fact, not a
        heuristic). Non-matchable keys (D-08: a missing name part can
        never be identity-matched) return None for the same reason they
        are never read from or written to the identity index.

        Like resolve_identity_suffix's returns, the suffix goes through
        _canonical_identity_suffix at get_or_create_person, so repeat
        mentions of the split child hash back to this one identity for as
        long as the graph lives -- while remaining deliberately
        non-canonical across documents (MEM119: the documented over-split
        trade; the review surface and a human merge in Gramps are the
        remedy)."""
        parent = self._people.get(parent_id)
        if parent is None:
            return None
        parent_key = person_identity_key(
            parent.primary_given, parent.primary_surname, variant_table,
        )
        child_key = person_identity_key(given, surname, variant_table)
        if not (parent_key.is_matchable and child_key.is_matchable):
            return None
        if (parent_key.given, parent_key.surname) != (child_key.given, child_key.surname):
            return None
        return f"distinct-from-{parent_id}"

    def subject_visit_conflict(
        self, person_id: str, birth_year: str | None, birth_place: str | None,
    ) -> str | None:
        """Does this birth_year/birth_place -- pulled from a document's own
        account of *this specific person_id* (e.g. their own row on a
        family group sheet) -- conflict with what's already recorded for
        them?

        Used right after extraction, before any relationships from that
        document are attached: the BFS queue only ever stores (given,
        surname, depth) with no identity_suffix, so a person who was
        already split into multiple same-named identities resolves back
        to whichever node happens to be the default one when popped as
        the crawl subject -- not necessarily the one this particular
        document is actually about. A conflict here is the signal that
        this document is very likely about a different same-named
        individual, and relationships built from it should not be
        attached to person_id."""
        person = self._people[person_id]
        for field_name, new_value, existing_value in (
            ("birth_year", birth_year, person.birth_year),
            ("birth_place", birth_place, person.birth_place),
        ):
            if new_value and existing_value:
                conflict = _describe_conflict(field_name, existing_value, new_value)
                if conflict:
                    return conflict
        return None

    def existing_identities(
        self, given: str, surname: str, variant_table: VariantTable,
    ) -> tuple[Person, ...]:
        """Every person already recorded under this canonical name -- the
        default identity plus any split-off identities -- WITHOUT creating
        one. Read-only (M050/S04 T04).

        The crawl's couple-first mother rule needs to ask what a parent
        cell's name already denotes before it decides whether to mint a
        fresh mother identity; ``get_or_create_person`` cannot answer that
        question without answering it by creating the node. The scan is the
        same rare-path identity-index read ``identity_variants`` documents."""
        key = person_identity_key(
            normalize_display_casing(given),
            normalize_display_casing(surname),
            variant_table,
        )
        if not key.is_matchable:
            return ()
        ids = {
            person_id
            for (v_given, v_surname, _suffix), person_id in self._identity_index.items()
            if v_given == key.given and v_surname == key.surname
        }
        return tuple(self._people[pid] for pid in sorted(ids, key=lambda pid: int(pid[1:])))

    def death_row_corroborates_identity(
        self,
        person_id: str,
        *,
        origin_place: str | None = None,
        stated_birth_year: str | None = None,
        stated_birth_place: str | None = None,
        parent_cell_names: tuple[tuple[str, str], ...] = (),
        variant_table: VariantTable,
    ) -> bool:
        """Does this recorded identity POSITIVELY corroborate a death row
        that names only this person's name (M094/S01 T02, R165)?

        A columnar death register states the deceased's name and event, but
        its ``Birthplace``/``Born`` column states the person's ORIGIN, not a
        birth datum of the row's own subject (``registers.py``). Name alone
        cannot choose between two same-named identities -- the 28 Dec 1864
        Poland-born death of the b.1809 father landed on his b.1844 Neu
        Arcis son -- so a death row may only attach where a separate
        statement corroborates it. Three channels, each a positive,
        equality-only comparison in the machinery's own vocabulary (INV-02:
        no similarity, no edit distance, no phonetic key):

        * ``origin_place``: the row's stated origin equals this identity's
          recorded ``birth_place`` after ``normalize_place`` (both stated).
          This is the register's origin column: a b.1809 Polen father's
          recorded birth place names the same origin the 1864 row states.
        * ``stated_birth_year`` / ``stated_birth_place``: the row's own
          stated birth data positively agrees with this identity's recorded
          birth data by ``_fact_positively_agrees_with_variant`` -- every
          both-stated pair conflict-free and at least one pair EQUAL. A
          missing side is silence, never agreement.
        * ``parent_cell_names``: a name the row's parent cells state
          resolves (``person_identity_key`` + variant table) to one of this
          identity's recorded parents (``parents_of``). The record's own
          parentage is the structural statement that the row is this family's
          person.

        Any one channel is enough; none is required (a row with no
        corroborating signal at all -- the 1973 Portland GEDLIST class --
        corroborates nobody). The predicate is deliberately generic: it
        decides whether THIS identity is corroborated, not whether a death
        should be merged, so the caller owns all death-specific policy. It
        is read-only: no identity, statement or memo changes.
        """
        person = self._people.get(person_id)
        if person is None:
            return False
        if (
            origin_place
            and person.birth_place
            and normalize_place(origin_place) == normalize_place(person.birth_place)
        ):
            return True
        if (stated_birth_year or stated_birth_place) and (
            _fact_positively_agrees_with_variant(
                person, stated_birth_year, stated_birth_place,
            )
        ):
            return True
        if parent_cell_names:
            recorded: set[tuple[str, str]] = set()
            for parent_id in self.parents_of(person_id):
                parent = self._people.get(parent_id)
                if parent is None:
                    continue
                key = person_identity_key(
                    normalize_display_casing(parent.primary_given),
                    normalize_display_casing(parent.primary_surname),
                    variant_table,
                )
                if key.is_matchable:
                    recorded.add((key.given, key.surname))
            if recorded:
                for given, surname in parent_cell_names:
                    key = person_identity_key(
                        normalize_display_casing(given),
                        normalize_display_casing(surname),
                        variant_table,
                    )
                    if key.is_matchable and (key.given, key.surname) in recorded:
                        return True
        return False
