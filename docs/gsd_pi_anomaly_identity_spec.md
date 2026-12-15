# Duplicate Stable-ID Export Fold and Birth-Row Attachment Corroboration — milestone specification (gsd-pi)

Self-contained implementation brief for a follow-on milestone behind
M094-npahgt in the odessa_search_tool. Written 2026-12-15, fed to the gsd-pi
CLI in this repository checkout (the checkout is the gsd project directory;
`.gsd/` lives there). Counts, node ids, stable-id prefixes and scan class
names only — this file carries no real personal data (INV-05); persons and
families referenced by exported node id, and by pointers to the gitignored
operator review artifacts.

## How to use this file

```bash
# 0. Snapshot + dependency check (instant, no LLM)
gsd headless query            # M094-npahgt must exist and precede this milestone

# 1. Create the milestone (create + plan only — NO --auto)
#    Long creates need --timeout 0. Creation only; execution stays in queue
#    order behind M094-npahgt (the ordering discipline is D-07 below).
gsd headless --output-format json --timeout 0 \
    --context docs/gsd_pi_anomaly_identity_spec.md new-milestone

# 2. Verify (cheap, no LLM)
gsd headless query            # new milestone queued; depends_on includes M094-npahgt

# 3. If blocked (exit 10), inspect the JSON snapshot and supply answers
#    (see the gsd-orchestrator skill's references/answer-injection.md).
```

## What

The tool crawls the operator corpus for a pinned subject and exports a
family graph. Two identity-level defects ship today, identified by the
operator's mechanical anomaly scan over the gate-scoped export of the pinned
review subject (operator results directory, gitignored; the scan report
itself is `blood_relatives_anomaly_report.txt`):

1. **One stable identity key exported as two identities.** Scan section D
   (and its D2 restatement) lists two pairs of graph identities that share
   one `_STID` each: pair A (@I8@ / @I16@, b. Nov 1930) and pair B
   (@I105@ / @I115@, b. Nov 1876). The stable-id contract (one identity key =
   one person, laid down by the parent-insensitive identity key work) says
   these are one person each; the export ships two INDI records with
   different `_SID`s, one carrying the families/evidence union and the other
   carrying the "kept distinct"/"sources disagree" residue of a split that
   was driven by a *conflicting vital-data claim from a different document*,
   not by contradicted identity evidence. In pair B the split also separates
   a FAMC half from a FAMS half of one life.
2. **Register birth rows attached to identities they do not corroborate.**
   A third candidate (@I112@) lists among its birth evidence a row naming a
   *different* person's identity (@I68@'s row: distinct birth date and
   distinct parent cells) and an unrelated third-person row, while remaining
   "kept distinct" from @I68@. The row exists in the corpus; the defect is
   the attachment: a birth-kind register row binds to a candidate identity
   on name evidence without date/parent-cell corroboration.

Consequence of both: a foreign-identity import (e.g. a genealogy workspace
import) creates duplicate persons and, in case (2), silently attaches
someone else's evidence rows to a person, so a human reviewer inherits
contaminated source lists as fact.

## Binding design decisions (locked by the operator, 2026-12-15)

- **D-01 Fold contract.** One identity key must never export as two
  identities. Where two graph identities share one `_STID`, the export carries
  exactly one identity: the union of edges, facts and notes of both halves.
  The M065 statement-provenance contract governs the fold: every statement
  kept, the winner derived; per the M067 lesson, fusion must not discard a
  judged value — the folded identity carries the complete claim set of its
  halves with no loss.
- **D-02 Contradicting claims never mint a second keyed identity.** When the
  split machinery would mint a second identity whose identity key equals an
  existing identity purely to hold a conflicting vital-data claim (the
  motivating shape: a second, differing birth-year claim from another
  document), the claim attaches to the *existing* identity as a
  sources-disagree fact instead. The traced record (S01) identifies which
  seam carries this; a mint-time refusal is preferred, a finalize-time fold
  is allowed as the net. Both outcomes must be deterministic and pinned.
