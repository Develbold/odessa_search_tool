"""Offline battery for ``scripts/measure_extraction_cache.py`` (M090/S03 T03).

The script is the slice demo's measuring instrument for the persistent
extraction cache: a cold pass computes both per-document artifacts, a fresh
process (memo-cleared, disk intact) loads them from disk, and the two passes
are byte-identical. It prints exactly one name-free label+number line
(INV-05) and exits 0 only for a fully-warm, uncorrupted, byte-identical
replay.

These tests pin the pure logic (accounting, exit policy, comparison guard,
corpus shape) plus real end-to-end runs of ``main`` at small document
counts, so a regression in the script's contract fails without depending on
machine speed. Nothing here reads or writes ``.odessa_cache``: the only
filesystem is ``tmp_path`` (and the script's own temp root, removed at
exit).
"""

from __future__ import annotations

import re
import socket
from pathlib import Path

import pytest

from odessa_tool import extraction
from scripts import measure_extraction_cache as measure

#: The one printed line: label + counts only (no names, no places, no paths).
_NAME_FREE_LINE = re.compile(
    r"^extraction_cache misses=(\d+) hits=(\d+) currsize=(\d+) "
    r"byte_identical=([01])$"
)

_ALLOWED_WORDS = {
    # family-group-sheet row labels
    "husband", "wife", "children", "father", "mother",
    # narrative header words
    "Parish", "register", "excerpt", "born",
    # the reviewed place lexicon's words (the synthetic corpus vocabulary)
    *(word for place in measure._PLACES for word in place.split()),
}
_SYNTHETIC_NAME = re.compile(r"(?:Given|Surname)[a-z]{4}")


def _document_tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z]{4,}", text)


# ---------------------------------------------------------------------------
# The printed contract: exactly one name-free line, exit 0
# ---------------------------------------------------------------------------


def test_main_prints_exactly_one_name_free_line_and_exits_zero(capsys):
    rc = measure.main(["--documents", "8", "--seed", "90"])
    out = capsys.readouterr().out

    assert rc == 0, out
    lines = out.strip().splitlines()
    assert len(lines) == 1, out
    match = _NAME_FREE_LINE.fullmatch(lines[0])
    assert match is not None, lines[0]

    misses, hits, currsize, byte_identical = (
        int(match.group(1)), int(match.group(2)), int(match.group(3)),
        match.group(4),
    )
    # 8 documents x 2 persisted artifacts, cold then warm.
    assert (misses, hits, currsize) == (16, 16, 16), lines[0]
    assert byte_identical == "1", lines[0]

    # Name-free and path-free (INV-05): no synthetic token, place, cache
    # path or timestamp leaks into the output.
    for leaked in ("Surname", "Given", "Arzis", "Kulm", "Friedenstal",
                   "/tmp", ".gsd", measure.CACHE_DIR_PREFIX, "https://"):
        assert leaked not in out, leaked
    assert re.search(r"\d{4}-\d{2}-\d{2}", out) is None


def test_empty_corpus_is_an_honest_no_measurement(capsys):
    """No documents means no artifact: the replay is vacuously identical, so
    the run must fail instead of reporting a fabricated all-hits pass."""
    record = measure._measure(n_documents=0)
    assert record["documents"] == 0
    assert record["byte_identical"] is True
    assert record["meaningful"] is False
    assert record["exit_code"] == 1

    assert measure.main(["--documents", "0"]) == 1
    out = capsys.readouterr().out
    assert _NAME_FREE_LINE.fullmatch(out.strip()) is not None, out
    assert out.strip().endswith("byte_identical=1"), out


# ---------------------------------------------------------------------------
# Accounting: one artifact pair per document, cold misses -> warm hits
# ---------------------------------------------------------------------------


