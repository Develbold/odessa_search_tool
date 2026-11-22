"""Tests for the idempotent verdict re-anchor migration (M066/S03).

``review_verdicts.migrate_verdicts`` is the one append-only pass behind the
four offline scripts and the export pipeline.  Every name here is synthetic
(INV-05): the Gruneberg/Brauer pool the other review tests use, plus
synthetic ``sfid-*`` content identities.

The "shifted export" is modelled the same way the live resolver sees it: a
record written under cycle 1's ``P<n>`` fact ids is re-resolved against the
current index's identity maps through an injected callable, exactly the
tiered order ``ReviewSession.resolve_fact_target`` implements
(``stable_fact_id`` -> drift-safe ``fact_id`` -> unique legacy
``stable_key``).
"""

from __future__ import annotations

import json
from pathlib import Path

from odessa_tool.review_verdicts import (
    MIGRATABLE_VERDICTS,
    VerdictMigrationReport,
    VerdictStore,
    migrate_verdicts,
)


# ---------------------------------------------------------------------------
# Fixtures: a synthetic sidecar and a shifted export
# ---------------------------------------------------------------------------

_OLD_ID = "p1/birth_year"
_NEW_ID = "p7/birth_year"
_RECORDED_AT = "2026-01-02T03:04:05+00:00"
_KEY = "wilhelm gruneberg|birth_year|1895"
_STABLE_ID = "sfid-gruneWoltdamm-birth-1895"


def _record(
    fact_id: str = _OLD_ID,
    *,
    verdict: str = "correct",
    comment: str = "",
    person_id: str = "p1",
    fact_kind: str = "person",
    stable_key: str = _KEY,
    stable_fact_id: str = _STABLE_ID,
    recorded_at: str = _RECORDED_AT,
) -> dict:
    """One sidecar record in the on-disk shape the store writes."""
    record = {
        "schema_version": 2,
        "fact_id": fact_id,
        "verdict": verdict,
        "comment": comment,
        "person_id": person_id,
        "fact_kind": fact_kind,
        "recorded_at": recorded_at,
    }
    if stable_key:
        record["stable_key"] = stable_key
    if stable_fact_id:
        record["stable_fact_id"] = stable_fact_id
    return record


def _write_sidecar(path: Path, records: list[dict], *, raw_prefix: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        raw_prefix
        + "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf-8",
    )
    return path


def _tiered_resolver(
    stable_ids: dict[str, list[str]],
    keys: dict[str, list[str]],
    fact_ids: set[str],
):
    """The explorer's resolution order over plain synthetic maps.

    An identity naming more than one current fact is never used (INV-02);
    an identity naming none falls through to the next tier.  ``None`` means
    "resolves nowhere".
    """

    def resolve(record: dict) -> str | None:
        stored_stable_id = record.get("stable_fact_id") or ""
        if stored_stable_id:
            ids = stable_ids.get(stored_stable_id) or ()
            if len(ids) == 1:
                return ids[0]
        stored_fact_id = record.get("fact_id") or ""
        if stored_fact_id in fact_ids:
            return stored_fact_id
        stored_key = record.get("stable_key") or ""
        if stored_key:
            ids = keys.get(stored_key) or ()
            if len(ids) == 1:
                return ids[0]
        return None

    return resolve


def _shifted_export() -> object:
    """Cycle 2's identity maps: the same fact under a renumbered fact id."""
    return _tiered_resolver(
        stable_ids={_STABLE_ID: [_NEW_ID]},
        keys={_KEY: [_NEW_ID]},
        fact_ids={_NEW_ID},
    )


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


# ---------------------------------------------------------------------------
# Contract surface
# ---------------------------------------------------------------------------


def test_migratable_verdicts_are_the_live_judgments_plus_unsure() -> None:
    """``cleared`` (a tombstone) and ``missing`` (a recall digest) never
    migrate; ``unsure`` does, without joining the judged set."""
    assert MIGRATABLE_VERDICTS == frozenset({"correct", "incorrect", "unsure"})


def test_report_is_a_numbers_only_dataclass() -> None:
    report = VerdictMigrationReport(
        checked=4, appended=1, skipped=2, unmatched=1, dry_run=False
    )
    assert report.as_dict() == {
        "checked": 4,
        "appended": 1,
        "skipped": 2,
        "unmatched": 1,
        "dry_run": False,
    }
    line = report.summary_line()
    assert "checked=4" in line and "appended=1" in line
    assert "skipped=2" in line and "unmatched=1" in line
    assert "dry_run=false" in line


# ---------------------------------------------------------------------------
# Dry run
# ---------------------------------------------------------------------------


def test_dry_run_reports_the_would_append_count_and_writes_nothing(
    tmp_path: Path,
) -> None:
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [_record()])
    before = sidecar.read_bytes()

    report = migrate_verdicts(sidecar, _shifted_export(), dry_run=True)

    assert report.dry_run is True
    assert (report.checked, report.appended, report.skipped, report.unmatched) == (
        1,
        1,
        0,
        0,
    )
    assert sidecar.read_bytes() == before, "a dry run must not write a byte"


