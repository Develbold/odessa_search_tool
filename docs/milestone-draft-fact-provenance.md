# Milestone Draft — Fact-Level Statement Provenance

> **Status:** DRAFT (not yet planned via `gsd_plan_milestone`).
> **ID:** to be assigned by `gsd_milestone_generate_id`.
> **Author:** F1/F2 measurement closeout (docs/open_tasks.md section 55).
> **INV-05 note:** no names appear below; every figure is a count from the
> name-free instruments (`scripts/non_bessarabian_yield_census.py`,
> `scripts/non_bessarabian_coverage.py`).

## Title

Fact-Level Statement Provenance: Every Statement Kept, the Winner Derived

## Why this exists (the measurements that force it)

The two instruments measured two different facts about the current model.

**F1 (parser yield, 2026-11-19).** Three registered parsers attribute 14,135
(person, document) pairs and 35,659 person facts on the stored corpus (EWZ
13,040 / 33,407; GEDLIST 1,095 / 2,252; CEM 0). Every export citation of an
EWZ or GEDLIST document is parser-attributable (`export_only = 0`), so the
prose path is not polluting those sets. Refusals: EWZ 7/130, GEDLIST 4/16.

**F2 (targeted replay, 2026-11-19).** Searching the 53 blood relatives the
parsers can attribute (31 distinct search identities) cost 133 live requests
and raised covered records 8 -> 12; one stable blood pair converted of 57.
The cause is not retrieval: **66 of 81** blood pairs had the document parsed
for that exact person, 15 only for someone else, **0 never parsed**. The
export keeps one provenance pointer per vital field, first-cited wins:
2.13 provenance rows per person (max 6); 54 statements lost the merge, 23
restated a value already present, 2 persons carried no fact rows.

**The asymmetry.** Scalar vital facts keep only the winning statement.
Relationships do not: `graph.add_relationship` keys evidence on
`(document_url, pattern_name)`, so every document's edge evidence persists.
Vital-fact parsers are therefore invisible above roughly one citation per
field; relationship parsers are fully measurable today.

## Decisions taken with the operator

1. **Statements only, scalars derived.** `Person.statements` is the one
   source of truth for values. A per-field **winner pointer** (statement id,
   metadata only -- it stores no value) selects which statement supplies the
   scalar. Every existing override path becomes "append a statement, point at
   it", so behaviour is provably unchanged while the value exists once.
2. **Review export v2 keeps `facts`** (derived winners, same shape and
   meaning) and **adds `statements`**. Existing readers keep working.
3. **Queue order:** M063 -> M-PROV -> M064 -> M055 -> M062. M-PROV rewrites
   identity merge/split, which is M064's ground; M064 therefore comes after.
4. **Statement grain:** one statement per `(field, value, document_url)`, with
   the document's matched rows collected as an evidence tuple.  Re-reads and
   within-document duplicate rows collapse; within-document conflicts do not.
5. **CSV shape:** the people CSV is widened, not split -- per-field
   `<field>_sources` columns appended at the end, a JSON array per cell, no
   evidence text (the review export and GEDCOM carry it).

## Conversion surface (measured)

- 8 assignment sites, all inside `graph.py` (~1808, 1868, 1933, 1957, 3345,
  3387, 4128): merge, explicit override, identity merge, identity split.
- 32 `merge_person_attrs` call sites, all in `crawl.py`.
- 262 field readers in `odessa_tool/`.
- The identity merge/split pair is the high-risk mechanism: a rejoin must move
  statements and re-derive; a split must partition them.

## Slices

### S01 -- Statement store and derived scalars

- `models.py`: `FactStatement(field, value, document_url, evidence:
  tuple[FactSource, ...], statement_id, stable_id)` -- reusing the existing
  `(document_url, evidence_text, note)` `FactSource` payload rather than
  inventing a second evidence vocabulary; `Person.statements`;
  `Person.winner: dict[field, statement_id]`; derived, memoized read
  properties with invalidation on a single `_append_statement` funnel.
- `graph.py`: append in `merge_person_attrs`; convert the 8 assignment sites;
  identity merge moves statements, identity split partitions them.
