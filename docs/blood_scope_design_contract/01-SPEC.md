# 01-SPEC — Blood-scoped traversal eligibility: the design contract

This is the consolidated design contract for the blood-affinal eligibility
gate. It binds the gate's implementation (Phase 2, slice S02) and the
certificate re-scope (Phase 3, slice S03): the implementer writes the
`eligible` predicate and the queue contract against sections 2, 3 and 4, and
the certificate's contract test reads its scope definition from sections 2
and 8. No engine source is touched by this slice; the deliverable is the
written contract plus the boundary drafts.

Every statement here carries counts and class names only. The crawl's subject
is written as "the pinned review subject"; no person, place, URL, query body
or document text appears in this file or in the boundary drafts (INV-05).

## 1. Purpose

The crawl currently searches a marriage-reachable closure. For the pinned
review subject that closure measured 3,714 searched people, 179,351 requests
and a 100,049-entry miss inventory that was still budget-truncated, against a
graph of 45,892 people — approximately the whole site corpus. The gate exists
to cut the searched set down to the people a genealogical answer actually
needs, without losing any blood ancestor.

The measured target is the scope ring of section 2: 467 people in scope (322
blood including the subject, 69 affinal spouses, 76 in-law parents). At the
measured 48 POSTs per person the gated traversal is roughly 22,416 requests
against the measured full traversal — an 8.0x reduction — and the ancestor
recall pre-check covered 8 of 8 ancestors through in-scope searches alone with
0 at-risk citing documents.

The gate's goal, stated as a property rather than a number: every person the
walk searches is either the subject, a blood relative, a blood relative's
spouse, or a parent of such a spouse; every blood ancestor reachable under the
existing bounds stays reachable through in-scope searches; and every
out-of-scope person who turns up in a fetched row is still recorded as a node
with that row's facts and a note naming the source document. The person is
never dropped. The search slot is.

What this preserves is the project's invariant set, not merely its request
counter. INV-02 (name-only identity matching) is untouched: the gate never
compares names by similarity, and the same-name ambiguity the ring cannot
resolve is the accepted residual of D-07, not a licence to guess. INV-03 (a
failed check rejects the edge, never the person) keeps its shape at graph
level: exclusion removes a search tier, never a node. INV-04 (the request
budget is deliberately soft) is untouched; the fallback's cap of section 7 is
a separate explicit bound on the same counter, checked before each further
enqueue so the soft-budget policy still wins. INV-05 is the reason this
document is written in counts and class names.

The gate is a documents-only change here. Nothing in this file authorizes a
code edit in this slice; the Phase-2 test obligations named throughout are the
contract the next slice implements red-first.

## 2. The scope ring

The searched set — the ring — is exactly three components over the finished
crawl's recorded edges, evaluated relative to the run's root person.

The blood component `B` is every Person whose `kinship.kinship_of(graph,
root_id)` entry has `Kinship.degree is not None`. That classification includes
the root itself as degree 0; it is the same classification the existing blood
exports consume through `gedcom_export.gedcom_blood_relatives_ids` and
`kinship.kinship_dot_member_ids`, so the gate reuses the machinery rather than
reimplementing it. The classification's own horizon is the cap; raising that
horizon is the separate KIN-01 change and is out of scope here, so the ring
uses the classification exactly as it stands today.

The affinal component `A` is every Person whose `Kinship.affinal` is true.
`affinal` is defined by the classification as a person with no blood path who
is the spouse of someone who has one — exactly one recorded spouse step from a
blood person. The spouse step is read through the same recorded spouse edges
that `graph.spouses_of` exposes and that the classification itself walks.

The in-law-parent component `L` is every parent `p` of an affinal person `c`
where `p` is neither blood nor affinal. For each affinal `c` the contract reads
`c`'s parents through `graph.parents_of(c)` — every recorded parent-child edge
whose child is `c`, with no other filter. Both of `c`'s recorded parents
qualify; that is why the measured in-law-parent count (76) is larger than the
affinal count (69). The walk stops there: the sibling or child of an affinal
person is byproduct class (section 6), and the affinal person's parent's other
spouse (a stepparent of the affinal person) is not in the ring.

The three components are disjoint by construction, so the counts add. `B` and
`A` cannot overlap because `affinal` is defined as "no blood path". `L`
excludes blood and affinal members explicitly, so an affinal person who is
also somebody else's in-law parent is counted once, under `A`. The measured
shape the design must be able to reproduce is therefore 467 = 322 + 69 + 76.