def test_dry_run_counts_match_the_apply_run(tmp_path: Path) -> None:
    """The dry-run report is the apply report: same numbers, no writes."""

    dry_sidecar = _write_sidecar(tmp_path / "dry" / "v.jsonl", [_record()])
    apply_sidecar = _write_sidecar(tmp_path / "apply" / "v.jsonl", [_record()])

    dry = migrate_verdicts(dry_sidecar, _shifted_export(), dry_run=True)
    applied = migrate_verdicts(apply_sidecar, _shifted_export())

    assert (dry.checked, dry.appended, dry.skipped, dry.unmatched) == (
        applied.checked,
        applied.appended,
        applied.skipped,
        applied.unmatched,
    )
    assert dry.dry_run is True and applied.dry_run is False


# ---------------------------------------------------------------------------
# Append-only and idempotent
# ---------------------------------------------------------------------------


def test_apply_appends_one_reanchored_line_and_keeps_the_original(
    tmp_path: Path,
) -> None:
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [_record(comment="seen twice")])
    before = sidecar.read_bytes()

    report = migrate_verdicts(VerdictStore(sidecar), _shifted_export())

    assert (report.appended, report.skipped, report.unmatched) == (1, 0, 0)
    after = sidecar.read_bytes()
    assert after.startswith(before), "existing bytes must be an untouched prefix"

    appended = json.loads(_lines(sidecar)[-1])
    assert appended["fact_id"] == _NEW_ID
    assert appended["verdict"] == "correct"
    assert appended["comment"] == "seen twice"
    assert appended["recorded_at"] == _RECORDED_AT, "provenance must survive"
    assert appended["stable_fact_id"] == _STABLE_ID
    assert appended["stable_key"] == _KEY
    assert appended["person_id"] == "p1"
    assert appended["fact_kind"] == "person"
    assert appended["schema_version"] == 2


def test_second_pass_appends_nothing_and_changes_no_byte(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [_record()])
    migrate_verdicts(sidecar, _shifted_export())
    after_first = sidecar.read_bytes()

    report = migrate_verdicts(sidecar, _shifted_export())

    assert report.checked == 2  # the stale source and the new binding
    assert report.appended == 0
    assert sidecar.read_bytes() == after_first


def test_third_pass_is_still_a_no_op(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [_record()])
    migrate_verdicts(sidecar, _shifted_export())
    migrate_verdicts(sidecar, _shifted_export())
    after_second = sidecar.read_bytes()

    report = migrate_verdicts(sidecar, _shifted_export())

    assert report.appended == 0
    assert sidecar.read_bytes() == after_second


def test_the_reanchored_record_resolves_to_itself(tmp_path: Path) -> None:
    """The appended record carries the identity that resolved it, so cycle 3
    re-resolves it onto its own id instead of re-migrating it."""
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [_record()])
    migrate_verdicts(sidecar, _shifted_export())

    resolver = _shifted_export()
    binding = VerdictStore(sidecar).load()[_NEW_ID]
    assert resolver(binding) == _NEW_ID


# ---------------------------------------------------------------------------
# What is and is not migrated
# ---------------------------------------------------------------------------


def test_record_already_under_its_resolved_id_is_skipped(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [_record(_NEW_ID)])
    before = sidecar.read_bytes()

    report = migrate_verdicts(sidecar, _shifted_export())

    assert (report.checked, report.appended, report.skipped) == (1, 0, 1)
    assert sidecar.read_bytes() == before


def test_unresolvable_record_is_unmatched_and_left_alone(tmp_path: Path) -> None:
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [_record(stable_fact_id="sfid-gone")])
    before = sidecar.read_bytes()

    report = migrate_verdicts(sidecar, lambda rec: None)

    assert (report.checked, report.appended, report.skipped, report.unmatched) == (
        1,
        0,
        0,
        1,
    )
    assert sidecar.read_bytes() == before


def test_cleared_tombstone_is_never_reanchored(tmp_path: Path) -> None:
    """Re-anchoring a tombstone would clear a *different* fact, so it stays
    on its original id and is counted skipped."""
    sidecar = _write_sidecar(
        tmp_path / "v.jsonl", [_record(verdict="cleared", comment="")]
    )
    before = sidecar.read_bytes()

    report = migrate_verdicts(sidecar, _shifted_export())

    assert (report.appended, report.skipped) == (0, 1)
    assert sidecar.read_bytes() == before


def test_recall_report_is_never_reanchored(tmp_path: Path) -> None:
    recall = {
        "schema_version": 2,
        "fact_id": "missing/0123456789ab",
        "verdict": "missing",
        "recall_kind": "fact",
        "person_id": "p1",
        "field": "death_year",
        "value": "1900",
        "comment": "",
        "fact_kind": "recall_fact",
        "recorded_at": _RECORDED_AT,
    }
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [recall])
    before = sidecar.read_bytes()

    report = migrate_verdicts(sidecar, _shifted_export())

    assert (report.appended, report.skipped) == (0, 1)
    assert sidecar.read_bytes() == before


def test_unsure_record_migrates_without_moving_the_judged_count(
    tmp_path: Path,
) -> None:
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [_record(verdict="unsure")])

    report = migrate_verdicts(sidecar, _shifted_export())

    assert report.appended == 1
    store = VerdictStore(sidecar)
    assert store.load()[_NEW_ID]["verdict"] == "unsure"
    assert store.resolved() == {}, "an unsure record is not a judgment"


def test_last_line_wins_is_the_record_that_migrates(tmp_path: Path) -> None:
    """``load()`` keeps the latest record per fact id; an earlier line for
    the same id must not produce a second append."""
    first = _record(comment="older", recorded_at="2026-01-01T00:00:00+00:00")
    latest = _record(comment="newer", recorded_at=_RECORDED_AT)
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [first, latest])

    report = migrate_verdicts(sidecar, _shifted_export())

    assert (report.checked, report.appended) == (1, 1)
    appended = json.loads(_lines(sidecar)[-1])
    assert appended["comment"] == "newer"


