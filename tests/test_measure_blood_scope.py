"""Unit tests for the blood-scope sizing measurement's pure logic.

The measurement itself reads the fullmap operator artifacts and the warm
on-disk cache (gitignored local state), so its helpers are unit-tested here
against synthetic fixtures: the scope derivation from a synthetic
kinship/relationships corpus, the in-scope name-form matcher, the miss
classifier, the searched-set log parser, the cache attribution scan, and the
section-E/F coverage/completeness reports. ``main`` is exercised end-to-end
over the same synthetic fixtures; the operator-only run is guarded by a loud
skip, never a silent pass. All inputs are synthetic (INV-05).
"""

from __future__ import annotations

import csv
import gzip
import json
from pathlib import Path

import pytest

from scripts.measure_blood_scope import (
    COMPLETENESS_STATUS_VOCABULARY,
    COVERAGE_COVERED,
    COVERAGE_PARTIAL,
    COVERAGE_UNCOVERED,
    STATUS_PARENT_PAIR_CITED,
    STATUS_SEARCHED_EXHAUSTIVELY,
    STATUS_STILL_AMBIGUOUS,
    CacheReport,
    KinshipData,
    ancestor_completeness,
    ancestor_coverage,
    ancestor_ids,
    classify_misses,
    collect_relationship_facts,
    load_kinship,
    load_parent_child_rows,
    load_split_flags,
    main as run_measurement,
    match_scope,
    scan_cache,
    scope_name_pairs,
    searched_set_from_log,
)

_KINSHIP_COLUMNS = (
    "id,display_name,given_name,surname,degree,removal,kinship_type,"
    "affinal,in_origin_component,path_count\n"
)
_REL_COLUMNS = (
    "person_a_id,person_a_name,relation_type,person_b_id,person_b_name,"
    "confidence,pattern,document_url,evidence_snippet\n"
)
_REPO_ROOT = Path(__file__).resolve().parents[1]
_FULLMAP = _REPO_ROOT / "odessa_results" / "M092_rewarm_record" / "fullmap"
_CACHE = _REPO_ROOT / ".odessa_cache"

# The people-CSV note the indexed split path writes; the completeness report's
# only fallback-trigger signal in the export (odessa_tool/graph.py).
_SPLIT_NOTE = (
    "Identity kept distinct from another same-named person "
    "(disambiguated by birth/death data or register parent columns) "
    "-- verify this split is correct."
)


def _write_kinship(path: Path, extra_rows: tuple[str, ...] = ()) -> None:
    rows = [
        "P1,Adam Ahn,Adam,Ahn,0,0,self,false,true,1",
        "P2,Paula Ahn,Paula,Ahn,1,1,parent,false,true,1",
        "P3,Sara Ahn,Sara,Ahn,2,0,sibling,false,true,1",
        "P4,Ede Einheirat,Ede,Einheirat,0,0,affinal,true,true,1",
        "P5,Fritz Fremd,Fritz,Fremd,0,0,unrelated,false,true,1",
        "P6,Gustav Gering,Gustav,Gering,0,0,unrelated,false,true,1",
    ]
    rows.extend(extra_rows)
    path.write_text(_KINSHIP_COLUMNS + "\n".join(rows) + "\n", encoding="utf-8")


def _write_relationships(path: Path, extra_rows: tuple[str, ...] = ()) -> None:
    rows = [
        # Ede Einheirat's parents: Fritz Fremd is an in-law parent.
        "P5,Fritz Fremd,parent-child,P4,Ede Einheirat,0.85,test_edge,http://example.invalid/d1.txt,row",
        # The subject's parent edge -- its document cites the ancestor.
        "P2,Paula Ahn,parent-child,P1,Adam Ahn,0.85,test_edge,http://example.invalid/ahn1.txt,row",
        # An out-of-scope marriage edge.
        "P6,Gustav Gering,spouse,P5,Fritz Fremd,0.85,test_edge,http://example.invalid/d2.txt,row",
    ]
    rows.extend(extra_rows)
    path.write_text(_REL_COLUMNS + "\n".join(rows) + "\n", encoding="utf-8")


def _write_people(path: Path, rows: list[list[str]]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "given_name", "surname", "notes"])
        writer.writerows(rows)


