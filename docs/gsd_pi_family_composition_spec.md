# Household-Children Routing and Note-Only Parent Derivation — milestone specification (gsd-pi)

Self-contained implementation brief for the second follow-on milestone behind
M095-mc226u (itself behind M094-npahgt) in the odessa_search_tool. Written
2026-12-15, fed to the gsd-pi CLI in this repository checkout (the checkout is
the gsd project directory). Counts, node ids, stable-id prefixes and scan
class names only — this file carries no real personal data (INV-05); persons
and families referenced by exported node id, and by pointers to the gitignored
operator review artifacts.

## How to use this file

```bash
# 0. Snapshot + dependency check (instant, no LLM)
gsd headless query            # M094-npahgt and M095-mc226u must exist and precede

# 1. Create the milestone (create + plan only — NO --auto); long creates need
#    --timeout 0. Capture the event stream: the creation parks on a
#    depth-verification consent gate (see the gating note below).
gsd headless --output-format json --timeout 0 \
    --context docs/gsd_pi_family_composition_spec.md new-milestone

# 2. Gating note (observed on M095-mc226u, the predecessor): the planner
#    persists the milestone record, roadmap artifact and requirements, then
#    parks (exit 10) on a depth-verification consent gate named
#    depth_verification_<milestoneId>. No headless session auto-answers it.
#    The interactive path (/gsd) confirms and writes two write_gate_state
#    rows (approval_verified/depth_verification_<id>, depth_verified/<id>,
#    writer=host) — mirroring the M093/M095 precedent — and consumes the
#    discussion_handoffs row. After confirmation the milestone is complete;
#    do NOT chain --auto (execution stays in queue order).

# 3. Verify (cheap, no LLM)
gsd headless query
```

## What

The tool crawls the operator corpus for a pinned subject and exports a family
graph. The operator's mechanical anomaly scan over the gate-scoped export of
the pinned review subject (operator results directory, gitignored; report
`blood_relatives_anomaly_report.txt`) identifies two family-composition
defect classes this milestone fixes:

1. **Household children exported as the union's children (scan classes B/F).**
   A family sheet's children block mixes two populations: children of the
   union itself and household continuation children descended from a spouse's
   prior line. Today the whole block exports as children of the union, under
   the union's family surname — while the fact layer states only mother-side
   facts for the continuation children, and their own columnar evidence rows
   carry a contradicting surname (scan section F: a union married 1939 with
   five children born 1927–1938 whose rows continue under the wife's first
   marriage surname; plus one same-surname child born before the marriage
   whose identity is separately corroborated and whose grouping is merely
   un-annotated). Consequences: wrong surname exports, structurally asserted
   paternity the fact layer never asserted, and a Gramps import that
   fabricates a family narrative.
2. **Parents visible only in note prose (scan class E).** Three export
   families are single-parent structures whose child-fact rows name the other
   parent's cell — one husband-only family whose seven children's rows name
   several different mother cells plus a marriage-row widow marker; one
   husband-only family whose mother cell carries an implausible cell date (a
   woman bearing children across 1903–1910 with a cell reading Nov 1977); and
   one wife-only family whose children's rows state two different father
   cells. No INDI records exist for any named parent — grep-verified — so a
   genealogy import shows father-only or wife-only families with the other
   parent buried in NOTE text.

## Binding design decisions (locked by the operator, 2026-12-15)

