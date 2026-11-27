# M059 purge inventory: the name-free pre-rewrite baseline (2026-11-27)

This is the committed, name-free inventory the M059 history rewrite compares
before and after. It records **counts, source ids, file paths and categories
only**; it contains no matched name. Family identities resolve through the
uncommitted operator watchlist `.gsd/personal_data_watchlist.txt`, using the
section-10 convention: `FAM-k` is the k-th `uni:` directive in file order
(11 distinctive surnames) and `BI-k` is the k-th `bi:` directive (8 two-token
identifiers). The watchlist and the operator review export are uncommitted
single-copy operator state; this document never expands either.

Measured 2026-11-27 on `main` at `69257c5`, from the operator checkout:

- watchlist: **11 `uni:` + 8 `bi:` directives** (19 total);
- repository surface: **611 reachable commits**, **20 refs**,
  **8,334 reachable blob objects / 269.2 MiB**, **8,373 blob objects** in the
  whole object database;
- `history_assertions()`: **0 failures** on every gate run below
  (`.planning` absent from every commit tree, **0 configured remotes**).

## 1. Watchlist gate surfaces (the always-on scan)

| surface | hits | distinct sources | matched directives | assertions |
| --- | --- | --- | --- | --- |
| `--tree` | 0 | 0 files | — | n/a |
| `--history` (reachable blobs) | 125 | 40 blobs | `FAM-1` 98, `FAM-5` 15, `BI-1` 12 | 0 failed |
| `--messages` (reachable commit messages) | 123 | 48 commits | `FAM-1` 51, `FAM-5` 48, `FAM-11` 4, `FAM-8` 2, `BI-1` 2, `BI-3` 6, `BI-4` 2, `BI-6` 2, `BI-8` 6 | 0 failed |
| `--all-objects` (every object, report-only) | 125 | 40 blobs | same as `--history` | n/a |
| `--audit` (fixture shape) | 0 findings | 0 files | — | n/a |

Two watchlisted **surnames** (`FAM-1`, `FAM-5`) plus one bigram (`BI-1`) account
for the entire blob surface. The message surface is wider: nine directives
across 48 commits, so a blob-only rewrite would leave 123 message hits behind.

**Reachability split.**

- All **40** blob-hit objects are reachable only from
  `refs/heads/milestone/M074`; `main`'s blob surface is **0 hits**. This is the
  M074 line's inherited pre-removal history re-imported with its restoration
  (open_tasks 84.1 / 84.2), not a working-tree re-entry.
- **23** of the 48 message-hit commits are in **every** ref (they are shared
  base commits), so the commit-message gate is repository-wide, not
  M074-only. `pre-history-rewrite-backup` carries 2 message-hit commits.
- **Unreachable residue: 0.** The `--all-objects` hit set equals the
  `--history` hit set exactly (125 hits / 40 blobs), so no unreachable object
  carries a watchlisted token at this baseline.

The 40 in-scope blob ids:

```
21273eb5ef3d 28174b04f26d 28d8616f00f8 2c772b8f0c20 2f50c94c92f6
32145bd3cedd 424b4be6ee3a 4a3f2ce1dfa9 4dac0ea6296c 53acfc6621be
58b8cf43c2ea 639ccc8c3ead 69b73fa1ba04 6c8205da9425 6e8ae5ae43f6
6f8f539728b0 75d27c032558 7766569363ac 7a681f4519ee 7b6e935edf3d
7dea14e6df11 7e5f9439f1f1 7f8a6a06dea8 825571ca1dd6 8b86be54ebd9
97d22b08a82b 9a4c9505b831 ac380186b79c ac4717a5e14f b4620d8e50f7
b80bfb05c89f bcdda0d2f6db cfcda5185e6e d1f274912cf2 d2ad87d8dd9c
d708e2b647e1 dacb65030b1b e46ffd314ae3 f9c855573711 fff7ac4aaf0c
```

The 48 in-scope commit ids:

```
04eff7c664b1 177753083251 1bcccbe5d99f 1bea343a9d11 1ecf893657f6
263cb0d4934c 3087c2bf6d93 3394ced90dc2 34bdcf0fcb20 3a9286eafee4
4359583eda2f 55c386b7da18 5c952340d634 5d4dd7dc5b68 63738fe9a778
63b7ff1e6a15 6899b225d003 6b0bf1a497ef 6cfbf61a550c 71e3012eaa32
787c1a6844bd 7d770963989c 806c5b04df46 8d1cede70afb 9733ebb25fc3
9d0b1253b675 a0606892805c a0d1ccd20b78 a24f0d8e3ebd a30f9033cc99
a6147f85c408 a71171b55b8b a8b5e082e47d abe496b1a57f ba45dfea7641
c103c82a1aa4 c1684aa80724 c1f2a6de2b3a c2a3791a9218 ca5f78ad8937
d0871cd2add3 d7333e1e86b2 d83d783f5b55 dff10124a336 e40f343264b5
e5e75281caac f09532222f44 f9a703bf384b
```

