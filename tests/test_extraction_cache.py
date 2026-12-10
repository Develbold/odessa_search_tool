"""M090/S03 T02: the persistent cross-run extraction cache, wired up.

The two subject-independent artifacts -- the per-document scan blocks
(``_scan_blocks``) and the parsed family-group sheets
(``_parsed_family_sheets``) -- live behind ``@lru_cache`` memos in a
process.  T02 makes them read and write
``<cache_dir>/extraction_cache/<identity>__<artifact>.json`` when a
``cache_dir`` (the response-cache root) is provided, keyed on
``(document_url, EXTRACTION_CACHE_VERSION, sha256(document_text))``.

A "new process" is simulated by clearing the memos between the cold and
warm passes, exactly as ``tests/conftest.py``'s autouse fixture does
between tests.

INV-05: every name here is drawn from ``scripts/scan_personal_data.py``'s
``SYNTHETIC_POOL``; no real personal data is used, and no personal-data
path is read (fixtures are inline strings, the cache root is
``tmp_path``).
"""

from __future__ import annotations

import dataclasses
import json

import pytest

from odessa_tool import extraction
from odessa_tool.extraction import (
    EXTRACTION_CACHE_SCHEMA,
    ExtractionResult,
    _content_sha256,
    _extraction_cache_entry_path,
    _extraction_cache_identity_key,
    _parsed_family_sheets,
    _parsed_family_sheets_to_dict,
    _scan_blocks,
    _scan_blocks_to_dict,
    extract_relatives,
)

URL_A = "https://example.invalid/doc-a.txt"
URL_B = "https://example.invalid/doc-b.txt"
URL_C = "https://example.invalid/doc-c.txt"

# A one-family sheet: husband/wife/child/grandparents, all synthetic.
DOC_A = (
    "husband:  Mueller      Johann    1880 Friedenstal\n"
    "wife:     Braun        Anna      1884 Arzis\n"
    "children: Karl                   1905\n"
    "father:   Mueller      Peter     1850 Friedenstal\n"
    "mother:   Weber        Maria     1855 Arzis\n"
)

# A two-family compilation: two blocks separated by a blank line, so the
# segmentation produces two parsed blocks (one of which is subject-relative
# to either husband) and the document is genuinely multi-family.
DOC_B = (
    "husband:  Mueller      Johann    1880 Friedenstal\n"
    "wife:     Braun        Anna      1884 Arzis\n"
    "children: Karl                   1905\n"
    "\n"
    "husband:  Dornbrunn    Friedrich 1878 Tarutino\n"
    "wife:     Bergholz     Emma      1882 Tarutino\n"
    "children: Sophie                 1906\n"
)

# No family-sheet block at all: the scan artifact is the only interesting
# one, and the parsed-sheets artifact is a legitimate empty parse.
DOC_C = (
    "Parish register excerpt, Tarutino\n"
    "Mueller, Johann, born 1880 in Friedenstal\n"
    "Braun, Anna, born 1884 in Arzis\n"
)

_DOCS = (DOC_A, DOC_B, DOC_C)
_URLS = (URL_A, URL_B, URL_C)


def _clear_artifact_memos() -> None:
    """Simulate a fresh process: drop the in-process memos (and the disk
    counters, so a warm pass is measured from zero)."""
    extraction._segment_family_group_sheets.cache_clear()
    extraction._parsed_family_sheets.cache_clear()
    extraction._record_context_birth_data.cache_clear()
    extraction._scan_blocks.cache_clear()
    extraction.reset_extraction_cache_stats()


def _persist(
    document_text: str, document_url: str, cache_dir
) -> tuple[tuple, tuple]:
    """Read/write both persisted artifacts for one document."""
    blocks = _scan_blocks(document_text, document_url, cache_dir)
    sheets = _parsed_family_sheets(document_text, document_url, cache_dir)
    return blocks, sheets


def _entry_path(cache_dir, document_url: str, document_text: str, artifact: str):
    return _extraction_cache_entry_path(
        cache_dir,
        _extraction_cache_identity_key(
            document_url, _content_sha256(document_text)
        ),
        artifact,
    )


# ---------------------------------------------------------------------------
# Cold -> warm: the artifacts load from disk instead of recomputing
# ---------------------------------------------------------------------------


