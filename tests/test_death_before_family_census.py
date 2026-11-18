"""Tests for the death-before-family census counter (M060/S06/T01).

``scripts/report_identity_defects.py`` gains counter 11:
``death_before_family_reattachment`` -- a person with a stated death year
whose recorded family still lives more than a year past it, with exactly one
positively identified same-named adult the family would move to.

Every refusal reason gets a fixture that triggers it and a healthy twin that
must not, so a zero count is explained rather than silent. Fixtures are
synthetic-pool names only (INV-05), and the default report and the opt-in
listing are both checked name-free.
"""

from __future__ import annotations

import csv
import importlib.util
import re
import sys
from pathlib import Path

_SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent / "scripts" / "report_identity_defects.py"
)

_PEOPLE_COLUMNS = [
    "id", "stable_id", "given_name", "surname", "other_given_names", "other_surnames",
    "father", "mother", "spouses", "sex", "birth_year", "birth_place",
    "death_year", "death_place", "depth_discovered", "notes", "sources",
]
_RELATIONSHIP_COLUMNS = [
    "person_a_id", "person_a_name", "relation_type", "person_b_id",
    "person_b_name", "confidence", "pattern", "document_url", "evidence_snippet",
]


def _load_script():
    """Import the script by path (its module-level dataclasses need the entry
    in ``sys.modules`` before execution)."""
    spec = importlib.util.spec_from_file_location("report_identity_defects", _SCRIPT_PATH)
    assert spec is not None, "report_identity_defects.py must stay importable"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _person(person_id, given, surname, birth_year="", death_year="", birth_place=""):
    return {
        "id": person_id,
        "stable_id": f"stable-{person_id}",
        "given_name": given,
        "surname": surname,
        "birth_year": birth_year,
        "birth_place": birth_place,
        "death_year": death_year,
    }


def _edge(person_a, rel_type, person_b, evidence="synthetic row"):
    return {
        "person_a_id": person_a,
        "person_a_name": "",
        "relation_type": rel_type,
        "person_b_id": person_b,
        "person_b_name": "",
        "evidence_snippet": evidence,
    }


def _marriage(person_a, person_b, year):
    return {"person_a": person_a, "person_b": person_b, "marriage_year": year}


def _counter(output: str, key: str) -> str:
    match = re.search(rf"^{re.escape(key)}: (.*)$", output, re.MULTILINE)
    assert match is not None, f"report has no {key!r} line; output was:\n{output}"
    return match.group(1)


# ---------------------------------------------------------------------------
# The positive shape: a death-correct infant holding an adult family
# ---------------------------------------------------------------------------


def _infant_and_adult():
    """One infant (birth and death 1848) holding a marriage recorded 27 years
    after that death, one same-named adult (no death) recorded as the spouse
    of the same marriage partner, and the couple's child."""
    people = [
        _person("P1", "Anna", "Keller", "22 Feb 1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller", "1848"),
        _person("P3", "Otto", "Brenner", "1846"),
        _person("P4", "Marta", "Keller", "1878"),
    ]
    relationships = [_edge("P1", "parent-child", "P4")]
    marriages = [_marriage("P1", "P3", "16 Aug 1875"), _marriage("P2", "P3", "19 Jun 1875")]
    return people, relationships, marriages


def test_infant_family_moves_to_the_same_named_adult():
    mod = _load_script()
    people, relationships, marriages = _infant_and_adult()
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.death_before_family_reattachment == 1
    assert result.death_before_family_pairs == (("P1", "P2"),)
    output = mod.format_report(result)
    assert _counter(output, "death_before_family_reattachment") == "1"


def test_a_healthy_family_counts_nothing_and_refuses_nothing():
    """The negative twin of the positive shape: the same people, with the
    death AFTER every family event. Nothing counts, and no refusal is
    invented for a family the counter never had to judge."""
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1820", "1890"),
        _person("P2", "Anna", "Keller", "1820"),
        _person("P3", "Otto", "Brenner", "1818"),
        _person("P4", "Marta", "Keller", "1878"),
    ]
    relationships = [_edge("P1", "parent-child", "P4")]
    marriages = [_marriage("P1", "P3", "1875")]
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.death_before_family_reattachment == 0
    assert result.death_before_family_refusals == {}


def test_a_person_without_a_death_year_is_never_inspected():
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1820"),
        _person("P2", "Anna", "Keller", "1820"),
        _person("P3", "Otto", "Brenner", "1818"),
    ]
    marriages = [_marriage("P1", "P3", "1875")]
    result = mod.census(people, [], marriage_records=marriages)
    assert result.death_before_family_reattachment == 0
    assert result.death_before_family_refusals == {}


