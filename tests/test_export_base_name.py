"""The canonical export stem: CrawlConfig.export_base_name.

cli.py builds every export filename -- GEDCOM, linked GEDCOM, GraphML, DOT,
PNG, CSV, the review index/documents/graphs dirs -- and (from M010/S03) the
review verdicts sidecar path, from this one stem. These tests pin it as a
pure derivation: byte-identical to the names cli.py has always written (see
tests/test_review_export_e2e.py's _INDEX_NAME for the e2e half of the same
contract), and deliberately free of validation so nothing downstream can
learn to depend on a check that is not the CLI layer's job."""

from __future__ import annotations

from odessa_tool.config import CrawlConfig
from tests.test_review_export_e2e import _DOCS_NAME, _GRAPHS_NAME, _INDEX_NAME


def _config(given: str, surname: str) -> CrawlConfig:
    return CrawlConfig(given_name=given, surname=surname, contact="test@example.invalid")


def test_basic_shape_surname_then_given() -> None:
    assert _config("Karl", "Stumpp").export_base_name == "Stumpp_Karl"


def test_spaces_in_both_parts_become_underscores() -> None:
    assert _config("Karl Wilhelm", "von Stumpp").export_base_name == "von_Stumpp_Karl_Wilhelm"


def test_matches_the_e2e_review_export_names() -> None:
    # The regression pin: "Wilhelm Gruneberg" is the name every e2e review
    # export test runs under, so the stem the CLI now reads from the config
    # must produce exactly the filenames those tests assert on.
    stem = _config("Wilhelm", "Gruneberg").export_base_name
    assert f"{stem}_review.json" == _INDEX_NAME == "GruneWoltdamm_Wilhelm_review.json"
    assert f"{stem}_review_documents" == _DOCS_NAME
    assert f"{stem}_review_graphs" == _GRAPHS_NAME


def test_no_validation_pure_derivation() -> None:
    # Empty surname returns the raw shape rather than raising: this property
    # deliberately does not validate (the CLI layer enforces non-empty
    # given/surname), so a consumer can never learn to lean on a second check.
    assert _config("Karl", "").export_base_name == "_Karl"
    assert _config("", "").export_base_name == "_"