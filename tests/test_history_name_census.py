"""Tests for scripts/history_name_census.py — the INV-05 history name census.

The census sweeps every blob reachable from all refs, extracts person names
(row shapes + corpus-name matching, including the documented underscore-join
blind spot), builds the corpus inventory from the operator review index, and
writes the two untracked reports under .gsd/.

INV-05 discipline: every literal name here is from the committed
SYNTHETIC_POOL (scripts/scan_personal_data.py), the fixture fixtures carry
pool names, and the pool-external canary surname is composed at runtime from
the scanner's SELF_TEST_CANARY constant — pool-external names never appear in
row-shaped literals, so the fixture-shape audit passes and no real personal
data is carried.
"""

import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = _REPO_ROOT / "scripts" / "history_name_census.py"
_SCANNER = _REPO_ROOT / "scripts" / "scan_personal_data.py"
_FIXTURES = _REPO_ROOT / "tests" / "fixtures" / "census"

# Composed at runtime: the canary must never sit in a row-shaped literal.
CANARY = "Nebel" + "kranz"
CANARY_CAP = CANARY.capitalize()
VENN = "Venn" + "kamp"
VENN_CAP = VENN.capitalize()
PARTNER = "Quint" + "us"


def _load(name, path):
    """Import a script by path without adding scripts/ to sys.path."""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None, f"{path} must stay importable"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_spd = _load("census_scanner_module", _SCANNER)
cen = _load("history_name_census", _SCRIPT)

_WATCHLIST_TEXT = (
    # The bigram deliberately names no fixture person pair and shares no
    # token with any real operator directive (the pre-commit gate caught the
    # first choice, which reused a real bi identifier).
    "# synthetic operator watchlist\nuni:%s\nbi:quintus|kessler\n" % CANARY
)


def _synthetic_watchlist():
    return _spd.parse_watchlist(_WATCHLIST_TEXT)


def _matcher():
    inv = cen.load_corpus(
        _FIXTURES / "Mustercorpus_review.json",
        people_csv=_FIXTURES / "Mustercorpus_people.csv",
        docs_dir=_FIXTURES / "Mustercorpus_documents",
    )
    tiers = cen.build_surname_tiers(inv, _synthetic_watchlist())
    return inv, cen.CensusMatcher(tiers, _synthetic_watchlist(), inv)


def _person_ids(hits, token_class):
    ids = set()
    for h in hits:
        if h.token_class == token_class:
            ids |= set(h.person_ids)
    return ids


# --------------------------------------------------------------- corpus load


def test_load_corpus_from_synthetic_fixture():
    inv = cen.load_corpus(
        _FIXTURES / "Mustercorpus_review.json",
        people_csv=_FIXTURES / "Mustercorpus_people.csv",
        docs_dir=_FIXTURES / "Mustercorpus_documents",
    )
    assert inv.stem == "Mustercorpus"
    # people.csv row 1 is Adam Rehberg; review json also declares him.
    p1 = inv.people["P1"]
    assert "adam" in p1.givens and "rehberg" in p1.surnames
    # other_surnames from the CSV join the same person's surname set.
    assert "moorfeld" in p1.surnames
    # The marriage row's free-form name parses into the spouse's surname set.
    p2 = inv.people["P2"]
    assert "kessler" in p2.surnames
    # Subject recognized from the review subject block.
    assert inv.subject == ("adam", "rehberg")
    # Documents listed for the rollup pass.
    assert [Path(d).name for d in inv.doc_names] == ["doc1.json", "doc2.json"]


def test_surname_tier_classification():
    inv = cen.load_corpus(_FIXTURES / "Mustercorpus_review.json")
    tiers = cen.build_surname_tiers(inv, _synthetic_watchlist())
    # canary surname: watchlisted unigram -> already-gated by uni directive.
    assert "gated" in tiers[cen.fold(CANARY)].tier
    # Kessler and Rehberg are in the committed pool -> common (bigram-only).
    assert tiers["kessler"].tier == cen.TIER_COMMON
    assert tiers["rehberg"].tier == cen.TIER_COMMON
    # Vennkamp: composed distinctive, outside pool and watchlist.
    assert tiers["vennkamp"].tier == cen.TIER_DISTINCTIVE


def test_tiers_never_watchlist_a_common_surname_unigram():
    inv = cen.load_corpus(_FIXTURES / "Mustercorpus_review.json")
    tiers = cen.build_surname_tiers(inv, _synthetic_watchlist())
    # A pool surname must not be proposed as a unigram directive.
    directive = tiers["kessler"].directive
    assert not directive or "uni:" not in directive


