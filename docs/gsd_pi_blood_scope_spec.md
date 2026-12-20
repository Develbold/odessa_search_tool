# Blood-Scoped Traversal Eligibility — milestone specification (gsd-pi)

Self-contained implementation brief for the odessa-search-tool blood-affinal
eligibility gate. Written 2026-12-14 to be **fed to the local gsd-pi CLI on
another machine**. Counts and class names only — this file carries no real
personal data (INV-05); the crawl's subject is referred to as "the pinned
review subject".

## How to use this file on another machine

Prerequisites: a clone of this repository at v0.7.0 or later; node + npm; the
local `gsd` CLI (`@opengsd/gsd-pi`, v1.23.0-local line — do **not** replace it
with the registry `gsd-pi@3.x`; the local build is the operating one).

```bash
# 0. Preflight — the repo carries a stale gsd-path router state
#    (.project/STATE.md: inspect/blocked, 2026-11-25, milestone null).
gsd headless query            # JSON snapshot: state + next dispatch + costs (no LLM)
#    If it reports the stale inspect/blocked state, reset .project/STATE.md
#    first (or start from a fresh clone and let the wizard establish state).

# 1. Create the milestone from this spec (fire-and-forget; long builds need --timeout 0)
gsd headless --output-format json --timeout 0 \
    --context docs/gsd_pi_blood_scope_spec.md new-milestone --auto 2>/dev/null

# 2. Poll (cheap, no LLM)
gsd headless query
gsd headless status

# 3. If blocked (exit 10), inspect the JSON snapshot and supply answers
#    (see the gsd-orchestrator skill's references/answer-injection.md).
```

The detailed design contract is this tree's committed SPEC:
`docs/blood_scope_design_contract/01-SPEC.md` (with
`01-BOUNDARY-DRAFTS.md` beside it and the offline tracer
`tests/test_blood_scope_contract.py` machine-verifying it). They are the
reference for the Phase 1 deliverables; this file is the entry point.

## What

The tool crawls odessa3.org documents for a subject and exports a family
graph. Its traversal currently searches a marriage-reachable closure that
measured ~the whole site corpus for the pinned review subject (45,892
people; 179,351 requests at a raised clamp; a 100,049-entry miss inventory
that was still budget-truncated). This milestone adds a blood-affinal
eligibility gate to the search queue: only the subject, every blood
relative, the blood relatives' spouses, and those spouses' parents are
searched (hard exclusion of everything else), which measured an 8.0x request
reduction and keeps every blood ancestor reachable through in-scope searches
alone (8/8 covered, 0 at-risk citing documents). The full traversal remains
available behind a rollback flag. The M092 zero-miss certificate is re-pinned
to the gated posture so it becomes economically reachable.

## Binding design decisions (locked by the operator, 2026-12-14)

- **D-01 Scope ring.** Searched set = the subject + every blood relative per
  the kinship machinery's own classification (degree-capped, consistent with
  the existing blood exports: `kinship.kinship_of` /
  `gedcom_export.gedcom_blood_relatives_ids`) + spouses of blood relatives +
  those spouses' parents. One step into the in-law line, then a hard stop.