def _write_misses(path: Path) -> None:
    lines = [
        json.dumps({"method": "POST", "url": "http://example.invalid/s",
                    "data": {"CATEGORY": "Bessarabia", "sstring": "Adam Ahn"}}),
        json.dumps({"method": "POST", "url": "http://example.invalid/s",
                    "data": {"CATEGORY": "Bessarabia", "sstring": "Ahn Adam"}}),
        json.dumps({"method": "POST", "url": "http://example.invalid/s",
                    "data": {"CATEGORY": "Census", "sstring": "Adam w/7 Ahn"}}),
        json.dumps({"method": "POST", "url": "http://example.invalid/s",
                    "data": {"CATEGORY": "Bessarabia", "sstring": "Gustav Gering"}}),
        json.dumps({"method": "GET", "url": "http://example.invalid/d9.txt",
                    "data": None, "params": None}),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_log(path: Path) -> None:
    lines = [
        "10:00:00  INFO      [depth 0] Searching for Adam Ahn (tier: self)",
        "10:00:01  DEBUG     Fetching http://example.invalid/d9.txt under robots.txt-disallowed path (test).",
        "10:00:02  INFO      [depth 1] Searching for Paula Ahn (tier: ancestor)",
        "10:00:03  INFO      [depth 1] Searching for Gustav Gering (tier: collateral)",
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_cache_entry(cache_dir: Path, name: str, key: str, text: str) -> None:
    entry = {
        "url": "http://example.invalid/s",
        "status_code": 200,
        "headers": {"Content-Type": "text/html"},
        "request": {"at": "2026-12-14T00:00:00Z", "method": "POST",
                    "url": "http://example.invalid/s", "params": None,
                    "data": {"CATEGORY": "Bessarabia", "sstring": name},
                    "search_name": name, "search_category": "Bessarabia"},
        "text": text,
    }
    with gzip.open(cache_dir / f"{key}.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(entry, fh)


def _scope(tmp_path: Path):
    kin_path = tmp_path / "kinship.csv"
    rel_path = tmp_path / "relationships.csv"
    _write_kinship(kin_path)
    _write_relationships(rel_path)
    kin = load_kinship(kin_path)
    anc = ancestor_ids(kin)
    inlaw, citing = collect_relationship_facts(rel_path, kin.blood_ids, kin.affinal_ids, anc)
    return kin, anc, inlaw, citing


def test_scope_derivation_classes(tmp_path):
    kin, anc, inlaw, citing = _scope(tmp_path)
    assert kin.blood_ids == {"P1", "P2", "P3"}
    assert kin.affinal_ids == {"P4"}
    assert anc == {"P2"}                      # the parent only
    assert inlaw == {"P5"}                    # Ede's parent, not blood/affinal
    assert citing == {"P2": {"http://example.invalid/ahn1.txt"}}
    pairs = scope_name_pairs(kin, inlaw)
    assert ("Adam", "Ahn") in pairs
    assert ("Fritz", "Fremd") in pairs
    assert ("Gustav", "Gering") not in pairs


def test_match_scope_covers_all_three_name_forms(tmp_path):
    kin, _, inlaw, _ = _scope(tmp_path)
    pairs = scope_name_pairs(kin, inlaw)
    assert match_scope("Adam Ahn", pairs)
    assert match_scope("Ahn Adam", pairs)
    assert match_scope("Adam w/7 Ahn", pairs)
    assert match_scope("Fritz Fremd", pairs)
    assert not match_scope("Gustav Gering", pairs)
    assert not match_scope("", pairs)
    assert not match_scope("Adam Ahn Extra", pairs)   # unparsed, never in scope


def test_classify_misses_counts_scope_forms_only(tmp_path):
    kin, _, inlaw, _ = _scope(tmp_path)
    pairs = scope_name_pairs(kin, inlaw)
    misses_path = tmp_path / "misses.jsonl"
    _write_misses(misses_path)
    report = classify_misses(misses_path, pairs)
    assert report.post_lines == 4
    assert report.get_lines == 1
    assert report.scope_lines == 3                       # Adam Ahn x2 + w/7 form
    assert len(report.scope_forms) == 3                 # all distinct
    assert report.scope_by_cat == {"Bessarabia": 2, "Census": 1}
    assert report.unparsed == 0


def test_searched_set_and_get_miss_attribution(tmp_path):
    log_path = tmp_path / "search_log.txt"
    _write_log(log_path)
    searched = searched_set_from_log(log_path)
    assert searched.tier_counts == {"self": 1, "ancestor": 1, "collateral": 1}
    assert searched.names == {"Adam Ahn", "Paula Ahn", "Gustav Gering"}
    # The GET-miss fetch happened while the self-tier subject was current.
    assert searched.get_miss_fetchers == {
        "http://example.invalid/d9.txt": "Adam Ahn"}


def test_scan_cache_attributes_docs_to_in_scope_searches(tmp_path):
    kin, _, inlaw, _ = _scope(tmp_path)
    pairs = scope_name_pairs(kin, inlaw)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_cache_entry(cache_dir, "Adam Ahn", "k1",
                       "...http://example.invalid/ahn1.txt...")
    _write_cache_entry(cache_dir, "Gustav Gering", "k2",
                       "...http://example.invalid/d2.txt...")
    target = {"http://example.invalid/ahn1.txt"}
    report = scan_cache(cache_dir, pairs, target)
    assert report.post_entries == 2
    assert report.name_eq_sstring == 2
    assert report.scope_by_sstring == 1
    assert report.scope_by_name == 1
    assert report.doc_inscope["http://example.invalid/ahn1.txt"] == {"Adam Ahn"}
    assert not report.doc_outscope["http://example.invalid/ahn1.txt"]


def test_completeness_vocabulary_matches_spec_section_7_3():
    assert COMPLETENESS_STATUS_VOCABULARY == {
        "parent-pair-cited",
        "searched-exhaustively",
        "still-ambiguous-after-fallback",
    }
    assert STATUS_PARENT_PAIR_CITED == "parent-pair-cited"
    assert STATUS_SEARCHED_EXHAUSTIVELY == "searched-exhaustively"
    assert STATUS_STILL_AMBIGUOUS == "still-ambiguous-after-fallback"
    # Drift fails here too: the committed SPEC must still name the same three
    # strings in its 7.3 Provenance section.
    spec = (_REPO_ROOT / "docs" / "blood_scope_design_contract"
            / "01-SPEC.md").read_text(encoding="utf-8")
    section = spec.split("### 7.3 Provenance", 1)[1].split(
        "## 8. Certificate", 1)[0]
    for status in COMPLETENESS_STATUS_VOCABULARY:
        assert f"`{status}`" in section, (
            f"SPEC 7.3 no longer names {status!r}")
    assert "one status per" in section


def test_ancestor_completeness_parent_pair_and_ambiguity():
    kin = KinshipData(
        ktype={"P2": "parent", "P9": "grandparent"},
        degree={"P2": 1, "P9": 2},
    )
    ancestors = {"P2", "P9"}
    citing = {
        "P2": {"http://example.invalid/c2.txt"},
        "P9": set(),
    }
    parent_child_rows = [
        # P2 has both parents cited, each carrying a document URL.
        {"person_a_id": "P7", "person_b_id": "P2",
         "relation_type": "parent-child",
         "document_url": "http://example.invalid/c2.txt"},
        {"person_a_id": "P8", "person_b_id": "P2",
         "relation_type": "parent-child",
         "document_url": "http://example.invalid/c2.txt"},
        # P9 has only one cited parent -- not a pair.
        {"person_a_id": "P7", "person_b_id": "P9",
         "relation_type": "parent-child",
         "document_url": "http://example.invalid/c9.txt"},
        # A row with no document URL cannot cite a parent pair.
        {"person_a_id": "P10", "person_b_id": "P2",
         "relation_type": "parent-child", "document_url": ""},
        # A non parent-child row is ignored.
        {"person_a_id": "P11", "person_b_id": "P2",
         "relation_type": "spouse",
         "document_url": "http://example.invalid/s.txt"},
    ]
    records = {
        r.person_id: r
        for r in ancestor_completeness(
            kin, ancestors, citing, parent_child_rows, {"P9"})
    }
    assert records["P2"].parent_pair_cited is True
    assert records["P2"].ambiguity == STATUS_SEARCHED_EXHAUSTIVELY
    assert records["P2"].status == STATUS_PARENT_PAIR_CITED
    assert records["P9"].parent_pair_cited is False
    assert records["P9"].ambiguity == STATUS_STILL_AMBIGUOUS
    assert records["P9"].status == STATUS_STILL_AMBIGUOUS
    assert records["P2"].citing_docs == 1


def test_load_parent_child_rows_filters_to_ancestor_children(tmp_path):
    rel_path = tmp_path / "relationships.csv"
    rows = [
        "P7,Parent One,parent-child,P2,Child One,0.85,test_edge,"
        "http://example.invalid/c2.txt,row",
        "P8,Parent Two,parent-child,P2,Child One,0.85,test_edge,"
        "http://example.invalid/c2.txt,row",
        # No document URL -- cannot cite.
        "P9,Parent Three,parent-child,P2,Child One,0.85,test_edge,,row",
        # Child is not an ancestor.
        "P7,Parent One,parent-child,P4,Child Two,0.85,test_edge,"
        "http://example.invalid/c4.txt,row",
        # Not a parent-child row.
        "P10,Spouse One,spouse,P2,Child One,0.85,test_edge,"
        "http://example.invalid/s.txt,row",
    ]
    rel_path.write_text(_REL_COLUMNS + "\n".join(rows) + "\n", encoding="utf-8")
    loaded = load_parent_child_rows(rel_path, {"P2"})
    assert [(r["person_a_id"], r["person_b_id"]) for r in loaded] == [
        ("P7", "P2"), ("P8", "P2")]


def test_load_split_flags_groups_exact_same_name_peers(tmp_path):
    people_path = tmp_path / "people.csv"
    marker = (
        "Identity kept distinct from another same-named person "
        "(disambiguated by birth/death data or register parent columns) "
        "-- verify this split is correct."
    )
    rows = [
        ["P1", "Ada", "Ahn", marker],
        ["P2", "Ada", "Ahn", ""],          # same name as the split identity
        ["P3", "Bob", "Bee", ""],
        ["P4", "Bob", "Bee", ""],          # unmarked, distinct group
        ["P5", "Ada", "Ahn", ""],
        ["P6", "", "", marker],             # non-matchable, never groups
        ["P7", "", "", ""],
    ]
    with open(people_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "given_name", "surname", "notes"])
        writer.writerows(rows)
    flags = load_split_flags(people_path)
    assert {"P1", "P2", "P5"} <= flags
    assert "P4" not in flags
    assert "P7" not in flags
    assert "P6" in flags                     # marked, but groups with nobody


def test_ancestor_coverage_statuses_and_at_risk_docs():
    kin = KinshipData(
        ktype={"P1": "parent", "P2": "grandparent",
               "P3": "great-grandparent", "P4": "parent"},
        degree={"P1": 1, "P2": 2, "P3": 3, "P4": 1},
    )
    ancestors = {"P1", "P2", "P3", "P4"}
    citing = {
        "P1": {"a", "b"},               # both covered
        "P2": {"c"},                    # none covered
        "P3": {"a", "d"},               # partial
        "P4": set(),                    # no citing document at all
    }
    cache = CacheReport(doc_inscope={
        "a": {"Ada Ahn"},
        "b": {"Ada Ahn"},
        "c": set(),
        "d": set(),
    })
    report = ancestor_coverage(kin, ancestors, citing, cache)
    statuses = {r.person_id: r.status for r in report.records}
    assert statuses == {
        "P1": COVERAGE_COVERED,
        "P2": COVERAGE_UNCOVERED,
        "P3": COVERAGE_PARTIAL,
        "P4": COVERAGE_UNCOVERED,
    }
    assert report.count(COVERAGE_COVERED) == 1
    assert report.count(COVERAGE_PARTIAL) == 1
    assert report.count(COVERAGE_UNCOVERED) == 2
    assert report.at_risk_docs == 2       # c and d


# ---------------------------------------------------------------------------
# Section F: per-ancestor completeness from the export's own fixtures
# ---------------------------------------------------------------------------

def _completeness_corpus(tmp_path: Path, extra_rows: tuple[str, ...]):
    """A synthetic export corpus with the parent line P2 and grandparent P9."""
    kinship_path = tmp_path / "kinship.csv"
    rel_path = tmp_path / "relationships.csv"
    _write_kinship(kinship_path, extra_rows=(
        "P9,Greta Ahn,Greta,Ahn,2,2,grandparent,false,true,1",
    ))
    _write_relationships(rel_path, extra_rows=extra_rows)
    kin = load_kinship(kinship_path)
    ancestors = ancestor_ids(kin)
    _, citing = collect_relationship_facts(
        rel_path, kin.blood_ids, kin.affinal_ids, ancestors)
    rows = load_parent_child_rows(rel_path, ancestors)
    return kin, ancestors, citing, rows


_BOTH_P2_PARENTS = (
    "P7,Grandpa Ahn,parent-child,P2,Paula Ahn,0.85,test_edge,"
    "http://example.invalid/g1.txt,row",
    "P8,Grandma Ahn,parent-child,P2,Paula Ahn,0.85,test_edge,"
    "http://example.invalid/g2.txt,row",
)
_ONE_P9_PARENT = (
    "P7,Grandpa Ahn,parent-child,P9,Greta Ahn,0.85,test_edge,"
    "http://example.invalid/g3.txt,row",
)


def test_ancestor_completeness_cites_parent_pair_from_relationships_csv(tmp_path):
    """Both of an ancestor's parents cited by documents -> parent-pair-cited."""
    kin, ancestors, citing, rows = _completeness_corpus(
        tmp_path, _BOTH_P2_PARENTS + _ONE_P9_PARENT)
    records = {
        r.person_id: r
        for r in ancestor_completeness(kin, ancestors, citing, rows, set())
    }
    assert records["P2"].parent_pair_cited is True
    assert records["P2"].ambiguity == STATUS_SEARCHED_EXHAUSTIVELY
    assert records["P2"].status == STATUS_PARENT_PAIR_CITED
    # P9 cites one parent only; with no fallback flag it is searched fully.
    assert records["P9"].parent_pair_cited is False
    assert records["P9"].ambiguity == STATUS_SEARCHED_EXHAUSTIVELY
    assert records["P9"].status == STATUS_SEARCHED_EXHAUSTIVELY


def test_ancestor_completeness_missing_parent_is_not_a_pair(tmp_path):
    """One cited parent is not a parent pair (the missing edge matters)."""
    kin, ancestors, citing, rows = _completeness_corpus(
        tmp_path, (_BOTH_P2_PARENTS[0],))
    records = {
        r.person_id: r
        for r in ancestor_completeness(kin, ancestors, citing, rows, set())
    }
    assert records["P2"].parent_pair_cited is False
    assert records["P2"].status == STATUS_SEARCHED_EXHAUSTIVELY


def test_ancestor_completeness_flag_comes_from_the_people_csv(tmp_path):
    """The exported split note flags the ancestor; the pair still wins status."""
    kin, ancestors, citing, rows = _completeness_corpus(
        tmp_path, _BOTH_P2_PARENTS)
    people_path = tmp_path / "people.csv"
    _write_people(people_path, [
        ["P2", "Paula", "Ahn", _SPLIT_NOTE],
        ["P7", "Grandpa", "Ahn", ""],
    ])
    flags = load_split_flags(people_path)
    assert "P2" in flags
    records = {
        r.person_id: r
        for r in ancestor_completeness(kin, ancestors, citing, rows, flags)
    }
    assert records["P2"].ambiguity == STATUS_STILL_AMBIGUOUS
    # One composite status per ancestor: a cited parent pair outranks ambiguity.
    assert records["P2"].status == STATUS_PARENT_PAIR_CITED


# ---------------------------------------------------------------------------
# Section E: ancestor coverage over a real synthetic cache scan
# ---------------------------------------------------------------------------

def test_ancestor_coverage_over_synthetic_cache(tmp_path):
    """covered/partial/uncovered and distinct at-risk docs via scan_cache."""
    kin = KinshipData(
        ktype={"P2": "parent", "P9": "grandparent", "P13": "parent"},
        degree={"P2": 1, "P9": 2, "P13": 1},
    )
    ancestors = {"P2", "P9", "P13"}
    citing = {
        "P2": {"http://example.invalid/a.txt"},
        "P9": {"http://example.invalid/a.txt", "http://example.invalid/miss.txt"},
        "P13": {"http://example.invalid/miss.txt"},
    }
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_cache_entry(cache_dir, "Adam Ahn", "k1",
                       "...http://example.invalid/a.txt...")
    # Same at-risk document from an out-of-scope search: cited by two
    # ancestors but counted once in the distinct at-risk total.
    _write_cache_entry(cache_dir, "Gustav Gering", "k2",
                       "...http://example.invalid/miss.txt...")
    target = set().union(*citing.values())
    cache = scan_cache(cache_dir, {("Adam", "Ahn")}, target)
    report = ancestor_coverage(kin, ancestors, citing, cache)
    statuses = {r.person_id: r.status for r in report.records}
    assert statuses == {
        "P2": COVERAGE_COVERED,
        "P9": COVERAGE_PARTIAL,
        "P13": COVERAGE_UNCOVERED,
    }
    assert report.at_risk_docs == 1


def test_scan_cache_skips_unreadable_and_malformed_entries(tmp_path):
    """A corrupt cache file never aborts the scan or poisons the counts."""
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "bad_gzip.json.gz").write_bytes(b"not a gzip stream")
    with gzip.open(cache_dir / "bad_json.json.gz", "wt", encoding="utf-8") as fh:
        fh.write("{not json")
    _write_cache_entry(cache_dir, "Adam Ahn", "k1",
                       "...http://example.invalid/a.txt...")
    report = scan_cache(cache_dir, {("Adam", "Ahn")},
                        {"http://example.invalid/a.txt"})
    assert report.post_entries == 1
    assert report.doc_inscope["http://example.invalid/a.txt"] == {"Adam Ahn"}


# ---------------------------------------------------------------------------
# main() over synthetic fixtures, and the operator-only loud skip
# ---------------------------------------------------------------------------

def test_main_prints_counts_only_completeness_section(tmp_path, capsys):
    """End-to-end offline replay: section F emits the three statuses, no names."""
    fullmap = tmp_path / "fullmap"
    fullmap.mkdir()
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    _write_kinship(fullmap / "Fixture_kinship.csv", extra_rows=(
        "P9,Greta Ahn,Greta,Ahn,2,2,grandparent,false,true,1",
    ))
    _write_relationships(
        fullmap / "Fixture_relationships.csv",
        extra_rows=_BOTH_P2_PARENTS + _ONE_P9_PARENT,
    )
    _write_people(fullmap / "Fixture_people.csv", [
        ["P1", "Adam", "Ahn", ""],
        ["P2", "Paula", "Ahn", ""],
        ["P9", "Greta", "Ahn", _SPLIT_NOTE],
    ])
    _write_misses(fullmap / "misses.jsonl")
    _write_log(fullmap / "search_log_1.txt")
    _write_cache_entry(cache_dir, "Adam Ahn", "k1",
                       "...http://example.invalid/ahn1.txt...")

    assert run_measurement([
        "--fullmap-dir", str(fullmap),
        "--cache-dir", str(cache_dir),
    ]) == 0
    out = capsys.readouterr().out
    assert "== F. ancestor completeness within the generation bounds ==" in out
    assert ("degree 1 parent: parent-pair-cited=yes "
            "ambiguity=searched-exhaustively") in out
    assert ("degree 2 grandparent: parent-pair-cited=no "
            "ambiguity=still-ambiguous-after-fallback") in out
    assert ("status totals: parent-pair-cited=1  searched-exhaustively=0  "
            "still-ambiguous-after-fallback=1") in out
    # INV-05: the report is counts-only -- no fixture person name leaks.
    assert "Adam" not in out
    assert "Ahn" not in out


def test_main_fails_loudly_when_fullmap_artifacts_are_absent(tmp_path):
    """An empty fullmap directory is a loud SystemExit, never a zero result."""
    with pytest.raises(SystemExit) as excinfo:
        run_measurement([
            "--fullmap-dir", str(tmp_path),
            "--cache-dir", str(tmp_path),
        ])
    assert "no kinship CSV" in str(excinfo.value)


def test_operator_measurement_loud_skips_without_operator_state():
    """The 2.3 GB full record + 111k-entry cache are operator-only state.

    On a fresh clone they are absent, so this guard skips loudly (never a
    silent pass); where they exist it cheaply proves every artifact main()
    resolves by glob is present. The measured run itself is the recorded
    operator execution, not a unit test.
    """
    missing = [p for p in (_FULLMAP, _CACHE) if not p.is_dir()]
    if missing:
        pytest.skip(
            "LOUD: operator-only blood-scope measurement skipped -- "
            + ", ".join(str(p.relative_to(_REPO_ROOT)) for p in missing)
            + " absent (gitignored operator state). Expected on a fresh "
              "clone; the synthetic-fixture tests above still ran."
        )
    for pattern in ("*_kinship.csv", "*_relationships.csv", "*_people.csv",
                    "misses.jsonl", "search_log_*.txt"):
        assert list(_FULLMAP.glob(pattern)), (
            f"operator state lacks {pattern}; main() would fail loudly")
    assert next(_CACHE.glob("*.json.gz"), None) is not None, (
        "operator cache is empty; the measurement would read no responses")