def test_cold_pass_misses_and_warm_pass_hits_every_persisted_artifact(tmp_path):
    """N documents persist 2N artifacts (scan blocks + family sheets); a
    fresh process over the same cache root reads all 2N from disk."""
    cold = [_persist(doc, url, tmp_path) for doc, url in zip(_DOCS, _URLS)]

    # Cold: one miss per persisted artifact per document (2N, not N -- each
    # document writes a scan-blocks entry and a family-sheets entry).
    cold_stats = extraction.extraction_cache_stats()
    assert cold_stats == {"hit": 0, "miss": 2 * len(_DOCS), "corrupt": 0}, cold_stats
    for doc, url in zip(_DOCS, _URLS):
        assert _entry_path(tmp_path, url, doc, "scan_blocks").is_file()
        assert _entry_path(tmp_path, url, doc, "family_sheets").is_file()

    _clear_artifact_memos()

    warm = [_persist(doc, url, tmp_path) for doc, url in zip(_DOCS, _URLS)]
    warm_stats = extraction.extraction_cache_stats()
    assert warm_stats == {"hit": 2 * len(_DOCS), "miss": 0, "corrupt": 0}, warm_stats

    assert warm == cold, "a warm artifact must be byte-identical to the cold one"
    for (cold_blocks, cold_sheets), (warm_blocks, warm_sheets) in zip(cold, warm):
        # Not just dataclass equality: the emitted JSON form must match too.
        assert _scan_blocks_to_dict(warm_blocks) == _scan_blocks_to_dict(cold_blocks)
        assert _parsed_family_sheets_to_dict(
            warm_sheets
        ) == _parsed_family_sheets_to_dict(cold_sheets)


def test_repeat_subjects_in_one_process_cost_no_extra_disk_activity(tmp_path):
    """The disk counters count CROSS-RUN activity only: a second subject in
    the same process is an in-process memo hit, not a second disk read."""
    _persist(DOC_B, URL_B, tmp_path)
    assert extraction.extraction_cache_stats() == {"hit": 0, "miss": 2, "corrupt": 0}

    # Same process, memos intact: no new disk activity at all.
    _persist(DOC_B, URL_B, tmp_path)
    assert extraction.extraction_cache_stats() == {"hit": 0, "miss": 2, "corrupt": 0}


def test_extract_relatives_warm_run_reads_both_artifacts_from_disk(tmp_path):
    """The crawl-level seam: the threaded document_url/cache_dir reach both
    memos, so a warm ``extract_relatives`` run over an unchanged document
    loads the artifacts from disk."""
    first = extract_relatives(
        DOC_B, "Johann", "Mueller", URL_B, cache_dir=tmp_path
    )
    assert first.person_facts, "the extraction must really run"
    assert extraction.extraction_cache_stats()["miss"] == 2

    _clear_artifact_memos()

    second = extract_relatives(
        DOC_B, "Johann", "Mueller", URL_B, cache_dir=tmp_path
    )
    stats = extraction.extraction_cache_stats()
    assert stats == {"hit": 2, "miss": 0, "corrupt": 0}, stats
    assert second == first


# ---------------------------------------------------------------------------
# Invalidation: version bump and content change
# ---------------------------------------------------------------------------


def test_version_bump_invalidates_every_entry(tmp_path, monkeypatch):
    _persist(DOC_A, URL_A, tmp_path)
    old_key_path = _entry_path(tmp_path, URL_A, DOC_A, "scan_blocks")
    assert old_key_path.is_file()

    _clear_artifact_memos()
    monkeypatch.setattr(extraction, "EXTRACTION_CACHE_VERSION", "2")

    _persist(DOC_A, URL_A, tmp_path)
    stats = extraction.extraction_cache_stats()
    assert stats == {"hit": 0, "miss": 2, "corrupt": 0}, stats
    # The bump makes a DIFFERENT on-disk identity; nothing was rewritten in
    # place, so the old entries are simply never consulted again.
    new_key_path = _entry_path(tmp_path, URL_A, DOC_A, "scan_blocks")
    assert new_key_path != old_key_path and new_key_path.is_file()


