"""Measure the blood-scoped traversal design against operator state (counts only).

Reads a completed full-traversal export (the budget-raised record round under
``odessa_results/`` -- its kinship CSV, relationships CSV, recorded-misses
JSONL and search log) plus the warm on-disk response cache, and measures the
blood-eligibility design the way a future gate would see it:

  A. the in-scope set per the locked definition -- every blood relative
     (the kinship CSV's own classification, capped at its degree horizon),
     spouses of blood relatives (its "affinal" class), and the spouses'
     parents (parent-child edges whose child is affinal and whose parent is
     neither blood nor affinal);
  B. how much of the full traversal's search work that set represents
     (the log's searched people, matched by name form);
  C. the gated shape's request estimate (in-scope people x the measured
     3-name-forms x 16-categories multiplier) against the full traversal;
  D. the gated shape's warm delta today -- the recorded misses whose name
     forms match an in-scope person (an upper bound: name matching cannot
     distinguish same-named people), per category;
  E. the ancestor-recall pre-check -- for every blood ancestor (parent/
     grandparent rows in the kinship CSV), whether each citing document is
     listed by at least one cached search response issued under an
     in-scope name form; the gated crawl re-finds an ancestor exactly when
     one of its citing documents is in-scope reachable.

Measured on the operator corpus (2026-12-14, the full budget-raised record
round against the r1+r2-warmed cache): in-scope 467 (322 blood + 69 affinal
+ 76 in-law parents); the full traversal searched 3,714 people of which 251
matched in-scope (3,463 out); gated estimate 467 x 48 = 22,416 POSTs vs the
measured 179,351 requests (8.0x); warm delta 880 unique in-scope forms
(~25 min at the 1.0 s warm delay); ancestors 8/8 fully in-scope-covered with
0 at-risk citing documents; 14,256 cached POST forms matched in-scope by
sstring. Caveats that travel with these numbers: name-form matching is
order-insensitive but same-name-blind; the kinship classification caps at
its degree horizon, so blood beyond it reads as unrelated; the record round
is itself degraded (empty-served searches), so every count is a floor; and
the record-round graph is the gated crawl's discovery ceiling.

INV-05: this script is name-free. The subject never appears -- export files
are resolved by glob patterns, not base names; the output is integer counts
only. All inputs are gitignored operator state.

Usage:
  python scripts/measure_blood_scope.py \
      --fullmap-dir odessa_results/M092_rewarm_record/fullmap \
      --cache-dir .odessa_cache

  # Non-default artifact locations (all flags optional):
  python scripts/measure_blood_scope.py --kinship <dir-or-csv> \
      --relationships <csv> --misses <jsonl> --search-log <txt> \
      --cache-dir <dir>
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))


@dataclass
class KinshipData:
    """The kinship CSV's per-person classification (counts only, no names here)."""

    given: dict[str, str] = field(default_factory=dict)
    surname: dict[str, str] = field(default_factory=dict)
    ktype: dict[str, str] = field(default_factory=dict)
    degree: dict[str, int] = field(default_factory=dict)
    blood_ids: set[str] = field(default_factory=set)    # includes the subject
    affinal_ids: set[str] = field(default_factory=set)


