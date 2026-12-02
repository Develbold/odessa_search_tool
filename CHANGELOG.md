# Changelog

Notable user-facing changes, newest first. Prior release notes live in
`docs/open_tasks.md` (§90–§93).

## 0.4.0 — 2026-12-02

### Added

- **Proximity search.** Each searched category now also issues ODESSA's
  proximity query (`<given> w/175 <surname>`), so a person named only by a
  given name on a family-group sheet (a bare child row) is reached even when
  neither exact phrase `"<given> <surname>"` / `"<surname> <given>"` occurs in
  the source. `--no-proximity-search` restores the two-query search exactly.

### Fixed

- **Duplicate identities.** Same-content duplicate people (one person split
  into multiple nodes) now collapse; dropped parent edges are re-derived and
  shifted parent cells are re-attributed after the crawl.
- **Register parent pairs.** A register row's other parent edge is completed
  after the crawl, so a family no longer exports as a childless couple beside
  a single-parent family.
- **Same-sex parent pairs.** A second same-sex parent edge is withheld (after
  the cell-shift repair) instead of rendering a same-sex HUSB/WIFE pair.
- **GEDCOM SEX provenance.** Sex is emitted as a `NOTE` rather than an
  invalid citation, fixing the Gramps "tag not supported" import warning.

### Changed

- **INV-05 hardening.** The pre-commit gate now also blocks exact given+family
  names, and the operator watchlist moved to the repository root.
