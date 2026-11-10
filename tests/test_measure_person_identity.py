"""Offline battery for ``scripts/measure_person_identity.py`` (M048/S03 T03).

The census is the slice's measuring instrument: it must count name
collisions and residual identity collisions on a ``<base>_people.csv``
export, print a name-free report, and be deterministic (same CSV -> same
bytes; shuffled rows -> same counts).  These tests pin those promises
plus the failure paths.

INV-05: the fixture is synthetic only.  Every given name and surname is in
``scripts/scan_personal_data.py``'s ``SYNTHETIC_POOL`` (Anna, Johann,
Maria, Braun, Steinmark, Steynmark) and the places are committed
place-group spellings; no real person appears here.  The CSV is written
to ``tmp_path``, never to a tracked or gitignored project path.

The fixture is deliberately a census-shaped corpus, not an export-shaped
one, and its numbers are pinned below:

- nine rows, one of them unmatchable (no given name);
- three name keys, two of them colliding (five Anna/Braun rows, two
  Johann/Steinmark rows -- the latter also pins variant resolution);
- three residual identity collisions: two 1896/Sterbweideenstal rows that
  canonicalize together, two no-birth-data rows left for a human merge,
  and the two variant-spelled Johann rows;
- six person ids involved in a merge.
"""

from __future__ import annotations

import csv
import re

from scripts import measure_person_identity as census


# The real export's header plus the extra columns the census ignores, so
# the fixture also proves an export can be fed in unmodified.
_FIELDNAMES = (
    "id",
    "given_name",
    "surname",
    "other_given_names",
    "other_surnames",
    "father",
    "mother",
    "spouses",
    "sex",
    "birth_year",
    "birth_place",
    "death_year",
    "death_place",
    "depth_discovered",
    "notes",
    "sources",
)

# (id, given, surname, birth_year, birth_place, death_year, death_place)
_ROWS = (
    # Two mentions of one person: identical content stated two ways
    # ("1896" vs "12 Mar 1896", "Sterbweideenstal" vs "Sterbweideenstal").
    ("P1", "Anna", "Braun", "1896", "Sterbweideenstal", "", ""),
    ("P2", "Anna", "Braun", "12 Mar 1896", "Sterbweideenstal", "", ""),
    # Same name, different birth year: a distinct person (split).
    ("P3", "Anna", "Braun", "1899", "Sterbweideenstal", "", ""),
    # Two same-named people with no birth/death data: the residual
    # collision INV-02 deliberately leaves for a human merge.
    ("P4", "Anna", "Braun", "", "", "", ""),
    # Variant surname spellings resolve to one name key and one identity.
    ("P5", "Johann", "Steinmark", "1890", "Alt Arcis", "1950", ""),
    ("P6", "Johann", "Steynmark", "1890", "Alt Arcis", "1950", ""),
    # Unmatchable: no given name, so D-08 excludes it from every grouping.
    ("P7", "", "Braun", "1896", "Sterbweideenstal", "", ""),
    # A unique, undated person: one name key, one identity key.
    ("P8", "Maria", "Steinmark", "", "", "", ""),
    # Same name and no data as P4: one residual collision group of two.
    ("P9", "Anna", "Braun", "", "", "", ""),
)

_EXPECTED_COUNTS = {
    "people": 9,
    "unmatchable_people": 1,
    "distinct_name_keys": 3,
    "name_collisions": 2,
    "distinct_identity_keys": 5,
    "identity_collisions": 3,
    "merged_person_ids": 6,
    "matchable_people": 8,
}

_EXPECTED_REPORT = (
    "people: 9\n"
    "unmatchable_people: 1\n"
    "distinct_name_keys: 3\n"
    "name_collisions: 2\n"
    "name_collision_rate: 2/3\n"
    "distinct_identity_keys: 5\n"
    "identity_collisions: 3\n"
    "identity_collision_rate: 3/5\n"
    "merged_person_ids: 6\n"
    "merged_person_rate: 6/8\n"
)


def _write_people_csv(path, rows=_ROWS):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(_FIELDNAMES)
        for row in rows:
            person_id, given, surname, birth_year, birth_place, death_year, death_place = row
            writer.writerow(
                [
                    person_id,
                    given,
                    surname,
                    "",  # other_given_names
                    "",  # other_surnames
                    "",  # father
                    "",  # mother
                    "",  # spouses
                    "",  # sex
                    birth_year,
                    birth_place,
                    death_year,
                    death_place,
                    "0",  # depth_discovered
                    "",  # notes
                    "",  # sources
                ]
            )
    return path


def _census_of(path):
    with path.open("r", newline="", encoding="utf-8") as handle:
        return census.census(csv.DictReader(handle))


# ---------------------------------------------------------------------------
# The census counts
# ---------------------------------------------------------------------------


def test_census_counts_match_the_pinned_corpus(tmp_path):
    path = _write_people_csv(tmp_path / "corpus_people.csv")

    counts = _census_of(path)

    assert counts == _EXPECTED_COUNTS


def test_report_is_exactly_the_pinned_name_free_text(tmp_path, capsys):
    path = _write_people_csv(tmp_path / "corpus_people.csv")

    assert census.main([str(path)]) == 0

    captured = capsys.readouterr()
    assert captured.out == _EXPECTED_REPORT
    assert captured.err == ""