# ---------------------------------------------------------------------------
# Convergence guards
# ---------------------------------------------------------------------------


def test_newer_live_target_record_wins_over_the_stranded_source(
    tmp_path: Path,
) -> None:
    """An operator's fresher re-review must never be clobbered."""
    stranded = _record(recorded_at="2026-01-01T00:00:00+00:00")
    fresher = _record(
        _NEW_ID, comment="re-reviewed", recorded_at="2026-03-01T00:00:00+00:00"
    )
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [stranded, fresher])
    before = sidecar.read_bytes()

    report = migrate_verdicts(sidecar, _shifted_export())

    assert report.appended == 0
    assert sidecar.read_bytes() == before


def test_two_stranded_sources_for_one_target_append_only_the_newest(
    tmp_path: Path,
) -> None:
    older = _record(
        "p1/birth_year", comment="older", recorded_at="2026-01-01T00:00:00+00:00"
    )
    newer = _record(
        "p2/birth_year", comment="newer", recorded_at="2026-02-01T00:00:00+00:00"
    )
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [older, newer])

    report = migrate_verdicts(sidecar, _shifted_export())

    assert report.appended == 1
    assert report.skipped == 1, "the loser is reported, never silently dropped"
    appended = [json.loads(line) for line in _lines(sidecar)[2:]]
    assert [rec["fact_id"] for rec in appended] == [_NEW_ID]
    assert appended[0]["comment"] == "newer"


def test_recorded_at_tie_breaks_by_source_fact_id_ascending(
    tmp_path: Path,
) -> None:
    sidecar = _write_sidecar(
        tmp_path / "v.jsonl",
        [
            _record("p2/birth_year", comment="from p2"),
            _record("p1/birth_year", comment="from p1"),
        ],
    )

    report = migrate_verdicts(sidecar, _shifted_export())

    assert report.appended == 1
    appended = json.loads(_lines(sidecar)[-1])
    assert appended["comment"] == "from p1"


# ---------------------------------------------------------------------------
# Tiers, malformed lines and empty stores
# ---------------------------------------------------------------------------


def test_legacy_stable_key_is_the_fallback_when_the_stable_id_retired(
    tmp_path: Path,
) -> None:
    sidecar = _write_sidecar(
        tmp_path / "v.jsonl", [_record(stable_fact_id="sfid-retired")]
    )
    resolver = _tiered_resolver(
        stable_ids={_STABLE_ID: [_NEW_ID]},
        keys={_KEY: [_NEW_ID]},
        fact_ids={_NEW_ID},
    )

    report = migrate_verdicts(sidecar, resolver)

    assert report.appended == 1
    assert json.loads(_lines(sidecar)[-1])["fact_id"] == _NEW_ID


def test_ambiguous_stable_id_falls_through_to_an_unambiguous_key(
    tmp_path: Path,
) -> None:
    sidecar = _write_sidecar(tmp_path / "v.jsonl", [_record()])
    resolver = _tiered_resolver(
        stable_ids={_STABLE_ID: ["p7/birth_year", "p8/birth_year"]},
        keys={_KEY: [_NEW_ID]},
        fact_ids=set(),
    )

    report = migrate_verdicts(sidecar, resolver)

    assert report.appended == 1
    assert json.loads(_lines(sidecar)[-1])["fact_id"] == _NEW_ID


def test_malformed_and_fact_id_less_lines_are_preserved_on_append(
    tmp_path: Path,
) -> None:
    sidecar = _write_sidecar(
        tmp_path / "v.jsonl",
        [_record()],
        raw_prefix="NOT VALID JSON\n" + json.dumps({"verdict": "correct"}) + "\n",
    )
    before_lines = _lines(sidecar)

    report = migrate_verdicts(sidecar, _shifted_export())

    assert report.appended == 1
    after_lines = _lines(sidecar)
    assert after_lines[: len(before_lines)] == before_lines
    assert len(after_lines) == len(before_lines) + 1


def test_missing_sidecar_is_an_empty_pass(tmp_path: Path) -> None:
    report = migrate_verdicts(tmp_path / "absent.jsonl", _shifted_export())

    assert (report.checked, report.appended, report.skipped, report.unmatched) == (
        0,
        0,
        0,
        0,
    )
    assert not (tmp_path / "absent.jsonl").exists(), "an empty pass writes no file"


def test_accepts_a_path_or_a_store(tmp_path: Path) -> None:
    by_path = _write_sidecar(tmp_path / "a.jsonl", [_record()])
    by_store = _write_sidecar(tmp_path / "b.jsonl", [_record()])

    from_path = migrate_verdicts(by_path, _shifted_export())
    from_store = migrate_verdicts(
        VerdictStore(by_store), _shifted_export(), dry_run=True
    )

    assert from_path.appended == from_store.appended == 1


# ---------------------------------------------------------------------------
# INV-05: the report never echoes reviewer content
# ---------------------------------------------------------------------------


def test_summary_line_is_name_free(tmp_path: Path) -> None:
    sidecar = _write_sidecar(
        tmp_path / "v.jsonl",
        [_record(comment="Wilhelm Gruneberg born in Wittenberg")],
    )

    report = migrate_verdicts(sidecar, _shifted_export())

    rendered = report.summary_line() + json.dumps(report.as_dict())
    for real_word in ("Wilhelm", "Gruneberg", "Wittenberg"):
        assert real_word not in rendered