# ---------------------------------------------------------------------------
# Refusal 1: no_adult_identity
# ---------------------------------------------------------------------------


def test_no_adult_identity_when_the_only_same_named_identity_is_dead_too():
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1848", "14 Aug 1848"),
        # The same-named alternative dies before the late marriage: it
        # cannot be the adult the family belongs to.
        _person("P2", "Anna", "Keller", "1848", "1850"),
        _person("P3", "Otto", "Brenner", "1846"),
    ]
    marriages = [_marriage("P1", "P3", "16 Aug 1875")]
    result = mod.census(people, [], marriage_records=marriages)
    assert result.death_before_family_reattachment == 0
    # P2 has its own death year and no family, so that second refusal is the
    # honest one for P2; the assertion is about P1's reason being present.
    assert result.death_before_family_refusals[mod.REFUSE_NO_ADULT_IDENTITY] == 1
    assert _counter(
        mod.format_report(result), "death_before_family_reattachment_refusals",
    ).startswith("no_adult_identity=1")


def test_no_adult_identity_when_the_single_alternative_is_not_corroborated():
    """One admissible adult exists, but nothing ties it to this family: the
    engine's own rule is that a bare name match is never enough (INV-02)."""
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "22 Feb 1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller"),
        _person("P3", "Otto", "Brenner", "1846"),
    ]
    marriages = [_marriage("P1", "P3", "16 Aug 1875")]
    result = mod.census(people, [], marriage_records=marriages)
    assert result.death_before_family_reattachment == 0
    assert result.death_before_family_refusals == {mod.REFUSE_NO_ADULT_IDENTITY: 1}


# ---------------------------------------------------------------------------
# Refusal 2: multiple_candidates
# ---------------------------------------------------------------------------


def test_multiple_candidates_when_two_adults_state_the_same_birth_data():
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "22 Feb 1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller", "22 Feb 1848"),
        _person("P5", "Anna", "Keller", "22 Feb 1848"),
    ]
    marriages = [_marriage("P1", "P3", "16 Aug 1875")]
    result = mod.census(people, [], marriage_records=marriages)
    assert result.death_before_family_reattachment == 0
    assert result.death_before_family_refusals == {mod.REFUSE_MULTIPLE_CANDIDATES: 1}


def test_one_corroborated_adult_wins_over_other_same_named_identities():
    """The negative twin: several same-named adults, but exactly one is
    recorded as the marriage partner's spouse, so the count is unambiguous."""
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller", "1848"),
        _person("P5", "Anna", "Keller", "1848"),
        _person("P3", "Otto", "Brenner", "1846"),
    ]
    marriages = [_marriage("P1", "P3", "1875"), _marriage("P2", "P3", "1875")]
    result = mod.census(people, [], marriage_records=marriages)
    assert result.death_before_family_reattachment == 1
    assert result.death_before_family_pairs == (("P1", "P2"),)
    assert mod.REFUSE_MULTIPLE_CANDIDATES not in result.death_before_family_refusals


# ---------------------------------------------------------------------------
# Refusal 3: ambiguous_spouse
# ---------------------------------------------------------------------------


def test_ambiguous_spouse_when_two_adults_are_recorded_as_the_same_partner():
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller", "1848"),
        _person("P5", "Anna", "Keller", "1849"),
        _person("P3", "Otto", "Brenner", "1846"),
    ]
    marriages = [
        _marriage("P1", "P3", "16 Aug 1875"),
        _marriage("P2", "P3", "19 Jun 1875"),
        _marriage("P5", "P3", "1876"),
    ]
    result = mod.census(people, [], marriage_records=marriages)
    assert result.death_before_family_reattachment == 0
    assert result.death_before_family_refusals == {mod.REFUSE_AMBIGUOUS_SPOUSE: 1}


def test_exactly_one_recorded_spouse_is_not_ambiguous():
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller", "1848"),
        _person("P3", "Otto", "Brenner", "1846"),
    ]
    marriages = [_marriage("P1", "P3", "1875"), _marriage("P2", "P3", "1875")]
    result = mod.census(people, [], marriage_records=marriages)
    assert result.death_before_family_reattachment == 1
    assert mod.REFUSE_AMBIGUOUS_SPOUSE not in result.death_before_family_refusals


# ---------------------------------------------------------------------------
# Refusal 4: direct_edge
# ---------------------------------------------------------------------------


