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
            person_id = self._resolve(given, surname)
            if person_id is not None:
                return self._graph.lineage(person_id)
        return "unconnected"
