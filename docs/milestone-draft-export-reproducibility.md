# Milestone draft: export reproducibility, the red verdict gate, and derived-fact provenance

Draft implementation plan for `docs/open_tasks.md` section 118. Not scheduled.
No slice here has been designed against the code beyond the call sites named.
Counts, dates, verdicts, reason codes and field names only -- no subject,
person, place, URL or document text (INV-05).

## The thesis

The investigation started from "the last two milestones inflated the export
from ~180 to ~830 people" and ended somewhere else. The deciding edge is a
gen-3 ancestor parent-child link that the operator reviewed as **correct** on
2026-12-05, and it has been flipping on and off across **nine** runs since
2026-12-07 -- four flips among seven runs at identical parameters. Its presence
is worth 267 blood relatives and ~655 closure individuals. At `main` a clean
replay measures it present, and the flip's mechanism is pinned to one withhold;
what makes that withhold fire in one run and not another is not.

So the milestone is not "reduce the count". It is **"make the export
reproducible, then size it"**. Three things must be true before any count is
trusted:

1. The same commit and the same inputs produce the same export (S01).
2. The instrument used to accept changes measures the same graph the operator
   ships (S02).
3. The quality gate that is supposed to catch regressions is green (S03).

Everything else in section 118 is downstream of those.

## Invariant posture

- **INV-02**: no slice introduces edit distance, phonetic keys or similarity
  matching. S05 ranks *witnesses to a stated value*, never names.
- **INV-03**: every refusal keeps both people, their facts and an explanatory
  note. A fact that moves or is withheld leaves a note saying so -- 118.5's
  migrated death left none, which is half of why it took a diff to find.
- **INV-04** is untouched: no slice changes the soft budget.
- **INV-05**: every new fixture is synthetic and of the same shape as the real
  rows.
- Each behaviour-changing slice ships a **default-on** `CrawlConfig` field and a
  `--no-*` field rollback that restores the pre-slice behaviour exactly.

## S01 -- Make the gen-3 edge deterministic (the load-bearing slice)

**Problem.** A reviewed-correct ancestor edge was present in 4 of 9 runs and
absent in 5. Two runs at one older commit, differing only in cache state (32
live requests against 0), reproduce the flip: their logs diverge at line 67,
where `_resolve_mother_cell` rule 2 withholds the mother cell as the father's
own mother, which suppresses the parent-pair split, so the gen-3 couple never
attaches (section 118.1). At `main` a clean replay measures the edge present.

**T01 -- pin the trigger.** This is the whole slice until it is done. The
mechanism is known; what is not is why `graph.parents_of(father_id)` already
holds a person matching the mother cell in one run and not the other, when the
first 66 log lines are identical. Candidates, in order of cheapness:
  - log the state rule 2 reads (the father's recorded parents and the document
    that recorded each) in two runs from two cache states, and diff it;
  - cache warmth at run time deciding which documents a bounded
    `--max-docs-per-person` reaches first, and therefore which parent cells are
    seen before the identity is minted;
  - output-dir state other than the cache that the crawl reads.

The second is the one to take seriously: if per-person document selection is
order-dependent and order depends on cache state, then **every** run's graph
depends on its cache history, and the flip is a symptom of that, not a bug in
one predicate.

**T02 -- fix whatever T01 names.** Not designable before T01. If the cause is
order-dependent document selection, the fix is a deterministic selection order
(stable sort on a document key, not on arrival), and the acceptance test is two
runs from two different cache states producing the same graph.

**T03 -- an ordering-stability test.** A crawl-level test that runs the same
stub corpus twice with different arrival orders and asserts an identical
`PersonGraph`. The existing crawl-level harness (`tests/test_crawl_budget.py`
style: monkeypatch `discover_form` / `search_all_categories` /
`fetch_document`) already provides the shape; this adds a permuted-arrival
variant. This is the regression guard that should have caught the flip.

**Rollback.** T02 ships one, named once T01 is known.

## S02 -- Make the replay instrument measure the live graph

**Problem.** The replay's reach depends on the cache. The zero-miss replay
first recorded (802 documents, 189 closure individuals) no longer reproduces:
the same invocation now aborts on 144 search-query misses, and after one round
of `scripts/warm_cache_misses.py` it reaches 806 documents and exports 850
(section 118.2). A richer cache can move or break a replay rather than
stabilise it. Separately, a replay into a fresh dir reads no review-verdict
sidecar and seeds no recall subjects; with the sidecar copied in it aborts on a
cache miss. Section 116's entire acceptance methodology is this instrument.

