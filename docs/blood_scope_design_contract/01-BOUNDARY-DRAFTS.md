# 01-BOUNDARY-DRAFTS -- boundary language drafted for S04

Six drafts. Each is text for a file this phase does not edit; S04 lands it
verbatim or amends it here first, so `01-SPEC.md` stays the only contract.
Every draft is counts, class names, flag spellings and repository paths only
(INV-05): none quotes a person, a place, a document URL, a contact string or a
query body.

## 1. AGENTS.md -- the eligibility-restriction paragraph (draft)

Draft, not landed here. To be inserted in the Architecture section beside the
existing "Ordering/eligibility boundary (maintenance rule)" paragraph, in that
paragraph's voice.

> The blood-eligibility gate is an eligibility *restriction*, the mirror image
> of the documented ancestors-first expansion: `--strategy` changes who is
> searched first (and, for ancestors-first, who is eligible at all), while the
> gate removes candidates from every strategy alike. It is the third bound
> beside `max_tree_search_depth` (relationship hops) and `max_generations`
> (signed parent-child distance): those two say how far the walk goes, the gate
> says who may be searched at all. It ships default-on, and
> `--no-blood-eligibility-gate` is the field rollback that restores the pre-gate
> traversal exactly (an ungated run differs from pre-gate code only by the
> counts-only `_scope_summary.json`). The ring is the kinship machinery's own
> classification -- the subject, every degree-bearing blood relative, the blood
> relatives' recorded spouses and those spouses' recorded parents -- so no
> similarity matching is involved (INV-02). An out-of-scope person a fetched row
> names keeps a node, that row's facts and one source note, and never a search
> slot (INV-03). The certificate attests the gate state, so a gate-off
> certificate cannot satisfy the gated contract. No strategy branch may bypass
> the gate, and `search_order.py` still imports no crawl: the predicate is
> injected.

## 2. README -- the certificate-scope statement (draft)

Draft, not landed here. To be inserted in the "The pinned certificate"
subsection of "Replay-cache verification: record, warm, replay".

> The certificate is bound to the gated traversal shape. Its report carries
> `gate_scope` and the four scope counts (`scope_blood`, `scope_affinal`,
> `scope_in_law_parents`, `scope_total`) read from the run's own
> `_scope_summary.json`, so the certificate states which traversal it certifies
> and how large the searched ring was. A replay run with the gate off records
> `gate_scope` `full` and is a different traversal: it can be green and still
> cannot satisfy the gated contract. Re-cutting the certificate after an engine
> change is the documented re-drift of this protocol, not a regression; the
> pinned report path stays
> `odessa_results/M092_certificate/replay_report.json`.

## 3. README -- the rollback flag row (draft)

Draft, not landed here. One row in the Key options table, in that table's
existing style.

| option | default | meaning |
| --- | --- | --- |
| `--no-blood-eligibility-gate` | gate on | Restores the pre-gate traversal: every marriage-reachable person is searched again, i.e. the full-closure shape. Use it for a deliberate full-closure run, not an ordinary one; the gated ring measured 467 people against 3,714 searched at full traversal (an 8.0x request reduction), which is why the gated posture is the default. |

## 4. The ledger record template (draft)

Draft, not landed here. To be appended to the milestone's measured-record
section in `docs/open_tasks.md`, in the ledger's own counts-only style.

| field | value |
| --- | --- |
| `gate_scope` | `gated`, `gated-override` or `full` |
| scope blood | count |
| scope affinal | count |
| `scope_in_law_parents` | count |
| scope total | count |
| ancestors recovered | "8 of 8" |
| fallback searches | count |
| byproduct notes | count |
| replay cache hits | count |
| replay misses | count |
| replay live requests | count |
| exit code | count |
| certificate path | `odessa_results/M092_certificate/replay_report.json` |

Every cell is a count or a class name; the pinned review subject is never
named, and the certificate path is the repository-relative path every operator
report already uses. The record is counts only, in the ledger's existing table
style.

## 5. The non-goal statement (D-06)

Draft, not landed here. To be recorded with the milestone's non-goals.

> The full-closure cache warm is a deliberately unscheduled non-goal. It is of
> order 2x10^5 live POSTs against the site, reachable only by turning the gate
> off, and no phase of this milestone schedules it. The gate exists to make the
> certificate economically reachable; warming the closure it excludes would
> undo that argument rather than complete it.

## 6. INV-05 check on these drafts

Draft, not landed here -- this section is the check itself. The drafts above
carry flag spellings, repository paths, class names, enum values and counts
only. They quote no document URL, contact string, person name, place name or
query body, and they name no operator file. S04 re-runs the repository's
personal-data scanner (`scripts/scan_personal_data.py --tree`, plus the
generated exact-name gate when the operator watchlist is present) against the
landed text before committing, and treats a hit as a blocker rather than as a
false positive to suppress. Because the drafts are committed as drafts, the
check that matters most is the one on the landed files; this section records
the rule for that check.
