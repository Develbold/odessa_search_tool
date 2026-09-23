"""A live status display for a running crawl.

Split in two on purpose: ``CrawlState`` is what the crawl publishes and
``render`` turns it into text, both free of any terminal or ``rich``
dependency so the interesting half is testable without either. Only
``tui_display`` touches the screen.

The display is driven by log records rather than a timer, which keeps
the whole thing single-threaded: a redraw happens on the same thread
that just finished mutating the graph, so it can never read a
half-updated one. At the default 2.5s delay every request logs, so that
is also frequent enough to look alive.
"""

from __future__ import annotations

import logging
import sys
import textwrap
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Iterator

from .normalization import VariantTable, normalize_name, person_identity_key

if TYPE_CHECKING:  # display-only; importing these at runtime would tie
    from .graph import PersonGraph  # the status block to the crawl's layers
    from .http_client import PoliteSession
    from .search_order import SearchQueue

LOG_LINES = 10
_LABEL_WIDTH = 12
_BAR_WIDTH = 14
_UP_NEXT = 5


class TuiUnavailable(RuntimeError):
    """--tui was asked for and this install cannot provide it."""


@dataclass
class Phase:
    """What the crawl is doing inside the person it is on, with a real
    denominator: the categories to search are known before the search
    loop starts, and the hits to read are known once it finishes."""

    name: str
    done: int
    total: int
    detail: str = ""


@dataclass
class CrawlState:
    """Live references to the crawl's own working set, so a redraw reads
    current values instead of the crawl having to push every count. Only
    the slow-changing things (who is being searched, which phase) are
    assigned; everything else is derived on demand."""

    root_name: str = ""
    max_tree_search_depth: int = 0
    max_generations: int = 0
    variant_table: VariantTable | None = None
    session: "PoliteSession | None" = None
    graph: "PersonGraph | None" = None
    root_id: str | None = None
    queue: deque[tuple[str, str, int]] | SearchQueue | None = None
    visited: set[tuple[str, str]] | None = None
    current: tuple[str, str, int] | None = None
    phase: Phase | None = None
    log_lines: deque[str] = field(default_factory=lambda: deque(maxlen=LOG_LINES))

    def _identity(self, given: str, surname: str) -> tuple[str, str]:
        """The same key crawl.py checks against visited_identities."""
        if self.variant_table is None:
            return (normalize_name(given), normalize_name(surname))
        key = person_identity_key(given, surname, self.variant_table)
        return (key.given, key.surname)

    def _pending(self) -> list[tuple[str, str, int]]:
        """Queue entries that Mueller actually be searched.

        The queue holds people who Mueller be thrown away the instant they
        come up -- crawl.py tests visited_identities *after* popleft, and
        nothing stops the same person being enqueued twice before either
        copy is popped. Counting those would overstate the work left and
        name people who are never searched."""
        if self.queue is None:
            return []
        visited = self.visited or set()
        seen: set[tuple[str, str]] = set()
        pending = []
        for given, surname, depth in self.queue:
            identity = self._identity(given, surname)
            if identity in visited or identity in seen:
                continue
            seen.add(identity)
            pending.append((given, surname, depth))
        return pending

    def upcoming(self, count: int = _UP_NEXT) -> list[tuple[str, str, int]]:
        return self._pending()[:count]

    def pending_count(self) -> int:
        return len(self._pending())

    def queue_by_depth(self) -> list[tuple[int, int]]:
        counts: dict[int, int] = {}
        for _, _, depth in self._pending():
            counts[depth] = counts.get(depth, 0) + 1
        return sorted(counts.items())

    def queue_by_tier(self) -> list[tuple[str, int]]:
        """Per-tier pending counts as (tier_name, count) pairs, most-direct first.

        Falls back to an empty list when the queue is a plain deque (used by
        tests that pre-date SearchQueue) or when the queue is None, so a plain
        deque state still renders without raising."""
        if self.queue is None or not hasattr(self.queue, "peek_tier"):
            return []
        from .search_order import TIER_ORDER
        counts: dict[str, int] = {}
        for entry in self._pending():
            tier = self.queue.peek_tier(entry)
            counts[tier] = counts.get(tier, 0) + 1
        return [(t, counts[t]) for t in TIER_ORDER if counts.get(t, 0) > 0]

    def counts(self) -> tuple[int, int]:
        """(people found, relatives of the starting person).

        A relative is someone the crawl can reach from the subject by
        some chain of relationships and who sits no more than
        ``max_generations`` above them -- the same bound the crawl walks
        under. The gap between the two numbers is the same-named
        strangers no document ever linked back.

        Not the size of the subject's connected component: any chain of
        any length counts as connected, so marriages weld the village's
        families into one blob (89% of a real 47,979-person run), and the
        number stops meaning anything."""
        if self.graph is None:
            return (0, 0)
        found = len(list(self.graph.people()))
        relatives = self.graph.count_relatives(self.max_generations) if self.root_id else 0
        return (found, relatives)


def _bar(done: int, total: int, width: int = _BAR_WIDTH) -> str:
    if total <= 0:
        return ""
    filled = round(width * max(0, min(done, total)) / total)
    return "[" + "#" * filled + "-" * (width - filled) + "]"


def _name(given: str, surname: str) -> str:
    return f"{given} {surname}".strip()


def _searching_line(state: CrawlState) -> str:
    if state.current is None:
        return "(starting up)"
    given, surname, depth = state.current
    return f"{_name(given, surname)}  ·  depth {depth} / {state.max_tree_search_depth}"


