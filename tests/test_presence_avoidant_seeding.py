"""S03/T01 presence-avoidant person-kind recall seeding: a warm same-base
re-run suppresses re-seeding of person-kind recalls whose canonical
identity key is already present in the previous export (at least one vital
fact or edge), name-free, while a cold run and an absent-person recall stay
byte-identical to D090.

Every fixture is synthetic (INV-05: pooled synthetic names, no real personal
data, no gitignored corpus, no network).  The previous export is written as
a real review index JSON (the same path ``presence.load_previous_export``
reads), and the recalls are staged through the REAL ``VerdictStore`` API.
"""

from __future__ import annotations

import json
import logging

from odessa_tool import crawl, presence
from odessa_tool.config import CrawlConfig
from odessa_tool.review_verdicts import VerdictStore, store_path_for_index

_LOG = logging.getLogger("test_presence_avoidant_seeding")

_ROOT = ("Otto", "Weber")
_PRESENT_SEED = ("Anna", "Ahrensfeld")
_ABSENT_SEED = ("Friedrich", "Kessler")


def _config(tmp_path, given: str = _ROOT[0], surname: str = _ROOT[1]) -> CrawlConfig:
    return CrawlConfig(
        given_name=given,
        surname=surname,
        max_tree_search_depth=2,
        max_requests=50,
        contact="test@example.invalid",
        output_dir=tmp_path,
        fetch_full_documents=False,
        # Orthogonal eligibility axis: this battery pins presence-avoidant
        # recall seeding, and an absent-person recall is usually not yet
        # recorded (the gate's admission case 3 retains it). Run the
        # documented pre-gate rollback.
        blood_eligibility_gate=False,
    )


def _sidecar(config: CrawlConfig):
    return store_path_for_index(config.output_dir / f"{config.export_base_name}_review.json")


def _fact(field: str, value: str) -> dict:
    return {"field": field, "fact_id": f"F/{field}", "value": value}


def _write_previous_export(tmp_path, export_base_name: str, people):
    """Write a real schema-1 review index JSON (empty documents store, so the
    loader's missing-dir check is skipped).  ``people`` is an iterable of
    (id, given, surname, facts) tuples."""
    people_entries = []
    for pid, given, surname, facts in people:
        people_entries.append({
            "id": pid,
            "primary_given": given,
            "primary_surname": surname,
            "given_names": [given],
            "surnames": [surname],
            "depth_discovered": 0,
            "generation": 0,
            "notes": [],
            "warnings": [],
            "sources": [],
            "facts": list(facts),
        })
    index = {
        "schema_version": 1,
        "documents_dir": "docs",
        "subject": {},
        "people": people_entries,
        "relationships": [],
        "marriages": [],
        "documents": [],
    }
    path = tmp_path / f"{export_base_name}_review.json"
    path.write_text(json.dumps(index), encoding="utf-8")
    return path


def _canonical(given: str, surname: str) -> tuple[str, str]:
    """The lowercased canonical identity key for a name, computed through the
    real ``person_identity_key`` + variant table (the exact-key machinery the
    audit report's ``canonical_given``/``canonical_surname`` carry)."""
    from odessa_tool.normalization import load_variant_table, person_identity_key

    key = person_identity_key(given, surname, load_variant_table())
    return (key.given, key.surname)


def _write_audit_json(tmp_path, export_base_name: str, persons):
    """Write a verify-present audit JSON with one row per person.  ``persons``
    is an iterable of (given, surname, verdict) tuples; the canonical key is
    computed through the real identity-key machinery so it matches the gate's
    canonical tuples directly."""
    entries = []
    for given, surname, verdict in persons:
        canonical = _canonical(given, surname)
        entries.append({
            "audit_key": "P001",
            "canonical_given": canonical[0],
            "canonical_surname": canonical[1],
            "verdict": verdict,
        })
    report = {"schema_version": 1, "mode": "verify-present", "persons": entries}
    path = tmp_path / f"{export_base_name}_presence_missing_audit.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def _stub_transport(monkeypatch, search_calls):
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, g, s, logger, village_filter, max_hits, state=None
    ):
        search_calls.append((g, s))
        return []

    def fake_fetch_document(session, url, logger):
        return ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)


