# Milestone Draft — Register-Relative Birth-Data Propagation

> **Status:** DRAFT (not yet planned via `gsd_plan_milestone`).
> **ID:** to be assigned by `gsd_milestone_generate_id` (next after M032).
> **Author:** agent investigation of a marriage in the groundtruth GEDCOM.
> **INV-05 note:** all names below are the synthetic test-fixture names
> (Weber / Steinmark / Rehberg). They stand in for a real same-named-sibling
> case found in the gitignored groundtruth GEDCOM; the real names are never
> written into tracked files.

## Title

Register-Relative Birth-Data Propagation: Stop Fusing Same-Named Register Siblings

## Observed bug

In the groundtruth GEDCOM, a marriage between a husband (b. 1892) and a wife
(b. 1891) — married 1914, a single FAM — is missing its child (b. 1925, d.
1925). The child is parked in a separate, husband-less FAM (`WIFE` + `CHIL`
only) instead of being a `CHIL` on the marriage FAM.

The rejection note on the child names the cause:

```
Not linked as parent-child to <husband>: already recorded as sibling between
these two people -- can't also be parent-child (pattern family_sheet_parent_child_fact,
source ...sheet.txt)
```

A **spurious sibling edge** already existed between the husband and the child,
created by a `register_sibling` candidate citing a *different* person of the
same name:

```
[sibling, this person is the sibling of <child>, pattern register_sibling]
source ...reg186.txt -- "<child surname>, <child given> 31 Dec 1883 ... Sterbweiderich ..."
```

That register row is a *different* person (b. 31 Dec 1883, a different parent
pair), legitimately a sibling of a *different* same-named person (b. 1887, the
same parents) — not the family-sheet husband (b. 1892) or the family-sheet
child (b. 1925).

## Root cause

`registers.py` emits the `register_sibling` `RelationCandidate` **without** the
sibling's own birth data, even though `_Row` carries it (`_Row.birth_year`,
`_Row.birth_place`):

```python
# registers.py, sibling loop (~line 1480)
result.candidates.append(RelationCandidate(
    raw_name=sibling_name,
    relation_type="sibling",
    role="subject-is-sibling",
    confidence=0.85,
    pattern_name="register_sibling",
    evidence_snippet=row.raw[:400],
    document_url=document_url,
))  # ← no birth_year / birth_place, although row.birth_year exists
```

`crawl.py`'s relatives loop then calls
`resolve_identity_suffix(given, surname, variant_table, None, None)` for the
sibling, which returns `None` (no birth data), so **every** same-named register
sibling resolves to the single default node. Confirmed in the data: the
groundtruth contains exactly **one** node for a name that the birth registers
carry many times with distinct birth years.

This is a direct INV-02 violation: name-only identity matching is fusing
distinct real people. The family-sheet paths already carry per-side birth data
(`extraction.py` `parent_child_facts` / `sibling_facts` set `*_birth_year` /
`*_birth_place`), so this is a **data-propagation gap specific to the register
path**, not a missing split signal.

Note the contrast with M032 ("Death-Data Identity Resolution"): M032 adds
*death data* as a *new* split signal in `resolve_identity_suffix`. This
milestone feeds the *existing birth-data* signal into register relatives — the
signal already works, it is just never supplied for register siblings.

## Vision

Propagate the register sibling row's own birth data into the `register_sibling`
`RelationCandidate`, so `resolve_identity_suffix` can split two same-named
register siblings apart exactly as it already does for family-sheet
parent/child and sibling facts. As a result, a register sibling (b. 1883) no
longer fuses onto a family-sheet child of the same name (b. 1925), the
spurious sibling edge disappears, and the legitimate parent-child edge from the
husband is no longer blocked.

## Success criteria

- `register_sibling` candidates carry the sibling row's `birth_year` /
  `birth_place`.
- Two same-named register siblings with distinct birth years resolve to two
  distinct `Person` nodes (INV-02 preserved).
- The observed case: the child (b. 1925) is linked as a `CHIL` in the marriage
  FAM, and the register sibling (b. 1883) is a separate node.
- No regression in the identity-split/rejoin, date-conflict-disposition,
  register, or invariant test batteries (`CONFLICTING_YEAR_GAP_THRESHOLD` stays
  18 — no threshold change).
- All fixtures use the synthetic name pool (INV-05).

## Slices

### S01 — Propagate register-sibling birth data into the candidate

**Risk:** low · **Depends:** []

- In `registers.py`, the sibling loop emits the `RelationCandidate` with
  `birth_year=row.birth_year, birth_place=row.birth_place`.
- Confirm `crawl.py`'s relatives loop needs no change (it already reads
  `candidate.birth_year` / `candidate.birth_place` and merges them — the
  family-sheet spouse path exercises the same code).
- Verify the sibling's row is the sibling's own row (it is:
  `_relationship_index` maps a parent-pair key to `(PersonKey, _Row)` where
  `_Row` is the sibling).

**After this:** a register sibling with a distinct birth year resolves to a
distinct node instead of the default same-named node.

### S02 — Regression tests

**Risk:** medium · **Depends:** [S01]

Two tests in `tests/test_register_sibling_birth_data.py` (already drafted,
synthetic fixtures, both fail on `main` and pass with S01's fix):

1. **Unit (`registers.py`):** `register_candidates` emits a `register_sibling`
   `RelationCandidate` whose `birth_year` / `birth_place` match the sibling row.

2. **Crawl-level (the regression guarantee):** a register "Maria Weber" (b.
   1883) and a family-sheet child "Maria" (b. 1925) must resolve to **two
   distinct Person nodes**, with the 1925 node still receiving its parent-child
   edge from the husband. This reproduces the exact observed symptom — pre-fix,
   one fused node with the note *"Not linked as parent-child to <husband>:
   already recorded as sibling between these two people"*.

**After this:** the full offline suite stays green, `test_inv_05_*` stays green,
and the two new tests fail on `main` (pre-fix) and pass on the branch.

## Out of scope / follow-ups

- **`register_spouse` birth data** — same omission, but the spouse's birth data
  is not on the child row (`_relationship_index` maps the spouse name to the
  *child's* row), so it needs a separate lookup of the spouse's own row.
  Deferred.
- **Subject-side fusion** — the register subject (b. 1887) still fuses onto the
  family-sheet husband (b. 1892) via the subject-resolution path (see the
  husband node's "Sources disagree on birth year" note). This milestone's
  sibling-side split is sufficient to fix the observed symptom, but the
  subject-side fusion is a distinct defect worth its own milestone. Deferred.
- **Death-data split signal** — already covered by M032; out of scope here.