def test_measure_accounts_one_artifact_pair_per_document():
    record = measure._measure(n_documents=8, seed=90)

    assert record["documents"] == 8
    assert record["expected_artifacts"] == 16
    # Cold: one disk miss per persisted artifact, no hits.
    assert record["misses"] == 16, record
    # Warm: every artifact loaded from disk, no miss, no corruption.
    assert record["hits"] == 16, record
    assert record["warm_misses"] == 0, record
    assert record["corrupt"] == 0, record
    # Two artifact memos, one live entry each per document.
    assert record["currsize"] == 16, record
    # The corpus really parsed: half the documents are sheet blocks.
    assert record["parsed_sheets"] == 4, record
    assert record["byte_identical"] is True
    assert record["meaningful"] is True
    assert record["exit_code"] == 0


def test_measure_is_deterministic_across_runs():
    first = measure._measure(n_documents=6, seed=90)
    second = measure._measure(n_documents=6, seed=90)
    assert first == second


def test_disk_entry_files_grow_with_documents_never_with_subjects(tmp_path):
    """Load dimension (Q6): the on-disk shape is two files per document and
    the per-document work is exactly one artifact pair -- no subject sweep
    exists, so neither the file count nor the miss count can grow with
    subject count. Checked at the smoke scale and at 10x it."""
    small_root = tmp_path / "small"
    small = measure._measure(n_documents=6, seed=90, cache_dir=small_root)
    assert small["exit_code"] == 0
    small_entries = sorted(
        (small_root / extraction.EXTRACTION_CACHE_DIRNAME).iterdir()
    )
    assert len(small_entries) == 12, [p.name for p in small_entries]

    big_root = tmp_path / "big"
    big = measure._measure(n_documents=60, seed=90, cache_dir=big_root)
    assert big["exit_code"] == 0
    big_entries = sorted((big_root / extraction.EXTRACTION_CACHE_DIRNAME).iterdir())
    # 10x the documents is 10x the entries and 10x the cold misses -- linear
    # in documents, with no term for subjects.
    assert len(big_entries) == 120, len(big_entries)
    assert big["misses"] == 10 * small["misses"]
    assert big["hits"] == 10 * small["hits"]
    for entries, documents in ((small_entries, 6), (big_entries, 60)):
        block_files = sum(
            p.name.endswith("__scan_blocks.json") for p in entries
        )
        sheet_files = sum(
            p.name.endswith("__family_sheets.json") for p in entries
        )
        assert block_files == documents, (block_files, documents)
        assert sheet_files == documents, (sheet_files, documents)


# ---------------------------------------------------------------------------
# Exit policy: byte identity + meaningful corpus + fully-warm replay
# ---------------------------------------------------------------------------

_WARM_OK = {"hit": 16, "miss": 0, "corrupt": 0}


def test_exit_code_accepts_only_a_fully_warm_replay():
    assert measure._exit_code(True, True, 16, _WARM_OK, 16) == 0


@pytest.mark.parametrize(
    "byte_identical, meaningful, cold_misses, warm_stats, expected",
    [
        # An artifact changed between passes.
        (False, True, 16, _WARM_OK, 16),
        # The corpus parsed to nothing: a vacuous identity is not a pass.
        (True, False, 16, _WARM_OK, 16),
        # No artifacts to measure at all.
        (True, True, 0, {"hit": 0, "miss": 0, "corrupt": 0}, 0),
        # The cold pass did not miss exactly one entry per artifact.
        (True, True, 15, _WARM_OK, 16),
        # A warm miss: not every artifact came from disk.
        (True, True, 16, {"hit": 16, "miss": 1, "corrupt": 0}, 16),
        # Corruption somewhere: never a pass.
        (True, True, 16, {"hit": 15, "miss": 0, "corrupt": 1}, 16),
        # Fewer hits than artifacts.
        (True, True, 16, {"hit": 15, "miss": 0, "corrupt": 0}, 16),
    ],
)
def test_exit_code_rejects_every_degraded_shape(
    byte_identical, meaningful, cold_misses, warm_stats, expected
):
    assert measure._exit_code(
        byte_identical, meaningful, cold_misses, warm_stats, expected
    ) == 1


