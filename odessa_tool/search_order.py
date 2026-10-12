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

STRATEGIES = ("direct-first", "bfs")

_TIER_INDEX: dict[str, int] = {t: i for i, t in enumerate(TIER_ORDER)}


class SearchQueue:
    """A deque-compatible queue that serves entries in direct-line-first tier
    order when strategy="direct-first", or plain FIFO when strategy="bfs".

    Entries are (given, surname, depth) 3-tuples -- same shape as the bare
    deque they replace.  The tier is never stored; it is recomputed at pop
    time so late-discovered ancestors automatically preempt queued collateral
    relatives.

    resolve: callable (given, surname) -> person_id | None, consulted at pop
    time to classify each pending entry.  If None or if the callable returns
    None, the entry classifies as "unconnected" (served last, never dropped).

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
        strategy: str = "direct-first",
        resolve: Callable[[str, str], str | None] | None = None,
    ) -> None:
        if strategy not in STRATEGIES:
            raise ValueError(f"strategy must be one of {STRATEGIES!r}, got {strategy!r}")
        self._graph = graph
        self._strategy = strategy
        self._resolve = resolve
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
        if self._strategy == "bfs":
            return self._arrival.popleft()
        # direct-first: classify everything currently queued and return the
        # first entry from the most-direct non-empty tier.
        tier_buckets: list[list[tuple[str, str, int]]] = [[] for _ in TIER_ORDER]
        for entry in self._arrival:
            tier_buckets[_TIER_INDEX[self._classify(entry)]].append(entry)
        # Find the most-direct non-empty tier
        for bucket in tier_buckets:
            if bucket:
                chosen = bucket[0]
                self._arrival.remove(chosen)
                return chosen
        # Should be unreachable because _arrival is non-empty above
        raise IndexError("pop from an empty SearchQueue")  # pragma: no cover

    def __len__(self) -> int:
        return len(self._arrival)

    def __bool__(self) -> bool:
        return bool(self._arrival)

    def __iter__(self):
        """Yield entries in service order (the order popleft would return them)."""
        if self._strategy == "bfs":
            yield from self._arrival
            return
        # direct-first: bucket and yield in tier order, preserving arrival
        # order within each tier, without mutating _arrival.
        tier_buckets: list[list[tuple[str, str, int]]] = [[] for _ in TIER_ORDER]
        for entry in self._arrival:
            tier_buckets[_TIER_INDEX[self._classify(entry)]].append(entry)
        for bucket in tier_buckets:
            yield from bucket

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

    def _classify(self, entry: tuple[str, str, int]) -> str:
        given, surname, _ = entry
        if self._resolve is not None:
            # D085: the memo invalidates on an identity-version change (new
            # person created -- the only resolution-changing mutation).  The
            # no-resolver case (self._resolve is None) skips this whole block
            # and classifies 'unconnected' below, consulting and populating
            # nothing.
            version = self._graph.identity_version
            if self._resolve_memo_version != version:
                self._resolve_memo.clear()
                self._resolve_memo_version = version
            memo_key = (given, surname)
            if memo_key in self._resolve_memo:
                person_id = self._resolve_memo[memo_key]
            else:
                person_id = self._resolve(given, surname)
                self._resolve_memo[memo_key] = person_id
            if person_id is not None:
                return self._graph.lineage(person_id)
        return "unconnected"
