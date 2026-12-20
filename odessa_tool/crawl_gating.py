"""The crawl's hop, generation and identity gates, and the phase-2 descendant seed."""

from __future__ import annotations

from .config import CrawlConfig
from .graph import PersonGraph
from .normalization import PersonKey, VariantTable, person_identity_key
from .search_order import SearchQueue


def _hop_gate_allows(
    config: CrawlConfig,
    graph: PersonGraph,
    person_id: str,
    depth: int,
    *,
    parent_cell_discovered: bool = False,
) -> bool:
    """The tree-search-depth hop gate for enqueuing ``person_id``, discovered
    at ``depth``, for its own search.

    Under ancestors-first (M027/S01) the ancestor (up) climb is bounded by
    ``within_generation_limit`` (max_generations) rather than the tighter
    ``max_tree_search_depth`` hop gate, so phase 1 can reach the oldest
    ancestors; every other person -- descendants, collateral, and every
    person under direct-first/bfs -- keeps the hop gate unchanged.

    M027/S02 phase 2 adds one more relaxation: once the ancestor-anchored
    downward sweep is active, a descendant of the collected direct-ancestor
    set passes the hop gate regardless of depth (the sweep is budget-bounded,
    not depth-bounded).  Inactive under direct-first/bfs, so their gates are
    untouched.

    R089 (M042/S06) adds a second, explicit discovery-class relaxation:
    a person named ONLY by a parent cell (a family-sheet
    ``father:``/``mother:`` grandparent row or a register Father/Mother
    column) may be searched up to ``config.search_discovered_parents`` hop
    levels beyond the normal gate. It is not a general hop-budget increase
    -- only the caller that enqueues the parent side of a
    ``ParentChildFact`` with ``parent_cell_only`` set passes
    ``parent_cell_discovered=True`` -- and the ordinary
    ``_generation_gate_allows`` bound is still required by the caller. With
    ``search_discovered_parents`` <= 0 the pre-M042/S06 gate is restored
    exactly.

    ``config`` is never None here: this is only reached through the
    ``queue is not None`` arm of an enqueue gate, which already guards
    the offline replay path (where ``config=None`` and no BFS growth
    happens).
    """
    if (
        config.search_strategy == "ancestors-first"
        and graph.lineage(person_id) == "ancestor"
    ):
        return True
    if graph.is_phase2_descendant(person_id):
        return True
    if parent_cell_discovered:
        # A non-positive value is the pre-M042/S06 rollback: fall through to
        # the ordinary hop gate instead of letting a negative value tighten
        # it below baseline.
        if config.search_discovered_parents > 0:
            return depth + 1 <= (
                config.max_tree_search_depth + config.search_discovered_parents
            )
    return depth + 1 <= config.max_tree_search_depth


def _generation_gate_allows(
    graph: PersonGraph,
    person_id: str,
    max_generations: int,
) -> bool:
    """The generation cap for enqueuing ``person_id``.

    M027/S02 phase 2: the ancestor-anchored downward sweep carries no
    generation cap -- a descendant of the collected direct-ancestor set is
    searched however deep the leaves run, bounded only by the request
    budget (INV-04).  Every other person -- including all of phase 1 and
    every person under direct-first/bfs -- keeps the ordinary
    ``within_generation_limit`` bound unchanged (``is_phase2_descendant``
    is False when phase 2 is inactive).
    """
    if graph.is_phase2_descendant(person_id):
        return True
    return graph.within_generation_limit(person_id, max_generations)


def _identity_gate_allows(key: PersonKey) -> bool:
    """D-08/M071-S05: the enqueue gate for a NAME-KEYED queue entry.

    A queue entry is a ``(given, surname, depth)`` name tuple whose only
    jobs are to re-resolve that person at pop time (SearchQueue's resolver)
    and to run that person's own name search.  A key missing either name
    part can do neither:

    * it never enters the identity name index (D-08), so the pop resolves
      nothing and calls ``get_or_create_person`` with the bare name, which
      MINTS a fresh placeholder Person -- birth-data-less, edge-less and
      unanchored -- instead of reusing the anchored identity the source row
      already produced (T01's ``_identity_anchor_index``).  That bare node
      reaches ``graph.people()`` exports as a duplicate "Unknown Surname"
      row, and the seeded descendant search runs under the bare name.
    * ``site.search_all_categories`` folds the tuple into the phrase search
      as ``"<given> <surname>"`` / ``"<surname> <given>"``; with either part
      empty both collapse to the remaining part alone, a surname-only (or
      given-only) phrase that cannot identify the person.

    So such a person is recorded from its source row and keeps its node and
    (with T01's anchor) its parent edges -- INV-03 keeps the person -- but is
    never enqueued for its own search.  That matches what direct-first and
    bfs already decline at the hop gate, and it leaves every NAMED
    descendant's eligibility expansion untouched.  Apply this at every
    name-keyed enqueue site; the relatives and sibling-clique loops already
    require both name parts before they get here, so it is a no-op there.
    """
    return key.is_matchable


def _seed_phase2_descendants(
    graph: PersonGraph,
    queue: SearchQueue,
    variant_table: VariantTable,
    visited_identities: set[tuple[str, str]],
) -> tuple[int, int]:
    """M027/S02: after ``activate_phase2``, seed the queue with every
    descendant of the collected direct-ancestor set that has not been
    visited yet, in a deterministic top-down order (generation descending
    -- the root's generation first, then children, then grandchildren).

    This makes the downward sweep enumerate the whole descendant scope
    even when the phase-1 hop gate never enqueued the deeper descendants
    (e.g. ``max_tree_search_depth`` = 0).  A descendant already sitting in
    the queue from phase 1 is re-seeded as a duplicate entry; the pop-time
    visited gate discards it, so the duplicate is harmless.

    M071/S05/T03: a descendant whose canonical filed key is non-matchable
    (D-08 -- a partially-named, anchored placeholder row) is NOT seeded.
    Its name tuple neither resolves at pop nor forms a searchable phrase (see
    ``_identity_gate_allows``), and before this gate the sweep minted a
    fresh bare placeholder person per such filed name.  Returning the two
    counts lets the phase transition log the sweep's shape in one line.

    Returns ``(seeded, skipped_non_matchable)``.
    """
    seeds: list[tuple[tuple[int, int], int, str, tuple[str, str, int]]] = []
    skipped_non_matchable = 0
    for person in graph.people():
        if not graph.is_phase2_descendant(person.id):
            continue
        key = person_identity_key(
            person.primary_given, person.primary_surname, variant_table,
        )
        if not _identity_gate_allows(key):
            skipped_non_matchable += 1
            continue
        identity = (key.given, key.surname)
        if identity in visited_identities:
            continue
        generation = graph.generation(person.id)
        # Sort by generation DESCENDING (0 -> -1 -> -2, i.e. the root's
        # generation first, then children, then grandchildren) so the
        # downward sweep walks from the ancestors toward the leaves.  A
        # generation-less node sorts last (defensive; a descendant always
        # has a generation, since it is pcg-reachable from the root).
        seeds.append((
            (1, 0) if generation is None else (0, -generation),
            person.depth_discovered,
            person.id,
            (person.primary_given, person.primary_surname, person.depth_discovered),
        ))
    seeds.sort()
    for _, _, _, entry in seeds:
        queue.append(entry)
    return len(seeds), skipped_non_matchable