def load_kinship(path: Path) -> KinshipData:
    """Read the export's kinship CSV; non-unrelated/non-affinal rows are blood."""
    kin = KinshipData()
    with open(path, encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            pid = row["id"]
            kin.given[pid] = row["given_name"]
            kin.surname[pid] = row["surname"]
            kin.ktype[pid] = row["kinship_type"]
            try:
                kin.degree[pid] = int(row["degree"])
            except (KeyError, TypeError, ValueError):
                kin.degree[pid] = -1
            if row["kinship_type"] == "affinal":
                kin.affinal_ids.add(pid)
            elif row["kinship_type"] != "unrelated":
                kin.blood_ids.add(pid)
    return kin


def ancestor_ids(kin: KinshipData) -> set[str]:
    """The subject's blood-ancestor line: parent/grandparent kinship types."""
    return {p for p, t in kin.ktype.items() if t == "parent" or t.endswith("grandparent")}


def collect_relationship_facts(
    path: Path, blood_ids: set[str], affinal_ids: set[str], ancestors: set[str],
) -> tuple[set[str], dict[str, set[str]]]:
    """One relationships-CSV pass: in-law parents and ancestor citing documents.

    In-law parents are parent-child edges whose child is an affinal person
    and whose parent is neither blood nor affinal. Citing documents are the
    document URLs of every relationship row that names an ancestor.
    """
    inlaw: set[str] = set()
    citing: dict[str, set[str]] = defaultdict(set)
    with open(path, encoding="utf-8", errors="replace") as fh:
        for row in csv.DictReader(fh):
            a, b = row["person_a_id"], row["person_b_id"]
            if row["relation_type"] == "parent-child":
                if b in affinal_ids and a not in blood_ids | affinal_ids:
                    inlaw.add(a)
            if a in ancestors:
                citing[a].add(row["document_url"])
            if b in ancestors:
                citing[b].add(row["document_url"])
    return inlaw, dict(citing)


def scope_name_pairs(kin: KinshipData, inlaw_ids: set[str]) -> set[tuple[str, str]]:
    """(given, surname) pairs of every in-scope person."""
    return {(kin.given[p], kin.surname[p])
            for p in kin.blood_ids | kin.affinal_ids | inlaw_ids}


def match_scope(sstring: str, pairs: set[tuple[str, str]]) -> bool:
    """Does the issued search form name an in-scope (given, surname)?

    Covers the engine's three name orders -- given-first, surname-first, and
    the register-number proximity form -- plus either reading of a bare
    two-token form. Same-named out-of-scope people are indistinguishable
    here; that ambiguity is one of the measurement's stated caveats.
    """
    if not sstring:
        return False
    toks = sstring.split()
    if len(toks) == 3 and toks[1].startswith("w/"):
        return (toks[0], toks[2]) in pairs
    if len(toks) == 2:
        return (toks[0], toks[1]) in pairs or (toks[1], toks[0]) in pairs
    return False


@dataclass
class MissReport:
    """Recorded-miss classification -- counts and name-free form keys only."""

    post_lines: int = 0
    get_lines: int = 0
    unparsed: int = 0
    scope_lines: int = 0
    scope_forms: set[tuple[str, str]] = field(default_factory=set)
    scope_by_cat: Counter = field(default_factory=Counter)


def classify_misses(path: Path, pairs: set[tuple[str, str]]) -> MissReport:
    """Count recorded miss lines whose name form matches an in-scope person."""
    report = MissReport()
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            entry = json.loads(line)
            if entry.get("method") == "GET":
                report.get_lines += 1
                continue
            report.post_lines += 1
            data = entry.get("data") or {}
            sstring = data.get("sstring", "")
            category = data.get("CATEGORY", "?")
            toks = sstring.split() if sstring else []
            parseable = (
                len(toks) == 2
                or (len(toks) == 3 and toks[1].startswith("w/"))
            )
            if not parseable:
                report.unparsed += 1
                continue
            if match_scope(sstring, pairs):
                report.scope_lines += 1
                report.scope_forms.add((sstring, category))
                report.scope_by_cat[category] += 1
    return report


@dataclass
class SearchedSet:
    """The search log's searched people and cache-miss document fetches."""

    tier_counts: Counter = field(default_factory=Counter)
    names: set[str] = field(default_factory=set)
    get_miss_fetchers: dict[str, str] = field(default_factory=dict)


def searched_set_from_log(path: Path) -> SearchedSet:
    """Parse searched-person lines; attribute DEBUG document fetches to the
    then-current person (the DEBUG fetch line only appears on a cache miss,
    so this is the miss-side attribution only)."""
    result = SearchedSet()
    re_search = re.compile(r"Searching for (.+?) \(tier: (\w+)\)")
    re_fetch = re.compile(r"DEBUG\s+Fetching (https?://\S+)")
    current: str | None = None
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            m = re_search.search(line)
            if m:
                current = m.group(1)
                result.tier_counts[m.group(2)] += 1
                result.names.add(current)
                continue
            m = re_fetch.search(line)
            if m:
                result.get_miss_fetchers.setdefault(m.group(1), current)
    return result


@dataclass
class CacheReport:
    """Cache-scan counts and per-document in-scope attribution."""

    post_entries: int = 0
    get_entries: int = 0
    name_eq_sstring: int = 0
    scope_by_name: int = 0
    scope_by_sstring: int = 0
    doc_inscope: dict[str, set[str]] = field(default_factory=dict)
    doc_outscope: dict[str, set[str]] = field(default_factory=dict)


def scan_cache(cache_dir: Path, pairs: set[tuple[str, str]],
               target_docs: set[str]) -> CacheReport:
    """One pass over the compressed cache: per-name form counts and, for each
    target document, which search names' responses list it."""
    report = CacheReport()
    report.doc_inscope = {u: set() for u in target_docs}
    report.doc_outscope = {u: set() for u in target_docs}
    for path in cache_dir.glob("*.json.gz"):
        try:
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
                entry = json.load(fh)
        except (OSError, json.JSONDecodeError):
            continue
        req = entry.get("request") or {}
        if req.get("method") != "POST":
            report.get_entries += 1
            continue
        report.post_entries += 1
        sname = req.get("search_name") or ""
        sstring = (req.get("data") or {}).get("sstring", "")
        if sname and sname == sstring:
            report.name_eq_sstring += 1
        if match_scope(sname, pairs):
            report.scope_by_name += 1
        if match_scope(sstring, pairs):
            report.scope_by_sstring += 1
        text = entry.get("text") or ""
        for url in target_docs:
            if url in text:
                if match_scope(sname, pairs):
                    report.doc_inscope[url].add(sname)
                else:
                    report.doc_outscope[url].add(sname)
    return report


def _resolve_artifact(arg: str | None, directory: Path, pattern: str,
                      label: str) -> Path:
    """Resolve an artifact path: an explicit path, or the newest glob match."""
    if arg:
        p = Path(arg)
        if p.is_dir():
            matches = sorted(p.glob(pattern), key=lambda q: q.stat().st_mtime)
            if not matches:
                raise SystemExit(f"no {label} matching {pattern} under {p}")
            return matches[-1]
        return p
    matches = sorted(directory.glob(pattern), key=lambda q: q.stat().st_mtime)
    if not matches:
        raise SystemExit(f"no {label} matching {pattern} under {directory}")
    return matches[-1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure the blood-scoped traversal design (counts only).")
    parser.add_argument("--fullmap-dir", default="odessa_results/M092_rewarm_record/fullmap",
                        help="the budget-raised record round's output directory "
                             "(kinship/relationships/misses/log resolve by glob)")
    parser.add_argument("--cache-dir", default=".odessa_cache")
    parser.add_argument("--kinship", default=None,
                        help="explicit kinship CSV path (overrides --fullmap-dir glob)")
    parser.add_argument("--relationships", default=None,
                        help="explicit relationships CSV path")
    parser.add_argument("--misses", default=None,
                        help="explicit recorded-misses JSONL path")
    parser.add_argument("--search-log", default=None,
                        help="explicit search log path")
    parser.add_argument("--posts-per-person", type=int, default=48,
                        help="measured multiplier: 3 name forms x 16 categories")
    parser.add_argument("--warm-delay", type=float, default=1.0,
                        help="polite per-request warm delay, for the warm-time line")
    args = parser.parse_args(argv)

    fullmap = Path(args.fullmap_dir)
    kinship_path = _resolve_artifact(args.kinship, fullmap, "*_kinship.csv", "kinship CSV")
    rel_path = _resolve_artifact(args.relationships, fullmap, "*_relationships.csv",
                                 "relationships CSV")
    misses_path = _resolve_artifact(args.misses, fullmap, "misses.jsonl", "misses JSONL")
    log_path = _resolve_artifact(args.search_log, fullmap, "search_log_*.txt", "search log")

    kin = load_kinship(kinship_path)
    ancestors = ancestor_ids(kin)
    inlaw, citing = collect_relationship_facts(
        rel_path, kin.blood_ids, kin.affinal_ids, ancestors)
    pairs = scope_name_pairs(kin, inlaw)
    in_scope = len(kin.blood_ids | kin.affinal_ids | inlaw)

    misses = classify_misses(misses_path, pairs)
    searched = searched_set_from_log(log_path)
    scope_searched = {n for n in searched.names if match_scope(n, pairs)}

    target_docs: set[str] = set()
    for docs in citing.values():
        target_docs |= docs
    cache = scan_cache(Path(args.cache_dir), pairs, target_docs)

    searched_total = sum(searched.tier_counts.values())
    print("== A. in-scope set (locked definition) ==")
    print(f"blood relatives (incl. subject): {len(kin.blood_ids)}")
    print(f"spouses of blood (affinal): {len(kin.affinal_ids)}")
    print(f"in-law parents (parents of affinal, not themselves blood/affinal): {len(inlaw)}")
    print(f"total in-scope: {in_scope}")
    print()
    print("== B. full traversal searched set vs scope ==")
    print(f"searched people: {searched_total}  tiers: {dict(searched.tier_counts)}")
    print(f"searched names matching in-scope: {len(scope_searched)}")
    print(f"searched names not in scope (gate would exclude): {searched_total - len(scope_searched)}")
    print()
    print("== C. gated request estimate ==")
    gated_posts = in_scope * args.posts_per_person
    print(f"gated shape ~= {in_scope} people x {args.posts_per_person} POSTs = {gated_posts}")
    print(f"warm-time estimate at {args.warm_delay:.1f}s delay: "
          f"{len(misses.scope_forms) * args.warm_delay * 1.7 / 60:.0f} min "
          f"(scope forms x 1.7s measured per-warm)")
    print()
    print("== D. warm delta for gated shape (upper bound, from recorded misses) ==")
    print(f"recorded miss lines: {misses.post_lines + misses.get_lines} "
          f"(POST: {misses.post_lines}, GET: {misses.get_lines})")
    print(f"in-scope-matched miss lines: {misses.scope_lines} "
          f"(unique forms: {len(misses.scope_forms)})")
    print(f"out-of-scope miss lines: {misses.post_lines - misses.scope_lines}")
    print(f"unparseable name forms: {misses.unparsed}")
    print("in-scope misses by category (uniformity check):")
    for cat, n in misses.scope_by_cat.most_common():
        print(f"  {cat}: {n}")
    print("GET-miss docs: fetcher in-scope per url:")
    for url, fetcher in searched.get_miss_fetchers.items():
        verdict = "no" if fetcher is None else (
            "yes" if match_scope(fetcher, pairs) else "no")
        print(f"  fetcher-in-scope: {verdict}")
    print()
    print("== E. ancestor recall pre-check ==")
    print(f"ancestors in line: {len(ancestors)}  by type: "
          f"{dict(Counter(kin.ktype[p] for p in ancestors))}")
    print(f"distinct citing docs across ancestors: {len(target_docs)}")
    covered = partial = uncovered = 0
    risk_docs = 0
    for pid in ancestors:
        docs = citing.get(pid, set())
        ins = sum(1 for d in docs if cache.doc_inscope.get(d))
        if not docs:
            continue
        if ins == len(docs):
            covered += 1
        elif ins:
            partial += 1
        else:
            uncovered += 1
    for url in target_docs:
        if not cache.doc_inscope.get(url):
            risk_docs += 1
    print(f"ancestors fully in-scope-covered: {covered}")
    print(f"ancestors partially covered: {partial}")
    print(f"ancestors with no in-scope coverage: {uncovered}")
    print(f"distinct at-risk citing docs (no in-scope search lists them): {risk_docs}")
    print("covered ancestors by degree (total / fully-covered):")
    per_deg: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for pid in ancestors:
        d = kin.degree[pid]
        per_deg[d][0] += 1
        docs = citing.get(pid, set())
        per_deg[d][1] += 1 if docs and all(cache.doc_inscope.get(x) for x in docs) else 0
    for d in sorted(per_deg):
        print(f"  degree {d}: {per_deg[d][0]} / {per_deg[d][1]}")
    print()
    print("== cache keying / coverage cross-checks ==")
    print(f"cache scanned: {cache.post_entries} POST entries, "
          f"{cache.get_entries} non-POST entries")
    print(f"entries where search_name == sstring: {cache.name_eq_sstring}")
    print(f"cached POST forms matching in-scope (by search_name): {cache.scope_by_name}")
    print(f"cached POST forms matching in-scope (by sstring): {cache.scope_by_sstring}")
    print(f"in-scope cached (sstring) + in-scope missed ~= issued in-scope forms: "
          f"{cache.scope_by_sstring + len(misses.scope_forms)}")
    print(f"modal-48 expectation for the {len(scope_searched)} in-scope people the "
          f"traversal actually searched: {len(scope_searched) * args.posts_per_person}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