## 2. Exact-full-name audit surfaces (operator audit, not the gate)

The names file is generated at runtime from the operator review export
(`odessa_results/<subject>_review.json`, gitignored; the filename is itself a
real identifier). The export holds **5,240 people**; folding
`primary_given primary_surname` yields **3,452 distinct full names**. The file
is written to a temp path outside the repository and never committed. Matching
is whole-name-phrase after `fold`, so a name never matches inside a longer or
hyphenated name.

| surface | line hits | distinct sources | distinct names | watchlist-confirmed | synthetic-pool | unclassified |
| --- | --- | --- | --- | --- | --- | --- |
| `--full-names --scope tree` | 52 | 24 files | 12 | 0 | 10 | 2 |
| `--full-names --scope history` | 762 | 326 blobs | 26 | 5 | 10 | 11 |
| `--full-names --scope messages` | 106 | 42 commits | 23 | 15 | 8 | 0 |
| union (distinct names) | — | — | **43** | 17 | 10 | 16 |

**The commit-message surface carries full names.** The earlier chat-only note
"no full names in messages" is false at this HEAD: 23 distinct export full
names (15 of them watchlist-confirmed) occur across 42 reachable commit
messages; **40 of those 42 commits are also among the 48 watchlist-hit
commits**, so the two message checks overlap in the same commit bodies rather
than describing two separate populations. A rewrite that scrubs blobs and
surnames but leaves message bodies intact still fails the exact-name audit.

Blobs carrying at least one name of each category: **5** watchlist-confirmed,
**164** synthetic-pool, **175** unclassified (a single blob can carry more
than one category, so these sum past 326).

**The current tree carries only collisions.** All 52 tree matches are
exact-string collisions with synthetic-pool names or common-name combinations;
**0** are watchlist-confirmed. That is what "0 watchlist hits, 52 exact-string
matches" means: the audit is deliberately broader than identity, and the
committed tree is clean under the gate.

Tree files with exact-name matches (path: count of matching lines):

```
tests/test_record_context_identity.py: 8
tests/test_review_recall_death_data.py: 6
tests/test_extraction.py: 6
tests/test_register_sibling_birth_data.py: 4
tests/test_non_bessarabian_renz.py: 3
tests/test_graph.py: 3
tests/test_extraction_family_sheet_emission.py: 3
tests/test_relationship_endpoint_identity.py: 2
tests/test_crawl_family_attribution.py: 2
tests/test_warning_provenance.py: 1
tests/test_registers_gedlist_ship.py: 1
tests/test_register_parent_disambiguation.py: 1
tests/test_non_bessarabian_format_registry.py: 1
tests/test_memoization.py: 1
tests/test_export_base_name.py: 1
tests/test_crawl_parent_statement_guard.py: 1
tests/fixtures/search_results_h3_pre.html: 1
tests/fixtures/search_results_dt.html: 1
tests/fixtures/extraction_golden.json: 1
tests/fixtures/document_family_group_sheet.txt: 1
README.md: 1
docs/vital_record_formats.md: 1
docs/test_subjects.md: 1
docs/milestone-draft-register-relative-birth-data.md: 1
```

Measurement equivalence: the audit's committed matcher compiles one regex
alternation over all 3,452 names, so its per-line cost grows with the names
file. The counts above were cross-checked against that committed matcher on the
whole tree, the whole message surface, and 267,779 sampled history lines across
200 sampled blobs: **0 verdict mismatches**. The committed CLI then reproduced
the same per-surface counts end-to-end -- tree 52, history 762, messages 106
(920 total) -- in **636.85 s** wall time on this 269 MiB blob surface. That
throughput is a property of the operator audit, not a correctness gap.

## 3. The confirmed full-name blob

**15** blobs in reachable history carry both a watchlist hit and an export
full name (the intersection of the 40 in-scope blobs and the 326 exact-name
blobs). Of those, `32145bd3cedd` (9,388 bytes, path
`tests/test_fused_spouse_split.py`) is the anchor the prior name census
confirmed as a real family row:

