# M059 purge scope: the explicit removal set for the INV-05 history rewrite

This is the contract for the M059 INV-05 history rewrite. S01 builds the backup
map from it, S02 executes it, and every post-rewrite check measures against it.
It fixes **what** the rewrite may remove, **what it must leave alone**, and
**which surfaces must be clean** before the rewrite can be called done.

Baseline: `docs/m059-purge-inventory.md`, measured 2026-11-27 on `main` at
`69257c5` with the 11 `uni:` + 8 `bi:` operator watchlist. Counts here are the
measured values, not the slice plan's earlier chat figures (the plan's
67/24/101/34/41 numbers predate this HEAD; the inventory's section 6 reconciles
them). Family identities resolve only through the uncommitted operator
watchlist and the uncommitted operator review export; this document never
expands either, so it carries counts, ids, paths and categories only.

**This document changes no Git history.** It is a set definition, not an
operation. The scanner, not prose, is the measurement procedure.

## 1. In scope

The purge set is **every watchlist-confirmed hit plus the one confirmed
full-name blob**. Nothing else. Concretely:

1. **Every watchlist hit in tracked files.** `--tree` reports **0** at this
   baseline, so there is no working-tree purge target today. This surface is
   in scope as a *post-rewrite invariant*: it must stay 0, because a rewrite
   that reintroduces a hit into the tree has failed regardless of history.
2. **Every watchlist hit in reachable blobs.** **125** hits across **40**
   reachable blob objects (three directives: two distinctive surnames and one
   bigram). All 40 object ids are listed in the inventory, section 1. At this
   baseline every one of the 40 is reachable **only** from
   `refs/heads/milestone/M074`; `main`'s blob surface is 0.
3. **Every watchlist hit in reachable commit messages.** **123** hits across
   **48** commits and nine directives. This is a first-class purge surface,
   not a footnote: a rewrite that scrubs blobs and leaves message bodies
   behind still fails `--messages`, and 23 of the 48 commits sit in the shared
   base of every ref, so the message surface is repository-wide rather than
   M074-only. All 48 commit ids are listed in the inventory, section 1.
4. **The confirmed full-name blob `32145bd3cedd`.** Path
   `tests/test_fused_spouse_split.py`, 9,388 bytes: 13 watchlist hits on 13
   lines plus **1** exact-name line, added by
   `c1684aa80724916d99fc4b9e5f215a1781612194`, replaced by
   `2fb2eda6582e0878f46a3e019bf85107dfdf06f9`. It is the anchor the rewrite
   verifies the exact-name surface against, so it is named in the scope even
   though it is already a member of the 40 watchlist-hit blobs.
5. **Every ref that contains an in-scope object.** For the confirmed blob that
   is `refs/heads/milestone/M074` **only** at this baseline. A rewrite that
   rewrites `main` alone touches none of the 40 blob hits, so the M074 ref is
   explicitly part of the rewrite target rather than a bystander.
6. **`refs/heads/pre-history-rewrite-backup`** (`ba45dfea7641`, 14 commits,
   tip dated 2026-09-09): **0** blob hits and **2** message-hit commits. It
   does not contain `32145bd3cedd` (it predates the fused-spouse split), so it
   is in scope through the message surface only. It is also the operator's
   named backup ref, which is why the gates in section 4 treat it as an
   artifact to preserve and re-point, never as a disposable branch.
7. **Any unreachable object carrying a watchlist hit or the confirmed blob.**
   At this baseline the difference is empty: `--all-objects` reproduces the
   `--history` hit set exactly (125 hits / 40 blobs / **0** unreachable
   residue). The rewrite must preserve that equality rather than assume it.

The 15 blobs that carry both a watchlist hit and an export full name are in
scope through the watchlist hits every one of them already carries; they are
not a separate purge population.

## 2. Out of scope

- **The 16 unclassified exact-name collisions.** They are **report-only**:
  they are **not automatically purged**, and they become in-scope only if a
  human separately confirms one. Exact-string matching is not identity proof;
  removing these would destroy history for unrelated real people whose common
  names happen to collide with a row in the operator's export. (The slice plan
  said 20; the measured baseline is 16 -- same HEAD drift as the inventory.)
- **The 10 synthetic-pool exact-name strings.** They are committed fixture
  lexicon by construction; every one of them is *supposed* to appear in
  `tests/` and its fixtures. Report-only unless separately confirmed as a real
  row. (The plan said 13; measured 10.)
- **The remaining exact-name surface.** The broad audit sees 43 distinct
  export full names across reachable surface; 17 of them are watchlist-
  confirmed and enter the purge set **only** through the tokens they carry,
  not because they are names in the export. The other 26 stay report-only.
