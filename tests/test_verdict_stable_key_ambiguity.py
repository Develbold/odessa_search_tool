"""Two export facts can share one verdict stable key, and the gate must say so.

``review_verdicts.stable_key_for_fact`` keys a fact on its owner's DISPLAY
NAME (for a relationship, the sorted name pair) plus the field and value --
no birth data, no stable person id, no parentage. So every parent-child edge
between any two people sharing those names collapses onto one key.

The gate resolves a verdict through ``stable_key -> fact`` built by
last-write-wins over the export's fact map, so when two facts collide the
winner depends on export iteration order and a verdict recorded against one
edge is judged against another. This battery pins the *census* that makes
that visible; it deliberately does NOT change which fact wins, because
refusing to resolve a colliding key would turn found facts into
``correct_lost`` and red the floor gate on an ambiguity the operator has not
been shown yet (docs/open_tasks.md section 120).

INV-05: the census carries counts, fact kinds and field names only -- never
a name, a value or the key itself, because the key embeds the display names.
"""

from __future__ import annotations

from types import SimpleNamespace

from odessa_tool.review_verdicts import stable_key_for_fact
from scripts import verdict_ground_truth_gate as gate


def _fact(fact_id, kind, owner_name, field, value, owner_b=None):
    """A duck-typed export fact of the shape stable_key_for_fact reads."""
    owner = {"name": owner_name}
    if owner_b is not None:
        owner = {"person_name": owner_name, "person_b_name": owner_b}
    return SimpleNamespace(
        fact_id=fact_id,
        kind=kind,
        entry={"field": field, "value": value, "type": field},
        owner=owner,
    )


def _export(facts):
    return SimpleNamespace(facts_by_id={f.fact_id: f for f in facts})


class TestStableKeyCollisionIsReal:
    def test_two_relationship_facts_between_same_named_people_share_one_key(self):
        """The premise: the key carries names and the edge type, nothing that
        distinguishes two different same-named pairs."""
        a = _fact("f1", "relationship", "Georg Quellenfeld", "parent-child", "",
                  owner_b="Maria Dornbrunn")
        b = _fact("f2", "relationship", "Georg Quellenfeld", "parent-child", "",
                  owner_b="Maria Dornbrunn")
        assert stable_key_for_fact(a) == stable_key_for_fact(b)
        assert stable_key_for_fact(a), "the fixture must produce a real key"


