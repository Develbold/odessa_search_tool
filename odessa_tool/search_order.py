"""Tiered search ordering for the BFS crawl queue.

Ordering decisions live here; the eligibility decision (whether to enqueue
at all) stays in crawl.py's enqueue gates so the two concerns cannot drift.
INV-04's soft budget policy is untouched by ordering: the budget check and
the over-budget allowance both remain in crawl.py/http_client.py.
"""

from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from .graph import PersonGraph

# Five tier labels, most-direct first.  These are the exact five values
# PersonGraph.lineage() returns (graph.py:22, Lineage alias).
TIER_ORDER = ("self", "ancestor", "descendant", "collateral", "unconnected")

STRATEGIES = ("direct-first", "bfs", "ancestors-first")

_TIER_INDEX: dict[str, int] = {t: i for i, t in enumerate(TIER_ORDER)}


class SearchQueue:
    """A deque-compatible queue that serves entries in direct-line-first tier
    order when strategy="direct-first", plain FIFO when strategy="bfs", or
    direct-line-first with the ancestor tier ordered oldest-first when
    strategy="ancestors-first" (M027/S01 phase-1 ancestor climb).
    ancestors-first is the default strategy (M027/S03).

    Entries are (given, surname, depth) 3-tuples -- same shape as the bare
    deque they replace.  The tier is never stored; it is recomputed at pop
    time so late-discovered ancestors automatically preempt queued collateral
    relatives.

    resolve: callable (given, surname) -> person_id | None, consulted at pop
    time to classify each pending entry.  If None or if the callable returns
    None, the entry classifies as "unconnected" (served last, never dropped).

    eligible: callable (given, surname, person_id | None) -> bool, the
    blood-scope admission predicate (M093).  It is consulted at the single
    pop site and is orthogonal to tier: an ineligible entry is refused (its
    name recorded in ``excluded_names``) but never deleted, so a
    late-discovered blood relative can re-scope it when the graph version
    changes.  ``None`` means gate off and leaves the pop sequence
    byte-identical to the pre-gate queue.  The predicate is injected by
    crawl.py exactly like ``resolve``; search_order.py never imports crawl.

    D085 resolve memo: resolve results are memoized per graph identity
    version.  person_identity_key is a pure function of the raw name, so a
    (given, surname) pair's resolution can only change when a new Person is
    created (the only write to the graph's identity index, whose entries are
    write-once) -- exactly what graph.identity_version counts.  The memo is
    cleared on an identity-version change and consulted by every classify;
    edge additions and re-anchoring bump only the topology version and
    deliberately leave the memo alone.  A graph without identity_version,
    or a resolver whose result can change for any other reason, is out of
    contract for the memo.  The memo is a plain instance dict whose lifetime
    is the queue's -- not an lru_cache -- so the conftest autouse
    clear_memos fixture (which clears module-level caches only) stays
    orthogonal by construction, the same argument as crawl.py's
    document_texts and http_client.py's _read_memo.
    """

    def __init__(
        self,
        graph: "PersonGraph",
        strategy: str = "ancestors-first",
        resolve: Callable[[str, str], str | None] | None = None,
        eligible: Callable[[str, str, str | None], bool] | None = None,
    ) -> None:
        if strategy not in STRATEGIES:
            raise ValueError(f"strategy must be one of {STRATEGIES!r}, got {strategy!r}")
        self._graph = graph
        self._strategy = strategy
        self._resolve = resolve
        self._eligible = eligible
        # Names refused by the gate at least once (SPEC section 2.2: the
        # set is sticky).  Retention is the point: the entry itself stays
        # queued (D-03), only its slot is refused, and admission never
        # un-records a past refusal -- the artefact's excluded_candidates
        # counts every name the gate refused during the run, whatever the
        # entries' final fate.
        self.excluded_names: set[tuple[str, str]] = set()
        # D085 per-version resolve memo: an instance dict whose lifetime is
        # the queue's (same pattern as crawl.py's document_texts and
        # http_client.py's _read_memo -- deliberately not an lru_cache, so
        # the module-level clear_memos autouse fixture stays orthogonal).
        # Keyed by the raw (given, surname) as passed to _classify; value is
        # person_id | None.  Cleared wholesale when graph.identity_version
        # changes -- the only mutation that can change a resolution, since
        # new-person creation is the only identity-index write (write-once;
        # edge additions and re-anchoring bump topology_version only).
        # A resolver whose result depends on anything other than the
        # graph's identity index is out of contract.
        self._resolve_memo: dict[tuple[str, str], str | None] = {}
        self._resolve_memo_version: int | None = None
        # bfs: one deque; direct-first: arrival deque (classification deferred)
        self._arrival: deque[tuple[str, str, int]] = deque()
        # Records the tier each entry had at append time for re-promotion
        # detection at pop time.  Keyed by 3-tuple; duplicate entries for
        # the same (given, surname, depth) overwrite -- that's fine because
        # visited_identities prevents them from both being served.
        self.append_tier: dict[tuple[str, str, int], str] = {}

    # ------------------------------------------------------------------
    # Deque-compatible surface
    # ------------------------------------------------------------------

    def append(self, entry: tuple[str, str, int]) -> None:
        self._arrival.append(entry)
        self.append_tier[entry] = self._classify(entry)

    def popleft(self) -> tuple[str, str, int]:
        if not self._arrival:
            raise IndexError("pop from an empty SearchQueue")
        if self._eligible is None:
            if self._strategy == "bfs":
                return self._arrival.popleft()
            # direct-first / ancestors-first: classify everything currently
            # queued and return the first entry from the most-direct
            # non-empty tier.
            chosen = self._service_order()[0]
            self._arrival.remove(chosen)
            return chosen
        # Gated: walk the WHOLE service order once, recording every refused
        # name so the artefact is deterministic in arrival order (a refused
        # entry after the last eligible one is recorded on the same terms
        # as one scanned earlier), then serve the first admitted entry.
        # Refused entries stay in _arrival untouched; their names are only
        # ever added, never discarded (sticky).
        service_order = (
            self._arrival
            if self._strategy == "bfs"
            else self._service_order()
        )
        chosen = None
        for entry in service_order:
            given, surname, _ = entry
            person_id = self._resolve_person_id(entry)
            if chosen is None and self._eligible(given, surname, person_id):
                chosen = entry
                continue
            self.excluded_names.add((given, surname))
        if chosen is None:
            raise IndexError("no eligible entry in SearchQueue")
        # Removing the admitted entry from the middle is required under bfs
        # so an ineligible head is skipped without being dropped.
        self._arrival.remove(chosen)
        return chosen

    def __len__(self) -> int:
        return len(self._arrival)

    def record_pending_refusals(self) -> None:
        """Record every pending entry's name the gate currently refuses.

        Read-only over ``_arrival``; names are only ever added (sticky).
        Called once at the crawl's loop exit, because a crawl that ends
        through ``__bool__`` (an all-refused tail) or a budget break never
        calls ``popleft`` again, and ``popleft``'s whole-order scan would
        otherwise leave pending refused names unrecorded -- the artefact's
        ``excluded_candidates`` would then depend on how deep the last
        serving walk reached (review required change 5's scan-order
        sensitivity).  Deterministic at loop exit: one whole-order pass.
        """
        if self._eligible is None:
            return
        for entry in self._arrival:
            given, surname, _ = entry
            if not self._eligible(given, surname, self._resolve_person_id(entry)):
                self.excluded_names.add((given, surname))

    def __bool__(self) -> bool:
        if self._eligible is None:
            return bool(self._arrival)
        # Consult the predicate without recording anything: __bool__ is a
        # pure readiness check, so it must not mutate excluded_names.
        for entry in self._arrival:
            given, surname, _ = entry
            if self._eligible(given, surname, self._resolve_person_id(entry)):
                return True
        return False

    def __iter__(self):
        """Yield all pending entries in service order (the order ``popleft``
        walks): under the gate the refused entries stay queued and a pop
        serves the first eligible one, so eligibility, not membership, decides
        what a pop returns."""
        if self._strategy == "bfs":
            yield from self._arrival
            return
        # direct-first / ancestors-first: yield in tier order (ancestors-first
        # additionally oldest-first within the ancestor tier), preserving
        # arrival order within each tier, without mutating _arrival.
        yield from self._service_order()

    # ------------------------------------------------------------------
    # Tier inspection helpers (used by T02/T03)
    # ------------------------------------------------------------------

    def tier_counts(self) -> dict[str, int]:
        """Pending counts keyed by tier name.  In bfs mode returns the
        single-tier total under 'bfs'."""
        if self._strategy == "bfs":
            return {"bfs": len(self._arrival)}
        counts: dict[str, int] = {t: 0 for t in TIER_ORDER}
        for entry in self._arrival:
            counts[self._classify(entry)] += 1
        return counts

    def peek_tier(self, entry: tuple[str, str, int]) -> str:
        """Return the tier a given entry currently classifies as."""
        return self._classify(entry)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def would_serve(self, entry: tuple[str, str, int]) -> str | None:
        """The person id a pop of *entry* would resolve to and serve, or
        ``None`` when the pop-time contract cannot serve it: the name does
        not resolve, or the gate would refuse the resolved person.

        Same resolution memo (and the same memo-discard rule) as
        ``popleft``; records nothing, pops nothing, mutates nothing --
        read-only.  Public surface for callers that must enqueue only
        entries the pop can actually serve (M093 ambiguity fallback: a
        candidate whose identity has no default-key slot, or an
        out-of-ring neighbour, would otherwise be enqueued and then
        refused at every pop, wedging the sweep that waits for it).
        Gate-off, every resolving entry is servable, so the answer is the
        plain resolution.
        """
        if self._eligible is None:
            return self._resolve_person_id(entry)
        given, surname, _ = entry
        person_id = self._resolve_person_id(entry)
        if person_id is None or not self._eligible(given, surname, person_id):
            return None
        return person_id

    def _resolve_person_id(self, entry: tuple[str, str, int]) -> str | None:
        """Resolve an entry's (given, surname) to a person_id through the
        D085 per-version memo.  Returns None when there is no resolver or
        the name does not resolve."""
        given, surname, _ = entry
        if self._resolve is None:
            return None
        version = self._graph.identity_version
        if self._resolve_memo_version != version:
            self._resolve_memo.clear()
            self._resolve_memo_version = version
        memo_key = (given, surname)
        if memo_key in self._resolve_memo:
            return self._resolve_memo[memo_key]
        person_id = self._resolve(given, surname)
        self._resolve_memo[memo_key] = person_id
        return person_id

    def _classify(self, entry: tuple[str, str, int]) -> str:
        person_id = self._resolve_person_id(entry)
        if person_id is not None:
            # M027/S02 phase-2: once the ancestor-anchored downward sweep
            # is active, a descendant of the collected direct-ancestor set
            # classifies as "descendant" regardless of its root-relative
            # lineage (a root sibling is collateral by lineage but a
            # phase-2 descendant).  Inactive otherwise, so direct-first/bfs
            # and phase 1 keep the root-relative classification unchanged.
            if self._graph.is_phase2_descendant(person_id):
                return "descendant"
            return self._graph.lineage(person_id)
        return "unconnected"

    def _ancestor_sort_key(self, entry: tuple[str, str, int]) -> tuple[int, int]:
        """Directs-first phase-1 ordering key for the ancestor tier:
        oldest (highest generation) first, with arrival order as tie-break
        (``sorted`` is stable, so equal keys keep arrival order).  Returns
        ``(0, -generation)`` for a resolved person with a known generation
        -- more-negative means older, so it sorts first -- and ``(1, 0)``
        for an unresolvable or generation-less entry, which sorts after
        every resolved ancestor."""
        person_id = self._resolve_person_id(entry)
        if person_id is None:
            return (1, 0)
        generation = self._graph.generation(person_id)
        if generation is None:
            return (1, 0)
        return (0, -generation)

    def _service_order(self) -> list[tuple[str, str, int]]:
        """Every pending entry in service order (the order popleft would
        return them), without mutating ``_arrival``.  Direct-first buckets
        by tier preserving arrival order; ancestors-first additionally sorts
        the ancestor tier oldest-first (phase-1 climb)."""
        tier_buckets: list[list[tuple[str, str, int]]] = [[] for _ in TIER_ORDER]
        for entry in self._arrival:
            tier_buckets[_TIER_INDEX[self._classify(entry)]].append(entry)
        if self._strategy == "ancestors-first":
            tier_buckets[_TIER_INDEX["ancestor"]].sort(key=self._ancestor_sort_key)
        ordered: list[tuple[str, str, int]] = []
        for bucket in tier_buckets:
            ordered.extend(bucket)
        return ordered