def test_short_name_tokens_are_dropped():
    entry = cen.PersonEntry("PX", "", "")
    cen._add_name(entry, "B", "surname")  # 1-char initial
    cen._add_name(entry, "Al", "given")  # 2-char fragment
    cen._add_name(entry, VENN_CAP, "surname")
    assert "b" not in entry.surnames and "al" not in entry.givens
    assert "vennkamp" in entry.surnames


def test_watchlist_bigram_partner_surname_is_pair_only():
    # A bi-partner token is operator-triaged as bigram-only; a bare unigram
    # for it would false-positive on ordinary prose (the English "Siedkamp").
    entry = cen.PersonEntry("PX", "Amalie", "")
    cen._add_name(entry, "Amalie", "given")
    cen._add_name(entry, CANARY_CAP, "surname")
    inv = cen.CorpusInventory(
        stem="Synth", base="synth", people={"PX": entry}, subject=(), doc_names=[]
    )
    watchlist = _spd.parse_watchlist("bi:%s|%s\n" % (PARTNER, CANARY))
    tiers = cen.build_surname_tiers(inv, watchlist)
    assert tiers[cen.fold(CANARY)].tier == cen.TIER_COMMON


def test_given_dominant_surname_is_pair_only():
    # Twenty people carry the token as a given name; one as a surname.
    people = {}
    for index in range(20):
        person = cen.PersonEntry("G%d" % index, "", "")
        cen._add_name(person, "Fritz", "given")
        cen._add_name(person, "Rehberg", "surname")
        people["G%d" % index] = person
    last = cen.PersonEntry("PZ", "", "")
    cen._add_name(last, "Wilhelm", "given")
    cen._add_name(last, "Fritz", "surname")
    people["PZ"] = last
    inv = cen.CorpusInventory(
        stem="Synth", base="synth", people=people, subject=(), doc_names=[]
    )
    tiers = cen.build_surname_tiers(inv, _spd.parse_watchlist(""))
    assert tiers["fritz"].tier == cen.TIER_COMMON
    assert "uni:" not in (tiers["fritz"].directive or "")


# ------------------------------------------------------------------- matcher


def test_uni_detection_whole_word():
    _inv, m = _matcher()
    hits = m.match_line("we remember the %s family" % VENN_CAP, source="t1")
    uni = [h for h in hits if h.token_class == "uni"]
    assert uni and set(_person_ids(hits, "uni")) == {"P3"}


def test_uni_detection_underscore_joined():
    _inv, m = _matcher()
    joined = ("%s_%s_review.json" % (VENN, "lydia_probe")).lower()
    hits = m.match_line("wrote out %s today" % joined, source="t2")
    assert [h for h in hits if h.token_class == "uni"]


def test_no_substring_match_without_separator():
    _inv, m = _matcher()
    hits = m.match_line("the %sheimers moved on" % VENN_CAP, source="t3")
    assert not [h for h in hits if h.token_class == "uni"]


def test_bigram_detection_both_orders_and_joins():
    inv, m = _matcher()
    for line in (
        "Adam Rehberg",
        "Rehberg, Adam  3 Jan 1900",
        "rehWoltdamm_adam 1900",
    ):
        hits = m.match_line(line, source="t4")
        assert [h for h in hits if h.token_class == "bi"], line
        assert set(_person_ids(hits, "bi")) == {"P1"}


def test_common_tier_needs_given_name_adjacent():
    _inv, m = _matcher()
    # Bare common-pool surname in prose: no hit.
    assert not m.match_line("Kessler was cited", source="t5")
    # Adjacent full name: bigram hit.
    hits = m.match_line("cited Kessler Jakob twice", source="t6")
    assert [h for h in hits if h.token_class == "bi"]


def test_watchlist_hits_parity_with_scanner():
    _inv, m = _matcher()
    line = "the %s letters surfaced" % CANARY
    # The census routes watchlist matching through the scanner's own code;
    # Hit.display carries no class prefix (the gate adds it at print time).
    hits, _gate = m.match_text(line, source="t7")
    census_displays = [h.display for h in hits if h.token_class == "watch-uni"]
    gate_hits = [
        h.display
        for h in _spd.scan_text(line, _spd.parse_watchlist(_WATCHLIST_TEXT))
    ]
    assert census_displays == gate_hits == [CANARY_CAP]


# ------------------------------------------------- structured payload parsing