**T01 -- pin the inputs in the recipe.** The replay must take the review-verdict
sidecar as an explicit input (a flag, not an accident of which directory it is
pointed at), and the documented recipe must warm the cache for the seeded
subjects, repeating until a round heals nothing, before the measuring run. A replay that silently seeds nothing because
a file is absent is the failure mode to remove.

**T02 -- an equivalence assertion.** The replay report already records
`cache_hits`, `live_requests`, `degraded`, `aborted`. Add the document count and
the blood census, and make the recipe compare them against the live export's own
run summary. A replay whose document count differs from the export it claims to
reproduce should say so loudly rather than produce a smaller graph quietly.

**T03 -- re-read section 116's acceptance numbers** against a corrected replay.
Not a code change. If the corrected replay reproduces them, say so in a 116
addendum; if it does not, the M094/M097 acceptance claims need restating. This
task is bookkeeping, and skipping it leaves a known-questionable measurement
standing as a contract.

**Ordering.** S02/T01 before S01/T01, because S01's reproduction work needs a
trustworthy instrument.

## S03 -- Attribute and clear the red verdict gate

**Problem.** `incorrect_reported=23` against a pinned ceiling of 22 on `main`.
The floor is green; only the ceiling is breached. The growth is exactly one
parent-child edge (14 + 9 sibling, against the baseline's 13 + 9).

**T01 -- attribute the +1.** Replay the 2026-12-17 pinning tree and diff its
`incorrects` list against the current one by stable key. The gate already emits
the name-free per-fact list for exactly this. Five of the current parent-child
incorrects share one stable key that is also the name pair in 118.5, which is a
lead, **not** a conclusion.

**T02 -- fix or re-pin, explicitly.** If the +1 is a real regression it is fixed
and the ceiling stays 22. If it is reviewed-sidecar drift -- the documented
reason for the 21 -> 22 re-pin -- the ceiling is raised with the same evidence
standard that re-pin used: the pinning tree itself must measure the new value.
**The ceiling is not raised to make a red test green.**

**Blocking note.** This gate is the only instrument that would catch a fact-level
regression from S01/S04/S05. It should be green, or knowingly re-pinned, before
those slices are measured.

## S04 -- Restore the infant death to its own identity, and never move a fact silently

**Problem.** A two-day infant death moved off the infant (b. 25 Feb 1871,
parents recorded) onto a same-named person born 1857, where it reads as a death
at age 13. No note on either identity. This regresses section 116 defect (b).

**T01 -- the attribution.** Find why the death-row corroboration predicate now
prefers the 1857 identity. A death dated two days after a recorded birth, on an
identity whose parents the same row names, should outrank a same-named identity
with no parents and a birth fourteen years earlier. The corroboration channels
(birthplace/origin cell, stated birth data, parent-cell identity) already exist
from M094/S01; this is a ranking question inside them, not a new channel.

**T02 -- the silence, which is the more general defect.** A fact that is
attributed away from the identity a prior export carried it on must leave a
note on **both** identities. Add a default-on export-time assertion that no
`DEAT`/`BIRT` moves between identities without a note, with a test that fails
when one does. Section 118.5 took a two-export diff to find; the note is what
makes it reviewable.

**Rollback.** `--no-death-attribution-rank` (default on) for T01. T02 is a
note-completeness guarantee, not a behaviour change.

## S05 -- Rank witnesses before counting them, and surface the refusals

**Problem.** The day-level birth tie-break resolves by plurality over source
*documents*: two volumes transcribing one parish register count as two
witnesses, and a derived family-sheet cell counts the same as a primary register
row. Separately, a `label-straddles-cut` refusal drops a primary row that would
have made the same vote 3-1 instead of 2-1.

**T01 -- refusal visibility (log-only, lands first).** Promote a once-per-run
register-refusal summary to INFO: reason code, document count and refused row
count per reason, name-free and URL-free. An operator currently cannot see that
a tie-break was decided on partial evidence. No flag needed.

**T02 -- witness ranking.** In front of the existing plurality vote:
  1. **Collapse restatements** -- two sources whose row text for this value is
     the same statement count as one witness. Reuse the source-scope notion
     `PersonGraph._family_parent_groups` already uses rather than inventing a
     second one.
  2. **Rank by source kind** -- a parsed register row outranks a derived
     family-sheet cell for a stated birth date. The kind is known at parse time
     from the format detector's classification; do not infer it from the URL.
  3. **Vote within the top rank only** -- plurality becomes the tie-break
     *inside* a rank.
  4. **The note always ships**, and names the ranking applied.
  Fail-open boundary, matching the existing guards: a witness whose kind the
  detector did not classify joins the top rank rather than being discarded.

**T03 -- measure the refusal set, then decide on the parser.** Run
`scripts/survey_register_refusals.py` against the warm cache and classify the
`label-straddles-cut` documents: how many have a column cut establishable from a
wider label window, how many genuinely do not. Widening the cut is only
justified by that measurement. Refusing stays correct where the columns are not
honestly separable.

**Rollback.** `--no-birth-date-source-ranking` (default on) for T02;
`--no-wide-label-column-cut` (default on) if T03 produces a parser change.
`--no-day-level-birth-tolerance` keeps its current meaning untouched.

## S06 -- Decide what a derived sibling fact is

**Problem.** Sibling edges between the gen-2 ancestor and three of the gen-3
couple's other children are operator-marked `incorrect` with the comment "not
part of the evidence text", while the parent-child edges from the same
attachment are marked `correct`. The sibling is a derivation from two children
sharing a parent pair, presented with the row evidence of a fact the row does
not state. The same pair also carries a later `correct` from the other anchor
the same day. That reads as an inconsistent sidecar, or as two different edges
sharing one verdict stable key (section 120.2); check the records behind the key
before asking the operator.

**T01 -- resolve the intent first, in conversation, not in code.** Decide
whether derived siblings should be facts at all. This is an operator decision
about what the review surface means, and nine reviewed-wrong entries in S03's
ceiling depend on it.

**T02 -- label or withdraw.** Either stop emitting derived siblings as
first-class facts with borrowed row evidence, or mark them as derived
(parent-pair-derived) so review judges them as derivations and the gate counts
them separately.

**Risk.** Changing this moves the gate's sibling count, so it must land after
S03 or be measured together with it.

## S07 (separate, optional) -- A degree bound for the blood exports

**Not a fix.** `--max-blood-degree` / `--max-blood-removal` bounding the three
blood exports only. Default unbounded, so today's output is unchanged. The bound
is an **export filter**: it must not touch the crawl, the blood-eligibility
gate, the kinship census or `_scope_summary.json`'s counts, and an excluded
person keeps their node, facts and source note in the full export (INV-03).

**Why last, and why possibly never.** The ~180 the operator has been treating
as the target is close to the edge-absent export (176 on 2026-12-17, section
118.1), so it may describe the flip rather than a reviewed preference. Sizing
the deliverable before S01 and S02 settle would bake that into a flag.

## Suggested order

1. **S02/T01-T02** -- a trustworthy replay instrument.
2. **S05/T01** -- refusal visibility (log-only, cheap, unblocks honest reading).
3. **S03** -- attribute and clear the red gate.
4. **S01** -- reproduce and fix the flip. The load-bearing slice; needs 1-3.
5. **S04** -- the migrated death and the no-silent-move guarantee.
6. **S05/T02-T03** -- witness ranking, then the parser decision.
7. **S06** -- after the operator decides what a derived sibling is.
8. **S02/T03** -- re-read section 116's numbers once the instrument is fixed.
9. **S07** -- only on operator request, and only after S01/S02.

## Verification plan

- Each slice: offline suite green, plus the INV battery and the golden
  walk/lineage goldens.
- Acceptance per slice: a corrected cache-only re-export (S02's recipe) of the
  pinned subject, comparing the blood census, the degree histogram, the family
  counts, the document count and the refusal summary against the pre-slice
  export. Misses are healed with `scripts/warm_cache_misses.py --delay 1.0`,
  never faster.
- S01 additionally requires **two runs from two different cache states** to
  agree -- that is the point of the slice.
- The verdict-ground-truth gate is raise-only and must be green or knowingly
  re-pinned before S01, S04 and S05 are measured.
- Every rollback flag gets a test proving it reproduces the pre-slice output on
  the same input.

## Open questions for the operator

1. **S06.** What should a derived sibling be? The sidecar carries both
   `incorrect` ("not part of the evidence text") and `correct` for what looks
   like the same pair on the same day. Once section 120.2's key check says
   whether that is one edge or two, the intent needs stating before anything is
   built.
2. **S03/T02.** If the +1 turns out to be sidecar drift rather than a
   regression, is re-pinning 22 -> 23 acceptable on the same evidence standard
   the 21 -> 22 re-pin used?
3. **S07.** Is ~180 an actual preference, or the size of the edge-absent export
   (section 118.1)?
4. **S05/T02.** Is "primary register row outranks derived family-sheet cell" the
   right and only rank for a stated birth date, or do the other formats need
   placing too?
