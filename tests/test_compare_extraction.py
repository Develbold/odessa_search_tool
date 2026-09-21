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
    "husband:   Ahrensfeld          Johann            24 Feb 1898 Leipzig\n"
    "wife:      Steinmark        Magdalena         25 Dec 1894 Sterbweideenstal\n"
    "father:    Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
    "mother:    Woltdammholz       Maria              8 Jun 1875 Kulm\n"
)

# Reused from tests/test_registers.py -- a REG-FM register document, synthetic.
_REGISTER_DOC = (
    "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n\n"
    "Last, First                   Date   Year Place         Father          Mother               Film/It   Pge\n"
    "Steinmark, Lydia              20 Oct 1904 Neu Arcis    Sterbweiderich       Quellenfeld, Christiana  2766533/1 14\n"
)

_URL_FAMILY_SHEET = "https://example.invalid/collections/leipzig.txt"
_URL_REGISTER = "https://example.invalid/collections/arcis.txt"
_URL_SEARCH_PAGE = "https://example.invalid/search?q=ahrensfeld"  # not a document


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
    _write_subjects(subjects_path, ["# a comment", "", "Johann Ahrensfeld", "Magdalene Steinmark"])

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
    _write_subjects(subjects_path, ["Johann Ahrensfeld"])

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
    _write_subjects(subjects_path, ["Magdalene Steinmark", "Johann Ahrensfeld"])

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
    _write_subjects(subjects_path, ["Johann Ahrensfeld"])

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
    _write_subjects(subjects_path, ["Johann Ahrensfeld"])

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


def test_report_path_inside_repo_is_refused_and_writes_nothing(tmp_path):
    cache_dir = tmp_path / "cache"
    _write_cache_entry(cache_dir, "a", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)
    subjects_path = tmp_path / "subjects.txt"
    _write_subjects(subjects_path, ["Johann Ahrensfeld"])

    out_path = tmp_path / "out.jsonl"
    repo_root = Path(__file__).resolve().parents[1]
    forbidden_report = repo_root / "tests" / "_compare_extraction_must_not_be_written.txt"
    try:
        rc = cx.main([
            "--cache-dir", str(cache_dir),
            "--subjects", str(subjects_path),
            "--out", str(out_path),
            "--report", str(forbidden_report),
        ])
        assert rc != 0
        assert not forbidden_report.exists()
        assert not out_path.exists()
    finally:
        if forbidden_report.exists():
            forbidden_report.unlink()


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


def test_invalid_utf8_cache_entry_is_skipped_with_a_counted_warning(tmp_path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True)
    (cache_dir / "bad_utf8.json").write_bytes(b"\xff\xfe\x00bad utf8 bytes not valid json either")
    _write_cache_entry(cache_dir, "good", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)

    documents, skipped_entries = cx.load_documents(cache_dir, ".txt")

    assert skipped_entries == 1
    assert documents == {_URL_FAMILY_SHEET: _FAMILY_SHEET_DOC}


def test_load_subjects_rejects_a_line_with_fewer_than_two_words(tmp_path):
    subjects_path = tmp_path / "subjects.txt"
    subjects_path.write_text("Johann\n", encoding="utf-8")

    with pytest.raises(ValueError, match=r"subjects\.txt:1"):
        cx.load_subjects(subjects_path)


# --- Task 2: the measurement report D-10 and D-06 read their figures from ---


def test_report_contains_all_measurement_keys():
    report = cx.render_report(
        documents=2, pairs=4, skipped_entries=0, total_seconds=1.234,
        timings=[("https://example.invalid/a.txt", 100, 0.01)],
        peak_rss_kb=12345,
    )
    for key in ("documents:", "pairs:", "total_seconds:", "slowest_document:", "peak_rss_kb:"):
        assert key in report


def test_slowest_document_names_url_bytes_and_seconds():
    report = cx.render_report(
        documents=2, pairs=2, skipped_entries=0, total_seconds=1.0,
        timings=[
            ("https://example.invalid/fast.txt", 100, 0.01),
            ("https://example.invalid/slow.txt", 999, 0.50),
        ],
        peak_rss_kb=1,
    )
    slowest_line = next(
        line for line in report.splitlines() if line.startswith("slowest_document:")
    )
    assert "https://example.invalid/slow.txt" in slowest_line
    assert "999" in slowest_line
    assert "0.500" in slowest_line