def _progress_line(state: CrawlState) -> str:
    phase = state.phase
    if phase is None:
        return "-"
    parts = [phase.name.ljust(9), _bar(phase.done, phase.total), f"{phase.done}/{phase.total}"]
    if phase.detail:
        parts.append(phase.detail)
    return "  ".join(p for p in parts if p)


def _requests_line(state: CrawlState) -> str:
    session = state.session
    if session is None:
        return "-"
    line = f"{session.request_count} / {session.config.max_requests}"
    if session.allow_over_budget:
        line += "  · over budget, finishing this person"
    if session.cache_hit_count:
        line += f"  (+{session.cache_hit_count} from cache)"
    return line


def _found_line(state: CrawlState) -> str:
    if state.graph is None:
        return "-"
    found, relatives = state.counts()
    line = f"{found} people"
    if state.root_name:
        line += f" · {relatives} relatives of {state.root_name}"
    return line


def _queue_line(state: CrawlState) -> str:
    if state.queue is None:
        return "-"
    pending = state.pending_count()
    if not pending:
        return "empty"
    parts = [f"{pending} waiting"]
    by_tier = state.queue_by_tier()
    if by_tier:
        parts.append(", ".join(f"{n} {t}" for t, n in by_tier))
    parts.append(", ".join(f"{n} at depth {d}" for d, n in state.queue_by_depth()))
    return " · ".join(parts)


def _up_next_line(state: CrawlState) -> str:
    upcoming = state.upcoming()
    if not upcoming:
        return "-" if state.queue is None else "nobody queued"
    return " · ".join(f"{_name(g, s)} ({d})" for g, s, d in upcoming)


_ROWS: tuple[tuple[str, Callable[[CrawlState], str]], ...] = (
    ("Searching", _searching_line),
    ("Progress", _progress_line),
    ("Requests", _requests_line),
    ("Found", _found_line),
    ("Queue", _queue_line),
    ("Up next", _up_next_line),
)


def render(state: CrawlState, width: int = 78) -> str:
    """The whole status block as plain text, hard-wrapped to ``width``.

    There is deliberately no overall percentage: the BFS discovers new
    people as it goes, so the denominator grows and any "N% complete"
    would be invented. The per-person bar, the queue-by-depth breakdown
    and the request budget are the three things that are actually
    countable."""
    body = max(width - _LABEL_WIDTH, 20)
    lines: list[str] = []
    for label, build in _ROWS:
        value = build(state)
        wrapped = textwrap.wrap(value, body) or [""]
        lines.append(label.ljust(_LABEL_WIDTH) + wrapped[0])
        lines.extend(" " * _LABEL_WIDTH + cont for cont in wrapped[1:])

    lines.append("-" * width)
    lines.extend(state.log_lines)
    return "\n".join(line[:width] for line in lines)


class TuiHandler(logging.Handler):
    """Feeds log records into the status block instead of the console.

    Also the display's clock: ``on_record`` fires the redraw, so the
    screen refreshes exactly when something happened rather than on a
    timer that would need its own thread."""

    def __init__(self, state: CrawlState, on_record: Callable[[], None] | None = None) -> None:
        super().__init__()
        self.state = state
        self._on_record = on_record

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.state.log_lines.append(self.format(record))
        except Exception:  # noqa: BLE001 -- logging's own contract
            self.handleError(record)
            return
        if self._on_record is not None:
            self._on_record()


def _console_handlers(logger: logging.Logger) -> list[logging.Handler]:
    return [
        h for h in logger.handlers
        if isinstance(h, logging.StreamHandler)
        and not isinstance(h, logging.FileHandler)
        and getattr(h, "stream", None) in (sys.stdout, sys.stderr)
    ]


@contextmanager
def tui_display(logger: logging.Logger, state: CrawlState) -> Iterator[bool]:
    """Run the block for the duration of the crawl, yielding whether it
    actually started.

    A missing ``rich`` raises TuiUnavailable rather than degrading: the
    flag was asked for explicitly, and a warning would scroll off under
    the crawl's own log within seconds, leaving a run of hours without
    the display it was started with. Not being on a terminal is
    different -- piping a run to a file is a deliberate act, and there
    the plain console output is the right answer.

    The file log handler is never touched, so the full DEBUG log lands
    on disk either way.
    """
    try:
        from rich.console import Console
        from rich.live import Live
        from rich.panel import Panel
        from rich.text import Text
    except ImportError as exc:
        raise TuiUnavailable(
            "--tui needs the 'rich' package, which is not installed. "
            "Install it with: pip install 'odessa-tool[tui]'"
        ) from exc

    if not sys.stdout.isatty():
        logger.info("--tui ignored: stdout is not a terminal; using plain console output.")
        yield False
        return

    replaced = _console_handlers(logger)
    console = Console()

    with Live(console=console, refresh_per_second=4, transient=False) as live:
        def paint() -> None:
            live.update(Panel(Text(render(state, width=max(console.width - 4, 40))),
                              title="odessa-tool", title_align="left"))

        handler = TuiHandler(state, on_record=paint)
        handler.setLevel(min((h.level for h in replaced), default=logging.INFO))
        handler.setFormatter(replaced[0].formatter if replaced else None)
        for h in replaced:
            logger.removeHandler(h)
        logger.addHandler(handler)
        paint()
        try:
            yield True
        finally:
            logger.removeHandler(handler)
            for h in replaced:
                logger.addHandler(h)
