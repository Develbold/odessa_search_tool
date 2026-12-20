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
   cannot resolve is not searched. Two residual classes are accepted under
   D-07's same-name risk and surfaced by the completeness report, never
   resolved by a guess. The first is a blood relative recorded only as a
   split-off identity under a name whose default identity is a different
   person. The second is an M088 alternate-surname terminal subject: the
   identity index is write-once under a person's primary surname, so an
   alternate `(given, geb./verh. surname)` enqueue resolves to no Person and
   the pop-time gate refuses and retains it, where the pre-gate queue served
   the name through the unconnected tier. Under the gate (default), an
   alternate-surname search therefore no-ops for its alternate unless the
   alternate surname is itself an in-ring identity's primary name; the
   rollback `--no-blood-eligibility-gate` restores the pre-gate serving, and
   the residual is documented in README's flag row rather than guessed
   around.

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

## 5. D085

The scope ring is a per-version reachability memo of the same class the project
already uses for `kinship_of`, `connection_category`, `lineage` and the queue's
resolve memo (D085). This section states its home, its key, the mutation paths
that must invalidate it, and the paths that deliberately do not.

### 5.1 The memo

The scope has one home and two views. `kinship.blood_scope_ids(graph, root_id)`
returns a `frozenset[str]` of the person ids in the ring; its companion
`kinship.blood_scope_counts(graph, root_id)` returns a `tuple[int, int, int,
int]` of `(blood, affinal, in_law_parents, total)`. Both live in
`odessa_tool/kinship.py` beside `_MEMO` and `_CONNECTION_MEMO`, both are pure
reads that touch no Person, edge or version counter, and both are served by
exactly one memo entry held in `kinship._SCOPE_MEMO`, a
`weakref.WeakKeyDictionary` whose value is the triple `(key, frozenset,
counts)`.

