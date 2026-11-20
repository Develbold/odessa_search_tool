"""Tests for odessa_tool/candidate_facts.py (M055/S01/T01).

All names and places are synthetic (INV-05): the Gruneberg/Brauer/Steinmark
pool already used by tests/test_review_verdicts.py is reused; no real family
data is introduced.
"""

from __future__ import annotations

import ast
import hashlib
from dataclasses import FrozenInstanceError
from enum import Enum
from pathlib import Path

import pytest

from odessa_tool import candidate_facts
from odessa_tool.candidate_facts import (
    CANDIDATE_KINDS,
    CANDIDATE_STATUSES,
    CandidateFact,
    CandidateKind,
    CandidateStatus,
    candidate_stable_id,
    candidate_to_dict,
)

# ---------------------------------------------------------------------------
# Synthetic candidate builders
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


def make_marriage(**overrides) -> CandidateFact:
    """A marriage candidate with a direction-free role."""
    fields = dict(
        format="MARR",
        kind="marriage",
        role="spouse",
        subject_name=_SUBJECT,
        relative_name=_RELATIVE,
        document_url=_URL,
        row_index=7,
        evidence_snippet="MARR | Wilhelm Gruneberg | Anna Brauer",
        subject_birth_year=1895,
        subject_birth_place="Koblenz",
        relative_birth_year=1898,
        relative_birth_place="Koblenz",
        marriage_year=1920,
        marriage_place="Koblenz",
    )
    fields.update(overrides)
    return CandidateFact(**fields)


# ---------------------------------------------------------------------------
# Vocabulary
# ---------------------------------------------------------------------------


def test_candidate_kind_vocabulary():
    assert CANDIDATE_KINDS == {"spouse", "parent-child", "marriage"}
    assert CandidateKind.SPOUSE.value == "spouse"
    assert CandidateKind.PARENT_CHILD.value == "parent-child"
    assert CandidateKind.MARRIAGE.value == "marriage"


def test_candidate_status_vocabulary():
    assert CANDIDATE_STATUSES == {"pending", "accepted", "rejected"}
    assert CandidateStatus.PENDING.value == "pending"
    assert CandidateStatus.ACCEPTED.value == "accepted"
    assert CandidateStatus.REJECTED.value == "rejected"


# ---------------------------------------------------------------------------
# stdlib-only discipline (D200)
# ---------------------------------------------------------------------------


def test_module_imports_no_odessa_tool_module():
    """candidate_facts must stay importable from non_bessarabian.py.

    A relative import or an ``odessa_tool.*`` import here would close the
    cycle the S02-S04 parsers are meant to avoid (D200), so the source is
    inspected rather than trusted.
    """
    source = Path(candidate_facts.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("odessa_tool"), alias.name
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "candidate_facts must make no relative import"
            module = node.module or ""
            assert not module.startswith("odessa_tool"), module


# ---------------------------------------------------------------------------
# Determinism and normalization
# ---------------------------------------------------------------------------


def test_stable_id_is_a_full_sha1_hex_digest():
    candidate_id = candidate_stable_id(make_candidate())
    assert len(candidate_id) == 40
    assert candidate_id == candidate_id.lower()
    assert all(ch in "0123456789abcdef" for ch in candidate_id)


def test_stable_id_is_deterministic_for_identical_content():
    first = candidate_stable_id(make_candidate())
    second = candidate_stable_id(make_candidate())
    assert first == second


def test_stable_id_ignores_name_case_and_whitespace_drift():
    """A re-crawl may hand back shifted spacing/case; INV-02 allows only
    casefold + whitespace collapse, and that must still land on one id."""
    plain = make_candidate()
    drifted = make_candidate(
        subject_name="  wilhelm \t GRUNEBERG ",
        relative_name="ANNA   brauer",
        subject_birth_place="  koblenz ",
        relative_birth_place="KOBLENZ",
    )
    assert candidate_stable_id(plain) == candidate_stable_id(drifted)


# ---------------------------------------------------------------------------
# Distinct content -> distinct ids
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"subject_name": "Wilhelm Gruneberg Jr"}, id="subject-name"),
        pytest.param({"relative_name": "Anna Steinmark"}, id="relative-name"),
        pytest.param({"subject_birth_year": 1896}, id="subject-birth-year"),
        pytest.param({"subject_birth_place": "Odessa"}, id="subject-birth-place"),
        pytest.param({"relative_birth_year": 1899}, id="relative-birth-year"),
        pytest.param({"relative_birth_place": "Odessa"}, id="relative-birth-place"),
        pytest.param({"document_url": _URL + "-other"}, id="document-url"),
        pytest.param({"role": "wife"}, id="role"),
        pytest.param({"format": "Sterbhagen"}, id="format"),
    ],
)
def test_distinct_content_yields_distinct_ids(overrides):
    assert candidate_stable_id(make_candidate()) != candidate_stable_id(
        make_candidate(**overrides)
    )


def test_stable_id_ignores_provenance_only_fields():
    """row_index and evidence_snippet locate the claim; they are not its
    identity (D201), so a re-crawl that renumbers rows still matches."""
    base = make_candidate()
    reprovenanced = make_candidate(row_index=99, evidence_snippet="different raw line")
    assert candidate_stable_id(base) == candidate_stable_id(reprovenanced)


