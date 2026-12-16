"""Read-only MRCA-based kinship classification.

Kinship is *consanguinity* computed from recorded parent-child edges only.
Spouse and sibling edges never confer blood kinship: a sibling edge without a
recorded shared parent is connection, not descent, so the person is
``unrelated`` but still ``connected`` (see :class:`Kinship`).

The standard genealogical definitions are used:

* ``up_root`` / ``up_person`` are the generation counts from the origin and
  from the person up to one nearest common ancestor;
* ``degree = up_root + up_person`` and ``removal = |up_root - up_person|``;
* the person is classified by the minimum ``(degree, removal)`` when more
  than one nearest-common-ancestor path exists (endogamy / pedigree
  collapse), and every path is retained in ``paths``.

"Nearest common ancestor" means a *lowest* common ancestor: an ancestor of
both people that has no descendant which is also an ancestor of both. A
common ancestor's own ancestors are deliberately not separate paths --
otherwise every sibling with recorded grandparents would also be a first
cousin, a second cousin, and so on, and the ambiguity count would mean
nothing. This is the MRCA the milestone's arithmetic is defined on.

The module is pure computation over the in-memory graph: it mutates nothing
and imports nothing from ``crawl`` (the crawl imports it, never the reverse).
The whole map is memoized per graph on
``(root_id, graph.topology_version, graph.identity_version)`` -- the two
existing D085 counters, no new one. ``topology_version`` covers edge changes
and re-anchored roots; ``identity_version`` is also needed because the map
enumerates *every* Person, including a newly created, still-unconnected node
that bumps no topology.

:func:`connection_category` complements the kinship map: for the people who
have *no* kinship category (neither blood nor affinal) it names how they are
connected instead -- through siblings, the spouse's side of the family, an
in-law step, or a chain of marriages -- and returns ``disconnected`` for the
people no relationship edge ties to the origin at all. It shares the same
per-graph memo contract.
"""

from __future__ import annotations

import csv
import heapq
import math
import os
import tempfile
import weakref
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable, TextIO

if TYPE_CHECKING:
    from .graph import PersonGraph


@dataclass(frozen=True)
class Kinship:
    """One person's kinship to the origin.

    ``degree``/``removal`` are ``None`` when no nearest common ancestor
    exists. ``up_root``/``up_person`` are the depths of the chosen (minimum)
    path's common ancestor, or ``-1``/``-1`` when there is no blood path.
    ``paths`` is the frozenset of every ``(degree, removal)`` reachable via
    a nearest common ancestor (one element for an unambiguous relationship).
    ``affinal`` marks a person with no blood path who is a spouse of someone
    who has one; ``connected`` marks membership in the origin's undirected
    relationship component.
    """

    degree: int | None
    removal: int | None
    up_root: int
    up_person: int
    term: str
    paths: frozenset[tuple[int, int]]
    affinal: bool
    connected: bool


_ORDINAL_WORDS: dict[int, str] = {
    1: "first",
    2: "second",
    3: "third",
    4: "fourth",
    5: "fifth",
    6: "sixth",
    7: "seventh",
    8: "eighth",
    9: "ninth",
    10: "tenth",
}

_REMOVAL_WORDS: dict[int, str] = {
    1: "once",
    2: "twice",
    3: "three times",
    4: "four times",
    5: "five times",
    6: "six times",
    7: "seven times",
    8: "eight times",
    9: "nine times",
    10: "ten times",
}


def _ordinal(value: int) -> str:
    """``1 -> first``, ``2 -> second``, ..., ``21 -> 21st`` (genealogical
    cousins use words for the common small numbers and the numeric form
    beyond the table)."""
    word = _ORDINAL_WORDS.get(value)
    if word is not None:
        return word
    if 10 <= value % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(value % 10, "th")
    return f"{value}{suffix}"


def _removal_word(value: int) -> str:
    word = _REMOVAL_WORDS.get(value)
    if word is not None:
        return word
    return f"{value} times"


def _great_prefix(count: int) -> str:
    """``0 -> ''``, ``1 -> 'great-'``, ``2 -> 'great-great-'``.

    The repeated style (``great-great-grandparent``) is the one the term
    table spells out; an "Nth-great-grandparent" in prose is the same ladder
    read by its number of greats.
    """
    return "great-" * max(0, count)


def _ancestor_term(depth: int) -> str:
    if depth == 1:
        return "parent"
    if depth == 2:
        return "grandparent"
    return f"{_great_prefix(depth - 2)}grandparent"


