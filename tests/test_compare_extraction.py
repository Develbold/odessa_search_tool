"""Offline tests for the D-09 before/after comparison harness.

All document bodies here are synthetic, reused from the small literals
already established in tests/test_registers.py (the REG-FM register
shape) and tests/test_crawl_document_reuse.py (the Koblenz family-sheet
shape) rather than inventing new corpora, per this project's testing
conventions (CLAUDE.md).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import compare_extraction as cx

# Reused from tests/test_crawl_document_reuse.py -- a Koblenz family-sheet
# document, synthetic.
_FAMILY_SHEET_DOC = (
    "husband:   Falk          Johann            24 Feb 1896 Leipzig\n"
    "wife:      Kessler        Magdalena         25 Dec 1892 Sterbweideenstal\n"
    "father:    Falk          Adam               7 Dec 1868 Leipzig\n"
    "mother:    Klein       Maria              8 Jun 1873 Kulm\n"
)

# Reused from tests/test_registers.py -- a REG-FM register document, synthetic.
_REGISTER_DOC = (
    "Neu Arcis Birth Records, 1900-1920 (R. Farndkuhle)\n\n"
    "Last, First                   Date   Year Place         Father          Mother               Film/It   Pge\n"
    "Kessler, Lydia               20 Oct 1902 Neu Arcis     Sterbweiderich       Mueller, Christiana     1766533/1 14\n"
)

_URL_FAMILY_SHEET = "https://example.invalid/collections/leipzig.txt"
_URL_REGISTER = "https://example.invalid/collections/arcis.txt"
_URL_SEARCH_PAGE = "https://example.invalid/search?q=Falk"  # not a document


def _write_cache_entry(cache_dir: Path, name: str, *, url: str, text: str) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / f"{name}.json").write_text(
        json.dumps({"status_code": 200, "url": url, "text": text, "headers": {}}),
        encoding="utf-8",
    )


def _write_subjects(path: Path, lines: list[str]) -> None:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --- Task 1: the deterministic (subject, document) comparison harness ---


def test_writes_one_line_per_subject_document_pair_and_exits_zero(tmp_path):
    cache_dir = tmp_path / "cache"
    _write_cache_entry(cache_dir, "a", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)
    _write_cache_entry(cache_dir, "b", url=_URL_REGISTER, text=_REGISTER_DOC)
    _write_cache_entry(cache_dir, "c", url=_URL_SEARCH_PAGE, text="<html>no hits</html>")

    subjects_path = tmp_path / "subjects.txt"
    _write_subjects(subjects_path, ["# a comment", "", "Johann Falk", "Magdalene Kessler"])

    out_path = tmp_path / "out.jsonl"
    rc = cx.main([
        "--cache-dir", str(cache_dir),
        "--subjects", str(subjects_path),
        "--out", str(out_path),
    ])

    assert rc == 0
    lines = out_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4  # 2 subjects x 2 documents; the search page is excluded


def test_two_runs_produce_byte_identical_output(tmp_path):
    cache_dir = tmp_path / "cache"
    _write_cache_entry(cache_dir, "a", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)
    subjects_path = tmp_path / "subjects.txt"
    _write_subjects(subjects_path, ["Johann Falk"])

    out1, out2 = tmp_path / "out1.jsonl", tmp_path / "out2.jsonl"

    def _argv(out_path: Path) -> list[str]:
        return [
            "--cache-dir", str(cache_dir),
            "--subjects", str(subjects_path),
            "--out", str(out_path),
        ]

    assert cx.main(_argv(out1)) == 0
    assert cx.main(_argv(out2)) == 0
    assert out1.read_bytes() == out2.read_bytes()


def test_output_lines_are_sorted_by_subject_then_url_regardless_of_creation_order(tmp_path):
    cache_dir = tmp_path / "cache"
    # Created in the opposite order from sorted URL order.
    _write_cache_entry(cache_dir, "z", url=_URL_REGISTER, text=_REGISTER_DOC)
    _write_cache_entry(cache_dir, "a", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)
    subjects_path = tmp_path / "subjects.txt"
    # Created in the opposite order from sorted subject order.
    _write_subjects(subjects_path, ["Magdalene Kessler", "Johann Falk"])

    out_path = tmp_path / "out.jsonl"
    rc = cx.main([
        "--cache-dir", str(cache_dir),
        "--subjects", str(subjects_path),
        "--out", str(out_path),
    ])
    assert rc == 0

    rows = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines()]
    pairs = [(row["subject"], row["url"]) for row in rows]
    assert pairs == sorted(pairs)


def test_no_matching_documents_exits_nonzero_and_names_both_counts(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    _write_cache_entry(cache_dir, "a", url=_URL_SEARCH_PAGE, text="<html>no hits</html>")
    subjects_path = tmp_path / "subjects.txt"
    _write_subjects(subjects_path, ["Johann Falk"])

    out_path = tmp_path / "out.jsonl"
    rc = cx.main([
        "--cache-dir", str(cache_dir),
        "--subjects", str(subjects_path),
        "--out", str(out_path),
    ])

    assert rc != 0
    err = capsys.readouterr().err
    assert "0 documents" in err
    assert "0 pairs" in err
    assert not out_path.exists()


def test_out_path_inside_repo_is_refused_and_writes_nothing(tmp_path):
    cache_dir = tmp_path / "cache"
    _write_cache_entry(cache_dir, "a", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)
    subjects_path = tmp_path / "subjects.txt"
    _write_subjects(subjects_path, ["Johann Falk"])

    repo_root = Path(__file__).resolve().parents[1]
    forbidden_out = repo_root / "tests" / "_compare_extraction_must_not_be_written.jsonl"
    try:
        rc = cx.main([
            "--cache-dir", str(cache_dir),
            "--subjects", str(subjects_path),
            "--out", str(forbidden_out),
        ])
        assert rc != 0
        assert not forbidden_out.exists()
    finally:
        if forbidden_out.exists():
            forbidden_out.unlink()


def test_malformed_cache_entry_is_skipped_with_a_counted_warning(tmp_path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "bad_json.json").write_text("{not json", encoding="utf-8")
    (cache_dir / "missing_text.json").write_text(
        json.dumps({"status_code": 200, "url": _URL_FAMILY_SHEET, "headers": {}}),
        encoding="utf-8",
    )
    _write_cache_entry(cache_dir, "good", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)

    documents, skipped_entries = cx.load_documents(cache_dir, ".txt")

    assert skipped_entries == 2
    assert documents == {_URL_FAMILY_SHEET: _FAMILY_SHEET_DOC}


def test_load_subjects_rejects_a_line_with_fewer_than_two_words(tmp_path):
    subjects_path = tmp_path / "subjects.txt"
    subjects_path.write_text("Johann\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"subjects\.txt:1"):
        cx.load_subjects(subjects_path)