def _seeding_summary(caplog):
    return [
        r.getMessage() for r in caplog.records if "Recall seeding:" in r.getMessage()
    ]


def _presence_avoidant_lines(caplog):
    return [
        r.getMessage() for r in caplog.records
        if "Presence-avoidant seeding:" in r.getMessage()
    ]


# ---------------------------------------------------------------------------
# Presence-avoidant suppression: present -> not seeded
# ---------------------------------------------------------------------------


def test_present_person_recall_is_not_reseeded(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    # The previous export already found and learned about Anna (a vital
    # fact -> present under her exact identity key).
    _write_previous_export(
        tmp_path, config.export_base_name,
        [("p1", _PRESENT_SEED[0], _PRESENT_SEED[1], [_fact("birth_year", "1880")])],
    )
    rec = VerdictStore(_sidecar(config)).record_recall_person(
        given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1],
    )
    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)

    # The present recall is NOT re-seeded: only the root is searched.
    assert search_calls == [_ROOT]
    assert not any(
        (p.primary_given, p.primary_surname) == _PRESENT_SEED for p in graph.people()
    )

    # Name-free INFO suppression line names the recall's fact_id, never a
    # person name.
    avoidant = _presence_avoidant_lines(caplog)
    assert len(avoidant) == 1
    assert rec["fact_id"] in avoidant[0]
    assert _PRESENT_SEED[0] not in avoidant[0] and _PRESENT_SEED[1] not in avoidant[0]

    # The single combined summary reports zero seeded subjects and the
    # not-re-seeded count.
    summaries = _seeding_summary(caplog)
    assert len(summaries) == 1
    msg = summaries[0]
    assert "1 live recall(s)" in msg
    assert "0 seeded search subject(s)" in msg
    assert "1 not re-seeded: already present" in msg
    assert "0 fact-kind skipped" in msg and "0 partial-name skipped" in msg
    # Name-free: the recalled person's names never appear in the summary.
    assert _PRESENT_SEED[0] not in msg and _PRESENT_SEED[1] not in msg


def test_absent_person_recall_still_seeds(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    # The previous export has a *different* present person, but not the
    # recalled one: Friedrich is absent -> still seeded.
    _write_previous_export(
        tmp_path, config.export_base_name,
        [("p1", "Karl", "Kessler", [_fact("birth_year", "1901")])],
    )
    rec = VerdictStore(_sidecar(config)).record_recall_person(
        given=_ABSENT_SEED[0], surname=_ABSENT_SEED[1],
    )
    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)

    assert search_calls == [_ROOT, _ABSENT_SEED]
    seed = next(
        p for p in graph.people() if (p.primary_given, p.primary_surname) == _ABSENT_SEED
    )
    assert seed is not None
    assert any(rec["fact_id"] in n for n in seed.notes)

    summaries = _seeding_summary(caplog)
    assert len(summaries) == 1
    msg = summaries[0]
    assert "1 live recall(s)" in msg
    assert "1 seeded search subject(s)" in msg
    assert "0 not re-seeded: already present" in msg
    assert _ABSENT_SEED[0] not in msg and _ABSENT_SEED[1] not in msg


# ---------------------------------------------------------------------------
# Same-base scoping: a different base's export does not suppress
# ---------------------------------------------------------------------------


def test_different_base_export_does_not_suppress(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    # A previous export for a DIFFERENT root lives in the same dir, and it
    # happens to carry Anna -- but base scoping means this run must not read
    # it, so Anna still seeds.
    _write_previous_export(
        tmp_path, "Steinmark_Hans",
        [("p1", _PRESENT_SEED[0], _PRESENT_SEED[1], [_fact("birth_year", "1880")])],
    )
    VerdictStore(_sidecar(config)).record_recall_person(
        given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1],
    )
    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)

    assert search_calls == [_ROOT, _PRESENT_SEED]
    assert next(
        p for p in graph.people() if (p.primary_given, p.primary_surname) == _PRESENT_SEED
    ) is not None

    summaries = _seeding_summary(caplog)
    assert len(summaries) == 1
    assert "1 seeded search subject(s)" in summaries[0]
    assert "0 not re-seeded: already present" in summaries[0]
    # No presence-avoidant suppression line was emitted.
    assert _presence_avoidant_lines(caplog) == []


