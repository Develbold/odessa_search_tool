"""Tests for the append-only CandidateStore (M055/S01/T02).

All names and places are synthetic (INV-05): the same Gruneberg/Brauer/
Steinmark pool used by tests/test_candidate_facts.py and
tests/test_review_verdicts.py, never a real family.

Every store lives under pytest's ``tmp_path`` -- the production path is a
gitignored results directory, so a test never writes into the repository.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from odessa_tool import candidate_facts
from odessa_tool.candidate_facts import (
    CANDIDATE_STATUSES,
    CANDIDATE_STORE_SCHEMA_VERSION,
    CandidateFact,
    CandidateStatus,
    CandidateStore,
    candidate_stable_id,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SUBJECT = "Wilhelm Gruneberg"
_RELATIVE = "Anna Brauer"
_URL = "https://example.invalid/docs/spouse-0001"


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


def lines_of(store: CandidateStore) -> list[str]:
    return store.path.read_text(encoding="utf-8").splitlines()


def records_of(store: CandidateStore) -> list[dict]:
    return [json.loads(line) for line in lines_of(store)]


# ---------------------------------------------------------------------------
# Missing / empty store
# ---------------------------------------------------------------------------


def test_missing_file_is_an_empty_store(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    assert not store.path.exists()
    assert store.load() == {}
    assert store.status_of("0" * 40) == CandidateStatus.PENDING.value
    # Reading must not create the file, and must not raise.
    assert not store.path.exists()


def test_empty_file_is_an_empty_store(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    store.path.write_text("", encoding="utf-8")
    assert store.load() == {}


def test_blank_lines_are_skipped_silently(tmp_path: Path, capsys) -> None:
    store = store_at(tmp_path)
    candidate = make_candidate()
    store.record_candidate(candidate)
    store.path.write_text("\n\n" + store.path.read_text(encoding="utf-8") + "\n")
    store.load()
    assert capsys.readouterr().err == ""


def test_status_of_absent_candidate_is_pending(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    assert store.status_of("f" * 40) == "pending"


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------


def test_record_candidate_writes_one_pending_record(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate = make_candidate()
    entry = store.record_candidate(candidate)

    assert entry["candidate_id"] == candidate_stable_id(candidate)
    assert entry["status"] == "pending"
    assert entry["schema_version"] == CANDIDATE_STORE_SCHEMA_VERSION
    assert entry["recorded_at"]

    assert len(lines_of(store)) == 1
    assert records_of(store)[0] == entry


def test_record_carries_every_candidate_field(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    entry = store.record_candidate(make_candidate())
    assert entry["format"] == "SPOUSE"
    assert entry["kind"] == "spouse"
    assert entry["role"] == "husband"
    assert entry["subject_name"] == _SUBJECT
    assert entry["relative_name"] == _RELATIVE
    assert entry["document_url"] == _URL
    assert entry["row_index"] == 3
    assert entry["evidence_snippet"] == "Wilhelm Gruneberg | Anna Brauer | Koblenz"
    assert entry["subject_birth_year"] == 1895
    assert entry["subject_birth_place"] == "Koblenz"
    assert entry["relative_birth_year"] == 1898
    assert entry["relative_birth_place"] == "Koblenz"
    # Marriage fields are present-but-None for a spouse candidate: the shape
    # is stable so a consumer never has to branch on kind.
    assert entry["marriage_year"] is None
    assert entry["marriage_place"] is None


def test_load_is_keyed_by_candidate_stable_id(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate = make_candidate()
    store.record_candidate(candidate)
    records = store.load()
    assert list(records) == [candidate_stable_id(candidate)]
    assert records[candidate_stable_id(candidate)]["subject_name"] == _SUBJECT


def test_multiple_candidates_load_independently(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    first = store.record_candidate(make_candidate())
    second = store.record_candidate(make_candidate(relative_name="Anna Steinmark"))
    store.set_status(first["candidate_id"], "accepted")

    records = store.load()
    assert set(records) == {first["candidate_id"], second["candidate_id"]}
    assert records[first["candidate_id"]]["status"] == "accepted"
    assert records[second["candidate_id"]]["status"] == "pending"


def test_record_rejects_a_non_candidate(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    with pytest.raises(TypeError, match="CandidateFact"):
        store.record_candidate({"kind": "spouse"})  # type: ignore[arg-type]
    assert not store.path.exists()


# ---------------------------------------------------------------------------
# Append-only + last-line-wins
# ---------------------------------------------------------------------------


def test_status_change_appends_rather_than_rewriting(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.set_status(candidate_id, "accepted")

    records = records_of(store)
    assert len(records) == 2
    assert records[0]["status"] == "pending"
    assert records[1]["status"] == "accepted"
    # Same candidate content on both lines: only the decision moved.
    assert records[0]["subject_name"] == records[1]["subject_name"]
    assert records[1]["candidate_id"] == candidate_id
    assert records[1]["recorded_at"] >= records[0]["recorded_at"]


def test_last_line_wins(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.set_status(candidate_id, "accepted")
    store.set_status(candidate_id, "rejected")

    assert store.status_of(candidate_id) == "rejected"
    assert store.load()[candidate_id]["status"] == "rejected"
    assert len(lines_of(store)) == 3


def test_rejected_status_is_persisted(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.set_status(candidate_id, "rejected")
    assert store.status_of(candidate_id) == "rejected"


def test_set_status_accepts_the_enum_member(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.set_status(candidate_id, CandidateStatus.ACCEPTED)
    assert store.status_of(candidate_id) == "accepted"
    # The persisted value is the plain vocabulary string, not a repr.
    assert records_of(store)[-1]["status"] == "accepted"
    assert type(records_of(store)[-1]["status"]) is str


# ---------------------------------------------------------------------------
# Durability across store instances (a re-open / a later process)
# ---------------------------------------------------------------------------


def test_status_survives_reopening_the_same_path(tmp_path: Path) -> None:
    path = tmp_path / "candidates.jsonl"
    candidate = make_candidate()
    first_run = CandidateStore(path)
    candidate_id = first_run.record_candidate(candidate)["candidate_id"]
    first_run.set_status(candidate_id, "accepted")

    second_run = CandidateStore(path)
    assert second_run.status_of(candidate_id) == "accepted"
    assert second_run.load()[candidate_id]["subject_name"] == _SUBJECT


def test_re_record_carries_the_current_status_forward(tmp_path: Path) -> None:
    """The M048 durability problem: a re-crawl re-derives the same
    candidate and must not reset a reviewer's decision to pending."""
    store = store_at(tmp_path)
    candidate = make_candidate()
    candidate_id = store.record_candidate(candidate)["candidate_id"]
    store.set_status(candidate_id, "accepted")

    again = store.record_candidate(make_candidate())

    assert again["candidate_id"] == candidate_id
    assert again["status"] == "accepted"
    assert store.status_of(candidate_id) == "accepted"
    assert len(lines_of(store)) == 3
    # Idempotent state: one logical candidate, status unchanged.
    assert list(store.load()) == [candidate_id]