def _descendant_term(depth: int) -> str:
    if depth == 1:
        return "child"
    if depth == 2:
        return "grandchild"
    return f"{_great_prefix(depth - 2)}grandchild"


def kinship_term(up_root: int, up_person: int) -> str:
    """Map generation counts to a named kinship term.

    ``up_root`` counts generations from the origin up to the common
    ancestor, ``up_person`` the generations from the person up to the same
    ancestor. Negative values mean "no common ancestor" and return
    ``unrelated``. Affinal ("spouse of a blood relative") is *not* derived
    here -- the caller keeps that distinction in :attr:`Kinship.affinal`.

    The table:

    * one side ``0`` -- the direct ancestor ladder (``parent``,
      ``grandparent``, ``great-grandparent``, ...) or the descendant ladder
      (``child``, ``grandchild``, ``great-grandchild``, ...);
    * ``min == 1`` -- ``sibling``; otherwise ``aunt/uncle`` (the person is
      the origin's ancestor's sibling-side relative) or ``niece/nephew``
      (the person is a sibling's descendant), with ``great-`` repeated
      ``max - min - 1`` times;
    * ``min >= 2`` -- the cousin ladder: ``first``/``second``/... cousin,
      plus ``once``/``twice``/... removed when the generations differ.
    """
    if up_root < 0 or up_person < 0:
        return "unrelated"
    if up_root == 0 and up_person == 0:
        return "self"
    if up_person == 0:
        return _ancestor_term(up_root)
    if up_root == 0:
        return _descendant_term(up_person)

    low = min(up_root, up_person)
    high = max(up_root, up_person)

    if low == 1:
        if high == 1:
            return "sibling"
        prefix = _great_prefix(high - low - 1)
        # More generations on the origin's side means the origin is the
        # descendant: the person is the parent-generation sibling, i.e. an
        # aunt/uncle. Otherwise the person is the sibling's descendant.
        if up_root > up_person:
            return f"{prefix}aunt/uncle"
        return f"{prefix}niece/nephew"

    cousin = _ordinal(low - 1)
    removal = high - low
    if removal == 0:
        return f"{cousin} cousin"
    return f"{cousin} cousin {_removal_word(removal)} removed"


def ancestor_depths(graph: "PersonGraph", person_id: str) -> dict[str, int]:
    """Every ancestor of ``person_id`` mapped to its minimum generation
    distance, walking parent-child edges upward (parent <- child).

    The person itself is included at depth ``0`` so a common-ancestor search
    can see the origin as the common ancestor of their own descendant. BFS
    makes the first-visit depth the minimum distance. A person with no
    recorded parent is simply ``{person_id: 0}`` (or an empty-ish map for an
    unknown id); this function never raises for a partial graph.
    """
    pcg = graph.parent_child_view()
    depths: dict[str, int] = {person_id: 0}
    queue: deque[str] = deque([person_id])
    while queue:
        current = queue.popleft()
        if not pcg.has_node(current):
            continue
        for parent in pcg.predecessors(current):
            if parent not in depths:
                depths[parent] = depths[current] + 1
                queue.append(parent)
    return depths


def _lowest_common_ancestors(
    pcg,
    root_depths: dict[str, int],
    person_depths: dict[str, int],
) -> list[tuple[int, int, str]]:
    """The nearest (lowest) common ancestors as ``(up_root, up_person, id)``.

    A common ancestor is lowest when none of its children in the
    parent-child view is also a common ancestor. That single check is
    sufficient because the set of common ancestors is upward-closed: if a
    proper descendant is shared, the child on the path to it is shared too.
    """
    common = set(root_depths) & set(person_depths)
    lowest: list[tuple[int, int, str]] = []
    for ca in common:
        if pcg.has_node(ca) and (set(pcg.successors(ca)) & common):
            continue
        lowest.append((root_depths[ca], person_depths[ca], ca))
    return lowest


def _paths_for(
    pcg,
    root_depths: dict[str, int],
    person_depths: dict[str, int],
) -> tuple[frozenset[tuple[int, int]], tuple[int, int] | None]:
    """``(paths, chosen)`` for one person, or ``(empty, None)`` when no
    nearest common ancestor exists.

    ``paths`` holds every reachable ``(degree, removal)``; ``chosen`` is the
    ``(up_root, up_person)`` pair of the deterministic minimum by
    ``(degree, removal)``, which is the pair :func:`kinship_term` receives.
    """
    candidates = _lowest_common_ancestors(pcg, root_depths, person_depths)
    if not candidates:
        return frozenset(), None
    paths = frozenset(
        (up_root + up_person, abs(up_root - up_person))
        for up_root, up_person, _ in candidates
    )
    up_root, up_person, _ = min(
        candidates,
        key=lambda item: (
            item[0] + item[1],
            abs(item[0] - item[1]),
            item[0],
            item[1],
            item[2],
        ),
    )
    return paths, (up_root, up_person)