# ---------------------------------------------------------------------------
# M066/S03/T02: one shared resolution + append rule behind the pipeline hook
# and the four offline scripts
# ---------------------------------------------------------------------------

from odessa_tool import review_verdicts as core  # noqa: E402
from odessa_tool.review_verdicts import (  # noqa: E402
    FactIdentityIndex,
    append_verdict_records,
    fact_identity_index,
    resolve_identity_target,
)


def _facts(shift: int = 7) -> dict:
    """A tiny synthetic export: one person fact under a shiftable fact id."""
    new_id = f"p{shift}/birth_year"
    return {
        new_id: {
            "kind": "person",
            "entry": {
                "field": "birth_year", "value": "1895",
                "stable_fact_id": _STABLE_ID,
            },
            "owner": {"id": f"p{shift}", "primary_given": "Wilhelm",
                      "primary_surname": "Gruneberg"},
        }
    }


def _index_of(facts: dict) -> FactIdentityIndex:
    return fact_identity_index(facts)


def test_shared_identity_index_maps_both_tiers() -> None:
    index = _index_of(_facts())
    assert index.stable_fact_id == {_STABLE_ID: [_NEW_ID]}
    assert index.stable_key == {_KEY: [_NEW_ID]}
    # An empty identity is never keyed, so it can never match an empty field.
    assert index.ids_for("stable_key", "") == []
    assert index.ids_for("nonsense", _KEY) == []


def test_shared_resolution_prefers_the_stable_fact_id() -> None:
    facts = _facts()
    resolution = resolve_identity_target(_record(), facts_by_id=facts)
    assert resolution.reason == "resolved"
    assert resolution.fact_id == _NEW_ID
    assert resolution.target.matched_by == "stable_fact_id"
    assert resolution.target.fact is facts[_NEW_ID]


def test_shared_resolution_reports_unverifiable_gone_and_ambiguous() -> None:
    facts = _facts()

    # No stored identity for any consulted tier: the migration never
    # back-fills one from a shifted index.
    unverifiable = resolve_identity_target(
        _record(stable_key="", stable_fact_id=""),
        facts_by_id=facts,
        tiers=("stable_fact_id", "stable_key"),
    )
    assert unverifiable.reason == "unverifiable"
    assert unverifiable.fact_id is None

    # Every identity the record carries names nothing in this export.
    gone = resolve_identity_target(
        _record(stable_fact_id="sfid-gone", stable_key="gone|birth_year|1800"),
        facts_by_id=facts,
        tiers=("stable_fact_id", "stable_key"),
    )
    assert gone.reason == "gone"

    # Two current facts share one identity: never guessed (INV-02).
    ambiguous_facts = dict(facts)
    ambiguous_facts["p9/birth_year"] = dict(facts[_NEW_ID])
    ambiguous = resolve_identity_target(_record(), facts_by_id=ambiguous_facts)
    assert ambiguous.reason == "ambiguous"
    assert ambiguous.fact_id is None


def test_shared_resolution_falls_through_ambiguity_only_when_asked() -> None:
    """The explorer's read path falls through to the next identity; the
    offline scripts stop and report ``ambiguous`` (their documented rule)."""
    facts = dict(_facts())
    facts["p9/birth_year"] = dict(facts[_NEW_ID])  # duplicate stable id AND key
    record = _record()

    stopped = resolve_identity_target(
        record, facts_by_id=facts, stop_on_ambiguous=True
    )
    assert stopped.reason == "ambiguous"

    fell_through = resolve_identity_target(
        record, facts_by_id=facts, stop_on_ambiguous=False
    )
    assert fell_through.reason == "ambiguous"
    assert fell_through.fact_id is None


def test_shared_resolution_honours_a_selected_tier() -> None:
    """A caller that trusts only the legacy key never consults the stable id."""
    facts = _facts()
    only_key = resolve_identity_target(
        _record(), facts_by_id=facts, tiers=("stable_key",),
        stop_on_ambiguous=True,
    )
    # The record's key names the current fact, so the legacy tier resolves.
    assert only_key.fact_id == _NEW_ID and only_key.target.matched_by == "stable_key"

    # A record carrying only a stable id is unverifiable when only the key
    # tier is trusted (it stores no value for that tier).
    only_id = resolve_identity_target(
        _record(stable_key=""), facts_by_id=facts, tiers=("stable_key",),
    )
    assert only_id.reason == "unverifiable"


def test_append_verdict_records_is_the_one_append_path(tmp_path: Path) -> None:
    sidecar = tmp_path / "v.jsonl"
    store = VerdictStore(sidecar)

    assert append_verdict_records(store, []) == 0
    assert not sidecar.exists()
    assert append_verdict_records(store, [_record(fact_id="a"), _record(fact_id="b")]) == 2

    lines = _lines(sidecar)
    assert [json.loads(line)["fact_id"] for line in lines] == ["a", "b"]
    # The store's own write path is the same function.
    store.record(fact_id="c", verdict="correct", comment="", person_id="p1",
                 fact_kind="person")
    assert json.loads(_lines(sidecar)[-1])["fact_id"] == "c"