# ---------------------------------------------------------------------------
# Cold run / no previous export: byte-identical to D090
# ---------------------------------------------------------------------------


def test_cold_run_no_previous_export_still_seeds(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    VerdictStore(_sidecar(config)).record_recall_person(
        given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1],
    )
    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)

    assert search_calls == [_ROOT, _PRESENT_SEED]
    assert next(
        p for p in graph.people() if (p.primary_given, p.primary_surname) == _PRESENT_SEED
    ) is not None
    summaries = _seeding_summary(caplog)
    assert len(summaries) == 1
    assert "1 seeded search subject(s)" in summaries[0]
    assert "0 not re-seeded: already present" in summaries[0]
    assert _presence_avoidant_lines(caplog) == []


# ---------------------------------------------------------------------------
# Corrupt previous export: degrades to zero suppression, never aborts
# ---------------------------------------------------------------------------


def test_corrupt_previous_export_degrades_to_no_suppression(
    tmp_path, monkeypatch, caplog,
):
    config = _config(tmp_path)
    (tmp_path / f"{config.export_base_name}_review.json").write_text(
        "{not valid json\n", encoding="utf-8",
    )
    VerdictStore(_sidecar(config)).record_recall_person(
        given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1],
    )
    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)

    # The gate degrades: the recall still seeds, and a name-free warning is
    # logged (never an abort).
    assert search_calls == [_ROOT, _PRESENT_SEED]
    assert next(
        p for p in graph.people() if (p.primary_given, p.primary_surname) == _PRESENT_SEED
    ) is not None
    warnings = [
        r.getMessage() for r in caplog.records
        if "Presence-avoidant seeding skipped" in r.getMessage()
    ]
    assert len(warnings) == 1
    assert _PRESENT_SEED[0] not in warnings[0] and _PRESENT_SEED[1] not in warnings[0]


# ---------------------------------------------------------------------------
# Direct gate unit pin
# ---------------------------------------------------------------------------


def test_gate_returns_untouched_when_no_seeds(tmp_path):
    config = _config(tmp_path)
    from odessa_tool.normalization import load_variant_table

    variant_table = load_variant_table()
    gated, suppressed = crawl._presence_avoidant_seed_gate(
        config, {}, variant_table, _LOG,
    )
    assert gated == {} and suppressed == 0


def test_gate_suppresses_present_keeps_absent(tmp_path):
    config = _config(tmp_path)
    _write_previous_export(
        tmp_path, config.export_base_name,
        [("p1", _PRESENT_SEED[0], _PRESENT_SEED[1], [_fact("birth_year", "1880")])],
    )
    from odessa_tool.normalization import load_variant_table

    variant_table = load_variant_table()
    seeds = {
        _PRESENT_SEED: "fact-present",
        _ABSENT_SEED: "fact-absent",
    }
    gated, suppressed = crawl._presence_avoidant_seed_gate(
        config, seeds, variant_table, _LOG,
    )
    assert gated == {_ABSENT_SEED: "fact-absent"}
    assert suppressed == 1


# ---------------------------------------------------------------------------
# S03/T02: still-failing loop-integrity bucket refinement via audit JSON
# ---------------------------------------------------------------------------


def test_present_fix_insufficient_person_still_seeds(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    # Anna is present in the previous export, but the verify-present audit
    # marks her fix-insufficient (facts not citing held text etc.) -> she
    # must still re-seed despite presence.
    _write_previous_export(
        tmp_path, config.export_base_name,
        [("p1", _PRESENT_SEED[0], _PRESENT_SEED[1], [_fact("birth_year", "1880")])],
    )
    _write_audit_json(
        tmp_path, config.export_base_name,
        [(_PRESENT_SEED[0], _PRESENT_SEED[1], "fix-insufficient")],
    )
    VerdictStore(_sidecar(config)).record_recall_person(
        given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1],
    )
    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)

    assert search_calls == [_ROOT, _PRESENT_SEED]
    assert next(
        p for p in graph.people() if (p.primary_given, p.primary_surname) == _PRESENT_SEED
    ) is not None
    # No suppression line: the present-but-fix-insufficient person still seeds.
    assert _presence_avoidant_lines(caplog) == []
    summaries = _seeding_summary(caplog)
    assert len(summaries) == 1
    assert "1 seeded search subject(s)" in summaries[0]
    assert "0 not re-seeded: already present" in summaries[0]


