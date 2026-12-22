"""Family-group and neighbour views over the person graph."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .graph_identity_keys import _same_identity_name, _shipped_variant_table
from .models import FamilyGroup

if TYPE_CHECKING:
    from .models import FactSource, Person


class FamilyViewMixin:
    # Annotation-only declarations of the state ``PersonGraph.__init__``
    # creates: this mixin reads them off ``self``, and nothing here binds a
    # value (no runtime effect). Keep the types in step with ``graph.py``.
    _marriage_provenance: dict[frozenset[str], dict[str, FactSource]]
    _marriages: dict[frozenset[str], tuple[str | None, str | None]]
    _people: dict[str, Person]
    cross_row_family_guard: bool

    def _family_parent_groups(
        self,
        parent_edges: list[tuple[str, str | None]],
        spouse_pairs: dict[frozenset[str], float],
    ) -> list[set[str]]:
        """The parent sets one child may appear under in ``families()``.

        M097/S02 (R189): an inferred family may only connect a father cell and
        a mother cell that co-occur in the same source scope -- one register
        row, or one family-sheet block -- or that the graph already records as
        spouses. ``parent_edges`` carries each recorded parent of this child
        with the scope its edge was quoted from; a child reached through two
        different rows therefore yields one group per row instead of one
        union, so no FAM pairs the row-A father with the row-B mother.

        Fail-open boundaries: a single parent, a child whose parents all share
        one scope (the ordinary same-row/same-sheet shape), and a child with
        any edge that carries no scope at all (no row identity -- absence of a
        second scope is not evidence of a different row) keep the pre-M097
        single group. With ``cross_row_family_guard`` False the pre-M097 union
        is restored exactly.
        """
        parent_ids = {parent_id for parent_id, _ in parent_edges}
        if (
            not self.cross_row_family_guard
            or len(parent_ids) < 2
            or any(scope is None for _, scope in parent_edges)
        ):
            return [set(parent_ids)]

        # Union parents quoted from the same scope, and parents the graph
        # already records as spouses. The marriage is independent evidence of
        # the pair, so the cross-row rule must not dissolve a recorded couple
        # whose two parent edges simply arrived from different documents.
        by_scope: dict[str, set[str]] = {}
        for parent_id, scope in parent_edges:
            # ``scope`` is non-None here (guarded above); ``or ""`` keeps the
            # loop total without a production assert.
            by_scope.setdefault(scope or "", set()).add(parent_id)

        order = sorted(parent_ids, key=lambda pid: int(pid[1:]))
        index = {pid: i for i, pid in enumerate(order)}
        uf = list(range(len(order)))

        def find(x: int) -> int:
            while uf[x] != x:
                uf[x] = uf[uf[x]]
                x = uf[x]
            return x

        def union(a: int, b: int) -> None:
            root_a, root_b = find(a), find(b)
            if root_a != root_b:
                uf[root_b] = root_a

        for scope_parents in by_scope.values():
            scope_order = sorted(scope_parents, key=lambda pid: int(pid[1:]))
            for other in scope_order[1:]:
                union(index[scope_order[0]], index[other])
        for i, first in enumerate(order):
            for second in order[i + 1:]:
                if frozenset({first, second}) in spouse_pairs:
                    union(index[first], index[second])

        groups: dict[int, set[str]] = {}
        for parent_id in order:
            groups.setdefault(find(index[parent_id]), set()).add(parent_id)
        return list(groups.values())

    def families(self, min_confidence: float = 0.0) -> list[FamilyGroup]:
        """Derive FAM-shaped groups from spouse and parent-child edges at
        or above ``min_confidence``. Single-parent and childless-couple
        groups are valid; sibling-only relationships (no shared parent)
        cannot become a structural FAM and are left to NOTE cross-refs."""
        spouse_pairs: dict[frozenset[str], float] = {}
        parent_child: list[tuple[str, str, float, str | None]] = []

        for rel in self.relationships():
            if rel.confidence < min_confidence:
                continue
            if rel.type == "spouse":
                key = frozenset({rel.person_a, rel.person_b})
                spouse_pairs[key] = max(spouse_pairs.get(key, 0.0), rel.confidence)
            elif rel.type == "parent-child":
                # The source scope (register row / family-sheet block) the
                # edge was quoted from. Two parent edges of one child share it
                # only when one row states both cells; the M097/S02 cross-row
                # guard below reads it to refuse pairing cells from different
                # rows. The row's own text IS its identity here -- the same
                # text restated by another document states the same row, and
                # an empty snippet is an honest gap, never a scope.
                snippet = rel.evidence.snippet_text
                scope = snippet if snippet else None
                parent_child.append(
                    (rel.person_a, rel.person_b, rel.confidence, scope)
                )

        groups: dict[frozenset[str], FamilyGroup] = {}
        next_fam_id = 1

        def group_for(key: frozenset[str], confidence: float, note: str | None = None) -> FamilyGroup:
            nonlocal next_fam_id
            if key not in groups:
                groups[key] = FamilyGroup(id=f"F{next_fam_id}", confidence=confidence)
                next_fam_id += 1
                if note:
                    groups[key].notes.append(note)
            else:
                groups[key].confidence = max(groups[key].confidence, confidence)
            return groups[key]

        for pair_key, confidence in spouse_pairs.items():
            group_for(pair_key, confidence)

        # index children by their set of known parents
        parent_edges: dict[str, list[tuple[str, str | None]]] = {}
        child_confidence: dict[tuple[str, str], float] = {}
        for parent_id, child_id, confidence, scope in parent_child:
            parent_edges.setdefault(child_id, []).append((parent_id, scope))
            previous = child_confidence.get((parent_id, child_id))
            if previous is None or confidence > previous:
                child_confidence[(parent_id, child_id)] = confidence

        for child_id, edges in parent_edges.items():
            for parents in self._family_parent_groups(edges, spouse_pairs):
                key = frozenset(parents)
                confs = [child_confidence[(p, child_id)] for p in parents]
                note = None
                if len(parents) == 2 and key not in spouse_pairs:
                    note = (
                        "inferred family grouping: no direct spousal evidence "
                        "between parents"
                    )
                group = group_for(key, min(confs), note=note)
                if child_id not in group.child_ids:
                    group.child_ids.append(child_id)

        # assign husb/wife/single-parent slots
        for key, group in groups.items():
            parent_ids = [pid for pid in key]
            if len(parent_ids) == 2:
                a, b = sorted(parent_ids)
                sex_a = self._people[a].sex
                sex_b = self._people[b].sex
                if _same_identity_name(self._people[a], self._people[b], _shipped_variant_table()):
                    # Two co-parents that resolve to ONE canonical name are
                    # almost certainly a single person the identity machinery
                    # split (INV-02, e.g. a birth-data disagreement), not a
                    # couple. Grouping them as HUSB+WIFE would export "X
                    # married to X" -- a union no source states. GEDCOM offers
                    # exactly one HUSB and one WIFE slot, so keep only the
                    # lower-id parent in a parent slot; the other Person and
                    # its parent-child edge stay in the graph (a FAM is a
                    # projection), and the name-free note points a reviewer at
                    # the split. This branch sits first so the same-sex / no-sex
                    # keep-and-flag shapes below are untouched.
                    group.husb_id, group.wife_id = a, None
                    group.notes.append(
                        "Both recorded parents resolve to the same canonical name -- almost "
                        "certainly one person split into two identities (INV-02), not a "
                        "couple. Only one parent is written to this FAM; verify the split "
                        "against the source documents."
                    )
                elif sex_a and sex_a == sex_b:
                    # Two parents carrying the *same* recorded sex can't be
                    # ordinary extraction noise: sex is only ever set from an
                    # explicit husband:/wife:/father:/mother: row label on a
                    # family sheet, never guessed from a name. So one of these
                    # two parents is already wrong before it got here -- a
                    # mis-parsed table row, or two same-named people merged
                    # into one by name-only identity matching. Neither parent
                    # is dropped (this project keeps the data and flags it for
                    # a human), and GEDCOM offers exactly one HUSB and one
                    # WIFE slot, so one of them necessarily lands in a slot
                    # contradicting their recorded sex. The tie goes to the
                    # lower person id purely so the same graph always exports
                    # the same way -- it carries no claim about either
                    # person -- and the note below says so, pointing the
                    # reviewer at the upstream mistake rather than hiding it
                    # behind a plausible-looking FAM record.
                    group.husb_id, group.wife_id = a, b
                    group.notes.append(
                        f"Both recorded parents have the same recorded sex ({sex_a}) -- one of them "
                        "is very likely a mis-parsed source row or a wrongly merged same-named "
                        "person. The HUSB/WIFE assignment here is arbitrary; verify both parents "
                        "against the source documents."
                    )
                elif not sex_a and not sex_b:
                    # Two parents with NO recorded sex at all is the ordinary
                    # missing-data case, unlike the same-sex branch above: sex
                    # is only ever set from an explicit husband:/wife:/
                    # father:/mother: row label, so absence means the source
                    # simply never stated it. That is not evidence of an
                    # upstream mis-parse -- but GEDCOM still offers exactly
                    # one HUSB and one WIFE slot, so one of them lands in a
                    # slot no evidence supports. Neither parent is dropped and
                    # no edge is removed; the note is what makes the arbitrary
                    # slotting honest instead of implying a confidence the
                    # extraction does not have. The tie goes to the lower
                    # person id purely so the same graph always exports the
                    # same way -- it carries no claim about either person --
                    # and the note below says so. The wording deliberately
                    # shares no leading phrase with the same-sex note so a
                    # reviewer can tell the two conditions apart by note text
                    # alone. Every such pair is noted: no count, no cap, no
                    # threshold.
                    group.husb_id, group.wife_id = a, b
                    group.notes.append(
                        "Neither recorded parent has a recorded sex -- the HUSB/WIFE assignment "
                        "here is arbitrary (lower person id first) and follows from no stated "
                        "father/mother evidence. Verify both parents against the source documents."
                    )
                # E3 (M077/S03, narrow): a known-sex parent must never land
                # in the wrong slot just because the other parent's sex is
                # unrecorded. If the lower-id parent is female, or the
                # higher-id parent is male, the known sex owns its slot and
                # the unknown (or opposite) sex takes the other. This fixes
                # the "male-as-wife" shape (e.g. a father M + a no-sex
                # co-parent) without changing the same-sex / no-sex
                # keep-and-flag branches above.
                elif sex_a == "F" or sex_b == "M":
                    group.wife_id, group.husb_id = a, b
                else:
                    group.husb_id, group.wife_id = a, b
            elif len(parent_ids) == 1:
                (only,) = parent_ids
                if self._people[only].sex == "F":
                    group.wife_id = only
                else:
                    group.husb_id = only
            if key in self._marriages:
                group.marriage_year, group.marriage_place = self._marriages[key]
                group.marriage_provenance = dict(self._marriage_provenance.get(key, {}))

        return list(groups.values())

    def spouses_of(self, person_id: str) -> list[str]:
        """The spouse person_ids linked to ``person_id`` by spouse edges,
        in deterministic numeric-id order.

        Spouse edges are symmetric and stored canonically (see
        build_relationship), so a spouse may sit on either end of an
        edge; both are checked. Purely read-only -- nothing here changes
        topology or identity, so no memo bump is needed.

        M073/S01: answered from the shared family index (one O(E) walk for
        the whole graph, keyed on ``_topology_version``) instead of scanning
        every relationship per call -- the O(n x e) shape the post-crawl
        passes paid. The index keeps one entry per relationship ROW, so the
        duplicate-evidence rows that the index's own consumers dedupe
        deliberately are collapsed here: this method has always returned
        distinct ids, and the set preserves that exactly."""
        return sorted(
            set(self._family_index()[0].get(person_id, ())),
            key=lambda pid: int(pid[1:]),
        )

    def children_of(self, person_id: str) -> list[str]:
        """The child person_ids of ``person_id`` via parent-child edges
        (which always point parent -> child, see build_relationship), in
        deterministic numeric-id order. Read-only -- no memo bump needed.

        M073/S01: answered from the shared family index, deduplicated to the
        distinct-id contract this method has always had (see
        ``spouses_of``)."""
        return sorted(
            set(self._family_index()[1].get(person_id, ())),
            key=lambda pid: int(pid[1:]),
        )

    def parents_of(self, person_id: str) -> list[str]:
        """The parent person_ids of ``person_id`` via parent-child edges,
        in deterministic numeric-id order. The inverse of ``children_of``;
        read-only, so no memo bump is needed.

        M073/S01: answered from the shared family index's parents half, so
        all three per-person family helpers read one O(E) build.
        ``_recorded_parents`` (the statement-bearing ``_parent_child_graph``
        read the identity guards use) remains the canonical source for those
        guards; this method and that one are pinned to agree by
        ``tests/test_graph_adjacency_index.py``."""
        return sorted(
            set(self._family_index()[2].get(person_id, ())),
            key=lambda pid: int(pid[1:]),
        )