def test_artifacts_identical_rejects_a_changed_or_missing_artifact():
    snapshot = measure._Snapshot("scan-a", "sheets-a", 1, 3)
    assert measure._artifacts_identical([snapshot], [snapshot]) is True

    # A changed scan-blocks artifact.
    assert measure._artifacts_identical(
        [snapshot], [measure._Snapshot("scan-b", "sheets-a", 1, 3)]
    ) is False
    # A changed family-sheets artifact.
    assert measure._artifacts_identical(
        [snapshot], [measure._Snapshot("scan-a", "sheets-b", 1, 3)]
    ) is False
    # A missing document.
    assert measure._artifacts_identical([snapshot], []) is False


def test_a_perturbed_warm_artifact_fails_the_byte_identity_guard(monkeypatch):
    """Regression simulation (not just the comparison helper's own unit
    test): if the disk-hit path served a DIFFERENT artifact than the cold
    compute -- the way a serialization bug would -- the harness must detect
    it and fail, never report a passing replay."""
    real = extraction._scan_blocks
    documents = measure.build_corpus(4, 90)
    cold_calls = len(documents)
    calls = {"n": 0}

    def _perturbed(document_text, document_url="", cache_dir=None):
        blocks = real(document_text, document_url, cache_dir)
        calls["n"] += 1
        if calls["n"] > cold_calls:
            paragraphs, normalized, lines, lines_normalized = blocks
            return (
                paragraphs + ("perturbed",),
                normalized + ("perturbed",),
                lines,
                lines_normalized,
            )
        return blocks

    # ``_measure`` clears the memos between passes, so the wrapper has to
    # forward the memo API too.
    _perturbed.cache_clear = real.cache_clear
    _perturbed.cache_info = real.cache_info
    monkeypatch.setattr(extraction, "_scan_blocks", _perturbed)

    record = measure._measure(n_documents=4, seed=90)

    assert record["byte_identical"] is False
    assert record["exit_code"] == 1


# ---------------------------------------------------------------------------
# The synthetic corpus: deterministic, distinct, name-free, and really parsed
# ---------------------------------------------------------------------------


def test_build_corpus_is_deterministic_distinct_and_name_free():
    first = measure.build_corpus(20, 90)
    second = measure.build_corpus(20, 90)
    assert first == second
    assert len({url for url, _ in first}) == 20
    # Distinct text per document: every one is a real cold miss, never a
    # duplicate entry collapsing the cold count.
    assert len({text for _, text in first}) == 20
    assert measure.build_corpus(10, 1) != measure.build_corpus(10, 2)

    for _url, text in first:
        for token in _document_tokens(text):
            assert token in _ALLOWED_WORDS or _SYNTHETIC_NAME.fullmatch(token), token


def test_corpus_mixes_both_document_shapes_and_every_remark_shape():
    """The corpus must genuinely exercise the artifacts it compares: both
    document shapes, a two-couple block, whole-cell and dated migration
    remarks, and a blanked parent surname cell (the observability shapes the
    warm path cannot re-emit)."""
    documents = measure.build_corpus(24, 90)
    sheet_docs = narrative_docs = 0
    parsed_sheets = two_couple = extra_grandparent_rows = 0
    whole_cell_migration = dated_migration = blanked_parent = 0

    for url, text in documents:
        parsed = extraction._parsed_family_sheets(text, url)
        sheets = [sheet for _lines, sheet in parsed if sheet is not None]
        if not sheets:
            narrative_docs += 1
            # Narrative text still scans to real multi-paragraph blocks.
            blocks = extraction._scan_blocks(text, url)
            assert len(blocks[0]) > 1 and blocks[2], url
            continue
        sheet_docs += 1
        parsed_sheets += len(sheets)
        for sheet in sheets:
            if len(sheet.couples) >= 2:
                two_couple += 1
            extra_grandparent_rows += len(sheet.extra_grandparents)
            for row in (
                *sheet.husbands, *sheet.wives, *sheet.children,
                *sheet.extra_grandparents,
                sheet.husband_father, sheet.husband_mother,
                sheet.wife_father, sheet.wife_mother,
            ):
                if row is None:
                    continue
                if row.emigration_destination and row.emigration_year:
                    dated_migration += 1
                elif row.emigration_destination:
                    whole_cell_migration += 1
                if (
                    row.given
                    and row.surname
                    and extraction._is_placeholder(row.surname)
                ):
                    blanked_parent += 1

    assert sheet_docs and narrative_docs, (sheet_docs, narrative_docs)
    assert parsed_sheets == sheet_docs
    assert two_couple > 0
    assert extra_grandparent_rows > 0
    assert whole_cell_migration > 0
    assert dated_migration > 0
    assert blanked_parent > 0