def test_direct_edge_when_the_only_adult_is_already_joined_to_the_person():
    """A same-named identity already linked by an edge is one family in the
    export, not a reattachment -- nothing would move."""
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller"),
        _person("P3", "Otto", "Brenner", "1846"),
    ]
    relationships = [_edge("P1", "sibling", "P2")]
    marriages = [_marriage("P1", "P3", "1875")]
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.death_before_family_reattachment == 0
    assert result.death_before_family_refusals == {mod.REFUSE_DIRECT_EDGE: 1}


def test_an_unlinked_adult_is_not_a_direct_edge():
    mod = _load_script()
    people, relationships, marriages = _infant_and_adult()
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.death_before_family_reattachment == 1
    assert mod.REFUSE_DIRECT_EDGE not in result.death_before_family_refusals


# ---------------------------------------------------------------------------
# Refusal 5: missing_event_date
# ---------------------------------------------------------------------------


def test_missing_event_date_when_family_rows_carry_no_year():
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller"),
        _person("P3", "Otto", "Brenner", "1846"),
        _person("P4", "Marta", "Keller"),
    ]
    relationships = [_edge("P1", "parent-child", "P4")]
    marriages = [_marriage("P1", "P3", "")]
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.death_before_family_reattachment == 0
    assert result.death_before_family_refusals == {mod.REFUSE_MISSING_EVENT_DATE: 1}


def test_a_dated_child_birth_is_enough_to_judge_the_family():
    """The negative twin: the marriage is undated but the child's birth is
    dated, so the counter can still see the family living past the death."""
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller", "1848"),
        _person("P4", "Marta", "Keller", "1878"),
    ]
    relationships = [_edge("P1", "parent-child", "P4")]
    marriages = [_marriage("P1", "P2", "")]
    result = mod.census(people, relationships, marriage_records=marriages)
    assert result.death_before_family_reattachment == 1
    assert result.death_before_family_pairs == (("P1", "P2"),)
    assert mod.REFUSE_MISSING_EVENT_DATE not in result.death_before_family_refusals


# ---------------------------------------------------------------------------
# Refusal 6: no_family_edges
# ---------------------------------------------------------------------------


def test_no_family_edges_when_the_dead_person_has_no_family_at_all():
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller"),
    ]
    result = mod.census(people, [])
    assert result.death_before_family_reattachment == 0
    assert result.death_before_family_refusals == {mod.REFUSE_NO_FAMILY_EDGES: 1}


def test_a_person_with_a_family_edge_is_never_no_family_edges():
    mod = _load_script()
    people, relationships, marriages = _infant_and_adult()
    result = mod.census(people, relationships, marriage_records=marriages)
    assert mod.REFUSE_NO_FAMILY_EDGES not in result.death_before_family_refusals


# ---------------------------------------------------------------------------
# Child-edge-only detection (no review index: the CSV export has no
# marriage-year column, so a marriage-only family cannot be judged)
# ---------------------------------------------------------------------------


def test_child_birth_alone_can_identify_the_adult():
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller", "1848"),
        _person("P4", "Marta", "Keller", "1878"),
    ]
    # The adult is recorded as the child's parent in the source's own rows.
    relationships = [
        _edge("P1", "parent-child", "P4"),
        _edge("P2", "parent-child", "P4"),
    ]
    result = mod.census(people, relationships)
    assert result.death_before_family_reattachment == 1
    assert result.death_before_family_pairs == (("P1", "P2"),)


def test_without_marriage_records_a_marriage_only_family_is_undated():
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Keller", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Keller", "1848"),
        _person("P3", "Otto", "Brenner", "1846"),
    ]
    result = mod.census(people, [], marriage_records=[])
    # No marriage record and no child edge: the family is invisible, and the
    # refusal says so instead of silently printing a clean zero.
    assert result.death_before_family_reattachment == 0
    assert result.death_before_family_refusals == {mod.REFUSE_NO_FAMILY_EDGES: 1}


# ---------------------------------------------------------------------------
# The one documented widening: the umlaut spelling
# ---------------------------------------------------------------------------


def test_the_two_spellings_of_one_umlaut_surname_are_one_family():
    """One surname written with and without the umlaut's ``e`` names one
    family. The census reads the two spellings together so the shape is
    visible, while the engine's own variant table stays the explicit link an
    identity merge needs."""
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Huegeldorf", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Hugeldorf", "1848"),
        _person("P3", "Otto", "Brenner", "1846"),
    ]
    marriages = [_marriage("P1", "P3", "1875"), _marriage("P2", "P3", "1875")]
    result = mod.census(people, [], marriage_records=marriages)
    assert result.death_before_family_reattachment == 1
    assert result.death_before_family_pairs == (("P1", "P2"),)