- Dedup rule: one statement per `(field, value, document_url)`; that
  document's matching rows collapse into the `evidence` tuple (deduped on
  `(evidence_text, note)`), so re-reading a document appends nothing.  A
  second document restating the same value is a **new statement** (F2's 23
  restatements are exactly this case); two values from one document stay two
  statements, so a within-document conflict cannot be lost.
- **Demo:** the same crawl produces byte-identical default exports, and a
  person's statement list shows every document that stated each field.
- **Risk:** stale memoization is a class of bug the direct-attribute model
  cannot have; mitigated by one mutation funnel plus read-after-append tests
  for all four mechanisms.

### S02 -- Review export v2

- `review_export.py`: `schema_version: 2`; `facts` unchanged (derived
  winners); `statements` additive per person.
- `review_harness.py`: read v1 (no statements) and v2.
- **Demo:** a v1 corpus loads unchanged; a v2 corpus round-trips; the output
  stays name-free.

### S03 -- GEDCOM multi-SOUR and the statement sidecar

- `gedcom_export.py`: one fact with N `SOUR` citations (GEDCOM's native
  model), winner value unchanged.
- `csv_export.py`: the people CSV is **widened** -- per-field
  `<field>_sources` columns appended at the end (no existing column moves),
  each cell a JSON array `[{"url": ..., "value": ..., "winner": true}, ...]`
  in statement order.  Evidence text is deliberately omitted (the review
  export and GEDCOM carry it); the README output table and the known
  limitations say so.  Name-based readers are unaffected; positional readers
  are not supported.
- `scripts/validate_gedcom.py`: passes; goldens updated once, deliberately.

### S04 -- Review explorer

- Per-statement list in the open-facts tab; conflicting values flagged with
  their documents.

### S05 -- Benchmarks, requirements, docs

- `scripts/non_bessarabian_coverage.py`: statement mode; `covered` stays
  winner-based by default so historical numbers stay comparable.
- New requirement: *every stated fact is reviewable with its own document*.
- docs section 55 addendum; README.

## Consequences for the other milestones

- **M063 (in flight):** withholds must suppress the **statement**, not only
  the winner assignment, or a withheld contaminated value reappears in the
  list after S01. Optional oracle: a fact on a person whose row does not
  state it is a contamination signal (the census already computes the pair).
- **M064:** rejoin/mint logic is written against statements (move/partition);
  "source-less mint" becomes decidable (no statements at all).
- **M055:** every subject vital fact goes through `_append_statement`; the
  yield census must count parent-child and marriage facts (they already exist
  in `NonBessarabianResult`); acceptance stays edge-level coverage + yield +
  refusal histogram on a dated corpus shape, with a real-corpus review above
  ~10 % refusals (GEDLIST precedent: 25 %).
- **M062:** emigration remarks become statements (year, destination,
  document), row-scoped to the child whose row carries them; no edge from a
  remark.

## Cross-cutting

- The M053 planning census (551 records / 34 covered) is retired as a target;
  every baseline carries its date and corpus shape.
- README flag table gains `--search-subject` (currently prose-only).
- Operability requirement: each parser milestone reports coverage + yield +
  refusals on one stated corpus shape.
- No further search-shape experiments until S01 lands.

## Verification contract

- S01: full offline suite green; default exports byte-identical; new battery
  for the four mutation mechanisms and the dedup rule.
- S02: v1/v2 harness round-trip; name-free pins.
- S03: `validate_gedcom.py`; SOUR count per fact; CSV pins for a field with
  three statements (winner flagged, order stable), a place containing a comma
  and a quote, and `measure_person_identity.py` still reading the widened
  file; the widened CSV's winner entries must equal the review export's
  `facts` (no drift between the two output surfaces).
- S05: the F1/F2 figures re-derived in both modes on the same corpus.

## Non-goals

- No identity-matching change (INV-02 untouched: statements record what a
  document said, they never merge names).
- No change to the winning-value policy (first-cited stays the policy, now
  expressed as a pointer).
- No new parser in this milestone.