def test_re_record_after_re_crawl_renumbering_keeps_the_decision(
    tmp_path: Path,
) -> None:
    """A re-crawl renumbers row handles and re-reads the same text: the
    provenance fields move, the identity and the decision do not."""
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.set_status(candidate_id, "rejected")

    renumbered = make_candidate(row_index=41, evidence_snippet="other raw line")
    again = store.record_candidate(renumbered)

    assert again["candidate_id"] == candidate_id
    assert again["row_index"] == 41
    assert again["evidence_snippet"] == "other raw line"
    assert store.status_of(candidate_id) == "rejected"


# ---------------------------------------------------------------------------
# Status vocabulary validation (fail-closed, before any append)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_status",
    [
        pytest.param("maybe", id="unknown"),
        pytest.param("", id="empty"),
        pytest.param("Accepted", id="wrong-case"),
        pytest.param(" accepted ", id="padded"),
    ],
)
def test_invalid_status_raises_and_leaves_the_file_untouched(
    tmp_path: Path, bad_status: str
) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    before = store.path.read_bytes()

    with pytest.raises(ValueError, match="Invalid candidate status"):
        store.set_status(candidate_id, bad_status)

    assert store.path.read_bytes() == before
    assert store.status_of(candidate_id) == "pending"


def test_invalid_status_on_a_fresh_store_creates_no_file(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    with pytest.raises(ValueError):
        store.set_status("a" * 40, "approved")
    assert not store.path.exists()


def test_status_vocabulary_is_validated_against_the_shared_set() -> None:
    """Pin the guard to the vocabulary, not to a hard-coded literal."""
    assert CandidateStatus.PENDING.value in CANDIDATE_STATUSES
    assert "maybe" not in CANDIDATE_STATUSES


def test_unknown_candidate_id_is_rejected(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    store.record_candidate(make_candidate())
    before = store.path.read_bytes()

    with pytest.raises(ValueError, match="Unknown candidate_id"):
        store.set_status("b" * 40, "accepted")

    assert store.path.read_bytes() == before
    assert store.status_of("b" * 40) == "pending"


# ---------------------------------------------------------------------------
# Malformed lines (INV-05: warn about the position, never the content)
# ---------------------------------------------------------------------------


def test_malformed_line_is_skipped_with_a_warning(tmp_path: Path, capsys) -> None:
    store = store_at(tmp_path)
    store.record_candidate(make_candidate())
    store.path.write_text(
        store.path.read_text(encoding="utf-8") + "{not json\n", encoding="utf-8"
    )

    records = store.load()
    err = capsys.readouterr().err

    assert len(records) == 1
    assert "malformed" in err.lower()
    # Names the line number and the store path ...
    assert " 2 " in err.replace(",", " ") or "line 2" in err
    assert str(store.path) in err


def test_malformed_warning_does_not_echo_line_content(
    tmp_path: Path, capsys
) -> None:
    store = store_at(tmp_path)
    secret = "GruneWoltdamm_SHOULD_NOT_BE_ECHOED"
    store.path.write_text("{" + secret + "\n", encoding="utf-8")

    assert store.load() == {}
    err = capsys.readouterr().err
    assert secret not in err
    assert "1" in err


def test_record_without_candidate_id_is_skipped(tmp_path: Path, capsys) -> None:
    store = store_at(tmp_path)
    store.path.write_text(json.dumps({"status": "pending"}) + "\n", encoding="utf-8")

    assert store.load() == {}
    err = capsys.readouterr().err
    assert "candidate_id" in err
    assert str(store.path) in err


def test_record_with_an_unknown_status_is_skipped(tmp_path: Path, capsys) -> None:
    """Fail closed: a status outside the vocabulary is not a decision, so
    the record is unreadable rather than silently 'pending'."""
    store = store_at(tmp_path)
    store.path.write_text(
        json.dumps({"candidate_id": "c" * 40, "status": "approved"}) + "\n",
        encoding="utf-8",
    )

    assert store.load() == {}
    assert store.status_of("c" * 40) == "pending"
    assert "unknown status" in capsys.readouterr().err


def test_non_object_json_line_is_skipped(tmp_path: Path, capsys) -> None:
    store = store_at(tmp_path)
    store.path.write_text("[1, 2, 3]\n", encoding="utf-8")

    assert store.load() == {}
    assert "non-object" in capsys.readouterr().err


def test_a_good_line_after_a_bad_one_still_loads(tmp_path: Path, capsys) -> None:
    store = store_at(tmp_path)
    store.path.write_text("garbage\n", encoding="utf-8")
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]

    records = store.load()
    assert list(records) == [candidate_id]
    assert "malformed" in capsys.readouterr().err.lower()


# ---------------------------------------------------------------------------
# One physical line per write (the JSONL invariant)
# ---------------------------------------------------------------------------


def test_multiline_evidence_snippet_stays_one_physical_line(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    store.record_candidate(
        make_candidate(evidence_snippet="Wilhelm Gruneberg | Anna Brauer\nKoblenz\n")
    )
    assert len(lines_of(store)) == 1
    assert records_of(store)[0]["evidence_snippet"].count("\n") == 2


def test_non_ascii_is_written_literally(tmp_path: Path) -> None:
    """ensure_ascii=False keeps the file readable for a human reviewer."""
    store = store_at(tmp_path)
    store.record_candidate(make_candidate(evidence_snippet="Koblenz – Nord"))
    raw = store.path.read_text(encoding="utf-8")
    assert "Koblenz – Nord" in raw
    assert "\\u2013" not in raw


def test_every_write_ends_with_exactly_one_newline(tmp_path: Path) -> None:
    store = store_at(tmp_path)
    candidate_id = store.record_candidate(make_candidate())["candidate_id"]
    store.set_status(candidate_id, "accepted")
    raw = store.path.read_text(encoding="utf-8")
    assert raw.endswith("\n")
    assert not raw.endswith("\n\n")
    assert raw.count("\n") == 2


# ---------------------------------------------------------------------------
# Threat surface (Q3) and filesystem failure path (Q5)
# ---------------------------------------------------------------------------

_NETWORK_MODULES = frozenset(
    {"socket", "ssl", "http", "urllib", "urllib3", "requests", "httpx", "ftplib"}
)


def test_module_imports_no_client_network_module() -> None:
    """The store holds real family data; it must never open an outbound
    connection, so the module may not import a network client at all."""
    tree = ast.parse(Path(candidate_facts.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert not (imported & _NETWORK_MODULES), sorted(imported & _NETWORK_MODULES)


def test_missing_parent_directory_fails_loudly(tmp_path: Path) -> None:
    """A bad store path must raise, never silently write elsewhere: the
    caller owns the (gitignored) results directory."""
    store = CandidateStore(tmp_path / "nope" / "candidates.jsonl")
    with pytest.raises(FileNotFoundError):
        store.record_candidate(make_candidate())
    assert not (tmp_path / "nope").exists()