- **D-03 Attachment corroboration.** A birth-kind register row binds facts to
  a candidate identity only when the record corroborates the identity —
  matching birth date, matching place, or a parent cell resolving to the
  candidate's recorded parent identity. This is the same corroboration
  predicate family as M094-npahgt S01's death-row guard, generalized to BIRT
  rows; the predicate is consumed unchanged (never re-derived, D-07). A
  refused row binds no fact: the identity keeps an INV-03 note naming the
  refused-row provenance, and the row survives in the candidate ledger
  (nothing deleted, INV-03).
- **D-04 INV-02 boundary.** The fold is key-equality keyed — never
  similarity, edit distance or phonetic matching (INV-02's canonical rule:
  merging two real people is worse than leaving duplicates for a human).
  Same-named people with *different* identity keys keep splitting exactly as
  today; the death-data split machinery (M032) and the hollow-duplicate
  rejoin (M064) keep their contracts.
- **D-05 Memo discipline.** Any new `PersonGraph` mutation path this
  milestone introduces bumps `identity_version`/`topology_version` (or both)
  per the D085 discipline — `SearchQueue`'s resolve memo included — so no
  stale scope/lineage answer can be served mid-crawl.
- **D-06 Export guard.** The GEDCOM export gains a duplicate-stable-id
  assertion: two INDI records sharing one `_STID` in one export is a
  hard failure (test-failing condition), never a warning. It lands in the
  same slice as the fold, not before.
- **D-07 Dependency and integration.** queued behind M094-npahgt
  (`depends_on` includes it). M094's death-row corroboration predicate is a
  delivered seam; this milestone consumes its verdict shape unchanged and
  generalizes it — pinned by at least one integration test on the consuming
  side (S02) that the predicate's verdict feeds both death-row and birth-row
  attachment without divergence.

## Requirements

Every requirement must appear in exactly one implemented slice's coverage.

### Identity (IDN)
- **IDN-01**: One exported identity per stable id. The two motivating pairs
  export as one identity each; the family/edge unions (pair A's FAMS slot,
  pair B's FAMC+FAMS halves) and every note (identity-kept-distinct,
  sources-disagree) land on the single folded identity; per-pair negative
  tests pin that keyed-*different* same-named people still stay separate.
- **IDN-02**: A birth-kind register row attaches to a candidate identity only
  on corroboration (D-03). A refused row yields an INV-03 note on the
  candidate naming the row's provenance, keeps the row in the candidate
  ledger, and binds zero facts; the candidate's genuine row set is intact
  (count-invariance pinned between pre/post for unaffected rows).
- **IDN-03**: Artifact honesty — the operator same-name split review gains
  the two motivating pairs (with per-pair verdict placeholders for the
  operator) plus the contamination case cross-reference; the ledger records
  measured counts only: fold applications, refusals by reason,
  duplicate-stable-id pairs before/after (INV-05 counts-only text).

### Safety (SAFE)
- **SAFE-01**: INV-01..INV-05 battery green; the fold cannot run on
  keyed-different pairs; a fold cannot drop a source, a note, an edge or a
  judged verdict value (union-determinism pinned by a test per motivating
  pair). No change to `parsing.py` family-sheet semantics.
- **SAFE-02**: Zero live requests across the whole milestone; the S03
  verification replay runs through the existing cache-only replay path
  (`--on-miss abort` posture) and loud-skips where the gitignored operator
  cache/results are absent (fresh-clone convention: never a silent pass).

### UAT gate (operator-locked closeout contract, 2026-12-15)
- **UAT-01 goal solved**: over the final offline cached re-export, the
  anomaly scan's sections D and D2 are empty (each motivating pair exported
  once), and the contaminated candidate (@I112@) carries no foreign birth
  row in its evidence list.
- **UAT-02 no new anomaly**: the full scan re-run over the re-export, diffed
  section-by-section (A..H) against the pre-milestone baseline scan, keeps
  precisely its prior entries minus the intended ones — no new row in an
  untouched section, no new class; AND every GEDCOM diff byte beyond the
  intended fixes is accounted for line-by-line with a stated reason
  (unexplained drift counts as a new anomaly even when the scan has no class
  for it).