- **The current tree's 52 exact-name line matches in 24 files.** All of them
  are synthetic-pool or common-name collisions; 0 are watchlist-confirmed.
  They are not a purge target and the rewrite must not touch them.
- **Place tokens** (`place_groups` in `odessa_tool/data/name_variants.json`).
  Places are load-bearing parsing data, never watchlisted, never purged.
- **`.planning` absence** is a structural assertion on every commit tree, not
  a purge target: `history_assertions()` must keep reporting 0 failures.
- **The parked remediation in `docs/open_tasks.md` 84 / 84.2** (watchlist
  extension, the M074-line M060 pass, per-family re-derivation). This scope
  neither widens nor re-scopes it.

A rewrite that tries to purge the whole 43-name audit surface, or all 34 of
the plan's stale figure, is out of scope and must be rejected at the dry-run
gate: it would delete history for coincidental names.

## 3. Validation surfaces

All five surfaces below are run before and after the rewrite; the before
values are the inventory baseline, the after values are the acceptance
criteria. `scripts/scan_personal_data.py` is the only measurement procedure.

| # | surface | command | baseline | after the rewrite |
| --- | --- | --- | --- | --- |
| 1 | tracked files | `--tree` | 0 hits, 0 assertions | **0 hits**, 0 assertions |
| 2 | reachable blobs | `--history` | 125 hits / 40 blobs, 0 assertion failures | **0 hits**, 0 assertion failures |
| 3 | reachable commit messages | `--messages` | 123 hits / 48 commits, 0 assertion failures | **0 hits**, 0 assertion failures |
| 4 | every object, reachable or not | `--all-objects` | 125 hits / 40 blobs / 0 unreachable | **0 hits**, and equality with surface 2 (still 0 unreachable residue) |
| 5 | confirmed full-name probe | `git rev-list --all --objects` filtered for `32145bd3cedd`, plus `--full-names --names-file <operator names> --scope all` | confirmed blob present, 1 exact-name line in it | **blob id absent from every reachable object listing**; the confirmed name no longer matches in any blob, message or tracked file |

Notes that keep the surfaces honest:

- `--all-objects` is report-only and always exits 0; acceptance reads its
  printed counts, not its exit code. The other four exit 1 on a hit or a
  failed assertion.
- The confirmed full-name probe is a **probe**, not the broad audit: it asks
  whether the one identity-confirmed blob is gone. The `--full-names` audit is
  the wider operator measurement and stays report-only (its `--strict` switch
  is for operator use, never for the always-on gate).
- `--history` stays blobs-only and `--messages` stays messages-only; T01 pins
  that additivity, so the two surfaces cannot silently cover for each other.
- Every surface is name-free: counts, blob ids, commit ids and paths only. The
  operator sees matched tokens on stdout; the committed documents never do.

## 4. Operator gates

The rewrite is parked behind four gates, in order. No gate may be skipped and
no gate may be reordered.

1. **Fresh bundle and park (the backup gate).** Produce a fresh
   `git bundle --all` of the current checkout, verify it with
   `git bundle verify`, and keep the existing `pre-history-rewrite-backup` ref
   plus the parked M074 line and the uncommitted operator state (watchlist,
   planning archive, review export) intact. A rewrite without a verified fresh
   bundle does not start. The bundle and the backup ref are the recovery path;
   they are not purge targets.
2. **Dry-run map.** Run the rewrite tool in its analysis/dry-run mode and
   print the planned before/after mapping: the 40 blob ids, the 48 commit ids,
   every ref that moves, and the confirmed blob's two commits. The map is
   compared against `docs/m059-purge-inventory.md` before anything mutates.
   Any ref in section 1 that the map does not move is a stop condition.
3. **Explicit go-ahead.** The operator reviews the bundle and the dry-run map
   and gives an explicit go-ahead. Absent that sentence, the rewrite stays
   parked; no agent proceeds on inference.
4. **No push, ever.** The checkout has zero configured remotes and
   `history_assertions()` enforces that (the R002 no-push guard). The rewrite
   is local-only; a remote added mid-run is a stop condition, and the
   post-rewrite gate fails on it.

After execution: re-run all five surfaces in section 3 against the rewritten
checkout, compare them to the baseline, and only then unpark. The decision
that fixes this scope is recorded in the workflow (D226, superseding D176);
purge set = watchlist-confirmed hits plus the confirmed full-name blob, with
unclassified exact-name collisions report-only. It was agreed collaboratively
with the operator, not inferred from the code.

## 5. What this scope is not

This scope does not re-open the M059 execution, does not promise a date, and
does not describe how to rewrite. It does not extend the watchlist, does not
re-classify the 26 report-only export names, and does not touch the parked
remediation in `docs/open_tasks.md` 84 / 84.2. Its only claim is the boundary:
watchlist-confirmed hits and one confirmed full-name blob go; everything else
stays.
