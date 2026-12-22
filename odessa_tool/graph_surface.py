"""The ``PersonGraph`` surface its mixins share, declared once.

``PersonGraph`` is a single class assembled from eight mixins (see
``graph.py``), so a method in one mixin calls methods another mixin defines
and reads state that ``PersonGraph.__init__`` creates. A mixin's own module
declares neither; this Protocol declares that shared surface so a type
checker can resolve those accesses.

Every mixin inherits it -- but only for the checker::

    if TYPE_CHECKING:
        from .graph_surface import PersonGraphSurface as _Surface
    else:
        _Surface = object

At runtime each mixin's base stays ``object``, so the MRO and
``person_graph_source()`` are unaffected. Being a Protocol lets the method
bodies stay ``...`` without mypy's ``empty-body`` error.

Declaring the surface, rather than switching ``attr-defined`` off, keeps a
genuine typo an error: ``self.nope()`` fails because it is absent here. That
holds only in a mixin mypy actually checks. A mixin module still listed under
``ignore_errors`` in ``[tool.mypy]`` (pyproject.toml) gets no checking at all
until it leaves that list.

A mixin that ASSIGNS one of these attributes declares it again on its own
class. Otherwise mypy reports ``has-type`` at the assignment, because the
``graph_vital_agreement -> graph`` import cycle stops it resolving the
inherited type.

``tests/test_graph_surface.py`` pins every declaration below, and every
mixin re-declaration, against the real ``PersonGraph``.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING, Protocol

import networkx as nx

if TYPE_CHECKING:
    from .graph_records import DeferredParentChildClaim, FamilyConsistencyChange
    from .models import (
        FactSource,
        ParentStatement,
        Person,
        Relationship,
        RelationType,
    )
    from .normalization import VariantTable


class PersonGraphSurface(Protocol):
    """The state and methods every ``PersonGraph`` mixin may rely on."""

    # ── State created by ``PersonGraph.__init__`` ───────────────────────────
    _composite_suffixes: dict[tuple[str, str], list[str]]
    _date_tallies: dict[str, dict[str, dict[str, set[str]]]]
    _deferred_parent_child_claims: list[DeferredParentChildClaim]
    _family_children: dict[str, list[str]]
    _family_edge_counts: dict[str, int]
    _family_index_version: int | None
    _family_parents: dict[str, list[str]]
    _family_spouses: dict[str, list[str]]
    _generation: dict[str, int]
    _generation_root: str | None
    _identity_anchor_index: dict[str, str]
    _identity_index: dict[tuple[str, str, str | None], str]
    _identity_version: int
    _lineage_ancestors: set[str]
    _lineage_component: set[str]
    _lineage_descendants: set[str]
    _lineage_sets_version: int | None
    _marriage_provenance: dict[frozenset[str], dict[str, FactSource]]
    _marriage_version: int
    _marriage_years_by_person: dict[str, list[int | None]]
    _marriage_years_version: int | None
    _marriages: dict[frozenset[str], tuple[str | None, str | None]]
    _next_id: int
    _parent_cell_sex_claims: list[tuple[str, str, FactSource]]
    _parent_child_graph: nx.DiGraph
    _people: dict[str, Person]
    _phase2_active: bool
    _phase2_descendants: set[str]
    _register_variant_index: dict[str, str]
    _topology_version: int
    _withheld_parent_child_pairs: set[tuple[str, str]]
    agreeing_suffix_rejoin: bool
    ambiguous_parent_spouse_guard: bool
    atomic_row_attribution: bool
    cross_row_family_guard: bool
    direct_ancestors: set[str]
    exact_suffix_identity_route: bool
    g: nx.MultiDiGraph
    impossible_fact_withholding: bool
    parent_statement_identity_guard: bool
    register_variant_dedup: bool
    source_less_mint_guard: bool
    spouse_generation_conflict_guard: bool

    # ── Methods the mixins call across module boundaries ───────────────

    def _apply_parent_cell_sexes(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _birth_after_children_contradiction(self, parent_id: str) -> list[tuple[str, str]]:
        ...

    def _birth_data_positively_agrees(self, a_id: str, b_id: str) -> bool:
        ...

    def _child_predates_parent_family(self, parent_id: str, child_id: str, children_by: dict[str, list[str]] | None=None) -> str | None:
        ...

    def _dated_family_event_years(self, person_id: str) -> list[int]:
        ...

    def _dated_marriage_years(self, person_id: str) -> list[int]:
        ...

    def _family_index(self) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, list[str]]]:
        ...

    def _family_postdates_stated_death(self, person_id: str, other_id: str) -> bool:
        ...

    def _has_family_structure(self, person_id: str) -> bool:
        ...

    def _has_no_vital_facts(self, person_id: str) -> bool:
        ...

    def _holds_concurrent_union_evidence(self, first_id: str, second_id: str) -> bool:
        ...

    def _holds_fused_spouse_evidence(self, first_id: str, second_id: str) -> bool:
        ...

    def _identity_groups(self, variant_table: VariantTable) -> list[list[str]]:
        ...

    def _identity_key_groups(self, variant_table: VariantTable) -> dict[tuple[str, str], list[str]]:
        ...

    def _indexed_children_of(self, person_id: str) -> list[str]:
        ...

    def _indexed_spouses_of(self, person_id: str) -> list[str]:
        ...

    def _link_child_birth_death_records(self, variant_table: VariantTable, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _merge_cross_document_same_rows(self, variant_table: VariantTable, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _merge_duplicate_identities(self, variant_table: VariantTable, changes: list[FamilyConsistencyChange], logger: logging.Logger, *, residual_same_statement_merge: bool=True, day_level_birth_tolerance: bool=True, same_content_duplicate_merge: bool=True, only_person_ids: frozenset[str] | None=None) -> None:
        ...

    def _merge_identity(self, keeper_id: str, duplicate_id: str, reason: str, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _move_child_edge(self, old_id: str, new_id: str, child_id: str) -> None:
        ...

    def _move_marriage(self, old_id: str, new_id: str, spouse_id: str) -> None:
        ...

    def _move_spouse_edges(self, old_id: str, new_id: str, spouse_id: str) -> None:
        ...

    def _move_stranded_marriage(self, old_id: str, partner_id: str, new_id: str) -> None:
        ...

    def _new_id(self) -> str:
        ...

    def _note_withheld_duplicate_restatements(self, variant_table: VariantTable, logger: logging.Logger) -> None:
        ...

    def _plausible_family_event_years(self, person_id: str, birth_year: int) -> list[int]:
        ...

    def _reassign_mismatched_spouse_edges(self, variant_table: VariantTable, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _reattach_death_before_family_edges(self, variant_table: VariantTable, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _reattribute_shifted_parent_cells(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _rebuild_composite_suffix_index(self) -> None:
        ...

    @staticmethod
    def _record_consistency_change(changes: list[FamilyConsistencyChange], logger: logging.Logger, action: str, reason: str, person_id: str, related_ids: tuple[str, ...]=(), birth_year: str | None=None, death_year: str | None=None) -> FamilyConsistencyChange:
        ...

    def _recorded_marriage_years_by_person(self) -> dict[str, list[int | None]]:
        ...

    def _recorded_parent_statements(self, person_id: str) -> frozenset[ParentStatement] | None:
        ...

    def _recorded_parents(self, person_id: str) -> frozenset[str]:
        ...

    def _rederive_missing_parent_edges(self, variant_table: VariantTable, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _restore_deferred_parent_child_claims(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _retract_birth_contradicted_by_children(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _retract_death_contradicted_by_family(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _retract_same_date_death_as_marriage(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _split_concurrent_union_fathers(self, variant_table: VariantTable, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _withhold_birth_facts(self, person_id: str) -> str | None:
        ...

    def _withhold_death_facts(self, person_id: str) -> str | None:
        ...

    def _withhold_death_register_grandparent_cell(self, birth_id: str, death_id: str, parent_ids: tuple[str, ...], changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _withhold_grandmother_mother_edges(self, variant_table: VariantTable, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _withhold_impossible_marriages(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _withhold_impossible_parent_child_edges(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _withhold_same_sex_parent_edges(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _withhold_same_sex_spouse_edges(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def _withhold_self_as_parent_child_edges(self, changes: list[FamilyConsistencyChange], logger: logging.Logger) -> None:
        ...

    def add_relationship(self, rel: Relationship) -> None:
        ...

    def check_structural_integrity(self, person_a_id: str, person_b_id: str, rel_type: RelationType) -> str | None:
        ...

    def children_of(self, person_id: str) -> list[str]:
        ...

    def descendants_of(self, person_ids: Iterable[str]) -> set[str]:
        ...

    def merge_person_attrs(self, person_id: str, sources: list[str] | None=None, notes: list[str] | None=None, surnames: list[str] | None=None, fact_sources: dict[str, FactSource] | None=None, **scalar_attrs) -> None:
        ...

    def parents_of(self, person_id: str) -> list[str]:
        ...

    def people(self):
        ...

    def person_stable_id(self, person: Person) -> str:
        ...

    def recorded_marriage(self, person_a_id: str, person_b_id: str) -> tuple[str | None, str | None] | None:
        ...

    def recorded_marriages(self) -> list[tuple[str, str, str | None, str | None, dict[str, FactSource]]]:
        ...

    def relation_types_between(self, person_a_id: str, person_b_id: str) -> set[str]:
        ...

    def relationships(self):
        ...

    def resolve_degenerate_same_name_child_suffix(self, parent_id: str, given: str, surname: str, variant_table: VariantTable) -> str | None:
        ...

    def spouses_of(self, person_id: str) -> list[str]:
        ...

    def withhold_relationship(self, person_a_id: str, person_b_id: str, rel_type: str, note: str) -> int:
        ...

    def would_create_cycle(self, parent_id: str, child_id: str) -> bool:
        ...

    def would_exceed_max_parents(self, child_id: str, parent_id: str) -> bool:
        ...
