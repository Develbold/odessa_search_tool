# odessa_tool

A genealogy research aid for [odessa3.org](https://odessa3.org), a search
database for German-Russian / Bessarabian ancestry. Starting from one
person's given name and surname, it searches the site, follows relatives
mentioned in the documents it finds, and repeats the search for each new
relative it discovers -- building up a family graph as it goes.

Output:

- A **GEDCOM 5.5.1 file**, importable into [Gramps](https://gramps-project.org/).
- A **graph export** (GraphML, and optionally DOT/PNG) of everything
  found, including low-confidence candidates that didn't make it into the
  GEDCOM file -- useful for spotting extraction noise.
- A **CSV export** (one file for people, one for relationships) -- a flat
  spreadsheet view of everything found, evidence included.
- Two **kinship graph files** (a CSV of degree/removal/term per person and
  a Graphviz DOT of the blood-and-affinal core) written at crawl end; see
  [The kinship graph files](#the-kinship-graph-files). They carry real
  names and can be suppressed with `--no-kinship-graph`.
- A **tier histogram** (`<base>_tier_histogram.json`) written at crawl
  end: the people this run searched in search order with their tier, the
  per-tier counts, and the finished graph's per-person tier counts; see
  [The tier histogram](#the-tier-histogram). Like the kinship files it
  names people, so it lives in `--output-dir` and is never a tracked file.

**Agent access.** [odessa_mcp](https://github.com/Develbold/odessa_mcp) is a
companion MCP server that wraps this package and exposes a bounded, sourced
crawl to AI agents over stdio (`disclose`, `extract_start`, `extract_status`,
`extract_result`). It keeps the same polite-use posture -- required contact,
1 s request spacing, a one-shot confirmation token, a cross-process crawl
lock -- and returns each fact with its quoted source passage and document URL.
This repository remains the crawler, parser and exporter; odessa_mcp is the
agent-facing transport.

## Important: read this before running it against the live site

**odessa3.org's `robots.txt` disallows `/collections/`** -- and that is
exactly the path every real document and search result lives under. This
tool queries and fetches pages under that path anyway, on the basis that
this is intended for **low-volume, manually directed, personal
genealogical research** -- not indexing, mirroring, or redistribution of
the site's content.

To keep that true in practice, the tool:

- enforces a **request budget per run** (`--max-requests`, default 100)
  and a **minimum delay between requests** (`--delay`, default 1s),
- sends a **descriptive User-Agent** naming the tool and a contact you
  provide (`--contact`, required -- use a real way to reach you, e.g. an
  email address; it is never auto-filled from any account information),
- and **shows an explicit disclosure and confirmation prompt** before any
  network request is made (skippable with `--yes` for non-interactive
  use, but the warning is always logged).

**The request budget is not a hard cap, and you should know by how much
it can be missed.** When the budget runs out in the middle of a person,
the crawl finishes that one person rather than leaving them half
searched, and the requests it spends doing so are allowed through past
the budget. Finishing one person costs at most 3 queries x however
many categories the run searches, plus `max_docs_per_person` document
fetches (default 10): **a run can therefore issue up to
`3 * <categories searched> + --max-docs-per-person` requests more than
`--max-requests`**. By default that is all 16 categories x 3 = 48 search
requests plus 10 fetches = **58 requests**, i.e. 158 with the default
budget of 100. Narrowing the search with `--categories` shrinks it in
proportion: a single category costs 3 x 1 + 10 = **13**. This happens at
most once per run, because the crawl stops as soon as that person is
done.

With the cache on, the overshoot is usually smaller than that: restarting
the person's search replays whatever it had already fetched from disk
instead of re-fetching it. **`--no-cache` removes that mitigation
entirely** -- the restarted search re-issues every search request live,
every time, so the overshoot is the full bound described above (58
requests over the default 16-category/10-document shape, i.e. 158 total
with a budget of 100).

If you're not comfortable with this tradeoff, don't run it against the
live site -- or reach out to the site maintainers first and ask for
permission or a bulk-export/API option.

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,dot,tui]"
```

- `matplotlib` is a core requirement (installed automatically) for the per-person review graphs, which the explorer renders on demand.
- `dot`/`tui` extras are optional (nicer Graphviz graph exports, live
  status display); the core tool only needs `requests`,
  `beautifulsoup4`, `lxml`, `networkx`, `matplotlib`.
- `dev` extra is only needed to run the test suite (`pytest`,
  `python-gedcom` for the round-trip GEDCOM validation test).

## Usage

```bash
odessa-tool \
  --given Karl --surname Stumpp \
  --contact "you@example.com" \
  --max-tree-search-depth 1 --max-requests 50 \
  --village-filter Bessarab \
  --output-dir odessa_results \
  --formats gedcom graphml png
```

Key options:

| Flag | Meaning |
|---|---|
| `--given` / `--surname` | Starting person (required) |
| `--max-tree-search-depth` | How many relationship hops to follow out from the starting person (default 2). This is what bounds *sideways* spread: spouse and sibling links cost no generations at all, so a chain of marriages walks the whole village if nothing stops it |
| `--max-generations` | How many generations *above* the starting person to search (default 5). An ancestor further up is still recorded when a searched relative's document names them, it is just not searched in its own right. Descendants are deliberately not bounded by this -- following a line forward is limited only by `--max-tree-search-depth` |
| `--search-discovered-parents` | Extra relationship hops granted to a person named **only** by a parent cell -- a family-sheet `father:`/`mother:` grandparent row or a register Father/Mother column (default 1: one hop beyond `--max-tree-search-depth`). Such a person is otherwise created but never searched, so the children on their own family sheet are silently lost; the bound is still capped by `--max-generations` and `--max-requests`. `0` restores the pre-M042/S06 behaviour exactly (the rollback switch) |
| `--no-exact-suffix-identity-route` | Do not route an own-birth-data fact to an existing exact-suffix same-name identity (default: route). The rule only rejoins an identity key an earlier split already minted and never changes the matching tolerance; turning it off restores the pre-M060 default routing exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-death-before-family-reattach` | Do not move a family off a death-correct same-name identity onto the source-named adult identity (default: move). The pass only acts when the stated death puts the person under the minimum marriage age and every dated family event follows that death; turning it off restores the pre-M060/S06 shape exactly -- impossible child edges are withheld with a note, never moved, and the adult fragment stays split (the rollback switch) |
| `--no-concurrent-union-father-split` | Do not split a father with two recorded unions whose childbearing windows overlap (default: split). The split needs exactly two unions of at least two dated children each and refuses a serial remarriage, so a man who simply remarried keeps both wives; turning it off leaves the single fused father with both unions exactly as the crawl resolved it (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-cross-document-row-merge` | Do not merge two differently-named nodes that are one family-sheet row transcribed by two documents (default: merge). The merge needs an identical fully-dated birth (year, month and day), an identical recorded parent set, at least two other shared children, compatible place/death/sex data, no direct edge and no single document asserting both people; turning it off leaves both transcriptions as separate nodes exactly as the crawl resolved them (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-childlist-row-provenance` | Do not withhold a birth fact cited by a bare child-list row when it lands on an identity already holding a spouse edge from a different document (default: withhold). A bare child-list row is an empty surname cell followed by two or more names -- a sibling list from some other family's sheet that names nobody -- so its birth data must never fuse onto a spouse identity whose own row states none; the person node is kept with an explanatory note and her spouse edge is untouched. Turning it off restores the pre-M063 pass-through exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-surname-harvest-guard` | Do not restrict a person's surname set to the own-cell surname and a recorded marriage partner's surname (default: restrict). The `geb. X`/`verh. X` accumulator reads markers anywhere in a document, so surnames from remarks and neighbouring families' rows can land on a node; the guard removes them, keeps the node with an explanatory note naming the count only, and never touches the identity key. Turning it off restores today's full harvest exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-source-less-mint-guard` | Do not withhold the identity splits the mint guard blocks (default: withhold). Two kinds of fact must not create a competing same-name node: one that carries no source document of its own (nothing in the record evidences its datapoint) and one whose stated birth data positively agrees with the existing default identity (it is evidence of the same person). Either way the fact stays on the existing default identity with an explanatory note (INV-03); an agreement that is ambiguous -- the birth datum agrees while a differently dated death event disagrees -- is withheld the same way and left as a reviewable source-disagreement note. Turning it off restores today's minting exactly -- each of those facts splits off its own identity (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-parent-statement-identity-guard` | Do not compare parent statements before splitting a child onto a pair-specific identity (default: compare). The third-parent split otherwise compares the resolved parent *node ids*, so the same two parent names -- with the same birth data stated on the row -- can read as a different family merely because one lookup answered with a duplicate node, and two mentions of one record then mint competing child identities. The guard compares each parent cell exactly as the row states it (canonical name plus that row's birth year and place, persisted on the child's parent edges at record time so a later merge of a parent node cannot change it): identical statements mint nothing -- the extra parent stays unlinked with an explanatory note and one name-free `[parent-statement]` log line -- while a genuinely different pair still splits exactly as before. Turning it off restores today's node-id comparison exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-agreeing-suffix-rejoin` | Do not rejoin an extraction-derived identity suffix to an unsuffixed default identity that already states the same birth data (default: rejoin). Extraction's within-document same-name split suffixes one row from that row's own birth data so two same-named rows of one document cannot merge; the suffix is document-local, not a claim that a person recorded from another subject's pass is someone else. When a document is re-parsed under a second subject (subject matching is name-only across the document), the first-listed same-named row wins the unsuffixed slot and a later row the graph already holds as its default can receive a birth-data suffix, minting a duplicate node for one real person (four exported records for three people). The rejoin drops such a suffix when the default identity states exactly the same birth data (the machinery's own year/place comparisons, never a heuristic), and it stops the exact-suffix rejoin from shadowing that agreeing default; a different year or place, missing data, or no default keeps the suffix exactly as before. Turning it off restores today's routing exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-residual-same-statement-merge` | Do not merge duplicate identities whose parent statements agree while their parent nodes differ (default: merge). The duplicate-merge predicate compares parent sets by resolved node ids, so two same-named children whose parents are the same people stating the same birth data stay split forever once those parents duplicated into two nodes. The relaxation lets such a pair fall through to the vital-data, anchor and redundancy checks instead of refusing on the node difference, and the concurrent-union and fused-spouse markers still refuse it; turning it off restores today's node-id refusal exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-day-level-birth-tolerance` | Do not tolerate a same-year day/month birth difference when merging duplicate identities (default: tolerate). Two sheets transcribing one person can disagree by a day or a month; the predicate otherwise compares the stated dates on year, month and day, so the pair reads as incompatible and stays split. The tolerance compares the dates on year alone, so a same-year pair merges; a different year or a conflicting place still refuses, and the fused-spouse/concurrent-union markers outrank it. Turning it off restores today's year+month+day comparison exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-parent-edge-rederivation` | Do not re-derive a dropped parent edge from a same-`stable_id` sibling node (default: re-derive). The duplicate-`stable_id` census surfaces one person as two nodes with the same content stable id (same name, birth and death) and the same recorded spouse where one node carries a father and a mother cell and the other's father-or-mother cell is empty: that empty cell is a parent edge dropped on the split-off node, not a parent disagreement, because the different-parent split requires **both** nodes to state a parent and for the two to differ. The pass copies the fuller node's edge (its evidence and row statement) onto the partial node before the duplicate merge re-runs, so the pair becomes parent-set equal and collapses; it needs a strict name-key subset with at least one stated parent, and never acts on a parentless node, a differently stated parent, a pair with no shared spouse, or a pair the concurrent-union/fused-spouse/death-before-family guards keep apart. Turning it off leaves the empty cell exactly as the crawl resolved it (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-parent-cell-reattribution` | Do not re-attribute a shifted parent cell (default: re-attribute). A parent cell's role is the sex its labelled column states (never guessed from the name), and sex is a statement-backed fact, so a name recorded in the wrong cell -- the mother's name in the father cell, or the father's in the mother cell -- leaves its node holding **both** sexes while only the merge winner (whichever document arrived first) decides the exported HUSB/WIFE slot. When exactly one stated value is corroborated by a document that also places the child's other parent in the **complementary** cell (a complete, self-consistent couple) and the other value has no such companion, the winner moves to the corroborated one, so the name is re-attributed to its correct cell. It never adds, removes or re-points an edge and never drops a person, and it never compares names for similarity: both-sides corroborated, neither corroborated, a parent with only one stated cell, a child with fewer than two recorded parents and a value that already wins are left exactly as the crawl resolved them, so a genuinely different parent name stays put. Turning it off keeps whichever cell the crawl recorded first (the rollback switch, see [How relationships get established](#how-relationships-get-established)), including a pair that is still same-sex after the repair -- that pair exports as a same-sex HUSB/WIFE FAM with its review note |
| `--no-same-content-duplicate-merge` | Do not collapse same-name identities that the same-content evidence proves are one person (default: collapse). The evidence is one of three named positive links, all compared with the machinery's own rules and never by name similarity: identical complete birth data (year, month and day) plus a compatible place; a family-less fragment whose recorded parent names are a subset of the fuller node's (a dropped parent cell, not a different statement); or two family-bearing nodes whose recorded families are the two halves of one union (one holds the spouse edge, the other the children of that same co-parent). A direct edge, a differing stated parent name, a differing year/place/sex, two distinct dated death events, the concurrent-union and fused-spouse splits, and a third data-bearing account the fragment could equally restate all still refuse. A moved spouse edge more than a plausible generation away is withheld on the survivor rather than created. Turning it off restores the legacy duplicate predicate and skips the final post-withhold merge run (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-spouse-generation-conflict` | Do not withhold a marriage whose two same-surname grooms are ancestor and descendant of each other and whose two marriages are dated within one year (default: withhold). Name-only matching can resolve a marriage register's groom to his own father when father and son share the surname, so one register event reads as a bride married to **both** a father and his son in the same year. That shape is structural and comes from the sources themselves: the two grooms share a canonical surname, stand ancestor/descendant of each other in the recorded parent-child graph, and both marriages state a year within one. The guard withholds the later union -- no marriage, no spouse edge, all three `Person` nodes kept with a reviewable note naming the collision (`INV-03`) and one name-free `INFO` line -- while serial remarriage years apart, a missing year on either side, an unrelated same-surname pair and a different-surname pair all take the ordinary path untouched. Turning it off restores the pre-M069 recording exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-ambiguous-parent-spouse-guard` | Do not withhold a parent-child or spouse edge whose parent/spouse cell names a recorded identity **only by shared name** while the row's own stated child data contradicts that identity (default: withhold). A cell that states no birth data of its own can only resolve through the name key (`INV-02`, never edit distance); when the row's own child birth year makes the resolved identity's recorded birth/death data impossible, the cell names some other, unrecorded person, so the row records no parent-child edge to that identity and no spouse edge between its two cells. Both `Person` nodes stay with a reviewable note (`INV-03`) and one name-free `[parent-spouse-cell]` `INFO` line carries the reason code and the two ids only. A cell that states its own birth data, and a row that states no child birth year, are untouched (absence of evidence is not a contradiction). Turning it off restores the pre-M097 linking exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-cross-row-family-guard` | Do not refuse a cross-row father/mother pairing in the exported families (default: refuse). A register row states its child and parents in independent cells, and a family sheet states one couple for its block; `families()` used to union **every** recorded parent of a child into one inferred FAM, so a father cell quoted from one row and a mother cell quoted from a different row exported as a married couple. The guard groups a child's parents by the source scope their parent-child edges were quoted from (the same register row, or the same family-sheet block) plus any recorded spouse pair: two parents from different scopes are never paired unless the graph already records their marriage. Each row's own parent keeps its own family, and both `Person` nodes and both edges survive (`INV-03`); one parent, one shared scope and an unscoped edge all keep the ordinary grouping (absence of a second scope is not evidence of a different row). Turning it off restores the pre-M097 union of every recorded parent exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-atomic-row-attribution` | Do not refuse a parent-child edge whose row states no birth data for the child while the child identity is dated by a **different** row (default: refuse). When several same-named rows resolve onto one identity, fact attribution stays atomic per row: a row may supply parents only when it also states the child's own birth data, or when no other row dated the identity. Otherwise the identity's birth date would come from one row and its parents from another, and a parent cell that names its parent **only by name** cannot pick the right same-named person -- it would resolve to a stranger or mint a fresh one. The guard records no edge (therefore no exported family), keeps the child's date, keeps both `Person` nodes with a reviewable note (`INV-03`), and logs one name-free `[atomic-row]` `DEBUG` line. A row that states the child's own birth data, a data-backed parent cell, and an identity no row dated are untouched (absence of evidence is not a mismatch). Turning it off restores the pre-M097 linking of the mixed-row shape exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-register-variant-dedup` | Do not rejoin two register volumes' transcriptions of one child into one identity (default: rejoin). Two volumes can transcribe the same child under two different *document-local* identity suffixes (one volume keys the child on its resolved parent pair, another on a birth-year collision suffix, or on nothing), so the same child was minted twice; when one row's parent edge is then refused by an ordinary gate, the second identity kept only the other parent and exported as a mother-only **half family** beside the child's real family, and the post-crawl merges could not repair it (they require the recorded parent *sets* to agree). At identity-mint time the crawl now compares the row's own stated content -- name key, **full** birth date, birth place and the two stated parent names -- and a match joins the identity already minted in this run. Exact canonical equality only: a differing day, a differing place, a year-only date, a missing place or a different parent pair never merge, and a row that does not state every part derives no key at all (`INV-02`). The rejoin logs one name-free `[register-variant]` `INFO` line (person id and an opaque digest). Turning it off restores the pre-M097 routing exactly (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--no-impossible-fact-withholding` | Do not withhold an impossible stated fact (default: withhold). A death **date** before the birth date (including within one year, e.g. birth 14 Dec 1907 / death 2 Jan 1907) and a birth year later than **every** dated child cannot belong to that person; the pass rejects the fact while keeping the person, the other facts and the surviving edges (`INV-03`), with a reviewable note and one name-free `[family-consistency]` ledger line. The retraction is deliberately narrow: a second document restating the fact corroborates it, and at least two children citing two independent documents must contradict it. A withheld parent-child edge never suppresses an otherwise-supported death fact: the death-before-family pass reads a withheld child's stated birth before deciding the whole family follows the death, and a death-before-birth decision defers when the **birth** is the side the children prove false. Turning it off restores the pre-M097 behaviour exactly -- the year-only death-before-birth withhold still runs, the birth-after-children retraction and the full-date comparison do not (the rollback switch, see [How relationships get established](#how-relationships-get-established)) |
| `--strategy` | Search order: `ancestors-first` (default), `direct-first`, or `bfs`. `ancestors-first` is a two-phase crawl: it climbs the direct ancestor line oldest-first (great-grandparent before grandparent before parent) up to `--max-generations`, then searches the descendants of those oldest ancestors within the remaining request budget, so it searches more people than the rollbacks. `direct-first` searches the direct line before collateral relatives -- ancestors first, then descendants, then siblings, spouses, and cousins; `bfs` is the plain breadth-first hop order the tool used before. `direct-first` and `bfs` search exactly the same people as each other, and all three honor `--max-tree-search-depth`, `--max-generations` and `--search-discovered-parents` |
| `--no-blood-eligibility-gate` | Restores the pre-gate traversal: every marriage-reachable person is searched again, i.e. the full-closure shape (default: gate on). Use it for a deliberate full-closure run, not an ordinary one; the gated ring measured 467 people against 3,714 searched at full traversal (an 8.0x request reduction), which is why the gated posture is the default |
| `--allow-out-of-scope-subject` | Admit an explicit `--search-subject` whose person is outside the blood-affinal ring as a terminal direct search instead of refusing the run pre-flight (default: refuse). The subject's own facts are searched; relatives its documents name are recorded but never enqueued, and the scope artefact records `gated-override` |
| `--ambiguity-fallback-max-requests` | Request cap for the bounded one-hop affinal ambiguity fallback (default 96; `0` disables it) |
| `--max-requests` | Request budget for the whole run (default 100) -- not a hard cap: a run can go up to `3 * <categories searched> + --max-docs-per-person` requests over it (58 by default, 13 with a single `--categories`), see above |
| `--delay` | Minimum seconds between requests (default 1) |
| `--max-docs-per-person` | How many not-yet-fetched documents to open per person (default 10). A document already fetched for someone else is re-read for free and does not count against this |
| `--categories` | Only search these search categories, named as the site's search page shows them (default: all 16). Matched case-insensitively against any part of the name, so `--categories bessarabian` picks "Bessarabian Collection"; a name matching nothing, or more than one category, is an error listing the valid names. Each category costs 3 requests per person, so this is the single biggest lever on how expensive a run is |
| `--no-proximity-search` | Do not add ODESSA's proximity query (`<given> w/175 <surname>`) to the two exact name orders (default: add). The proximity query is what reaches a person named only by a given name on someone else's record -- a bare child row on their parents' family-group sheet, where the family surname appears on the parents' rows but never next to the child, so neither exact phrase exists in the document. Turning it off restores the two-query search exactly |
| `--no-derive-child-search-subjects` | Do not derive a surname-less family-sheet child's own (given, family surname) name pair and search it as a terminal direct subject (default: derive). A bare child row names no surname, so the family sheet is the only place the pair can be derived; the child is then searched for its own facts exactly like an explicit `--search-subject` or a review recall seed -- its relatives are never enqueued, so the run's traversal is otherwise unchanged. The derivation is subject-relative and placeholder-guarded. Turning it off skips the derived searches (the rollback switch); the placeholder-aware family-surname recovery this milestone also carries in extraction is unconditional and stays |
| `--no-alternate-surname-search` | Do not search a searched person's recorded alternate surname as a terminal direct subject (default: search). A person whose record states a `geb.` (maiden) or `verh.` (married) surname is searched again under that alternate exactly like an explicit `--search-subject` or a review recall seed -- its relatives are never enqueued, so the run's traversal is otherwise unchanged. Names are compared exactly (canonical spelling), never by similarity. Turning it off restores the pre-M088 crawl exactly (the rollback switch). Note: combined with the default-on blood-eligibility gate the alternate-surname subject is refused and retained (the identity index is write-once under the primary surname, so the alternate name resolves no person and the pop-time gate does not admit an unresolvable name); the pre-gate serving is restored by `--no-blood-eligibility-gate` |
| `--village-filter` | Keep only hits mentioning this place (repeatable) |
| `--contact` | Your contact info, sent in the User-Agent (required) |
| `--yes` | Skip the interactive robots.txt confirmation prompt |
| `--no-fetch-documents` | Only use short search-result snippets, never fetch full documents. Snippet hits contribute name mentions but no relationship edges (a snippet cannot prove whose relationship it states) |
| `--no-verdict-migration` | Do not re-anchor this run's review-verdict sidecar onto the fresh export's fact ids (default: re-anchor). After the review export is written, a sidecar that exists is migrated by appending one record per judgment whose stored fact id has shifted -- existing lines are never rewritten or deleted -- and the `checked`/`appended`/`skipped`/`unmatched` counts are logged. Idempotent: a second run appends nothing. Turning it off restores the pre-M066 behaviour exactly, leaving re-anchoring to the offline scripts below (the rollback switch, see [Carrying verdicts across a re-crawl](#carrying-verdicts-across-a-re-crawl)) |
| `--kinship-detail` | After the always-on crawl-end kinship census, also log one line per person with their kinship degree, term and name. Off by default because those lines carry names |
| `--no-kinship-graph` | Skip the two kinship graph files every run otherwise writes (`<base>_kinship.csv`, `<base>_kinship.dot`). Both carry real names; suppress them for a run whose output leaves the machine. The census log is unaffected |
| `--no-place-enrichment` | Write every GEDCOM `PLAC` as the bare historic name only -- no `MAP/LATI/LONG` coordinates and no `current name:` note from the curated place-enrichment dataset. Enrichment is on by default; this restores the pre-enrichment writer byte-for-byte |
| `--gedcom-kinship` | When `gedcom` is exported, also write `<base>_kinship.ged` -- the blood-relatives family closure: the origin, blood relatives and their spouses plus the rest of every family they sit in, so no FAM record is left partial (632 people on the reference corpus). Off by default; the full and linked GEDCOMs are written exactly as before |
| `--gedcom-blood-relatives` | When `gedcom` is exported, also write `<base>_blood_relatives.ged` -- only the origin, blood relatives and their spouses, with **no** family closure, so a spouse's own parents stay out (407 people on the reference corpus). Off by default; combines freely with the other GEDCOM flags |
| `--gedcom-blood-spouse-parents` | When `gedcom` is exported, also write `<base>_blood_spouse_parents.ged` -- the blood-relatives set plus every parent of a spouse, so a spouse does not appear with no family of origin (463 on the reference corpus). This is *not* a superset of `_kinship.ged`: the kinship closure already reaches those parents through the family they share. Off by default |
| `--gedcom-blood-spouse-parents-closure` | When `gedcom` is exported, also write `<base>_blood_spouse_parents_closure.ged` -- the family closure of the blood-spouse-parents set, so every FAM record stays whole (749 on the reference corpus). Off by default |
| `--gedcom-export-all` | Shorthand for the four opt-in scope flags above: with `gedcom` among `--formats` (the default), write every GEDCOM file in one run -- the default full and linked files plus `<base>_kinship.ged`, `<base>_blood_relatives.ged`, `<base>_blood_spouse_parents.ged` and `<base>_blood_spouse_parents_closure.ged`. Equivalent to passing `--gedcom-kinship --gedcom-blood-relatives --gedcom-blood-spouse-parents --gedcom-blood-spouse-parents-closure` together. Off by default |
| `--formats` | Any of `gedcom graphml dot png csv review` (default: `gedcom graphml csv review`). `review` adds the machine-readable review index plus the documents store described under [The review export](#the-review-export) below; pass `--formats gedcom graphml csv` to skip it |
| `--review-only` | Write only the review export -- equivalent to `--formats review`. Skips GEDCOM, GraphML, CSV, DOT and PNG, including the linked GEDCOM. A conflicting explicit `--formats` list -- anything other than the default list or `review` itself -- is refused with a usage error, never silently overridden |
| `--tui` | Show a live status block instead of scrolling log lines (see below). Needs the `tui` extra |
| `--cache-dir` | On-disk HTTP response cache directory (default `.odessa_cache`), shared across runs/output dirs |
| `--no-cache` | Disable the cache entirely -- always fetch live, never read or write it. Also makes the `--max-requests` overshoot worse (see above) |
| `--refresh-cache` | Ignore cached responses (always fetch live) but still overwrite the cache with fresh results |

Output files land in `--output-dir` (default `odessa_results/`), named
after the starting person, plus a timestamped log file.

### The kinship census

Every run ends its log with one read-only `Kinship from <root>:` census
block computed from recorded parent-child edges only (spouse and sibling
edges never confer blood kinship): how many people are blood relatives,
how many are spouses of blood relatives, how many are connected only
through marriage, and how many are not connected at all. It then lists
the blood-relative degree table (`1: <count> (<term>)  2: ...`) and how
many people are reachable by more than one degree -- endogamy and pedigree
collapse are real in these records, so the minimum degree is kept and that
count says how many classifications are a floor rather than a unique
answer. The census changes nothing: identical people, relationships,
requests and search order as without it, and it can never fail a run.
`--kinship-detail` additionally logs one line per person
(`degree=<d> removal=<r> term=<term> <name>`, or `degree=-` when there is
no blood path), sorted by degree, removal, given and surname. It is opt-in
because those lines put real names in the log; the census block itself
carries counts only.

### The kinship graph files

Every run also writes two files next to the other exports (both derived
from the same classification as the census log):

- `<base>_kinship.csv` -- one row per person in the graph (everyone the
  crawl found), with the columns
  `id,display_name,given_name,surname,degree,removal,kinship_type,affinal,in_origin_component,path_count`.
  `degree`/`removal` are the MRCA consanguinity numbers and are empty for
  anyone with no blood path; `kinship_type` is the term (`self`, `parent`,
  `child`, `sibling`, `first cousin once removed`, `affinal`,
  `unrelated`, ...); `affinal` marks a spouse of a blood relative;
  `in_origin_component` is the undirected connected flag (marriage and
  sibling edges count there, unlike blood kinship); `path_count` is the
  number of distinct `(degree, removal)` paths recorded -- 1 for an
  unambiguous relationship, 0 without a blood path, and more when
  endogamy/pedigree collapse gives several degrees. Rows sort with the
  origin and closest blood kin first (degree, then removal, then surname,
  given, id), so the file opens usefully in a spreadsheet.
- `<base>_kinship.dot` -- a radial Graphviz `digraph kin` for
  drawing the kinship core: the origin plus every blood relative and
  every spouse of a blood relative. The search person sits at the centre
  and each kinship degree is a concentric circle around them, with that
  ring's people sorted (term, surname, given, id) and spread evenly around
  the circle; an affinal spouse sits one ring beyond their closest blood
  spouse, i.e. at their own shortest-path distance. Each node is labelled
  `<display name>` on one line and the kinship term on the next, and
  carries a `kinship_type="<term>"` attribute for filtering. Positions are
  written as pinned `pos="x,y!"` attributes under `layout=neato`, so
  `dot -Tpng` and friends render the circles rather than re-ranking the
  graph; `overlap=voronoi` and `splines=true` keep it legible without
  moving a pinned node. The chart is a spokes-only star: exactly one
  unlabelled edge runs from the search person to each relative, and no
  edge joins two relatives. The ring a node sits on already encodes its
  kinship degree and each node's `kinship_type` carries the term, so
  relationship edges would only turn the star into a family-tree web. The
  crawl log's `N edges` therefore reports `nodes - 1` spokes. The measured
  reference-corpus export draws 407 nodes and 406 spokes -- one spoke per
  blood or affinal relative beyond the search person, i.e. `nodes - 1` --
  with zero edges between relatives. People with no blood or affinal tie are
  deliberately omitted from the DOT (they are often the majority and would
  make it unrenderable); they are still in the CSV.

Both files are **personal-data artefacts**: they carry real names and are
written into `--output-dir` like the other exports, so treat them with the
same care. `--no-kinship-graph` suppresses both for a run whose output
leaves the machine; the crawl and the census log are unchanged either
way. A write failure is one `WARNING` and never fails the run.

### The tier histogram

Every run also writes `<base>_tier_histogram.json` into `--output-dir`
next to the kinship files. It is the durable record of **tier ordering** --
the search-order tiers used to be observable only in the log stream (the
per-pop `[depth N] Searching for <name> (tier: ...)` lines), which nothing
could diff or compare. It is a **personal-data artefact** in the same class
as the kinship files (the `search_order` detail repeats the display names
the run log already printed), so it lives in `--output-dir` and is never a
tracked file; the count blocks themselves carry no names.

Two views, because they answer different questions:

- `search_order` / `search_tiers` -- every person this run actually
  searched, in pop order, with the tier they were served at, plus that
  sequence's histogram. This is the run's ordering metric: under the
  default ancestors-first strategy the tier is the queue's classification
  at pop time, so a late-discovered ancestor that re-promotes a pending
  entry shows up exactly as it was served.
- `graph_tiers` / `graph_people` -- the finished graph's per-person tier
  counts (`self`, `ancestor`, `descendant`, `collateral`, `unconnected`),
  from `PersonGraph.lineage()`. Every tier key is always present, so a
  zero is a measurement, not a missing key. These are whole-graph totals,
  so two strategies that end with the same people in the graph report the
  same numbers here; the acceptance comparison reads `search_tiers`.

The keys are also written in that fixed order with two-space JSON
indentation, so a re-run of an unchanged crawl produces byte-identical
content. `scripts/compare_search_order.py` reads this artefact for both
of its runs instead of hand-parsing the log lines, which is why the
numbers it prints match what a later reader sees on disk. A write failure
is one `WARNING` and never fails the run, like the kinship writers.

### GEDCOM export scopes

The GEDCOM export is a family of explicit populations. Every run with
`gedcom` among `--formats` writes two files by default, unchanged from
before these scopes existed:

- `<base>.ged` -- **full**: every person the crawl found.
- `<base>_linked.ged` -- **linked**: only the search subject's own
  connected component. Same-named people whose documents never linked
  back to the subject are dropped here and kept in the full file.

Four further scopes are opt-in and purely additive: the two default files
are written byte-for-byte as before, and the flags combine freely.

| export | flag | file | content |
|---|---|---|---|
| blood-relatives | `--gedcom-blood-relatives` | `<base>_blood_relatives.ged` | the origin, blood relatives and their spouses -- **no** family closure, so a spouse's own parents stay out |
| kinship (blood-relatives closure) | `--gedcom-kinship` | `<base>_kinship.ged` | the blood-relatives seed plus the rest of every family it sits in, so no `FAM` record is left partial |
| blood-spouse-parents | `--gedcom-blood-spouse-parents` | `<base>_blood_spouse_parents.ged` | the blood-relatives set plus every parent of a spouse, so a spouse is not exported with no family of origin |
| blood-spouse-parents closure | `--gedcom-blood-spouse-parents-closure` | `<base>_blood_spouse_parents_closure.ged` | the family closure of the blood-spouse-parents set |

`--gedcom-export-all` selects all four opt-in scopes at once, so a
single run with `gedcom` among `--formats` writes all six files above.
It is a spelling convenience over the four flags, not a separate export
mode: the same `gedcom` format gate applies, and the full and linked
files are still the two defaults.

The export-content overview (planning census for the reviewed corpus):

| export | people | content |
|---|---|---|
| full | 6,154 | all people |
| linked | 4,344 | origin component |
| blood-relatives | 407 | blood + spouses |
| kinship (blood-relatives closure) | 632 | + family members |
| blood-spouse-parents | 463 | blood-relatives + spouse parents |
| blood-spouse-parents closure | 749 | + family members |

The name-free per-file validator record -- including the exact
`INDI`/`FAM`/`SOUR` counts, the expected duplicate-tag counts and the
owed live re-run -- is in `docs/open_tasks.md` section 49.

**`_SID` vs `_STID`.** Every `INDI` carries two identity tags. `_STID` is
the cross-crawl *content* id (name key plus stated birth/death data), so
two same-named people with no disambiguating data legitimately share one:
it binds a record across crawls, not within a file. `_SID` is the graph's
`P<n>` handle, emitted immediately after `_STID`; it is unique within the
file, so a consumer that must address one exact record uses `_SID`.

**Kinship tags.** Every `INDI` in every export -- default and opt-in --
carries `_KINSHIP`, `_AFFINAL` and `_CONNECTION` against the crawl origin
(`_KINSHIP` is `blood`, `affinal`, `unrelated` or `disconnected`;
`_CONNECTION` names the non-blood connection category). Blood records also
carry `_DEGREE`, `_REMOVAL` and `_KINSHIP_TYPE`; the other classes do not.
A human-readable `NOTE` line repeats the same classification in the kinship
CSV's vocabulary, so a Gramps reviewer reads `first cousin (degree 4,
removal 0)` rather than a tag name.

**Place enrichment.** By default every GEDCOM `PLAC` value the curated
`place_enrichment.json` dataset resolves carries its enrichment as GEDCOM
5.5.1 place structure: the historic name stays the `PLAC` value (the name
as recorded at the time of the event), coordinates land under
`MAP`/`LATI`/`LONG` as cardinal-prefixed decimals (`N`/`S`/`E`/`W`), and the
current name -- which has no standard GEDCOM tag -- is a `NOTE` with a
`current name:` prefix.

```
2 PLAC Neu Arcis
3 MAP
4 LATI N46.0772
4 LONG E29.5006
3 NOTE current name: Vyshniaky
```

`--no-place-enrichment` restores the bare-name writer byte-for-byte.
Enrichment is export-only: it changes no crawl behaviour, no request and no
graph content.

**Validating an export.** `scripts/validate_gedcom.py` is the single
read-only health surface for a written file: it reports `INDI`/`FAM`/`SOUR`
counts, duplicate `_SID` errors, duplicate `_STID` warning groups and every
dangling reference, exits 0 when every file is ok, 1 when any file has an
error and 2 on a usage/IO error, and accepts `--json` for scripting. It
never writes the file.

```bash
python3 scripts/validate_gedcom.py odessa_results/<base>*.ged
```

### Diffing and versioning exports

Every GEDCOM this tool writes carries a `1 NOTE tool-sha <full-git-sha>`
header line identifying the exact code that produced it, so an export can
always be traced back to its version. The stamp is a standard GEDCOM `NOTE`
rather than a custom tag, so Gramps imports the file without a "Line ignored
as not understood" warning. It is deterministic -- the run's wall clock is
deliberately *not* written into the file -- so a re-run of the same checkout
stays byte-identical. The run date lives in the *filename* instead:
each written GEDCOM is also copied into `<output-dir>/history/` as
`<stem>_<YYYY-MM-DD-HHMM>_<sha12>.ged`, so successive runs accumulate a
dated, sha-tagged history of every export scope (full, linked, and whichever
opt-in scopes the run wrote).

Diff any two exports -- e.g. before and after a code change or a re-crawl --
semantically:

```bash
odessa-diff before.ged after.ged
```

(`python3 scripts/gedcom_diff.py before.ged after.ged` runs the same command
straight from a checkout, without the install.)

The diff keys individuals by their stable `_STID` tag and families by their
parent pair, so the `P<n>`/`_SID` renumbering a plain text diff reports as
spurious changes is ignored; only real additions, removals and field changes
surface (birth date corrected, a death event added, a child gained). Pass
`--json` for a structured report, `--unified` for the raw line-level diff,
and `--exit-code` to make a shell script fail when the files differ. The
script is read-only and never writes either file.

### Emigration remarks

A children-row cell that reads `to <Destination>` (or `nach <Destination>`)
-- `to Canada`, `nach Kaukasus` -- is an **emigration remark, not a birth
place**. The extractor stores it as an `emigration_destination` fact with
the verbatim register row as evidence, so it never lands in `birth_place`.
A genuine `<Village>, Caucasus` birth place and a `d. <year> in Siberia`
death place keep their existing reading; only the remark shape migrates.

Where it surfaces:

- The review explorer renders an `emigration` section beside the derived
  facts -- one correctable row per document claim (destination, verbatim
  row, citing document, winner badge), with a `conflicting destinations`
  badge when the documents disagree. The derived fact is corrected through
  the same verdict route as the vital facts.
- The GEDCOM export writes one `1 EMIG` event per distinct stated
  destination: `2 TYPE Emigration to <destination>`, `2 NOTE` per verbatim
  row, the shared `2 SOUR` citations, and `2 PLAC` only when that same row
  recorded a departure place. A person with no emigration statement is
  exported byte-identically to before.

A corpus-wide audit is `scripts/m062_emigration_census.py`: it reads a
replay's review export (counts only, no names) and prints the destination
class distribution, the `to <Destination>` birth-place leak check over the
review index, the people CSV and the GEDCOM `2 PLAC` values, and the
replay's own cache/live-request provenance. A replay that served cache
misses is reported `DEGRADED` with its miss count and its measurements
suppressed -- a partial corpus is never printed as a corpus figure. The
recorded distribution and the owed operator run are in
[`docs/open_tasks.md`](docs/open_tasks.md) section 74.

### The review export

When `review` is among `--formats` (it is by default), the run also
writes a self-contained review session into `--output-dir`:

- `<base>_review.json` -- the machine-readable review index. For every
  person it lists the vital facts that were extracted (birth/death year
  and place, sex), each with the document URL the value came from and
  the evidence snippet that matched. For every relationship edge it
  carries the full Evidence (document URL, matched pattern name, search
  name, search category, snippet text). For every recorded marriage it
  carries the year/place provenance. Each reviewable item has a stable
  **fact id**: person facts are `<person id>/<field>` (e.g.
  `P3/birth_year`), relationship edges are
  `rel/<type>/<person a>/<person b>/<12-char digest of url|pattern>`
  (e.g. `rel/spouse/P1/P4/9a8b7c6d5e4f`), and marriages are
  `marriage/<person a>/<person b>/<field>` (e.g.
  `marriage/P1/P4/marriage_year`). The ids are deterministic -- the same
  input produces the same ids -- so a review tool or replay harness can
  record a verdict against a fact id and find the same fact again later.
  Since `schema_version` 2 the index also carries, beside each person's
  derived `facts` (still one winning value per field, with that winner's
  citation), a `statements` list: one entry per distinct
  `(field, value, document)` claim the crawl read, in arrival order, with
  the raw stated text (never a normalized scalar), the citing document,
  its matched evidence rows, the statement's in-run and cross-crawl ids,
  and a `winner` flag naming the claim that supplied that field's derived
  value. A document that disagrees is therefore visible instead of
  silently losing the merge.
- `<base>_review_documents/` -- one stdlib-JSON file per document the
  crawl processed, named `sha1(url).json`. Each file holds the raw
  response text of the document (`kind: "document"`); for a cited URL
  that was never fetched as a full document, the search-result snippet
  the engine actually processed (`kind: "snippet"`); and a cited URL
  whose text was never held gets only an index entry (`kind: "absent"`,
  no file) -- the gap is visible, nothing is invented.
- **No export-time graph store.** The review export deliberately does
  **not** render a family SVG for every person. That render is the
  dominant export cost (roughly 100 ms per family-edged person, minutes
  on a real corpus), and a review session usually opens only a handful
  of people. Instead the explorer renders a person's immediate-family
  SVG **on demand** from the review index the first time that person's
  page is opened, and caches it in memory for the rest of the session.
  Nothing is written to the export directory. The sheet is the same
  deterministic layout as before: parents on the top row, the person
  centered with siblings to the left and right, the spouse heading the
  children's row below, name labels spaced by their painted width, and
  every node a live link to that person's page (see the "Open a
  person" bullet below). A person with no recorded family edges shows
  an honest note instead of a broken image. An older export that still
  carries a `<base>_review_graphs/` directory (including the pre-M008
  static `P<n>.png` images) keeps serving those files byte-for-byte;
  its presence is simply optional now.

The store is deliberately independent of the `.odessa_cache` response
format: reading a review session needs no cache access and no network. A
fresh copy of `odessa_results/` **is** a complete review session -- every
extracted fact, the exact text it was extracted from, and the URL it came
from.

Re-running the export writes no graph files at all. (The exporter still
supports an explicit `review_graphs_dir` for callers that want a static
store, and that path keeps the content-hash re-render skip; the CLI does
not use it.)

Every stored document is the complete response text -- nothing is
trimmed, so every cited evidence snippet can be matched verbatim
against the stored text. The document file and its index entry carry
`truncated: false`, `stored_chars`, and `full_chars` (always equal).
Pre-M008 capped exports keep serving through the same explorer, which
shows their honest `truncated: true` notices and the real size of the
gap.

To skip the review export, pass `--formats gedcom graphml csv` (or
replace `review` with any other format list). `--review-only` is the
loud inverse, for a warm re-run that only refreshes the review session:
it writes exactly the review export, like `--formats review`, and
refuses a conflicting `--formats` list instead of overriding it.

**Privacy (INV-05).** Review exports contain real family data -- names,
dates, and places of real people. `odessa_results/` is gitignored and
must never be committed to git. The tool itself logs only URLs and
counts, never row text; the committed measurement script
(`scripts/measure_review_graphs_cost.py`) uses synthetic data only.

**The operator watchlist (INV-05's scan input).** The real family names the
personal-data scan protects live in `personal_data_watchlist.txt` at the
repository root: one `uni:<surname>` or `bi:<given>|<surname>` directive per
line. It is uncommitted operator state, explicitly gitignored, and the
pre-commit hook refuses to commit it even if force-added. A fresh clone has no
watchlist, so the watchlist-driven scan skips loudly (exit 0) instead of
pretending it ran; the always-on fixture-shape audit still runs. Keep the file
out of git and replace the rows a hit points at -- never weaken the guard.

**The exact-name relatives gate.** `personal_relatives.txt` (also repository
root, also gitignored) is the generated exact given+family list. Create or
refresh it from an operator review export:

```bash
python3 scripts/generate_relative_names.py \
  --review odessa_results/<subject>_review.json
```

It writes every person's given+family name plus every distinct family name.
The pre-commit hook and `tests/test_invariants.py` run the `--full-names` gate
over the tracked tree with `--full-names-only --suppress-committed-lexicon`:
multi-token names are enforced, bare family names stay in the file for audit
(a corpus-wide bare-surname match would flood the gate), and committed
synthetic/sanctioned names are suppressed. A fresh clone has no list and the
gate skips loudly. The history/message surfaces remain report-only
(`--scope history` / `--scope messages`).

### The review explorer

The review export is a self-contained review session; the review
explorer is how you read it. Point the tool at an existing export's
review index:

```
odessa-tool review-serve odessa_results/Dittmer_Kurt_review.json
```

and open the URL it prints -- http://127.0.0.1:8765 by default (`--port`
picks another). The explorer is a single web page served straight out of
the export:

- **Search people by name.** Every whitespace-separated token must
  appear in the person's name, in any order, so `Karl Stumpp` finds
  `Stumpp Karl` -- the same dual-name-order behaviour the tool itself
  searches with.
- **Badge the linked GEDCOM people.** When the run also wrote the linked
  GEDCOM export (the subject's linked relatives only; `gedcom` is among
  the default formats), the people list marks every person it contains
  with a small `ged` badge, so a reviewer scrolling the list
  sees at a glance who that export keeps and who it drops. An export
  written without `gedcom` among the formats wrote no linked GEDCOM, so
  its list serves unmarked.
- **Filter the people list by export type.** Every person in the review
  index also carries the export-type memberships: `full`, `linked`,
  `blood-relatives`, `blood-spouse-parents`,
  `blood-spouse-parents-closure` and `kinship`. The People tab's
  **filter by export type** select narrows the list to one of them, so
  choosing `blood-spouse-parents` shows exactly the people that file
  contains. `All` shows everyone. An older index written before the
  stamp carries no memberships and serves under `All` only.
- **Filter facts and review progress by export type.** The **Facts** and
  **Verdict summary** tabs carry the same **filter by export type**
  select, so a reviewer can ask "what is still open in the kinship
  file?" without scanning other scopes. The two tabs share one value: a
  fact qualifies when any person it names belongs to the scope (one
  endpoint of a relationship or marriage is enough, matching the
  summary's counts), and an unanchored recall names no person so a
  specific scope excludes it. The summary narrows its counts
  server-side; a count drill-down carries the same scope into the Facts
  tab, so the rows match the number that was clicked.
- **Open a person** to see the person's immediate-family graph inline,
  automatically, above the family tables. The SVG is rendered **on
  demand** by the explorer from the review index the first time the
  person is opened, then inlined into the page so it is clickable --
  there is no export-time graph pass and no graph directory to wait
  for. The arrangement is generational: parents on the top row, the
  person alone centered with siblings to the left and right, the spouse
  heading the children's row below. Every node in it is a live link to
  that person's own page -- click a parent, sibling, spouse or child to
  walk the family (each opened page renders its own one-hop graph); the
  links are plain anchors, so they also work in new tabs, and hovering
  a node highlights it (plain CSS, no script). A person with no family
  edges shows an honest note, never a broken image; an older export
  that still carries a graph store keeps serving its files as-is,
  including the earlier PNG version.
  Below the graph: every derived vital fact, relationship
  (parents, spouses, children, siblings) and marriage, each with the
  evidence snippet it was extracted from, its stable fact id, and a
  link to the exact stored response text it was derived from.
  Honest gaps stay visible: a fact with no provenance says so, and a
  cited URL whose text was never held is marked as having no stored text.
- **Open a person by stable id.** Every review-index person entry also
  carries the path-independent `stable_id` content digest described under
  [Cross-crawl identity](#cross-crawl-identity-m048), and the person page
  shows it as a clickable `stable id <40-hex>` line. The explorer serves
  that digest as a second URL form beside `?person=P<n>`:
  `?person=sid:<40-hex>` -- the same `person` param with a `sid:` prefix,
  so the two forms can never be confused. A stable id held by exactly one
  person opens that person and resolves the URL to its `P<n>`; a stable
  id shared by more than one person (INV-02's residual duplicate: same
  name and same stated birth/death data) shows a **disambiguation list**
  of `P<n>` links instead, never an automatic pick; an unknown stable id
  answers honestly with a 404. The digest survives a re-crawl, so
  `?person=sid:<40-hex>` is the durable link across exports, while
  `?person=P<n>` remains the in-run alias and keeps working unchanged.
- **Reattach a label across a re-crawl.** Every fact carries the same
  cross-crawl `stable_fact_id` described under
  [Cross-crawl identity](#cross-crawl-identity-m048), and the sidecar
  records it on new verdicts and recalls. The explorer resolves each
  stored record against the current export by a three-tier order -- the
  stored `stable_fact_id`, then the record's own `fact_id` when its
  content still agrees, then an unambiguous legacy `stable_key` -- so a
  `P<n>` renumber no longer strands a judgment: it reattaches to the
  same fact automatically, with no migration step. An identity naming
  more than one current fact is never used (INV-02), and a fact that is
  genuinely gone stays a `stale` row with a `clear stale` button. A
  reattachment is reported by a Facts tab note, so it is never silent,
  and an operator can still migrate the sidecar's stale ids (see
  *Carrying verdicts across a re-crawl* below).
- **Label the warnings** -- every judgment the crawler withheld or
  flagged during the search (a rejected parent-child edge, a refused
  merge, an inferred grouping) is listed per person, exactly as it was
  logged, with its cited source document. Each carries a stable fact id,
  so you mark it correct (the withholding was right) or incorrect (a
  false-positive rejection) exactly like a derived fact; the labels land
  in the same verdict store.
- **Report a recall gap.**  When the review knows someone the export is
  missing, the person page carries a recall section: report a missing
  person by name -- optionally anchored to the open person, asserting
  they are a sibling, spouse, parent or child of that person -- or
  unanchored when no anchor fits; report a missing vital fact for the
  open person; and clear a filed report again.  Reports land in the
  same verdict sidecar, and the harness measures them (below).  The
  tool never suggests a missing person itself: the reviewer names the
  gap, the engine never guesses one.
- **Review every fact and recall in one place.** A **Facts tab** (the
  route `?tab=open`) lists every reviewable fact and filed recall in seven
  state chips -- `open`, `still-missing recall`, `correct`, `incorrect`,
  `unsure`, `stale`, `cleared` -- each with a one-sentence hover meaning.
  The `correct` and `incorrect` chips select exactly the facts you already
  labelled with that verdict (a fact stays listed and clearable after it
  is labelled; it is not counted as open work).  The `unsure` chip selects
  the facts you have seen but could not decide from the document in front
  of you: recording unsure keeps the fact out of every judged count and
  flags it for a second source.  A folded still-missing recall
  whose export fact carries a label appears under that label too.  The other
  four states are `open` (no verdict yet), `still-missing recall` (a
  reviewer-reported gap with no label yet), `stale` (a verdict on a fact the
  export no longer lists) and `cleared` (a fact or recall a reviewer
  cleared).
- **Read review progress per fact kind.** The **Verdict summary** tab
  rolls up review progress per fact kind (person, relationship, marriage,
  plus a warning bucket).  Each kind carries its own `unsure` column, so
  review progress distinguishes not looked at (`still open`) from looked
  at but blocked on evidence (`unsure`); the warning bucket keeps its three
  columns and gains no unsure number.  Above the table the tab prints one
  line naming the scope it counted, the finish line (`open + unsure`) and
  the people-done pair, so a progress number is read together with its
  population; see [Review progress: the states, the scope and the finish
  line](#review-progress-the-states-the-scope-and-the-finish-line).
  Clicking a correct or incorrect
  count opens a
  drill-down below the table that will list the adjudicated facts behind
  the count, each with its polarity, fact id and person link; recall,
  still-open and cleared counts keep the Facts-tab deep link. Every
  drill-down row carries a **clear** button, so a wrong label can be
  removed from the summary itself: the tombstone is written through the
  same `DELETE /api/verdicts/<fact_id>` route the Facts tab uses, then the
  summary is re-fetched and the same drill-down reopened so the count and
  its rows move together. A **stale** record (the export no longer lists
  its fact id) still counts in the ledger and carries a `stale` badge; it
  gets a **clear stale** button, because the sidecar still holds the
  record and retiring an orphaned label is the only way to remove it from
  the ledger. The Facts tab offers the same `clear stale` action on stale
  verdict rows. An id that is neither a current fact nor a recorded
  verdict stays an honest 400.
- **Review the relationship candidates.** The **Candidates** tab
  (`?tab=candidates`) lists the pre-review relationship candidates the
  SPOUSE, RENZ and OTHERH parsers emit -- one row per stated spouse,
  parent-child or marriage claim that names the search subject -- grouped
  by format and then by kind.  Each row shows the stated role, both
  endpoints with any stated birth/marriage data, the verbatim evidence
  line and a link to the stored document it was read from, and its
  review state.  **accept** and **reject** append one decision line to
  the candidate sidecar `<base>_review_candidates.jsonl` (a gitignored
  sibling of the review index); a decision never edits the export and is
  never applied to the graph from the explorer itself.  The candidate
  route is read-only (`GET /api/candidates` serves the same grouped
  projection); a missing sidecar is an empty queue.
- **Open a stored document** to read the response text itself, with the
  fact's evidence snippet highlighted where it really appears -- matched
  verbatim first, then whitespace-normalized when only spacing differs.
  Where nothing can be marked the page says so honestly instead of
  guessing: a truncated store names the real gap ("the store keeps the
  first N of the full M characters -- this fact's evidence lies beyond
  the stored text"), anything else reports the snippet as not found.
  The document's own honesty markers (`kind`, `truncated`,
  `stored_chars`, `full_chars`) are shown. Parser annotations that are
  not part of the source text (e.g. a surname-inference marker on a
  register sex fact) render as a note beside the evidence and are never
  treated as part of the snippet.

Guarantees, all structural rather than defaults:

- **127.0.0.1 only.** The server binds the loopback and refuses any
  request whose Host header is not 127.0.0.1 or localhost. There is no
  option to expose it to other machines -- a review session is nobody
  else's business.
- **Two write paths, both sidecars.** The review index and the documents
  store are opened read-only and never modified.  The only files the
  explorer ever writes are the verdict sidecar
  (`<base>_review_verdicts.jsonl`) and the candidate sidecar
  (`<base>_review_candidates.jsonl`); both are gitignored and
  append-only.  No other export file -- GEDCOM, CSV, GraphML -- is ever
  touched.
- **It never issues a request.** The explorer is stdlib-only and holds no
  client-network code; the only network activity is it *listening* on
  127.0.0.1. The page it serves references no external URLs either -- no
  CDN, no fonts, no images -- so it works with the network cable
  unplugged.
- **Fully offline.** Serving needs only the export files: no cache
  access, no network, no extra dependencies.

A missing, corrupt, or future-schema export fails loudly before the
server starts (exit 2, naming the file); a taken port fails loudly
naming the port; Ctrl-C stops it cleanly. As with every command, the
console shows metadata only -- counts and the bound URL, never names or
document text.

#### Review progress: the states, the scope and the finish line

A fact's review state is one of **open** (no verdict yet), **unsure**
(seen, but the document in front of you cannot decide it -- blocked on a
second source), **correct** or **incorrect** (the judged polarity), or
**cleared**.  Cleared is an **undo**, never a judgment of its own: it
retracts a verdict or recall and returns the fact to open, while the
append-only store keeps the history.

**The progress number is scoped and named.**  An unnamed progress request
resolves to **`blood-spouse-parents-closure`** -- the population of the
GEDCOM export of the same name, not the whole-export corpus -- and the
unscoped view is named `all-facts`.  Every payload and the summary tab's
printed line carry the scope they counted, so a number can never be read
without its population.  The **All** choice in the export-type select is
the explicit unscoped view.

**The finish line is `open + unsure = 0`** in that scope, printed as
`scope: <name> -- finish line: open N + unsure M = X remaining -- P of T
people done`.  A person is *done* only when every fact touching them
(person fields, marriage fields and relationship edges) is judged, so one
open or unsure edge keeps the person not-done.  The summary payload and
the people payload expose the same `finish_signal` and the same
people-done pair for the same scope.

**Warnings are a debug metric.**  A warning (an INV-03 withheld or
flagged judgment) is not reviewable work: it is never judged, never in
the denominator of a progress number, and has no unsure column.  Leaving
warnings out is what keeps a scope finishable.

**A re-crawl keeps the number honest.**  The export leg re-anchors the
verdict sidecar by default -- `--no-verdict-migration` is the rollback
switch -- appending one record per shifted fact id and never rewriting an
existing line, so a renumber does not silently drop a judgment from the
finish line; a second run appends nothing.  See *Carrying verdicts across
a re-crawl* below for the residue rule and the offline `review-migrate`
command.

#### Marking facts

Click **correct** or **incorrect** next to any fact in the table.
Optionally type a free-text comment in the input field before clicking
(useful for noting why a fact looks wrong, e.g. "birth year off by a
decade").  Click **clear** to retract a verdict without losing it from
the store.

Verdicts are written to a sidecar file named
`<base>_review_verdicts.jsonl` -- a sibling of the review index in the
same directory.  For example, if your review index is
`odessa_results/Haverkamp_Clara_review.json`, the store is
`odessa_results/Haverkamp_Clara_review_verdicts.jsonl`.

The store is:

- **Append-only.** Every verdict and every clear lands as a new line;
  nothing is ever overwritten.  The file doubles as an audit trail.
- **Gitignored.**  `*_review_verdicts.jsonl` is in `.gitignore`, so the
  store is never committed -- neither the verdicts themselves nor any
  free-text comments that might name real people.
- **Annotation-only.**  Writing a verdict changes only the sidecar.  The
  review index, the documents store, and every other export file
  (GEDCOM, CSV, GraphML) are read-only; the graph itself is never
  modified.
- **Resumable.**  Stop the server with Ctrl-C and restart it on the same
  index: every verdict is loaded from the sidecar and shown against its
  fact immediately.  There is nothing to save or export; the file is the
  session.

#### Reporting a recall gap

A verdict labels something the export *has*; a recall report records
something the review knows the export is *missing* -- a person the
search never found, or a vital fact the export should carry for a
person it does have.  The person page's recall section files both:

- **Report a missing person.**  Give the person's given and/or surname
  (at least one part).  Optionally anchor the report to the open
  person: choosing a relation -- sibling, spouse, parent or child --
  asserts exactly that the missing person stands in that relation to
  the open person.  Filed without an anchor, the report is unanchored
  and belongs to no person page.
- **Report a missing vital fact.**  Pick the field (birth/death year,
  birth/death place, or sex) and enter the value the export should
  carry for the open person.

Both forms take a free-text comment (why you believe the gap is real,
e.g. "brother Oskar, b. 1927, named on the family sheet").  The section
lists the reports filed here -- missing-person reports anchored to
this person and missing-fact reports naming this person -- each with a
**clear** button; clearing retracts a report exactly like clearing a
verdict, without losing it from the store.

Recall reports use the same verdict store, and the sidecar story is
unchanged: **append-only**, **gitignored**, **annotation-only**,
**resumable** -- a recall report is just another record kind in
`<base>_review_verdicts.jsonl`, alongside the polarity verdicts.  A
report's id is a content digest of its claim (`missing/` + 12 hex
chars, the comment excluded), so re-filing the same gap with a new
comment updates the same report instead of duplicating it.  What the
harness then answers about a report -- still-missing or now-found --
is documented under "The review harness".

#### Carrying verdicts across a re-crawl

**The pipeline re-anchors by default (M066).** A run that writes the review
export also migrates the sidecar that belongs to the same export base, right
after the export is written: every judgment whose stored `fact_id` no longer
names its fact is appended once under the resolved current id, and nothing
existing is rewritten or deleted. One name-free line is logged:

```
review_verdicts: migration checked=<n> appended=<n> skipped=<n> unmatched=<n> dry_run=false
```

`unmatched` is the unattachable residue (a fact that is gone, or every
identity it carries is ambiguous); `skipped` separates "already correct",
"protected by a fresher live record" and "not migratable" (cleared
tombstones and recall reports) from that residue. The pass is idempotent, so
a second run over the same sidecar appends nothing. `--no-verdict-migration`
is the rollback switch: it leaves the sidecar untouched and restores the
pre-M066 behaviour, where only the offline scripts below re-anchor.

The same pass is exposed as a zero-request command, dry run by default, so
the residue can be inspected without crawling:

```
odessa-tool review-migrate --index odessa_results/<base>_review.json
# review_verdicts: migration checked=<n> appended=<n> skipped=<n> unmatched=<n> dry_run=true
odessa-tool review-migrate --index odessa_results/<base>_review.json --apply
```

It prints the same name-free line the pipeline logs and writes nothing
unless `--apply` is given; `--sidecar` overrides the derived sibling path,
and exit code 2 means the index/sidecar could not be read (or
`--apply` was combined with `--dry-run`). See also
`docs/open_tasks.md` section 75 for the residue rule and the owed
real-sidecar run.

A re-crawl can renumber `fact_id`s even when the underlying people and
facts are unchanged, which strands earlier verdicts: the sidecar still
names the old id.  Records written since M022/S08 also carry a
cross-cycle `stable_key` (`"<name>|<field>|<value>"`) so the fact can be
found again by content.

`scripts/migrate_verdicts_carry_forward.py` carries those live records
forward by appending new records under the current export's fact ids.
It is offline, and its default mode is a name-free dry run:

```
python scripts/migrate_verdicts_carry_forward.py \
  --sidecar odessa_results/<base>_review_verdicts.jsonl \
  --index   odessa_results/<base>_review.json \
  [--fact-ids-file ids.jsonl]
```

The summary line reports `carried`, `ambiguous`, `gone`, `drifted`,
`already_bound`, `superseded`, `unverifiable`, `cleared` and `recalls`.
Only a record whose stored `stable_key` resolves to exactly one current
fact is carried -- to that fact's id, with the index's owner and kind.
A key matching zero facts is `gone`; one matching several is
`ambiguous`; neither is guessed.  A record with no stored key is
`unverifiable` and is never back-filled from the shifted index.  When
two old records point at one target the newest `recorded_at` wins; the
losers are counted `superseded`.

A carry is also guarded by the target's own live record: the record is
carried only when the current export's live record for the target fact
is **older** than the record being carried.  An equal-timestamp content
tie goes to the live record (and so does a strictly newer live record),
which means a repeat `--apply` can never resurrect a superseded
duplicate as the newest line and never clobbers an operator's fresher
manual re-review.  This is what makes re-runs converge: after the first
apply, both the carried record and the duplicate classify
`already_bound`, `carried=0` and nothing is appended.

Operator procedure:

1. **Dry run first** (the default) and inspect the counts and, if
   wanted, the id pairs written by `--fact-ids-file`.  Nothing on disk
   changes.
2. **Apply** with `--apply`.  Before appending anything the tool writes
   a byte-for-byte backup
   `<base>_review_verdicts.jsonl.pre-carry-forward-<UTC>` and then
   appends one line per carry.  Existing lines are never rewritten.
   A carried record keeps its **original** `recorded_at`, so
   provenance and newest-wins ordering stay auditable.
3. **Re-run to confirm zero.**  A second `--apply` appends nothing:
   targets whose live record already carries the same verdict, comment
   and `recorded_at` are `already_bound`, and the timestamp guard above
   drops any older duplicate source.  Repeated runs stay at
   `appended=0` with no new backup.

The migration only carries content it can identify uniquely; it never
infers a key for a record that lacks one, never deletes or edits a line,
and never touches the review index.  It exits 2 on a load or IO error,
3 when the sidecar changed between planning and writing, and 4 when the
post-apply reload does not see every carried record (the backup remains
in place).  If a re-crawl also changed the judged fact's own content,
its `stable_key` no longer matches and the record is reported `gone` --
re-review those by hand.

#### How a label finds its fact again

The explorer does not trust a record's stored `fact_id` -- a later crawl
recycles `P<n>` handles, so the id alone cannot identify a fact (D150).
Each stored record is resolved against the current export in a fixed
three-tier order, strongest identity first:

1. **`stable_fact_id`** (D151, the cross-crawl content identity the index
   stamps beside every fact) when it names exactly one current fact. This
   is what makes a verdict or recall recorded in crawl A apply to the
   same fact in crawl B after a renumber, with no operator step and no
   migration run.
2. **The record's own `fact_id`** when it is drift-safe: the id still
   exists *and* the fact's content still matches the record's legacy
   `stable_key` (or the record carries no key at all, the pre-M048
   shape). The drift-safe and keyless-legacy cases behave exactly as they
   did before this order existed.
3. **The legacy `stable_key`** (`"<name>|<field>|<value>"`) when it names
   exactly one current fact -- the fallback for records written before
   `stable_fact_id` existed.

An identity that names **more than one** current fact is never used:
two people or facts share it, and picking one would apply a judgment to
the wrong subject (INV-02's "leave a duplicate for a human" rule). The
ambiguous tier is skipped in favour of the independently checked tiers
below it, and an ambiguous identity never draws the "reviewed" badge.
An identity naming **zero** facts falls through. A record that resolves
nowhere keeps its own id: if the id is gone the fact is genuinely gone
and the record stays a `stale`, clearable row in the ledger; if the id
now holds different content the verdict is **refused** (reported as
drift, not applied) while the fact itself stays visible (INV-03). Neither
outcome is silent -- the Facts tab carries a `reattached_verdict_records`
note when records were re-keyed and a `drifted_verdict_records` note when
they were refused. Clearing a reattached fact tombstones the stored
record(s) that apply to it, so "clear" wins over the stale id.

#### Re-crawling without losing your review

A re-crawl into the **same `--output-dir`** overwrites the review index
(`<base>_review.json`), while the verdict sidecar
(`<base>_review_verdicts.jsonl`) is strictly read-only to a crawl and
**survives**. Re-opening the explorer on the new index needs **no
migration script on the happy path**: every stored verdict and recall is
resolved against the current export by the three-tier order above
(`stable_fact_id` → drift-safe `fact_id` → unambiguous `stable_key`),
so labels reattach automatically after the `P<n>` renumbering.

Operator procedure:

1. Re-crawl into the same `--output-dir`, in any search order (`--strategy`
   does not affect identity).
2. Re-open the review explorer on the new index. The Facts tab reports a
   reattachment with the `reattached_verdict_records` note; a fact whose
   own content was restated is refused as drift
   (`drifted_verdict_records`) and stays an open row, never a silently
   moved label.
3. A label still stranded after that -- a legacy record with no
   `stable_fact_id` -- can be migrated from an older index snapshot with
   `scripts/backfill_verdicts_from_snapshot.py` (see *Backfilling a
   legacy label from a backup snapshot*).

The durable link is `?person=sid:<40-hex>`: the content digest survives
the re-crawl, while `?person=P<n>` is only the in-run alias (it keeps
working, but the handle it names may mean a different person next run).
A residual same-name/same-data collision (one stable id held by more than
one person) stays a **disambiguation list** of `P<n>` links in the
explorer, never an automatic pick. A fact that is genuinely gone stays a
`stale`, clearable row in the ledger; clearing it tombstones the stored
record.

**Two-order continuity guarantee:** stable person ids and stable fact
ids are pure functions of the exported content (the name key plus stated
birth/death data for a person, the owning person's stable id plus field
and value for a fact), so the same corpus crawled under different
traversal orders or `--strategy` values -- `direct-first` versus `bfs` --
keeps every id identical even though it mints `P<n>` handles in a
different order.

#### Backfilling a legacy label from a backup snapshot

A **legacy** label can still be unresolvable from the current index
alone: it was recorded before `stable_key`/`stable_fact_id` existed (or
its key is ambiguous) and the fact it names was renamed by a later
crawl. Its old `fact_id` -- and the identity that fact carried at the
time -- survives only in a **backup export snapshot** (an earlier
`_review.json`). `scripts/backfill_verdicts_from_snapshot.py` rebuilds
the missing identity from that snapshot and reattaches the label; its
module docstring is the authoritative description of the algorithm.

```
python scripts/backfill_verdicts_from_snapshot.py \
  --sidecar  odessa_results/<base>_review_verdicts.jsonl \
  --index    odessa_results/<base>_review.json \
  --snapshot odessa_results/backups/older_review.json \
  [--snapshot odessa_results/backups/oldest_review.json] \
  [--fact-ids-file ids.jsonl] [--apply]
```

It is offline and name-free, and its default mode is a dry run. Only a
record the current index **cannot** resolve participates (a resolvable
record is counted `already_bound` and never rewritten). For each
unresolved record it looks the stored `fact_id` up in the snapshots (in
the order given), derives that fact's `stable_fact_id`, and resolves it
against the current index: exactly one current fact plans a reattach; more
than one is `ambiguous`; a snapshot fact with no derivable identity is
`unverifiable` and is never fabricated; a fact the snapshots name but no
current fact matches is `gone`. One summary line reports the census:

```
backfill_verdicts_from_snapshot: backfilled=… already_bound=… gone=… ambiguous=… unverifiable=… tombstoned=…
```

`--apply` re-reads the sidecar and refuses on any byte change (exit 3),
writes a byte-for-byte `<sidecar>.pre-backfill-<UTC>` backup before
appending, and verifies the reload (exit 4 on failure, backup retained).
Each judgment is written with the S01 two-line contract: a `cleared`
tombstone on the **source** id carrying the source identity (so the one
judgment no longer counts twice) plus a live record on the **target** id
carrying the target's `stable_fact_id`/`stable_key` and the **original**
`recorded_at` (so provenance and newest-wins ordering survive). A second
`--apply` appends nothing. A record that still resolves nowhere after
every snapshot is reported and left clearable -- never rewritten or
guessed (INV-02/INV-03). Exit codes mirror the re-anchor migration:
0 success, 2 load/IO/validation error, 3 the sidecar changed between
planning and writing, 4 the post-apply reload did not see every record.

### The review harness

Verdicts become useful feedback the moment they can be measured against
the engine that produced them.  The review harness replays your verdict
corpus offline and answers one question per record, of three kinds:

- **Fact verdicts** (person facts, marriages, relationships): the
  harness re-derives every exported person's facts from the raw response
  text the review export stored, using the *current* extraction engine,
  and reports whether that engine still *derives* the exact fact you
  judged.
- **Warning verdicts** (the INV-03 notes: a withheld parent-child or
  relative edge, a refused marriage, a visit-conflict withholding, a
  lifespan sanity flag): the harness rebuilds the whole graph from the
  stored corpus through the real engine and reports whether the engine
  *still makes the judgment* you reviewed -- the linking question the
  extraction-only fact replay cannot answer.
- **Recall reports** (the missing-person and missing-fact reports filed
  in the explorer): the harness rides the same whole-graph replay the
  warning question uses and asks whether the current engine, replaying
  the stored corpus, now derives the reported missing person, their
  asserted relation to the anchor, or the reported vital fact --
  still-missing or now-found.

```
odessa-tool review-harness odessa_results/Dittmer_Kurt_review.json
```

The report starts with one counts line -- how many incorrect verdicts
are still-wrong, fixed, or unreplayable, whether any previously-correct
verdict is no longer upheld, how many verdicts name a fact id this
export lacks, and how the recall reports divide into still-missing and
now-found -- followed by one line per case.  The counts fold in the
warning verdicts and the recall reports, and the line says so ("counts
include warning verdicts and recall reports, both answered by
whole-graph replay").  `--json` prints the same report as
machine-readable JSON instead (schema_version 3), for scripted
before/after measurement.

The refinement workflow this exists for:

1. Review a run in the explorer: mark facts and withheld/flagged
   judgments correct or incorrect, with comments where they help.
2. Run the harness.  The **still-wrong count is the measure**: every
   incorrect verdict the engine still reproduces is still in the corpus.
3. Refine the extraction engine.
4. Run the harness again.  The count drops as cases flip to `fixed`;
   `--json` gives you the before/after numbers to compare.

A stored incorrect verdict counts as **fixed** when the current engine
no longer derives that exact fact from *any* stored document, with *any*
exported person as the extraction subject -- matching is exact, the same
identity-key machinery the crawl used (person facts by
`person_identity_key` + field + value, marriages by the sorted
identity-key pair + field + value, relationships by type + evidence
pattern + endpoints, ordered for parent-child).  When the engine now
derives a *different* value for that field, the case also counts as
fixed, and the report shows what it derives now (`derived_now`).

**Warning verdicts: is the judgment still made?**  A warning verdict
labels a judgment the engine withheld or flagged during the search.
Five kinds are asked one question: does the current engine, replaying
the stored corpus, still make this judgment?

- a family-sheet parent-child rejection ("Not linked as parent-child
  to ...: ... (pattern family_sheet_parent_child_fact, source <url>)"),
- a relative-edge rejection ("Not linked as parent-child / spouse /
  sibling to ...: ... (pattern <pattern>, source <url>)"),
- a refused marriage ("Marriage to ... not recorded: ..."),
- a visit-conflict withholding ("Relatives from <url> not linked to
  this person: ..."),
- a lifespan sanity flag ("Sanity check: ...").

The answer comes from a whole-graph replay: every exported identity is
reprocessed against every stored document through the same engine path
the crawl runs (extraction -> identity resolution -> sanity ->
structural integrity -> graph mutations), deterministically, and the
replayed graph's notes, edges and marriages are matched against the
judgment (by identity key, never node id; the judgment's reason text is
excluded from matching, so a changed sanity rule stating a different
reason cannot make a reproduced judgment look lifted).

The three warning statuses:

- **still_rejected** -- the replay reproduces the judgment: the same
  withholding is made again from the stored text.  Deliberately
  conservative and reportable whenever reproduced, with no gates.  An
  incorrect verdict here counts as still-wrong; a correct one counts
  as correct (the approved judgment persists).
- **rejection_lifted** -- the judgment no longer arises AND the
  structure it withheld now exists (the parent-child edge is linked,
  a relative edge of that type exists, the marriage is recorded, the
  flagged person exists unflagged, or a relationship edge from the
  visit's evidence document touches the person) AND both honesty gates
  pass (below).  An incorrect verdict counts as fixed; a correct one
  counts as a regression -- a judgment you approved was silently
  dropped.
- **not-derived** -- the candidate no longer arises on the stored
  corpus at all: no matching judgment, and no withheld structure
  either.  Nothing the reviewer disapproved entered the graph, so a
  correct verdict here counts as correct -- deliberately NOT a
  regression; an incorrect one still counts as still-wrong (the
  complaint persists, by a different cause).

The honesty gates on a lift claim: the judgment's cited document must
be stored, whole, and readable, AND the entire documents store must be
untruncated and readable.  Graph state is corpus-global -- any
unreadable document can change a judgment anywhere in the graph -- so
a single truncated or unreadable store file withholds every lift claim
as unreplayable ("stored text truncated") while a reproduced
still_rejected still reports.  (Marriage refusals and lifespan flags
cite no url, so only the whole-store gate applies to them.)  A capped
store is fixed by re-exporting with the current tool -- new exports
always store whole documents, so this gate cannot fire on one of them;
old capped exports keep their honest handling (see the truncation
finding in `docs/open_tasks.md`).

Some judgment shapes are answered conservatively rather than on a guess.
Every identity-note state question reads the replay's canonical identity
index -- the exact `(given, surname, canonical suffix) -> person` index
`get_or_create_person` built, never a harness-side approximation:

- **"Identity kept distinct"** (`still_split` / `rejoined`): more than one
  canonical key under the owner's name answers `still_rejected` (the split
  persists, conservative and gate-free); exactly one answers
  `rejection_lifted` (the split dissolved), gated on the whole-store
  readability gate (MEM110); none answers `not-derived`.
- **"Possible distinct person merged"** (`merged` / `split`): two or more
  canonical keys answer `rejection_lifted` -- the replay keeps the pair
  apart, so the merge no longer happens (gated); one identity still carrying
  the merge note answers `still_rejected`; otherwise `not-derived`.
- **"Place spellings merged"** (`merged` / `not_merged`): a reproduced merge
  note, or two spellings the curated place groups still fold, answers
  `still_rejected` -- a different document order that stops the note being
  emitted is not a policy change; a fold that no longer holds answers
  `rejection_lifted` (gated).  A note whose shape does not parse keeps the
  generic identity-note refusal.
- **"Sources disagree on"** keeps its explicit sources-disagree refusal: it
  is a value-level plurality note, not a split/rejoin/merge state, and the
  fix is measured by the person-fact verdicts' `fixed` movement.

The answer word is reported in `derived_now`.  A note format the engine
does not produce classifies unreplayable as unrecognized; a partially-named
person can never win a replay match, so its verdicts are unreplayable
rather than claimed lifted.  Matching is exact throughout -- no edit
distance, ever (the same INV-02 rule the crawl obeys).

**Recall reports: is the gap still a gap?**  A recall report records
something the export is missing -- a person (optionally anchored to a
person the export has, with the asserted relation: parent, child,
sibling or spouse) or a vital fact for a person the export has.  One
question per report: does the current engine, replaying the whole
stored corpus -- the same whole-graph replay the warning question
rides -- now derive the reported person, their asserted relation, or
the fact?  Two statuses:

- **still_missing** -- the replay does not derive it.  Deliberately
  gate-free and conservative (the not-derived precedent): the gap
  persists as far as the stored corpus shows.
- **now_found** -- the replayed graph now carries it.  This is an
  improvement claim, so it is gated like every other one: under a
  truncated or rotted documents store the claim is withheld as
  unreplayable ("stored text truncated") -- lost evidence is never
  improvement.

Both answers are scoped honestly: **still-missing means "not derivable
from the stored documents", never "not on the site"** -- the frozen
stored corpus is what is measured, and a person the site has but the
stored documents never mention stays still-missing.

Five reports are never answered on a guess, and answer unreplayable
with the reason printed instead: the report names only part of a name
("partial name" -- a partial name can never win an identity-key
match), it names a person or anchor id this export does not list
("recall names a person this export does not list"), it names a
person, asserted relation or fact the export already carries ("already
in this export" -- a misfiled report must never read as progress), its
sidecar line is malformed ("malformed recall record" -- only possible
in a hand-edited store), or a would-be now_found claim meets the
truncation gate ("stored text truncated").

Matching is identity-key exact (the same INV-02 rule as everywhere
else), which fixes what a recall can distinguish: a same-named person
already in the results is indistinguishable from the missing one, so a
report for a person the export already carries under that name answers
"already in this export", never now_found.  A parent relation asserts
the missing person is the anchor's parent (a child relation the
reverse), and the direction is checked in the engine's own terms: a
report asserting the wrong direction stays still-missing even when the
reversed edge exists.  And the engine never suggests a missing person
itself -- the reviewer names the gap, the harness answers only what
was filed (the same no-guessing rule the crawl obeys).

**The counts semantics.**  Warning verdicts join the same three buckets
as facts.  **still-wrong** counts every incorrect verdict whose
complaint persists: the engine still derives the fact
(`still_derived`), still makes the judgment (`still_rejected`), or the
candidate no longer arises (`not-derived`).  **fixed** counts incorrect
verdicts the engine moved past (`fixed`, `rejection_lifted`).  The
regression count counts correct verdicts the engine no longer upholds
(`no-longer-derived` fact regressions and `rejection_lifted` warning
regressions) -- a correct `not-derived` verdict is not a regression.
Recall reports follow the same polarity-total-with-subsets shape:
**missing** totals every live recall report, with **still-missing**
and **now-found** inside it as the outcomes, and an unreplayable
recall folds into the shared **unreplayable** bucket rather than a
private one.

The honest statuses for fact verdicts:

- **still-wrong** -- the engine still derives the exact fact you marked
  incorrect; the refinement has not reached this case yet.
- **fixed** -- the engine no longer derives it (or derives a different
  value, shown as `derived_now`).
- **unreplayable** -- no replay could honestly answer: the fact cites a
  document whose text was never stored, the stored text was truncated
  before the cited evidence, the verdict records no source at all, or
  the verdict names a fact this export does not contain.  Never guessed;
  the reason is printed.  (Warning verdicts and recall reports share the
  status and add their own honesty gaps: the sources-disagree, identity-note,
  unrecognized-note and partial-name reasons for warnings; the recall
  reasons listed above.)
- **no-longer-derived** (regression flag) -- a fact you marked *correct*
  that the engine no longer derives anywhere: your own change broke it.

The direction is deliberately conservative: a fact stays in the corpus
until it is provably gone from *every* stored document under *every*
subject, and a judgment stays reportable whenever the replay
reproduces it.  And one question distinction to keep straight: fact
verdicts answer "is this fact still *derived* from the stored text" --
never "is it still *linked*" (a relationship the engine still derives
but sanity would reject still reports still-wrong).  It is the warning
question that knows about linking: that is exactly what the whole-graph
replay adds.

The cost model: replay work grows with (exported people) x (stored
documents) -- every exported person is used as an extraction subject
against every stored document, with results cached per person+document.
A typical reviewed session replays in seconds, a full village export in
minutes.  The whole-graph replay is the same size again and is built
only when warning verdicts or recall reports exist -- a corpus holding
only recall reports builds the whole-graph replay, never the
extraction-layer derivation index, and a fact-only corpus runs at
today's speed.  It is fully offline: zero requests -- the network cable
can stay unplugged.

Privacy: the report goes to stdout and nothing is ever written -- no
file, no log, no socket.  The human report includes your comments; the
`--json` report is comment-free and name-free -- fact ids carry no
names, and a recall report's id is a content digest of its claim, so
the reported person's name appears only in the reviewer's comment,
which the human report echoes and `--json` drops.  Both forms are safe
to share.  A broken export (missing, unreadable, corrupt, or
future-schema index; missing documents store) exits 2 naming the file,
exactly like review-serve.

### The war-death record

`review-death-context` prints the name-free measured record of war-death
contexts an existing review export carries: total persons, war-dead persons,
and per-war / per-kind / per-stated-year subtotals -- counts and canonical
war/kind/year tokens only. It reads the export's index, never fetches, and
writes nothing; `--json` prints the machine-readable form, and a broken
export exits 2 naming the file, like every other review command.

```bash
odessa-tool review-death-context odessa_results/<base>_review.json
```

### Recall seeding on re-runs

The review loop closes by itself as far as the crawl is concerned: when
a run's `--output-dir` already holds a live
`<base>_review_verdicts.jsonl` for the SAME root -- the verdict sidecar
sibling of `<base>_review.json` that the explorer and harness use (see
"Marking facts" above) -- the crawler reads it before the first request
is spent and seeds every live missing-person report as a search subject
of its own.  This is automatic, with no flag, and independent of
`--formats`: even a csv-only re-run in the same directory seeds the same
names.  Only the sidecar belonging to this run's own export base is
read -- a shared output directory never couples one root's re-run to
another root's sidecar -- and without a matching sidecar the run is
byte-identical to before.

**What seeds.**  Exactly the live (non-cleared) missing-person reports
whose name has both parts: one part is not searchable by name, and
a missing-fact report claims a value for a person the export already
has -- there is nothing to search for it.  Canonically identical names
from two reports (e.g. the same person recalled against different
anchors) are one search, first filed wins, and the root itself is never
re-searched -- it is already a subject.

**How they run.**  A seed is a terminal direct subject: it is enqueued
at the current `--max-tree-search-depth` bound and searched by name
exactly like the root, under the ordinary crawl bounds and the soft
request budget (a budget exhausted mid-seed finishes that seed's search
before the run stops).  Its own documents are fetched and every relative
named there is recorded, but those relatives are never enqueued -- the
seed is a leaf in the search tree.  The search-order machinery is
otherwise untouched: under direct-first a seed serves after the
connected tree while nothing links it to the subject's component, and
re-promotes the moment a document welds it there.  Relationships are
still built from documents only -- a recall's asserted relation to its
anchor stays review metadata and never fabricates an edge; the seed's
search supplies whatever family rows the documents actually carry.
(D090, M012/S01: this supersedes D076's second-root contract; previously
each seed was a depth-0 subject with the root's full depth allowance.)

**Cost.**  A seed costs what any subject costs, 3 requests per
category.  17 recalled people on a cold cache with all 16 categories is
500+ requests -- scope `--categories` or raise `--max-requests` for the
follow-up run.  On a warm-cache re-run every previously searched person
is free, so the budget goes to the recalled names.

**Skips** (each logged with its report id): cleared (tombstoned)
reports, missing-fact reports, and one-part names.

**Provenance.**  Every seeded person carries a note naming the report
id -- the `missing/<12 hex>` content digest, never the reviewer's
comment -- so a searched-but-empty seed is understandable on the review
surface instead of mysterious.  The note appears as the person's
warning entry in the review index (and as a GEDCOM NOTE record).

**The crawl is a read-only consumer.**  A re-run leaves the sidecar
byte-identical; recall reports are cleared only in the explorer.

Two interplays worth knowing:

- **Cache-only replay** (`scripts/reexport_cache_only.py`): a recalled
  name was never searched before, so a warm cache cannot serve it.  The
  default `--on-miss abort` therefore fails loudly -- before any live
  request is issued -- whenever the sidecar holds live reports the
  previous run never searched; `--on-miss empty404` completes the
  replay degraded, and the miss count it reports must be reported with
  that export, never presented as a clean replay.
- **The review harness**: a recalled person present in the new export
  makes the report answer "already in this export" on the next harness
  run -- `now_found` stays a same-corpus replay answer (the replay
  re-derives from the stored documents of the export the sidecar
  belongs to), whether the seeded person was found-with-facts or
  searched-but-bare.  The person page's facts and the seed note are the
  human surface; the reviewer clears the reports they consider
  answered.

### Watching a run with `--tui`

A crawl spends most of its time waiting out `--delay`, so `--tui`
replaces the scrolling log with a status block that says what it is
doing:

```
Searching   Bertha Haverkamp   ·  depth 3 / 5
Progress    searching  [######--------]  7/16  Bessarabian Collection
Requests    68 / 100  (+142 from cache)
Found       19 people · 7 relatives of Clara Haverkamp
Queue       7 waiting · 3 ancestor, 2 descendant, 2 collateral · 2 at depth 3, 4 at depth 4, 1 at depth 5
Up next     Theodor Haverkamp (3) · Ida Brandenburg (3) · Ewald Dahlhoff (4)
            · Sofie Kortmann (4) · Paul Lindhorst (4)
```

Read it as follows.

- **Progress** is the current person only, and it is exact: the
  categories to search are known before the search starts, and the hits
  to read are known once it finishes. There is deliberately **no overall
  percentage** -- the crawl discovers new relatives as it goes, so the
  denominator grows and any "N% complete" would be made up.
- **Found** vs **relatives**: the second number counts people the crawl
  can reach from the starting person by some chain of relationships and
  who sit no more than `--max-generations` above them -- the same bound
  the crawl itself walks under. The gap is same-named people whose
  documents never linked back.

  It is deliberately *not* the size of the starting person's connected
  component. "Connected" accepts a chain of any length, and because every
  marriage welds two family trees together, that number grows to most of
  the corpus: on a real 47,979-person run, 42,718 people -- 89% -- were
  "connected" to the subject, at a median distance of 9 relationship hops.
  `_linked.ged` is still written from that connected component, so it
  stays similarly broad; the status block no longer reports it as though
  it meant kinship.
- **Queue** counts only people who would really be searched. The crawl
  discards already-seen people when it pops them rather than when it
  enqueues them, so the raw queue is longer than the work remaining. The
  tier counts (`N ancestor, M descendant, ...`) show how many pending
  people currently sit in each tier; this segment is absent when the
  queue is a plain deque (e.g. under `--strategy bfs`).
- **Requests** can pass the budget and say so: a run that exhausts
  `--max-requests` finishes the person it is on (see above).
- The bar restarting at `1/16` with `over budget` shown is that same
  finish-the-current-person retry, not a glitch.

Needs `rich` (`pip install -e ".[tui]"`). Without it, `--tui` stops with
an error and an install hint before spending a single request, rather
than quietly running the whole crawl without the display it was started
for. When `rich` is present but stdout is not a terminal (piping a run to
a file), it says so and falls back to ordinary console output -- piping
is a deliberate act, a missing package is not. The timestamped log file
is written in full in every case.

### Importing into Gramps

Gramps: **Family Trees -> Import...** and select the `.ged` file. Every
extracted relationship carries a `NOTE` with its confidence score, the
regex pattern that matched, the source document URL, and the exact
evidence snippet -- use these to manually verify anything that looks
wrong before trusting it.

**Per-fact provenance (SOUR/PAGE/TEXT).** Every `BIRT`, `DEAT`, and `MARR`
fact in the GEDCOM now carries a structured citation: `2 SOUR @Sx@` pointing
to a `0 @Sx@ SOUR` record whose `1 TITL` is the source document URL; the
citation also carries `3 PAGE` (the document URL again, for quick filtering)
and `3 DATA`/`4 TEXT` with the matched source row. When two documents
disagree on a field, the citation names the document whose value won (first
seen, a more precise date, or the merge that tipped a stated year's
corroboration majority); the existing conflict `NOTE` still flags the
disagreement -- and, when the disagreement is over a stated year, the
note also names every citing document. A fact the tool could not source
exports without a citation rather than a fabricated one.

In Gramps these arrive as filterable **Source** and **Citation** entries:
set **Page** to the document URL and the **Text** field shows the matched
row. Use the Gramps source/citation filter to pull up every fact from a
particular document.

**SEX provenance is a NOTE, not a citation.** GEDCOM 5.5.1 gives `SEX` no
subordinate structures, so `2 SOUR` under `1 SEX` is invalid GEDCOM; Gramps
reports it as "Tag recognized but not supported" and skips the whole
citation. `1 SEX` is therefore emitted bare, and the same fact provenance
travels in its own `1 NOTE` record on the individual, one line per source
row: `Sex stated as M. Source: <document URL> -- "<matched row>"` (also
CONC-chunked when long). The document URL and row text stay readable in
Gramps; they are just not filterable as a Citation.

**Operator acceptance checklist.** After a code change touching provenance
or GEDCOM export, run this procedure and record the outcome in
`docs/open_tasks.md` section 4:

1. Warm the cache: run a depth-1 crawl on a UAT subject (see
   [`docs/test_subjects.md`](docs/test_subjects.md)) with
   `--max-tree-search-depth 1 --categories "Bessarabian Collection"` until
   it completes without missing any cached responses (halt-on-miss protocol).
2. Export: `--formats gedcom` -- record the GEDCOM file size with and
   without provenance for the real-corpus size delta.
3. Import into Gramps: **Family Trees -> Import...**, select the `.ged`.
4. Open any person with a `BIRT` fact. Verify the citation shows the
   document URL as **Page** and the matched source row as **Text**; use
   the source/citation filter to confirm the `0 @Sx@ SOUR` record is
   findable by URL.
5. Open a person with a sourced `SEX` fact: `1 SEX` has no subordinate
   lines, the sex provenance is in a `NOTE` (`Sex stated as ...`), and the
   import log carries no "Tag recognized but not supported" warning for
   `2 SOUR`.
6. Record the outcome (pass/fail, Gramps version, file-size delta) in
   `docs/open_tasks.md` section 4 to replace the projected +335.9%.

### The response cache

Every HTTP response is cached to disk under `--cache-dir` (default
`.odessa_cache/`). Cache hits cost neither a slot in `--max-requests` nor
the `--delay` wait, so re-running the same query after a code change or
a budget-limited run replays from disk instead of re-fetching from the
live site.

**Format.** Entries are stored as gzip-compressed JSON at
`<key>.json.gz`, where `<key>` is the SHA-256 of the request identity
(method + URL + params/body). Each entry embeds a request record with the
method, URL, params, data, the searched name and category, and a
fetched-at timestamp. Keys are unchanged from the original formula, so an
older uncompressed cache keeps working without any re-fetch: the read
path accepts both plain `<key>.json` and compressed `<key>.json.gz`
entries transparently.

Repeated hits of the same response within a run are served from a per-run
in-memory memo (the same parsed response object, so repeated hits re-parse
nothing); the on-disk format, keys, atomic writes, and crash-safety are
untouched. The memo lives only for the run's lifetime, so a fresh run still
reads each entry it touches from disk once.

**Cache commands.** Four offline subcommands operate on the cache without
touching the network:

```bash
# Compress all plain entries in place (atomic, crash-safe, idempotent).
odessa-tool cache migrate

# List entries, filtered by searched name and/or category.
# Name matching is order-insensitive: "Karl Stumpp" matches "Stumpp Karl".
# Category matching is case-insensitive substring.
odessa-tool cache list --name "Karl Stumpp" --category bessarabian --limit 0

# Preview what would be deleted, then delete.
odessa-tool cache invalidate --category "History Books" --dry-run
odessa-tool cache invalidate --category "History Books"

# Bootstrap request records for entries written before the record format.
# The names file holds one "Given Surname" per line -- it contains your
# real search names and must never be committed to git.
odessa-tool cache reconstruct --names-file my_names.txt
```

#### Replay-cache verification: record, warm, replay

A cache-only replay can never fetch: it records every miss and either stops
(`--on-miss abort`, the default) or completes degraded (`--on-miss empty404`).
`scripts/warm_cache_misses.py` is the other half: it reads that record and
heals it through a real `PoliteSession`, so the next replay is all hits. The
protocol is three steps, with the first two repeated until a round records
nothing:

1. **Record.** Run the replay with `--record-misses PATH` (and, for a round
   meant to continue, `--on-miss empty404`; `--on-miss abort` records the miss
   it stops on too). `--report-json` writes the same name-free provenance as
   data:

   ```bash
   python scripts/reexport_cache_only.py --given <given> --surname <surname> \
     --contact <contact> --output-dir odessa_results --cache-dir .odessa_cache \
     --on-miss empty404 --record-misses odessa_results/misses.jsonl \
     --report-json odessa_results/replay.json
   ```

2. **Warm.** Feed that JSONL to the warmer. It replays each recorded
   `method`/`url`/`params`/`data` through the real polite session, so the
   cache key, the write path and the delay/User-Agent/retry stack are the
   crawl's own -- never reimplemented. An entry already in the cache is
   skipped for free (a re-run heals nothing; an interrupted pass resumes
   where it stopped), and `--max-warm` caps new fetches only:

   ```bash
   python scripts/warm_cache_misses.py --misses odessa_results/misses.jsonl \
     --contact <contact> --cache-dir .odessa_cache --delay 1.0 \
     --max-warm 500 --report-json odessa_results/warm.json
   ```

   The round report is counts only: `already_cached`, `healed`, `http_error`,
   `network_failed`. `>=400` answers are reported as `http_error` and are
   never written to the cache -- the standard filter, so such a URL can never
   heal and stays a miss; `--fail-on-error` makes the warmer exit non-zero on
   it or on a transport failure.

3. **Replay.** Re-run step 1 without `--record-misses` and check
   `misses_recorded=0`; repeat record/warm while it is not. Finish with a
   default `--on-miss abort` replay as the certificate: exit 0, zero live
   requests, zero misses.

**The pinned certificate.** Write the final abort replay's report to
`odessa_results/M092_certificate/replay_report.json` (the whole directory is
operator state and gitignored):

```bash
python scripts/reexport_cache_only.py --given <given> --surname <surname> \
  --contact <contact> --output-dir odessa_results/M092_certificate \
  --cache-dir .odessa_cache --on-miss abort \
  --report-json odessa_results/M092_certificate/replay_report.json
```

A green certificate proves the warm cache covers this traversal shape: the
report's `live_requests` and `search_log_live_request_lines` are both 0, it
neither aborted nor reached (`cache_misses`) nor recorded
(`misses_recorded`) a miss, and it exited 0. Future replays of the same shape
are zero-miss, zero-live and take roughly 50 minutes of local CPU/export
work with no network. `tests/test_m092_zero_miss_certificate.py` asserts that
contract on the pinned report and loud-skips where the gitignored
operator state is absent.

The certificate is bound to the gated traversal shape. Its report carries
`gate_scope` and the four scope counts (`scope_blood`, `scope_affinal`,
`scope_in_law_parents`, `scope_total`) read from the run's own
`_scope_summary.json`, so the certificate states which traversal it certifies
and how large the searched ring was. A replay run with the gate off records
`gate_scope` `full` and is a different traversal: it can be green and still
cannot satisfy the gated contract. Re-cutting the certificate after an engine
change is the documented re-drift of this protocol, not a regression; the
pinned report path stays
`odessa_results/M092_certificate/replay_report.json`.

**Re-drift after engine changes.** An engine change that alters the
traversal shape (a new search query, a new derivation, a deeper or wider
walk) legitimately outruns the warm cache: expect a small miss count on the
first replay after the change, heal it with one record/warm round, and re-cut
the certificate. That is re-drift, not a failure -- a certificate is bound to
the engine vintage that produced it. A miss count that cannot be healed (a
`>=400` URL stays a permanent miss by the standard filter) is open work for
`docs/open_tasks.md`, not a reason to weaken this test.

**Consent and pacing.** Warming is a user-consented, **operator-executed**
live step: the operator runs the whole pass after consenting to it, and the
agent never issues the warm requests. It is a one-time cost for the pinned
subject -- roughly 5-8k requests at 1s pacing -- and the contact string
arrives only as a runtime argument, never as tracked data. Second-order misses
are expected: a healed search response can unlock documents the degraded
replay never saw, so several rounds are normal. The misses JSONL and both
report files are gitignored operator state.

**Caveats.** Entries written before the request-record format carry no
searched name or category, so they appear in an unfiltered `cache list`
(by URL only) but match no `--name` or `--category` filter. Run
`cache reconstruct` with a names file to bootstrap records for them;
reconstruction discovers the site's search form from the cached search
page, so it works only when the search page is already in the cache and
never fetches anything. The names file is personal data -- the same rule
as `scripts/compare_extraction.py`'s `--subjects` file -- and must never
be committed to git. `cache list` reads every entry file once, so an
unfiltered full-cache listing takes seconds to a minute offline. The
http-to-https redirect the site issues stays unnormalized deliberately --
normalizing the scheme would change cache keys and invalidate all
document entries, costing avoidable re-fetch time and load on
odessa3.org.

## How it works

### The search

The crawl starts from `--given`/`--surname`, at depth 0, and pops people off
a queue one at a time. Under the default `--strategy ancestors-first` the
crawl climbs the direct ancestor line oldest-first, then sweeps the
descendants of those oldest ancestors (see [Search order](#search-order)
below). `--strategy direct-first` drains the most-direct pending tier first
-- ancestors, then descendants, then collateral relatives (siblings, spouses,
cousins) -- and `--strategy bfs` is a plain FIFO -- the order the tool used
before. For each person popped:

1. **Search every category three times.** ODESSA's search matches the
   query as a literal, word-order-sensitive phrase, not a
   word-order-independent match. Structured vital-record tables
   (birth/marriage/cemetery/family-group listings -- most of the site)
   store names surname-first ("Haverkamp, Clara"), while prose
   (bibliography, narrative history) tends to use given-name-first order.
   Both `"<given> <surname>"` and `"<surname> <given>"` are searched, in
   every one of the site's 16 data categories, and the (deduplicated)
   results merged. The third query is ODESSA's documented proximity form,
   `"<given> w/175 <surname>"`, which finds the two name parts within 175
   terms in either order. It reaches a person who is named only by a
   given name on someone else's record -- a bare child row on their
   parents' family-group sheet, where the family surname appears on the
   parents' rows but never next to the child, so neither exact phrase
   exists in the document. That is 48 requests per person, and the
   categories are far from equally productive: a measurement over 389
   cached documents found 99.8% of all extractable facts came from
   documents surfaced by the "Bessarabian Collection" category alone, so
   `--categories "Bessarabian Collection"` cuts a person's search from 48
   requests to 3 at almost no cost in facts. `--no-proximity-search`
   removes the proximity query and restores the two-query search exactly
   (32 requests per person; 2 with a single category). The category list
   is read from the search page's own form, not hardcoded, and
   `--categories` names are matched against what that form offers.
2. **Fetch the full document** behind each hit (unless `--no-fetch-documents`
   is set), up to `--max-docs-per-person` newly-fetched documents per
   person -- the short search snippet alone is often truncated
   mid-relative. A document fetched earlier in the run is kept in memory
   and re-read for each later person who turns it up, costing no request
   and no budget slot: relative extraction is *subject-relative* (below),
   so one multi-family document yields entirely different families
   depending on who is being searched, and mining it for only the first
   person who found it would silently drop the rest.
3. **Every HTTP response is cached to disk** (`--cache-dir`, keyed on
   method + URL + params/body). A cache hit costs neither a slot in
   `--max-requests` nor the `--delay` wait, so re-running the same query
   (after a local code change, or resuming a run that hit its budget)
   replays from disk instead of re-fetching from the live site.
4. Each fetched document is run through **relative extraction** (below),
   which returns candidate relatives, birth/death/sex facts, marriage
   facts, and parent-child facts to fold into the graph. A hit that stays
   on its **search-result snippet** -- `--no-fetch-documents`, a fetch that
   returned nothing, or `--max-docs-per-person` reached -- contributes the
   people it names but **no relationship edge**: a snippet carries no
   columnar header and no row-anchored prose layout, so a relationship read
   from it cannot be attributed to the searched person rather than to a row
   the snippet truncated.
5. Every newly-discovered relative is added to the queue at `depth + 1`,
   until `--max-tree-search-depth` or `--max-requests` is reached. An
   ancestor more than `--max-generations` above the starting person is
   recorded but never queued. One deliberate exception: a person named
   **only** by a parent cell (`father:`/`mother:` grandparent row or a
   register Father/Mother column) is granted up to
   `--search-discovered-parents` extra hops (default 1) so their own family
   sheet is searched -- still capped by `--max-generations` and the request
   budget. Under `--strategy direct-first` (and, for its
   ancestor-anchored phases, `--strategy ancestors-first`) the queue is not
   a plain FIFO: the tier each entry belongs to is recomputed at pop time
   (see [Search order](#search-order) below), so a person who
   was queued as collateral can be promoted to a direct-line tier if the
   graph grows to show a path before their turn comes.

#### Proximity search

ODESSA supports a proximity query (`<term> w/<n> <term>`, either order),
and the crawl uses it as the third query in every category. It is what
reaches a person who has no record of their own: a bare child row on a
family-group sheet carries only a given name, while the family surname sits
on the parents' rows. Neither exact phrase `"<given> <surname>"` nor
`"<surname> <given>"` occurs in that document, so without the proximity
query the sheet is never fetched and the child exports alone. The window is
175 terms -- the measured maximum child-to-surname distance in the reviewed
corpus is 157, so 175 adds margin -- and the query is
deduplicated against the two exact orders, which are still issued first.

The cost is one extra search request per category: **3 instead of 2 per
person**, or 48 instead of 32 over all 16 categories. The query is issued
for every person, including one who already has an ordinary record, so the
hit cap, dedup and village filter apply exactly as they do to the exact
queries. To restore the pre-proximity two-query search, pass
`--no-proximity-search`; that is the rollback switch, and it also returns
INV-04's soft-budget bound to
`2 * <categories searched> + --max-docs-per-person`.

The two bounds do different jobs and you need both. A person's
*generation* is their signed distance from the starting person along
parent-child links -- +1 per step towards a parent, -1 towards a child,
and **0 across a spouse or sibling link**, which move sideways within one
generation. So a generation cap alone bounds nothing: husband -> his
sister -> her husband -> her husband's sister runs arbitrarily far
without ever leaving generation 0. `--max-tree-search-depth` is what
contains that; `--max-generations` stops a single lineage being climbed
forever.

#### Search order

The default `--strategy ancestors-first` is a two-phase crawl. Phase one
climbs the direct ancestor line oldest-first -- great-grandparent before
grandparent before parent -- up to `--max-generations`. Phase two sweeps
back down from those oldest ancestors, searching their descendants within
whatever request budget remains. Because that downward sweep reaches people
a direct-line-first order never does, ancestors-first is an *eligibility
expansion*: it searches more people than the rollbacks, not merely the same
people in a different order.

`--strategy direct-first` (a rollback) drains the queue most-direct-first
across five tiers: **self** → **ancestor** → **descendant** → **collateral**
→ **unconnected**. `--strategy bfs` restores the plain breadth-first hop
order the tool used before. `direct-first` and `bfs` search exactly the same
people as each other -- neither adds or removes anyone relative to the other.
Within a tier, arrival order is preserved, so two ancestors discovered at the
same step are searched in the order they were found.

Directness is computed from parent-child paths to the starting person in
the *growing* graph -- it is never guessed from relationship labels. Because
the graph grows as the crawl runs, a person can move to a closer tier between
when they were enqueued and when they are actually popped. The tier is
recomputed at pop time, which is exactly what promotes a direct-line person
who was first discovered while only a collateral path was known. This
promotion is visible in the log as:

```
Re-promoted Erwin Dahlmann: collateral -> ancestor
```

All three strategies honor `--max-tree-search-depth`, `--max-generations`
and the bounded parent-cell allowance `--search-discovered-parents`; the
strategy flag changes which people are searched and in what order, never the
bounds themselves. A person the classifier cannot place (no
known path to the starting person yet) lands in the `unconnected` tier and is
served last -- it is never dropped.

Every pop logs the tier it used:

```
[depth 2] Searching for Erwin Dahlmann (tier: ancestor)
```

That log line is the durable record of the actual search order a run used.

### How relationships get established

There is no structured API -- search results are old-CGI-style HTML with
no fixed layout. Two complementary extraction mechanisms run over every
document's text:

- **Regex/heuristic phrase matching**, in both English and German (the two
  languages Bessarabian-German documents on the site are typically written
  in): phrases like "son of", "wife of", "married", "Sohn des", "Tochter
  von", "Ehefrau", "geb."/"verh." for maiden/married names. These matches
  are **subject-centric** -- they link the crawl's current subject to one
  named relative found nearby in the text.
- **Family-group-sheet parsing**, for ODESSA's structured "Koblenz
  extraction" tables (`husband:`/`wife:`/`children:`/`father:`/`mother:`
  row labels, one person per row). Once a sheet is confirmed to be about
  the crawl subject (they match the husband, wife, or one of the
  children), every parent-child pair in that sheet is extracted directly
  -- both parents to every child, and both spouses' own parents -- **not
  just the ones touching the subject**. This is what lets a single visit
  to one document link an entire family, rather than requiring the crawl
  to separately re-discover and revisit every family member.

  **Remarriage sheets and the husband-only rule.** When a sheet lists
  more than one wife (`wife 1:` / `wife 2:`), the sheet does not say
  which marriage a child belongs to. Rather than invent a mother-child
  edge that a reviewer cannot verify from the export, the tool attaches
  children to the husband (the unambiguous side) only, and leaves the
  mother edge absent. If a sheet lists more than one husband, the same
  rule applies in reverse: children attach to the wife only. If both
  sides are numbered, no parent edge is emitted at all. In every case
  the child still appears as a named person in the export -- a missing
  parent link is an honest signal that the source did not resolve it,
  not a lost person. The missing link can be supplied by a human
  reviewer in Gramps.

  **Prose matches on columnar registers (D053).** The narrative spouse
  phrases ("married", "wife of", and the like) only bind on documents
  that read as prose. A document that presents as a columnar
  vital-register table (the survey's un-parsed register formats -- rows
  of child, date, place, father, mother) is a register class even when
  the register parser refuses it for a missing header, and a register
  row that happens to contain spouse-of text is not evidence of a
  marriage: prose spouse patterns are gated off on such documents, so a
  columnar birth-index row cannot mint a spouse edge. Label-based
  patterns (the family-sheet `husband:`/`wife:` rows and their German
  register-row equivalents) are deliberately not gated -- they are the
  structured shapes those documents actually are.

  **Register record kind (M010).** The register parser derives the
  document's record kind (birth / death / baptism) from its own leading
  lines -- "Neu Arcis Birth Records, ..." style first lines and their
  German counterparts -- cross-checking it against the header's column
  vocabulary, and never guesses: leading lines that state no kind, or name
  two event classes (a "Births and Deaths ..." title), refuse the document
  with `kind-undecidable`; a header column naming the opposite event class
  (a "Date of Death" column under a first line claiming births) refuses
  with `kind-disagrees`; more than one Father+Mother header line -- a
  births-and-deaths compilation whose sections share one column geometry
  but not one row semantics -- refuses with `multi-section`. Every refusal
  emits nothing and logs its reason code in the per-document DEBUG line.
  Baptism-kind registers parse as the birth-event class (a baptism row
  states the birth fact; the vocabulary keeps the kinds distinct so a
  disagreement is still caught). Death-kind rows contribute their dates as
  **death** data, never birth data: a death register row cannot poison a
  person's birth year, and a fresh export therefore differs from older
  exports on death-kind documents by design.

  **Register parent pairs.** A register row names both of its child's
  parents in the Father and Mother columns. Reading that row because the
  subject is *one* of the two parents records that parent's child edge and
  the couple's marriage edge; after the crawl finishes, the other parent's
  child edge is completed from the same row when that parent is already one
  of the subject's recorded spouses, so the child does not enter the export
  as a single-parent family beside a childless couple. (It runs post-crawl
  deliberately: adding the edge during the walk would change pedigree
  lineage and therefore which people the crawl searches.) Completion never
  mints a person and never guesses an identity: a cell that names no
  recorded spouse, or names more than one, leaves the edge absent (the
  ordinary chronological and structural gates still apply), and the person
  nodes are kept with an explanatory note when an edge is rejected.

Every candidate relative becomes a graph node via **identity matching**:
name normalization (case/diacritics/punctuation-insensitive) plus an
explicit, user-maintained spelling-variant table
(`odessa_tool/data/name_variants.json`) -- deliberately no fuzzy/edit-
distance matching, since silently merging two different people is worse
for a genealogy tool than leaving duplicate nodes for a human to merge by
hand in Gramps.

The same exact-data rule runs in both directions on a repeated name. Two
different real people who share a name are **split apart** by their
conflicting birth data: each keeps its own node, distinguished by a
*canonical* identity suffix -- the composite digest of every vital datum
the fact states (birth year, birth place, death year, death place) when it
states at least two of them, otherwise the historic single-datum form (the
stated year when a year is parseable, the normalized birth place
otherwise) -- so a repeat mention of the same person lands on the same
node however its birth data happens to be stated, and two same-named
same-year people from different villages no longer share one year suffix.
A later mention whose stated birth data **positively agrees**
with exactly one split-off identity -- every birth-data pair both sides
state is conflict-free, and at least one stated pair is exactly equal
(same year, or same place after normalization) -- is **rejoined** to that
existing node instead of minting a duplicate fragment. Reconciliation is
exact data comparison only (the same no-edit-distance rule as name
matching); when no split-off identity positively agrees -- or more than
one does -- the engine keeps minting a separate node: an ambiguous
duplicate you merge by hand in Gramps beats silently merging two real
people. Every rejoin is visible and countable in the run log as one
`[identity-rejoined]` INFO line, and a composite-suffix rejoin also writes
one name-free `[identity-composite]` DEBUG line (datum count and person id
only). A fact that states its **own** birth data
and exactly names an existing identity key (the canonical or composite
suffix an earlier split minted -- 1888 for the 1888-born identity) rejoins
that identity too, which matters when the two people sit inside the year
tolerance: 1882 and
1888 never contradict each other, so without the exact key the 1888 row
would drift onto the 1882 default. A repeat that states only some of the
datums a composite key encodes rejoins the name's single composite
identity only when its recorded data exactly matches what the fact states;
two composite identities make the partial repeat ambiguous and it keeps
the default routing. Only an *existing* key routes; nothing
is minted from it, and a near-miss (1883 against an 1888 identity) keeps
the old default routing. Because that is an identity-routing policy, it
has an explicit field rollback: `--no-exact-suffix-identity-route`
restores the pre-M060 default path exactly, so every non-conflicting fact
lands on the default identity as it did before, with no new identity and
no change to the matching tolerance.

A **death-before-birth** datapoint overrides a birth-PLACE-only agreement
in the cross-document resolver (M070/S02). Two same-named people from one
village whose stated birth years differ, one of whom died before the other
was born, are provably distinct: the physical impossibility outranks the
shared village, matching the extraction merge's own no-place-guard split.
The override is deliberately narrow -- both sides must state a birth year
and those years must differ. Equal stated years (or a missing year on
either side) keep the M047/S03 reading: a death before birth on an
otherwise-identical identity is a lifespan data error, one node with a
reviewable note.

A date-less `died` remark and a dated death are also two people when the
parents differ (M091). A family-sheet child row that says only `died` (no
date) is a terminal person -- died young, no recorded marriage -- while a
dated death anchors a different lifecycle; the two records are disjoint, so
no field-level conflict sees them. The resolver treats the date-less `died`
as a death event that contradicts a dated death, splitting them -- but only
when the fact's stated parents do **not** match the default's recorded
parents (a matching parent pair is positive evidence of one person, the
death-register shape). A birth-stating **parent** against a dated-death
default that died within a child lifespan of that birth splits the same way,
so the order the grandparent and children sheets arrive in no longer changes
the answer. A disappearance (`missing`/`vermisst`) is not a death and never
splits, and a shared birth datum still reads the pair as one person
(M047/S03).

A death whose full date equals a recorded marriage on the same person is a
d./m. transcription error (M091): a person cannot die and marry on one day.
When a dated child is born after that date, the marriage reading is
corroborated and the death is withheld -- one name-free
`withhold-death reason=same-date-as-marriage` DEBUG line. No child born
after it, or a death restated by a second document, leaves the ambiguity for
a human.

Which person a document's relatives are attached to follows the same rule.
The search queue knows only a name, so a visited subject resolves back to
the *default* identity under that name; when the document's own subject row
states birth data that resolves to a different same-named identity, the
sheet's spouse/sibling candidates attach there rather than to the default
(and remain unlinked if the record itself names two matching subject rows
resolving to different identities -- an ambiguous document decides
nothing). A subject row stating no birth data of its own keeps the historic
anchoring, and the routing is one `routing this document's relatives
there` INFO line in the run log.

A spouse mention is reconciled with the subject's already-recorded spouse
**before** a second node is minted (M070/S04). A wife named under two
source spellings can resolve to a fresh identity suffix purely because
identity resolution is order-dependent (the conflicting default present at
one mention is gone or rejoined at the next); when exactly one recorded
spouse carries the same canonical name key and the mention's own birth data
is EXACTLY equal to that spouse's (same year, same normalized place), the
mention reopens the recorded spouse instead. The decision is one name-free
`[spouse-reconcile] action=reuse-recorded-spouse` DEBUG line. Two
same-named recorded spouses (a real serial-marriage shape), a data-less
mention, and a within-tolerance-but-different year all keep the ordinary
route -- never pick between people on a guess.

A spouse edge built from a sheet row also records that row's own stated
birth data. The post-crawl family-consistency pass re-checks it after every
document has merged: if the same-named person the edge was attached to is
contradicted by the row's own data, and exactly one other same-named
identity positively agrees with it, the edge (and that union's recorded
marriage) moves there. A duplicate identity the move leaves hollow -- it
carried no other family of its own -- then merges into its survivor in the
same pass, so one person is one node with one child set (`merge-identity` /
`duplicate-identity` in the ledger) rather than a duplicate surviving until
the next run. When no identity or more than one agrees, the edge
is withheld instead -- both people stay, each carrying a reviewable
"Family consistency pass withheld the spouse edge ..." note -- because
moving it would be a guess between real people. Every decision is one
name-free `[family-consistency] action=reassign-spouse` (or
`withhold-spouse`) DEBUG ledger line, and a missing datum or a
within-tolerance difference is never treated as a mismatch.

The same pass can move a whole family. When one identity states a birth
and a death that put the person **under the minimum marriage age**, and
every dated family event it holds -- each recorded marriage year, each
child's stated birth year -- falls more than a year after that death, the
recorded family cannot be that person's at all. The family (the spouse
edge, the recorded marriage, every child edge) then moves to the
same-named adult the source itself names for it: the recorded spouse of
the same marriage partner, or a recorded parent of one of the children.
With no such identity one is created with no death, and with more than one
the family is withheld on both sides with a reviewable note -- never
guessed. The death-correct person keeps birth, death, parents and siblings
only, and the move is one name-free `action=reattach-family
reason=death-before-family` DEBUG line. Because that moves real marriage
and child facts between same-named people, it has a field rollback:
`--no-death-before-family-reattach` skips the sub-pass, leaving the
pre-M060/S06 shape exactly as it was.

The same pass can also split one father into two. When a single person
holds **exactly two recorded unions** -- a union being the parent pair a
child's recorded father and second parent cells spell, so a child with an
unstated second parent is never a union -- and **each union has at least two
dated children**, the two childbearing windows are the evidence: one man
cannot have fathered both sets at once. If those windows share more than a
single calendar year, or one birth falls strictly inside the other union's
window, the younger union (the later first dated child) is the one that
cannot be his, and its spouse edge, recorded marriage and children move
onto a fresh distinct same-named identity. Every serial shape **refuses**:
adjacent or touching windows, windows a year apart, unions with too few or
undated children, a child whose second parent cell is unrecorded, two
partners carrying one name, and two partners joined by any recorded edge
all stay one father with both wives -- an ordinary remarriage is never
split. The split is one name-free
`action=split-concurrent-union-father reason=overlapping-childbearing-windows`
DEBUG line with person ids only, and the new father carries a reviewable
note. Because it invents a father, it has a
field rollback: `--no-concurrent-union-father-split` skips the split
entirely and leaves the single fused father holding both unions exactly as
the crawl resolved them.

The same pass can merge two differently-named people that are one
family-sheet row transcribed by two different documents -- the shape a
source family's two sheets produce when they disagree on a middle name
while stating the same birth date, parents and siblings. The merge needs
the **same fully-dated birth** (year, month *and* day), the **same recorded
parent set**, **at least two other shared children**, compatible
place/death/sex data and no edge between the two people. It is refused
whenever a **single document names both people** (the twin guard: the two
identities' parent-child edge documents must be present, non-blank and
disjoint, so two twins who differ only in given name are never folded and
an unnamed document cannot prove the pair came from two sources), and a
**year-only or partial birth date** is never enough evidence. The given
names differ, so the name key can never fold them and this merge
deliberately uses **no string similarity** -- matching is INV-02 name-only
plus structure, never edit distance. Because it collapses two real nodes
into one, it carries a field rollback: `--no-cross-document-row-merge`
skips the merge and leaves both transcriptions as separate nodes exactly
as the crawl resolved them.

Row provenance also decides which facts may land on a node at all. A
**bare child-list row** -- an empty surname cell followed by two or more
names, the sibling list of some family's sheet -- names nobody, so it
cannot be anyone's own `Surname, Given` row. When such a row's fact
resolves to an identity that already holds a spouse edge recorded from a
**different document**, its vital fields are withheld instead of fused:
the person node is kept with an explanatory `NOTE` (INV-03 -- a rejected
fact never drops the person), her recorded spouse edge is left alone, and
the decision is logged name-free. The guard compares no names by distance
or similarity, only the row's exact shape and the spouse edge's document
URL. Its field rollback is `--no-childlist-row-provenance`, which restores
the pre-M063 pass-through exactly.

The surname set a node carries is restricted the same way. The
`geb. X`/`verh. X` extractor reads markers anywhere in a document,
including remark text, an unrelated wife's cell and neighbouring families'
rows that merely shared a result page. After the crawl, a surname is kept
only when it is the person's own-cell surname (casefold plus an `ue` -> `u`
fold) or a recorded marriage partner's surname, plus any spelling the
variant table explicitly links to the own-cell surname; everything else is
removed and the node carries an explanatory `NOTE` naming the removed
count only, never a surname string or person id. Removal is display-only
-- the surname set is not the identity key and never changes lineage. Its
field rollback is `--no-surname-harvest-guard`, which restores today's full
harvest exactly.

A fact that carries **no source document of its own** for the vital data it
states (an empty provenance URL -- the honest-absence shape a fact built
without provenance has) has nothing in the record evidencing its datapoint.
Identity resolution may not mint a competing same-name identity from such a
fact: where the datapoint conflicts with the existing default identity, the
split is withheld and the fact stays on that default, which carries an
explanatory `NOTE` (INV-03 -- the rejected split, never the person). The
decision is logged name-free (ids and stated years only). A fact *with* a
source document, and the record-context routing above, are untouched. Its
field rollback is `--no-source-less-mint-guard`, which restores the pre-M064
minting exactly (the source-less fact splits off its own node).

The same guard covers the **positively agreeing fact**. A fact whose stated
birth data positively agrees with the existing default identity -- every pair
both sides state is conflict-free under the tool's own comparisons, and at
least one stated pair is exactly equal (the same extracted year, or the same
normalized place) -- is evidence of the *same* person, so it may not mint a
competing same-name identity either. The one shape that reaches the mint path
with agreeing birth data is a name with no birth year on either side, the same
birth place, and differently dated death events: the birth datum agrees while
the death event does not, so the agreement is ambiguous and the split is
withheld with the same explanatory `NOTE` (INV-03) instead of guessing either
way. The death disagreement then lands as the ordinary source-disagreement
note, exactly as it would for a birth-anchored identity. Two distinct death
events for a name that states **no birth data at all** are untouched: there is
nothing to agree on, so the death event remains the identity's only anchor and
the split stands. The decision is logged name-free (ids and stated years
only), and `--no-source-less-mint-guard` restores today's split for this half
as well.

A mention that states **no birth data of its own** (a name-only husband
row, a remark-level marriage's spouse side, a data-less register parent or
child cell, a death row) resolves its identity against the birth data the
*same record's* other labeled rows state for that name. If the record's
stated values for that name collapse to exactly one, the mention joins
that identity instead of drifting to the nearest default -- this is how a
name-only row on one sheet finds the man whose birth another sheet of the
same page states, and how an infant's death row named after its own father
stops killing that father's later marriage. The look-up is deliberately
conservative: if the record states zero or two-or-more distinct values for
the name (after excluding rows that provably name different people, e.g.
two same-named children listed side by side), or if the mention's own row
states partial birth data, propagation switches off and the plain routing
above applies. Context values are identity-resolution-only and are never
merged into the person's attributes, evidence, or exports -- a person's
birth data remains what its own rows state, citations included. And a
parent-child row whose two sides resolve to the same node (a person cannot
be their own parent) is positive evidence of two different people: the
child side splits onto a distinct `distinct-from-{...}` identity instead of
merging its death-only data into the same-named parent, and the impossible
self-parent edge is rejected while both people stay in the export. Any
duplicate the split mints is one you merge by hand in Gramps.

**Same-named child, different parent pair.** When a record states a third
distinct parent for a child, the crawl first compares the record's own parent
*pair* with the parents already recorded: a provably different pair is a
different family's statement about that name, so the child splits onto an
identity keyed by the pair's canonical parent names and the relationship
survives instead of being dropped (an incomplete pair keeps the ordinary
rejection -- absence of evidence is never a split). Since M068 the comparison
is statement-vs-statement: each parent cell is read exactly as the row states
it -- canonical name plus that row's birth year and place -- and the recorded
side is the same statement, persisted on the child's parent edges when they
were recorded rather than re-derived from the parent nodes. That distinction
matters because re-reads can resolve one row's parent names to different
*duplicate nodes*; the statements then say the record names the same family,
so no competing child identity is minted -- the extra parent is left
unlinked with the explanatory `NOTE` and one name-free `[parent-statement]`
DEBUG line naming the two ids -- while a statement that genuinely differs
still splits. `--no-parent-statement-identity-guard` restores the node-id
comparison exactly.

The split identity itself is keyed on the **whole statement** (M068/S03): two
genuinely different same-named couples -- the same canonical parent names
stated with different birth data -- no longer collide on a name-only suffix.
The minted suffix is a deterministic, year-free digest of the statement set
(`statement-...`, lowercase letters only), so it can never be misread as a
stated birth year and never reaches an export: it is an internal
identity-index key only.

Two residual duplicates the same evidence can now collapse. First, the
post-crawl duplicate merge compares parent sets by resolved *node* ids, so two
same-named children whose parent statements are equal but whose parent nodes
duplicated used to read as "different parents" and stay split forever; with
`residual_same_statement_merge` on, such a pair falls through to the vital
compatibility, anchor and redundancy checks instead of refusing on the node
difference, and the concurrent-union and fused-spouse markers still refuse it
(`--no-residual-same-statement-merge` restores the node-id refusal exactly).
Second, the birth-data comparison runs on year, month and day, so two sheets
transcribing one person with a day or month disagreement read as incompatible;
with `day_level_birth_tolerance` on the dates are compared on year alone, so a
same-year day/month difference merges while a different year or a conflicting
place still refuses (`--no-day-level-birth-tolerance` restores the
year+month+day comparison exactly). Neither relaxation widens the
same-year refusal or the redundancy/anchor checks, so two data-bearing
identities holding their own families are still refused, never merged by the
tolerance alone.

A third residual shape is the **dropped** parent edge rather than a
duplicate. The duplicate-`stable_id` census surfaces one person as two nodes
with the same content stable id (same name, birth and death) and the same
recorded spouse where one node carries a father and a mother cell and the
other's father-or-mother cell is empty. That empty cell is a parent edge lost
on the split-off node, not a parent disagreement: the deliberate
different-parent split requires **both** nodes to state a parent and for the
stated parents to differ, so a cell one node never states is missing data.
With `rederive_missing_parent_edges` on, the pass copies the fuller node's
edge -- its evidence and its recorded parent statement unchanged -- onto the
partial node before the duplicate merge re-runs, so the pair becomes
parent-set equal and collapses. It requires a strict name-key subset with at
least one stated parent, and it reuses the merge predicate's own guards for
"these are two people" (a direct edge, the concurrent-union and fused-spouse
markers, a family postdating a stated death, a recorded sex conflict): a
parentless node, a differently stated parent and a pair with no shared spouse
are never touched, so a genuinely distinct same-named person never gains a
fabricated parent. `--no-parent-edge-rederivation` leaves the empty cell
exactly as the crawl resolved it.

The other half of the same residual is a parent name in the wrong **cell**.
A cell's role is the sex its labelled column states -- D-14 never guesses sex
from a name -- and sex is a statement-backed fact, so a shifted cell leaves
the parent node holding both values while only the merge winner decides the
exported HUSB/WIFE slot. With `reattribute_shifted_parent_cells` on (sub-pass
5c), the winner moves to the value a document corroborates by placing the
same child's other parent in the complementary cell: a record stating a
complete, self-consistent couple is evidence, a record naming only the one
cell is not. Nothing is added, removed or re-pointed, and two records stating
opposite complete pairs leave the node alone (an ambiguity for a human), so a
genuinely different parent name stays where the source put it.
`--no-parent-cell-reattribution` keeps whichever cell the crawl recorded
first.

A pair that is *still* same-sex after that repair is a real conflict rather
than a shifted cell: the repair's terminal step withholds the later parent
edge (INV-03: the edge is rejected, both people stay, both carry the
reason), so the export never renders a same-sex HUSB/WIFE couple. The check
runs after the repair on purpose -- at edge-add time the same signature is
also produced by a shifted cell, and rejecting there deleted a true parent
before the complete pair that explains it could be read. The rollback
switch skips this withhold too, because the pre-repair export slotting it
restores is exactly the same-sex FAM with `families()`' existing "both
recorded same sex" review note.

The duplicate-`stable_id` census still leaves one class the legacy merge
predicate refuses by design: two same-name identities whose stated facts
agree but whose *families* were recorded as fragments. The same-content
evidence route (`same_content_duplicate_merge`, M077) names the positive link
instead of inferring one from a name: **identical complete birth data**
(year, month and day) with a compatible place; a **family-less fragment**
whose recorded parent names are a subset of the fuller node's (a dropped
parent cell is missing data, never a different statement); or the **two
halves of one union**, where one node holds the spouse edge and the other
the children of that same co-parent (or a spouse of one is a co-parent of
the other's child). Every link is compared with the machinery's own rules --
no edit distance, no similarity score -- and the existing statements of two
people still refuse: a direct edge, a differing stated parent name, a
differing year or place, two stated sexes that differ, two distinct dated
death events, the concurrent-union and fused-spouse splits, and a third
data-bearing account the fragment could equally restate (the merge must be
the only reading, not a pick between two). A merge never creates an
impossible marriage: a moved spouse edge more than a plausible generation
away is withheld with an `INV-03` note on both people instead of being added.
A final merge runs again after the withhold passes, so an identity whose
recorded family was withheld (and is therefore hollow) still collapses.
`--no-same-content-duplicate-merge` restores the legacy predicate exactly
and skips that final run. The child birth/death record-link shape is
deliberately left to its own pass, which owns the death-after-birth window
and the "exactly one death identity" ambiguity rule.

One more duplicate comes from extraction rather than the graph. Extraction's
within-document same-name split is graph-free: it suffixes one same-named row
of a document from that row's own birth data so two rows of one document
cannot merge. The suffix is a document-local disambiguator, not a claim that a
person already recorded from another subject's pass is a different person.
Subject matching is name-only, so re-parsing a multi-family document under a
second same-named subject can give the first-listed same-named row the
unsuffixed slot and hand a later row -- possibly the one the graph already
holds as its default -- a birth-data suffix, minting a duplicate node for one
real person. With `agreeing_suffix_rejoin` on, such a suffix is dropped when
the unsuffixed default identity states exactly the same birth data (year and
place compared with the machinery's own rules; a different year or place,
missing data on either side, or no default keeps the suffix), and the
exact-suffix rejoin no longer shadows that agreeing default. A genuinely
different same-named person still keeps its suffix, so the within-document
split for two different children is unchanged
(`--no-agreeing-suffix-rejoin` restores the old routing exactly).

Documents can also disagree on the stated birth year itself while still
describing one person. When documents disagree on a stated year -- still
close enough to mean one person, under the split threshold above -- the
field is settled by a **corroboration vote**: the year stated by two or
more documents wins over a first-stated outlier, however the dates are
shaped ("18 Jan 1908" and bare "1908" both state year 1908, and one
document stating two shapes of the same year counts once); a 1-v-1 tie
keeps the first-stated year, a 2-v-2 tie keeps the incumbent. The
disagreement `NOTE` names every citing document alongside each value, so
the source cluster a reviewer must judge -- including a cluster that
agrees with itself but is wrong -- is visible in the review explorer and
in the GEDCOM `NOTE`. Same-year day/month disagreements keep the shorter
citation-count plurality note, and years far enough apart to mean two
people still split instead of voting.

### Cross-crawl identity (M048)

`P<n>` ids are **in-run handles**, not identities: they are minted in
discovery order, so a re-crawl renumbers them and the same `P<n>` can
mean a different person in the next export. M048 defines the cross-crawl
identity in `odessa_tool/person_identity.py`: the INV-02 name key
(normalization plus the curated variant table, exact match only) plus the
person's stated birth/death data, canonicalized the way the graph's
identity suffix is (a 3-4 digit year, otherwise the normalized place),
rendered as a deterministic sha1 content digest. Unchanged content
returns the same stable id across crawl orders; a differently stated
birth year (or name/place) returns a different one. Two genuinely
different people who share a name **and** the same stated -- or wholly
absent -- birth/death data still share an id: that residual is INV-02's
deliberate "leave a duplicate for a human to merge rather than guess a
split" rule.

S04 wired that id through the running system without changing `P<n>`:
`PersonGraph.person_stable_id(person)` computes it on demand from the
person's final fields, and every deliverable carries it additively --
the people CSV gets a `stable_id` column beside `id`, each GEDCOM INDI
record gets a `1 _STID` line, GraphML/JSON nodes get a `stable_id`
attribute, and each review-index person entry gets `stable_id` with a
`stable_fact_id` on every person, relationship, marriage and warning
fact. The review-verdict sidecar records that `stable_fact_id` on new
verdicts and recalls, and re-anchors existing verdicts by it (falling
back to the legacy `stable_key` only for records written before the
field existed). `P<n>` and every existing fact id remain the in-run
keys, so nothing that consumed them changes shape.

The measuring instrument is
`scripts/measure_person_identity.py`, which reads a `<base>_people.csv`
export and prints name-free collision/merge counts (no names, ids,
paths, or timestamps):

```bash
python scripts/measure_person_identity.py odessa_results/<base>_people.csv
```

The measured prototype rates, the synthetic pinned census, and the
recorded real-corpus baseline are in `docs/open_tasks.md` section 43.

### Sanity checks

Real source documents contain typos, misaligned table columns, and (most
commonly) two different real people who happen to share a name -- often
across generations, e.g. a grandson named after his grandfather. Before
any new relationship edge is added to the graph, it's checked against two
independent families of sanity check. **A failing check never drops the
candidate**: the person still gets a `Person`/GEDCOM entry (so a human can
review them), but the relationship is not linked, a note is attached
explaining why, and the crawl does not walk any further from that
candidate. Checks only fire when there's actual conflicting data --
missing dates or missing structure never trigger a rejection.

**Chronological plausibility** (`odessa_tool/sanity.py`), checked wherever
enough birth/death/marriage data is known:

| Check | Rule |
|---|---|
| Parent/child age gap | Child must be born ≥ 12 years after the parent, and no more than 52 years after a parent recorded as female / 75 years after a parent recorded as male. A parent whose sex was never recorded gets the looser 75-year bound |
| Posthumous birth | A child born more than 1 year after a parent's death is rejected |
| Lifespan | Death year ≥ birth year, and lifespan ≤ 110 years |
| Marriage age | Both spouses must be ≥ 12 years old at the marriage year, and the marriage must fall before either spouse's death |
| Sibling birth spacing | Two siblings born ≥ 9 months apart, unless the full day+month+year is identical (twins) -- only enforced when full dates are known for both |

**Graph-structural integrity** (`PersonGraph.check_structural_integrity`,
`odessa_tool/graph.py`), independent of any date data:

| Check | Rule |
|---|---|
| Ancestry cycles | A new parent-child edge is rejected if the proposed child is already recorded as an ancestor of the proposed parent -- nobody can be their own ancestor |
| Conflicting relation types | `parent-child`, `spouse`, and `sibling` are mutually exclusive between any two people; whichever type was established first wins |
| Too many parents | A 3rd *distinct* parent recorded for one child is rejected -- real biological parents come in pairs, and even a step-parent from a remarriage gets their own family-group sheet in ODESSA's format rather than a 3rd slot on this one |

Both families of check exist because of the same underlying cause: the
project's identity matching is deliberately name-only (see above), so two
distinct real people sharing a name/generation are the single biggest
source of bad data -- these checks catch the two ways that shows up
(implausible dates, and impossible graph shapes) without trying to solve
the harder identity-resolution problem itself.

**Same-sex spouse/marriage guard.** Sex is only ever recorded from an
explicit structured label (never guessed from a name), so two endpoints
that both carry a *recorded* sex and the same one are positive evidence
the attachment is wrong: the spouse edge or marriage is withheld, both
person nodes stay with an explanatory note, and the edge is not walked
further. The log line is INFO on purpose -- this is a soft, date-free
guard (a same-sex couple is not a chronological impossibility, so it is
not the WARNING-class rejection the date checks use), but a male-male or
female-female spouse edge built from two explicit labels is positive
evidence of a misattachment. A spouse whose sex was never recorded takes
the ordinary missing-data path, unchanged.

### Script flow

```mermaid
flowchart TD
    Start(["CLI: --given / --surname / ..."]) --> Init["Build CrawlConfig,<br/>seed queue with root person"]
    Init --> Loop{"Queue empty,<br/>or budget exhausted?"}
    Loop -- yes --> Export["Write GEDCOM / GraphML / CSV"]
    Loop -- no --> Pop["Pop next (given, surname, depth)<br/>— default: ancestors-first climb-then-sweep<br/>(tier recomputed at pop time)"]
    Pop --> Visited{"Already visited?"}
    Visited -- yes --> Loop
    Visited -- no --> Search["Search each selected category<br/>(all 16 unless --categories),<br/>two name orders + proximity query<br/>(cache checked first)"]
    Search --> Hits{"Any hits?"}
    Hits -- no --> Loop
    Hits -- yes --> Fetch["Fetch full document<br/>(or use search snippet)"]
    Fetch --> Extract["extract_relatives():<br/>regex patterns +<br/>family-group-sheet parser"]
    Extract --> Facts["Merge birth/death/sex facts;<br/>check_lifespan()"]
    Facts --> ForEach["For each candidate relative /<br/>parent-child fact / marriage fact"]
    ForEach --> DateCheck{"Chronological<br/>sanity check"}
    DateCheck -- fail --> Reject["Keep person as a node;<br/>attach note;<br/>DON'T link; DON'T walk further"]
    DateCheck -- pass --> StructCheck{"Structural check:<br/>cycle / type conflict /<br/>3rd parent"}
    StructCheck -- fail --> Reject
    StructCheck -- pass --> Link["Add relationship edge;<br/>enqueue relative at depth+1"]
    Reject --> Loop
    Link --> Loop
```

When `review` is among the formats, the export step additionally writes
the self-contained review index and documents store -- see
[The review export](#the-review-export) under Usage.

This is inherently noisy. Known limitations:

- **Cross-family attribution errors.** Multi-family compilation documents
  (cemetery, village, church records) are no longer treated as one family:
  the parser splits such a sheet into couples -- each ordinal-1 `husband:`
  row opens a new couple, and the following `wife:`, `children:`, `father:`
  and `mother:` rows attach to that couple -- and emits your subject's
  spouse candidates and grandparent links only from the couple the subject
  actually belongs to. Within a couple, each `father:`/`mother:` pair is
  attached to the spouse its *stated* surname reconciles with (the corpus's
  `wife:` rows carry the maiden surname, which is what makes this
  decidable), falling back to first-pair/second-pair order inside the
  couple only when surname evidence is absent or agrees with both spouses.
  Reconciliation is exact-match after normalization only -- the same
  no-edit-distance rule as name matching -- so a pair whose surname matches
  neither stated surname is never guessed onto a side: its two persons are
  still emitted as nodes, but the parent edge is withheld, and one INFO log
  line per sheet (`unreconcilable-grandparent-pair`, naming the document
  URL) tells you the sheet was ambiguous rather than the extraction having
  missed it. What reconciliation still cannot decide: a grandparent surname
  that matches both spouses (the order tiebreak then decides, possibly
  wrongly), and a wife whose row carries a married rather than maiden
  surname (her parents' pair is then withheld -- `docs/open_tasks.md`
  records the trade-off). The sanity checks above catch a wrong attachment
  whenever it produces an implausible date or an impossible graph shape,
  but a misattribution that happens to look chronologically and
  structurally fine can still get through.
- **Confidence gating.** A relationship only becomes a structural
  `HUSB`/`WIFE`/`CHIL` link in the GEDCOM file if its confidence is at or
  above `min_confidence_for_structural_fam` (default 0.5, in
  `odessa_tool/config.py`). Everything else -- including all sibling
  relationships, which GEDCOM has no standalone tag for -- is recorded
  only as a `NOTE` for manual review. The GraphML/DOT/PNG export always
  includes *everything*, gated or not, so you can see what got filtered.
- **Name splitting and sex.** Splitting a matched name into given/surname
  assumes Western given-then-surname order and may be wrong for
  patronymics or multi-word surnames. `SEX` is only ever written from an
  explicit, high-confidence structured label -- never guessed from a name.
- **Name matching.** Spelling-variant merging (`odessa_tool/data/name_variants.json`)
  is exact-match-after-normalization plus an explicit variant table you
  can extend -- there's no fuzzy matching, so two spellings not listed
  together may show up as separate (duplicate) people for you to merge
  by hand in Gramps. The same conservatism bounds the birth-data rejoin
  described under identity matching above: a repeat mention rejoins a
  split same-named identity only when its stated birth data exactly
  agrees with that one identity -- anything ambiguous stays a separate
  duplicate node for you to merge by hand.
- **Parent-cell-only discovery is bounded.** A person named only by a
  parent cell (`father:`/`mother:` grandparent row or a register
  Father/Mother column) is searched up to `--search-discovered-parents`
  extra hops beyond the normal gate (default 1), because without it the
  children on their own family sheet are silently lost. It is still a
  bound, not a guarantee: a parent-cell-only person discovered further out
  than that (or beyond `--max-generations`) is recorded with their edge
  but never searched, so their own family sheet's children stay absent.
  Raise the flag to trade request budget for that recall; `0` restores the
  pre-M042/S06 behaviour.
- **Partial results by design.** The request budget means a
  well-documented family can exhaust `--max-requests` before
  `--max-tree-search-depth` is reached. The crawl always returns what it has found so far rather
  than failing outright.

Treat the output as a **research aid that needs manual review**, not a
ground-truth family tree.

### The post-crawl repair tail

After the crawl stops, `PersonGraph.reconcile_family_consistency` runs
fifteen ordered sub-passes over the whole graph (reassign a wrong-generation
father, move misattributed deaths, merge duplicate identities, re-derive a
dropped parent edge from a same-`stable_id` sibling, re-attribute a shifted
parent cell, split a concurrent-union father, withhold impossible
parent-child edges, and so on), then `split_fused_spouses` and
`flag_multiple_spouses` add their splits and review notes. These passes are
the export tail's dominant cost.

Since M073 the per-person family questions (`spouses_of`, `children_of`,
`parents_of`) and the keeper tie-break's edge count are answered from ONE
shared adjacency index -- a single O(edges) walk rebuilt lazily whenever the
topology changes -- instead of rescanning every relationship per call. The
passes are therefore O(people + edges) rather than O(people x edges). No
repair decision changed: `tests/test_post_crawl_output_stability.py` runs the
whole tail twice, once with the pre-M073 full-scan helpers monkeypatched back
in, and pins GEDCOM, CSV and the repaired graph (people, notes, relationships)
to byte-identical output, plus a digest of that output.

Two offline, synthetic-only scripts measure it and are safe to run anywhere:

```bash
python scripts/profile_post_crawl_passes.py            # which sub-pass dominates
python scripts/measure_post_crawl_index_speedup.py     # pre-M073 vs indexed wall clock
```

`profile_post_crawl_passes.py` reads the sub-pass list out of
`reconcile_family_consistency`'s own source, so it cannot drift from the code
it profiles. `measure_post_crawl_index_speedup.py` reports roughly 4-5x on a
synthetic graph of a few thousand people; the gain grows with graph size,
because the removed cost was quadratic.

## Test cases

Tests never use real personal data. Fixtures (`tests/fixtures/`) are
synthetic documents written for this project. The one test that talks to
the real site (`tests/test_live_integration.py`) is skipped by default and
uses **Karl Stumpp (1896-1982)**, the well-known historian/chronicler of
the Bessarabian Germans -- a long-deceased public figure -- as its test
subject; it never runs in CI.

For manual/live verification runs beyond that one automated test, see
[`docs/test_subjects.md`](docs/test_subjects.md) -- a curated list of
deceased, historically notable Bessarabian Germans (sourced from
Wikipedia) to try with the CLI yourself. Living people are deliberately
excluded, and this list is not wired into the automated test suite.

The zero-live replay used to verify engine changes is certified with the
record -> warm -> replay protocol described under **Replay-cache verification:
record, warm, replay** in [The response cache](#the-response-cache) above; its
final `--on-miss abort` replay is the certificate that the warm cache covers
the traversal. The pinned certificate report lives at
`odessa_results/M092_certificate/replay_report.json` (gitignored operator
state); `tests/test_m092_zero_miss_certificate.py` asserts its contract there
and loud-skips on a fresh clone that holds no certificate.

## Development

```bash
pip install -e ".[dev,dot]"
pytest                       # offline unit tests only
ODESSA_LIVE_TESTS=1 ODESSA_LIVE_TEST_CONTACT="you@example.com" pytest tests/test_live_integration.py
```

To measure the file-size cost of per-fact provenance across a synthetic
corpus (no network, no personal data):

```bash
python scripts/measure_evidence_cost.py          # default 46,000 people
python scripts/measure_evidence_cost.py --people 2000   # quick smoke-check
```

This prints baseline vs matched-row vs block GEDCOM sizes and percentages.
The measured numbers for the ~46k corpus live in `docs/open_tasks.md`
section 4; once a real warm-cache run is available, update that section
with the actual export delta.

### The non-Bessarabian coverage benchmark

`scripts/non_bessarabian_coverage.py` is the standing benchmark for the
non-Bessarabian extraction gap. It runs offline against an existing review
export and its warm response cache, writes nothing and makes no network
request:

```bash
python3 scripts/non_bessarabian_coverage.py          # defaults to odessa_results/<base>_review.json
python3 scripts/non_bessarabian_coverage.py --json   # the same record, machine-readable
```

It prints, per category and per format, the stored documents, data rows,
blood-relative person-document records, covered/uncovered records, register
refusal reasons and any source URL the export cites but cannot replay,
plus the covered/uncovered totals. `--index`, `--kinship-csv` and
`--cache-dir` point it at another export or cache.

**It is name-free (INV-05).** The body carries counts, category names,
format names, refusal-class names and public document URLs only -- never a
person name, never row text, and never an input path (an export filename
can carry a person's name). The only place a path appears is the stderr
diagnostic for an unreadable input, which has to name the file so you can
find it. Two runs on one unchanged corpus print a byte-identical table:
sorted categories, formats and URLs, no timestamp in the body.

**Use `--json` and `--compare` to measure drift** (both stay name-free):

```bash
# save today's record as a baseline (keep it out of git: it is operator state)
python3 scripts/non_bessarabian_coverage.py --json > odessa_results/nb_coverage.json

# later: print the report, then the delta against that baseline
python3 scripts/non_bessarabian_coverage.py --compare odessa_results/nb_coverage.json
```

The saved record carries a stable `schema_version`, so a baseline reader can
key on it. The delta covers records/covered/uncovered, the per-category
split (changed rows only), every register refusal code present in either
record, and the missing source URLs as added/removed/unchanged. With
`--json --compare` the same delta is attached under an additive
`baseline_delta` key, leaving the record itself intact. The baseline path is
never echoed in the body.

**`--statement-mode` reports parser reach instead of the derived winner.**
By default `covered` is winner-based: a record counts when its URL supplied a
person fact that won the merge (or a relationship's evidence). That is the
standing M053 baseline and the number the F2 `covered 8 -> 12` records were
measured with, so it does not move. `--statement-mode` recomputes `covered`
from each person's `statements` instead -- every document the engine recorded
a *claim* for, losing claims included (schema 2, D193) -- plus the unchanged
relationship evidence, since relationships carry no statements:

```bash
python3 scripts/non_bessarabian_coverage.py --statement-mode
python3 scripts/non_bessarabian_coverage.py --statement-mode --json \
    > odessa_results/nb_coverage_statement.json
```

The record set (denominator) is identical in both modes; only the numerator
moves, so the two `covered` numbers are comparable. Statement coverage is a
strict superset of winner coverage, and the difference is exactly the losing
claims' documents. This is the statement-provenance follow-up to F2: winner
mode counts **12 of 81** blood pairs, while the F2 run parsed the document
for that exact person in **~66 of 81** -- the export's one-pointer-per-vital-
field granularity hid the rest. The mode is recorded as a top-level `mode`
field (`winner` | `statement`) in the `--json` record; a baseline saved in
one mode carries it, and `--compare` across the two modes exits `2` with one
error line naming the mismatch (a record with no `mode` key reads as
`winner`, the mode it was measured in). See the statement-mode re-derivation
subsection in `docs/open_tasks.md` section 55 for the owed real-corpus
numbers.

Exit codes: `0` when a report was printed (a machine without the corpus
also exits 0 with an explicit "no corpus" line instead of printing a
number), `2` when an input exists but cannot be read -- one error line
naming the file and no table.

The dated baselines, the measured post-fix delta, the remaining gaps and the
missing-source-URL decision are in `docs/open_tasks.md` sections 50, 51 and
52; the M054 parser closeout is section 55.

### The non-Bessarabian person-fact parsers (EWZ, GEDLIST, CEM)

Three non-Bessarabian formats now emit **subject-relative person facts with
row-level provenance** instead of being fetched and discarded. They live in
`odessa_tool/non_bessarabian.py` and dispatch through the M053 format
registry, so documents that do not match them keep the old behaviour and the
default crawl and export output is unchanged.

- **EWZ** (resettlement film index, the War Records shape): one row per
  person -- verbatim `Surname, Given`, a birth date and birth place, and a
  `gest. <date> [place]` death when the remarks cell states one. A shared
  film+frame number is the source's household arrangement, not a stated
  relationship, so no edge is derived from it.
- **GEDLIST** (sigil list, the Gedlist Files shape): `*` gives the birth date
  and place, `+` the death date and place, in any combination.
- **CEM** (cemetery listing, the Cemetery Records shape): the burial/death
  date and the cemetery. Section/Lot/Row plot coordinates are not emitted;
  they remain in the row's stored source line only.

The shared contract is fail-closed and conservative: a document that cannot
be read cleanly is **refused by name** (`ewz-columns-unreliable`,
`gedlist-sigils-unreliable`, `cem-columns-unreliable`) with no facts
emitted, never half-read; no fact is guessed; no parent-child or marriage
edge is ever inferred; and a truncated or ambiguous name is kept verbatim as
its own identity for a human to merge (INV-02), never fuzzy-matched.

Known limitations: the GEDLIST `c` (christened) and `b` (buried) sigils are
unread; CEM plot coordinates are not emitted and the multi-header cemetery
compilation is refused at detection as `conflicting-headers`; an EWZ header
that separates `Year` and `Birth Place` with two or more spaces refuses
`ewz-columns-unreliable` (fail-closed on a shape absent from the surveyed
corpus); and the coverage audit's local sniffer has its own CEM signature,
kept local so the M053 baseline stays comparable. The measured coverage
picture -- the M053 baseline, the warm-host re-measurement of 2026-11-19
(the covered-record count does not move: 8 with the parsers registered
and 8 with them unregistered), what each parser yields, and the
limitations -- is in `docs/open_tasks.md` section 55. A separate
parser-yield census (`scripts/non_bessarabian_yield_census.py`) records
what the registered parsers can attribute per format: 14,135
person-document pairs and 35,659 person facts on the 2026-11-19
corpus, 95 of them strict blood relatives. A targeted replay
(`--search-subject`) searches the blood relatives the parsers can resolve;
it raised covered records from 8 to 12 and showed the remaining gap is the
export's one-provenance-pointer-per-vital-field granularity, not crawl
order -- see F2 in the same section.

The **SPOUSE** household index (the Ship and Immigration shape) is registered
behind the relationship review gate rather than as a fact parser: it emits
review candidates (`CandidateFact`, one per row that names the subject) and
never a person fact or relationship edge. The census's schema 3 counts those
candidates (`candidates`, `candidate_pairs`, `candidate_kinds` and the blood
subset) beside all three fact counters (`facts` for person facts,
`parent_child_facts` and `marriages`), so a candidates-only format is
measurable and a future relationship-fact parser cannot be invisible. The
parser, the gate and the owed real-corpus yield are recorded in
`docs/open_tasks.md` sections 65-67.

The same census prints the **per-format precision gate** over the review
explorer's candidate sidecar (`<base>_review_candidates.jsonl`, or
`--candidate-store`). Precision is `accepted / (accepted + rejected)`;
pending decisions are counted but are not evidence. A format may auto-enable
(apply its candidates without per-candidate review) only with **at least 30
decided candidates and precision of at least 98 %**
(`AUTO_ENABLE_MIN_DECIDED` / `AUTO_ENABLE_MIN_PRECISION` in the script). A
format below the decision count is *owed* a reviewed sample and is never
auto-enabled by default; one rejection in thirty (96.7 %) already blocks. A
missing sidecar is an empty reviewed sample, not an error, and the table
carries counts and verdicts only -- never a name, row, document URL or path
(INV-05). **No format auto-enables today**: this checkout holds no reviewed
sample, so SPOUSE, RENZ and OTHERH are owed one, as recorded in
`docs/open_tasks.md` section 68.

## Package layout

```
odessa_tool/
  cache_cli.py       offline cache subcommands: list, invalidate, migrate, reconstruct
  cache_store.py     cache entry format: read/write/iterate/migrate (IO-only, no HTTP imports)
  candidate_facts.py the review-candidate sidecar for the gated relationship
                     formats (SPOUSE, RENZ, OTHERH; M055)
  cli.py             command-line entry point: the crawl flags plus the offline
                     subcommand dispatch (cache, review-serve, review-harness,
                     review-death-context, review-migrate)
  config.py          CrawlConfig, site constants
  crawl.py           the crawl orchestrator: recall seeding, the review-export
                     leg, the post-crawl repair tail
  csv_export.py      flat people/relationships CSV export
  extraction.py      regex/heuristic + family-group-sheet relative extraction (English + German)
  gedcom_export.py   hand-rolled GEDCOM 5.5.1 writer (+ the opt-in scope files)
  gedcom_validate.py read-only structural validation of a written GEDCOM file
  graph_export.py    GraphML / DOT / PNG export
  graph.py           PersonGraph (networkx-backed): identity merge, structural-integrity checks, family-group derivation
  http_client.py     rate limiting, retry/backoff, request budget, robots.txt disclosure
  invariants.py      the five architectural invariants (INV-01..INV-05) and
                      the soft-budget arithmetic, named and quoted by
                      tests/test_invariants.py -- no runtime call site
  kinship.py         read-only MRCA kinship classification, the kinship census
                     and the two kinship graph files
  logging_setup.py   console + file logging
  models.py          SearchHit, Person, Relationship, Evidence, FamilyGroup, ...
  non_bessarabian.py content-sniffed registry for the non-Bessarabian formats
                     (EWZ, GEDLIST, CEM person-fact parsers; M053)
  normalization.py   name normalization + variant-table identity resolution
  parsers_gedlist_ship.py  GEDLIST and Ship & Immigration layouts (M071)
  parsers_otherh.py  OTHERH one-off layouts with a grammar (M071)
  parsers_prose_spouse_land.py  PROSE, SPOUSE and LAND layouts (M071)
  parsers_war.py     WAR index layouts with a grammar (M071)
  parsing.py         search-result HTML parsing, village filter, text block splitting
  person_identity.py the M048 cross-crawl stable person id
  presence.py        identity-true "present in the previous export" lookups
  registers.py       extraction from ODESSA's columnar vital registers (M010)
  review_death_context.py  the measured war-death record (M045)
  review_explorer.py the review-serve explorer: stdlib-only localhost server
  review_export.py   the review index + documents store exporter
  review_graph_render.py   the explorer's on-demand family-SVG renderer
  review_harness.py  the offline verdict-measuring harness: fact, warning and
                     recall replay -- whole-graph replay for the latter two
  review_replay.py   the offline whole-graph replay for warning verdicts
  review_verdicts.py the append-only verdict/recall store behind the sidecar
  sanity.py          chronological plausibility checks (age gaps, lifespan, marriage age, sibling spacing)
  search_order.py    tiered search queue: pop-time lineage classification,
                      ancestors-first / direct-first / bfs strategies
  site.py            search-form discovery, search execution, document fetching
  tui.py             live status display for a running crawl (--tui)
  war_death.py       war-death remarks recognized and read as DeathContext facts
```

## Roadmap

Two goals. Both are measured by committed instruments, not impressions --
the numbers below are name-free and the tools behind them are tracked.

### Goal 1: 100% verified facts on the author's own family search

"Verified" means **judged, not believed**: every reviewable fact, marriage,
relationship edge, warning and recall report in the author's own reviewed
corpus is labelled `correct` or `incorrect` in the review explorer, and the
engine's current output agrees with every `correct` label. The finish line
is the explorer's own: **`open + unsure = 0`** in the operator's chosen
scope, with the review harness confirming no approved judgment has
regressed.

The measuring instruments (all offline, all committed):

- the review explorer's Verdict summary tab and its per-scope finish line
  (see [Review progress](#review-progress-the-states-the-scope-and-the-finish-line));
- `odessa-tool review-harness` — `still-wrong = 0`, no regressions, and
  every recall report answered with evidence (see [The review
  harness](#the-review-harness));
- the standing corpus gate,
  `tests/test_verdict_ground_truth_gate_real.py`, pinning the recorded
  floor with `correct-lost = 0` on every run.

Standing floor on the reviewed corpus (as of 2026-11-30, `docs/open_tasks.md`
section 89.3): **correct-found 2,515 / correct-lost 0 / incorrect-reported 5 /
recalls-found 15**. The remaining review work is the operator's explorer
session in the gitignored export directory and never a tracked figure.

### Goal 2: use all 16 collections and parse their information

All 16 of the site's data collections are **searched** on every default run
already — two exact name orders plus a proximity query, every category, per person. The goal is that
every one of them is also **parsed**: every document a run pays a
rate-limited request for either yields its person facts and relationship
candidates with row-level provenance, or carries a surveyed, named refusal
class — nothing is fetched and discarded.

The measuring instrument is `scripts/non_bessarabian_coverage.py`
(`--statement-mode` for parser reach instead of the derived winner, `--json
--compare` against a dated baseline): **zero uncovered records**, every
counted record either parsed or explicitly refused, across all 16
categories.

Current state:

- the format registry handles the formats with a known grammar — the EWZ
  resettlement index, GEDLIST and CEM listings emit subject-relative person
  facts; the SPOUSE household index, the RENZ village family list, the
  M071 PROSE/LAND/WAR layouts and the OTHERH one-offs emit review
  candidates; Koblenz family-group sheets and the columnar vital registers
  are the two big Bessarabian shapes, parsed by `extraction.py` and
  `registers.py` (M010);
- prose documents and layouts without a grammar land in the surveyed
  `PROSE` / `OTHERH` buckets of `docs/vital_record_formats.md` — the gap to
  close, shape by shape;
- the per-format precision gate (a format may auto-enable only at ≥ 30
  decided candidates and ≥ 98 % precision) is the bar each parsed format
  must clear; no format auto-enables today.
  The owed measurements ride `docs/open_tasks.md` sections 50, 51, 52,
  55 and 65-67.

The goals compound: goal 2 widens goal 1's corpus — every newly parsed fact
joins the same export, review loop and harness measurement, so "100%
verified" is read against whatever the full-coverage engine produces.

## License

GPL-3.0-or-later — the full text is in [`LICENSE`](LICENSE), and the
package metadata carries it as the license. You may use, study, change and
share this tool's code under the GNU General Public License; any fork or
derivative stays under the same terms.

The license governs the **code**. What it cannot govern is how the tool is
pointed: odessa3.org's `robots.txt` disallows `/collections/`, and this
project is built for low-volume, manually directed personal research — the
[disclosure](#important-read-this-before-running-it-against-the-live-site)
above states the intent, and running it as a bulk crawler violates it
whether or not the code's license would permit the act.