def test_review_json_blob_person_extraction():
    inv, _m = _matcher()
    text = json.dumps(
        {
            "people": [
                {"id": "P2", "primary_given": "Jakob", "primary_surname": "Kessler"},
                {"id": "P1", "primary_given": "Adam", "primary_surname": "Rehberg"},
            ]
        }
    )
    assert cen.extract_review_json_people(text, inv) == {"P1", "P2"}


def test_people_csv_blob_person_extraction():
    inv, _m = _matcher()
    text = "id,surname,given_name\nP1,Rehberg,Adam\nP9,Vogt,Anna\n"
    assert cen.extract_people_csv(text, inv) == {"P1"}  # P9 not in the corpus


def test_ged_blob_person_extraction():
    inv, _m = _matcher()
    text = (
        "0 @I1@ INDI\n1 NAME Jakob /Kessler/\n0 @I2@ INDI\n1 NAME Alide /Vennkamp/\n"
    )
    assert cen.extract_ged_people(text, inv) == {"P2", "P3"}


# --------------------------------------------------------- payload path model


def test_payload_path_classification():
    inv, _m = _matcher()
    assert cen.path_kind("x/Mustercorpus_review.json", inv) == "review-json"
    assert cen.path_kind("x/Mustercorpus_people.csv", inv) == "people-csv"
    assert cen.path_kind("x/Mustercorpus.ged", inv) == "ged"
    assert (
        cen.path_kind("x/Mustercorpus_review_documents/ab12.json", inv)
        == "document"
    )
    assert cen.path_kind("x/Mustercorpus_kinship.csv", inv) == "payload-text"
    assert cen.path_kind(".agents/vendor/readme.md", inv) == "vendored"
    assert cen.path_kind("src/cli.py", inv) == "other"


def test_underscore_only_name_tokens_are_dropped():
    entry = cen.PersonEntry("PY", "", "")
    cen._add_name(entry, "____", "surname")
    cen._add_name(entry, "_____", "given")
    cen._add_name(entry, VENN_CAP, "surname")
    assert not entry.surnames - {"vennkamp"}
    assert not entry.givens


# ------------------------------------------------------------ git integration


def _git(tmp, *args):
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "HOME": str(tmp),
    }
    subprocess.run(
        ["git", *args], cwd=tmp, env=env, check=True, capture_output=True
    )


