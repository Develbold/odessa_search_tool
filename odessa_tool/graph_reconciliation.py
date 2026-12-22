"""Post-crawl family-consistency reconciliation and the moves of death and birth facts it makes."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .graph_records import FamilyConsistencyChange
from .graph_records import logger as _graph_logger
from .graph_vital_agreement import (
    CONFLICTING_YEAR_GAP_THRESHOLD,
    MAX_CHILD_EVENT_LINK_YEARS,
    _death_precedes_birth,
    _extract_year,
)
from .models import STATEMENT_FIELDS, ParentStatement, Person, Relationship
from .normalization import (
    VariantTable,
    normalize_display_casing,
    normalize_place,
    person_identity_key,
)
from .sanity import (
    MAX_LIFESPAN_YEARS,
    MIN_MARRIAGE_AGE_YEARS,
    MIN_PARENT_CHILD_GAP_YEARS,
    death_date_precedes_birth_date,
    parse_date,
)

if TYPE_CHECKING:
    import networkx as nx


class FamilyReconciliationMixin:
    # Annotation-only declarations of the state ``PersonGraph.__init__``
    # creates: this mixin reads them off ``self``, and nothing here binds a
    # value (no runtime effect). Keep the types in step with ``graph.py``.
    _date_tallies: dict[str, dict[str, dict[str, set[str]]]]
    _marriages: dict[frozenset[str], tuple[str | None, str | None]]
    _parent_child_graph: nx.DiGraph
    _people: dict[str, Person]
    _topology_version: int
    _withheld_parent_child_pairs: set[tuple[str, str]]
    g: nx.MultiDiGraph
    impossible_fact_withholding: bool

    # ------------------------------------------------------------------
    # Post-crawl family consistency and event linking (M050/S05 T03)
    # ------------------------------------------------------------------

    def reconcile_family_consistency(
        self, variant_table: VariantTable, logger: logging.Logger | None = None,
        *, reattach_death_before_family: bool = True,
        split_concurrent_union_fathers: bool = True,
        merge_cross_document_rows: bool = True,
        rederive_missing_parent_edges: bool = True,
        reattribute_shifted_parent_cells: bool = True,
        residual_same_statement_merge: bool = True,
        day_level_birth_tolerance: bool = True,
        same_content_duplicate_merge: bool = True,
    ) -> list[FamilyConsistencyChange]:
        """Final family-consistency pass, run after fact ingestion and
        before export.

        The crawl resolves each document in isolation, so a family that
        spans several same-named identities can still be internally
        inconsistent when the last document is merged: a child attached to
        the grandfather instead of the father, a death event left on the
        wrong generation, duplicate identities for one person, a birth and
        death record on two same-named child nodes, and parent-child edges
        whose dates the moves have made impossible. This pass reconciles
        those at graph level, using only the machinery's own comparisons
        (``parse_date``, ``normalize_place``, ``sanity.check_parent_child``,
        ``person_identity_key``) -- no edit distance, no new similarity
        heuristic.

        The ordered sub-passes below (5b and 5c were added by M076):

        1. reassign a child's duplicate/wrong-generation father to the
           father whose recorded spouse is the child's resolved mother;
        2. move a dated death event off a child who has children born after
           it onto the parent whose recorded origin the death remark
           matches;
        3. move (or withhold) a stated death that provably is not this
           person's -- a family whose every dated event follows the death by
           more than a generation, or a stated lifespan past the plausible
           maximum -- onto the same-named child who positively owns it, so
           the duplicate merge can then collapse the adult with its hollow
           fragment (M060/S06);
        4. merge duplicate identities for one person when birth data and
           parent pair agree and the duplicate carries no independent facts
           (a hollow death-move remnant, or a restatement with no family);
        5. move a spouse edge onto the same-named identity its source row's
           own stated birth data describes, when the endpoint it was
           resolved onto now contradicts that data and exactly one identity
           positively agrees (zero or several agreeing identities withhold
           the edge with an INV-03 note);
        5b. re-derive a dropped parent edge from the same-stable_id sibling
           node (M076/S01): when two nodes share one content stable id
           (same name, birth and death) AND a recorded spouse, one carries
           two recorded parent cells and the other carries exactly one of
           them, the empty father-or-mother cell is a dropped edge rather
           than a parent disagreement -- INV-02's different-parent split
           requires both sides to STATE a parent and differ, so a cell the
           partial node never states is missing data, not evidence of a
           second family. The empty cell's edge (its evidence and row
           statement) is copied from the fuller node BEFORE the duplicate
           merge runs, so the pair becomes parent-set-equal and the ordinary
           merge can collapse it. Strict guards: same stable id, a shared
           recorded spouse, a non-empty partial parent set, a strict
           name-key subset, no direct edge between the pair, and exactly the
           stated missing cells -- a node with no parent data, a differently
           stated parent, or the 8 different-parent clusters gain nothing. A
           re-run cannot re-add an edge: after the copy the sets are equal.
           CONDITIONAL (``rederive_missing_parent_edges``): skipped entirely
           when the field rollback is off;
        5c. re-attribute a SHIFTED parent cell to its correct cell (M076/S02):
           a cell's role is the sex its labelled column states (D-14), and
           sex is a statement-backed field, so a name recorded in the wrong
           cell leaves its node holding both sexes while only the merge
           winner -- whichever document arrived first -- decides the exported
           HUSB/WIFE slot. When exactly one stated value is corroborated by a
           document that also places a co-parent of the SAME child in the
           complementary cell (a complete, self-consistent couple) and the
           other has no such companion, the winner moves to the corroborated
           value: the name is re-attributed to the correct cell without
           adding, removing or re-pointing an edge. Symmetric for
           mother-in-father-cell and father-in-mother-cell; both sides
           corroborated, neither corroborated, a parent with one stated cell,
           a child with fewer than two recorded parents and a value that
           already wins are all left untouched, so a genuinely different
           parent name (the different-parent bucket, INV-02) never moves.
           Its terminal step, ``_withhold_same_sex_parent_edges`` (run after
           every pass that moves a parent edge), withholds the later parent
           edge of a pair that is STILL same-sex after the repair -- that
           pair is a real conflict rather than a shifted cell, and exporting
           it would render a same-sex HUSB/WIFE couple. INV-03 shape: edge
           rejected, both people kept, note on both.
           CONDITIONAL (``reattribute_shifted_parent_cells``): skipped
           entirely when the field rollback is off;
           its terminal grandmother gate, ``_withhold_grandmother_mother_edges``
           (always run, M081/S01), withholds a child's stated-mother edge when
           that "mother" is the father's OWN recorded mother -- the
           document-order-independent form of the crawl-time register gate,
           which only fires when the father's parents arrived first.
           INV-03 shape: edge rejected, both people kept, note on both;
        6. re-run the duplicate merge when sub-pass 5 removed an edge or
           sub-pass 5b added a parent edge (M060/S04, M076/S01): a duplicate
           whose only family structure was the borrowed union is hollow only
           AFTER that move, so the sub-pass 4 refusal was correct when it
           ran and is stale by now. The same conservative predicate decides
           again -- no tolerance is relaxed, no similarity measure is added
           -- and a duplicate that still carries its own family is still
           refused;
        7. merge two differently-named identities that are two
           transcriptions of ONE family-sheet row (M057/S02): identical
           fully-dated birth (year, month AND day), identical recorded
           parent set, at least two other shared children, compatible
           place/death/sex data, no direct edge -- and no single document
           asserting both (the twin guard: the two identities' parent-child
           edge documents must be disjoint). The given names differ, so the
           name key can never fold them; the evidence is purely structural.
           CONDITIONAL (``merge_cross_document_rows``): skipped entirely when
           the field rollback is off;
        8. split one father's two concurrent recorded unions onto two
           same-named identities (M061/S02): when both unions hold at least
           two dated children and their childbearing windows overlap beyond
           a single shared year (or interleave), the older union stays with
           the original father and the other union's spouse edge, marriage
           and children move to a fresh distinct same-named father. Adjacent
           windows -- an ordinary remarriage -- refuse, and a child whose
           second parent cell is unrecorded is never a union;
        9. move a family off a death-correct same-named identity onto the
           adult the source records for it (M060/S06), withholding the
           family when more than one same-named identity could own it and
           minting a distinct dateless adult when none exists;
        10. link a same-named child's separate birth and death records when
           the death falls after the birth inside a plausible child
           lifespan;
        11. withhold parent-child edges whose parent death now precedes the
           child's birth, or whose child's birth predates the parent's other
           recorded children by more than a plausible maximum (INV-03: edge
           rejected, both people kept);
        11a. withhold a stated BIRTH that its own dated children prove false
           (M097/S05): the birth is stated once, every dated child's birth
           year is strictly earlier, and those children's winning birth
           statements cite at least two independent documents -- the FACT is
           rejected, so the correct child edges survive (INV-03) instead of
           being withheld on the impossible birth;
        12. note each same-name pair the duplicate merge (sub-pass 4) leaves
           split because one side states a vital datum the other lacks -- an
           INV-03 note on both nodes naming the field labels only, plus one
           DEBUG ledger line with action/reason and ids -- and
        13. emit one DEBUG ledger line per correction -- person ids, reason
           code and stated years only, never a name or document text.

        Returns the recorded changes in application order. Safe to call more
        than once: every sub-pass is keyed on a still-present inconsistency,
        so a second call finds nothing left to do.

        ``reattach_death_before_family`` is sub-pass 9's field rollback
        (``config.CrawlConfig`` / ``--no-death-before-family-reattach``):
        with it False the reattachment sub-pass is skipped entirely and the
        pre-M060/S06 shape is restored exactly -- the impossible child edges
        are still withheld by sub-pass 11 with their note, they are simply
        never moved, and the same-named adult fragment stays split.

        ``split_concurrent_union_fathers`` is sub-pass 8's field rollback
        (``config.CrawlConfig`` / ``--no-concurrent-union-father-split``):
        with it False no father is split and no identity minted, so the fused
        father keeps both unions exactly as the crawl resolved them. Every
        other sub-pass still runs, and none of them moves or empties a union
        on its own -- a child's parent pair is only moved by this sub-pass.

        ``merge_cross_document_rows`` is sub-pass 7's field rollback
        (``config.CrawlConfig`` / ``--no-cross-document-row-merge``): with it
        False the cross-document row merge is skipped entirely and both
        transcriptions stay as separate nodes, exactly as the crawl resolved
        them. Every other sub-pass still runs; a pair that already merged as
        an ordinary same-name duplicate is unaffected (that is sub-pass 4's
        predicate, not this one).

        ``rederive_missing_parent_edges`` is sub-pass 5b's field rollback
        (``config.CrawlConfig`` / ``--no-parent-edge-rederivation``): with it
        False the missing-parent re-derivation is skipped entirely, so the
        partial node keeps its empty cell and the pair stays split exactly as
        the crawl resolved it. Every other sub-pass still runs.

        ``reattribute_shifted_parent_cells`` is sub-pass 5c's field rollback
        (``config.CrawlConfig`` / ``--no-parent-cell-reattribution``): with it
        False the shifted-cell re-attribution is skipped entirely, so each
        parent keeps whichever cell role the crawl recorded first -- the
        pre-M076/S02 export slotting exactly. Its terminal same-sex withhold
        is skipped with it, because the pre-M076/S02 behaviour the rollback
        restores is the same-sex pair reaching the export under
        ``families()``' tie-break with its "both recorded same sex" review
        note. Every other sub-pass still runs.

        ``residual_same_statement_merge`` is the M068/S03 relaxation of
        sub-pass 4's duplicate predicate (``config.CrawlConfig`` /
        ``--no-residual-same-statement-merge``): with it False two same-named
        children whose recorded parent STATEMENTS agree but whose parent NODE
        ids differ are refused as "different parents" exactly as pre-S03.
        With it True (the default) the pair is one person restated, so the
        node-id difference no longer blocks the merge. The concurrent-union
        and fused-spouse marker guards are unconditional -- no flag relaxes
        them.

        ``day_level_birth_tolerance`` is the M068/S03 relaxation of the
        duplicate predicate's birth DATE comparison
        (``config.CrawlConfig`` / ``--no-day-level-birth-tolerance``): with it
        True a same-year day/month difference is tolerated, because two sheets
        transcribing one birth commonly disagree by a few days while naming
        the same year. With it False the pre-S03 year+month+day comparison is
        restored exactly. The tolerance never widens YEARS (a different-year
        pair is still refused), the place comparison is untouched, and the
        redundancy/anchor checks still decide -- two data-bearing identities
        born the same year but holding their own families stay split for a
        human rather than being merged by the tolerance alone.
        """
        # The fallback is the PINNED logger, never ``getLogger(__name__)``:
        # this module's own name is a sibling of ``odessa_tool.graph``, which
        # the log consumers filter on (see ``graph_records.logger``).
        log = logger or _graph_logger
        changes: list[FamilyConsistencyChange] = []

        self._reconcile_children_with_mothers(changes, log)
        self._reassign_impossible_death_events(variant_table, changes, log)
        self._relocate_impossible_family_death(variant_table, changes, log)
        self._merge_duplicate_identities(
            variant_table, changes, log,
            residual_same_statement_merge=residual_same_statement_merge,
            day_level_birth_tolerance=day_level_birth_tolerance,
            same_content_duplicate_merge=same_content_duplicate_merge,
        )
        before_spouse_repair = len(changes)
        self._reassign_mismatched_spouse_edges(variant_table, changes, log)
        if rederive_missing_parent_edges:
            # Sub-pass 5b runs after the spouse repair so a re-attributed
            # spouse edge is the one the shared-spouse gate reads, and before
            # the merge re-run so the re-derived pair collapses in this call.
            self._rederive_missing_parent_edges(variant_table, changes, log)
        if len(changes) != before_spouse_repair:
            # The spouse repair can hollow a duplicate after sub-pass 4
            # decided it was redundant, and the re-derivation can make a
            # parent-set-differing pair mergeable; no other sub-pass changes
            # that decision, so the re-run is gated on either having acted.
            self._merge_duplicate_identities(
                variant_table, changes, log,
                residual_same_statement_merge=residual_same_statement_merge,
                day_level_birth_tolerance=day_level_birth_tolerance,
                same_content_duplicate_merge=same_content_duplicate_merge,
            )
        if reattribute_shifted_parent_cells:
            # Sub-pass 5c runs after 5b and the merge re-run so every parent
            # cell it compares is final: 5b may have completed the pair the
            # corroboration gate needs, and the merge may have collapsed the
            # two nodes of the shifted child into the one that now holds the
            # full pair.
            self._reattribute_shifted_parent_cells(changes, log)
        if merge_cross_document_rows:
            self._merge_cross_document_same_rows(
                variant_table, changes, log,
            )
        if split_concurrent_union_fathers:
            self._split_concurrent_union_fathers(variant_table, changes, log)
        if reattach_death_before_family:
            self._reattach_death_before_family_edges(variant_table, changes, log)
        self._link_child_birth_death_records(variant_table, changes, log)
        # Fix 2/A': fill any still-unsexed parent from its recorded cell
        # label, after the shift repair (5c) and before the same-sex guard so
        # the guard can judge the pair instead of leaving two unsexed
        # co-parents in an arbitrary HUSB/WIFE slot. Consumes the crawl's
        # parent-cell sex claims.
        self._apply_parent_cell_sexes(changes, log)
        if reattribute_shifted_parent_cells:
            # 5c's terminal step: a same-sex parent pair that survived the
            # shifted-cell repair is a real conflict, so its later edge is
            # withheld here. Deliberately after every pass that moves a
            # parent edge (8/9) and gated by 5c's own rollback, because the
            # pre-M076/S02 behaviour the rollback restores is exactly the
            # same-sex FAM export slotting with its review note.
            self._withhold_same_sex_parent_edges(changes, log)
        # M081/S03: a lone death that the person's own dated children prove
        # false is the wrong side of the contradiction. Withhold the death
        # fact and keep the child edges, BEFORE the chronological pass rejects
        # those edges on the very death that cannot be right. Runs after every
        # duplicate merge so the children (and their birth documents) are the
        # consolidated identities, and reads the final graph so the decision
        # does not depend on document or edge order.
        self._retract_same_date_death_as_marriage(changes, log)
        self._retract_death_contradicted_by_family(changes, log)
        # M097/S05: the same contradiction on the BIRTH side. A stated birth
        # that follows every dated child's birth makes every child edge
        # impossible, so withhold the fact BEFORE the chronological pass
        # rejects those (correct) edges on it, and before the deferred-claim
        # restore judges a claim the crawl refused on that same birth.
        self._retract_birth_contradicted_by_children(changes, log)
        # M081/S03 terminal half of the same repair: a parent-child claim the
        # crawl refused only on the (now retracted or contested) death is
        # restored before the chronological pass, whose birth/death
        # arithmetic then never rejects it.
        self._restore_deferred_parent_child_claims(changes, log)
        # M081/S01: document-order-independent grandmother gate. Deliberately
        # after every duplicate merge (so the father's recorded parents are
        # consolidated) and before the chronological withhold, which then
        # never sees the wrong edge at all. Always-run: this is a stated
        # structural contradiction, not a field-toggle repair.
        self._withhold_grandmother_mother_edges(variant_table, changes, log)
        self._withhold_impossible_parent_child_edges(changes, log)
        if same_content_duplicate_merge:
            # M077: the withhold passes above can leave an identity hollow
            # (its recorded family was moved or withheld after the last merge
            # run), which is exactly the shape the same-content evidence
            # collapses. Run the merge once more over the final topology; the
            # predicate is idempotent, so an unchanged graph costs one group
            # walk and merges nothing.
            self._merge_duplicate_identities(
                variant_table, changes, log,
                residual_same_statement_merge=residual_same_statement_merge,
                day_level_birth_tolerance=day_level_birth_tolerance,
                same_content_duplicate_merge=same_content_duplicate_merge,
            )
        # Last, so the notes describe the surviving identities rather than a
        # pair a later sub-pass went on to merge or move.
        self._note_withheld_duplicate_restatements(variant_table, log)
        # The terminal plausibility withholds, deliberately AFTER the final
        # merge: the duplicate merge (and its same-content re-run) can fuse
        # two same-named nodes and recreate any of these impossible shapes
        # -- a death-only fragment onto a birth-dated identity, a spouse
        # edge between two people of one recorded sex, a marriage predating
        # a spouse's birth, a parent-child pair sharing one content id.
        # Every one of them is idempotent, so the early withhold (where one
        # exists) and this re-check never double-record a change.
        self._withhold_self_as_parent_child_edges(changes, log)
        self._withhold_same_sex_spouse_edges(changes, log)
        self._withhold_impossible_marriages(changes, log)
        self._withhold_death_before_birth_deaths(changes, log)
        # M097/S05 terminal re-check of the birth-side contradiction: the
        # same duplicate merge can move a garbage birth onto an identity that
        # now holds dated children, and it must be withheld BEFORE the
        # chronological re-check below rejects those edges on it. Idempotent.
        self._retract_birth_contradicted_by_children(changes, log)
        # The chronological parent-child re-check also belongs in the
        # terminal cluster: the final duplicate merge can move a
        # birth-dated adult's edges onto a same-named infant identity (or
        # fuse the child side), recreating a birth-year gap the mid-sequence
        # run of the pass already judged. The pass is idempotent, so this
        # call only ever withholds edges the merge created after its first
        # run.
        self._withhold_impossible_parent_child_edges(changes, log)
        return changes

    @staticmethod
    def _record_consistency_change(
        changes: list[FamilyConsistencyChange],
        logger: logging.Logger,
        action: str,
        reason: str,
        person_id: str,
        related_ids: tuple[str, ...] = (),
        birth_year: str | None = None,
        death_year: str | None = None,
    ) -> FamilyConsistencyChange:
        """Append one change and write its name-free DEBUG ledger line."""
        change = FamilyConsistencyChange(
            action=action,
            reason=reason,
            person_id=person_id,
            related_ids=tuple(related_ids),
            birth_year=birth_year,
            death_year=death_year,
        )
        changes.append(change)
        logger.debug(
            "[family-consistency] action=%s reason=%s person=%s related=%s "
            "birth=%s death=%s",
            action,
            reason,
            person_id,
            ",".join(related_ids) if related_ids else "-",
            birth_year or "-",
            death_year or "-",
        )
        return change

    def _reconcile_children_with_mothers(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Re-point a child's wrong-generation father onto the father whose
        recorded spouse is the child's resolved mother.

        The corpus states a register child row's father as a bare same-name
        cell (``Peter``), so one name can denote both a father and his son.
        Two father edges on one child are therefore the clear failure: the
        row attached the child to both generations. When exactly one of
        those fathers is the sole recorded spouse of the child's recorded
        mother, that father is the positive statement -- his wife is the
        child's mother -- and the other father edges are removed (INV-03:
        the people stay, the wrong edge goes).

        A single father edge is left untouched unless the corpus also
        records the mother's marriage to a different father and the child's
        birth falls on or after that marriage: then the earlier edge is the
        same wrong-generation attachment and is moved. A child born before
        the mother's recorded remarriage keeps its recorded father (the
        ordinary previous-marriage case, not a generation mistake)."""
        for child_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if child_id not in self._people:
                continue
            parents = self.parents_of(child_id)
            mothers = [pid for pid in parents if self._people[pid].sex == "F"]
            if len(mothers) != 1:
                continue
            mother_id = mothers[0]
            spouses = self.spouses_of(mother_id)
            if len(spouses) != 1:
                continue
            father_id = spouses[0]
            if father_id == mother_id:
                continue
            fathers = [pid for pid in parents if pid != mother_id]
            if not fathers or fathers == [father_id]:
                continue

            if len(fathers) >= 2:
                # One child cannot have two fathers. Keep the mother's
                # recorded spouse when it is one of them; without that
                # positive tie the pair is left for a human (INV-02).
                if father_id not in fathers:
                    continue
            else:
                # M094 review (item 2): a single "mother" who is actually
                # the recorded father's OWN mother is the register's
                # grandmother-as-mother shape -- she is not this child's
                # mother, so the father edge is already correct and must not
                # be re-pointed onto her spouse (the grandfather). The
                # grandmother gate withholds that mother edge later; skipping
                # the re-point here stops this pass from manufacturing a
                # grandfather edge in the window before it runs.
                if mother_id in self.parents_of(fathers[0]):
                    continue
                # A single wrong-generation father: only a recorded marriage
                # that begins no later than the child's birth justifies the
                # move (a previous marriage must keep its own father).
                child_birth = parse_date(self._people[child_id].birth_year)
                marriage_year = self._marriages.get(frozenset({mother_id, father_id}), (None, None))[0]
                marriage = parse_date(marriage_year)
                if child_birth is None or marriage is None:
                    continue
                if child_birth.year < marriage.year:
                    continue

            if self.would_create_cycle(father_id, child_id):
                continue
            moved_from = []
            for old_id in fathers:
                if old_id == father_id:
                    continue
                if self._repoint_parent_edges(old_id, father_id, child_id):
                    moved_from.append(old_id)
            if moved_from:
                self._record_consistency_change(
                    changes, logger,
                    action="reassign-child",
                    reason=("duplicate-father" if len(fathers) >= 2 else "mother-spouse"),
                    person_id=child_id,
                    related_ids=(mother_id, father_id, *moved_from),
                    birth_year=self._people[child_id].birth_year,
                )

    def _repoint_parent_edges(self, old_id: str, new_id: str, child_id: str) -> bool:
        """Move every parent-child edge ``old_id -> child_id`` onto
        ``new_id -> child_id``, preserving each edge's evidence and
        dropping only exact duplicates. Returns True when at least one edge
        moved.

        The persisted row statement travels with each edge (M068/S02): it
        describes the record's parent CELL, so a re-point onto another
        duplicate parent node must leave it untouched."""
        moved = False
        statement: ParentStatement | None = None
        for key, data in list(self.g.get_edge_data(old_id, child_id, default={}).items()):
            rel = data["rel"]
            if rel.type != "parent-child":
                continue
            self.g.remove_edge(old_id, child_id, key=key)
            # add_relationship bumps the topology counter too, but it may
            # return early on a duplicate-evidence edge, and the removal
            # above already changed topology (D085) -- so the family /
            # lineage indexes must be invalidated here, or a re-point that
            # collapsed onto already-recorded evidence would leave
            # ``parents_of`` naming the old parent.
            self._topology_version += 1
            self.add_relationship(Relationship(
                type=rel.type, person_a=new_id, person_b=child_id,
                confidence=rel.confidence, evidence=rel.evidence,
                parent_statement=rel.parent_statement,
            ))
            if rel.parent_statement is not None:
                statement = rel.parent_statement
            moved = True
        still_a_parent = any(
            data["rel"].type == "parent-child"
            for data in self.g.get_edge_data(old_id, child_id, default={}).values()
        )
        if moved and not still_a_parent and self._parent_child_graph.has_edge(old_id, child_id):
            self._parent_child_graph.remove_edge(old_id, child_id)
        if moved:
            # add_relationship persists the statement unless it returned
            # early on a duplicate-evidence edge; re-state it explicitly so
            # the recorded side is never left bare (which the guard would
            # read as "incomplete").
            if statement is None and self._parent_child_graph.has_edge(new_id, child_id):
                statement = self._parent_child_graph.edges[
                    new_id, child_id
                ].get("parent_statement")
            if statement is None:
                if not self._parent_child_graph.has_edge(new_id, child_id):
                    self._parent_child_graph.add_edge(new_id, child_id)
            else:
                self._parent_child_graph.add_edge(
                    new_id, child_id, parent_statement=statement,
                )
        return moved

    def _same_name_parent_candidates(
        self,
        person_id: str,
        variant_table: VariantTable,
        logger: logging.Logger | None = None,
    ) -> set[str]:
        """Parent ids recorded for this person or for a same-named identity
        whose birth data positively agrees with theirs.

        A duplicate under the same name can hold the parent edges the
        survivor is about to inherit (the father sheet's child row minted a
        separate identity while the son's own record carried the family).
        Reading those parent ids lets the death move see the father before
        the duplicate merge runs, without ever consulting a same-named
        identity whose birth data says it is a different generation.

        The two identities must POSITIVELY AGREE on at least one stated birth
        datum -- the same extracted year, or ``normalize_place``-equal birth
        places. Missing data is not agreement: an absent birth year or place
        on either side says nothing about whether the two are one person, and
        treating that silence as a match let an adult's death event be matched
        against the father of an unrelated same-named child (the 1861
        Friedenstal death that landed on a b.1882 Johann). The person's own
        recorded parents are always included, unconditionally.

        ``logger`` is optional: when given, every withheld borrow writes one
        name-free DEBUG ledger line (the two person ids plus the reason code)
        so an operator can see that a same-named identity's family structure
        was refused -- never a name, place or document text."""
        person = self._people[person_id]
        key = person_identity_key(
            normalize_display_casing(person.primary_given),
            normalize_display_casing(person.primary_surname),
            variant_table,
        )
        parent_ids = set(self.parents_of(person_id))
        if not key.is_matchable:
            return parent_ids
        for other_id, other in self._people.items():
            if other_id == person_id:
                continue
            other_key = person_identity_key(
                normalize_display_casing(other.primary_given),
                normalize_display_casing(other.primary_surname),
                variant_table,
            )
            if (other_key.given, other_key.surname) != (key.given, key.surname):
                continue
            if not self._birth_data_positively_agrees(person_id, other_id):
                if logger is not None:
                    # One name-free ledger line in the pass's own format: ids
                    # plus the subject's stated birth year (the datum the
                    # agreement test failed to find echoed on the other
                    # side), so a refusal is diagnosable without a name,
                    # place or document text.
                    logger.debug(
                        "[family-consistency] action=withhold-parent-borrow "
                        "reason=no-shared-birth-datum person=%s related=%s "
                        "birth=%s death=-",
                        person_id,
                        other_id,
                        _extract_year(person.birth_year) or "-",
                    )
                continue
            parent_ids.update(self.parents_of(other_id))
        return parent_ids

    def _reassign_impossible_death_events(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Move a dated death event off a person whose recorded children
        were born after it, onto the parent whose origin the death remark
        matches.

        The Neu Arcis shape: the b.1844 son's identity received the b.1809
        father's 28 Dec 1864 death (a register row names only ``Peter``),
        while the son's own children continue to 1884. A death followed by
        a child born years later is impossible for one person; the parent's
        recorded origin (``Poland``) matching the death's ORIGIN is the
        positive statement that the death belongs to that generation. When
        exactly one parent fits and that parent has no conflicting death of
        its own, the death data and its provenance move; otherwise the death
        is left where it is, on its own (already distinct) death-event
        identity.

        M094/S01 T03: the comparison consults the death's stated origin
        (``Person.death_origin_place``, recorded by the crawl's death-row
        guard from the register's ``Birthplace``/``Born`` column) when one
        was stated, falling back to ``death_place`` when it was not. The
        columnar death register states the EVENT place (``Neu Arcis``) and
        the deceased's ORIGIN (``Poland``) separately, so comparing the
        event place against the parent's birth place -- the pre-T03 rule --
        could never fire on the real corpus. The fallback keeps the
        original synthetic contract (a register without that column, whose
        event place doubles as the only stated origin, still moves).
        """
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if person_id not in self._people:
                continue
            person = self._people[person_id]
            death = parse_date(person.death_year)
            if death is None:
                continue
            child_years = [
                parsed.year
                for child_id in self.children_of(person_id)
                if (parsed := parse_date(self._people[child_id].birth_year)) is not None
            ]
            # The one-year posthumous allowance sanity.py already applies.
            if not any(year > death.year + 1 for year in child_years):
                continue
            # T03: the death's own stated origin is the positive signal;
            # a register without the origin column states only the event
            # place, which then stands in for it (pre-T03 behaviour).
            death_origin = person.death_origin_place or person.death_place
            if not death_origin:
                continue
            candidates: list[str] = []
            for parent_id in self._same_name_parent_candidates(
                person_id, variant_table, logger,
            ):
                parent = self._people[parent_id]
                if parent.sex == "F":
                    continue
                if not parent.birth_place:
                    continue
                if normalize_place(parent.birth_place) != normalize_place(death_origin):
                    continue
                parent_death = parse_date(parent.death_year)
                if parent_death is not None and parent_death.year != death.year:
                    continue
                candidates.append(parent_id)
            if len(candidates) != 1:
                continue
            target_id = candidates[0]
            self._transfer_death_facts(person_id, target_id)
            self._record_consistency_change(
                changes, logger,
                action="reassign-death",
                reason="parent-origin-matches-death-remark",
                person_id=person_id,
                related_ids=(target_id,),
                birth_year=person.birth_year,
                death_year=str(death.year),
            )

    @staticmethod
    def _move_field_statements(
        source: "Person", target: "Person", field_name: str,
    ) -> None:
        """Move every recorded claim for one statement-backed field from
        ``source`` to ``target`` (M065/S01, D195).

        The claims keep their document and evidence -- the death's citing
        documents travel with the fact -- and the target adopts the
        source's winner only when the target states no value of its own.
        The source then FORGETS the field's statements, not merely its
        pointer: the caller established the death is not the source's, so a
        later derived read must not resurrect it.
        """
        source_winner = source.winner_statement(field_name)
        adopt_winner = target.winner.get(field_name) is None
        for statement in source.statements_for(field_name):
            target._append_statement(
                statement.field,
                statement.value,
                document_url=statement.document_url,
                evidence=statement.evidence,
            )
        source._forget_statements(field_name)
        if adopt_winner and source_winner is not None:
            adopted = target.statements.get(
                (
                    source_winner.field,
                    source_winner.value,
                    source_winner.document_url,
                )
            )
            if adopted is not None:
                target._set_winner(field_name, adopted.statement_id)

    def _transfer_death_facts(self, source_id: str, target_id: str) -> list[str]:
        """Move a stated death (year, place, context, kind) and its stated
        origin and everything that cites it from one identity to another,
        returning the field names moved.

        A value already stated on the target is never overwritten (the
        target's own statement wins); the source's field is cleared either
        way, because the caller has established the death is not the
        source's. Provenance, the death-year citation tally and the
        ``Sources disagree on death`` notes travel with the fact so a later
        plurality decision still compares against the sources that stated
        it. Both callers (the parent-origin death move and the
        death-after-family relocation) mean the same thing by "the death
        belongs to that person", so this is one implementation, not two."""
        source = self._people[source_id]
        target = self._people[target_id]
        moved_fields = [
            field
            for field in (
                "death_year", "death_place", "death_context", "death_kind",
                # M094/S01 T03: the death's stated origin is provenance for
                # these facts and must travel with them, so a later
                # order-independent pass compares the DEATH'S origin, not
                # the event place.
                "death_origin_place",
            )
            if getattr(source, field) is not None
        ]
        for field in moved_fields:
            if field in STATEMENT_FIELDS:
                # A statement-backed death field travels as its recorded
                # claims (M065/S01, D195): every document that stated the
                # death now cites the person the death belongs to, and the
                # target adopts the winner only when it states no value of
                # its own -- a stated target value is never overwritten.
                self._move_field_statements(source, target, field)
            else:
                # death_kind is a plain field beside the derived
                # death_context; it copies first-set like before.
                if getattr(target, field) is None:
                    setattr(target, field, getattr(source, field))
                setattr(source, field, None)
        for field in moved_fields:
            provenance = source.fact_provenance.pop(field, None)
            if provenance is not None and field not in target.fact_provenance:
                target.fact_provenance[field] = provenance
        # Carry the death-year citation tally with the fact, so a later
        # plurality decision compares against the sources that stated it.
        source_tallies = self._date_tallies.get(source_id, {}).pop("death_year", None)
        if source_tallies:
            target_tallies = (
                self._date_tallies.setdefault(target_id, {})
                .setdefault("death_year", {})
            )
            for value, urls in source_tallies.items():
                target_tallies.setdefault(value, set()).update(urls)
        # Move death-disagreement notes with the fact they describe.
        remaining = []
        for note in source.notes:
            if note.startswith("Sources disagree on death"):
                if note not in target.notes:
                    target.notes.append(note)
            else:
                remaining.append(note)
        source.notes = remaining
        return moved_fields

    def _withhold_death_facts(self, person_id: str) -> str | None:
        """Remove a death the person provably cannot have, keeping the person
        (INV-03's shape: the check rejects the fact, never the person).

        Returns the stated death year as the ledger/note value, or ``None``
        when there was nothing to remove. Provenance and the death-year tally
        go with the fact: a value no longer on the Person must not keep a
        citation that would make the review index show a fact the export does
        not carry. The removed year is reported back so the caller's note and
        ledger line can name it (years only, never a name)."""
        person = self._people[person_id]
        death = parse_date(person.death_year)
        if death is None:
            return None
        # Remove the withheld claims rather than demoting their winner
        # (M065/S01, D195): the graph proved this death is not the person's,
        # so a later derived read must not resurrect it from a lower-priority
        # statement.  death_kind is the plain field beside death_context.
        for field in ("death_year", "death_place", "death_context"):
            person._forget_statements(field)
            person.fact_provenance.pop(field, None)
        person.death_kind = None
        person.fact_provenance.pop("death_kind", None)
        # M094/S01 T03: the withheld death's origin was corroboration for a
        # fact that is no longer here, so it goes with it.
        person.death_origin_place = None
        self._date_tallies.pop(person_id, None)
        # A death-disagreement note describes a fact that is no longer here.
        person.notes = [
            note for note in person.notes
            if not note.startswith("Sources disagree on death")
        ]
        return str(death.year)

    def _withhold_birth_facts(self, person_id: str) -> str | None:
        """Remove a birth the person provably cannot have, keeping the person
        (INV-03's shape: the check rejects the fact, never the person).

        Returns the stated birth year as the ledger/note value, or ``None``
        when there was nothing to remove. Provenance and the birth-year tally
        go with the fact: a value no longer on the Person must not keep a
        citation that would make the review index show a fact the export does
        not carry. The place goes with it, exactly as the death withholder
        keeps a death's place beside its year -- both cells are one statement
        of one event. A birth-disagreement note describes a fact that is no
        longer here, so it goes too."""
        person = self._people[person_id]
        birth = parse_date(person.birth_year)
        if birth is None:
            return None
        for field in ("birth_year", "birth_place"):
            person._forget_statements(field)
            person.fact_provenance.pop(field, None)
        tallies = self._date_tallies.get(person_id)
        if tallies is not None:
            tallies.pop("birth_year", None)
            if not tallies:
                self._date_tallies.pop(person_id, None)
        person.notes = [
            note for note in person.notes
            if not note.startswith("Sources disagree on birth")
        ]
        return str(birth.year)

    def _withhold_death_before_birth(
        self, person_id: str,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> bool:
        """Withhold a stated death whose year precedes the person's stated
        birth year (INV-03 shape: the fact is rejected, the person is kept).

        The identity-resolution policy deliberately keeps the impossible
        pair note-only (M047/S03, M070/S02), so it reaches the finished
        graph; the death-relocation sub-pass calls this early so the later
        sub-passes never reason from the impossible death, and the terminal
        sweep calls it again after every merge (the duplicate merge can fuse
        a death-only fragment back onto a birth-dated identity). No owner is
        ever guessed (INV-02): a death before this person's birth belongs to
        someone born earlier, and no recorded statement positively
        identifies them. Returns True when a death was withheld.
        """
        person = self._people.get(person_id)
        if person is None:
            return False
        # M097/S05/T03 (R192): the death must not be rejected on a birth that
        # is ITSELF the impossible fact. When the person's own dated children
        # prove the stated birth false (two independent documents, the T02
        # doctrine), the birth is the side to withhold -- suppressing the
        # death here would also cost an otherwise-supported death fact. The
        # birth retraction pass runs later in the same reconcile and rejects
        # the birth; this guard keeps the death until then.
        if (
            self.impossible_fact_withholding
            and self._birth_after_children_contradiction(person_id)
        ):
            return False
        # Two resolutions of one impossibility (M097/S05): the year-level
        # signal the identity split uses (kept for the parse shapes only
        # it accepts, e.g. a year range), OR -- with the S05 field rollback
        # on -- the full-date comparison that catches the same-year shape
        # (birth 14 Dec 1907, death 2 Jan 1907) the year-only signal cannot
        # see. Either one proves the death is not this person's.
        if not (
            _death_precedes_birth(person.death_year, person.birth_year)
            or (
                self.impossible_fact_withholding
                and death_date_precedes_birth_date(
                    person.birth_year, person.death_year,
                )
            )
        ):
            return False
        withdrawn_year = self._withhold_death_facts(person_id)
        if withdrawn_year is None:  # defensive: the parse succeeded above
            return False
        note = (
            "Family consistency pass withheld this person's stated "
            f"death ({withdrawn_year}): the stated death precedes "
            "the person's stated birth, so the death cannot be "
            "this person's, and no same-named identity could be "
            "positively identified as its owner -- verify against the "
            "source documents."
        )
        if note not in person.notes:
            person.notes.append(note)
        self._record_consistency_change(
            changes, logger,
            action="withhold-death",
            reason="death-before-birth",
            person_id=person_id,
            death_year=str(withdrawn_year),
        )
        return True

    def _withhold_death_before_birth_deaths(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """The terminal re-check of the death-before-birth withhold, run
        after every merge in the reconcile pass (the duplicate merge and its
        final re-run can fuse a death-only same-named fragment onto a
        birth-dated identity, recreating the impossible pair the early
        sub-pass already withheld once). Idempotent: the survivor holds no
        death-before-birth pair, so a second call finds nothing."""
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if person_id not in self._people:
                continue
            self._withhold_death_before_birth(person_id, changes, logger)

    def _withheld_child_event_predates_death(
        self, person_id: str, death_year: int, birth_year: int | None,
    ) -> bool:
        """Does a WITHHELD parent-child edge state a family event that
        breaks the "the whole family follows this death" premise?

        A withheld edge is gone from the recorded family, so the death-
        before-family pass would otherwise read the remaining events as the
        complete family and withhold an otherwise-supported death (M097/S05/
        R192: a withheld edge must not suppress a death fact). The child's
        current stated birth year is the same positive statement a recorded
        edge carries -- it is read at decision time, so a birth arriving
        after the withhold still counts. An impossible child year (before the
        parent's own plausible childbearing floor) is not evidence, matching
        ``_plausible_family_event_years``; a missing year is silence. Only
        calls made while the S05 field rollback is on, because with it off
        the pre-M097 death withhold is the contract.
        """
        for parent_id, child_id in self._withheld_parent_child_pairs:
            if parent_id != person_id:
                continue
            child = self._people.get(child_id)
            if child is None:
                continue
            year = _extract_year(child.birth_year)
            if year is None:
                continue
            if (
                birth_year is not None
                and year < birth_year + MIN_PARENT_CHILD_GAP_YEARS
            ):
                continue
            if year <= death_year + CONFLICTING_YEAR_GAP_THRESHOLD:
                return True
        return False

    def _relocate_impossible_family_death(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Move (or withhold) a stated death that provably is not this
        person's, when the person is the one holding the family (M060/S06).

        ``_reattach_death_before_family_edges`` handles the opposite shape:
        a child-death-correct person holding an adult family, where the
        FAMILY is someone else's. This pass handles the two shapes where the
        DEATH is the borrowed fact:

        1. **death after family.** The person is recorded in a dated
           MARRIAGE more than ``CONFLICTING_YEAR_GAP_THRESHOLD`` years after
           the death, and every dated family event (each spouse's recorded
           marriage year, each child's stated birth year) falls after it too.
           One generation is the documented threshold for "these two years
           cannot belong to one person", so a marriage that starts that long
           after a death cannot be the dead person's -- the family is the
           surviving evidence of an adult's life and the death belongs to
           someone else. The dated marriage is required because it is the
           event that names this person as a participant (a bare child edge
           can be a name-only father cell borrowed from another register);
           without it the pass cannot tell which side of the contradiction is
           wrong and does nothing. A handful of years past a death is date
           noise (posthumous birth, a mistyped year) and is left to the
           chronological withhold pass, which is why the threshold is a
           generation and not the one-year posthumous allowance.
        2. **death beyond a plausible lifespan.** The stated death is more
           than ``MAX_LIFESPAN_YEARS`` after the person's own stated birth,
           so the pair cannot be one life.

        The shape T02 owns is excluded explicitly: a person who died before
        reaching ``MIN_MARRIAGE_AGE_YEARS`` held a family that is someone
        else's, and that pass moves the family -- moving the death here would
        leave the impossible family in place. A family whose own span exceeds
        a plausible lifespan is likewise left alone: more than one of its
        facts is broken, and this pass must not choose which.

        Where the death goes. For the death-after-family shape the owner is a
        positively stated same-named child: an identity that states a birth
        within ``MAX_CHILD_EVENT_LINK_YEARS`` of the death year (so the death
        year is a plausible age at death for that child), states no death of
        its own, and holds no family. Exactly one such identity is the owner
        and the death facts move there -- the measured Ludwig shape, where a
        same-named infant's 1837 death sat on the adult whose marriage and
        children start in the 1850s. Two or more candidates is a guess between
        real people and nothing moves. For the lifespan shape there is no
        positive statement about which same-named person owns the death, so
        none is ever guessed.

        When no owner can be identified the death is WITHHELD from the person
        with a reviewable note naming the stated year: leaving an impossible
        death on the person is the defect, and INV-02 forbids guessing an
        owner. Removing it also lets the duplicate merge (which runs next)
        collapse the adult with its hollow same-named fragment -- the
        ``_family_postdates_stated_death`` guard refuses that merge while the
        impossible death is still there.

        Idempotent: a moved death is no longer on the source, a withheld one
        is gone, and neither receiver becomes a candidate (the owner holds no
        family; the withheld person holds no death).

        A withheld edge whose child is dated inside the threshold declines
        the borrowed-death decision
        (``_withheld_child_event_predates_death``), part of the S05 field
        rollback (M097/S05/T03)."""
        group_of: dict[str, tuple[str, str]] = {}
        groups = self._identity_key_groups(variant_table)
        for key, ids in groups.items():
            for pid in ids:
                group_of[pid] = key

        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if person_id not in self._people:
                continue
            person = self._people[person_id]
            death = parse_date(person.death_year)
            if death is None:
                continue
            # A stated death year BEFORE the person's stated birth year is
            # impossible for one life -- the strongest form of the borrowed
            # death, and the one the identity resolution deliberately keeps
            # note-only (M047/S03, M070/S02: when the death row's birth data
            # agrees with the default, the impossibility stays a
            # disagreement note instead of a split). Withheld here (INV-03
            # shape: the fact is rejected, the person is kept) so the later
            # sub-passes never reason from the impossible death. The shared
            # helper also runs as the terminal sweep, because the duplicate
            # merge can fuse a death-only fragment back onto a birth-dated
            # identity after this pass has run.
            if self._withhold_death_before_birth(person_id, changes, logger):
                continue
            birth_year = _extract_year(person.birth_year)
            event_years = self._dated_family_event_years(person_id)
            lifespan_impossible = (
                birth_year is not None
                and death.year - birth_year > MAX_LIFESPAN_YEARS
            )
            earliest_event = min(event_years) if event_years else None
            married_after = self._dated_marriage_years(person_id)
            family_after_death = (
                earliest_event is not None
                and earliest_event > death.year + CONFLICTING_YEAR_GAP_THRESHOLD
                # A dated MARRIAGE is the positive statement that the person
                # themselves lived past the death as an adult: a marriage row
                # names the spouse, while a bare child edge can be a
                # name-only father cell misattributed from another person's
                # register. Without it the graph cannot tell which side of the
                # contradiction is borrowed (a real death event beside a
                # borrowed child, or a borrowed death beside a real family),
                # so nothing is moved or withheld.
                and any(
                    year > death.year + CONFLICTING_YEAR_GAP_THRESHOLD
                    for year in married_after
                )
                and not (
                    self.impossible_fact_withholding
                    and self._withheld_child_event_predates_death(
                        person_id, death.year, birth_year,
                    )
                )
            )
            if not lifespan_impossible and not family_after_death:
                continue
            if family_after_death:
                if (
                    birth_year is not None
                    and death.year - birth_year < MIN_MARRIAGE_AGE_YEARS
                ):
                    # T02's shape: a child's death with an adult family on it.
                    # The family moves; the death stays where it belongs.
                    continue
                if (
                    birth_year is not None
                    and max(event_years) - birth_year > MAX_LIFESPAN_YEARS
                ):
                    # The family's own span is impossible, so more than one
                    # fact is broken. Leave the whole shape for a human.
                    continue
            key = group_of.get(person_id)
            owner_id: str | None = None
            ambiguous_owners: list[str] = []
            if family_after_death and key is not None:
                owners = [
                    other_id
                    for other_id in groups.get(key, [])
                    if other_id != person_id
                    and other_id in self._people
                    and self._death_owner_is_a_child_at(other_id, death.year)
                    and not self.relation_types_between(person_id, other_id)
                ]
                if len(owners) == 1:
                    owner_id = owners[0]
                elif len(owners) > 1:
                    ambiguous_owners = sorted(owners, key=lambda pid: int(pid[1:]))
            reason = (
                "death-after-family" if family_after_death
                else "death-beyond-lifespan"
            )
            if owner_id is not None:
                self._transfer_death_facts(person_id, owner_id)
                owner = self._people[owner_id]
                # The owner branch is reachable only for the
                # death-after-family shape: that is the only shape with a
                # positively stated owner (see the docstring).
                source_note = (
                    "Family consistency pass moved this person's stated "
                    f"death ({death.year}) to {owner.display_name()}, the "
                    "same-named identity whose stated birth makes that year "
                    "a plausible age at death for it: every recorded family "
                    "event here follows the death by more than a generation "
                    "-- verify against the source documents."
                )
                owner_note = (
                    "Family consistency pass moved "
                    f"{person.display_name()}'s stated death ({death.year}) "
                    "onto this identity: it states a birth year that makes "
                    "that death plausible for this person and holds no "
                    "family of its own -- verify against the source "
                    "documents."
                )
                for recipient, note in ((person, source_note), (owner, owner_note)):
                    if note not in recipient.notes:
                        recipient.notes.append(note)
                self._record_consistency_change(
                    changes, logger,
                    action="relocate-death",
                    reason=reason,
                    person_id=person_id,
                    related_ids=(owner_id,),
                    birth_year=person.birth_year,
                    death_year=str(death.year),
                )
                continue

            withdrawn_year = self._withhold_death_facts(person_id)
            if withdrawn_year is None:  # defensive: the parse above succeeded
                continue
            if family_after_death:
                note = (
                    "Family consistency pass withheld this person's stated "
                    f"death ({withdrawn_year}): every recorded family event "
                    "follows it by more than a generation, so the death cannot "
                    "be this person's, and "
                    + (
                        f"{len(ambiguous_owners)} same-named identities could "
                        "own it -- it was not guessed"
                        if ambiguous_owners
                        else "no same-named identity could be identified as its "
                        "owner"
                    )
                    + " -- verify against the source documents."
                )
            else:
                note = (
                    "Family consistency pass withheld this person's stated "
                    f"death ({withdrawn_year}): the stated lifespan exceeds "
                    "the plausible maximum, so the death cannot be this "
                    "person's, and no same-named identity could be positively "
                    "identified as its owner -- verify against the source "
                    "documents."
                )
            if note not in person.notes:
                person.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="withhold-death",
                reason=reason,
                person_id=person_id,
                related_ids=tuple(ambiguous_owners),
                birth_year=person.birth_year,
                death_year=withdrawn_year,
            )

    def _death_owner_is_a_child_at(self, other_id: str, death_year: int) -> bool:
        """Is this same-named identity positively a child at ``death_year``?

        The positive statement the relocation pass needs: a stated birth
        within ``MAX_CHILD_EVENT_LINK_YEARS`` of the death year (the window
        the child birth/death link already uses for one child's record pair),
        no death of its own, and no family structure -- a child who had a
        family of its own is not the infant whose death row this is. A missing
        birth year is silence, never an identification, so a bare same-named
        node is not an owner."""
        other = self._people[other_id]
        if other.death_year:
            return False
        birth_year = _extract_year(other.birth_year)
        if birth_year is None:
            return False
        if not (
            death_year - MAX_CHILD_EVENT_LINK_YEARS <= birth_year <= death_year
        ):
            return False
        return not self._has_family_structure(other_id)