def test_the_four_scripts_share_the_one_resolution_and_append_rule() -> None:
    """Delegation is structural: each script imports the SAME core objects."""
    from scripts import (
        backfill_verdicts_from_snapshot as backfill,
        migrate_verdicts_carry_forward as carry_forward,
        migrate_verdicts_stable_key as stable_key,
        reanchor_verdicts_by_stable_id as reanchor,
    )

    for module in (carry_forward, reanchor, backfill):
        assert module.append_verdict_records is core.append_verdict_records
        assert module.resolve_identity_target is core.resolve_identity_target
        assert module.fact_identity_index is core.fact_identity_index
        # The map builders the script tests import are thin wrappers.
        assert (
            module.build_key_to_ids(_facts())
            == core.fact_identity_index(_facts()).stable_key
        )
    # The in-place key back-fill delegates its raw read path and its key
    # derivation to the same core.
    assert stable_key.VerdictStore is core.VerdictStore
    assert stable_key.stable_key_for_fact is core.stable_key_for_fact


# ---------------------------------------------------------------------------
# M066/S03/T02: the review export's hook + the --no-verdict-migration rollback
# ---------------------------------------------------------------------------

from odessa_tool import cli  # noqa: E402
from odessa_tool.graph import PersonGraph  # noqa: E402
from odessa_tool.models import FactSource  # noqa: E402
from odessa_tool.normalization import load_variant_table  # noqa: E402
from odessa_tool.review_verdicts import store_path_for_index  # noqa: E402

_DOC_URL = "https://example.invalid/sheet.txt"
_DOC_TEXT = "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim\n"


def _stubbed_crawl(config, logger, state=None, document_texts=None,
                   snippet_texts=None, inherited_document_urls=None):
    """A stubbed crawl with one cited document, so the review export has a
    real person + fact for the hook to resolve against."""
    graph = PersonGraph()
    person = graph.get_or_create_person(
        "Wilhelm", "Gruneberg", load_variant_table(), 0
    )
    graph.merge_person_attrs(
        person.id,
        birth_year="1895",
        birth_place="Waldheim",
        fact_sources={"birth_year": FactSource(_DOC_URL, "husband row")},
    )
    if document_texts is not None:
        document_texts[_DOC_URL] = _DOC_TEXT
    if snippet_texts is not None:
        snippet_texts[_DOC_URL] = _DOC_TEXT
    return graph


def _export_run(monkeypatch, tmp_path, *extra_args) -> int:
    monkeypatch.setattr(cli, "run_crawl", _stubbed_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)
    return cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes", *extra_args,
    ])


def _birth_fact(index_path: Path) -> dict:
    index = json.loads(index_path.read_text(encoding="utf-8"))
    return next(
        entry
        for person in index["people"]
        for entry in person.get("facts", [])
        if entry.get("field") == "birth_year"
    )