- **UAT-03 resolution duty**: any detected new anomaly is root-caused
  immediately and resolved before closeout — preferred: a fix inside this
  milestone followed by a clean UAT-01/UAT-02 re-run; only exception: a
  review-proven pre-existing-but-newly-visible finding (e.g. the fix removes
  an artifact that had masked older damage, or rows newly visible to the
  scan), ledgered with class + root cause + disposition and closed only with
  the operator's explicit acceptance. A UAT failure routes the milestone to
  rework, never closure. The S03 slice owns the baseline snapshot, the scan
  re-run, the diff audit and the ledger record; per-section counts
  (baseline vs final) land in the docs/open_tasks.md ledger entry.

## Technical constraints

- **Language/stack**: Python package `odessa_tool/`, pytest offline suite
  (~1s); no linter configured — match surrounding style; TDD, tests first.
- **Invariants INV-01..INV-05** — none may weaken; `odessa_tool/invariants.py`
  stays their canonical home. INV-05 counts-only text in every new artifact,
  report line and ledger entry.
- **Machinery to reuse, never reimplement**: the M067 parent-insensitive
  identity key and M056 stable-id contract; M064's hollow-duplicate rejoin
  path (precedent and, where applicable, the fold's mechanism); M065
  statement provenance; M094-npahgt S01's corroboration predicate (consumed
  unchanged); `graph.identity_version`/`topology_version` (D085);
  `scripts/reexport_cache_only.py` (the offline replay); the mechanical
  anomaly scan (the sections A..H contract).
- **Seam choice honesty (S01's traced record)**: the mint path that creates
  the second keyed identity is *not yet traced*; S01's first deliverable is
  the traced record naming the guard and its call path, and the fold
  implementation follows the trace — no design-guessing at implementation
  time.
- **Politeness**: no change to the session stack; no live traffic at any
  slice.

## Phases (slice shape)

1. **S01 — Traced record + fold**: trace the mint seam; implement the fold
   at the traced seam (mint-time refusal preferred, finalize net allowed),
   union-preserving with D085 version bumps; offline pinned batteries:
   pair A, pair B, negative keyed-different cases, judged-value
   preservation, golden pop sequences where the queue is touched.
2. **S02 — Birth-row attachment corroboration**: generalize the M094 S01
   predicate to BIRT rows; refusal notes + candidate ledger row; the
   contamination case pinned as a synthetic fixture; consuming-side
   integration test that the predicate's verdict feeds death-row and
   birth-row attachment without divergence (D-07).
3. **S03 — Artifacts + verification + ledger**: split-review additions,
   cached re-export, scan baseline snapshot + section diff, line-by-line
   GEDCOM diff audit, ledger entry; owner of the UAT gate evidence.

## Measured baseline (counts only)

- Scan section D: 2 stable ids duplicated across 4 graph ids (pairs A and B).
- Scan section D2: same shape restated (2 name+date+place clusters).
- Contamination case: 1 candidate (@I112@) carrying 2 foreign birth rows
  among its evidence list.
- Fold target: 0 exported duplicate stable ids; fold applications: 2 pairs
  (plus any same-class pairs the re-export surfaces during verification —
  each such case is itself a UAT-02/UAT-03 subject, never a silent fold).

## Out of Scope

- Family-composition semantics (the second follow-on milestone: household
  children routing, parent-node derivation from corroborated parent cells,
  parent-cell date-shape guards) — separate spec, separate milestone.
- M094-npahgt's death-row path (consumed unchanged; no re-touch).
- Date-precision residuals on the pinned review (the day-level birth/death
  precision loss and the conflicting death-year claim pair) — open-task
  ledger entries, not this milestone.
- Any search-ordering, blood-gate or certificate change (M093 contracts
  untouched besides the D085 version-bump obligations any mutation already
  carries).