One entry serving both views is the point, not an optimization. The set is the
union the counts describe, `total` is `len(frozenset)`, and neither view can be
recomputed from a different population than the other, so the gate's decisions
and the artefact's arithmetic cannot disagree. The key is the tuple `(root_id,
graph.topology_version, graph.identity_version)` and the entry is replaced
whenever that tuple changes, exactly as `kinship_of` replaces its own. No third
counter is introduced. The scope is a pure function of the Person set, the
recorded parent-child edges and the recorded spouse edges — the precise inputs
`kinship_of` already declares and keys on — so a third counter would be a
second source of truth for a question the existing pair already answers, and
the two could drift. `topology_version` covers edge changes and re-anchored
roots; `identity_version` is also required because the ring enumerates every
Person, including a newly created, still-unconnected node that bumps no
topology. That is the same argument `kinship_of`'s docstring records, and it is
inherited rather than restated in code.

The blood and affinal clauses delegate to `kinship_of` — `degree is not None`
and `affinal` respectively — and the in-law-parent clause reads each affinal
person's parents through `graph.parents_of`, with spouses read through
`graph.spouses_of`. Deriving the ring this way is what makes it edge-complete
and independent of the export threshold (section 2); the function is a reader,
not a resolver, and it never consults `graph.families(min_confidence=...)`.
A `root_id` that is absent from the graph degenerates to `{root_id}`, mirroring
`gedcom_blood_relatives_ids`. One call is a dictionary lookup plus a tuple
compare, so the predicate of section 3.1 remains a constant-time membership
test rather than a per-pop graph walk.

Both failure directions are named here because neither raises. A missed bump —
a mutation path that can change the Person set, a parent-child edge or a spouse
edge without incrementing the matching counter — serves a stale set, and its
consequence is that a newly in-scope person is never searched: no error, no
warning, and no artefact records the omission, because the counts artefact
still describes a ring that includes the omitted person. The only symptom is a
thinner answer later, which is the failure the roadmap names. The opposite
direction, a set that fails to shed a person who has left the ring, does not
produce a wrong node; it keeps spending requests on an out-of-scope person and
makes the artefact's counts disagree with the queue's decisions. Both are
pinned by named tests in section 13.2.

### 5.2 The mutation-path audit

At this revision `odessa_tool/graph.py` contains 18 increment sites across 13
methods: 5 identity sites and 13 topology sites. The table lists each method
and the counter it bumps; `_reassign_mismatched_spouse_edges` carries two
topology sites, and a method that mints or merges an identity and re-points
edges in the same operation carries one of each. The totals are re-derived
from the file when this section is edited; the Phase-2 obligation
`tests/test_blood_scope_memo.py::test_every_public_mutator_invalidates_the_scope_memo`
recomputes the method list from the source rather than hardcoding it, so a new
bump site that is not classified here fails that test rather than silently
entering the tree.

| counter | method | why the scope can move |
| --- | --- | --- |
| identity | `get_or_create_person` | a new Person enters the candidate population, even when no edge is created yet |
| topology | `withhold_relationship` | removes recorded edges of a relationship type, moving parent-child and spouse membership |
| topology | `set_generation_root` | re-anchors the root the whole classification is relative to |
| topology | `add_relationship` | adds a parent-child or spouse edge, the ring's two edge inputs |
| topology | `_reattribute_spouse_cluster` | re-points spouse edges to a surviving identity |
| identity + topology | `_split_off_spouse_cluster` | mints split identities and rewires their spouse edges |
| topology | `_repoint_parent_edges` | moves a child's parent edge from one identity to another |
| identity + topology | `_merge_identity` | merges one Person into another and re-points every edge the merged person carried |
| topology (two sites) | `_reassign_mismatched_spouse_edges` | re-points mismatched spouse edges in two passes, each a topology change |
| topology | `_move_family_to_identity` | reassigns children and spouse rows to a different identity |
| identity + topology | `_mint_adult_identity_for_family` | creates an identity for an adult in a family and attaches its edges |
| topology | `_split_concurrent_union_fathers` | separates concurrent unions by re-pointing parent edges |
| identity + topology | `_mint_concurrent_union_father_identity` | mints the separated father's identity and attaches its edges |

The increment-bearing helpers above are reached through mutation entry points
that do not increment themselves. Each of these was read at this revision and
is listed with what it reaches: `reconcile_family_consistency` (the whole
post-crawl family pass, which reaches `withhold_relationship`,
`_repoint_parent_edges`, `_rederive_pair_missing_parents` and
`_merge_identity` through its subpasses); `_merge_duplicate_identities` and
`_merge_cross_document_same_rows` (both reach `_merge_identity`);
`_rederive_missing_parent_edges` (reaches `_rederive_pair_missing_parents`);
`_restore_deferred_parent_child_claims` (reaches `add_relationship`);
`split_fused_spouses` and `split_concurrent_spouse_cluster` (reach
`_reattribute_spouse_cluster` and `_split_off_spouse_cluster`). The direct
public mutators are `get_or_create_person`, `add_relationship`,
`withhold_relationship` and `set_generation_root`.

The audit method is part of the contract. Every public method of
`PersonGraph` was read at this revision and classified as bumping directly,
funnelling through a bumping helper, or unable to change scope; the list above
is exhaustive at this revision, and a new mutation path added later must be
classified in the same place before it ships. A private subpass is not an
escape hatch: the post-crawl pass's private subpasses reach the bumping
helpers named above, so a subpass that mutates scope without a bump would show
up as a missing helper, not as an unclassified method.

### 5.3 The deliberate non-bumpers

The following mutating methods do not bump either counter, and must not. Each
reason is a statement about the scope's inputs, not a convenience.

- `merge_person_attrs` writes facts, notes, sources, surnames and statement
tallies onto an existing Person. It calls no edge mutator, so no parent-child
or spouse edge can appear or vanish, and the Person set is unchanged.
- `record_marriage` records a marriage claim in the marriage store; the spouse
edge, when it is built, goes through `add_relationship`, which bumps.
- `activate_phase2` changes no node, edge or identity; it flips a crawl-phase
flag that ordering reads.
- `flag_multiple_spouses` reads `spouses_of` and adds explanatory notes; it
creates no edge.
- `record_parent_cell_sex` appends a cell-sex claim for the family pass to
apply; it creates no parent-child edge and the claim itself is not a scope
input.
- `defer_parent_child_claim` stores a deferred claim; the edge is created
later by `_restore_deferred_parent_child_claims` through `add_relationship`.
- `withhold_surname_harvest` replaces the display-only surname set directly on
the Person and records its note through `merge_person_attrs`; surnames are
neither an identity key nor part of reachability, so the Person count and both
edge classes are unchanged.
- `withhold_spouse_generation_collisions` pops phantom marriage records and
their provenance from the marriage store and returns the withheld pairs. A
marriage record is not a scope input — the classification reads the Person
set and the recorded edges — so removing one cannot move the ring.
- `resolve_relation_type_conflict` chooses which of two competing recorded
edge types stands; the actual withholding goes through `withhold_relationship`,
which bumps.
- The shared family index is a read-through cache keyed on
`topology_version`, not a mutation; rebuilding it changes no Person and no
edge.

## 6. Byproduct

The gate refuses a search slot, never a person (D-02, INV-03). The byproduct
class is where that distinction is visible: an out-of-scope person who appears
in a row of a fetched document is recorded as a node with that row's facts and
one explanatory note, and is never searched.

### 6.1 The note

The note's prefix is `crawl.OUT_OF_SCOPE_NOTE_PREFIX`, whose value is
`Not searched (out of eligibility scope)`. The full note is that prefix
followed by `; source document(s): ` and the document URLs of every fact
statement the person carries, deduplicated, lexicographically sorted and
joined with a comma and a space. One note is written per person, never one per
document, and it is appended once per crawl through the public
`merge_person_attrs(notes=[...])` path so note semantics stay shared with every
other graph note rather than growing a second writer.

The note names source documents only. A document URL is the currency every
existing provenance value in the export already carries, so the note adds no
new class of tracked text; it names no person, no query and no document
content. Sorting and deduplication make the export byte-identical on an
unchanged re-run. The note is the direct expression of INV-03's shape at the
search layer: the slot is refused, and the node, its row facts and an
explanatory note all survive, so a human reading the export can see both that
the person exists and why they were not searched.

### 6.2 The recording pass

The pass runs post-crawl, after the family-consistency reconcile and before
export, and only when `config.blood_eligibility_gate` is true. With the
rollback flag set there is no eligibility scope in force, so the pass is
skipped entirely: a person left unsearched for budget, depth or hop reasons
must never be labelled as excluded by a scope that is not applied, and the
ungated export stays byte-identical to the pre-gate one.

A Person receives the note when all three conditions hold: the person is not in
the final `kinship.blood_scope_ids` set, the person was not searched in this
run, and the person carries at least one fact statement with a document URL.
The searched-set exclusion is mandatory. It is what keeps the note off a person
who was legitimately searched before a late re-scope pushed their identity out
of the ring; a node carrying both search-derived facts and an out-of-scope note
would be a lie about the run. The crawl supplies the pass the run's searched
identity set, so the test is a set-membership check rather than a re-derived
proxy.

The pass never enqueues and never touches the queue. "Never a search slot" is
therefore structural: the pass receives no queue, cannot construct a search
request, and the scope artefact's counts are its only output beyond the notes
themselves. It returns its note count, which the scope artefact records as
`byproduct_notes` (section 3.3). Coverage is the whole record, not a narrower
reported subset: every out-of-scope person appearing in a fetched row receives
the note, and the D-02 class — siblings and children of affinal people — is
where the note matters most but is not a filter on who receives one. There is
no second field and no per-class breakdown, because SCOPE-03 names the whole
record as the thing to count.

## 7. The ambiguity fallback

The gate is name-blind at the search layer, so a blood ancestor whose name
collides with another identity can go under-searched. D-07 accepts the INV-02
same-name risk and bounds the compensation: a flagged ancestor triggers a
one-hop affinal sweep under a fixed request cap, recorded in the run's
provenance.

### 7.1 Trigger class

A flagged ancestor is a Person for whom all of the following hold: the
`Kinship` entry has `degree is not None` and `degree > 0`, and `up_person` is
`0` — the direct-ancestor ladder of parent, grandparent and great-grandparent,
with the degree test excluding the subject, whose degree is 0 — and the graph
records the existing identity-split class for the person, meaning
`identity_variants(given, surname, variant_table)` is non-empty or
`_is_split_identity(person_id)` is true. Nothing else triggers the fallback.
The trigger is never a name-similarity test: it reads the same split/conflict
classification the identity guards already maintain, so INV-02's exact-
comparison rule is not loosened by the fallback's existence.

The crawl's ledger reason codes `LEDGER_REASON_CONFLICT_UNRESOLVED` and
`LEDGER_REASON_AMBIGUOUS_IDENTITY` name the same phenomenon at the candidate
seam. They are the provenance vocabulary the fallback reports with, not a
second detector: the trigger is the graph's identity-split class, and the
ledger codes are how that class is already spoken about.

### 7.2 The sweep and the cap

For a flagged ancestor the scheduler enqueues each person returned by
`spouses_of(ancestor_id)` and each person returned by `parents_of(spouse_id)`
for those spouses, as a terminal direct search subject at
`config.max_tree_search_depth`. Each admitted identity is added to the existing
`terminal_subject_identities` set, so the terminal contract carries over
unchanged: the person is searched for their own facts, their relatives are
recorded at the next depth and are never re-enqueued. The sweep is one hop —
spouses of the ancestor, then parents of those spouses — and stops there.

The bound is `CrawlConfig.ambiguity_fallback_max_requests: int = 96`, which is
two people at the measured 48 POSTs per person. The cap is measured as the
delta of `session.request_count` since the first fallback enqueue, and it is
checked before enqueuing each further fallback person. A person already
enqueued therefore always finishes, so INV-04's soft-budget policy still wins
and the cap can be overshot by at most one person's search. A value of 0
disables the fallback; that is a distinct rollback from
`--no-blood-eligibility-gate`, and it does not restore the ungated traversal.

The scheduler itself runs only when `config.blood_eligibility_gate` is true. It
exists to compensate for the gate's same-name blindness, so with the rollback
flag set it enqueues nothing, and the ungated traversal is the pre-gate
traversal exactly. Admission is idempotent per ancestor: each flagged ancestor
is admitted once, tracked in a crawl-local set, so repeated iterations do not
re-enqueue the same neighbourhood. The scheduler is a per-iteration step whose
trigger scan is version-memoized, so it costs nothing on an iteration where no
counter changed.

The fallback searches names only. It never merges identities, never loosens the
exact-comparison rule, and never turns a withheld edge into a linked one. Its
entire effect is to add bounded search slots for people already connected to a
flagged ancestor through recorded spouse and parent edges.

### 7.3 Provenance

The scheduler's own counters feed two scope-artefact keys defined in section
3.3: `fallback_searches`, the number of people it enqueued, and
`fallback_cap`, the configured bound. Both are counts and neither names a
person, so the artefact stays INV-05-safe.

The per-ancestor completeness status vocabulary is
`parent-pair-cited`, `searched-exhaustively` and
`still-ambiguous-after-fallback`. The first says the ancestor's parent pair is
cited by a document; the second says the neighbourhood was searched within the
cap and no ambiguity remains; the third says the cap was reached with the
ambiguity unresolved. D-07's "resolved / still-ambiguous" mapping lands on the
last two, and the completeness report is the surface that states one status per
flagged ancestor within the generation bounds.

## 8. Certificate

The M092 certificate is the final `--on-miss abort` replay of the README's
record/warm/replay protocol: when the warm cache covers the traversal the
replay issues no live request, reaches no miss and exits 0. Its report is
written by `scripts/reexport_cache_only.py` through `--report-json` and is
pinned at the operator-state path
`odessa_results/M092_certificate/replay_report.json`; the committed contract
test `tests/test_m092_zero_miss_certificate.py` is that report's definition.

Re-scoping the certificate means the certificate now attests the traversal
*shape* as well as the request count. A green replay of the ungated traversal
is still a green replay, but it is a certificate for a traversal this milestone
does not ship: it warms and replays the whole marriage-reachable closure, which
section 10 records as the deliberately unscheduled non-goal. The certificate
therefore states its own posture and its own scope, and a gate-off report
cannot satisfy the gated contract.

### 8.1 Report fields

| field | type | meaning |
| --- | --- | --- |
| `gate_scope` | string, exactly one of `gated`, `gated-override`, `full` | the posture the replay ran under: the default gated posture, the gated posture in which `--allow-out-of-scope-subject` admitted one explicit out-of-scope terminal subject, or the rollback |
| `scope_blood` | integer | blood component of the scope ring, including the subject |
| `scope_affinal` | integer | affinal component: the blood relatives' recorded spouses |
| `scope_in_law_parents` | integer | in-law-parent component: the recorded parents of affinal people who are neither blood nor affinal |
| `scope_total` | integer | the ring's size |

The four counts satisfy `scope_total = scope_blood + scope_affinal +
scope_in_law_parents` on every completed run, because the three components are
disjoint by construction (section 2). The measured shape the design must be
able to reproduce is 467 = 322 + 69 + 76.

The mapping from the scope artefact (section 3.3) to the certificate is one row
per number and is the only mapping: artefact `gate_scope` becomes report
`gate_scope`; artefact `blood` becomes `scope_blood`; `affinal` becomes
`scope_affinal`; `in_law_parents` becomes `scope_in_law_parents`; `total`
becomes `scope_total`. The `scope_` prefix is deliberate: an unqualified
`blood` or `affinal` beside the certificate's existing cache and miss counts
would read as another request tally, and the prefix binds each number to the
ring it counts.

The counts are the run's own scope record. The producer reads them from that
run's `_scope_summary.json`, which `crawl.write_scope_summary` wrote from
`kinship.blood_scope_counts` on the finished graph -- the counts view of the
same `kinship._SCOPE_MEMO` entry that served `kinship.blood_scope_ids` to the
gate's predicate (section 5.1). Nobody re-derives them: the producer copies,
the contract test checks arithmetic, and no second algorithm is allowed to
produce a second answer. `gate_scope` is likewise the run's own recorded
posture, the artefact's first key, so a gate-off replay says `full` about
itself rather than being labelled by its reader.

A replay that aborted before the terminal scope artefact was written carries
`None` for the four counts and its flag-derived posture for `gate_scope`;
`None` means "not measured" and is never 0, because a zero count is a
measurement and that run did not make one. Such a report cannot satisfy the
gated contract of section 8.2 in any case -- an aborted run exits non-zero --
but the five fields are present on every report, so the report's shape does not
depend on how far a run got.

The payload stays name-free: four integers and one enum. No URL, person, query
body, log line or document text enters a certificate field, which is what keeps
the pinned report safe under INV-05 even though it is written to operator
state.

### 8.2 Contract-test assertions

The assertions the committed contract test carries; a changed assertion is a
contract change, not a test edit.

1. `gate_scope` is present and lies in the gated set `{gated, gated-override}`.
   This one assertion is what makes a gate-off certificate unable to satisfy
   the gated contract: a gated run cannot search outside the ring (section 3 --
   an explicit out-of-scope subject stops the run, and every other out-of-ring
   entry is refused), and the only route to search outside the ring is the
   rollback, which attests itself as `full`. A value outside the three-value
   domain, including a missing field, fails.
2. The arithmetic identity holds on the four counts, each count is an integer
   and non-negative, and `scope_total` is greater than zero on a completed run.
3. The green-certificate assertions are unchanged: exit 0, zero live requests
   read two independent ways (the sentinel session's counter and the crawl's
   search-log line count), no abort, zero misses reached, zero misses recorded,
   and nothing degraded.
4. `_ALLOWED_FIELDS` in `tests/test_m092_zero_miss_certificate.py` grows by
   exactly these five names and by no others, so an unknown field still fails.
   `gate_scope` joins the two existing string-valued exceptions in the
   per-field type loop and is validated against the three-value domain; every
   other value stays a count, a boolean or `None`.
5. The pinned-report guard is unchanged in kind:
   `test_pinned_zero_miss_certificate_is_green_and_name_free` still loud-skips
   where the gitignored operator certificate is absent (a fresh clone, a
   worktree or a CI worker holds no report and must not pass silently). A
   pinned report that exists but lacks the new fields FAILS rather than skips:
   the skip predicate is file absence only, never field presence, so a
   pre-gated report left on disk cannot pass by being old.
6. The offline teeth gain the same assertions, so the battery cannot drift from
   what the real report is held to. The green fixture in
   `test_certificate_contract_fails_on_every_broken_counter` carries the five
   fields, and each of the following must fail the shared checker: `gate_scope`
   `full` (the named case `test_gate_off_certificate_fails_the_gated_contract`),
   `gate_scope` an unknown string, a dropped new field, a count given as a
   string, `scope_total` off by one, a negative count and a `scope_total` of
   zero.

The open question is whether `gated-override` satisfies the gated contract.
The proposal this section pins is that it does: the override admits exactly one
explicit out-of-scope subject as a terminal direct search while the gate stays
on for everyone else, so the traversal is the gated traversal plus one terminal
search, whereas `full` is a different traversal. The S03 contract test is where
that proposal becomes executable; if S03 pins the opposite, this section and
section 13.3 change with it.

### 8.3 The producer

`scripts/reexport_cache_only.py::_build_report` emits the five fields. It stays
a pure function of its arguments: the runner reads the run's scope record from
`--output-dir` after the crawl returns -- exactly one `<base>_scope_summary.json`
is expected per run, and taking the newest by modification time mirrors the
existing `_newest_search_log` pattern -- and passes the record in.
`_build_report` copies the four numbers under their `scope_` names and takes
`gate_scope` from the record; when no record exists (the aborted case of
section 8.1) it emits the four counts as `None` and the flag-derived posture.
No graph is touched, no ring is re-derived, and the function stays testable
without driving a crawl, which is exactly what the offline teeth of section
8.2 rely on.

The `--report-json` write path is unchanged: the same
`json.dumps(report, indent=2, sort_keys=True)` deterministic bytes, the same
parent-directory creation, and the same write-before-the-exit-decision, so an
aborted run still carries its own explanation as data. `sort_keys` means the
five fields appear in alphabetical order inside the file; the contracted thing
is the field set and the arithmetic, not the file's key order -- fixed key
order is contracted for the scope artefact (section 3.3), not for the
certificate.

## 9. The out-of-scope recall

The review harness answers one question per recall report: does the current
engine, replaying the whole stored corpus, now derive the reported person or
the asserted edge? Under the gate a third answer exists -- the engine was never
asked -- and reporting it as `still_missing` would be the floor degradation the
gate is supposed to end. This section pins that answer class.

### 9.1 The answer class

The vocabulary is pinned: `review_harness.STATUS_OUT_OF_SCOPE` with the value
`out_of_scope`, and `review_harness.REASON_OUT_OF_SCOPE` with the value
`out of scope (not searched)`. They join the existing status and reason
vocabularies beside `STATUS_STILL_MISSING` and the other `REASON_*` constants,
rather than starting a parallel one, so a reader of a report line sees a single
vocabulary.

The class is answered for a live recall record whose reported identity lies
outside the run's scope: the gated crawl could never have searched that name,
so "the engine did not derive them" is not evidence about the engine. Both
recall shapes reach it -- the unanchored person report, whose identity is in
neither the export's persons nor the replay's, and the anchored report, whose
asserted edge cannot exist because an endpoint was never searched -- and the
decision lives in `_classify_recall_person`, reached from `_classify_recall`'s
person branch. A fact recall defers to the person question for the person it
names and keeps its own answers wherever the question is about a value rather
than a person.

The scope is supplied by the run and computed with `kinship.blood_scope_ids`
on the replay graph rooted at the export's own recorded subject -- the same
primitive, and the same D085 memo, that the gate itself reads. At the product
surface the run's own `<base>_scope_summary.json` decides (review required
change 2): a `gated`/`gated-override` posture makes the harness infer the ring
over the replay graph through the export's depth-0 subject; a `full` posture
or a run with no artefact leaves every answer byte-identical to the pre-gate
harness. This wiring is pinned at the CLI surface by
`tests/test_review_harness_e2e.py::test_cli_review_harness_inference_reads_the_runs_own_posture`.
The check is ordered BEFORE the presence checks by design, and the wording
"in neither the export's persons nor the replay's" in the unanchored row is
descriptive, not restrictive: an out-of-scope identity can exist in the export
as a byproduct-recorded, never-searched person, and "out of scope (not
searched)" stays the true statement about it -- presence would read a
recorded-but-never-asked question as engine evidence, which is exactly the
floor-degradation misreading this class exists to prevent. That inference is
deliberately not the certificate's no-second-derivation rule (section 8.1).
The certificate describes a past run's counts and must copy them; the recall
answer is a per-person question asked of the graph the harness is already
replaying, so it is answered by the same function the gate uses, over the
harness's own object, rather than by inventing an id set from an artefact.

The class is never emitted for an ungated run. The scope argument is optional,
its absence is the ungated and legacy case, and with no scope supplied
`_classify_recall_person` runs exactly the pre-gate code path, so today's
answers stand byte-identically. Supplying a scope is what marks the run gated;
a report cannot become gated by being labelled.

The class is never counted as `still_missing`. `recall_out_of_scope` joins the
dict `_count_cases` builds in `odessa_tool/review_harness.py`: `missing` keeps
counting every live recall report exactly once, `recall_out_of_scope` counts
the out-of-scope subset of it, and no out-of-scope answer ever increments
`still_missing`. That is the precise property the requirement names -- an
out-of-scope recall is not a floor degradation -- stated as a counting rule
rather than as an arithmetic total, because `unreplayable` is shared with
other record kinds.

The report schema moves with the vocabulary: `REPORT_SCHEMA_VERSION` goes from
4 to 5, with a version-history sentence in the module's established style and a
migration checklist derived by grepping `REPORT_SCHEMA_VERSION` and
`schema_version == 4` across `tests/`, never from memory. At this revision the
grep resolves to three files. `tests/test_cli.py` carries the JSON-report
assertion on the schema version and the docstring sentence that names version
4. `tests/test_review_harness.py` carries two assertions on the version.
`tests/test_review_harness_e2e.py` carries four version assertions, plus the
pinned counts dicts that must grow the new key, because `format_json` emits the
counts dict verbatim beside the version -- a new count without a bump would
change a pinned-version report silently, which is why the two move together.

The class is a report answer, never an identity decision. It merges nothing,
splits nothing, and never loosens the exact-comparison key: the reported name
is keyed by `person_identity_key` exactly as today, and the scope test is a
membership test on that answer, never a similarity, distance or phonetic test.
INV-02's tolerance is therefore untouched by the class's existence.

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

## 11. Invariant preservation

The gate is only acceptable if it is a restriction on search and not on the
invariant set. This section states, one invariant at a time, what the design
does to preserve it and which section implements the preservation.

### 11.1 INV-01 -- subject-relative extraction preserved

The gate changes which documents are fetched, never how a fetched document is
read. `extraction._family_sheet_candidates` still emits only from sheets where
the current subject is the husband, wife, a child or a grandparent, and
`crawl.py`'s `document_texts` is still re-read for each later subject whose
search turns the same document up -- free, because the fetch already happened.
The smaller fetch set is the only change: a document the ring reaches is read
exactly as before, and a document it does not reach is simply never fetched, so
no extraction rule moves. The byproduct person of section 6 is recorded from
the fetching subject's row under that same subject-relative rule; the pass
never re-reads a document as a family of its own. The measured evidence that
the smaller fetch set does not narrow the answer is the ancestor coverage of
section 1: 8 of 8 ancestors reached through in-scope searches alone, with 0
at-risk citing documents. Implemented by section 2, which decides which
documents the run fetches, and section 6, which decides how an out-of-scope
person in a fetched row is recorded.

### 11.2 INV-02 -- name-only identity matching preserved

No part of this design compares names by similarity, distance or phonetic key.
The ring is the kinship classification's own answer (section 2); the ambiguity
fallback searches stored names and merges nothing (section 7.2); the byproduct
pass adds a note and no edge (section 6.2); and the recall class answers "was
this person eligible to be searched", not "is this the same person" (section
9.1). The one residual the design cannot remove -- a name shared by an in-scope
and an out-of-scope identity -- is recorded as accepted risk in the decision
table (section 2.1), compensated within a bound (section 7) and surfaced by the
completeness report, never resolved by a guess. Implemented by sections 2, 7
and 9.

### 11.3 INV-03 -- a failed check rejects the edge, never the person

The gate's refusal is a refusal of a search slot, and the invariant's shape
appears four times. A refused queue entry is retained, so a person who becomes
in scope mid-crawl is still there to be searched (section 4.2). An out-of-scope
person a fetched document names keeps a node, that row's facts and one
explanatory note naming the source document (section 6). `TIER_ORDER` keeps its
five labels and the `unconnected` class keeps its served-last, never-dropped
contract, because eligibility is a predicate and never a sixth tier (section
3.1). And the one case the design does stop is stopped loudly rather than
silently: an explicit out-of-scope search subject raises before any request, so
an operator instruction is never discarded without a message (section 3,
admission case 2). Implemented by sections 3, 4 and 6.

### 11.4 INV-04 -- the request budget is deliberately soft

The budget's arithmetic, its over-budget allowance and its policy home in
`crawl.py` are untouched: `PoliteSession.allow_over_budget` still lets the
person being searched finish, and the gate can only remove candidates, so the
budget binds later than it did. The fallback's cap of 96 requests is a separate
explicit bound, measured on the same `session.request_count` delta and checked
before each further enqueue, so a served admission always finishes and the cap
can be overshot by at most one person's search; a cap of 0 disables the
fallback without restoring the ungated traversal. The gate never starts a
person after exhaustion, and the measured economics -- 467 x 48 = 22,416
requests against the measured 179,351 -- are a consequence of removing
candidates, not of a second budget policy. The section-7.2 premise "a person
already enqueued always finishes" holds by construction for every candidate
admitted after the review's required change 1: a candidate the pop-time
contract cannot serve (an identity with no default-key slot, or an
out-of-ring pedigree-collapse neighbour) is skipped at admit time (the same
`queue.would_serve` verdict a pop would reach) and is never counted as a
search, and an outstanding admission the graph re-scoped past after admission
is abandoned with a name-free line rather than wedging the sweep on it.
Implemented by sections 7.2 and 10.

### 11.5 INV-05 -- no real personal data in tracked files preserved

Everything this contract defines and every artefact it writes is counts,
booleans, enums or class names: the nine scope-artefact keys, the five
certificate fields, the one recall answer count and the ledger template. The
single place a document identifier appears is the byproduct note, and a
document URL is the currency every existing provenance value in the export
already carries, written to gitignored run output rather than to a tracked
file. The certificate is name-free by shape and is held to that shape by its
contract test. This document and the boundary drafts name no person, place, URL
or query, and the drafts are re-scanned by `scripts/scan_personal_data.py` when
they land (section 14.3). Implemented by sections 3.3, 6.1, 8.1 and 9.1, and by
the boundary drafts.

## 12. Failure-mode register

The register lists every way this contract can fail silently, the observable
signal that it has failed, the test that catches it, and the invariant at
stake. A failure with no row here is a missing test, so the register is
extended before the contract is signed off, never after. Every catching test
named below is a named obligation in section 13.

| failure | observable signal | catching test | invariant at stake |
| --- | --- | --- | --- |
| the scope memo serves a stale set after a late graph mutation | a person who should be searched never appears in the search order | `tests/test_blood_scope_memo.py::test_every_public_mutator_invalidates_the_scope_memo` | none directly; the consequence is a silent omission |
| the scope memo fails to shed a person who has left the ring | request count above the gated estimate, and scope counts that disagree with the searched set | `tests/test_blood_scope_memo.py::test_scope_memo_matches_oracle` | none directly; the consequence is wasted budget |
| the set and the counts views are served from different populations | `total` differs from the size of the returned set | `tests/test_blood_scope_memo.py::test_counts_view_matches_the_set_view` | none directly; the consequence is a lying artefact |
| a refused entry is deleted instead of retained, so a late-discovered relative cannot re-scope it | the ripple acceptance test's expected search set is short by the re-scoped people | `tests/test_crawl_eligibility_gate.py::test_late_discovered_blood_relative_reshapes_the_ring` | INV-03's shape: the person survives, only the slot is refused |
| a byproduct note lands on a person who was searched | a node carrying both search-derived facts and an out-of-scope note | `tests/test_byproduct_notes.py::test_searched_person_never_gets_a_byproduct_note` | INV-03 |
| note text is unsorted or duplicated across runs | the byte-identical re-run comparison fails | `tests/test_byproduct_notes.py::test_byproduct_note_text_is_deterministic_across_runs` | none directly; the consequence is a non-reproducible export |
| the byproduct pass runs under the rollback | an ungated run exports out-of-scope notes it must not | `tests/test_byproduct_notes.py::test_ungated_run_writes_no_byproduct_notes` | none directly; the consequence is a broken field rollback |
| the fallback runs without its cap | request count above the gated estimate with fallback provenance present | `tests/test_ambiguity_fallback.py::test_fallback_respects_the_request_cap` | INV-04's budget policy stays in `crawl.py` |
| the fallback is re-triggered for the same ancestor on every iteration | fallback search count exceeds the neighbourhood size | `tests/test_ambiguity_fallback.py::test_fallback_is_idempotent_per_ancestor` | none directly; the consequence is duplicate requests |
| the fallback changes identity resolution | an identity merge or a loosened comparison appears after a fallback search | `tests/test_ambiguity_fallback.py::test_fallback_never_changes_identity_resolution` | INV-02 |
| the fallback scheduler runs under the rollback | an ungated run enqueues a fallback subject it must not | `tests/test_ambiguity_fallback.py::test_ungated_run_never_enqueues_a_fallback_subject` | none directly; the consequence is a restored pre-gate shape only on paper |
| the gate is bypassed under one strategy | the parametrized strategy test's out-of-scope person is searched under that strategy | `tests/test_search_order.py::test_gate_applies_under_all_three_strategies` | none directly; the consequence is eligibility drift |
| the gate-off path is not byte-identical to the pre-gate traversal | a golden pop sequence differs | `tests/test_search_order.py::test_gate_off_leaves_the_pop_sequence_byte_identical` and `tests/test_crawl_eligibility_gate.py::test_flag_off_replays_the_full_traversal_shape` | none directly; the consequence is a broken field rollback |
| a sixth tier is introduced for exclusion | the five-label assertion fails | `tests/test_search_order.py::test_tier_order_stays_the_five_labels` | INV-03's unconnected-tier contract |
| the scope artefact's counts stop adding up | blood plus affinal plus in-law parents differs from `total` | `tests/test_scope_summary.py::test_scope_summary_fixed_key_order_and_arithmetic` | none directly; the consequence is a lying measurement |
| the gate changes how a fetched document is read | a fetched document yields a different family set than an ungated run | `tests/test_crawl_eligibility_gate.py::test_gated_crawl_searches_only_the_scope_ring` | INV-01, which the gate must leave untouched |
| an explicit out-of-scope search subject is silently skipped instead of refused | the run completes, the requested person is never searched, and no error or artefact records the drop | `tests/test_crawl_eligibility_gate.py::test_out_of_scope_explicit_subject_fails_before_any_request` | none directly; the consequence is a silently discarded operator instruction |
| the override admits the subject but re-enqueues its relatives | a terminal direct search grows a search frontier | `tests/test_crawl_eligibility_gate.py::test_allow_out_of_scope_subject_runs_a_terminal_direct_search` | INV-03's terminal-subject contract |
| the flag is not threaded from the CLI to the config | the rollback option has no effect on the run's gate state | `tests/test_cli.py::test_no_blood_eligibility_gate_flag_rolls_back` | none directly; the consequence is an unreachable rollback |
| the fallback enqueues an unservable candidate and wedges the sweep on it (a second wife recorded only as a split identity, or an out-of-ring pedigree-collapse neighbour) | every later `step()` early-returns; the artefact counts a search that never happened | `tests/test_ambiguity_fallback.py::test_fallback_skips_a_split_identity_spouse_and_continues` and `tests/test_ambiguity_fallback.py::test_fallback_skips_a_default_key_collision_neighbour` | none directly; the consequence is a stalled sweep and a lying artefact (review required change 1) |
| the artefact's `fallback_searches` counts an admission whose search never ran (an outstanding admission abandoned mid-sweep) | `fallback_searches` exceeds the actually-searched fallback people | `tests/test_ambiguity_fallback.py::test_fallback_skips_a_split_identity_spouse_and_continues` | none directly; the consequence is counts about work not done (review required change 1) |
| a M088 alternate-surname terminal subject is searched under the gate | the alternate name (whose index slot is write-once under the primary surname) resolves to no Person and is served anyway | `tests/test_crawl_alternate_surname_e2e.py::test_gate_refuses_and_retains_the_alternate_surname_enqueue` | none directly; the accepted residual of review required change 4, documented in SPEC section 3 and README's flag row |
| a refused name is recorded only when a serving walk happens to reach it (scan-order-sensitive artefact) | identical logical runs persist `excluded_candidates` 0 vs 1 | `tests/test_search_order.py::test_gate_records_refusals_beyond_the_last_eligible_entry` | none directly; the consequence is a non-deterministic measurement (review required change 5) |
| the sticky refusal contract is dropped by an admission (names un-recorded on later admission) | the artefact undercounts vs SPEC section 3.3's "refused at least once" | `tests/test_search_order.py::test_gate_retains_an_ineligible_entry_for_a_later_version` | none directly; the consequence is a contract/artefact contradiction (review required change 5) |

## 13. Phase-2 test obligations

These are obligations, not existing tests. Phase 2 writes them red-first from
this section; a name here is the contract, so renaming one is a contract
change. The gate-mechanics cases live in the queue, crawl-orchestrator and CLI
suites; the memo, byproduct, fallback and artefact cases live in their own
files so a failing behaviour names the design it violates.

### 13.1 Gate mechanics

`tests/test_search_order.py`:

- `test_gate_admits_only_in_scope_entries` — an out-of-scope pending entry is
  never returned by `popleft`, while an in-scope entry beside it is.
- `test_gate_retains_an_ineligible_entry_for_a_later_version` — the refused
  entry is still present in `__len__` and is served once the graph version
  changes to admit it, and the sticky set remembers the refusal (section
  3.3; review required change 5).
- `test_gate_applies_under_all_three_strategies` — parametrized over
  `ancestors-first`, `direct-first` and `bfs`; the gate admits and refuses the
  same population under each.
- `test_gate_off_leaves_the_pop_sequence_byte_identical` — with `eligible=None`
  the pop sequence for a fixed graph equals the pre-gate golden sequence.
- `test_tier_order_stays_the_five_labels` — `TIER_ORDER` is exactly
  `("self", "ancestor", "descendant", "collateral", "unconnected")`.
- `test_excluded_names_accumulates_distinct_names` — a repeatedly refused name
  is recorded once, unconditionally, on the pass that serves a later entry
  (SPEC section 3.3's sticky set; review required change 5).
- `test_gate_records_refusals_beyond_the_last_eligible_entry` — a refused
  name enqueued after the last eligible entry is recorded on the first
  walk, so the artefact never depends on how deep the serving walk reached
  (review required change 5).
- `test_popleft_raises_index_error_when_only_ineligible_remains` —
  `popleft` raises exactly when `__bool__` is false.

`tests/test_crawl_eligibility_gate.py`:

- `test_gated_crawl_searches_only_the_scope_ring` — the section 2.1 decision
  table, executed over the stubbed orchestrator.
- `test_late_discovered_blood_relative_reshapes_the_ring` — the worked ripple
  of section 4.1.
- `test_out_of_scope_explicit_subject_fails_before_any_request` —
  `crawl.EligibilityRefusalError` is raised before any request is recorded and
  no artefact is written.
- `test_allow_out_of_scope_subject_runs_a_terminal_direct_search` — the
  override searches the subject's own facts, records relatives, enqueues none,
  and reports `gated-override`.
- `test_flag_off_replays_the_full_traversal_shape` — the rollback reaches the
  full-traversal search set and the pre-gate export bytes.

`tests/test_cli.py`:

- `test_no_blood_eligibility_gate_flag_rolls_back` — the CLI option reaches
  `CrawlConfig.blood_eligibility_gate` as `False`.
- `test_out_of_scope_subject_error_exits_non_zero` — the refusal message is
  printed on stderr and the process exits non-zero from both call sites.

### 13.2 Memo, byproducts, fallback

`tests/test_blood_scope_memo.py`:

- `test_scope_memo_matches_oracle` — the memoized set equals a fresh recompute
  after both counters are bumped.
- `test_every_public_mutator_invalidates_the_scope_memo` — parametrized over
  the audited mutators of section 5.2, asserting the recomputed set is observed
  rather than served from the memo; the parametrization is re-derived from
  `graph.py`, not hardcoded.
- `test_scope_is_kinship_plus_one_hop` — the set equals blood plus affinal plus
  the parents of affinal people, against a hand-built graph.
- `test_scope_degenerate_root_is_the_root_only` — an absent root yields
  `{root_id}`.
- `test_scope_does_not_mutate_the_graph` — both counters are unchanged after a
  call.
- `test_counts_view_matches_the_set_view` — `total` equals the set's size, the
  components sum to `total`, and one memo entry serves both views.

`tests/test_byproduct_notes.py`:

- `test_out_of_scope_row_person_gets_node_facts_and_one_note` — the node, the
  row's facts and exactly one note survive a refused search slot.
- `test_note_lists_each_source_document_once_in_sorted_order` — the note text
  is the prefix, the separator and the sorted distinct URLs.
- `test_searched_person_never_gets_a_byproduct_note` — the searched-set
  exclusion holds even after a late re-scope.
- `test_byproduct_note_count_is_in_the_scope_artefact` — the returned count is
  the artefact's `byproduct_notes`.
- `test_byproduct_note_text_is_deterministic_across_runs` — two runs over the
  same documents produce identical note bytes.
- `test_ungated_run_writes_no_byproduct_notes` — the rollback skips the pass
  entirely.

`tests/test_ambiguity_fallback.py`:

- `test_flagged_ancestor_triggers_the_one_hop_affinal_sweep` — the spouses of
  the ancestor and their parents are admitted, and nothing beyond them.
- `test_fallback_respects_the_request_cap` — enqueues stop at the
  `session.request_count` delta bound, and an already-enqueued person finishes.
- `test_fallback_skips_a_split_identity_spouse_and_continues` — a neighbour the
  pop contract cannot serve (a split-off second wife with no default-key
  slot) is skipped at admit time without an enqueue, the sweep continues to
  her servable parents, and the artefact counts only the served searches
  (review required change 1, class (a)).
- `test_fallback_skips_a_default_key_collision_neighbour` — the collision
  form: the neighbour's default key resolves to a DIFFERENT write-once slot
  holder, so the candidate is skipped rather than enqueued to search the
  wrong person; the sweep continues (review required change 1, class (a) as
  a collision).
- `test_fallback_is_idempotent_per_ancestor` — a second iteration admits no
  duplicate.
- `test_fallback_records_provenance_counts` — `fallback_searches` and
  `fallback_cap` carry the scheduler's own numbers.
- `test_fallback_never_changes_identity_resolution` — no merge, split or
  comparison change follows a fallback search.
- `test_ungated_run_never_enqueues_a_fallback_subject` — the rollback leaves the
  scheduler inert.

`tests/test_crawl_alternate_surname_e2e.py`:

- `test_gate_refuses_and_retains_the_alternate_surname_enqueue` — under the
  default-on gate the M088 alternate-surname terminal subject resolves to no
  Person, is refused and retained, is counted in `excluded_candidates`, and
  the rollback restores the pre-gate serving (review required change 4's
  accepted residual, documented in section 3 and README's flag row).

`tests/test_scope_summary.py`:

- `test_scope_summary_fixed_key_order_and_arithmetic` — the nine keys appear in
  the fixed order of section 3.3, the components sum to `total`, and the
  payload is deterministic.
- `test_gate_off_writes_the_full_gate_state` — an ungated run writes
  `gate_scope` `full` with its own graph's counts.

### 13.3 Certificate and recall

`tests/test_m092_zero_miss_certificate.py`:

- `test_certificate_reports_the_gate_state` — a green report carries
  `gate_scope` in the gated set, and a `full` report is rejected.
- `test_certificate_scope_counts_are_arithmetic` — the four counts are
  non-negative integers whose components sum to `scope_total`.
- `test_gate_off_certificate_fails_the_gated_contract` — an otherwise-green
  report whose `gate_scope` is `full` fails the shared checker.
- `test_certificate_field_set_is_the_pinned_allowlist` — `_ALLOWED_FIELDS` is
  the pinned set plus exactly the five new names, and an unknown field still
  fails.

`tests/test_recall_scope_answer.py`:

- `test_out_of_scope_recall_answers_out_of_scope` — an unanchored and an
  anchored report whose identity lies outside the supplied scope both answer
  `out_of_scope` with the pinned reason text.
- `test_out_of_scope_recall_is_never_counted_as_still_missing` — the counts
  dict moves the case into `recall_out_of_scope` and leaves `still_missing`
  unchanged.
- `test_ungated_run_never_emits_the_out_of_scope_class` — with no scope
  supplied, the same reports keep their pre-gate answers.

Schema obligations the `REPORT_SCHEMA_VERSION` bump carries:

- `tests/test_review_harness.py::test_report_schema_version_bumped_for_the_out_of_scope_count`
  — the report says 5 and the counts dict carries the new key.
- `tests/test_review_harness_e2e.py::test_counts_carry_the_out_of_scope_recall_class`
  — the end-to-end report's pinned counts include the key and the version is 5.

## 14. Contract coverage audit

The audit is the closure check: a decision or a requirement with no row here
was dropped by the contract rather than deferred by it.

### 14.1 Decision coverage

| decision | what it settled | sections | implemented in |
| --- | --- | --- | --- |
| D-01 scope ring | the searched set is the subject, every degree-bearing blood relative, the blood relatives' recorded spouses and those spouses' recorded parents, over recorded edges rather than the export threshold | 1, 2, 2.1, 5.1 | S02 |
| D-02 exclusion semantics, amended | everything else is hard-excluded from search; an out-of-scope person keeps a node, row facts and a source note; an explicit out-of-scope `--search-subject` is refused loudly pre-flight by `crawl.EligibilityRefusalError` with non-zero exit, no request and no artefact; the narrow `--allow-out-of-scope-subject` override runs one terminal direct search and makes `gate_scope` three-valued | 3, 4, 6, 8.1 | S02 gate, S03 certificate |
| D-03 pop-time gate | the gate re-classifies at pop, the refused entry is retained, never deleted, and there is no separate re-promotion call | 3, 4, 4.1, 4.2 | S02 |
| D-04 default-on and the D085 memo | `CrawlConfig.blood_eligibility_gate` defaults to true with `--no-blood-eligibility-gate` as the rollback; one `_SCOPE_MEMO` entry keyed on the two existing version counters, no third counter, one entry serving set and counts | 3.2, 5, 5.1, 5.2, 5.3 | S02 |
| D-05 certificate and recall | five report fields read from the run's `_scope_summary.json` and never re-derived; the gate-state assertion that rejects a `full` certificate; the out-of-scope recall answer class with `REPORT_SCHEMA_VERSION` 4 to 5 and a grep-derived migration checklist | 8, 8.1, 8.2, 8.3, 9, 9.1, 13.3 | S03 |
| D-06 non-goal | the full-closure warm of order 2x10^5 live POSTs is deliberately unscheduled and reachable only behind the rollback | 10; boundary drafts section 5 | S04 records it |
| D-07 ambiguity fallback | a bounded one-hop affinal sweep for flagged ancestors under `ambiguity_fallback_max_requests` 96, measured on request deltas so INV-04 wins, with the three completeness statuses | 7, 7.1, 7.2, 7.3, 11.4 | S02, reported in S04 |

### 14.2 Requirement coverage

| requirement | what it demands | sections | implemented in |
| --- | --- | --- | --- |
| SCOPE-01 | hard exclusion at the single pop site, over the exact ring of section 2 | 2, 2.1, 3, 3.1, 10 | S02 |
| SCOPE-02 | default-on with `--no-blood-eligibility-gate` as the field rollback, plus the AGENTS.md boundary paragraph | 3.2, 10; boundary drafts sections 1 and 3 | S02 code, S04 landing |
| SCOPE-03 | the byproduct node with its row facts and one source note, never a search slot | 6, 6.1, 6.2 | S02 |
| SCOPE-04 | the bounded one-hop affinal fallback and the per-ancestor completeness vocabulary | 7, 7.2, 7.3 | S02, completeness report in S04 |
| CERT-01 | the certificate states its gate state and its scope counts, with the three-valued `gate_scope` | 8, 8.1, 8.2, 8.3 | S03 |
| DOC-01 | the AGENTS.md, README and ledger boundary language | boundary drafts sections 1 through 4 | S04 |

### 14.3 Artifact index

Files this contract creates:

- `docs/blood_scope_design_contract/01-SPEC.md` — this contract.
- `docs/blood_scope_design_contract/01-BOUNDARY-DRAFTS.md` — the six drafts S04
  lands, each marked as a draft not landed here.

Symbols and vocabulary the contract defines, with the section that defines
each:

| symbol or vocabulary | defined in |
| --- | --- |
| `CrawlConfig.blood_eligibility_gate` (bool, default true) and `--no-blood-eligibility-gate` (`store_false`, `dest="blood_eligibility_gate"`) | 3.2 |
| `CrawlConfig.ambiguity_fallback_max_requests` (int, default 96) | 3.2, 7.2 |
| `SearchQueue(..., eligible=...)`, `SearchQueue.excluded_names`, the `__bool__`/`__len__` split and the `IndexError` condition | 3.1 |
| `TIER_ORDER` with its five labels | 3.1 |
| `kinship.blood_scope_ids`, `kinship.blood_scope_counts`, `kinship._SCOPE_MEMO`, the memo key `(root_id, topology_version, identity_version)` | 5.1 |
| `crawl.EligibilityRefusalError` and the `--allow-out-of-scope-subject` override | 3 |
| `crawl.OUT_OF_SCOPE_NOTE_PREFIX` and the note's prefix, separator and sorted-URL grammar | 6.1 |
| `crawl.SCOPE_SUMMARY_SUFFIX` (`_scope_summary.json`), `crawl.write_scope_summary`, the six-key `_run_summary.json` payload left unextended | 3.3 |
| the nine scope-artefact keys in fixed order: `gate_scope`, `blood`, `affinal`, `in_law_parents`, `total`, `excluded_candidates`, `byproduct_notes`, `fallback_searches`, `fallback_cap` | 3.3 |
| the gate-state vocabulary `gated`, `gated-override`, `full` | 3.2, 3.3 |
| the five certificate fields `gate_scope`, `scope_blood`, `scope_affinal`, `scope_in_law_parents`, `scope_total` and the `_ALLOWED_FIELDS` allowlist | 8.1, 8.2 |
| the certificate producer `scripts/reexport_cache_only.py::_build_report` and the `--report-json` write path | 8.3 |
| `review_harness.STATUS_OUT_OF_SCOPE`, `review_harness.REASON_OUT_OF_SCOPE`, the `recall_out_of_scope` count and `REPORT_SCHEMA_VERSION` | 9.1 |
| the completeness vocabulary `parent-pair-cited`, `searched-exhaustively`, `still-ambiguous-after-fallback` | 7.3 |
| the certificate contract test `tests/test_m092_zero_miss_certificate.py` and the new `tests/test_recall_scope_answer.py` | 13.3 |

This contract is the Phase 2 implementation's only input and the Phase 3
certificate's only definition of scope, so a change to any section is a phase
re-plan, not an implementation choice.