- **13** watchlist hits on 13 lines (`uni` only), **1** exact-name line;
- added by `c1684aa80724916d99fc4b9e5f215a1781612194` (2026-11-08,
  "Fused-Spouse Identity Split"), replaced by
  `2fb2eda6582e0878f46a3e019bf85107dfdf06f9` (2026-11-16, "INV-05
  Working-Tree Remediation and Re-entry Guard");
- reachable only from `refs/heads/milestone/M074` at this baseline.

The other 14 dual-hit blobs are not separately identity-confirmed by this
inventory; they are in scope through the watchlist hits every one of them
carries (they are members of the 40), and the confirmed blob is called out
separately because its exact-name hit is the anchor the rewrite verifies
against, not merely a surname count.

## 4. Backups, refs and the parked surface

- `refs/heads/pre-history-rewrite-backup` = `ba45dfea7641` (14 commits,
  tip dated 2026-09-09): **0** blob hits, **2** message-hit commits. It
  predates the fused-spouse split, so it does **not** contain
  `32145bd3cedd`; the only ref that does is `milestone/M074`.
- No remote is configured; no push is possible from this checkout.
- The 20 refs include checkpoints, tags and quick branches; the 40 blob hits
  are confined to `milestone/M074`, while the 48 message-hit commits are
  spread across the shared base of every ref (23 of them per ref).
- The broader parked remediation (watchlist extension, M074-line M060 pass,
  per-family re-derivation) stays documented in open_tasks 84 and 84.2. This
  inventory does not re-scope it.

## 5. Broad-scan caveat

Exact-string matches are **not** identity proof. Of the 43 distinct export
full names that match somewhere in reachable surface:

- **17 are watchlist-confirmed** — they contain a `uni:` surname or a `bi:`
  pair, so they join the automatic purge set through the gate tokens they
  carry;
- **10 are synthetic-pool** — committed fixture lexicon by construction;
- **16 are unclassified collisions** — common-name or other-corpus exact
  strings. They are **report-only**: they are not automatically purged, and a
  rewrite that removes them would destroy history for unrelated real people.
  They become in-scope only if a human separately confirms them.

## 6. Reconciliation with the slice-plan figures

The slice plan quotes chat-only counts measured against an earlier repository
state. They are superseded by the measured baseline above; T01 already
recorded the same drift for the message surface.

| item | slice-plan figure | measured 2026-11-27 | why |
| --- | --- | --- | --- |
| watchlist blob hits / blobs | 67 / 18 | **125 / 40** | HEAD drift; all 40 are the M074 line's restored history (open_tasks 84.1/84.2) |
| watchlist message commits / token matches | 24 / 4, "no full names" | **48 / 123 hits over 9 tokens**; full names present (23 distinct, 15 confirmed) | HEAD drift; T01's real-checkout run already reported 123 hits |
| all-objects hits / blobs / unreachable | 101 / 28 / 10 | **125 / 40 / 0** | the object database was pruned after the plan text was written |
| exact-name strings / historical blobs | 34 / 190 (1 / 13 / 20) | **26 / 326 (5 / 10 / 11)** | same HEAD drift; the audit now sees the restored M074 payload |
| current-tree exact-name matches | 41 | **52 lines / 24 files / 12 names** | tracked files changed between the plan and this HEAD |

No scanner behavior changed between those measurements: `--history` stays
blobs-only (T01's additivity pin) and the same watchlist produced 123 message
hits in T01's own run on this HEAD.

## 7. Reproduce (no name is ever written into the repo)

```bash
# 1. Generate the folded names file from the operator review export at runtime.
python3 - <<'PY'
import json, sys
from pathlib import Path
sys.path.insert(0, "scripts")
import scan_personal_data as s
export = Path("odessa_results") / "<subject>_review.json"   # operator state
people = json.loads(export.read_text(encoding="utf-8"))["people"]
names = {
    " ".join(s.fold(f"{p['primary_given']} {p['primary_surname']}").split())
    for p in people
    if p.get("primary_given") and p.get("primary_surname")
}
Path("/tmp/m059_names.txt").write_text("\n".join(sorted(names)) + "\n", encoding="utf-8")
print(len(names), "folded full names written to /tmp (never the repo)")
PY

# 2. The watchlist gate surfaces (each exits 1 on a hit or failed assertion).
python3 scripts/scan_personal_data.py --tree
python3 scripts/scan_personal_data.py --history
python3 scripts/scan_personal_data.py --messages
python3 scripts/scan_personal_data.py --all-objects   # report-only, exits 0

# 3. The exact-name audit (report-only; --strict to exit 1 on any hit).
python3 scripts/scan_personal_data.py --full-names \
  --names-file /tmp/m059_names.txt --scope all
```

The purge set derived from this inventory is recorded in
`docs/m059-purge-scope.md`.