def test_edited_document_invalidates_only_that_document(tmp_path):
    _persist(DOC_A, URL_A, tmp_path)
    _persist(DOC_B, URL_B, tmp_path)

    _clear_artifact_memos()

    # Unchanged document: both artifacts hit.
    _persist(DOC_A, URL_A, tmp_path)
    assert extraction.extraction_cache_stats() == {"hit": 2, "miss": 0, "corrupt": 0}

    # Edited text: a different sha in the key, so both of ITS artifacts miss
    # while the untouched document's entries stay valid.
    edited = DOC_B.replace("Emma", "Ida")
    assert edited != DOC_B
    _persist(edited, URL_B, tmp_path)
    assert extraction.extraction_cache_stats() == {"hit": 2, "miss": 2, "corrupt": 0}
    assert _entry_path(tmp_path, URL_B, edited, "scan_blocks").is_file()


# ---------------------------------------------------------------------------
# Corruption: treated as a miss, never a crash, and healed by the recompute
# ---------------------------------------------------------------------------


def test_unparseable_entry_is_a_corrupt_miss_and_is_healed(tmp_path):
    _persist(DOC_A, URL_A, tmp_path)
    expected_blocks = _scan_blocks(DOC_A, URL_A, tmp_path)

    path = _entry_path(tmp_path, URL_A, DOC_A, "scan_blocks")
    path.write_text("this is not json", encoding="utf-8")

    _clear_artifact_memos()
    assert _scan_blocks(DOC_A, URL_A, tmp_path) == expected_blocks
    stats = extraction.extraction_cache_stats()
    assert stats == {"hit": 0, "miss": 0, "corrupt": 1}, stats

    # The recompute wrote a fresh entry, so the next process hits again.
    _clear_artifact_memos()
    assert _scan_blocks(DOC_A, URL_A, tmp_path) == expected_blocks
    assert extraction.extraction_cache_stats() == {"hit": 1, "miss": 0, "corrupt": 0}


def test_schema_mismatched_payload_is_a_corrupt_miss(tmp_path):
    """A well-formed envelope whose payload the strict serializer refuses is
    corrupt, not a half-artifact: the artifact is recomputed."""
    sha = _content_sha256(DOC_A)
    identity = _extraction_cache_identity_key(URL_A, sha)
    path = _extraction_cache_entry_path(tmp_path, identity, "family_sheets")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema": EXTRACTION_CACHE_SCHEMA,
                "source_sha256": sha,
                "document_url": URL_A,
                # Not a list of [block_lines, sheet] entries.
                "family_sheets": {"bogus": True},
            }
        ),
        encoding="utf-8",
    )

    assert _parsed_family_sheets(DOC_A, URL_A, tmp_path) == _parsed_family_sheets(
        DOC_A, URL_A, None
    )
    assert extraction.extraction_cache_stats() == {
        "hit": 0,
        "miss": 0,
        "corrupt": 1,
    }


def test_an_unusable_cache_directory_never_breaks_extraction(tmp_path):
    """Q5: a filesystem failure on either side (read or write) degrades to a
    warning and the computed artifact, never an exception."""
    root = tmp_path / "cache-root"
    root.mkdir()
    # ``extraction_cache`` as a regular file makes every read raise and every
    # mkdir/write fail.
    (root / "extraction_cache").write_text("not a directory", encoding="utf-8")

    blocks = _scan_blocks(DOC_A, URL_A, root)
    assert blocks == _scan_blocks(DOC_A, URL_A, None)
    assert extraction.extraction_cache_stats()["hit"] == 0
    assert extraction.extraction_cache_stats()["corrupt"] == 1


def test_a_foreign_artifact_file_in_the_slot_is_refused(tmp_path):
    """A family-sheets entry copied into the scan-blocks slot is refused on
    read (the artifact name is part of the entry), so it is a miss rather
    than a wrong artifact."""
    _persist(DOC_A, URL_A, tmp_path)
    sheets_path = _entry_path(tmp_path, URL_A, DOC_A, "family_sheets")
    blocks_path = _entry_path(tmp_path, URL_A, DOC_A, "scan_blocks")
    blocks_path.write_text(sheets_path.read_text(encoding="utf-8"), encoding="utf-8")

    _clear_artifact_memos()
    assert _scan_blocks(DOC_A, URL_A, tmp_path) == _scan_blocks(DOC_A, URL_A, None)
    assert extraction.extraction_cache_stats()["corrupt"] >= 1


# ---------------------------------------------------------------------------
# --no-cache: cache_dir=None performs no disk I/O
# ---------------------------------------------------------------------------


