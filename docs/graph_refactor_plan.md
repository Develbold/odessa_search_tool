# PersonGraph split — refactor plan

`odessa_tool/graph.py` is 8,976 lines and holds a single `PersonGraph` class
of 8,086 lines / 170 methods (plus ~36 module-level helper functions). This
is the project's central data structure, and it is touched in almost every
milestone. The plan below splits it into a small `odessa_tool/graph/`
package of cohesive mixins **without changing any behavior**, using the
existing 5,045-test suite (including the golden search-order and ground-truth
batteries) as the safety net.

## Why now

- Review and navigation cost: the one file is too large to hold in a head.
- The seams already exist. The 170 methods fall into nine responsibility
  clusters with little cross-talk at the method level; the version-counter
  discipline (`identity_version` / `topology_version`) is already documented
  and independent of file layout.

## Target structure

```
odessa_tool/graph/
    __init__.py          # re-export PersonGraph + public names
    _core.py             # __init__, _new_id, id minting, version counters, basic accessors
    identity.py          # identity resolution (stable_id, resolve_*_suffix, variants)
    statements.py        # statement/date recording and disagreement resolution
    relationships.py     # edges, marriage, generation, lineage, structural integrity
    families.py          # family/export views (families, spouses_of, parents_of, ...)
    spouse_split.py      # fused-spouse and concurrent-spouse cluster splitting
    reconcile.py         # reconcile_family_consistency + death/edge relocation repairs
    duplicate_merge.py   # identity evidence, duplicate merge, cross-document merge
    parent_repair.py     # parent-edge re-derivation and shifted-cell re-attribution
    post_crawl.py        # concurrent-union father split, child birth/death link, withholds
```

`PersonGraph` is the composed class:

```python
class PersonGraph(
    IdentityMixin, StatementMixin, RelationshipMixin, FamilyViewMixin,
    SpouseSplitMixin, ReconcileMixin, DuplicateMergeMixin,
    ParentRepairMixin, PostCrawlMixin,
):
    def __init__(self, ...):
        ...
```

Each mixin carries its methods plus the module-level helpers those methods
depend on (e.g. `_extract_year`, `_date_components_agree` move into the module
that uses them; genuinely shared helpers stay in a `_core.py` or a small
`_common.py`).

## Method → module map

| Module | Methods (from the current listing) |
|---|---|
| `_core.py` | `__init__`, `identity_version`, `topology_version`, `parent_child_view`, `person_stable_id`, `_new_id`, `get_or_create_person`, `identity_index_snapshot`, `identity_index_key_for_person` |
| `identity.py` | `resolve_extraction_suffix`, `resolve_identity_suffix`, `_withhold_agreeing_mint`, `_withhold_source_less_mint`, `_split_off_variants`, `identity_variants`, `_recorded_parents`, `_recorded_parent_statements`, `_is_split_identity`, `_log_identity_rejoined`, `resolve_exact_birth_year_variant`, `identity_year_differs`, `resolve_stated_family_identity_suffix`, `_recorded_family_keys`, `resolve_child_identity_suffix_for_parent_conflict`, `resolve_parent_identity_suffix_for_co_parent`, `resolve_sibling_identity_suffix_for_parent_collision`, `resolve_degenerate_same_name_child_suffix` |
| `statements.py` | `_add_date_tally`, `_date_tally_count`, `_format_date_disagreement_note`, `_record_statement`, `_apply_date_plurality`, `merge_person_attrs` |
| `relationships.py` | `record_marriage`, `recorded_marriages`, `recorded_marriage`, `would_create_cycle`, `set_generation_root`, `generation`, `_generation_neighbours`, `_assign_generation`, `count_relatives`, `within_generation_limit`, `descendants_of`, `activate_phase2`, `is_phase2_descendant`, `lineage`, `_rebuild_lineage_sets`, `relation_types_between`, `resolve_relation_type_conflict`, `would_exceed_max_parents`, `check_structural_integrity`, `relationship_from_evidence`, `add_relationship`, `withhold_relationship`, `subject_visit_conflict` |
| `families.py` | `people`, `get_person`, `relationships`, `connected_people`, `families`, `spouses_of`, `children_of`, `parents_of`, `existing_identities` |
| `spouse_split.py` | `_childbearing_window`, `concurrent_spouse_conflict`, `_ancestor_ids`, `_are_ancestor_descendant`, `spouse_generation_conflict`, `spouse_generation_conflict_spouse`, `_spouse_generation_conflict_pair`, `withhold_spouse_generation_collisions`, `spouse_set_has_birth_year_conflict`, `split_concurrent_spouse_cluster`, `split_fused_spouses`, `_foreign_spouse_cluster_target`, `_reattribute_spouse_cluster`, `_drop_spouse_edges`, `_drop_child_edge`, `_split_off_spouse_cluster`, `_move_spouse_edges`, `_move_child_edge`, `_move_marriage`, `withhold_surname_harvest` |
| `reconcile.py` | `reconcile_family_consistency`, `_record_consistency_change`, `_reconcile_children_with_mothers`, `_repoint_parent_edges`, `_same_name_parent_candidates`, `_reassign_impossible_death_events`, `_move_field_statements`, `_transfer_death_facts`, `_withhold_death_facts`, `_relocate_impossible_family_death`, `_death_owner_is_a_child_at` |
| `duplicate_merge.py` | `_identity_key_groups`, `_identity_groups`, `_identity_fact_score`, `_edge_count`, `_has_vital_facts`, `_has_no_vital_facts`, `_family_index`, `_indexed_spouses_of`, `_indexed_children_of`, `_has_family_structure`, `_dated_family_event_years`, `_plausible_family_event_years`, `_recorded_marriage_years_by_person`, `_family_postdates_stated_death`, `_shares_family_neighbor`, `_birth_data_compatible`, `_birth_data_positively_agrees`, `_states_only_agreed_vital_facts`, `_vital_values_agree`, `_restatement_blocked_by_new_data`, `_withheld_restatement_note`, `_note_withheld_duplicate_restatements`, `_one_agreeing_vital_account`, `_death_data_compatible`, `_recorded_parent_statements_agree`, `_holds_fused_spouse_evidence`, `_cross_year_day_month_spouse_pair`, `_identity_name_key`, `_parent_name_keys`, `_parent_name_sets_compatible`, `_full_date_equal`, `_union_halves`, `_third_account_conflicts`, `_spouse_birth_gap_implausible`, `_only_implausible_spouse_family`, `_identity_evidence`, `_duplicate_merge_allowed`, `_merge_duplicate_identities`, `_move_identity_statements`, `_merge_identity`, `_parent_child_document_urls`, `_cross_document_same_row_allowed`, `_merge_cross_document_same_rows` |
| `parent_repair.py` | `_reassign_mismatched_spouse_edges`, `_parent_cell_name_key`, `_parent_edges_by_cell`, `_parent_child_relationships`, `_shares_a_recorded_spouse`, `_rederive_missing_parent_edges`, `_rederive_pair_missing_parents`, `_stated_cell_sexes`, `_cell_sex_corroboration`, `_reattribute_shifted_parent_cells`, `_move_stranded_marriage`, `_reattach_death_before_family_edges`, `_dated_marriage_years`, `_death_before_family_target_admissible`, `_death_before_family_target`, `_shares_recorded_family_unit` |
| `post_crawl.py` | `_mint_adult_identity_for_family`, `_move_family_to_identity`, `_split_concurrent_union_fathers`, `_union_children_by_partner`, `_dated_union_window`, `_union_partners_share_name`, `_older_union_partner`, `_mint_concurrent_union_father_identity`, `_add_concurrent_union_split_notes`, `_holds_concurrent_union_evidence`, `_link_child_birth_death_records`, `_withhold_same_sex_parent_edges`, `_withhold_impossible_parent_child_edges`, `_child_predates_parent_family`, `flag_multiple_spouses` |