- **D-02 Exclusion semantics.** Everything else is hard-excluded from
  search. Siblings and children of the affinal people are the byproduct
  class: when they appear in rows of fetched documents they are recorded
  (node + that row's facts + a note naming the source document) but never
  searched. INV-03's shape is preserved at graph level — the person is never
  dropped; the search slot is. An explicit `--search-subject` resolving to
  an out-of-scope or unknown person is **refused loudly pre-flight** (a named
  error before any request; CLI exits non-zero) — never silently skipped,
  never searched. Deliberate out-of-scope targeting is the documented
  rollback route only.
- **D-03 Pop-time gate.** The queue re-classifies at pop (existing design),
  so a newly discovered blood relative re-scopes previously excluded in-laws
  mid-crawl with no repromotion call. Tier is never stored.
- **D-04 Rollback + memo.** The gate is default-on with a `--no-*` field
  rollback (suggested spelling `--no-blood-eligibility-gate`, config field
  `blood_eligibility_gate: bool = True` in `CrawlConfig`). The blood-scope
  memo is a D085-class per-version reachability memo. **Verified design:**
  `blood_scope_ids` is a pure function of (Person set, parent-child edges,
  spouse edges) — the same inputs `kinship_of` declares — so it reuses
  `identity_version` + `topology_version`; no third counter. Every mutation
  path that can change those inputs must bump one of the two counters
  (audited at planning: 18 increment sites across 13 methods). Re-derive the
  audit at implementation time from `graph.py`, and list the deliberate
  non-bumpers with truthful reasons (e.g. `withhold_surname_harvest` replaces
  a display-only surname set; `withhold_spouse_generation_collisions` pops
  marriage records, which are not a scope input; `merge_person_attrs` is
  attr-only). A companion counts view must be served by the **same memo
  entry** (entry shape `(key, frozenset, counts)`) so set and counts cannot
  diverge.
- **D-05 Certificate + recall.** The M092 certificate report gains gate state
  (`gate_scope: gated|full`) and scope counts (`scope_blood`, `scope_affinal`,
  `scope_in_law_parents`, `scope_total`) computed on the replay's final graph
  (the run's scope record — not asserted as the exact searched set, because
  post-crawl passes can withhold edges and merge/split identities). The
  committed contract test asserts the gate state too, so a gate-off
  certificate cannot satisfy the gated contract. Recall reports gain an
  explicit "out of scope (not searched)" answer class distinct from
  searched-but-empty; `recall_out_of_scope` joins the harness `counts` dict
  with `REPORT_SCHEMA_VERSION` 4 -> 5 and a migration checklist produced by
  grepping `REPORT_SCHEMA_VERSION` and `schema_version == 4` across tests/
  (at planning: `tests/test_cli.py` assertion + docstring,
  `tests/test_review_harness.py` two assertions,
  `tests/test_review_harness_e2e.py` four assertions + test name/docstrings).
- **D-06 Non-goal.** The full-closure warm (~2x10^5 live POSTs, measured) is
  a deliberately unscheduled non-goal, reachable only behind the rollback
  flag.
- **D-07 Ambiguity fallback.** The operator accepts the INV-02 same-name
  disambiguation risk. Blood ancestors flagged by the existing
  identity-split/conflict classes trigger a bounded one-hop affinal fallback
  search (suggested cap `ambiguity_fallback_max_requests: int = 96`, = two
  people at the measured 48 POSTs/person, measured on
  `session.request_count` deltas so INV-04 still wins), recorded in the run's
  provenance. The completeness report marks each flagged ancestor
  `parent-pair-cited` / `searched-exhaustively` / `still-ambiguous-after-fallback`.

## Requirements

Each maps to exactly one roadmap phase (see Phases). Every requirement must
appear in exactly one implemented plan's coverage.

### Eligibility (SCOPE)
- **SCOPE-01**: The crawl searches only the subject, every blood relative (per
  the kinship machinery's own classification), spouses of blood relatives,
  and those spouses' parents; everything else is never searched (hard
  exclusion at pop time, re-classified as the graph grows mid-crawl).
- **SCOPE-02**: The gate is default-on with a `--no-*` field rollback so the
  full traversal remains a deliberate operator choice; the ordering/eligibility
  boundary is documented in AGENTS.md as an eligibility *restriction* (the
  mirror of the documented ancestors-first expansion; the third bound
  alongside `max_tree_search_depth` and `max_generations`; `search_order.py`
  does not import `crawl`).
- **SCOPE-03**: Out-of-scope people who appear in rows of fetched documents
  get a node, that row's facts, and a note naming the source document — never
  a search slot (INV-03 shape). The note and its `byproduct_notes` count cover
  every out-of-scope person appearing in a fetched row; there is no narrower
  subset and no separate field.
- **SCOPE-04**: Blood ancestors flagged as same-name-ambiguous trigger the
  bounded one-hop affinal fallback of D-07, recorded in the run's provenance.

### Certificate (CERT)
- **CERT-01**: The M092 certificate report carries the scope counts and the
  gate state, and the committed contract test asserts both (a gate-off
  certificate cannot satisfy the gated contract; loud-skip where the
  gitignored operator certificate is absent).
- **CERT-02**: Recall reports distinguish "out of scope (not searched)" from
  "searched-but-empty" as an explicit answer class (with the D-05 schema bump
  and migration checklist), so an out-of-scope recall is never reported as a
  floor degradation.

### Validation (VAL)
- **VAL-01**: An offline gated replay reproduces the full traversal's ancestor
  set on the pinned subject — measured recall against the standing corpus,
  zero live requests (baseline: 8/8 ancestors in-scope-covered, 0 at-risk
  citing documents).
- **VAL-02**: A completeness report states, per ancestor within the generation
  bounds: parent-pair cited / searched-exhaustively /
  still-ambiguous-after-fallback.

### Documentation (DOC)
- **DOC-01**: AGENTS.md gains the eligibility-restriction boundary paragraph;
  README documents the certificate's gated scope; the ledger
  (`docs/open_tasks.md`) records the measured validation outcomes (counts
  only).

## Technical constraints

- **Language/stack**: Python (existing package `odessa_tool/`, tests with
  pytest, offline ~1s suite; no linter/formatter configured — match the
  surrounding style).
- **Invariants INV-01..05** (`odessa_tool/invariants.py` is their canonical
  home): the gate may not weaken any. INV-03 at graph level, INV-02 untouched
  (the fallback searches names only, never similarity matching), INV-04's
  soft budget untouched (the fallback cap is a separate explicit bound on the
  same counter), INV-05 counts-only text everywhere.
- **TDD**: every new code path gets a test first (project rule). The
  Phase-1 contract must name the Phase-2 test obligations (queue gate, memo,
  byproducts, fallback, CLI refusal, scope artefact, gated crawl, rollback
  shape, schema bump).
- **Existing machinery to reuse, never reimplement**: `kinship.kinship_of`,
  `gedcom_export.gedcom_blood_relatives_ids`,
  `graph.identity_version`/`graph.topology_version` (D085 discipline),
  `search_order.py`'s pop-time classification and `TIER_ORDER` (five labels
  unchanged), `CrawlConfig`, the `scripts/reexport_cache_only.py` report
  fields, the review-harness counts contract.
