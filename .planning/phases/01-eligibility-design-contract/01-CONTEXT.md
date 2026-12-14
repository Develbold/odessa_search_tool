# Phase 1: Eligibility design contract - Context

**Gathered:** 2026-12-14
**Status:** Ready for planning

<domain>
## Phase Boundary

This phase delivers the written design contract for the blood-scoped
traversal gate: the formal scope definition, the pop-time gate mechanics,
the D085 memo/versioning plan, the byproduct-note and ambiguity-fallback
shapes, and the boundary-language drafts. It produces design documents
(SPEC-style files in this phase directory plus draft text for CLAUDE.md,
README, and the certificate contract) — not engine code. Phase 2 implements
from this contract; Phase 3 re-scopes the certificate against it; Phase 4
validates. Counts and class names only (INV-05); the subject is the pinned
review subject, never a name.

</domain>

<decisions>
## Implementation Decisions

### Scope ring (what is searched)
- **D-01:** Searched set = the subject + every blood relative per the
  kinship machinery's own classification (degree-capped, consistent with
  the existing blood exports) + spouses of blood relatives + those spouses'
  parents. One step into the in-law line, then a hard stop.
- **D-02:** Everything else is hard-excluded from search. Siblings and
  children of the affinal people (spouses, in-law parents) are the
  byproduct class: when they appear in rows of fetched documents they are
  recorded (node + that row's facts + a note naming the source) but never
  searched.

### Gate mechanics
- **D-03:** The gate is pop-time (the queue re-classifies at pop, per the
  existing design), so a newly discovered blood relative re-scopes
  previously excluded in-laws mid-crawl with no repromotion call.
- **D-04:** Default-on with a `--no-*` field rollback; the full traversal
  remains a deliberate operator choice. The blood-reachability memo is a new
  D085-class memo: every PersonGraph mutation path must bump the matching
  version counters, and the design must name each path.

### Certificate and recall
- **D-05:** The M092 certificate is re-pinned to the gated posture and
  carries scope counts + gate state in its report; the committed contract
  test asserts the gate state so a gate-off certificate cannot satisfy the
  gated contract. Recall reports gain an explicit "out of scope (not
  searched)" answer class, distinct from searched-but-empty.
- **D-06:** The full-closure warm (~2x10^5 live POSTs, measured) is a
  deliberately unscheduled non-goal — reachable only behind the rollback
  flag.

### Ambiguity fallback
- **D-07:** The operator accepts the INV-02 same-name disambiguation risk.
  Blood ancestors flagged by the existing identity-split/conflict classes
  trigger a bounded one-hop affinal fallback search under a small fixed
  request cap, recorded in the run's provenance; the completeness report
  marks each flagged ancestor resolved / still-ambiguous.

### Claude's Discretion
- Blood-reachability computation strategy (full traversal vs incrementally
  maintained sets), the fallback cap value, report field names, note text
  wording, and plan granularity are the planner's call within the above.

</decisions>

<specifics>
## Specific Ideas

- The measured baseline the design must honor: 467 in-scope (322 blood +
  69 affinal + 76 in-law parents), 8.0x request reduction vs the measured
  full traversal, 880-form warm delta, ancestors 8/8 in-scope-covered with
  0 at-risk citing documents (ledger 114.1, `scripts/measure_blood_scope.py`).
- The gate is a third bound alongside `max_tree_search_depth` and
  `max_generations`; it is an eligibility *restriction* — the mirror of the
  documented ancestors-first *expansion*.
- Byproduct semantics must preserve INV-03's shape at graph level: the
  person is never dropped; the search tier is.

</specifics>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### The measured record and the sizing tool
- `docs/open_tasks.md` §114.1 — the operator warm continuation, the
  closure finding, the corrected loop reading (counts only)
- `scripts/measure_blood_scope.py` — the reproducible sizing measurement
  (scope derivation, warm delta, ancestor-recall pre-check)
- `tests/test_measure_blood_scope.py` — its tested helpers

### The invariants and the queue contract
- `odessa_tool/invariants.py` — INV-01..05, each with its consequence
- `CLAUDE.md` — architecture, the ordering/eligibility boundary paragraph,
  the five-invariant summary, testing conventions
- `odessa_tool/search_order.py` — tier classification at pop time,
  `lineage()` and its per-version reachability sets
- `odessa_tool/kinship.py` + `odessa_tool/graph.py` — the kinship
  classification machinery (`kinship_of`)
- `odessa_tool/gedcom_export.py` — `gedcom_blood_relatives_ids` (the
  existing blood-relatives primitive)
- `README.md` §"Replay-cache verification" + §"The response cache" — the
  certificate contract and the warm-cache semantics

### Requirements and roadmap
- `.planning/REQUIREMENTS.md` — SCOPE-01..04, CERT-01/02, VAL-01/02, DOC-01
- `.planning/ROADMAP.md` — Phase 1..4 details and success criteria
- `.planning/PROJECT.md` — the locked operator decisions as Key Decisions

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `kinship_of` / the kinship CSV columns (`kinship_type`, `affinal`,
  `degree`) — the exact classification the gate must reuse.
- `gedcom_blood_relatives_ids` — already computes the blood set for export;
  the gate needs the same primitive at crawl time, not a reimplementation.
- The D085 version-counter mechanism (`identity_version`, `topology_version`)
  — the template for the new blood-reachability memo.
- The existing regression battery (`tests/test_search_order.py`,
  `tests/test_crawl_direct_first.py`, `tests/test_search_walk_golden.py`) —
  the shape Phase 2's gated battery extends.

### Integration Points
- `SearchQueue.popleft()` re-classification (tier never stored).
- `CrawlConfig` (CLAUDE.md: every tunable lives there).
- The review/verdicts harness (recall sidecar answers) for CERT-02.
- `scripts/reexport_cache_only.py` report fields for CERT-01.

</code_context>

<deferred>
## Deferred Ideas

- Category pruning to parent-pair-carrying formats and name-form pruning —
  future milestone (REQUIREMENTS.md Future/PRUNE-01/02).
- Raising the kinship degree horizon — separate engine work (KIN-01).

</deferred>
