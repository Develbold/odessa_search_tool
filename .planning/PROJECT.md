# Odessa Search Tool (odessa-search-tool)

## What This Is

A genealogical crawl-and-export tool for the odessa3.org document corpus: it
searches a subject person across the site's categories, extracts people and
relationships from the fetched documents into a `PersonGraph`, and exports
GEDCOM/GraphML/CSV plus a whole-document review index with a verdicts
harness. Personal, low-volume, operator-directed research posture; tracked
files carry no real personal data (INV-05).

## Core Value

A trustworthy family graph of the subject extracted from the site's
documents — every edge checkable, every merge conservative, every rejected
check preserving the person.

## Current Milestone: v0.8.0 Blood-Scoped Traversal Eligibility

**Goal:** Bound the crawl's search eligibility to the subject's blood-affinal
ring so the M092 zero-miss certificate is economically reachable, while the
full traversal stays reachable behind a rollback flag.

**Target features:**
- The pop-time eligibility gate: subject + blood relatives + their spouses +
  the spouses' parents; hard exclusion of everything else; default-on with
  a `--no-*` field rollback
- Byproduct notes for out-of-scope people found in fetched rows (recorded,
  never searched)
- A bounded one-hop ambiguity fallback for same-name-ambiguous blood ancestors
- The M092 certificate re-scope: scope counts + gate state in the report,
  contract-test asserted, plus the "out of scope" recall answer class
- Offline validation: a gated replay reproduces the full traversal's ancestor
  set; a per-ancestor completeness report

## Requirements

### Validated

Inferred from shipped code (detail in `CHANGELOG.md` and
`docs/open_tasks.md` §90+):

- ✓ Ancestors-first / direct-first / bfs strategies with pop-time
  re-classification (no stored tier)
- ✓ Subject-relative extraction with free cross-document re-reads (INV-01)
- ✓ Name-only identity matching with birth-data suffix splits (INV-02)
- ✓ Chronological and structural checks reject edges, never people (INV-03)
- ✓ Polite session with deliberately soft budget (INV-04) + on-disk response
  cache + persistent extraction cache (M090)
- ✓ Record → warm → replay miss protocol with the cache warmer (M092, v0.7.0)
- ✓ Provenance-carrying GEDCOM/GraphML/CSV exports + review index/verdicts
  harness with recall seeding

### Active

See `REQUIREMENTS.md` (v0.8.0: SCOPE, CERT, VAL, DOC categories).

### Out of Scope

- The full-closure cache warm — measured at ~2x10^5 live POSTs
  (ledger §114.1); deliberately unscheduled non-goal, reachable behind the
  gate's rollback flag
- INV-02 similarity/phonetic matching — invariant: merging real people is
  worse than leaving duplicates for a human to merge
- Category/name-form pruning — deferred to a future milestone
  (data-gathering requirements first)

## Context

- The engine's marriage-cascade eligibility expansion grew the pinned
  review subject's traversal to ~the site corpus (45,892 people, 59,434
  category searches, >=100k-form warm inventory at the raised budget clamp);
  measured in ledger §114.1 and reproducible offline via
  `scripts/measure_blood_scope.py`.
- Gated economics, measured: 467 in-scope (322 blood + 69 affinal + 76
  in-law parents), 8.0x request reduction, 880-form warm delta, ancestors
  8/8 covered by in-scope searches alone.
- Operator state (untracked, gitignored): `.odessa_cache` warm cache,
  `odessa_results` corpus; the M092 certificate is currently red (abort on
  later-order misses at the full-traversal posture).
- The gate is a third bound alongside `max_tree_search_depth` and
  `max_generations`; it is an eligibility *restriction* (the mirror of the
  documented ancestors-first expansion).

## Constraints

- **Invariants (INV-01..05)**: `odessa_tool/invariants.py` is their one
  canonical home; the gate must not weaken any of them — the byproduct-note
  mechanism deliberately preserves INV-03's person-never-dropped shape.
- **Memo discipline (D085)**: the blood-reachability memo is a new per-version
  reachability set; every `PersonGraph` mutation path must bump the matching
  version counters or the gate silently serves stale exclusions.
- **Site posture**: low-volume, manually directed; the warmer inherits the
  real `PoliteSession` (delay >= 1.0 s, descriptive UA, retry stack).
- **Planning hygiene (INV-05)**: planning docs carry counts only; the subject
  is "the pinned review subject", never a real name.

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Scope = blood relatives + their spouses + the spouses' parents | marriage-only people provably contribute nothing to the subject's blood-ancestor closure (recall pre-check: 8/8 ancestors in-scope-covered) | — Pending |
| Hard exclusion (not a served-last tier) | operator decision 2026-12-14; the unconnected tier's served-last contract is preserved for its own class | — Pending |
| Certificate re-pinned to the gated posture | the full-closure warm is ~2x10^5 live POSTs; economics measured in ledger §114.1 | — Pending |
| Accept the INV-02 disambiguation risk with a cheap ambiguity fallback | operator decision 2026-12-14; fallback = one-hop affinal sweep for flagged ancestors under a small fixed cap | — Pending |

## Evolution

This document evolves at phase transitions and milestone boundaries.

**After each phase transition** (via `/gsd-transition`):
1. Requirements invalidated? → Move to Out of Scope with reason
2. Requirements validated? → Move to Validated with phase reference
3. New requirements emerged? → Add to Active
4. Decisions to log? → Add to Key Decisions
5. "What This Is" still accurate? → Update if drifted

**After each milestone** (via `/gsd-complete-milestone`):
1. Full review of all sections
2. Core Value check — still the right priority?
3. Audit Out of Scope — reasons still valid?
4. Update Context with current state

---
*Last updated: 2026-12-14 after milestone v0.8.0 started*