def test_non_marriage_endpoints_are_not_interchangeable():
    swapped = make_candidate(
        subject_name=_RELATIVE,
        relative_name=_SUBJECT,
        subject_birth_year=1898,
        subject_birth_place="Koblenz",
        relative_birth_year=1895,
        relative_birth_place="Koblenz",
    )
    assert candidate_stable_id(make_candidate()) != candidate_stable_id(swapped)


# ---------------------------------------------------------------------------
# Marriage canonicalization
# ---------------------------------------------------------------------------


def test_marriage_id_canonicalizes_endpoint_order():
    forward = make_marriage()
    backward = make_marriage(
        subject_name=_RELATIVE,
        relative_name=_SUBJECT,
        subject_birth_year=1898,
        subject_birth_place="Koblenz",
        relative_birth_year=1895,
        relative_birth_place="Koblenz",
    )
    assert candidate_stable_id(forward) == candidate_stable_id(backward)


def test_marriage_id_canonicalizes_order_with_partial_birth_data():
    forward = make_marriage(subject_birth_place=None, relative_birth_place=None)
    backward = make_marriage(
        subject_name=_RELATIVE,
        relative_name=_SUBJECT,
        subject_birth_year=1898,
        subject_birth_place=None,
        relative_birth_year=1895,
        relative_birth_place=None,
    )
    assert candidate_stable_id(forward) == candidate_stable_id(backward)


def test_marriage_id_differs_from_spouse_id_for_same_couple():
    """Kind is identity: the same couple asserted as a marriage record and
    as a spouse column is two different evidence claims."""
    assert candidate_stable_id(make_marriage()) != candidate_stable_id(
        make_candidate(kind="marriage", role="spouse")
    )


# ---------------------------------------------------------------------------
# Construction: vocabulary canonicalization and rejection
# ---------------------------------------------------------------------------


class _Format(str, Enum):
    """Stand-in for DocumentFormat, which this module must not import."""

    SPOUSE = "SPOUSE"


def test_str_enum_format_and_kind_are_canonicalized_to_plain_strings():
    candidate = make_candidate(format=_Format.SPOUSE, kind=CandidateKind.SPOUSE)
    assert candidate.format == "SPOUSE"
    assert candidate.kind == "spouse"
    assert type(candidate.format) is str
    assert type(candidate.kind) is str
    assert candidate_stable_id(candidate) == candidate_stable_id(make_candidate())


def test_unknown_kind_is_rejected_before_the_candidate_exists():
    with pytest.raises(ValueError, match="Invalid candidate kind"):
        make_candidate(kind="sibling")


def test_unknown_kind_rejection_names_the_allowed_vocabulary():
    with pytest.raises(ValueError, match="marriage") as excinfo:
        make_candidate(kind="cousin")
    assert "parent-child" in str(excinfo.value)
    assert "spouse" in str(excinfo.value)


def test_candidate_is_frozen():
    candidate = make_candidate()
    with pytest.raises(FrozenInstanceError):
        candidate.subject_name = "Someone Else"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Projection shape
# ---------------------------------------------------------------------------

_EXPECTED_FIELDS = [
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
]


def test_candidate_to_dict_returns_the_documented_field_shape():
    payload = candidate_to_dict(make_candidate())
    assert list(payload) == _EXPECTED_FIELDS
    assert payload["format"] == "SPOUSE"
    assert payload["kind"] == "spouse"
    assert payload["role"] == "husband"
    assert payload["subject_name"] == _SUBJECT
    assert payload["relative_name"] == _RELATIVE
    assert payload["document_url"] == _URL
    assert payload["row_index"] == 3
    assert payload["evidence_snippet"] == "Wilhelm Gruneberg | Anna Brauer | Koblenz"
    assert payload["subject_birth_year"] == 1895
    assert payload["subject_birth_place"] == "Koblenz"
    assert payload["relative_birth_year"] == 1898
    assert payload["relative_birth_place"] == "Koblenz"
    assert payload["marriage_year"] is None
    assert payload["marriage_place"] is None


def test_candidate_to_dict_carries_marriage_fields():
    payload = candidate_to_dict(make_marriage())
    assert payload["marriage_year"] == 1920
    assert payload["marriage_place"] == "Koblenz"


def test_candidate_to_dict_has_no_status():
    """status belongs to the store; the serializer never invents a value."""
    assert "status" not in candidate_to_dict(make_candidate())


def test_candidate_to_dict_is_json_serializable():
    import json

    payload = candidate_to_dict(make_marriage())
    assert json.loads(json.dumps(payload)) == payload


def test_stable_id_does_not_reuse_the_field_name_digest():
    """Pin that the digest really is over the documented identity payload,
    not an incidental hash of ``repr(candidate)`` (which would include
    row_index and drift with dataclass field order)."""
    candidate = make_candidate()
    expected = hashlib.sha1(
        "\x00".join(
            (
                "SPOUSE",
                "spouse",
                "husband",
                "wilhelm gruneberg",
                "anna brauer",
                "1895",
                "koblenz",
                "1898",
                "koblenz",
                _URL,
            )
        ).encode("utf-8")
    ).hexdigest()
    assert candidate_stable_id(candidate) == expected