# Per-graph memo: WeakKeyDictionary so a finished crawl's graph (and its map)
# can be collected. The entry is (key, map) where key is
# (root_id, topology_version, identity_version). This is a plain dict on
# purpose -- not an lru_cache -- so the conftest autouse clear_memos fixture
# (module-level caches only) stays orthogonal, exactly like search_order.py's
# resolve memo.
_MEMO: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def kinship_of(graph: "PersonGraph", root_id: str) -> dict[str, Kinship]:
    """Classify every Person in ``graph`` relative to ``root_id``.

    Returns a mapping from person id to :class:`Kinship`. Purely read-only:
    no node, edge, or version counter is touched. The returned dict is the
    memoized object -- callers must treat it as read-only and not mutate it.

    The memo is keyed on ``(root_id, topology_version, identity_version)``,
    the same bump-driven invalidation contract ``PersonGraph.lineage()``
    documents. A topology change (edge added/removed, root re-anchored) or a
    new Person both invalidate it; nothing else can change the answer.
    """
    key = (root_id, graph.topology_version, graph.identity_version)
    cached = _MEMO.get(graph)
    if cached is not None and cached[0] == key:
        return cached[1]
    result = _compute(graph, root_id)
    _MEMO[graph] = (key, result)
    return result


# Per-graph memo for the blood-affinal eligibility ring (M093/S02). The
# entry is the triple ``(key, frozenset, counts)`` and the key is
# ``(root_id, topology_version, identity_version)`` -- the same two D085
# counters ``_MEMO`` keys on, no third. One entry serves both public views
# (``blood_scope_ids`` and ``blood_scope_counts``) so the gate's decisions and
# the scope artefact's arithmetic cannot be read from different populations,
# exactly like ``_MEMO``/``_CONNECTION_MEMO`` above.
_SCOPE_MEMO: weakref.WeakKeyDictionary[
    "PersonGraph", tuple[tuple[str, str, str], tuple[int, int, int, int]],
] = weakref.WeakKeyDictionary()


def _compute_scope(
    graph: "PersonGraph", root_id: str,
) -> tuple[frozenset[str], tuple[int, int, int, int]]:
    """The ring and its component counts, computed from the live graph.

    The ring is blood (``degree is not None``, including the origin at degree
    0) plus affinal (``Kinship.affinal``) plus the parents of each affinal
    person who are neither blood nor affinal. The blood/affinal clauses
    delegate to :func:`kinship_of`; the in-law-parent clause reads recorded
    parent-child edges through ``graph.parents_of``, never
    ``graph.families(min_confidence=...)``, so the ring is edge-complete and
    independent of the export threshold (SPEC section 2).

    A ``root_id`` that is not in the graph degenerates to ``{root_id}``,
    mirroring :func:`gedcom_blood_relatives_ids`; the root counts as the
    single blood member so the components still sum to ``total``.
    """
    kinship_map = kinship_of(graph, root_id)
    if root_id not in kinship_map:
        # The classification is built over every Person, so an absent root is
        # exactly the root-less map case.
        ring = frozenset({root_id})
        return ring, (1, 0, 0, 1)
    blood = {
        person_id
        for person_id, kinship in kinship_map.items()
        if kinship.degree is not None
    }
    affinal = {
        person_id
        for person_id, kinship in kinship_map.items()
        if kinship.affinal
    }
    in_law_parents: set[str] = set()
    for person_id in affinal:
        for parent_id in graph.parents_of(person_id):
            if parent_id in blood or parent_id in affinal:
                continue
            in_law_parents.add(parent_id)
    ring = frozenset(blood | affinal | in_law_parents)
    return ring, (len(blood), len(affinal), len(in_law_parents), len(ring))


def _scope_entry(
    graph: "PersonGraph", root_id: str,
) -> tuple[frozenset[str], tuple[int, int, int, int]]:
    """One memo entry serves both public views (SPEC 5.1)."""
    key = (root_id, graph.topology_version, graph.identity_version)
    cached = _SCOPE_MEMO.get(graph)
    if cached is not None and cached[0] == key:
        return cached[1], cached[2]
    ring, counts = _compute_scope(graph, root_id)
    _SCOPE_MEMO[graph] = (key, ring, counts)
    return ring, counts


