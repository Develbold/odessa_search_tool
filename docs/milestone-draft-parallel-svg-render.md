# Milestone Draft — Parallelize Review-Graph SVG Rendering

> **Status:** SUPERSEDED (2026-11-09) — do not implement. The chosen design
> is on-demand rendering in the review explorer: the CLI no longer pre-renders
> a graph store, and a sheet is rendered (and cached in memory) only when a
> person page is opened. This draft is kept as the measured-cost record for
> the retired export-time pass.

> **Status:** DRAFT (to be formalized via `gsd_plan_milestone`).
> **ID:** to be assigned by `gsd_milestone_generate_id`.
> **Author:** profiling of the review export (`export_review`).

## Title

Parallelize Review-Graph SVG Rendering

## Problem (measured, not assumed)

Profiling `export_review` (cProfile) shows the review export's cost is almost
entirely the **graphs step** — the per-person matplotlib SVG render — at
~94 ms/person:

- Graphs step (per-person SVG render): **~68 s** for 720 people (~99.5% of the total).
- Index build (`_ImmediateFamilyIndex.build`): 0.5 ms.
- `immediate_family` + `_family_content_hash`: 0.04 ms/person.
- Index + documents store: 0.14–0.42 s even with 74 MB of documents.

The real corpus (`MusterWoltdamm_Lydia_review.json`) is **821 people / 2360
relationships / 815 SVGs**, and is 2.4× denser than the synthetic profile, so
the graphs step lands in the ~5-minute range observed.

The hotspot inside matplotlib is edge-arrow bezier clipping
(`split_path_inout`, `find_bezier_t_intersecting_with_closedpath`,
`split_bezier_intersecting_with_closedpath`) plus edge-label `Text`/bbox
artists — roughly 30 s + 20 s of the 68 s.

## Vision

Parallelize the per-person SVG render loop in `review_export.export_review`
across worker processes. Each person's immediate-family render is fully
independent, and the machine has 16 cores. The renderer is already
byte-deterministic (no date/uuid salt; pinned in `test_person_graph_render.py`
and `test_review_export.py::test_export_is_byte_deterministic`), so a parallel
render must produce byte-identical SVGs and a byte-identical content-hash
sidecar to today's serial render. A cold export should drop from ~5 min to
~30–60 s on the real corpus.

## Success criteria

- The per-person SVG render loop runs across a process pool.
- Parallel output is **byte-identical** to the serial output for the same
  graph (SVGs, index, documents, content-hash sidecar all byte-equal).
- The content-hash render skip (M011) is preserved: an unchanged warm
  re-export still renders zero SVGs and reports `graphs_unchanged == present`.
- A cold export of the 720-person synthetic graph completes in well under
  the serial ~68 s (target ≥4× speedup on the 16-core machine).
- No regression in `test_review_export.py`, `test_person_graph_render.py`,
  `test_measure_review_graphs_cost.py`, or `test_review_explorer*.py`.

## Slices

### S01 — Parallelize the per-person render loop

**Risk:** medium · **Depends:** []

- In `review_export.export_review`, split the graphs step into (a) a parent
  pass that builds `_ImmediateFamilyIndex`, computes each person's
  `immediate_family` + `_family_content_hash`, and decides render-vs-skip;
  and (b) a worker pass that calls `_render_person_svg_from_flat` for the
  people needing a render.
- Use `concurrent.futures.ProcessPoolExecutor` with a `spawn`/`forkserver`
  start method (matplotlib + fork is not safe). Pass each `(flat, person_id,
  svg_path)` to a module-level worker (picklable: the `flat` `nx.MultiDiGraph`
  node/edge attrs are str/int/float/bool primitives).
- The parent collects each render's `ok` result and performs the person-entry
  updates, the present/absent/rendered/unchanged counts, and the
  content-hash sidecar write — keeping the sidecar write deterministic.
- Guard against zero renders (fall back to the serial path when there is
  nothing to render or when the pool is unavailable).

**After this:** a cold export renders the SVGs in parallel and produces
byte-identical output to the serial render.

### S02 — Regression test: byte-identity vs serial + speedup check

**Risk:** low · **Depends:** [S01]

- Add `tests/test_review_export_parallel.py`: build a synthetic family graph
  (reusing the `measure_review_graphs_cost.py` `_build_family_graph` shape),
  export once with the serial path and once with the parallel path into
  separate temp dirs, and assert every SVG, the index, the documents, and the
  content-hash sidecar are byte-identical.
- Assert the parallel path's summary counts (present/absent/rendered/
  unchanged) match the serial path's exactly.
- A warm re-export (same store, unchanged graph) still renders zero SVGs
  (`graphs_rendered == 0`, `graphs_unchanged == present`).

**After this:** the parallel path is pinned byte-identical to the serial path
and the warm re-export skip still holds.

## Out of scope / follow-ups

- **Reducing the per-render matplotlib cost** (edge-arrow bezier clipping,
  edge-label bbox text) — a separate optimization, not needed for the
  parallel win but worth its own follow-up.
- **A `--no-review-graphs` opt-out** — revisiting the measure script's
  documented no-toggle decision is a separate product call, not part of this
  milestone.