- **Scope artefact**: a new counts-only `_scope_summary.json` beside the run
  summary (whose six-key contract is pinned by `tests/test_run_summary.py` —
  do not extend it), nine fixed-order keys: `gate_scope`, `blood`, `affinal`,
  `in_law_parents`, `total`, `excluded_candidates`, `byproduct_notes`,
  `fallback_searches`, `fallback_cap`. Deterministic fixed-key bytes,
  parent dir created, non-fatal write (mirrors `_write_counts_json`). Written
  for ungated runs too (`gate_scope: full`); under the rollback, byproduct
  pass and fallback scheduler are skipped entirely so an ungated run differs
  from pre-gate code only by this counts-only file, never by a search, an
  exported byte or the graph shape.
- **Politeness**: no change to the session stack; warm runs stay at >= 1.0 s
  delay with the descriptive UA. The measured full closure warm is out of
  scope (D-06).
- **Validation caveats on a fresh machine**: the operator warm cache and
  corpus are gitignored operator state and will not exist. VAL-01/VAL-02 and
  CERT-01 consume the measured baseline recorded in
  `docs/open_tasks.md` §114.1 and reproducible via
  `scripts/measure_blood_scope.py`; where operator state is absent the gates
  loud-skip (repo convention — never a silent pass, never a weakened
  contract).

## Phases (mirror of the approved roadmap)

1. **Eligibility design contract** — the SPEC that names every gate rule,
   mechanics, memo/versioning discipline and boundary language. Produces a
   consolidated `01-SPEC.md` (29 fixed subsections incl. the decision table,
   D085 audit, byproduct/fallback contracts, certificate/recall design,
   invariant preservation, Phase-2 test obligations, coverage audit).
2. **Gate implementation** — kinship blood-reachability exposure, pop-time
   gate with hard exclusion, byproduct notes, ambiguity fallback, `--no-*`
   rollback, and the offline regression battery (SearchQueue unit tests,
   stubbed-orchestrator acceptance tests, golden pop sequences for the gated
   shape; late-discovered blood relative re-scoping; gate-off byte-identical
   pops).
3. **Certificate re-scope** — report fields + contract-test assertions, the
   out-of-scope recall answer class with the schema bump, and the measured
   verdict-migration cost (reanchor/backfill/carry-forward machinery).
4. **Offline validation and records** — gated replay vs the standing corpus
   ancestor recall, the per-ancestor completeness report, boundary language
   (AGENTS.md), README certificate scope, ledger records.

## Measured baseline (counts only)

- In-scope set: 467 (322 blood incl. subject + 69 spouses + 76 in-law
  parents).
- Full traversal, measured: 3,714 searched people (of which 251 in-scope,
  3,463 out); 179,351 requests; 100,049 recorded misses at the raised clamp
  (inventory > 100k); graph 45,892 people ~= the ~46,000-individual corpus.
- Gated shape estimate: 467 x 48 POSTs = 22,416 (~8.0x reduction).
- Warm delta today: 880 unique in-scope forms ~ 25 min at the 1.0 s delay.
- Ancestor recall pre-check: 8 ancestors (2 parent, 4 grandparent, 2
  great-grandparent), 16 citing documents, 8/8 fully covered by in-scope
  searches, 0 at-risk documents.
- Reproduce: `python scripts/measure_blood_scope.py` (reads the operator
  record round's artifacts + the warm cache; counts-only output; INV-05).

## File map (read before implementing)

- `AGENTS.md` — architecture, the five invariants, testing conventions, the
  ordering/eligibility boundary paragraph.
- `odessa_tool/invariants.py` — INV-01..05 canonical statements.
- `odessa_tool/search_order.py` — pop-time classification, `lineage()`,
  version-counter memo.
- `odessa_tool/kinship.py`, `odessa_tool/graph.py` — the classification
  machinery and mutation paths.
- `odessa_tool/gedcom_export.py` — the existing blood-set primitive.
- `README.md` — "Replay-cache verification" and "The response cache".
- `docs/open_tasks.md` §114.1 — the measured record and closure finding.
- `scripts/measure_blood_scope.py` + `tests/test_measure_blood_scope.py`.
- `docs/blood_scope_design_contract/01-SPEC.md` (+ `01-BOUNDARY-DRAFTS.md`,
  `tests/test_blood_scope_contract.py`) — the committed design contract
  (D-01..D-07, the acceptance oracle, and the named test obligations).

## Out of Scope

- The full-closure cache warm (~2x10^5 live POSTs, measured) — deliberately
  unscheduled non-goal, reachable behind the rollback flag.
- INV-02 similarity/phonetic matching — invariant; merging real people is
  worse than leaving duplicates for a human to merge.
- Category pruning to parent-pair-carrying formats and name-form pruning —
  future milestone (measure yields first).
- Raising the kinship classification's degree horizon — separate engine
  work; the gate must use the machinery's own classification.