def test_report_contains_no_names_places_ids_or_paths(tmp_path, capsys):
    path = _write_people_csv(tmp_path / "corpus_people.csv")
    assert census.main([str(path)]) == 0

    out = capsys.readouterr().out
    for leaked in (
        "Anna",
        "Braun",
        "Johann",
        "Steinmark",
        "Steynmark",
        "Maria",
        "Sterbweideenstal",
        "Alt Arcis",
        "P1",
        "P9",
        str(tmp_path),
        "corpus_people.csv",
    ):
        assert leaked not in out, leaked
    # No timestamp-shaped token either.
    assert re.search(r"\d{4}-\d{2}-\d{2}", out) is None


# ---------------------------------------------------------------------------
# Determinism and order-independence
# ---------------------------------------------------------------------------


def test_two_runs_over_the_same_csv_are_byte_identical(tmp_path, capsys):
    path = _write_people_csv(tmp_path / "corpus_people.csv")

    assert census.main([str(path)]) == 0
    first = capsys.readouterr().out
    assert census.main([str(path)]) == 0
    second = capsys.readouterr().out

    assert first == second


def test_shuffled_rows_produce_the_same_counts(tmp_path):
    path = _write_people_csv(tmp_path / "corpus_people.csv")
    reversed_path = _write_people_csv(
        tmp_path / "corpus_people_reversed.csv", tuple(reversed(_ROWS))
    )

    assert _census_of(path) == _census_of(reversed_path)


# ---------------------------------------------------------------------------
# Boundary shapes the fixture pins
# ---------------------------------------------------------------------------


def test_variant_spellings_merge_into_one_identity(tmp_path):
    # P5/P6 differ only by the variant surname spelling; both the name-key
    # and the identity-key grouping fold them together.  Two of the six
    # merged person ids are this pair.
    counts = _census_of(_write_people_csv(tmp_path / "corpus_people.csv"))

    assert counts["distinct_name_keys"] == 3
    assert counts["merged_person_ids"] >= 2


def test_unmatchable_rows_are_excluded_from_name_keys(tmp_path):
    rows = (
        ("P1", "", "Braun", "1896", "Sterbweideenstal", "", ""),
        ("P2", "", "Braun", "1899", "Sterbweideenstal", "", ""),
        ("P3", "", "Braun", "", "", "", ""),
    )
    path = _write_people_csv(tmp_path / "surname_only_people.csv", rows)

    counts = _census_of(path)

    assert counts["people"] == 3
    assert counts["unmatchable_people"] == 3
    assert counts["matchable_people"] == 0
    assert counts["distinct_name_keys"] == 0
    assert counts["name_collisions"] == 0
    assert counts["distinct_identity_keys"] == 0
    assert counts["identity_collisions"] == 0
    assert counts["merged_person_ids"] == 0


# ---------------------------------------------------------------------------
# Failure paths (Q5/Q7): no partial or misleading report on bad input
# ---------------------------------------------------------------------------


def test_missing_file_exits_2_with_empty_stdout(tmp_path, capsys):
    missing = tmp_path / "absent_people.csv"

    assert census.main([str(missing)]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "not found" in captured.err


def test_missing_required_column_exits_2_with_empty_stdout(tmp_path, capsys):
    path = tmp_path / "truncated_people.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["id", "given_name", "surname", "birth_year"])
        writer.writerow(["P1", "Anna", "Braun", "1896"])

    assert census.main([str(path)]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "missing required columns" in captured.err
    assert "birth_place" in captured.err


def test_empty_file_exits_2_with_empty_stdout(tmp_path, capsys):
    path = tmp_path / "empty_people.csv"
    path.write_text("", encoding="utf-8")

    assert census.main([str(path)]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "missing required columns" in captured.err


def test_header_only_corpus_reports_zeroes_with_honest_rates(tmp_path, capsys):
    path = _write_people_csv(tmp_path / "no_people.csv", ())

    assert census.main([str(path)]) == 0

    out = capsys.readouterr().out
    assert "people: 0\n" in out
    assert "distinct_name_keys: 0\n" in out
    assert "name_collision_rate: 0/0\n" in out
    assert "distinct_identity_keys: 0\n" in out
    assert "identity_collision_rate: 0/0\n" in out
    assert "merged_person_rate: 0/0\n" in out


def test_short_row_with_none_cells_is_treated_as_not_stated(tmp_path):
    # A trailing-comma-short row makes csv.DictReader yield None for the
    # missing cells; that must read as "not stated", not crash.
    path = tmp_path / "short_row_people.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(census.REQUIRED_COLUMNS)
        writer.writerow(["P1", "Anna", "Braun"])  # birth/death columns omitted

    counts = _census_of(path)

    assert counts["people"] == 1
    assert counts["unmatchable_people"] == 0
    assert counts["distinct_identity_keys"] == 1


def test_blank_ids_do_not_collapse_two_people_into_one(tmp_path):
    # Two rows with identical content and no id must still count as two
    # distinct person ids (positional fallback), i.e. one merge of two.
    rows = (
        ("", "Anna", "Braun", "", "", "", ""),
        ("", "Anna", "Braun", "", "", "", ""),
    )
    path = _write_people_csv(tmp_path / "blank_ids_people.csv", rows)

    counts = _census_of(path)

    assert counts["people"] == 2
    assert counts["merged_person_ids"] == 2
    assert counts["identity_collisions"] == 1


def test_bom_prefixed_csv_is_read_normally(tmp_path, capsys):
    path = tmp_path / "bom_people.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(census.REQUIRED_COLUMNS)
        writer.writerow(["P1", "Anna", "Braun", "1896", "Sterbweideenstal", "", ""])

    assert census.main([str(path)]) == 0

    out = capsys.readouterr().out
    assert "people: 1\n" in out