class TestAmbiguityCensus:
    def test_a_collision_is_counted(self):
        export = _export([
            _fact("f1", "relationship", "Georg Quellenfeld", "parent-child", "",
                  owner_b="Maria Dornbrunn"),
            _fact("f2", "relationship", "Georg Quellenfeld", "parent-child", "",
                  owner_b="Maria Dornbrunn"),
            _fact("f3", "person", "Wilhelm Ahornbeck", "birth_year", "1877"),
        ])
        by_key, census = gate.census_stable_key_ambiguity(export)
        assert len(by_key) == 2, "three facts, two distinct keys"
        assert census["ambiguous_keys"] == 1
        assert census["ambiguous_facts"] == 2

    def test_no_collision_censuses_clean(self):
        export = _export([
            _fact("f1", "person", "Georg Quellenfeld", "birth_year", "1875"),
            _fact("f2", "person", "Wilhelm Ahornbeck", "birth_year", "1877"),
        ])
        by_key, census = gate.census_stable_key_ambiguity(export)
        assert len(by_key) == 2
        assert census["ambiguous_keys"] == 0
        assert census["ambiguous_facts"] == 0
        assert census["details"] == []

    def test_the_census_names_nobody(self):
        """INV-05: the key embeds display names, so neither it nor any name
        may appear in the census -- only counts, kinds and field names."""
        export = _export([
            _fact("f1", "relationship", "Georg Quellenfeld", "parent-child", "",
                  owner_b="Maria Dornbrunn"),
            _fact("f2", "relationship", "Georg Quellenfeld", "parent-child", "",
                  owner_b="Maria Dornbrunn"),
        ])
        _by_key, census = gate.census_stable_key_ambiguity(export)
        blob = repr(census)
        for leaked in ("Georg", "Quellenfeld", "Maria", "Dornbrunn"):
            assert leaked not in blob, f"{leaked!r} leaked into the census"
        assert census["details"], "a collision must be auditable"
        for record in census["details"]:
            assert set(record) == {"kind", "field", "facts"}
            assert record["kind"] == "relationship"
            assert record["field"] == "parent-child"
            assert record["facts"] == 2

    def test_last_write_still_wins_so_resolution_is_unchanged(self):
        """The census reports; it must not change which fact the gate
        resolves, or a found fact becomes a loss and the floor gate reds."""
        first = _fact("f1", "relationship", "Georg Quellenfeld", "parent-child", "",
                      owner_b="Maria Dornbrunn")
        second = _fact("f2", "relationship", "Georg Quellenfeld", "parent-child", "",
                       owner_b="Maria Dornbrunn")
        by_key, _census = gate.census_stable_key_ambiguity(_export([first, second]))
        key = stable_key_for_fact(first)
        assert by_key[key] is second, "last write must still win"

    def test_a_warning_collision_is_labelled_with_the_keys_field(self):
        """A warning entry carries ``text``, not ``field``; the key uses the
        literal field ``warning``, and so must the census label."""
        warnings = [
            SimpleNamespace(
                fact_id=f"w{i}", kind="warning",
                entry={"text": "same warning"}, owner={"name": "Georg Quellenfeld"},
            )
            for i in range(2)
        ]
        _by_key, census = gate.census_stable_key_ambiguity(_export(warnings))
        assert census["details"] == [{"kind": "warning", "field": "warning", "facts": 2}]

    def test_three_facts_on_one_key_are_all_counted(self):
        export = _export([
            _fact(f"f{i}", "relationship", "Georg Quellenfeld", "sibling", "",
                  owner_b="Maria Dornbrunn")
            for i in range(3)
        ])
        _by_key, census = gate.census_stable_key_ambiguity(export)
        assert census["ambiguous_keys"] == 1
        assert census["ambiguous_facts"] == 3
        assert census["details"][0]["facts"] == 3


class TestGateResultCarriesTheCensus:
    def test_gate_result_has_the_ambiguity_fields(self):
        result = gate.GateResult()
        assert result.ambiguous_keys == 0
        assert result.ambiguous_facts == 0
        assert result.ambiguities == []

    def test_counts_payload_does_not_grow(self):
        """``as_counts`` is pinned against the golden baseline; the ambiguity
        census must live outside it."""
        counts = gate.GateResult().as_counts()
        for forbidden in ("ambiguous_keys", "ambiguous_facts", "ambiguities"):
            assert forbidden not in counts


class TestConsoleReporting:
    def test_a_clean_result_prints_no_ambiguity_line(self):
        text = gate.format_report_text(gate.GateResult())
        assert "ambiguous-stable-keys" not in text

    def test_an_ambiguous_result_reports_counts_and_kinds(self):
        result = gate.GateResult()
        result.ambiguous_keys = 2
        result.ambiguous_facts = 5
        result.ambiguities = [
            {"kind": "relationship", "field": "parent-child", "facts": 3},
            {"kind": "relationship", "field": "sibling", "facts": 2},
        ]
        text = gate.format_report_text(result)
        assert "ambiguous-stable-keys=2" in text
        assert "ambiguous-facts=5" in text
        assert "relationship/parent-child=1" in text
        assert "relationship/sibling=1" in text

    def test_the_console_line_names_nobody(self):
        result = gate.GateResult()
        result.ambiguous_keys = 1
        result.ambiguous_facts = 2
        result.ambiguities = [
            {"kind": "relationship", "field": "parent-child", "facts": 2},
        ]
        text = gate.format_report_text(result)
        for leaked in ("Georg", "Quellenfeld", "Maria", "Dornbrunn"):
            assert leaked not in text

    def test_breakdown_of_an_empty_census(self):
        assert gate.format_ambiguity_breakdown(gate.GateResult()) == "none"