The critical distinction is where the edges come from. The crawl-time scope is
edge-complete: it is evaluated over every recorded parent-child edge via
`graph.parents_of` and every recorded spouse edge via `graph.spouses_of`, at
whatever confidence the extraction recorded them. It is deliberately NOT
evaluated over `graph.families(min_confidence=...)`, and deliberately not over
the export-side threshold `min_confidence_for_structural_fam`. This is a
deliberate divergence from `gedcom_blood_spouse_parents_ids`, which resolves
in-law parents through the threshold-filtered family list because it is
producing a GEDCOM FAM record and must not assert an edge the writer refuses.
An eligibility bound is a different kind of rule: it decides who may be
searched, and it must not move when an operator tunes an export threshold. A
sub-threshold parent-child edge still records a real person whom a document
names; excluding that person from the ring because the export writer would not
emit the FAM would silently shrink the ring whenever the threshold changed.

One more distinction belongs here because it is what makes the ring
implementable at the search layer: the search is name-keyed while the gate is
person-keyed. An entry is a `(given, surname, depth)` triple; the gate admits
it when the person that name resolves to — the same resolution the queue's
`resolve` callable already performs — is in the ring. A name shared by an
in-scope person and an out-of-scope split-off identity cannot be split at the
search layer, so the out-of-scope person's documents may still surface through
the in-scope person's search. That residual is accepted under D-07 and is
surfaced for review rather than resolved by a guess. The reverse direction —
a name whose default identity is out of scope while a split-off blood relative
shares it — is refused and retained, exactly like every other out-of-ring
entry, and is the residual class section 3 names and the completeness report
surfaces.

### 2.1 Decision table

The table is the acceptance oracle for the ring: every row states a case, its
answer, and the clause that produces the answer. A row whose answer changes is
a contract change requiring a phase re-plan, not a test edit.

| case | in scope? | which clause | why |
| --- | --- | --- | --- |
| the subject | in | blood clause, degree 0 self | the classification carries the root as `self`; the subject's own facts are the point of the run |
| a recorded parent | in | blood clause | a parent is a direct ancestor in the classification's parent-child graph, so `degree` is not None |
| a recorded sibling | in | blood clause | siblings share at least one recorded parent, so the classification carries a nearest common ancestor |
| a cousin within the classification's reach | in | blood clause | cousins share a common ancestor the classification reaches; the classification's horizon, not an arbitrary cap, is the limit |
| a spouse of a blood relative | in | affinal clause | exactly one recorded spouse step from a person with a blood path, no blood path of their own |
| both parents of an affinal spouse | in | in-law-parent clause | `graph.parents_of` of an affinal person, both recorded parents qualify — which is why the in-law count exceeds the affinal count |
| a sibling of an affinal spouse | out | byproduct class (section 6) | the in-law line stops at the affinal person's parents; a sibling of the spouse is beyond that stop |
| a child of an affinal spouse by another marriage | out | byproduct class (section 6) | the child is not blood and not a parent of an affinal person; the stop is one step, not a family closure |
| a stepparent of an affinal spouse (that spouse's parent's other spouse) | out | the locked definition stops at "the spouses' parents" | a parent's spouse is a second marriage step, not a parent |
| a person reachable only through two marriage steps | out | affinal requires exactly one spouse step from a blood person | two steps is neither blood nor affinal, and such a person is not a parent of an affinal person |
| a person in a household with no recorded relationship edge to the subject | out | no clause reaches them | sharing a document or a household is not a recorded kinship or spouse edge |
| a person who is affinal and also some other person's in-law parent | in, counted once | affinal clause | the three components are disjoint by construction, so no double count is possible |
| an entry whose name resolves to an in-scope person while an out-of-scope split-off identity shares that name | in | person-keyed gate on the resolved identity | the search is name-keyed, so the out-of-scope person's documents may still surface; accepted residual, D-07 |
| an entry whose name resolves to an out-of-scope default identity while a split-off blood relative shares that name | out | admission case 3: refused and retained | this is the residual class the contract names in section 3 and the completeness report surfaces; no guess merges identities |
| a review recall seed whose person is out of scope or not yet recorded | out | admission case 3: refused and retained | the refusal is what makes the review harness's out-of-scope answer class truthful (section 9) |
| an explicit `--search-subject` identity whose person is out of scope or not recorded | out | admission case 2: refused loudly before any request | the run fails with `crawl.EligibilityRefusalError`; the rollback flag or the override is the route for deliberate out-of-scope targeting (section 3) |
| a name that resolves to no Person and is not an explicit subject | out | admission case 3: refused and retained | the exclusion is defined over recorded people, so an unresolvable name is not searched |