def test_cache_dir_none_reads_and_writes_nothing(tmp_path):
    _persist(DOC_A, URL_A, tmp_path)
    entry_dir = tmp_path / "extraction_cache"
    seeded = {p.name: p.read_bytes() for p in sorted(entry_dir.iterdir())}
    assert len(seeded) == 2

    _clear_artifact_memos()

    result = extract_relatives(DOC_A, "Johann", "Mueller", URL_A)
    assert isinstance(result, ExtractionResult) and result.person_facts

    assert extraction.extraction_cache_stats() == {"hit": 0, "miss": 0, "corrupt": 0}
    assert {p.name: p.read_bytes() for p in sorted(entry_dir.iterdir())} == seeded
    assert not (tmp_path / "extraction_cache.json").exists()


def test_cache_dir_none_creates_no_directory(tmp_path):
    root = tmp_path / "cache-root"
    assert not root.exists()
    _persist(DOC_A, URL_A, None)
    assert not root.exists()


# ---------------------------------------------------------------------------
# INV-01: subject-relative output is unchanged cold vs warm
# ---------------------------------------------------------------------------


def _assert_dump_equal(cold: ExtractionResult, warm: ExtractionResult) -> None:
    assert cold == warm
    assert repr(dataclasses.asdict(cold)) == repr(dataclasses.asdict(warm))


def test_inv_01_multi_family_sheet_is_byte_identical_cold_and_warm(tmp_path):
    """Only the SUBJECT-INDEPENDENT artifacts are persisted: the subject-
    relative selection the multi-family sheet drives (INV-01) is recomputed
    per subject and must be byte-identical on a warm run."""
    subjects = (("Johann", "Mueller"), ("Friedrich", "Dornbrunn"))

    cold = [
        extract_relatives(DOC_B, given, surname, URL_B, cache_dir=tmp_path)
        for given, surname in subjects
    ]
    assert cold[0].person_facts and cold[1].person_facts

    _clear_artifact_memos()

    warm = [
        extract_relatives(DOC_B, given, surname, URL_B, cache_dir=tmp_path)
        for given, surname in subjects
    ]
    for cold_result, warm_result in zip(cold, warm):
        _assert_dump_equal(cold_result, warm_result)

    stats = extraction.extraction_cache_stats()
    assert stats["hit"] == 2, stats
    assert stats["miss"] == 0 and stats["corrupt"] == 0, stats


def test_inv_01_subject_relative_selection_differs_per_subject_from_one_parse(
    tmp_path,
):
    """The persisted artifact is subject-independent: two subjects reading
    one document share the SAME on-disk parse yet emit different families
    (INV-01's subject-relative extraction)."""
    johann = extract_relatives(DOC_B, "Johann", "Mueller", URL_B, cache_dir=tmp_path)
    friedrich = extract_relatives(
        DOC_B, "Friedrich", "Dornbrunn", URL_B, cache_dir=tmp_path
    )

    johann_spouses = {rc.raw_name for rc in johann.relatives if rc.relation_type == "spouse"}
    friedrich_spouses = {
        rc.raw_name for rc in friedrich.relatives if rc.relation_type == "spouse"
    }
    assert any("Anna" in n for n in johann_spouses), johann_spouses
    assert any("Emma" in n for n in friedrich_spouses), friedrich_spouses
    # The other family's wife is never attributed to this subject (INV-01).
    assert not any("Emma" in n for n in johann_spouses), johann_spouses
    assert not any("Anna" in n for n in friedrich_spouses), friedrich_spouses

    # One document, one persisted family-sheets entry.
    entry_dir = tmp_path / "extraction_cache"
    family_entries = [p for p in entry_dir.iterdir() if p.name.endswith("__family_sheets.json")]
    assert len(family_entries) == 1


# ---------------------------------------------------------------------------
# Q6: load profile -- the cache bounds recomputation, not request volume
# ---------------------------------------------------------------------------


