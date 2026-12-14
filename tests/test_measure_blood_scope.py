"""Unit tests for the blood-scope sizing measurement's pure logic.

The measurement itself reads the fullmap operator artifacts and the warm
on-disk cache (gitignored local state), so only its helpers are unit-tested
here: the scope derivation from a synthetic kinship/relationships corpus,
the in-scope name-form matcher, the miss classifier, the searched-set log
parser, and the cache attribution scan. All inputs are synthetic (INV-05);
no operator artifact is touched.
"""

from __future__ import annotations

import csv
import gzip
import json
from pathlib import Path

from scripts.measure_blood_scope import (
    ancestor_ids,
    classify_misses,
    collect_relationship_facts,
    load_kinship,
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


def _write_kinship(path: Path) -> None:
    rows = [
        "P1,Adam Ahn,Adam,Ahn,0,0,self,false,true,1",
        "P2,Paula Ahn,Paula,Ahn,1,1,parent,false,true,1",
        "P3,Sara Ahn,Sara,Ahn,2,0,sibling,false,true,1",
        "P4,Ede Einheirat,Ede,Einheirat,0,0,affinal,true,true,1",
        "P5,Fritz Fremd,Fritz,Fremd,0,0,unrelated,false,true,1",
        "P6,Gustav Gering,Gustav,Gering,0,0,unrelated,false,true,1",
    ]
    path.write_text(_KINSHIP_COLUMNS + "\n".join(rows) + "\n", encoding="utf-8")


def _write_relationships(path: Path) -> None:
    rows = [
        # Ede Einheirat's parents: Fritz Fremd is an in-law parent.
        "P5,Fritz Fremd,parent-child,P4,Ede Einheirat,0.85,test_edge,http://example.invalid/d1.txt,row",
        # The subject's parent edge -- its document cites the ancestor.
        "P2,Paula Ahn,parent-child,P1,Adam Ahn,0.85,test_edge,http://example.invalid/ahn1.txt,row",
        # An out-of-scope marriage edge.
        "P6,Gustav Gering,spouse,P5,Fritz Fremd,0.85,test_edge,http://example.invalid/d2.txt,row",
    ]
    path.write_text(_REL_COLUMNS + "\n".join(rows) + "\n", encoding="utf-8")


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