The same-name rows are deliberately two rows, because the two directions have
different consequences: only the first can surface an out-of-scope person's
documents, and only the second is the split-off residual this contract accepts
rather than resolves. Phase 2's
`tests/test_crawl_eligibility_gate.py::test_gated_crawl_searches_only_the_scope_ring`
is the executable form of this table.

## 3. Gate mechanics

The gate has one call site and one truthiness question. `SearchQueue.popleft`
consults an injected eligibility predicate before it returns a candidate, and
`SearchQueue.__bool__` consults the same predicate before answering whether any
work remains. Nothing else in the crawl asks whether a person is in scope, and
nothing about the gate is stored on an entry.

Hard exclusion means exactly what it says: an ineligible candidate is never
returned by `popleft` and therefore never consumes a search slot, a request, a
delay or a budget unit. It is also never deleted — the retention rule of
section 4 is part of the mechanics, not an optimization. The gate is a
predicate, never a sixth tier and never a served-last tier. `TIER_ORDER` keeps
its five labels `("self", "ancestor", "descendant", "collateral",
"unconnected")` unchanged, and the `unconnected` class keeps its own
served-last contract for entries the resolver cannot classify; eligibility is
orthogonal to both. An excluded entry retains its tier for the moment it is
eventually served or the run ends, which is why `tier_counts` still describes
the whole pending set rather than the eligible subset.

The admission rule is the predicate's contract, stated once in three cases:

1. The resolved person is in the scope ring. The entry is served. This is the
   only case in which a search happens. The subject, every blood relative, a
   blood relative's spouse and an in-law parent all arrive here, including a
   person who only became in scope mid-crawl (section 4).
2. An entry naming an explicit operator search subject — the canonical identity
   of a `--search-subject` entry, and equally a terminal direct subject seeded
   from it — whose resolved person is out of scope or not recorded at all is a
   run-stopping refusal. It is never a silent skip and never a search. The
   check runs pre-flight: after the graph's initial people exist and before the
   first request is spent, which in `crawl.run_crawl` means after the root and
   seed people are created and before `discover_form`. A refusal raises the
   named error class `crawl.EligibilityRefusalError`; the message names the
   refusal class (an explicit search subject outside the eligibility ring) and
   the subject's canonical identity, so no search runs and no artefact is
   written. `cli.py` catches that error around both of its `run_crawl` call
   sites — the plain call and the TUI branch's call — prints the message on
   stderr and exits non-zero, following the existing `TuiUnavailable` branch's
   pattern. The deliberate route to target an out-of-scope person is the
   documented override `--allow-out-of-scope-subject`, which admits that one
   explicit out-of-scope subject as a terminal direct search: its own facts are
   searched, its relatives are recorded from its documents but never enqueued,
   and the run's gate state becomes `gated-override`. The flag spelling is
   finalized at S02; the behaviour and the three-valued gate state are pinned
   here. Without the override the pre-gate way to reach an out-of-scope person
   is the full rollback `--no-blood-eligibility-gate`, which restores the
   pre-gate semantics of `--search-subject` exactly.
3. Every other entry is refused and retained. That includes a review recall
   seed whose person is out of scope or not yet recorded — the refusal is what
   makes the review harness's "out of scope (not searched)" answer class
   truthful instead of a floor degradation — and it includes a name that
   resolves to no Person at all. The consequence is stated plainly rather than
   hidden: the exclusion is defined over recorded people, so a name the graph
   cannot resolve is not searched. The residual class this can strand is a
   blood relative recorded only as a split-off identity under a name whose
   default identity is a different person; that residual is accepted under
   D-07's same-name risk and is surfaced by the completeness report, never
   resolved by a guess.

### 3.1 Queue API contract

`SearchQueue` gains one constructor parameter beside `resolve`:
`SearchQueue(graph, strategy=..., resolve=..., eligible=...)`. `eligible` is an
optional callable taking the entry's given name, surname and the person id the
existing resolve memo returned (or `None` when the name resolves to no
Person), and returning a bool. Its default is `None`, which means the gate is
off and the queue behaves exactly as the pre-gate queue does, byte for byte.