def blood_scope_ids(graph: "PersonGraph", root_id: str) -> frozenset[str]:
    """The traversal-eligibility ring: every person the gate may search.

    Blood relatives (including the origin), affinal spouses of blood
    relatives and the recorded parents of those spouses -- the three
    disjoint components of SPEC section 2. The result is the memoized
    ``frozenset``; callers must treat it as read-only.

    Purely read-only: no Person, edge or version counter is touched. The
    memo is keyed on ``(root_id, topology_version, identity_version)``, so a
    new Person or any recorded-edge change invalidates it and the next call
    recomputes. A ``root_id`` absent from the graph degenerates to
    ``{root_id}``. One call is a dictionary lookup plus a tuple compare, so a
    per-pop membership test stays constant time.
    """
    ring, _counts = _scope_entry(graph, root_id)
    return ring


def blood_scope_counts(
    graph: "PersonGraph", root_id: str,
) -> tuple[int, int, int, int]:
    """``(blood, affinal, in_law_parents, total)`` for the ring of
    :func:`blood_scope_ids`, served from the same memo entry.

    ``total`` is always ``len(blood_scope_ids(graph, root_id))`` and the
    three components always sum to it, so the scope artefact's arithmetic and
    the gate's decisions cannot disagree (SPEC 5.1). Read-only.
    """
    _ring, counts = _scope_entry(graph, root_id)
    return counts


# Connection categories. Every string below is part of the GEDCOM/export
# contract (M052/S02), so they are pinned exactly.
CONNECTION_SIBLING = "sibling-connected"
CONNECTION_SPOUSE_SIDE = "spouse-side-family"
CONNECTION_IN_LAW = "in-law-of-relative"
CONNECTION_MULTI_MARRIAGE = "multi-marriage-chain"
CONNECTION_DISCONNECTED = "disconnected"

# Per-graph memo for the whole category table, same contract as _MEMO: the
# entry is (key, map) and the key is
# (root_id, topology_version, identity_version).
_CONNECTION_MEMO: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def _relationship_adjacency(graph: "PersonGraph") -> dict[str, dict[str, bool]]:
    """Undirected relationship adjacency: ``neighbour -> is_spouse_step``.

    Every recorded relationship edge counts, at any confidence, exactly like
    ``PersonGraph.connected_people``. A pair with several recorded edge
    types (e.g. both a sibling and a spouse edge) is a spouse step: the
    spouse bit is the only type distinction the category rule needs, so the
    non-spouse types collapse into one bucket.
    """
    adjacency: dict[str, dict[str, bool]] = {}
    for rel in graph.relationships():
        is_spouse = rel.type == "spouse"
        for near, far in ((rel.person_a, rel.person_b), (rel.person_b, rel.person_a)):
            neighbours = adjacency.setdefault(near, {})
            neighbours[far] = neighbours.get(far, False) or is_spouse
    return adjacency


def _connection_paths(
    graph: "PersonGraph", root_id: str,
) -> dict[str, tuple[int, int, bool]]:
    """``person -> (hops, spouse_hops, first_edge_is_spouse)`` from the root.

    Dijkstra over the lexicographic cost ``(hops, spouse_hops)``: among
    shortest paths the one with the fewest spouse edges wins, so a person
    reachable both by blood/sibling edges and through marriage is described
    by the non-marriage route. Ties are broken by sorted neighbour order and
    then node id, which keeps the answer deterministic. Unreachable people
    are absent from the map (that is the ``disconnected`` signal).
    """
    adjacency = _relationship_adjacency(graph)
    best: dict[str, tuple[int, int]] = {root_id: (0, 0)}
    first_spouse: dict[str, bool] = {root_id: False}
    heap: list[tuple[int, int, str]] = [(0, 0, root_id)]
    while heap:
        hops, spouse_hops, node = heapq.heappop(heap)
        if best.get(node) != (hops, spouse_hops):
            continue  # stale heap entry superseded by a cheaper path
        for neighbour in sorted(adjacency.get(node, ())):
            candidate = (
                hops + 1,
                spouse_hops + (1 if adjacency[node][neighbour] else 0),
            )
            settled = best.get(neighbour)
            if settled is not None and settled <= candidate:
                continue
            best[neighbour] = candidate
            # ``node`` is settled (its own first-spouse flag is final), so
            # the flag propagates correctly; only the root's own direct
            # neighbours see the root edge as their first edge.
            first_spouse[neighbour] = (
                adjacency[node][neighbour]
                if node == root_id
                else first_spouse.get(node, False)
            )
            heapq.heappush(heap, (candidate[0], candidate[1], neighbour))
    return {
        person_id: (hops, spouse_hops, first_spouse[person_id])
        for person_id, (hops, spouse_hops) in best.items()
    }