# ---------------------------------------------------------------------------
# Failure modes (Q5): an unusable cache root fails loudly, never silently
# ---------------------------------------------------------------------------


def test_an_unusable_cache_root_fails_the_measurement_loudly(tmp_path):
    """If persistence is broken, both passes recompute: the artifacts still
    match, but nothing was served from disk, so the measurement reports a
    failure (exit 1) instead of a fabricated all-hits warm pass."""
    root = tmp_path / "cache-root"
    root.mkdir()
    (root / extraction.EXTRACTION_CACHE_DIRNAME).write_text(
        "not a directory", encoding="utf-8"
    )

    record = measure._measure(n_documents=6, seed=90, cache_dir=root)

    assert record["byte_identical"] is True
    assert record["hits"] == 0
    assert record["warm_misses"] == 0
    assert record["corrupt"] > 0
    assert record["exit_code"] == 1


def test_main_leaves_no_temp_cache_directory_behind(capsys):
    import tempfile

    prefix = measure.CACHE_DIR_PREFIX
    before = set(Path(tempfile.gettempdir()).glob(f"{prefix}*"))
    assert measure.main(["--documents", "4"]) == 0
    capsys.readouterr()
    after = set(Path(tempfile.gettempdir()).glob(f"{prefix}*"))
    assert after - before == set(), sorted(p.name for p in after - before)


# ---------------------------------------------------------------------------
# Offline contract: no socket, no response-cache module
# ---------------------------------------------------------------------------


def test_never_touches_the_network_or_the_response_cache(monkeypatch, capsys):
    def _poison(*_args, **_kwargs):
        raise AssertionError("measure_extraction_cache must never open a socket")

    monkeypatch.setattr(socket, "socket", _poison)
    monkeypatch.setattr(socket, "create_connection", _poison)

    assert measure.main(["--documents", "4"]) == 0
    capsys.readouterr()

    source = (
        Path(__file__).parent.parent / "scripts" / "measure_extraction_cache.py"
    ).read_text(encoding="utf-8")
    for banned in (
        "http_client", "polite_session", "cache_store", "odessa_cache",
        "urllib", "requests", "socket", "http",
    ):
        assert f"import {banned}" not in source, banned
        assert f"from {banned}" not in source, banned


def test_docstring_states_the_offline_and_name_free_contract():
    docstring = measure.__doc__ or ""
    lowered = docstring.lower()
    assert "offline" in lowered and "network" in lowered
    assert ".odessa_cache" in docstring
    assert "INV-05" in docstring and "name-free" in lowered
    assert "extraction_cache misses=" in docstring


def test_docstring_record_matches_the_default_corpus():
    """The recorded numbers are a record, not prose: the default run must
    still produce exactly the line the docstring carries, so a corpus or
    accounting change cannot silently strand the record."""
    docstring = measure.__doc__ or ""
    assert "Recorded measurement (M090/S03 T03)" in docstring
    assert (
        "extraction_cache misses=96 hits=96 currsize=96 byte_identical=1"
        in docstring
    )

    record = measure._measure()  # the documented default scale
    assert record["documents"] == 48
    assert (
        record["misses"], record["hits"], record["currsize"],
        record["byte_identical"],
    ) == (96, 96, 96, True)
    assert record["exit_code"] == 0