def _write_stranded(sidecar: Path, stable_fact_id: str, comment: str = "") -> None:
    """One cycle-1 record: the id it was written under no longer names the
    fact, but the exported content identity still does."""
    sidecar.write_text(
        json.dumps({
            "schema_version": 2,
            "fact_id": "cycle1/birth_year",
            "verdict": "correct",
            "comment": comment,
            "person_id": "P9",
            "fact_kind": "person",
            "recorded_at": "2026-01-02T03:04:05+00:00",
            "stable_fact_id": stable_fact_id,
        }, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def test_export_hook_reanchors_a_stranded_sidecar(
    tmp_path: Path, monkeypatch, capsys,
) -> None:
    """The pipeline keeps verdicts attached: after the export is written, a
    stranded record is appended under the fresh export's fact id -- and a
    second run appends nothing."""
    assert _export_run(monkeypatch, tmp_path) == 0
    index_path = tmp_path / "GruneWoltdamm_Wilhelm_review.json"
    birth = _birth_fact(index_path)
    sidecar = store_path_for_index(index_path)
    _write_stranded(sidecar, birth["stable_fact_id"])
    capsys.readouterr()

    assert _export_run(monkeypatch, tmp_path) == 0

    out = capsys.readouterr().out
    assert "review_verdicts: migration checked=1 appended=1" in out
    assert "unmatched=0" in out
    lines = _lines(sidecar)
    assert len(lines) == 2, "the migration appends exactly one record"
    assert lines[0].startswith('{"schema_version"'), "the source line is untouched"
    migrated = json.loads(lines[1])
    assert migrated["fact_id"] == birth["fact_id"]
    assert migrated["verdict"] == "correct"
    assert migrated["recorded_at"] == "2026-01-02T03:04:05+00:00"

    after_first = sidecar.read_text(encoding="utf-8")
    assert _export_run(monkeypatch, tmp_path) == 0
    out = capsys.readouterr().out
    assert "appended=0" in out
    assert sidecar.read_text(encoding="utf-8") == after_first


def test_no_verdict_migration_restores_the_pre_m066_behavior(
    tmp_path: Path, monkeypatch, capsys,
) -> None:
    """The rollback flag: the export is still written, the sidecar is not
    touched at all, and no migration line is logged."""
    assert _export_run(monkeypatch, tmp_path) == 0
    index_path = tmp_path / "GruneWoltdamm_Wilhelm_review.json"
    birth = _birth_fact(index_path)
    sidecar = store_path_for_index(index_path)
    _write_stranded(sidecar, birth["stable_fact_id"])
    before = sidecar.read_bytes()
    capsys.readouterr()

    assert _export_run(monkeypatch, tmp_path, "--no-verdict-migration") == 0

    captured = capsys.readouterr()
    assert "Wrote review index" in captured.out  # the export still ran
    assert "review_verdicts: migration" not in captured.out + captured.err
    assert sidecar.read_bytes() == before


def test_no_verdict_migration_is_on_by_default() -> None:
    assert cli.build_arg_parser().parse_args(["--given", "a", "--surname", "b"]).verdict_migration is True
    off = cli.build_arg_parser().parse_args(
        ["--given", "a", "--surname", "b", "--no-verdict-migration"]
    )
    assert off.verdict_migration is False


def test_the_rollback_flag_reaches_the_crawl_config(tmp_path: Path, monkeypatch) -> None:
    captured = {}

    def fake_run_crawl(config, logger, state=None, document_texts=None,
                       snippet_texts=None, inherited_document_urls=None):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)
    assert cli.main([
        "--given", "Karl", "--surname", "Stumpp",
        "--contact", "you@example.invalid", "--output-dir", str(tmp_path),
        "--formats", "csv", "--no-verdict-migration", "--yes",
    ]) == 0
    assert captured["config"].verdict_migration is False


# ---------------------------------------------------------------------------
# M066/S03/T02: each appending script's --apply writes through the ONE batch
# ---------------------------------------------------------------------------

_MIGRATION_INDEX = {
    "schema_version": 1,
    "documents_dir": "documents",
    "subject": {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
    "people": [
        {
            "id": "p1",
            "primary_given": "Wilhelm",
            "primary_surname": "Gruneberg",
            "facts": [{
                "fact_id": "p1/birth_year", "field": "birth_year", "value": "1895",
                "stable_fact_id": "sfid-p1/birth_year",
            }],
            "warnings": [],
        },
        {
            "id": "p2",
            "primary_given": "Anna",
            "primary_surname": "Brauer",
            "facts": [{
                "fact_id": "p2/birth_year", "field": "birth_year", "value": "1901",
                "stable_fact_id": "sfid-p2/birth_year",
            }],
            "warnings": [],
        },
    ],
    "relationships": [],
    "marriages": [],
    "documents": [],
}

_SNAPSHOT_INDEX = {
    "schema_version": 1,
    "documents_dir": "documents",
    "subject": {"primary_given": "Wilhelm", "primary_surname": "Gruneberg"},
    "people": [{
        "id": "old-p2",
        "primary_given": "Anna",
        "primary_surname": "Brauer",
        "stable_id": "sfid-p2",
        "facts": [{
            "fact_id": "old/p2-birth", "field": "birth_year", "value": "1901",
        }],
        "warnings": [],
    }],
    "relationships": [],
    "marriages": [],
    "documents": [],
}


def _migration_corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    """One synthetic corpus each script can act on.

    - ``p1/birth_year`` is stranded under ``cycle1`` but carries the stable
      fact id and the legacy key, so carry-forward and re-anchor both append.
    - ``old/p2-birth`` carries neither identity in the current index; only
      the snapshot knows the fact it named, so the backfill appends.
    """
    index_path = tmp_path / "m_review.json"
    index_path.write_text(json.dumps(_MIGRATION_INDEX), encoding="utf-8")
    snapshot_path = tmp_path / "snapshot_review.json"
    snapshot_path.write_text(json.dumps(_SNAPSHOT_INDEX), encoding="utf-8")
    sidecar = tmp_path / "m_review_verdicts.jsonl"
    sidecar.write_text(
        json.dumps({
            "schema_version": 2, "fact_id": "cycle1/p1-birth",
            "verdict": "correct", "comment": "",
            "person_id": "p1", "fact_kind": "person",
            "recorded_at": "2026-01-01T00:00:00+00:00",
            "stable_fact_id": "sfid-p1/birth_year",
            "stable_key": "wilhelm gruneberg|birth_year|1895",
        }) + "\n"
        + json.dumps({
            "schema_version": 2, "fact_id": "old/p2-birth",
            "verdict": "correct", "comment": "",
            "person_id": "old-p2", "fact_kind": "person",
            "recorded_at": "2026-01-01T00:00:00+00:00",
        }) + "\n",
        encoding="utf-8",
    )
    return sidecar, index_path, snapshot_path


def test_every_appending_script_applies_through_the_shared_batch(
    tmp_path: Path, monkeypatch,
) -> None:
    from scripts import (
        backfill_verdicts_from_snapshot as backfill,
        migrate_verdicts_carry_forward as carry_forward,
        reanchor_verdicts_by_stable_id as reanchor,
    )

    sidecar, index_path, snapshot_path = _migration_corpus(tmp_path)
    original = sidecar.read_text(encoding="utf-8")
    calls: dict[str, int] = {}

    for name, module in (
        ("carry_forward", carry_forward),
        ("reanchor", reanchor),
        ("backfill", backfill),
    ):
        real = core.append_verdict_records
        seen: list[int] = []

        def spy(store, records, _real=real, _seen=seen):
            records = list(records)
            _seen.append(len(records))
            return _real(store, records)

        sidecar.write_text(original, encoding="utf-8")
        monkeypatch.setattr(module, "append_verdict_records", spy)
        argv = ["--sidecar", str(sidecar), "--index", str(index_path), "--apply"]
        if module is backfill:
            argv += ["--snapshot", str(snapshot_path)]
        assert module.main(argv) == 0, name
        assert seen and seen[0] > 0, f"{name} did not append through the batch"
        calls[name] = seen[0]
        monkeypatch.undo()

    assert set(calls) == {"carry_forward", "reanchor", "backfill"}
    assert len(_lines(sidecar)) > 2


# ---------------------------------------------------------------------------
# M066/S03/T03: the repair contract on the command line, and the ledger entry
# ---------------------------------------------------------------------------

import importlib.util  # noqa: E402
import sys  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parent.parent
_OPEN_TASKS_PATH = _REPO_ROOT / "docs" / "open_tasks.md"
_SCANNER_PATH = _REPO_ROOT / "scripts" / "scan_personal_data.py"
_DOCS_HEADING = "Review-verdict migration on recrawl (M066/S03"


def _cli_corpus(tmp_path: Path) -> tuple[Path, Path]:
    """A real review index the explorer loads, plus one stranded record.

    ``_MIGRATION_INDEX`` is the schema-1 shape ``ReviewSession.load``
    validates; the sidecar's ``cycle1/p1-birth`` is resolvable only through
    the index's ``stable_fact_id``, exactly the shifted-export case.
    """
    index_path = tmp_path / "m_review.json"
    index_path.write_text(json.dumps(_MIGRATION_INDEX), encoding="utf-8")
    sidecar = store_path_for_index(index_path)
    sidecar.write_text(
        json.dumps({
            "schema_version": 2,
            "fact_id": "cycle1/p1-birth",
            "verdict": "correct",
            "comment": "",
            "person_id": "p1",
            "fact_kind": "person",
            "recorded_at": "2026-01-02T03:04:05+00:00",
            "stable_fact_id": "sfid-p1/birth_year",
        }) + "\n",
        encoding="utf-8",
    )
    return index_path, sidecar


def test_review_migrate_prints_the_dry_run_report_and_writes_nothing(
    tmp_path: Path, capsys,
) -> None:
    """The command line's default is the dry run the slice verification
    names: checked/appended/skipped/unmatched printed, source bytes intact."""
    index_path, sidecar = _cli_corpus(tmp_path)
    before = sidecar.read_bytes()

    assert cli.main(["review-migrate", "--index", str(index_path)]) == 0

    out = capsys.readouterr().out
    assert "review_verdicts: migration checked=1 appended=1 skipped=0 unmatched=0" in out
    assert "dry_run=true" in out
    assert sidecar.read_bytes() == before, "a dry run must leave the source bytes unchanged"


def test_review_migrate_apply_appends_then_converges(
    tmp_path: Path, capsys,
) -> None:
    """``--apply`` performs the one append; the next dry run reports zero, so
    the command is the operator's convergence check as well as the writer."""
    index_path, sidecar = _cli_corpus(tmp_path)
    before = _lines(sidecar)

    assert cli.main(
        ["review-migrate", "--index", str(index_path), "--apply"]
    ) == 0
    out = capsys.readouterr().out
    assert "appended=1" in out and "dry_run=false" in out
    after = _lines(sidecar)
    assert len(after) == len(before) + 1, "apply appends exactly one record"
    assert after[0] == before[0], "the source line is never rewritten"
    assert json.loads(after[1])["fact_id"] == "p1/birth_year"

    assert cli.main(["review-migrate", "--index", str(index_path)]) == 0
    out = capsys.readouterr().out
    assert "checked=2 appended=0" in out and "unmatched=0" in out


def test_review_migrate_reports_the_unmatched_residue(
    tmp_path: Path, capsys,
) -> None:
    """The residue rule from the ledger: an unresolvable record is counted
    ``unmatched`` and left exactly where it is, never guessed."""
    index_path, sidecar = _cli_corpus(tmp_path)
    orphan = {
        "schema_version": 2,
        "fact_id": "cycle1/gone",
        "verdict": "incorrect",
        "comment": "",
        "person_id": "p1",
        "fact_kind": "person",
        "recorded_at": "2026-01-02T03:04:05+00:00",
    }
    sidecar.write_text(
        "".join(existing + "\n" for existing in _lines(sidecar))
        + json.dumps(orphan) + "\n",
        encoding="utf-8",
    )
    orphan_line = _lines(sidecar)[-1]

    assert cli.main(
        ["review-migrate", "--index", str(index_path), "--apply"]
    ) == 0
    out = capsys.readouterr().out
    assert "appended=1" in out and "unmatched=1" in out
    after = _lines(sidecar)
    assert len(after) == 3, "one re-anchored append; the residue is not a write"
    assert after[1] == orphan_line, "the residue line stays in place, verbatim"
    assert json.loads(after[2])["fact_id"] == "p1/birth_year"


def test_review_migrate_refuses_apply_with_dry_run(tmp_path: Path, capsys) -> None:
    index_path, sidecar = _cli_corpus(tmp_path)
    before = sidecar.read_bytes()

    assert cli.main([
        "review-migrate", "--index", str(index_path), "--apply", "--dry-run",
    ]) == 2
    err = capsys.readouterr().err
    assert "--apply and --dry-run are mutually exclusive" in err
    assert sidecar.read_bytes() == before


def test_review_migrate_reports_a_bad_index_as_exit_2(tmp_path: Path, capsys) -> None:
    """A missing or corrupt index fails loudly with exit 2 and no traceback,
    the review-serve convention; no sidecar is written on the way out."""
    missing = tmp_path / "absent_review.json"
    assert cli.main(["review-migrate", "--index", str(missing)]) == 2
    err = capsys.readouterr().err
    assert "review-migrate: error:" in err
    assert "Traceback" not in err

    corrupt = tmp_path / "corrupt_review.json"
    corrupt.write_text("{not json", encoding="utf-8")
    assert cli.main(["review-migrate", "--index", str(corrupt)]) == 2
    assert "corrupt review index JSON" in capsys.readouterr().err


def test_review_migrate_needs_no_crawl_arguments(tmp_path: Path, capsys) -> None:
    """Like every review-* command it dispatches before the crawl-argument
    gate: no --given/--surname/--contact, no odessa_results dir, no prompt."""
    index_path, _sidecar = _cli_corpus(tmp_path)
    assert cli.main(["review-migrate", "--index", str(index_path)]) == 0
    assert not (tmp_path / "odessa_results").exists()


def test_review_migrate_honours_an_explicit_sidecar(tmp_path: Path, capsys) -> None:
    index_path, _default_sidecar = _cli_corpus(tmp_path)
    other = tmp_path / "elsewhere_verdicts.jsonl"
    other.write_text(
        json.dumps({
            "schema_version": 2, "fact_id": "p1/birth_year",
            "verdict": "unsure", "comment": "", "person_id": "p1",
            "fact_kind": "person", "recorded_at": "2026-01-02T03:04:05+00:00",
            "stable_fact_id": "sfid-p1/birth_year",
        }) + "\n",
        encoding="utf-8",
    )
    before = other.read_bytes()

    assert cli.main([
        "review-migrate", "--index", str(index_path), "--sidecar", str(other),
    ]) == 0
    out = capsys.readouterr().out
    assert "checked=1 appended=0 skipped=1" in out, (
        "a record already under its resolved id is skipped"
    )
    assert other.read_bytes() == before


def _open_tasks_section() -> str:
    """docs/open_tasks.md section 75, sliced to the next top-level ##.

    Raises (the intended failure) if the record is deleted or renamed, so
    the contract cannot silently disappear from the ledger.
    """
    text = _OPEN_TASKS_PATH.read_text(encoding="utf-8")
    lines = text.splitlines()
    start = next(
        (i for i, line in enumerate(lines)
         if line.startswith("## ") and _DOCS_HEADING in line),
        None,
    )
    assert start is not None, (
        f"docs/open_tasks.md lost its {_DOCS_HEADING!r} record -- the M066/S03 "
        "verdict migration repair contract is no longer documented"
    )
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
        len(lines),
    )
    return "\n".join(lines[start:end])


def test_ledger_records_the_verdict_migration_repair_contract() -> None:
    """The shell guard ``grep -q "verdict migration" docs/open_tasks.md`` and
    the operator-facing contract it stands for, in one place."""
    text = _OPEN_TASKS_PATH.read_text(encoding="utf-8")
    assert "verdict migration" in text, (
        "the slice's grep guard no longer matches: docs/open_tasks.md must "
        "carry the lower-case phrase 'verdict migration'"
    )
    section = " ".join(_open_tasks_section().split())
    for phrase in (
        "append-only",
        "idempotent",
        "checked=<n> appended=<n> skipped=<n> unmatched=<n>",
        "unmatched` -- **the unattachable residue",
        "never guessed",
        "odessa-tool review-migrate",
        "--apply",
        "dry run",
        "--no-verdict-migration",
        "Owed operator run",
        "MEM079",
        "grep -q \"verdict migration\" docs/open_tasks.md",
    ):
        assert phrase in section, (
            f"docs/open_tasks.md section 75 no longer states {phrase!r}; the "
            "migration's counts, residue rule or owed run is undocumented"
        )


def test_ledger_section_is_structurally_name_free() -> None:
    """The new record quotes ids and counts only (INV-05): no URL, no
    address, no name-shaped row."""
    section = _open_tasks_section()
    for marker in ("http://", "https://", "@"):
        assert marker not in section, (
            f"the verdict migration record must not carry {marker!r}"
        )
    spec = importlib.util.spec_from_file_location(
        "_m066_s03_docs_scan_personal_data", _SCANNER_PATH
    )
    assert spec is not None and spec.loader is not None
    scanner = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = scanner
    spec.loader.exec_module(scanner)
    assert scanner.extract_row_names(section) == []


def test_review_migrate_missing_sidecar_is_an_empty_pass(
    tmp_path: Path, capsys,
) -> None:
    """No sidecar means no reviewer judgments yet: checked=0, exit 0, and
    the command never creates the file it was asked to migrate."""
    index_path, sidecar = _cli_corpus(tmp_path)
    sidecar.unlink()

    assert cli.main(["review-migrate", "--index", str(index_path)]) == 0
    assert "checked=0 appended=0 skipped=0 unmatched=0" in capsys.readouterr().out
    assert not sidecar.exists()


def test_review_migrate_reports_an_unreadable_sidecar_as_exit_2(
    tmp_path: Path, capsys,
) -> None:
    """A sidecar path that cannot be read (here: a directory) fails the
    command with exit 2 and a name-free message, not a traceback."""
    index_path, _sidecar = _cli_corpus(tmp_path)
    blocked = tmp_path / "blocked_verdicts.jsonl"
    blocked.mkdir()

    assert cli.main([
        "review-migrate", "--index", str(index_path), "--sidecar", str(blocked),
    ]) == 2
    err = capsys.readouterr().err
    assert "review-migrate: error:" in err
    assert "Traceback" not in err
