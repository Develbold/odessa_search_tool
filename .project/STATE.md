---
pipeline: gsd-path/v2
project: odessa-search-tool
milestone: null     # set by define; names the archive directory at ship
phase: inspect       # v2 tokens: inspect | define | research | decide | roadmap | plan | build | ship | shipped
                    # inspect only for brownfield; greenfield starts at define
                    # roadmap only in program flow (CHARTER.md exists)
status: blocked
branch: gsd-path/M001
                    # the router rebinds before any next-milestone file change
                    # the bound branch is never main; ship integrates it there
archive: null       # persisted archive transaction path; never recomputed
integration_default: direct # direct | pull-request | external-landing; project setting
integration: direct # current milestone; may override the default before build
integration_source: default # default | milestone; preserves override provenance
default_branch: main # origin default branch; initialization records it once, nothing changes it
---

# Project State

One file, always current. The router reads this first; every phase updates
it on completion. If this file and the artifacts disagree, the artifacts win
— fix this file.

## Log

<!-- append one line per transition: date, phase, event -->
- 2026-11-25 — inspect — project initialized
- 2026-11-25 — inspect — router bound initial milestone
- 2026-11-25 — inspect — docs audit gate rejected corrected DOCS-AUDIT.md: invalid verdict descriptive (dependency) in .claude/CLAUDE.md section
- 2026-11-25 — inspect — docs audit gate resolved by owner ruling on row 93; inspect resumed
- 2026-11-25 — inspect — inspection held by owner: milestone/M069 parked in the primary worktree; completion waits for the primary to return to gsd-path/M001
