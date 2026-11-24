# Tracked synthetic verdict-ground-truth corpora

This directory holds **synthetic** review corpora and their verdicts sidecars
so the verdict-ground-truth gate can run in any checkout — no operator
corpus, no warm `.odessa_cache`, no network.  It exists because the
operator's reviewed corpus lives under the gitignored `odessa_results/`, so
without it the gate's floor contract could only ever execute on the machine
that holds that corpus (MEM079).

INV-05: every name here is drawn from the committed synthetic pool
(`scripts/scan_personal_data.py`: the standing `Mustermann` family and the
pooled fixture surname/given names), and URLs use `example.invalid`.  No real
personal data appears in this tree.

## Layout

```
baseline/
  corpus.json                                    # name-free manifest
  Mustermann_Synthetic_review.json               # original export (verdict source)
  Mustermann_Synthetic_review_verdicts.jsonl     # reviewer verdicts sidecar
  Mustermann_Synthetic_replayed_review.json      # what a replay writes
fusion_drop/
  corpus.json                                    # name-free manifest
  Mustermann_SyntheticFusion_review.json         # original export (verdict source)
  Mustermann_SyntheticFusion_review_verdicts.jsonl
  Mustermann_SyntheticFusion_replayed_review.json
```

`corpus.json` names the two export files and carries a name-free `corpus_id`.
The driver (`scripts/verdict_ground_truth_gate.py --tracked-corpus <dir>`)
loads the original index and the replayed index through the *same*
`load_gate_inputs` + `evaluate_gate` path the operator gate uses, then prints
one name-free line:

```
ground-truth corpus <id>: correct_total=4 found=4 lost=0 fields=none
```

It exits non-zero when a correct-marked (judged) fact is missing from the
replayed export.  `fields=` breaks a loss down by the lost fact's field
(`birth_year`, `death_year`, `marriage_year`, `relationship/<type>`), never
by name or value.

## `baseline/` — the green floor

Three synthetic `Mustermann` people whose replay keeps every judged fact:
floor green, `fields=none`.  It pins that a faithful replay is not red, so
a red run means a lost judged value, not a broken gate.

## `fusion_drop/` — the guarded fusion shape (M067/S02 T01)

The exact regression shape M067 exists to repair, now guarded.  Two
same-named men — `Emil Mustermann`, both born 1880 in the same place — were
kept apart before the parent-insensitive identity key **only** by their
recorded parent columns (`Bernhard Tannberg + Rosina Rehberg` vs `Bernhard
Tannberg + Magdalene Kessler`).  Their stated birth data agrees, so the
birth/death-only identity key alone would put both mentions on one node —
but their death years disagree (1950 vs 1919), and the unguarded merge kept
the first value and dropped the younger side's judged death year (S01's
red before-state, `lost=1 fields=death_year=1`).

S02's conflict guard refuses that merge: a parent-insensitive merge is
permitted only when the pair states no different value for a disambiguating
vital (birth year/place, death year/place, sex).  The replayed index
therefore keeps **two** `Emil` identities, each with its own death year, so
every judged fact is found:

```
ground-truth corpus synthetic-mustermann-fusion-drop-v1: correct_total=5 found=5 lost=0 fields=none
```

`tests/test_verdict_ground_truth_gate_synthetic.py` pins this state two ways:
the gate reports it green, and the production identity seam
(`resolve_identity_suffix` → `resolve_child_identity_suffix_for_parent_conflict`
→ `get_or_create_person` → `merge_person_attrs`) is driven over the tracked
original export and shown to keep the pair split with both death years.  The
corpus is the always-on proof that the guard does not give the fusion loss
back.

## Why the replayed export is a tracked file

A real cache-only replay needs the operator's warm cache, which a fresh
clone does not have.  The tracked replayed index is the *shape* the replayed
export must have; the synthetic driver compares against it directly, so the
gate's comparison logic is exercised without a crawl.  Both replayed files
use shifted person/fact ids on purpose: matching therefore rides the
cross-cycle `stable_key` tier, not the fact-id fallback.