def test_a_different_surname_is_not_widened_into_the_group():
    mod = _load_script()
    people = [
        _person("P1", "Anna", "Huegeldorf", "1848", "14 Aug 1848"),
        _person("P2", "Anna", "Quirlbach", "1848"),
        _person("P3", "Otto", "Brenner", "1846"),
    ]
    marriages = [_marriage("P1", "P3", "1875"), _marriage("P2", "P3", "1875")]
    result = mod.census(people, [], marriage_records=marriages)
    assert result.death_before_family_reattachment == 0
    assert result.death_before_family_refusals == {mod.REFUSE_NO_ADULT_IDENTITY: 1}


# ---------------------------------------------------------------------------
# Determinism and name-freedom over the new surface
# ---------------------------------------------------------------------------


def _write_export(tmp_path: Path, people, relationships, marriages) -> tuple[Path, Path, Path]:
    people_path = tmp_path / "fixture_people.csv"
    relationships_path = tmp_path / "fixture_relationships.csv"
    review_path = tmp_path / "fixture_review.json"
    with people_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=_PEOPLE_COLUMNS)
        writer.writeheader()
        for row in people:
            writer.writerow({column: row.get(column, "") for column in _PEOPLE_COLUMNS})
    with relationships_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=_RELATIONSHIP_COLUMNS)
        writer.writeheader()
        for row in relationships:
            writer.writerow({column: row.get(column, "") for column in _RELATIONSHIP_COLUMNS})
    import json

    review_path.write_text(
        json.dumps({
            "people": [
                {"id": row["id"], "facts": [], "warnings": []} for row in people
            ],
            "marriages": [
                {
                    "person_a": marriage["person_a"],
                    "person_b": marriage["person_b"],
                    "facts": [{
                        "field": "marriage_year",
                        "value": marriage["marriage_year"],
                        "evidence_text": f"{marriage['person_a']} x {marriage['person_b']}",
                    }],
                }
                for marriage in marriages
            ],
        }),
        encoding="utf-8",
    )
    return people_path, relationships_path, review_path


def test_two_runs_over_the_index_print_byte_identical_text(tmp_path, capsys):
    mod = _load_script()
    people, relationships, marriages = _infant_and_adult()
    people_path, relationships_path, review_path = _write_export(
        tmp_path, people, relationships, marriages,
    )
    argv = [
        "--people", str(people_path),
        "--relationships", str(relationships_path),
        "--review-index", str(review_path),
        "--list-contamination-candidates",
    ]
    assert mod.main(argv) == 0
    first = capsys.readouterr().out
    assert mod.main(argv) == 0
    second = capsys.readouterr().out
    assert first == second, "the death-before-family census is not deterministic"
    assert _counter(first, "death_before_family_reattachment") == "1"


def test_report_and_listing_never_print_a_name(tmp_path, capsys):
    mod = _load_script()
    people, relationships, marriages = _infant_and_adult()
    people_path, relationships_path, review_path = _write_export(
        tmp_path, people, relationships, marriages,
    )
    assert mod.main([
        "--people", str(people_path),
        "--relationships", str(relationships_path),
        "--review-index", str(review_path),
        "--list-contamination-candidates",
    ]) == 0
    output = capsys.readouterr().out
    for leaked in (
        "Anna", "Keller", "Otto", "Brenner", "Marta", str(tmp_path),
    ):
        assert leaked not in output, f"INV-05: the census leaked {leaked!r}"
    listing = output.split("contamination candidates -- ids only", 1)[1]
    assert "reattach P1~stable-P1 -> P2~stable-P2" in listing


def test_the_counter_is_part_of_the_default_name_free_report():
    mod = _load_script()
    people, relationships, marriages = _infant_and_adult()
    output = mod.format_report(
        mod.census(people, relationships, marriage_records=marriages)
    )
    assert "death_before_family_reattachment: 1" in output
    assert "Anna" not in output and "Keller" not in output


def test_the_new_counter_never_opens_a_socket(tmp_path, monkeypatch, capsys):
    import socket

    def _poison(*_args, **_kwargs):
        raise AssertionError("the census must never open a socket")

    for name in ("socket", "create_connection", "socketpair", "create_server"):
        monkeypatch.setattr(socket, name, _poison)

    mod = _load_script()
    people, relationships, marriages = _infant_and_adult()
    people_path, relationships_path, review_path = _write_export(
        tmp_path, people, relationships, marriages,
    )
    assert mod.main([
        "--people", str(people_path),
        "--relationships", str(relationships_path),
        "--review-index", str(review_path),
    ]) == 0
    capsys.readouterr()