## Rollout (one mixin at a time, full suite green after each)

The refactor is mechanical — move code, change no logic — so each stage is
provable by `pytest` (and, for the identity-critical stages, the golden
batteries). Do **not** reorder, rename, or "clean up" methods during a move;
that is a separate change.

1. **Scaffold** `odessa_tool/graph/__init__.py` and `_core.py`; move `__init__`
   + the accessors/version counters. `PersonGraph` becomes the composed class
   with only `_core` for now. Verify: full suite green.
2. Move `families.py` and `relationships.py` (read-mostly, lowest risk) next.
3. Move `statements.py` and `identity.py`.
4. Move `spouse_split.py`, `parent_repair.py`, `post_crawl.py`.
5. Move `reconcile.py`, then `duplicate_merge.py` (the largest, most coupled
   cluster — do it last and alone).
6. Delete the now-empty `odessa_tool/graph.py`, or keep it as a thin
   re-export shim for any external importers (check `scripts/` first).

After each stage: `pytest` must stay green; if a stage breaks, it is a
signature/memo bug in the move, not a behavior change — fix the move, not the
test.

## Risks and guards

- **Version counters.** `identity_version` / `topology_version` are bumped on
  graph mutation and memoize `lineage()` / `SearchQueue` resolve. A move must
  not drop a bump or change mutation ordering. The existing
  `tests/test_graph_lineage.py` and search-order batteries pin this.
- **Cross-module coupling.** `duplicate_merge.py` calls `_family_index`,
  `_parent_name_keys`, `_birth_data_compatible`, etc. — keep the mixin base
  honest: a method that two clusters share must live in one place (prefer
  `_core.py` or the cluster that owns the concept), never be duplicated.
- **The five invariants (INV-01…INV-05).** The split must not move any
  invariant's canonical home; `tests/test_invariants.py` is the guard and must
  stay green at every stage.
- **Import cycles.** `graph.py` is deliberately imported by `crawl.py` and
  others; keep the package's public surface identical (`from odessa_tool.graph
  import PersonGraph`), and keep any `TYPE_CHECKING` / lazy-import discipline
  that already exists.

## Out of scope (do not fold in)

- Renaming methods, reordering parameters, or "tidying" logic.
- Splitting `crawl.py` / `review_explorer.py` (same problem, separate plans).
- Fixing any of the 155 ruff findings; that is the ruff-adoption cleanup, not
  this refactor.
