"""Store -> API -> re-crawl round trip for the candidate review surface.

M055/S01/T03 pins the demo of the slice: a synthetic candidate recorded in
the append-only :class:`CandidateStore`, read back through the read-only
``projection()`` API contract, and re-derived by a simulated second crawl
with an unchanged stable id and a preserved accept/reject status.

All names and places are synthetic (INV-05): the same Gruneberg/Brauer/
Steinmark pool as ``tests/test_candidate_facts.py`` and
``tests/test_candidate_store.py``.  Every store lives under ``tmp_path`` --
the production path is a gitignored results directory.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from odessa_tool.candidate_facts import (
    CANDIDATE_STATUSES,
    CandidateFact,
    CandidateStore,
    candidate_stable_id,
    candidate_to_dict,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SUBJECT = "Wilhelm Gruneberg"
_RELATIVE = "Anna Brauer"
_URL = "https://example.invalid/docs/spouse-0001"

#: The documented projection contract, in order (module docstring).
_CONTRACT_KEYS = [
    "candidate_id",
    "format",
    "kind",
    "role",
    "subject_name",
    "relative_name",
    "document_url",
    "row_index",
    "evidence_snippet",
    "subject_birth_year",
    "subject_birth_place",
    "relative_birth_year",
    "relative_birth_place",
    "marriage_year",
    "marriage_place",
    "status",
    "recorded_at",
]


def make_candidate(**overrides) -> CandidateFact:
    """A well-formed synthetic SPOUSE candidate with per-test overrides."""
    fields = dict(
        format="SPOUSE",
        kind="spouse",
        role="husband",
        subject_name=_SUBJECT,
        relative_name=_RELATIVE,
        document_url=_URL,
        row_index=3,
        evidence_snippet="Wilhelm Gruneberg | Anna Brauer | Koblenz",
        subject_birth_year=1895,
        subject_birth_place="Koblenz",
        relative_birth_year=1898,
        relative_birth_place="Koblenz",
    )
    fields.update(overrides)
    return CandidateFact(**fields)


def store_at(tmp_path: Path, name: str = "candidates.jsonl") -> CandidateStore:
    return CandidateStore(tmp_path / name)


# ---------------------------------------------------------------------------
# The round trip: store -> API
# ---------------------------------------------------------------------------


def test_accepted_candidate_projects_with_its_status(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate = make_candidate()
    candidate_id = store.record_candidate(candidate)["candidate_id"]
    store.set_status(candidate_id, "accepted")

    rows = store.projection()

    assert len(rows) == 1
    row = rows[0]
    assert row["candidate_id"] == candidate_id
    assert row["status"] == "accepted"
    assert row["subject_name"] == _SUBJECT
    assert row["relative_name"] == _RELATIVE


def test_projection_matches_the_documented_contract_shape(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate = make_candidate()
    store.record_candidate(candidate)

    row = store.projection()[0]

    # Exact key set and order: a consumer may rely on both.
    assert list(row) == _CONTRACT_KEYS
    # Every candidate field is the serialized candidate itself, verbatim.
    for field, value in candidate_to_dict(candidate).items():
        assert row[field] == value
    # ... plus the store's own fields.
    assert row["candidate_id"] == candidate_stable_id(candidate)
    assert row["status"] in CANDIDATE_STATUSES
    assert row["recorded_at"]


def test_projection_is_json_serializable(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.set_status(candidate_id, "accepted")

    payload = json.dumps(store.projection(), ensure_ascii=False)

    assert json.loads(payload) == store.projection()


def test_rejected_candidate_projects_with_its_status(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    rejected_id = store.record_candidate(make_candidate())["candidate_id"]
    pending_id = store.record_candidate(
        make_candidate(relative_name="Anna Steinmark")
    )["candidate_id"]
    store.set_status(rejected_id, "rejected")

    by_id = {row["candidate_id"]: row for row in store.projection()}

    assert by_id[rejected_id]["status"] == "rejected"
    assert by_id[pending_id]["status"] == "pending"


def test_projection_reflects_a_later_decision(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    assert store.projection()[0]["status"] == "pending"

    store.set_status(candidate_id, "accepted")
    assert store.projection()[0]["status"] == "accepted"

    store.set_status(candidate_id, "rejected")
    assert store.projection()[0]["status"] == "rejected"


# ---------------------------------------------------------------------------
# The re-crawl leg: same content, new run, same id and same decision
# ---------------------------------------------------------------------------


def test_identical_candidate_rebuilt_by_a_re_crawl_keeps_id_and_status(
    tmp_path: Path,
) -> None:
    """The slice demo: a second crawl re-derives the candidate from scratch
    (a *new* object, renumbered row, re-read raw line) and lands on the
    same stable id with the reviewer's decision still attached."""
    store = store_at(tmp_path)
    first_crawl = make_candidate()
    candidate_id = store.record_candidate(first_crawl)["candidate_id"]
    store.set_status(candidate_id, "accepted")

    # A later crawl re-reads the same document: P<n> handles and row order
    # moved, so provenance differs while identity does not.
    second_crawl = make_candidate(
        row_index=41,
        evidence_snippet="Wilhelm Gruneberg | Anna Brauer | Koblenz (re-read)",
    )

    assert candidate_stable_id(second_crawl) == candidate_id
    assert store.status_of(candidate_stable_id(second_crawl)) == "accepted"

    # Recording it again is the re-crawl's normal path: the decision stays.
    again = store.record_candidate(second_crawl)
    assert again["candidate_id"] == candidate_id
    assert again["status"] == "accepted"

    rows = store.projection()
    assert len(rows) == 1
    assert rows[0]["candidate_id"] == candidate_id
    assert rows[0]["status"] == "accepted"
    # Provenance moved forward; identity and decision did not.
    assert rows[0]["row_index"] == 41
    assert "(re-read)" in rows[0]["evidence_snippet"]