- **D-01 Household routing rule.** The child's own evidence row is the
  discriminator: a child whose row surname column contradicts the union's
  family surname is a household-continuation child — it exports under its row
  surname, attaches to the mother only (single-parent family, exactly matching
  the fact layer's own mother-only assertions), and the paternity edge is
  withheld with an INV-03/candidate-ledger note. A child whose row surname
  agrees with the union's surname stays a child of the union even when born
  before the recorded marriage (the motivating same-surname case: pre-marriage
  birth, own corroborated identity), gaining only an annotation note. No
  adoption edges and no inferred paternity facts are ever invented.
- **D-02 Parent-node derivation.** Mint the parent INDI and the spouse edge
  for corroborated parent cells in single-parent export families: a full
  given+family cell name corroborated by at least one child row, or a
  marriage-row widow marker (`W. <name> nee <surname>`), or a family-sheet
  parent row. Default-on with a rollback flag following the blood-gate
  pattern: `--no-parent-node-derivation` (spelling finalized at S02 planning
  if a conflicting CLI name exists). Each derived parent carries its row
  provenance note; child rows derive the parent-child edge on the same
  corroboration. Distinct father cells inside one wife-only family derive as
  distinct identities — never merged (INV-02: name-keyed, no similarity).
- **D-03 Cell-shape guard.** A parent cell that cannot be the parent's own
  birth (the motivating Nov 1977 shape on a woman bearing children five
  decades earlier) never structures into a BIRT/DEAT fact: the implausible
  cell stays a prose note on whoever it names, and the parent identity mints
  without a structured vital fact from that cell. The guard is a
  date-plausibility check against the children's recorded birth years, not a
  name-similarity heuristic.
- **D-04 Memo discipline.** Both slices mutate the `PersonGraph`: every new
  mutation path bumps `identity_version`/`topology_version` (or both) per the
  D085 discipline — `SearchQueue`'s resolve memo included.
- **D-05 Guard interactions preserved.** The M081 grandmother gate and the
  row-provenance guards apply unchanged to derivation: every parent-cell
  class the grandmother gate refused keeps refusing (a dedicated interaction
  battery pins this — grandmother-artifact cells never mint a parent node or
  an edge, and note-only refusal wording is preserved).
- **D-06 Dependency and integration.** queued behind M095-mc226u
  (`depends_on` includes it): the parent-mint must run after the stable-id
  fold so a derived parent never mints into an identity that a queued fold
  would later union. The routing fix consumes the candidate ledger's
  fact-layer shape (mother-only facts) unchanged — it re-aligns the
  structural layer to evidence that already exists, never the reverse.

## Requirements

Every requirement must appear in exactly one implemented slice's coverage.

### Family structure (FAM)
- **FAM-01**: Household-children routing per D-01. The motivating
  continuation family exports its contradicting-surname children under their
  row surname, attached to the mother only, paternity withheld with notes;
  its same-surname pre-marriage child stays a union child with the
  annotation note. Byte-pinned per motivating family (@F19@, @F12@).
- **FAM-02**: Parent-node derivation per D-02, default-on with the rollback
  flag; the motivating husband-only family (@F23@) derives each named mother
  as a distinct INDI with spouse + child edges and row-provenance notes; the
  wife-only family (@F22@) derives its two named fathers as distinct INDI
  records, never merged; the husband-only family (@F21@) derives its mother
  without any structured vital fact from the implausible cell (D-03).
- **FAM-03**: The cell-shape guard (D-03) as a reusable predicate with pinned
  positive/negative cases (impoverished cell shapes: bare years, dotted
  abbreviations, digit-bearing fragments — the existing non-name-cell
  predicates keep their contracts and refuse as today).

### Safety (SAFE)
- **SAFE-01**: INV-01..INV-05 battery green; the grandmother gate
  (M081) and row-provenance guard interaction battery (D-05); derivation
  refuses non-name and ambiguous cells exactly as today (count-invariance
  pinned); a fold/mint never deletes a row, a fact or a note.
- **SAFE-02**: Zero live requests across the whole milestone; the
  verification replay runs through the existing cache-only replay path
  (`--on-miss abort` posture), loud-skipping where the gitignored operator
  cache/results are absent.

### UAT gate (operator-locked closeout contract, 2026-12-15)
- **UAT-01 goal solved**: over the final offline cached re-export, the
  anomaly scan's section E is empty (every named parent carries an INDI and
  its edges), and section B/F's union-family entries are reduced to the
  annotated same-surname case only; each motivating family's exported shape
  matches D-01/D-02 byte-pinned.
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
  an artifact that had masked older damage), ledgered with class + root cause
  + disposition and closed only with the operator's explicit acceptance. A
  UAT failure routes the milestone to rework, never closure. The verification
  slice owns the baseline snapshot, the scan re-run, the diff audit and the
  ledger record; per-section counts (baseline vs final) land in the
  docs/open_tasks.md ledger entry.