The gate accumulates the raw `(given, surname)` pairs of every candidate it
refused at least once in the attribute `excluded_names`. It is a set, so a
name refused repeatedly is recorded once; it records names, never facts and
never person ids, because its count is published in a counts-only artefact
(section 3.3). `__bool__` answers whether any eligible candidate remains, so
the crawl loop's existing `if not queue: break` drains the eligible work and
then stops. `__len__` stays the total pending count, as today, so logs and
tier bookkeeping keep describing the whole queue. `popleft` raises `IndexError`
only when no eligible candidate remains — the condition `__bool__` reports.

The predicate must be a pure, constant-time lookup. It may read the graph and
its version counters but must not mutate a Person, an edge or a counter, and it
must not rescan the graph per pop: the ring is computed once per graph version
by the memoized `kinship.blood_scope_ids` accessor of section 5.1, keyed on
`graph.identity_version` and `graph.topology_version`, and the predicate is a
set-membership test against that answer. A predicate that re-derives the ring
per pop is out of contract because it turns every pop into a full graph walk.

### 3.2 Crawl-loop integration

`crawl.run_crawl` keeps its existing loop shape: the gate is passed in at the
single `SearchQueue` construction site as a closure over
`kinship.blood_scope_ids(graph, root_person.id)`, and the loop's
`if not queue or budget_exhausted: break` is unchanged. The explicit-subject
refusal is a separate pre-flight step in `run_crawl` (admission case 2), so the
queue learns nothing about kinship or about subjects; it only asks a callable.
`search_order.py` never imports `crawl` — that constraint is unchanged and is
the reason the predicate is injected rather than looked up in the queue.

The flag is `CrawlConfig.blood_eligibility_gate: bool = True`, threaded through
`cli.py`'s `CrawlConfig` construction from the CLI option
`--no-blood-eligibility-gate` (`action="store_false"`,
`dest="blood_eligibility_gate"`), matching the existing `--no-*` field-rollback
convention. The ambiguity fallback's bound is
`CrawlConfig.ambiguity_fallback_max_requests: int = 96` (section 7.2).

Under the rollback the byproduct pass (section 6) and the fallback scheduler
(section 7) are skipped entirely, so an ungated run differs from pre-gate code
only by the one counts-only scope artefact (section 3.3) — never by a search,
an exported byte or a graph shape.

The gate state is three-valued: `gated` for the default posture (gate on, no
override fired), `gated-override` for the gate-on posture in which
`--allow-out-of-scope-subject` admitted one explicit out-of-scope subject as a
terminal direct search, and `full` for the rollback. Those three strings are
the value domain recorded in the scope artefact's `gate_scope` field
(section 3.3) and consumed by the certificate (section 8).

### 3.3 The scope artefact

Each run writes one counts-only scope record beside its other terminal
artefacts. The writer is `crawl.write_scope_summary(counts, path)` and the
filename suffix is `crawl.SCOPE_SUMMARY_SUFFIX`, whose value is
`_scope_summary.json`; the path is
`config.output_dir / f"{config.export_base_name}{crawl.SCOPE_SUMMARY_SUFFIX}"`,
the same naming derivation the run summary uses. The writer mirrors the
terminal writers' contract — fixed key order, deterministic bytes on an
unchanged run, parent directory created when absent, payload returned — but it
is a separate writer precisely because `write_run_summary`'s six-key payload
(`people`, `relationships`, `requests`, `cache_served`, `budget`, `categories`,
pinned by `tests/test_run_summary.py`) must not grow.

The payload is exactly nine keys in this fixed order:

1. `gate_scope` — string, one of `gated`, `gated-override`, `full`; from the
   gate flag and whether the override fired this run.
2. `blood` — integer; the blood-component count from
   `kinship.blood_scope_counts(graph, root_id)` on the finished graph,
   including the subject, so it matches the gate's own answer.
3. `affinal` — integer; the affinal-component count from the same call.
4. `in_law_parents` — integer; the in-law-parent-component count from the same
   call.
5. `total` — integer; the ring's total from the same call, and therefore
   always equal to the sum of the three components.
6. `excluded_candidates` — integer; the size of the queue's `excluded_names`
   accumulator at loop exit, i.e. the number of distinct candidate names the
   gate refused at least once. It is a refusal count and is never subtracted
   from `total`: a name refused early can be admitted later by the ripple of
   section 4.
7. `byproduct_notes` — integer; the count the post-loop byproduct pass returns
   (section 6.2).
8. `fallback_searches` — integer; the fallback scheduler's admitted-person
   count (section 7.3).
9. `fallback_cap` — integer; `config.ambiguity_fallback_max_requests`.

Because `blood`, `affinal`, `in_law_parents` and `total` come from the same
memoized classification the gate's `blood_scope_ids` reads, the artefact and
the gate cannot disagree, and a certificate that reads the artefact cannot
carry a second derivation.

