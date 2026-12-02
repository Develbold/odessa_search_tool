# Changelog

Notable user-facing changes, newest first. The v0.2.0 and v0.3.0 release
records are in `docs/open_tasks.md` §90–§91; §92–§93 hold the M077 and
proximity-search detail.

## 0.4.0 — 2026-12-02

### Added

- **Proximity search.** Every searched category also issues ODESSA's
  proximity query (`<given> w/175 <surname>`), reaching a child named only
  by a given name on a family-group sheet when neither exact phrase
  `"<given> <surname>"` / `"<surname> <given>"` occurs. The query reaches a
  child row whose family surname sits up to 175 terms away.
  `--no-proximity-search` restores the two-query search exactly.
- **Dated emigration remarks.** A children-row remark such as
  "m. <spouse>, 1910 to <destination>" is recorded as an emigration
  destination instead of being dropped; the birth data stated alongside it
  is kept.

### Fixed

- **Duplicate identities.** Same-content duplicate people collapse;
  dropped parent edges are re-derived and shifted parent cells are
  re-attributed after the crawl.
- **Register parent pairs.** A register row's other parent edge is completed
  after the crawl, so a family is no longer exported as a childless couple
  beside a single-parent family.
- **Same-sex parent pairs.** A second same-sex parent edge is withheld
  instead of rendering a same-sex HUSB/WIFE pair.
- **GEDCOM SEX provenance.** Sex provenance is written as a `NOTE` rather
  than an invalid `2 SOUR` under `SEX`, removing the Gramps "tag not
  supported" import warning.
- **Place-as-person.** A fixed-width `children:` row's remark is no longer
  comma-split into a name, so a place fragment is not minted as a person.

### Changed

- **INV-05 gate.** The pre-commit gate also blocks exact given+family
  names; the operator watchlist now lives at the repository root and stays
  untracked. A fresh clone skips both checks loudly.

### Verification

- Full offline suite from the release commit: 5031 passed, 2 skipped,
  2 xfailed.