def _compute_connection_categories(
    graph: "PersonGraph", root_id: str,
) -> dict[str, str | None]:
    """Classify every Person: ``None`` for kin, else the connection string.

    The rule order is the documented one and the first match wins:

    * the origin and every blood/affinal person -> ``None`` (they already
      carry a kinship category, see :func:`kinship_of`);
    * no relationship path from the root -> ``'disconnected'``;
    * a path with no spouse edge -> ``'sibling-connected'``;
    * a path whose first edge is a spouse edge -> ``'spouse-side-family'``;
    * exactly one spouse edge, not first -> ``'in-law-of-relative'``;
    * two or more spouse edges -> ``'multi-marriage-chain'``.

    Precedence note: a path that starts with a spouse edge is
    ``'spouse-side-family'`` even when further marriage steps follow, because
    the person is on the root's spouse's side either way -- that check comes
    before the spouse-count checks. The classification is derived from the
    shortest path with the fewest spouse edges (see
    :func:`_connection_paths`).
    """
    kinship_map = kinship_of(graph, root_id)
    paths = _connection_paths(graph, root_id)
    result: dict[str, str | None] = {}
    for person in graph.people():
        person_id = person.id
        if person_id == root_id:
            result[person_id] = None
            continue
        kinship = kinship_map.get(person_id)
        if kinship is not None and (kinship.degree is not None or kinship.affinal):
            result[person_id] = None
            continue
        path = paths.get(person_id)
        if path is None:
            result[person_id] = CONNECTION_DISCONNECTED
            continue
        _, spouse_hops, first_edge_is_spouse = path
        if spouse_hops == 0:
            result[person_id] = CONNECTION_SIBLING
        elif first_edge_is_spouse:
            result[person_id] = CONNECTION_SPOUSE_SIDE
        elif spouse_hops == 1:
            result[person_id] = CONNECTION_IN_LAW
        else:
            result[person_id] = CONNECTION_MULTI_MARRIAGE
    return result


def connection_category(
    graph: "PersonGraph", root_id: str, person_id: str,
) -> str | None:
    """The connection category of ``person_id`` relative to ``root_id``.

    Returns ``None`` for the origin and for every blood/affinal person (a
    kinship category exists for them), ``'disconnected'`` for a Person that
    no relationship edge ties to the root, and one of
    ``'sibling-connected'`` / ``'spouse-side-family'`` /
    ``'in-law-of-relative'`` / ``'multi-marriage-chain'`` for the remaining
    origin-component people. An id that is not a Person in ``graph`` is
    likewise ``None`` -- there is nothing to classify.

    Purely read-only: the table is memoized per graph on the same
    ``(root_id, topology_version, identity_version)`` key as
    :func:`kinship_of`, so a crawl's finished graph can be collected. Do not
    mutate the memoized map.
    """
    key = (root_id, graph.topology_version, graph.identity_version)
    cached = _CONNECTION_MEMO.get(graph)
    if cached is not None and cached[0] == key:
        categories = cached[1]
    else:
        categories = _compute_connection_categories(graph, root_id)
        _CONNECTION_MEMO[graph] = (key, categories)
    return categories.get(person_id)


_KINSHIP_CSV_HEADER = (
    "id",
    "display_name",
    "given_name",
    "surname",
    "degree",
    "removal",
    "kinship_type",
    "affinal",
    "in_origin_component",
    "path_count",
)