def test_fingerprint_and_ref_membership(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(str(repo), "init", "-q")
    (repo / "a.txt").write_text("first\n")
    _git(str(repo), "add", "a.txt")
    _git(str(repo), "commit", "-q", "-m", "one")
    before = cen.fingerprint(str(repo))
    refs = cen.all_refs(str(repo))
    member = cen.ref_membership(str(repo), refs)
    total_blobs = set().union(*member.values()) if member else set()
    assert refs and total_blobs, "refs and their blobs must enumerate"
    (repo / "b.txt").write_text("%s row\n" % VENN_CAP)
    _git(str(repo), "add", "b.txt")
    _git(str(repo), "commit", "-q", "-m", "two")
    assert cen.fingerprint(str(repo)) != before, "fingerprint must move on a new commit"


def test_introductions_map_blobs_to_commits(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(str(repo), "init", "-q")
    (repo / "a.txt").write_text("first\n")
    _git(str(repo), "add", "a.txt")
    _git(str(repo), "commit", "-q", "-m", "one")
    (repo / "b.txt").write_text("%s line\n" % VENN_CAP)
    _git(str(repo), "add", "b.txt")
    _git(str(repo), "commit", "-q", "-m", "introduce vennkamp")
    intros = cen.blob_introductions(str(repo))
    matches = [c for c in intros.values() if "introduce vennkamp" in c[2]]
    assert matches, intros


def test_commit_message_scan(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(str(repo), "init", "-q")
    (repo / "a.txt").write_text("clean\n")
    _git(str(repo), "add", "a.txt")
    _git(str(repo), "commit", "-q", "-m", "mentions the %s deed" % VENN_CAP)
    _inv, m = _matcher()
    msgs = cen.commit_messages(str(repo))
    assert msgs
    hits = m.match_line(" ".join(msgs.values()), source="commit")
    assert [h for h in hits if h.token_class == "uni"]


# ------------------------------------------------------------------ reporting


def test_end_to_end_report_and_sidecar(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(str(repo), "init", "-q")
    (repo / "a.txt").write_text(
        "the %s letters surfaced\n" % CANARY
        + "the %s field notes mention the third person\n" % VENN_CAP
    )
    _git(str(repo), "add", "a.txt")
    _git(str(repo), "commit", "-q", "-m", "seed canary prose")
    inv = cen.load_corpus(
        _FIXTURES / "Mustercorpus_review.json",
        people_csv=_FIXTURES / "Mustercorpus_people.csv",
        docs_dir=_FIXTURES / "Mustercorpus_documents",
    )
    out = cen.run_census(
        repo=str(repo),
        corpus=inv,
        watchlist=_synthetic_watchlist(),
        out_dir=str(tmp_path / "out"),
        docs_dir=_FIXTURES / "Mustercorpus_documents",
    )
    report = Path(out.report_path)
    sidecar = Path(out.sidecar_path)
    assert report.exists() and sidecar.exists()
    text = report.read_text()
    for header in ("## A.", "## B.", "## C.", "## D.", "## E."):
        assert header in text, header
    assert CANARY_CAP in text and VENN_CAP in text  # synthetic names surface
    sidecar_lines = [
        json.loads(line) for line in sidecar.read_text().splitlines() if line.strip()
    ]
    kinds = {rec["type"] for rec in sidecar_lines}
    assert {
        "meta", "person", "rows", "docs", "commits", "residue", "refs",
    } <= kinds, kinds
    person_rows = {r["id"]: r for r in sidecar_lines if r["type"] == "person"}
    # Canary person: gated by the synthetic watchlist unigram -> in_history
    # via the watchlist pass, with no net-new matcher hit.
    assert person_rows["P4"]["in_history"] is True
    assert person_rows["P4"]["other_hits"] == 0
    assert person_rows["P4"]["watchlist_hits"] >= 1
    assert person_rows["P4"]["payload_blobs"] == []
    # Distinctive person: net-new matcher hit in prose.
    assert person_rows["P3"]["in_history"] is True
    assert person_rows["P3"]["other_hits"] >= 1


def test_cli_requires_corpus_and_watchlist(tmp_path):
    rc = cen.main(["--repo", str(tmp_path), "--out-dir", str(tmp_path)])
    assert rc == 2


def test_run_census_rejects_missing_watchlist(tmp_path):
    repo = tmp_path / "r2"
    repo.mkdir()
    inv = cen.load_corpus(_FIXTURES / "Mustercorpus_review.json")
    import pytest

    with pytest.raises(SystemExit):
        cen.run_census(
            repo=str(repo),
            corpus=inv,
            watchlist=None,
            out_dir=str(tmp_path / "out2"),
            docs_dir=None,
        )


def test_end_to_end_payload_attribution(tmp_path):
    """A review-index blob in history must attribute people exactly."""
    repo = tmp_path / "r3"
    repo.mkdir()
    _git(str(repo), "init", "-q")
    (repo / "Mustercorpus_review.json").write_text(
        json.dumps(
            {
                "people": [
                    {"id": "P1", "primary_given": "Adam", "primary_surname": "Rehberg"},
                    {"id": "P2", "primary_given": "Jakob", "primary_surname": "Kessler"},
                ]
            }
        )
    )
    _git(str(repo), "add", "Mustercorpus_review.json")
    _git(str(repo), "commit", "-q", "-m", "payload snapshot")
    inv = cen.load_corpus(_FIXTURES / "Mustercorpus_review.json")
    out = cen.run_census(
        repo=str(repo),
        corpus=inv,
        watchlist=_synthetic_watchlist(),
        out_dir=str(tmp_path / "out3"),
        docs_dir=None,
    )
    with open(out.sidecar_path) as handle:
        persons = {
            record["id"]: record
            for record in map(json.loads, handle)
            if record.get("type") == "person"
        }
    assert persons["P1"]["payload_blob_count"] == 1
    assert persons["P1"]["in_history"] is True
    assert persons["P4"]["payload_blob_count"] == 0


def test_prose_hits_skip_watchlist_covered_bigrams():
    inv = cen.load_corpus(_FIXTURES / "Mustercorpus_review.json")
    watchlist = _spd.parse_watchlist("bi:adam|rehberg\n")
    tiers = cen.build_surname_tiers(inv, watchlist)
    matcher = cen.CensusMatcher(tiers, watchlist, inv)
    state = cen.SweepState()
    state.persons["P1"] = cen._empty_person_record(inv.people["P1"], [])
    hits, _gate = matcher.match_text("Adam Rehberg appeared", source="t9")
    cen._record_prose_hits(state, "a" * 12, [], hits, matcher)
    assert state.persons["P1"]["prose_hits"] == 0
