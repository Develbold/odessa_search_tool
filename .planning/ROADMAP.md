# Roadmap: Odessa Search Tool — v0.8.0 Blood-Scoped Traversal Eligibility

## Overview

Turns the measured closure finding (ledger §114.1: the full traversal's
marriage-cascade reaches ~the whole site corpus, so a green M092 certificate
at the full posture is economically out of reach) into the gated posture: a
blood-affinal eligibility ring searched exhaustively, everyone else recorded
as byproducts, the certificate re-pinned to the gated shape, and offline
validation proving the gated crawl re-finds everything the full traversal
found on the blood line. The full traversal stays reachable behind a
`--no-*` rollback flag. Four phases: design contract, implementation,
certificate re-scope, validation + records.

**Phase Numbering:** starts at 1 (first milestone under the classic planning
flow; the repo's prior M-numbered work predates this planning structure and
lives in `docs/open_tasks.md` §90+).

- [ ] **Phase 1: Eligibility design contract** - the formal scope definition, gate mechanics, memo/versioning design, and boundary language
- [ ] **Phase 2: Gate implementation** - the pop-time gate, byproduct notes, ambiguity fallback, and the rollback flag, with the offline regression battery
- [ ] **Phase 3: Certificate re-scope** - the gated certificate, its contract test, and the out-of-scope recall answer class
- [ ] **Phase 4: Offline validation and records** - ancestor-recall replay, the completeness report, and the measured ledger records

## Phase Details

### Phase 1: Eligibility design contract
**Goal**: A written design contract (SPEC) that names every gate rule, its
mechanics at the queue, the memo/versioning discipline, and the boundary
language — everything Phase 2 implements and Phase 3 re-scopes against.
**Depends on**: Nothing (first phase)
**Requirements**: SCOPE-01, SCOPE-02, SCOPE-03, SCOPE-04, CERT-01, DOC-01
**Success Criteria** (what must be TRUE):
  1. The spec states the scope definition exactly (subject + blood relatives
     via the kinship machinery's own classification + spouses of blood
     relatives + those spouses' parents), the hard-exclusion semantics, and
     the mid-crawl re-classification contract (late-discovered blood
     relatives re-scope previously excluded in-laws).
  2. The D085 plan lists every `PersonGraph` mutation path that must bump
     the new blood-reachability memo's version counters, with the failure
     mode named (silently not searching a newly in-scope person).
  3. The byproduct-note shape (node + row facts + source note, never a
     search slot) and the ambiguity-fallback shape (one-hop affinal sweep,
     small fixed cap, provenance-recorded) are specified to the level the
     Phase 2 tests can be written from.
  4. The CLAUDE.md boundary paragraph is drafted (eligibility restriction,
     the mirror of ancestors-first's documented expansion; the rollback
     flag's contract).
**Plans**: 3 plans
Plans:
- [ ] 01-01: Scope definition and gate mechanics spec (pop-time
       classification, hard exclusion, re-classification ripple)
- [ ] 01-02: Blood-reachability memo + D085 versioning design, and the
       byproduct-note + ambiguity-fallback contracts
- [ ] 01-03: Certificate re-scope design (report fields, contract-test
       assertions, recall answer class) + boundary-language drafts

### Phase 2: Gate implementation
**Goal**: The gate exists in `search_order.py`/kinship exposure/config, is
default-on with the `--no-*` rollback, and the offline battery proves the
gated shape on synthetic fixtures.
**Depends on**: Phase 1
**Requirements**: SCOPE-01, SCOPE-02, SCOPE-03, SCOPE-04
**Success Criteria** (what must be TRUE):
  1. An offline synthetic crawl searches exactly the in-scope ring — the
     regression battery (SearchQueue unit tests + acceptance tests over the
     stubbed orchestrator + golden pop sequences for the gated shape) pins
     it, and a late-discovered blood relative re-scopes the ring mid-crawl.
  2. A fetched row naming an out-of-scope person produces a node, that
     row's facts, and a source note — and never a search slot.
  3. `--no-` the gate replays the pre-gate traversal shape (the field
     rollback works and is covered by a test).
  4. A same-name-ambiguous ancestor admits only the one-hop affinal
     neighborhood under the fixed cap, recorded in the run's provenance.
**Plans**: 4 plans
Plans:
- [ ] 02-01: Kinship blood-reachability exposure at crawl time + the
       pop-time gate in `search_order.py` (memo + version counters, TDD)
- [ ] 02-02: Byproduct notes and the INV-03-shaped recording path
- [ ] 02-03: The ambiguity fallback queue class + cap + provenance
- [ ] 02-04: The `--no-*` rollback flag + config + the regression battery
       (goldens, acceptance tests, tier-histogram expectations)

### Phase 3: Certificate re-scope
**Goal**: The M092 certificate attests the gated shape self-descriptively,
and the recall/floor machinery answers honestly for out-of-scope people.
**Depends on**: Phase 2
**Requirements**: CERT-01, CERT-02
**Success Criteria** (what must be TRUE):
  1. The certificate replay report carries the scope counts and the gate
     state; the committed contract test asserts both and still loud-skips
     where the gitignored operator certificate is absent.
  2. Recall reports answer "out of scope (not searched)" as a distinct
     class — an out-of-scope recall never reports as a floor degradation.
  3. The verdict-migration cost of re-scoping the standing corpus is
     measured (reanchor/backfill/carry-forward machinery) and recorded as
     numbers, not vibes.
**Plans**: 2 plans
Plans:
- [ ] 03-01: Report fields + contract-test assertions (gate state, scope
       counts) + the README certificate-scope statement
- [ ] 03-02: The out-of-scope recall answer class + the verdict-migration
       measurement pass

### Phase 4: Offline validation and records
**Goal**: The offline proof that the gated crawl re-finds the blood line, the
per-ancestor completeness artifact, and the measured records that close the
milestone.
**Depends on**: Phase 3
**Requirements**: VAL-01, VAL-02, DOC-01
**Success Criteria** (what must be TRUE):
  1. An offline gated replay on the pinned subject reproduces the full
     traversal's ancestor set (baseline: 8/8 in-scope-covered) with zero
     live requests, recorded with its counts.
  2. The completeness report states, per ancestor within the generation
     bounds: parent-pair cited / searched-exhaustively /
     still-ambiguous-after-fallback.
  3. CLAUDE.md carries the boundary paragraph; the ledger carries the
     measured validation outcomes; the gated certificate is green on the
     operator state (or its blocker is recorded with numbers).
**Plans**: 3 plans
Plans:
- [ ] 04-01: The gated certificate replay + ancestor-recall diff against
       the standing corpus (offline, counts-only artifacts)
- [ ] 04-02: The completeness report (per-ancestor cited/exhausted/ambiguous)
- [ ] 04-03: Boundary language (CLAUDE.md), README certificate scope, and
       the ledger records for the milestone
