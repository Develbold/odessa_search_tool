# Requirements: Odessa Search Tool

**Defined:** 2026-12-14
**Core Value:** A trustworthy family graph of the subject extracted from the
site's documents — every edge checkable, every merge conservative, every
rejected check preserving the person.

## v0.8.0 Requirements — Blood-Scoped Traversal Eligibility

Requirements for the gated-posture release. Each maps to a roadmap phase
(traceability at the bottom). Counts and class names only (INV-05); the
subject is the pinned review subject, never a real name.

### Eligibility (SCOPE)

- [ ] **SCOPE-01**: The crawl searches only the subject, every blood relative
  (per the kinship machinery's own classification), spouses of blood
  relatives, and those spouses' parents — everyone else is never searched
  (hard exclusion at pop time, re-classified as the graph grows mid-crawl).
- [ ] **SCOPE-02**: The gate is default-on with a `--no-*` field rollback, so
  the full traversal remains a deliberate operator choice; the
  ordering/eligibility boundary is documented in CLAUDE.md as an eligibility
  *restriction* (the mirror of the documented ancestors-first expansion).
- [ ] **SCOPE-03**: Out-of-scope people who appear in rows of fetched
  documents get a node, that row's facts, and a note naming the source
  document — never a search slot (the INV-03 person-never-dropped shape).
- [ ] **SCOPE-04**: Blood ancestors flagged as same-name-ambiguous (the
  existing identity-split/conflict classes) trigger a bounded one-hop
  affinal fallback search under a small fixed request cap, recorded in the
  run's provenance as fallback-triggered searches.

### Certificate (CERT)

- [ ] **CERT-01**: The M092 certificate report carries the scope counts and
  the gate state, and the committed contract test asserts both — a
  gate-off certificate cannot satisfy the gated contract.
- [ ] **CERT-02**: Recall reports distinguish "out of scope (not searched)"
  from "searched-but-empty" as an explicit answer class, so an out-of-scope
  recall is never reported as a floor degradation.

### Validation (VAL)

- [ ] **VAL-01**: An offline gated replay reproduces the full traversal's
  ancestor set on the pinned subject — measured recall against the standing
  corpus, zero live requests (baseline: 8/8 ancestors in-scope-covered,
  ledger §114.1 + `scripts/measure_blood_scope.py`).
- [ ] **VAL-02**: A completeness report states, per ancestor within the
  generation bounds: parent-pair cited / searched-exhaustively /
  still-ambiguous-after-fallback — turning "all blood ancestors found" into
  an auditable artifact.

### Documentation (DOC)

- [ ] **DOC-01**: CLAUDE.md gains the eligibility-restriction boundary
  paragraph; README documents the certificate's gated scope; the ledger
  records the measured validation outcomes (counts only).

## Future Requirements

### Request pruning (PRUNE)

- **PRUNE-01**: Category restriction to parent-pair-carrying formats,
  decided from measured per-category yields on the operator corpus
  (the search-outcomes data already exists).
- **PRUNE-02**: Name-form pruning where the measured per-category yield
  table proves a form redundant.

### Kinship horizon

- **KIN-01**: Raising the kinship classification's degree horizon so blood
  relatives beyond it stop reading as unrelated. The gate itself must use
  the kinship machinery's own classification for consistency with the
  existing blood exports; raising the horizon is separate engine work.

## Out of Scope

Explicitly excluded. Documented to prevent scope creep.

| Feature | Reason |
|---------|--------|
| The full-closure cache warm | ~2x10^5 live POSTs, measured (ledger §114.1); deliberately unscheduled non-goal, reachable behind the gate's rollback flag |
| INV-02 similarity/phonetic matching | Invariant: merging real people is worse than leaving duplicates for a human to merge in Gramps |
| Same-name disambiguation guarantees beyond the fallback | The operator accepted the risk explicitly (2026-12-14); the completeness report surfaces residuals for human review |

## Traceability

| REQ | Phase |
|-----|-------|
| SCOPE-01 | Phase 1 (design), Phase 2 (implementation) |
| SCOPE-02 | Phase 1 (design), Phase 2 (implementation) |
| SCOPE-03 | Phase 1 (design), Phase 2 (implementation) |
| SCOPE-04 | Phase 1 (design), Phase 2 (implementation) |
| CERT-01 | Phase 1 (design), Phase 3 (certificate re-scope) |
| CERT-02 | Phase 3 (recall answer class) |
| VAL-01 | Phase 4 (offline validation) |
| VAL-02 | Phase 4 (completeness report) |
| DOC-01 | Phase 1 (boundary draft), Phase 4 (records) |