## Technical constraints

- **Language/stack**: Python package `odessa_tool/`, pytest offline suite
  (~1s); no linter configured — match surrounding style; TDD, tests first.
- **Invariants INV-01..INV-05** — none may weaken; `odessa_tool/invariants.py`
  stays their canonical home. INV-05 counts-only text in every new artifact,
  report line and ledger entry.
- **Machinery to reuse, never reimplement**: the M081 grandmother gate and
  the existing refuse-non-name-cell predicates; M076's parent-cell
  re-derivation precedent (the derivation's sibling, for the child-side
  derivation of parent facts); M036's register parent derivation; M065
  statement provenance (notes carry per-row evidence); `graph.identity_version`
  /`topology_version` (D085); `scripts/reexport_cache_only.py` (the offline
  replay); the mechanical anomaly scan (sections A..H contract).
- **Motivating shapes live in the operator review artifacts** (gitignored):
  the anomaly review file in the operator results directory (findings 5 and
  6; referenced by the scan's section classes in this brief) and the scan
  report. Fixtures in the test batteries are synthetic shapes of the same
  structure — never real rows (INV-05, test conventions).
- **Politeness**: no change to the session stack; no live traffic at any
  slice.

## Phases (slice shape)

1. **S01 — Household routing**: the D-01 rule in the family-sheet/register
   composition path; D085 bumps; offline pinned synthetic fixtures per
   motivating family + the annotated-same-surname negative (no change where
   surnames agree); golden export shapes byte-pinned.
2. **S02 — Parent-node derivation + cell-shape guard**: the D-02 mint with
   the rollback flag; the D-03 guard predicate; D085 bumps; the grandmother
   gate interaction battery (D-05); per-cell provenance notes byte-pinned.
3. **S03 — Verification + ledger**: cached re-export, scan baseline snapshot
   + section diff (A..H), line-by-line GEDCOM diff audit, ledger entry, and
   the README/CLAUDE flag rows; owner of the UAT gate evidence.

## Measured baseline (counts only)

- Scan section B: 5 union-child entries born before the recorded marriage,
  of which 4 are sibling rows of one 1939 union and 1 a separate 1929 union
  case that is the annotated-same-surname remainder.
- Scan section F: the same shapes restated by exported vs row surname
  (one 1929 union child + 4 continuation children of the 1939 union).
- Scan section E: 3 single-parent export families (@F21@ 2 children,
  @F23@ 7, @F20@ 2 — @F20@'s class is consumed by M094's infant fold and is
  expected to be gone from this milestone's baseline once M094 executes; the
  baseline snapshot is taken at this milestone's own re-export, against
  whatever M094's closeout left).
- Derivation target: every named-but-nodeless parent cell in the motivating
  families carries a derived INDI; expected new INDI records per the
  motivating families: the @F23@ mother set (several distinct identities),
  @F21@/@F23@ shared mother cells unify by identity key where the cell text
  agrees, @F22@'s father pair (2 distinct identities).

## Out of Scope

- The identity fold and birth-row attachment corroboration (M095-mc226u's
  contract; consumed, not re-implemented).
- M094-npahgt's death-attribution path (consumed unchanged).
- Date-precision residuals on the pinned review (day-level precision loss and
  the conflicting death-year claim pair) — open-task ledger entries.
- Any search-ordering, blood-gate or certificate change (M093 contracts
  untouched besides the D085 version-bump obligations any mutation carries).
- Grandmother-gate semantics changes (the M081 gate's refusals are the
  preserved baseline; this milestone only pins them against the new
  derivation).