def test_artifact_files_are_one_per_document_and_independent_of_subject_count(
    tmp_path,
):
    """Load dimension: the on-disk artifact count grows with distinct
    documents (2 files each), never with the subject count -- N subjects
    over one document add no files after the first."""
    subjects = (
        ("Johann", "Mueller"),
        ("Anna", "Braun"),
        ("Karl", "Mueller"),
        ("Peter", "Mueller"),
        ("Maria", "Weber"),
        ("Friedrich", "Dornbrunn"),
    )
    for given, surname in subjects:
        extract_relatives(DOC_B, given, surname, URL_B, cache_dir=tmp_path)

    names = sorted(p.name for p in (tmp_path / "extraction_cache").iterdir())
    assert len(names) == 2, names


# ---------------------------------------------------------------------------
# The artifact must preserve the parse's shared-row object graph
#
# A disk round trip that duplicated rows would be value-equal yet change
# emission: the crawl keys row dedupe on ``id()``
# (``_record_context_birth_data``'s ``fed`` set, ``_family_sheet_candidates``'
# ``_indexed_row_ids``). Measured failure before the identity-preserving
# serializer: a warm run linked a partially-named parent to 0 of her 2
# placeholder children while the cold run linked both.
# ---------------------------------------------------------------------------

_PARTIAL_PARENT_TEXT = (
    "husband:   Kessler         Wilhelm          1865 Arzis\n"
    "wife:      Kessler         ?                1870 Arzis\n"
    "children:  Unknown         1898 Arzis\n"
    "           Unknown         1902 Arzis\n"
)


def test_disk_roundtrip_preserves_shared_row_identity():
    parsed = _parsed_family_sheets(_PARTIAL_PARENT_TEXT)
    payload = extraction._parsed_family_sheets_to_dict(parsed)
    restored = extraction._parsed_family_sheets_from_dict(
        json.loads(json.dumps(payload))
    )
    assert restored == parsed

    original_sheet = parsed[0][1]
    restored_sheet = restored[0][1]
    assert original_sheet is not None and restored_sheet is not None
    assert restored_sheet.husbands[0] is restored_sheet.couples[0].husband
    assert all(
        restored_child is original_couple_child
        for restored_child, original_couple_child in zip(
            restored_sheet.children, restored_sheet.couples[0].children
        )
    )


def test_warm_crawl_matches_cold_crawl_byte_for_byte(monkeypatch, tmp_path):
    """The slice demo at the crawl seam: a cold run and a warm (memo-cleared)
    run over the same cache root produce byte-identical GEDCOM exports, and
    the warm run is served by disk hits."""

    from odessa_tool import crawl
    from odessa_tool.config import CrawlConfig
    from odessa_tool.gedcom_export import write_gedcom
    from odessa_tool.models import SearchHit

    doc_url = "https://example.invalid/partial_parent_edge.txt"
    full_parent = ("Wilhelm", "Kessler")

    monkeypatch.setattr(crawl, "discover_form", lambda session, logger: {})
    monkeypatch.setattr(
        crawl,
        "search_all_categories",
        lambda session, form_config, given, surname, logger, village_filter,
        max_hits, state=None: (
            [SearchHit(document_url=doc_url, snippet=_PARTIAL_PARENT_TEXT)]
            if (given, surname) == full_parent
            else []
        ),
    )
    monkeypatch.setattr(
        crawl,
        "fetch_document",
        lambda session, url, logger: (
            _PARTIAL_PARENT_TEXT if url == doc_url else ""
        ),
    )

    def _run() -> bytes:
        config = CrawlConfig(
            given_name=full_parent[0],
            surname=full_parent[1],
            max_tree_search_depth=0,
            max_requests=10,
            contact="test@example.invalid",
            cache_dir=tmp_path,
        )
        graph = crawl.run_crawl(config, __import__("logging").getLogger("test"))
        out = tmp_path / f"out-{len(list(tmp_path.glob('out-*.ged')))}.ged"
        write_gedcom(graph, out)
        return out.read_bytes()

    cold = _run()
    cold_stats = extraction.extraction_cache_stats()
    assert cold_stats["miss"] == 2, cold_stats

    _clear_artifact_memos()

    warm = _run()
    warm_stats = extraction.extraction_cache_stats()
    assert warm_stats == {"hit": 2, "miss": 0, "corrupt": 0}, warm_stats
    assert warm == cold, "the warm replay must export byte-identically"
    # The defect this pins: the warm parse must still link BOTH placeholder
    # children (identity-keyed dedupe across the shared rows).
    assert warm.count(b"FAMC") == cold.count(b"FAMC") >= 2