The payload discipline is counts plus one enum only — never a person, place,
URL, query body or document text (INV-05). One artefact is written per run,
including an ungated one, which records `gate_scope` `full` and the counts its
own graph produces, because the artefact describes the run rather than a
policy. A write failure is one WARNING and never fails the crawl, the same
contract as the run summary's terminal block. Phase 2 pins the shape with
`tests/test_scope_summary.py::test_scope_summary_fixed_key_order_and_arithmetic`.

## 4. The re-classification ripple

The queue never stores a tier, and it must never store an eligibility verdict
either. Every pop re-classifies the pending entry against the graph as it is at
that moment, and the eligibility predicate is consulted at that same moment. A
graph mutation that brings a new person into the ring therefore re-scopes
entries that were already pending, with no separate re-prioritization call and
no queue surgery.

### 4.1 A worked ripple

The shape, without names: early in the crawl an in-law parent is out of scope,
because the marriage that would connect their child into the blood line is not
yet recorded. The affinal clause has nothing to attach to, so the parent is
refused and retained. Later a document records a blood relative whose spouse is
that same person's child. The graph now has the affinal edge; the next
`kinship.kinship_of` answer on the new version classifies the spouse as
affinal, and `graph.parents_of(spouse)` yields the parent, so the parent
becomes an in-law parent and enters the ring. The parent's entry is still in
the queue, untouched, and the very next pop admits it. The mechanism is the
existing per-pop re-classification plus the memo's version key — not a
repair pass.

### 4.2 The failure mode retention prevents

If a refused entry were deleted from the queue, a person who becomes in scope
mid-crawl would never be searched, silently: no error, no warning, and no
artefact recording the gap. The scope counts would still look correct, because
they describe the ring rather than the searched set, and the miss would only
appear as a thin answer weeks later. Deletion is therefore forbidden. For the
same reason no separate re-prioritization call exists or may be added: the
re-classification at pop already is the re-promotion mechanism, and a second
mechanism would be a second answer to the same question.

The loop may consequently exit with only ineligible candidates pending. That
is correct rather than a gap: no graph mutation happens after the loop, so no
later version can produce another search, and the post-loop byproduct pass
(section 6) is what records the out-of-scope people the run did see. Phase 2's
`tests/test_search_order.py::test_gate_retains_an_ineligible_entry_for_a_later_version`
pins the retention, and
`tests/test_crawl_eligibility_gate.py::test_late_discovered_blood_relative_reshapes_the_ring`
pins this worked ripple over the stubbed orchestrator.

## 10. Ordering and eligibility

The existing maintenance rule says `--strategy` changes who is searched first
and, for `ancestors-first`, who is eligible at all: the two-phase climb-plus-
sweep is a documented eligibility expansion, because the downward sweep reaches
people a direct-line-first order never does. The blood-eligibility gate is the
mirror image: an eligibility restriction. It is orthogonal to `--strategy` and
applies identically under `ancestors-first`, `direct-first` and `bfs`; no
strategy branch may re-implement it and no strategy branch may bypass it. The
executable form of that sentence is
`tests/test_search_order.py::test_gate_applies_under_all_three_strategies`.

The gate is the third bound, alongside `max_tree_search_depth` and
`max_generations`. The two existing bounds say how far the walk goes — hops for
the first, signed parent-child distance for the second — and the gate says who
may be searched at all. Neither existing bound changes under the gate, and
INV-04's soft budget is untouched: the gate removes candidates, so it can only
make the budget bind later, and the fallback's separate cap (section 7.2) is
checked on the same counter without changing the soft-budget policy.

The two rollbacks stay distinct and are not interchangeable: `--strategy bfs`
remains the ordering rollback and `--no-blood-eligibility-gate` is the
eligibility rollback. The full traversal stays exactly one deliberate operator
choice away, and that choice is a non-goal to schedule because it measured
around 2x10^5 live POSTs (D-06, cross-referenced to section 8).

Finally, `search_order.py` does not import `crawl`, and the gate does not
change that. The eligibility predicate arrives as an injected callable from the
crawl, the same way `resolve` already does, so the queue module remains
independent of the orchestrator and unit-testable with a plain lambda.
`tests/test_search_order.py::test_gate_off_leaves_the_pop_sequence_byte_identical`
and `tests/test_search_order.py::test_tier_order_stays_the_five_labels` are the
two guards that keep the restriction from drifting into an ordering change.