def test_re_crawl_reapplies_a_rejection_across_store_instances(
    tmp_path: Path,
) -> None:
    """A rejection survives a process boundary: the projection served by a
    fresh ``CandidateStore`` on the same path still reports it."""
    path = tmp_path / "candidates.jsonl"
    store = CandidateStore(path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.set_status(candidate_id, "rejected")

    reopened = CandidateStore(path)
    reopened.record_candidate(make_candidate(row_index=0, evidence_snippet="re-read"))

    rows = reopened.projection()
    assert [row["status"] for row in rows] == ["rejected"]


def test_marriage_candidate_round_trips_regardless_of_endpoint_order(
    tmp_path: Path,
) -> None:
    """A marriage re-derived with the spouses the other way round is the
    same candidate, so it keeps the same id and the same decision."""

    def marriage(
        subject: tuple[str, int], relative: tuple[str, int], row: int
    ) -> CandidateFact:
        return CandidateFact(
            format="Sterbhagen",
            kind="marriage",
            role="spouse",
            subject_name=subject[0],
            relative_name=relative[0],
            document_url="https://example.invalid/docs/marriage-0001",
            row_index=row,
            evidence_snippet="synthetic marriage row",
            subject_birth_year=subject[1],
            relative_birth_year=relative[1],
        )

    store = store_at(tmp_path)
    first = marriage((_SUBJECT, 1895), (_RELATIVE, 1898), 2)
    candidate_id = store.record_candidate(first)["candidate_id"]
    store.set_status(candidate_id, "accepted")

    swapped = marriage((_RELATIVE, 1898), (_SUBJECT, 1895), 9)
    assert candidate_stable_id(swapped) == candidate_id
    assert store.record_candidate(swapped)["status"] == "accepted"
    assert len(store.projection()) == 1


# ---------------------------------------------------------------------------
# Deterministic order
# ---------------------------------------------------------------------------


def test_projection_is_sorted_by_candidate_id(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    for relative in ("Anna Brauer", "Anna Steinmark", "Lydia Gruneberg"):
        store.record_candidate(make_candidate(relative_name=relative))

    ids = [row["candidate_id"] for row in store.projection()]

    assert len(ids) == 3
    assert ids == sorted(ids)


def test_projection_order_is_independent_of_record_order(tmp_path: Path) -> None:
    relatives = ("Anna Brauer", "Anna Steinmark", "Lydia Gruneberg")
    forward = store_at(tmp_path, "forward.jsonl")
    backward = store_at(tmp_path, "backward.jsonl")

    for relative in relatives:
        forward.record_candidate(make_candidate(relative_name=relative))
    for relative in reversed(relatives):
        backward.record_candidate(make_candidate(relative_name=relative))

    def without_timestamps(rows: list[dict]) -> list[dict]:
        # recorded_at is each write's wall clock, not identity or content.
        return [{k: v for k, v in row.items() if k != "recorded_at"} for row in rows]

    assert without_timestamps(forward.projection()) == without_timestamps(
        backward.projection()
    )
    assert [row["candidate_id"] for row in forward.projection()] == [
        row["candidate_id"] for row in backward.projection()
    ]


def test_projection_handles_a_few_hundred_candidates(tmp_path: Path) -> None:
    """Q6: the store's unit is one review export (hundreds of candidates);
    projection loads it whole and sorts once, matching ``VerdictStore``."""
    store = store_at(tmp_path)
    for index in range(300):
        store.record_candidate(make_candidate(relative_name=f"Anna Brauer {index}"))

    rows = store.projection()

    assert len(rows) == 300
    ids = [row["candidate_id"] for row in rows]
    assert ids == sorted(ids)
    assert len(set(ids)) == 300


# ---------------------------------------------------------------------------
# Read-only: projecting writes nothing (Q3 / threat surface)
# ---------------------------------------------------------------------------


def test_projection_makes_no_disk_writes(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.set_status(candidate_id, "accepted")

    before_bytes = store.path.read_bytes()
    before_mtime = store.path.stat().st_mtime_ns
    before_entries = sorted(p.name for p in tmp_path.iterdir())

    store.projection()
    store.projection()

    assert store.path.read_bytes() == before_bytes
    assert store.path.stat().st_mtime_ns == before_mtime
    assert sorted(p.name for p in tmp_path.iterdir()) == before_entries


def test_projection_does_not_append_to_the_history(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.set_status(candidate_id, "accepted")
    lines_before = len(store.path.read_text(encoding="utf-8").splitlines())

    store.projection()

    assert len(store.path.read_text(encoding="utf-8").splitlines()) == lines_before


def test_projection_of_a_missing_store_is_empty_and_creates_nothing(
    tmp_path: Path,
) -> None:
    store = CandidateStore(tmp_path / "does" / "not" / "exist.jsonl")

    assert store.projection() == []
    assert not (tmp_path / "does").exists()


def test_projection_of_an_empty_file_is_empty(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    store.path.write_text("", encoding="utf-8")
    assert store.projection() == []


# ---------------------------------------------------------------------------
# Failure modes (Q5) and negative tests (Q7)
# ---------------------------------------------------------------------------


def test_corrupt_line_does_not_break_the_projection(
    tmp_path: Path, capsys
) -> None:
    """A corrupt store degrades to the good records, never a crash; the
    warning names the position and never the content (INV-05)."""
    store = store_at(tmp_path)
    secret = "GruneWoltdamm_SHOULD_NOT_BE_ECHOED"
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.path.write_text(
        store.path.read_text(encoding="utf-8") + "{" + secret + "\n",
        encoding="utf-8",
    )

    rows = store.projection()
    err = capsys.readouterr().err

    assert [row["candidate_id"] for row in rows] == [candidate_id]
    assert secret not in err
    assert str(store.path) in err
    assert "2" in err


def test_record_with_an_unknown_status_is_excluded_from_the_projection(
    tmp_path: Path, capsys
) -> None:
    """Fail closed: a status outside the vocabulary is not a decision, so
    the record is not served to the review page as if it were one."""
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.path.write_text(
        store.path.read_text(encoding="utf-8")
        + json.dumps({"candidate_id": candidate_id, "status": "approved"})
        + "\n",
        encoding="utf-8",
    )

    assert [row["status"] for row in store.projection()] == ["pending"]
    assert "unknown status" in capsys.readouterr().err


def test_projection_does_not_expose_the_schema_version(tmp_path: Path) -> None:
    """The record's internal ``schema_version`` is storage detail, not part
    of the API contract the explorer serialises."""
    store = store_at(tmp_path)
    store.record_candidate(make_candidate())

    row = store.projection()[0]

    assert "schema_version" not in row
    assert set(row) == set(_CONTRACT_KEYS)


def test_projection_never_invents_missing_values(tmp_path: Path) -> None:
    """A stored record that lacks an optional field projects it as ``None``
    -- the documented 'not read' value -- never as a fabricated string."""
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    record = store.load()[candidate_id]
    del record["marriage_place"]
    store.path.write_text(json.dumps(record) + "\n", encoding="utf-8")

    row = store.projection()[0]

    assert row["marriage_place"] is None
    assert row["subject_name"] == _SUBJECT


def test_projection_is_read_only_on_a_store_that_cannot_be_written(
    tmp_path: Path,
) -> None:
    """Q5: a read-only store file is still projectable -- the API never
    needs write access, so a locked-down results directory works."""
    store = store_at(tmp_path)
    store.record_candidate(make_candidate())
    store.path.chmod(0o444)

    try:
        assert len(store.projection()) == 1
    finally:
        store.path.chmod(0o644)


@pytest.mark.parametrize("status", sorted(CANDIDATE_STATUSES))
def test_every_vocabulary_status_projects_as_itself(
    tmp_path: Path, status: str
) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    if status != "pending":
        store.set_status(candidate_id, status)

    assert store.projection()[0]["status"] == status
