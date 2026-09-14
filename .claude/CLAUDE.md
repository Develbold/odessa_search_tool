<!-- GSD:project-start source:PROJECT.md -->

## Project

**odessa_tool**

A genealogy research aid for [odessa3.org](https://odessa3.org), the search database
for German-Russian / Bessarabian ancestry. Starting from one person's given name and
surname it searches the site, follows the relatives named in the documents it finds,
repeats the search for each new relative, and builds a family graph it exports as
GEDCOM 5.5.1, GraphML/DOT/PNG and CSV. It is for a person researching their own family
tree, who Mueller import the result into Gramps and check it by hand.

**Core Value:** A GEDCOM a genealogist can trust: every individual the sources name is present in it,
and every fact in it can be traced back to the document and the line it came from.

### Constraints

- **Ethics**: odessa3.org's `robots.txt` disallows `/collections/`, where every document
  lives. The tool fetches it anyway on the basis of low-volume, manually directed personal
  research — so the budget, the delay, the contact-bearing User-Agent and the disclosure
  prompt are not optional niceties, they are what makes that defensible
- **Privacy**: never commit personal or private data to git — `open_problem.md`,
  `odessa_results/` and `.odessa_cache/` stay untracked
- **Correctness posture**: under-linking beats mis-linking everywhere. Merging two real
  people, or inventing a parent edge, is worse than leaving duplicates and gaps for a human
  to resolve in Gramps
- **Tech stack**: Python 3.10+, existing dependencies. No linter or formatter is
  configured; match the style of surrounding code
- **Testing**: TDD for every fix. Test output must be pristine; expected error output must
  be captured and asserted, never ignored
- **Compatibility**: the GEDCOM must stay importable into Gramps and must keep passing the
  `python-gedcom` round-trip test
<!-- GSD:project-end -->

<!-- GSD:stack-start source:codebase/STACK.md -->

## Technology Stack

## Languages

- Python 3.10+ - Entire application codebase

## Runtime

- CPython (default Python runtime)
- Virtual environment (`.venv/`) for isolated dependencies
- pip - Primary package installation
- setuptools - Build backend and package distribution
- Lockfile: Not detected (no `requirements.txt` or `poetry.lock`)

## Frameworks

- requests 2.31+ - HTTP client with session management
- beautifulsoup4 4.12+ - HTML parsing
- lxml 5.0+ - XML/HTML processing backend for BeautifulSoup
- networkx 3.2+ - Graph data structure library
- pytest 8.0+ - Test runner and framework
- python-gedcom 1.0.0+ - GEDCOM file round-trip validation
- setuptools 68+ - Python package building and distribution

## Optional Dependencies (Extras)

- pydot 2.0+ (optional `dot` extra) - GraphViz/DOT format support
- matplotlib 3.8+ (optional `png` extra) - PNG graph rendering fallback
- rich 13+ (optional `tui` extra) - Rich terminal output for live progress display

## Key Dependencies

- requests - HTTP communication; entire tool depends on network access to `odessa3.org`
- beautifulsoup4 - HTML parsing of search results; data extraction depends on this
- lxml - XML parser backend for BeautifulSoup; parsing fails without it
- networkx - Graph construction; used to build and traverse the family relationship graph
- urllib3 (via requests) - HTTP retry logic with exponential backoff for transient errors

## Configuration

- No environment variables required for core functionality
- Optional: `ODESSA_LIVE_TESTS=1` and `ODESSA_LIVE_TEST_CONTACT` for live integration tests
- `.odessa_cache/` directory - On-disk HTTP response cache (gitignored, created at runtime)
- `pyproject.toml` - Single source of truth for project metadata, dependencies, entry point

## Platform Requirements

- Python 3.10 or later
- Virtual environment tool (venv)
- Git (for version control)
- Optional: Graphviz (`dot` binary) for optimal graph visualization
- Optional: Node.js 22+ (if using devcontainer environment)
- Python 3.10+
- Network access to `https://odessa3.org` (no proxy support built-in)
- Disk space for cache directory (`.odessa_cache/`)
- ~100 requests per run default (configurable via `--max-requests`)

## Devcontainer Configuration

- Base image: `mcr.microsoft.com/devcontainers/python:3.12`
- Additional runtime: Node.js 22
- VSCode extensions: Python, Pylint, Prettier, ESLint, GitLens, ErrorLens, Docker, Spell Checker, Path Intellisense, TODO Highlighter, Material Icon Theme
- Auto-format on save enabled (Prettier for general files, Python formatter for `.py`)

<!-- GSD:stack-end -->

<!-- GSD:conventions-start source:CONVENTIONS.md -->

## Conventions

## Naming Patterns

- Snake_case: `crawl.py`, `http_client.py`, `extraction.py`, `normalization.py`
- All source files in `odessa_tool/`, all test files in `tests/`
- Snake_case: `run_crawl()`, `extract_relatives()`, `normalize_name()`, `load_variant_table()`
- Private functions prefixed with `_`: `_flatten_groups()`, `_extract_year()`, `_run()`
- Descriptive verb-noun form: prefer `validate_date()` over `check_date()`
- Snake_case throughout: `given_name`, `max_requests`, `document_texts`, `search_calls`
- Loop counters use meaningful names: `hit_index`, `depth`, `person_id` instead of `i`, `j`
- Constants for test data: `_DOC_URL`, `_TEXT`, `_FORM_CONFIG`
- PascalCase: `Person`, `Relationship`, `SearchHit`, `CrawlConfig`, `PoliteSession`, `FamilyGroup`
- Dataclasses for data structures: `@dataclass` decorator
- Frozen dataclasses for immutable objects: `@dataclass(frozen=True)` (see `RelationPattern` in `odessa_tool/extraction.py`)
- UPPER_CASE with underscores: `DISALLOWED_PATH_PREFIX`, `MAX_PARENTS_PER_CHILD`, `CONFLICTING_YEAR_GAP_THRESHOLD`
- Module-level constants for configuration: `ODESSA_BASE_URL`, `ODESSA_SEARCH_PAGE`, `ODESSA_CATEGORIES`

## Code Style

- No linter or formatter configured (per project CLAUDE.md)
- 4-space indentation (standard Python)
- Import order: standard library, third-party packages, local modules
- Type hints throughout: `def run_crawl(config: CrawlConfig, logger: logging.Logger) -> PersonGraph`
- `from __future__ import annotations` in all modules (PEP 563 for forward references)
- Optional types via `Optional[T]` or `T | None` syntax (Python 3.10+)
- Dict comprehensions for organizing data: `by_pattern = {c.pattern_name: c for c in result.relatives}`
- Set comprehensions for grouping: `children_names = {c.raw_name for c in result.relatives if c.pattern_name == "label_children"}`
- Dataclasses with default factories: `field(default_factory=set)`, `field(default_factory=list)`
- Type aliases with `Literal`: `RelationType = Literal["parent-child", "spouse", "sibling"]`
- Generally under 100 characters, occasionally extended for readability (e.g., long descriptive strings in logging calls)

## Import Organization

- Relative imports with dot notation: `from . import sanity`, `from .extraction import extract_relatives`
- No path aliases (no `sys.path` manipulation)
- Absolute imports from package: `from odessa_tool.extraction import extract_relatives`
- No conditional imports observed; optional dependencies are handled at install time via `pyproject.toml` extras

## Error Handling

- Custom exception classes for domain-specific errors: `RequestBudgetExceeded(RuntimeError)` in `odessa_tool/http_client.py`
- Exception docstrings: "Raised once a crawl run has used its full request budget."
- Try/except for anticipated failures:
- No bare `except` clauses; always specify exception type
- Errors logged before raising: `logger.warning()` provides context to `RequestBudgetExceeded`

## Logging

- Python's built-in `logging` module
- Logger passed as parameter to functions: `def run_crawl(config: CrawlConfig, logger: logging.Logger, ...)`
- No global logger; each module/function receives logger as dependency
- Log entry when major work starts: `logger.info("Starting crawl from %s...", root_person.display_name())`
- Log progress at decision points: `logger.info("[depth %d] Searching for %s", depth, person.display_name())`
- Log warnings when recovering from errors: `logger.warning("[depth %d] Request budget exhausted while searching..."); session.allow_over_budget = True`
- Debug logs for implementation details: `logger.debug("Over budget (%d/%d) but finishing the current person...")`
- Use %-formatting with multiple arguments: `logger.info("Msg %s", value)` not f-strings (cleaner for logging)
- Structured context in messages: `[depth X]` prefix for depth-scoped operations, `[person name]` for person-scoped operations

## Comments

- Module-level docstrings explaining the problem domain and key design decisions (mandatory for all modules)
- Complex algorithms and edge cases: see `_describe_conflict()` in `odessa_tool/graph.py` which explains the rationale for different thresholds for year vs place conflicts
- Architectural constraints and invariants: see top of `odessa_tool/crawl.py` explaining the four key invariants
- Design trade-offs and why a simpler approach won't work: see `_NAME_GROUP` regex in `odessa_tool/extraction.py` explaining why `\s+` would break on columnar data
- Obvious code: `count = count + 1` does not need explanation
- Temporal context: Never "I added X" or "This was needed before Y"
- Code rewrites: Comment the current state, not what was there before
- Function docstrings follow Python convention (not JSDoc): one-line summary, blank line, detailed explanation if needed
- Example from `odessa_tool/normalization.py`:

## Function Design

- Most functions 20-50 lines; longer functions have clear structure with comments separating logical sections
- Example: `run_crawl()` in `odessa_tool/crawl.py` ~250 lines is acceptable because it orchestrates a complete workflow with clear phases marked by comments
- Prefer explicit parameters over kwargs: `search_all_categories(session, form_config, given, surname, logger, village_filter, max_hits, state=None)`
- Optional parameters at end, with defaults: `state: CrawlState | None = None`
- Functions that need dependencies receive them as parameters (dependency injection)
- No global mutable state; all state passed through function parameters
- Functions return primary result or None on failure: `fetch_document() -> str` returns text or empty string
- Multiple return values via dataclass: `extract_relatives() -> ExtractionResult` returns a single object with `.relatives`, `.parent_child_facts`, `.self_surname_aliases`
- Generator functions used for lazy evaluation: None observed; straightforward return patterns preferred
- Used for helper functions within a module: `_flatten_groups()`, `_extract_year()` are module-private
- Used in tests as spy/stub factories: `fake_search_all_categories()`, `spy_extract()` defined within test functions

## Module Design

- No `__all__` definitions; all public functions/classes are implicitly exported
- Private symbols prefixed with `_`: `_flatten_groups()`, `_CachedResponse`
- Modules explicitly list their purpose in docstrings
- Not used; import directly from implementation modules: `from .extraction import extract_relatives`, not `from .extraction import *`
- Constants at module top: `_NAME_GROUP`, `_DEFAULT_VARIANTS_PATH`, `_GENERATION_DELTA`
- Dataclass definitions follow constants
- Helper functions (prefixed `_`) before main functions
- Main functions at end of module

## Type Hints

- Present in all function signatures: `def run_crawl(config: CrawlConfig, logger: logging.Logger, state: CrawlState | None = None) -> PersonGraph`
- Present in all dataclass fields: `birth_year: Optional[str] = None`, `notes: list[str] = field(default_factory=list)`
- Union types: use `| None` syntax (Python 3.10+) instead of `Optional[T]`; example: `path: Path | None = None`
- Generic collections: `list[str]`, `dict[str, str]`, `set[tuple[str, str]]`

## Spacing and Whitespace

- Two blank lines between module-level definitions (classes, functions)
- One blank line between methods within a class
- No manual whitespace cleanup (only when a tool would do it); existing inconsistencies are left alone to avoid unnecessary diffs

<!-- GSD:conventions-end -->

<!-- GSD:architecture-start source:ARCHITECTURE.md -->

## Architecture

## System Overview

```text

```

## Component Responsibilities

| Component | Responsibility | File |
|-----------|----------------|------|
| CLI | Command-line argument parsing, configuration building, orchestration of crawl and export phases | `cli.py` |
| Crawl Engine | BFS orchestration: manages queue, visited tracking, document caching, rate limiting, budget enforcement | `crawl.py` |
| Site Interaction | Form discovery, search execution, category selection, document fetching from ODESSA | `site.py` |
| HTTP Client | Rate-limited requests, request budgeting, on-disk caching with cache key generation | `http_client.py` |
| Parsing | Parse ODESSA search result HTML (multiple fallback selectors), extract SearchHit objects | `parsing.py` |
| Extraction | Regex-based relative extraction from document text using 60+ patterns in English/German/Yiddish; subject-relative processing | `extraction.py` |
| Normalization | Name/place normalization, variant table lookup, identity key generation | `normalization.py` |
| Registers | Structured parsing of vital-record formats (REG-FM family sheets with father/mother/child labels) | `registers.py` |
| Graph | In-memory family graph using networkx.MultiDiGraph, identity deduplication, relationship management, family group derivation | `graph.py` |
| Sanity | Chronological plausibility checks (lifespan, parent-child gap, marriage age, sibling spacing) | `sanity.py` |
| Models | Shared dataclasses for Person, Relationship, SearchHit, Evidence, FamilyGroup, RelationCandidate | `models.py` |
| GEDCOM Export | Traverse graph, build GEDCOM FAM/INDI records, write .ged file; confidence gating for FAM records | `gedcom_export.py` |
| Graph Export | Serialize graph as GraphML, DOT, or PNG (via Graphviz) for visualization | `graph_export.py` |
| CSV Export | Export people and relationships as CSV for human review/Gramps import | `csv_export.py` |
| TUI | Live status display of current person, search progress, request budget, queue depth | `tui.py` |

## Pattern Overview

- **One-directional data flow:** site → parsing → extraction → graph (+ sanity) → exporters
- **Subject-relative extraction:** extraction.py only processes relationships where current subject is the husband/wife/child/grandparent on a family sheet; multi-family documents are re-read per subject
- **Identity matching via name normalization only:** never fuzzy; conflicts resolved by birth data (resolve_identity_suffix)
- **Soft request budget:** designed to overshoot to finish current person; hard cap only on next-person queue entry
- **NetworkX MultiDiGraph backend:** supports multiple independent pieces of evidence for same relationship pair

## Layers

- Purpose: Parse arguments, validate contact info disclosure, coordinate crawl and export
- Location: `cli.py`
- Contains: Argument parser, main orchestration logic
- Depends on: CrawlConfig, run_crawl, all exporters, http_client (robots confirmation)
- Used by: System entry point (`__main__`)
- Purpose: Orchestrate BFS walk of person queue, discovery and extraction of relatives, identity deduplication
- Location: `crawl.py`
- Contains: run_crawl() BFS loop, per-person search orchestration, document caching, identity suffix resolution
- Depends on: site.py, extraction.py, graph.py, sanity.py, normalization.py, http_client.py
- Used by: cli.py, tests
- Purpose: HTTP communication with ODESSA: form discovery, search submission, document fetch
- Location: `site.py`, `http_client.py`
- Contains: discover_form, run_search, search_all_categories, fetch_document, PoliteSession (rate limiting + caching)
- Depends on: parsing.py, requests library, BeautifulSoup
- Used by: crawl.py
- Purpose: Convert unstructured text (prose + fixed-width tables) into structured relative candidates
- Location: `extraction.py`, `registers.py`, `parsing.py`
- Contains: 60+ regex patterns for English/German/Yiddish prose; family-sheet structured parsing
- Depends on: normalization.py, models.py
- Used by: crawl.py
- Purpose: In-memory graph representation, identity deduplication, relationship and person attributes
- Location: `graph.py`, `models.py`
- Contains: PersonGraph (networkx.MultiDiGraph), identity index, marriage registry, generation tracking
- Depends on: networkx, normalization.py, sanity.py
- Used by: crawl.py, exporters, tui.py
- Purpose: Chronological plausibility checks before relationships are linked into graph
- Location: `sanity.py`
- Contains: lifespan, parent-child gap, marriage age, sibling spacing, posthumous birth checks
- Depends on: models.py
- Used by: crawl.py (reject relationships, keep people)
- Purpose: Serialize graph as GEDCOM, GraphML, DOT, PNG, or CSV
- Location: `gedcom_export.py`, `graph_export.py`, `csv_export.py`
- Contains: GEDCOM FAM/INDI record generation, NetworkX serialization, Graphviz invocation
- Depends on: graph.py, models.py
- Used by: cli.py

## Data Flow

### Primary Request Path: One Person Search

### State Management

- **Visited identities:** `visited_identities: set[tuple[str, str]]` – prevents re-processing same normalized (given, surname) pair
- **Document cache:** `document_texts: dict[str, str]` – enables subject-relative re-reading; filled once per URL, reused for free
- **Request budget:** `PoliteSession.request_count` vs `config.max_requests`; soft cap via `allow_over_budget` flag
- **Generation tracking:** `PersonGraph._generation: dict[str, int]` – signed offset from crawl subject; populated during crawl, used for `within_generation_limit()`
- **Identity index:** `PersonGraph._identity_index: dict[tuple[str, str, suffix], str]` – maps (normalized given, surname, birth-data-suffix) to Person.id
- **Relationship edges:** `PersonGraph.g: networkx.MultiDiGraph` – stores all relationships; `MultiDiGraph` allows multiple independent evidence trails for same pair

## Key Abstractions

- Purpose: Represents one individual in the family graph
- File: `models.py`, created/managed by `graph.py`
- Identity: (primary_given, primary_surname, identity_suffix=None) → unique Person.id
- Attributes: birth_year, birth_place, death_year, death_place, sex, notes (sanity/conflict notes), sources (document URLs)
- Accumulates: alternative spellings (given_names, surnames sets) as documents name them differently
- Purpose: Typed connection between two Person nodes with evidence chain
- File: `models.py`, added via `graph.add_relationship()` in `crawl.py`
- Types: parent-child (A→B = parent→child), spouse, sibling (symmetric)
- Attributes: confidence (0.0–1.0), Evidence (source URL, pattern name, snippet, search context)
- Implementation: stored in `PersonGraph.g` as MultiDiGraph edge; multiple edges can exist for same pair (different evidence)
- Purpose: Extracted mention of a relative before identity resolution and sanity checks
- File: `models.py`, created by `extraction.py`, processed in `crawl.py`
- Contains: raw_name, relation_type, confidence, pattern_name, birth_year/place (for family-sheet spouse rows)
- Lifecycle: extract → resolve_identity → sanity check → (if valid) → add Relationship
- Purpose: GEDCOM-shaped nuclear family (0-1 husband, 0-1 wife, 0+ children) for export
- File: `models.py`, derived by `gedcom_export.py` from relationships
- Used for: GEDCOM FAM records, only emitted when confidence ≥ min_confidence_for_structural_fam
- Note: intentionally "structural" (husband/wife/child) rather than "genetic" (all parent-child edges)
- Purpose: One search result from ODESSA
- File: `models.py`, created by `parsing.parse_results()`, stored in crawl queue as document metadata
- Contains: search_name, category, title, snippet (first 1500 chars), document_url, places_found, dates_found
- Lifecycle: created during search → person_facts/relatives extracted from snippet or full document
- Purpose: Curated lookup for name and place groupings (e.g., "Arzis" ≈ "Neu Arzis" ≈ "Arcis")
- File: `odessa_tool/data/name_variants.json`, loaded by `normalization.load_variant_table()`
- Used by: `normalization.person_identity_key()` for canonicalization before indexing
- Note: prevents false name collisions (e.g., "Klein" given name vs "Klein" surname variant)

## Entry Points

- Location: `cli.py:79`
- Triggers: `python -m odessa_tool.cli` or `odessa-tool` (entrypoint)
- Responsibilities: 
- Returns: 0 on success, 1 on robots decline, 2 on TUI unavailable
- Location: `crawl.py:19`
- Triggers: Called from `cli.py:main()` after argument parsing
- Responsibilities:
- Returns: PersonGraph with all people and relationships discovered
- Location: `tui.py` (context manager)
- Triggers: If --tui flag set
- Responsibilities: Display live status block while crawl runs
- Note: pure observer; passes live references (session, graph, queue, visited) to state, doesn't modify crawl logic

## Architectural Constraints

- **Threading:** Single-threaded event loop; no background tasks. PoliteSession is not thread-safe.
- **Global state:** None. All state passed explicitly through function parameters or stored in PersonGraph/PoliteSession instances.
- **Circular imports:** None known; layered dependency structure is acyclic (CLI → Crawl → Site/Parsing/Extraction → Graph/Sanity → Models).
- **Request budget:** Soft cap; crawl.py explicitly sets `session.allow_over_budget = True` when budget exhausted, then allows current person to finish.
- **Document storage:** Full text kept in memory (document_texts dict) to enable subject-relative re-reading; cost is ~1-10 MB for typical genealogical documents.
- **NetworkX backend:** MultiDiGraph chosen specifically to store multiple independent Relationship edges (evidence trails) for same person pair; allows richer export and human review.
- **Identity deduplication:** Name normalization only; never fuzzy matching. Conflicts resolved by birth_year/birth_place via resolve_identity_suffix().
- **Sanity checks are non-fatal:** Failed checks reject edges but keep people in graph as notes; never silently drop data.

## Anti-Patterns

### Silently Merging Same-Named People Across Documents

### Fuzzy Name Matching for Identity Resolution

### Dropping People When Sanity Checks Fail

## Error Handling

- **Network errors in site.py** → log warning, return empty hit list, continue crawl (one category's search failed, not catastrophic)
- **Document fetch failures** → log warning, return None, continue with snippet (one document lost, rest remain)
- **Sanity check violations** → log warning, add note to person, skip edge (data preserved, just not linked)
- **Request budget exceeded** → raise RequestBudgetExceeded, caught in crawl.py, trigger allow_over_budget to finish current person
- **Parsing errors** → no exception; parse_results() tries multiple CSS selectors, falls back to broadest; worst case returns empty list
- **Bad CLI arguments** → argparse raises SystemExit(2); invalid category name raises ValueError from select_categories() and surfaces in error message

## Cross-Cutting Concerns

<!-- GSD:architecture-end -->

<!-- GSD:skills-start source:skills/ -->

## Project Skills

No project skills found. Add skills to any of: `.claude/skills/`, `.agents/skills/`, `.cursor/skills/`, `.github/skills/`, or `.codex/skills/` with a `SKILL.md` index file.
<!-- GSD:skills-end -->

<!-- GSD:workflow-start source:GSD defaults -->

## GSD Workflow Enforcement

Before using Edit, Write, or other file-changing tools, start work through a GSD command so planning artifacts and execution context stay in sync.

Use these entry points:

- `/gsd-quick` for small fixes, doc updates, and ad-hoc tasks
- `/gsd-debug` for investigation and bug fixing
- `/gsd-execute-phase` for planned phase work

Do not make direct repo edits outside a GSD workflow unless the user explicitly asks to bypass it.
<!-- GSD:workflow-end -->

<!-- GSD:profile-start -->

## Developer Profile

> Profile not yet configured. Run `/gsd-profile-user` to generate your developer profile.
> This section is managed by `generate-claude-profile` -- do not edit manually.
<!-- GSD:profile-end -->