def test_out_file_is_byte_identical_with_and_without_report(tmp_path, capsys):
    cache_dir = tmp_path / "cache"
    _write_cache_entry(cache_dir, "a", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)
    subjects_path = tmp_path / "subjects.txt"
    _write_subjects(subjects_path, ["Johann Ahrensfeld"])

    out_with_report = tmp_path / "with_report.jsonl"
    report_path = tmp_path / "report.txt"
    assert cx.main([
        "--cache-dir", str(cache_dir),
        "--subjects", str(subjects_path),
        "--out", str(out_with_report),
        "--report", str(report_path),
    ]) == 0

    out_without_report = tmp_path / "without_report.jsonl"
    assert cx.main([
        "--cache-dir", str(cache_dir),
        "--subjects", str(subjects_path),
        "--out", str(out_without_report),
    ]) == 0
    capsys.readouterr()  # discard the stderr report the second run wrote

    assert out_with_report.read_bytes() == out_without_report.read_bytes()


def test_report_renders_unavailable_when_a_memoized_function_is_replaced(monkeypatch):
    # normalize_name is the one memo actually wrapped with @lru_cache at
    # this point in the phase (plan 01-01) -- downgrade it to a plain
    # function and prove the report tolerates the loss instead of raising.
    monkeypatch.setattr(cx.normalization, "normalize_name", lambda raw: raw)

    report = cx.render_report(
        documents=1, pairs=1, skipped_entries=0, total_seconds=0.01,
        timings=[("https://example.invalid/a.txt", 10, 0.001)],
        peak_rss_kb=1,
    )

    assert "memo_normalize_name: unavailable" in report


def test_report_names_each_available_memos_hits_misses_maxsize_currsize():
    report = cx.render_report(
        documents=1, pairs=1, skipped_entries=0, total_seconds=0.01,
        timings=[("https://example.invalid/a.txt", 10, 0.001)],
        peak_rss_kb=1,
    )

    # All three memos (normalize_name from plan 01-01, parse_rows and
    # segment_family_group_sheets from plan 01-03) are memoized by this
    # point in the phase -- each renders real cache_info() figures
    # rather than "unavailable". See
    # test_report_renders_unavailable_when_a_memoized_function_is_replaced
    # above for the tolerance-when-absent behaviour this report still
    # needs, proven by monkeypatching a memo away rather than relying on
    # an in-phase memo that hasn't landed yet.
    for name in ("normalize_name", "parse_rows", "segment_family_group_sheets"):
        memo_line = next(
            line for line in report.splitlines() if line.startswith(f"memo_{name}:")
        )
        assert "hits=" in memo_line
        assert "misses=" in memo_line
        assert "maxsize=" in memo_line
        assert "currsize=" in memo_line


# --- Dual-format cache reading (T05: diagnostics survive migration) ---


def _write_gz_cache_entry(cache_dir: Path, name: str, *, url: str, text: str) -> None:
    from odessa_tool.cache_store import write_entry
    cache_dir.mkdir(parents=True, exist_ok=True)
    write_entry(cache_dir, name, {"status_code": 200, "url": url, "text": text, "headers": {}})


def test_load_documents_reads_compressed_entries(tmp_path):
    cache_dir = tmp_path / "cache"
    _write_gz_cache_entry(cache_dir, "a", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)
    _write_gz_cache_entry(cache_dir, "b", url=_URL_REGISTER, text=_REGISTER_DOC)

    documents, skipped = cx.load_documents(cache_dir, ".txt")

    assert skipped == 0
    assert _URL_FAMILY_SHEET in documents
    assert _URL_REGISTER in documents


def test_load_documents_reads_mixed_plain_and_compressed(tmp_path):
    cache_dir = tmp_path / "cache"
    _write_cache_entry(cache_dir, "plain", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)
    _write_gz_cache_entry(cache_dir, "compressed", url=_URL_REGISTER, text=_REGISTER_DOC)

    documents, skipped = cx.load_documents(cache_dir, ".txt")

    assert skipped == 0
    assert documents == {_URL_FAMILY_SHEET: _FAMILY_SHEET_DOC, _URL_REGISTER: _REGISTER_DOC}


def test_full_harness_with_compressed_cache_produces_same_output(tmp_path):
    cache_dir_plain = tmp_path / "plain_cache"
    _write_cache_entry(cache_dir_plain, "a", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)

    cache_dir_gz = tmp_path / "gz_cache"
    _write_gz_cache_entry(cache_dir_gz, "a", url=_URL_FAMILY_SHEET, text=_FAMILY_SHEET_DOC)

    subjects_path = tmp_path / "subjects.txt"
    _write_subjects(subjects_path, ["Johann Ahrensfeld"])

    out_plain = tmp_path / "out_plain.jsonl"
    out_gz = tmp_path / "out_gz.jsonl"

    assert cx.main([
        "--cache-dir", str(cache_dir_plain),
        "--subjects", str(subjects_path),
        "--out", str(out_plain),
    ]) == 0
    assert cx.main([
        "--cache-dir", str(cache_dir_gz),
        "--subjects", str(subjects_path),
        "--out", str(out_gz),
    ]) == 0

    assert out_plain.read_text(encoding="utf-8") == out_gz.read_text(encoding="utf-8")