def test_present_recovered_person_suppressed(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    # Anna is present AND the audit explicitly marks her recovered -> the
    # recall is suppressed (the recovered verdict is the non-failing bucket).
    _write_previous_export(
        tmp_path, config.export_base_name,
        [("p1", _PRESENT_SEED[0], _PRESENT_SEED[1], [_fact("birth_year", "1880")])],
    )
    _write_audit_json(
        tmp_path, config.export_base_name,
        [(_PRESENT_SEED[0], _PRESENT_SEED[1], "recovered")],
    )
    VerdictStore(_sidecar(config)).record_recall_person(
        given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1],
    )
    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)

    assert search_calls == [_ROOT]
    assert not any(
        (p.primary_given, p.primary_surname) == _PRESENT_SEED for p in graph.people()
    )
    avoidant = _presence_avoidant_lines(caplog)
    assert len(avoidant) == 1
    summaries = _seeding_summary(caplog)
    assert len(summaries) == 1
    assert "0 seeded search subject(s)" in summaries[0]
    assert "1 not re-seeded: already present" in summaries[0]


def test_corrupt_audit_json_degrades_to_presence_seam(tmp_path, monkeypatch, caplog):
    config = _config(tmp_path)
    # The review export is valid (Anna present), but the audit JSON is
    # corrupt.  The gate must degrade to presence-seam-only: present ->
    # suppress (no raise), never abort.
    _write_previous_export(
        tmp_path, config.export_base_name,
        [("p1", _PRESENT_SEED[0], _PRESENT_SEED[1], [_fact("birth_year", "1880")])],
    )
    (tmp_path / f"{config.export_base_name}_presence_missing_audit.json").write_text(
        "{not valid json\n", encoding="utf-8",
    )
    VerdictStore(_sidecar(config)).record_recall_person(
        given=_PRESENT_SEED[0], surname=_PRESENT_SEED[1],
    )
    search_calls: list[tuple[str, str]] = []
    _stub_transport(monkeypatch, search_calls)
    with caplog.at_level(logging.INFO, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)

    assert search_calls == [_ROOT]
    assert not any(
        (p.primary_given, p.primary_surname) == _PRESENT_SEED for p in graph.people()
    )
    avoidant = _presence_avoidant_lines(caplog)
    assert len(avoidant) == 1
    summaries = _seeding_summary(caplog)
    assert len(summaries) == 1
    assert "0 seeded search subject(s)" in summaries[0]
    assert "1 not re-seeded: already present" in summaries[0]


# ---------------------------------------------------------------------------
# Direct audit_failing_keys unit pins
# ---------------------------------------------------------------------------


def test_audit_failing_keys_returns_only_fix_insufficient(tmp_path):
    _write_audit_json(
        tmp_path, "SomeBase",
        [
            (_PRESENT_SEED[0], _PRESENT_SEED[1], "fix-insufficient"),
            ("Karl", "Kessler", "recovered"),
            ("Other", "Person", "fix-insufficient"),
        ],
    )
    failing = presence.audit_failing_keys(tmp_path, "SomeBase")
    assert failing == {
        _canonical(_PRESENT_SEED[0], _PRESENT_SEED[1]),
        _canonical("Other", "Person"),
    }


def test_audit_failing_keys_absent_json_returns_empty(tmp_path):
    # No audit JSON at all -> empty set, never raises.
    assert presence.audit_failing_keys(tmp_path, "SomeBase") == set()


def test_audit_failing_keys_corrupt_json_returns_empty(tmp_path):
    (tmp_path / "SomeBase_presence_missing_audit.json").write_text(
        "{not valid json\n", encoding="utf-8",
    )
    assert presence.audit_failing_keys(tmp_path, "SomeBase") == set()