def _atomic_replace(path: Path, write: Callable[[TextIO], None]) -> None:
    """Write ``path`` through a same-directory temp file, then replace.

    ``write`` receives the open text handle. A crash leaves the previous
    file intact rather than a half-written one; the temp file is always
    removed on failure. The parent directory is created first so a fresh
    output directory works exactly like an existing one.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            write(handle)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _kinship_sort_key(person, kinship: Kinship) -> tuple:
    """Sort the CSV so the origin and the closest blood kin come first.

    Blood paths sort before the no-blood-path rows (``degree is None``
    last), then by ``(degree, removal)``, then by surname/given/id -- the
    documented deterministic order.
    """
    return (
        kinship.degree is None,
        kinship.degree if kinship.degree is not None else 0,
        kinship.removal if kinship.removal is not None else 0,
        person.primary_surname,
        person.primary_given,
        person.id,
    )


def write_kinship_csv(
    graph: "PersonGraph",
    kinship_map: dict[str, Kinship],
    path: Path | str,
    root_id: str,
) -> None:
    """Write the kinship classification as one spreadsheet row per person.

    The header is fixed: ``id, display_name, given_name, surname, degree,
    removal, kinship_type, affinal, in_origin_component, path_count``.
    ``degree``/``removal`` are empty for every person with no blood path
    (``kinship_type`` ``affinal`` or ``unrelated``). ``path_count`` is the
    number of distinct ``(degree, removal)`` paths recorded by the MRCA
    walk -- 1 for an unambiguous relationship, 0 when no path exists, and
    more when endogamy/pedigree collapse gives the person several degrees.
    ``in_origin_component`` is the undirected connected flag (marriage and
    sibling edges count here, unlike blood kinship).

    Rows are sorted by ``(degree is None, degree, removal, surname, given,
    id)``: the origin (degree 0) first, then the closest blood kin, then
    the no-blood-path people. The write is atomic (temp file + replace) and
    UTF-8 so a crash never leaves a half-written export. ``root_id`` is the
    origin the classification was computed from; its degree-0 row is the
    first data row.
    """
    path = Path(path)
    people = list(graph.people())
    people.sort(key=lambda person: _kinship_sort_key(person, kinship_map[person.id]))

    def write(handle) -> None:
        writer = csv.writer(handle)
        writer.writerow(_KINSHIP_CSV_HEADER)
        for person in people:
            kinship = kinship_map[person.id]
            writer.writerow([
                person.id,
                person.display_name(),
                person.primary_given,
                person.primary_surname,
                "" if kinship.degree is None else kinship.degree,
                "" if kinship.removal is None else kinship.removal,
                kinship.term,
                "true" if kinship.affinal else "false",
                "true" if kinship.connected else "false",
                len(kinship.paths),
            ])

    _atomic_replace(path, write)


def _dot_escape(value: str) -> str:
    """Quote-escape a DOT string the way ``graph_export._write_dot_manual``
    does: escape ``"`` only. The corpus' names carry no backslashes, and
    matching the existing exporter's convention keeps both DOT files
    readable by the same tools."""
    return value.replace('"', '\\"')


def kinship_dot_member_ids(
    kinship_map: dict[str, Kinship], root_id: str,
) -> set[str]:
    """The DOT node set: the origin plus every blood or affinal person.

    This is the one membership rule ``write_kinship_dot`` uses and the
    crawl log counts, so the file and its reported node count cannot
    drift apart.
    """
    members = {root_id}
    for person_id, kinship in kinship_map.items():
        if kinship.degree is not None or kinship.affinal:
            members.add(person_id)
    return members


# Radial DOT layout tuning. Distances are Graphviz inches. A ring is one
# whole kinship degree (or, for an affinal person, one step beyond the blood
# spouse that puts them in the graph), the origin sits at the centre, and
# consecutive rings are at least _DOT_RING_GAP apart. _DOT_SLOT_WIDTH is the
# circumference each node needs so labels do not collide on a crowded ring.
_DOT_RING_GAP = 2.0
_DOT_SLOT_WIDTH = 3.2
_DOT_START_ANGLE = math.pi / 2.0


def _dot_number(value: float) -> str:
    """Format one Graphviz coordinate without exponent or negative zero."""
    if abs(value) < 0.00005:
        value = 0.0
    return f"{value:.4f}".rstrip("0").rstrip(".")


def _dot_pos(x: float, y: float) -> str:
    """A pinned Graphviz position: ``pos="x,y!"`` (the ``!`` is what
    neato honours when ``pin=true`` keeps collision resolution from moving
    the node)."""
    return f"{_dot_number(x)},{_dot_number(y)}!"


def _dot_ring_index(
    person_id: str,
    kinship_map: dict[str, Kinship],
    blood_spouse_degrees: dict[str, tuple[int, ...]],
) -> int:
    """The concentric ring a member belongs to.

    A blood relative's ring is their consanguinity degree; on the recorded
    parent-child graph that is also their shortest-path distance from the
    origin. An affinal person has no degree of their own, so their ring is
    one step beyond their closest blood spouse -- again their shortest-path
    distance, with the spouse edge as the final step. Affinal people with no
    blood spouse cannot occur under the membership rule, but ring 1 keeps
    the function total if the map is used on a hand-built input.
    """
    degree = kinship_map[person_id].degree
    if degree is not None:
        return degree
    spouses = blood_spouse_degrees.get(person_id, ())
    return min(spouses) + 1 if spouses else 1


def kinship_dot_positions(
    graph: "PersonGraph",
    kinship_map: dict[str, Kinship],
    root_id: str,
) -> dict[str, tuple[float, float]]:
    """Deterministic radial positions for the kinship DOT node set.

    The origin is fixed at ``(0, 0)``. Every other member is placed on the
    concentric ring for their distance from the origin (their kinship
    degree, or one step beyond their closest blood spouse for an affinal
    person), and the members of each ring are sorted and spread evenly
    around it starting at 12 o'clock. Rings are processed closest-first so
    a crowded inner ring can widen without ever overtaking the next one.

    The order inside a ring is ``(kinship term, surname, given, person id)``
    -- the same deterministic, name-based tie-break the CSV uses -- so the
    same graph always produces the same positions. Positions are returned
    in Graphviz inches; :func:`write_kinship_dot` pins them with
    ``pos="x,y!"`` and ``pin=true``.
    """
    people = {person.id: person for person in graph.people()}
    members = kinship_dot_member_ids(kinship_map, root_id)
    spouse_adjacency = _spouse_adjacency(graph)

    blood_spouse_degrees: dict[str, tuple[int, ...]] = {}
    for person_id in members:
        if kinship_map[person_id].degree is not None:
            continue
        blood_spouse_degrees[person_id] = tuple(
            kinship_map[spouse_id].degree
            for spouse_id in spouse_adjacency.get(person_id, ())
            if spouse_id in kinship_map
            and kinship_map[spouse_id].degree is not None
        )

    rings: dict[int, list[str]] = {}
    for person_id in members:
        if person_id == root_id:
            continue
        ring = _dot_ring_index(person_id, kinship_map, blood_spouse_degrees)
        rings.setdefault(ring, []).append(person_id)

    def sort_key(person_id: str) -> tuple:
        person = people.get(person_id)
        kinship = kinship_map[person_id]
        return (
            kinship.term,
            person.primary_surname if person is not None else "",
            person.primary_given if person is not None else "",
            person_id,
        )

    positions: dict[str, tuple[float, float]] = {root_id: (0.0, 0.0)}
    radius = 0.0
    for ring in sorted(rings):
        ring_ids = sorted(rings[ring], key=sort_key)
        count = len(ring_ids)
        radius = max(
            radius + _DOT_RING_GAP,
            count * _DOT_SLOT_WIDTH / (2.0 * math.pi),
        )
        for index, person_id in enumerate(ring_ids):
            angle = _DOT_START_ANGLE - (2.0 * math.pi * index / count)
            positions[person_id] = (
                radius * math.cos(angle),
                radius * math.sin(angle),
            )
    return positions


def write_kinship_dot(
    graph: "PersonGraph",
    kinship_map: dict[str, Kinship],
    path: Path | str,
    root_id: str,
) -> None:
    """Write the kinship graph as a radial Graphviz ``digraph kin``.

    Membership rule: the origin plus every person whose class is blood
    (``degree is not None``) or affinal (spouse of a blood relative).
    People with no blood or affinal tie are omitted deliberately -- they
    are the majority of a real corpus (crawl reach, not kinship), so
    including them would make the file an unrenderable hairball and would
    re-import the same non-kinship information the CSV already carries.
    Every omitted person is still in ``*_kinship.csv``.

    Nodes are ``<person id> [label="<display name>\\n<kinship type>",
    kinship_type="<term>", pos="<x>,<y>!", pin=true]``; names are
    quote-escaped with the same convention
    ``graph_export._write_dot_manual`` uses. The chart is a spokes-only
    star: exactly one edge from the origin to each other member, in sorted
    member-id order, with no label (the node's ``kinship_type`` already
    carries the term). Recorded relationships between relatives are
    deliberately not drawn -- the ring a node sits on already encodes its
    kinship degree, and relationship edges turn the star into a
    family-tree web. Because the spoke set is derived from membership, not
    from evidence records, parallel document evidence can never produce
    parallel edges. Node order is by person id and the file is written
    atomically.

    Layout: the origin sits at the centre and every kinship ring is a
    concentric circle around it (see :func:`kinship_dot_positions`). The
    file carries ``layout=neato`` so ``dot -T...`` renders the pinned
    positions rather than falling back to the directed top-to-bottom rank
    layout; ``overlap=voronoi`` and ``splines=true`` keep the circles
    legible without moving a pinned node. Every spoke is visually
    undirected (``dir=none``) and rank-neutral (``constraint=false``);
    with pinned positions it could not drag a person to another ring
    anyway.
    """
    path = Path(path)
    people = {person.id: person for person in graph.people()}
    members = kinship_dot_member_ids(kinship_map, root_id)
    positions = kinship_dot_positions(graph, kinship_map, root_id)

    lines = [
        "digraph kin {",
        "  layout=neato;",
        "  overlap=voronoi;",
        "  splines=true;",
    ]
    for person_id in sorted(members):
        person = people.get(person_id)
        name = person.display_name() if person is not None else person_id
        kinship = kinship_map.get(person_id)
        term = kinship.term if kinship is not None else "unrelated"
        label = _dot_escape(f"{name}\\n{term}")
        x, y = positions.get(person_id, (0.0, 0.0))
        lines.append(
            f'  "{person_id}" [label="{label}", '
            f'kinship_type="{_dot_escape(term)}", '
            f'pos="{_dot_pos(x, y)}", pin=true];'
        )

    # Spokes-only: one radial edge from the origin to every other member,
    # in sorted member-id order. No relationship edges between relatives --
    # the ring a node sits on already encodes its kinship degree and the
    # node's kinship_type carries the term. Deriving the edges from the
    # member set (rather than from evidence records) also makes parallel
    # edges structurally impossible.
    for person_id in sorted(members - {root_id}):
        lines.append(
            f'  "{root_id}" -> "{person_id}" [dir=none, constraint=false];'
        )
    lines.append("}")

    def write(handle) -> None:
        handle.write("\n".join(lines) + "\n")

    _atomic_replace(path, write)


def _spouse_adjacency(graph: "PersonGraph") -> dict[str, set[str]]:
    """Undirected spouse adjacency in one pass over the relationship view."""
    adjacency: dict[str, set[str]] = {}
    for rel in graph.relationships():
        if rel.type != "spouse":
            continue
        adjacency.setdefault(rel.person_a, set()).add(rel.person_b)
        adjacency.setdefault(rel.person_b, set()).add(rel.person_a)
    return adjacency


def _compute(graph: "PersonGraph", root_id: str) -> dict[str, Kinship]:
    people = list(graph.people())
    person_ids = [person.id for person in people]
    pcg = graph.parent_child_view()
    root_depths = ancestor_depths(graph, root_id)
    connected = graph.connected_people(root_id)
    spouse_adjacency = _spouse_adjacency(graph)

    depths_by_person = {
        person_id: ancestor_depths(graph, person_id) for person_id in person_ids
    }

    # First pass: blood paths. A person is blood-related exactly when at
    # least one nearest common ancestor exists. The origin is self by
    # definition (its own common ancestor is itself at depth 0).
    blood: dict[str, tuple[frozenset[tuple[int, int]], tuple[int, int]] | None] = {
        root_id: (frozenset({(0, 0)}), (0, 0)),
    }
    for person_id in person_ids:
        if person_id == root_id:
            continue
        paths, chosen = _paths_for(pcg, root_depths, depths_by_person[person_id])
        blood[person_id] = (paths, chosen) if chosen is not None else None

    result: dict[str, Kinship] = {}
    for person_id in person_ids:
        paths_and_chosen = blood.get(person_id)
        is_connected = person_id in connected
        if person_id == root_id:
            result[person_id] = Kinship(
                degree=0,
                removal=0,
                up_root=0,
                up_person=0,
                term="self",
                paths=frozenset({(0, 0)}),
                affinal=False,
                connected=is_connected,
            )
            continue
        if paths_and_chosen is not None:
            paths, (up_root, up_person) = paths_and_chosen
            degree, removal = min(paths, key=lambda pair: (pair[0], pair[1]))
            result[person_id] = Kinship(
                degree=degree,
                removal=removal,
                up_root=up_root,
                up_person=up_person,
                term=kinship_term(up_root, up_person),
                paths=paths,
                affinal=False,
                connected=is_connected,
            )
            continue
        # No nearest common ancestor. Affinal means exactly one recorded
        # spouse step from someone who does have one; further marriage
        # steps stay plain "unrelated" (they are connected, not affinal).
        affinal = any(
            blood.get(spouse_id) is not None
            for spouse_id in spouse_adjacency.get(person_id, ())
        )
        result[person_id] = Kinship(
            degree=None,
            removal=None,
            up_root=-1,
            up_person=-1,
            term="affinal" if affinal else "unrelated",
            paths=frozenset(),
            affinal=affinal,
            connected=is_connected,
        )
    return result
