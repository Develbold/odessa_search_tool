"""Tests for the parsed-document cache in ``odessa_tool/non_bessarabian.py``
(M053/S02/T02).

The cache is an optimisation, so every test here is about *not* changing the
answer: the same document must produce the same records whether they came from
a parser, the in-process LRU or an on-disk JSON entry.  Invalidation is
deliberately implicit -- the key is ``(document_url, parser_version,
sha256(document_text))``, so a version bump, a changed document or a moved URL
is simply a different key.

Fixtures are synthetic (INV-05): the shape follows the REG-FM column header
documented in ``docs/vital_record_formats.md``; the names come from the
committed synthetic pool and the place is invented.  No test touches the
network, and no test depends on a pre-existing ``.odessa_cache``.
"""

from __future__ import annotations

import hashlib
import json
import logging

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool.non_bessarabian import (
    DocumentFormat,
    ParsedDocument,
    ParsedRecord,
    REFUSAL_EMPTY_DOCUMENT,
    REFUSAL_NO_PARSER,
    REFUSAL_PARSER_ERROR,
)

DOC_URL = "https://example.invalid/testdorf/births.txt"
OTHER_URL = "https://example.invalid/testdorf/deaths.txt"

REG_FM_TEXT = """\
Testdorf Birth Records, 1900-1910

Last, First                  Date          Year   Place        Father       Mother

Mustermann, Anna            1 Jan 1905   1905   Testdorf     Johann       Mueller, Maria
Mueller, Johann             2 Feb 1906   1906   Testdorf     Karl         Weber, Anna
Weber, Maria                3 Mar 1907   1907   Testdorf     Gustav       Adler, Elisabeth
"""

#: A recognised EWZ table whose three data rows are below the hybrid
#: splitter's minimum, so the registered EWZ parser refuses it by name.
EWZ_SHORT_TEXT = """\
Testdorf Resettlement Index

Last, First                  D/M       Year   Birth Place        Film             Frame   Remarks

Mustermann, Anna            1 Jan 1902 1902  Testdorf          A1234EWZ50-E062   2578    note
Mueller, Johann             2 Feb 1903 1903  Testdorf          A1234EWZ50-E061   1698    note
Weber, Maria                3 Mar 1904 1904  Testdorf          A1234EWZ50-E060   1228    note
"""

SUBJECT_RECORDS = (
    ParsedRecord(
        row_index=6,
        raw_line=(
            "Mustermann, Anna            1 Jan 1905   1905   Testdorf     "
            "Johann       Mueller, Maria"
        ),
        kind="birth",
        name="Mustermann, Anna",
        birth_date="1 Jan 1905",
        birth_place="Testdorf",
        father="Johann",
        mother="Mueller, Maria",
    ),
    ParsedRecord(
        row_index=7,
        raw_line=(
            "Mueller, Johann             2 Feb 1906   1906   Testdorf     "
            "Karl         Weber, Anna"
        ),
        kind="birth",
        name="Mueller, Johann",
        birth_date="2 Feb 1906",
        birth_place="Testdorf",
        father="Karl",
        mother="Weber, Anna",
    ),
)


class CountingParser:
    """A parser that counts how often it actually ran and can fail on demand.

    The count is the assertion surface for every hit: a cache hit means the
    parser was *not* called again.
    """

    def __init__(self, records=SUBJECT_RECORDS, error: Exception | None = None):
        self.records = tuple(records)
        self.error = error
        self.calls = 0

    def __call__(self, text: str):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.records


@pytest.fixture(autouse=True)
def isolated_registry_and_cache():
    """Snapshot/restore the parser table and reset the memo between tests.

    The registry and the LRU are process-global by design (the crawl is one
    process and one cache directory), so each test starts from a known state
    and leaves the next test the state it found.
    """
    saved = {fmt: nb._PARSERS[fmt] for fmt in nb.registered_formats()}
    for fmt in nb.registered_formats():
        nb.unregister_parser(fmt)
    nb.clear_parsed_document_cache()
    nb.reset_parsed_cache_stats()
    try:
        yield
    finally:
        for fmt in nb.registered_formats():
            nb.unregister_parser(fmt)
        nb._PARSERS.update(saved)
        nb.clear_parsed_document_cache()
        nb.reset_parsed_cache_stats()


def _entry_path(tmp_path, *, url: str = DOC_URL, version: str | None = None):
    version = nb.PARSER_VERSION if version is None else version
    key = nb.parsed_cache_key(url, version, REG_FM_TEXT)
    return tmp_path / nb.PARSED_CACHE_DIRNAME / f"{key}.json"


def _parse(cache_dir=None, **kwargs):
    return nb.parse_document_cached(
        REG_FM_TEXT, DOC_URL, cache_dir=cache_dir, **kwargs
    )


# ---------------------------------------------------------------------------
# Key identity
# ---------------------------------------------------------------------------


def test_cache_key_is_deterministic():
    key = nb.parsed_cache_key(DOC_URL, nb.PARSER_VERSION, REG_FM_TEXT)
    assert key == nb.parsed_cache_key(DOC_URL, nb.PARSER_VERSION, REG_FM_TEXT)
    assert len(key) == 64
    int(key, 16)  # a hex digest, so no path sanitisation is ever needed


def test_cache_key_changes_with_each_identity_component():
    base = nb.parsed_cache_key(DOC_URL, nb.PARSER_VERSION, REG_FM_TEXT)
    keys = {
        base,
        nb.parsed_cache_key(OTHER_URL, nb.PARSER_VERSION, REG_FM_TEXT),
        nb.parsed_cache_key(DOC_URL, "999", REG_FM_TEXT),
        nb.parsed_cache_key(DOC_URL, nb.PARSER_VERSION, REG_FM_TEXT + "\n"),
    }
    assert len(keys) == 4


def test_document_content_hash_is_the_plain_sha256_of_the_text():
    assert nb.document_content_hash(REG_FM_TEXT) == hashlib.sha256(
        REG_FM_TEXT.encode("utf-8")
    ).hexdigest()
    # A missing document hashes like the empty one: both detect as empty.
    assert nb.document_content_hash(None) == nb.document_content_hash("")


# ---------------------------------------------------------------------------
# Hits: memory first, disk second
# ---------------------------------------------------------------------------


def test_second_call_is_a_memory_hit_and_does_not_reparse(tmp_path):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)

    first, first_hit = _parse(tmp_path)
    second, second_hit = _parse(tmp_path)

    assert parser.calls == 1
    assert first_hit is False
    assert second_hit is True
    # Byte-identical on the second call: the cached records rebuild the same
    # frozen dataclass, records and provenance included.
    assert first == second
    stats = nb.parsed_cache_stats()
    assert stats["hit"] == 1
    assert stats["miss"] == 1
    assert stats["memory_entries"] == 1


def test_disk_entry_survives_a_memory_clear(tmp_path):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)

    first, _ = _parse(tmp_path)
    entry = _entry_path(tmp_path)
    assert entry.is_file()
    assert entry.name == (
        nb.parsed_cache_key(DOC_URL, nb.PARSER_VERSION, REG_FM_TEXT) + ".json"
    )

    nb.clear_parsed_document_cache()
    assert nb.parsed_cache_stats()["memory_entries"] == 0
    second, hit = _parse(tmp_path)

    assert hit is True
    assert parser.calls == 1
    assert second == first


def test_cache_writes_only_the_parsed_documents_subdirectory(tmp_path):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)
    sentinel = tmp_path / "response-entry.json.gz"
    sentinel.write_bytes(b"the response cache owns this")

    _parse(tmp_path)

    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "parsed_documents",
        "response-entry.json.gz",
    ]
    # The response cache is a different store and is never mutated here.
    assert sentinel.read_bytes() == b"the response cache owns this"


def test_cache_file_bytes_are_deterministic(tmp_path):
    nb.register_parser(DocumentFormat.REG_FM, CountingParser())
    _parse(tmp_path)
    entry = _entry_path(tmp_path)
    first_bytes = entry.read_bytes()

    nb.clear_parsed_document_cache()
    entry.unlink()
    _parse(tmp_path)

    assert entry.read_bytes() == first_bytes


# ---------------------------------------------------------------------------
# Invalidation: every identity component is a miss, with no bookkeeping
# ---------------------------------------------------------------------------


def test_parser_version_bump_is_a_miss_and_reparses(tmp_path):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)

    _, first_hit = _parse(tmp_path, parser_version="1")
    second, second_hit = _parse(tmp_path, parser_version="2")

    assert first_hit is False
    assert second_hit is False
    assert parser.calls == 2
    assert second.parser_version == "2"
    assert _entry_path(tmp_path, version="1").is_file()
    assert _entry_path(tmp_path, version="2").is_file()


def test_content_hash_change_is_a_miss_and_reparses(tmp_path):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)

    _parse(tmp_path)
    changed = REG_FM_TEXT + "\nAdler, Karl                 4 Apr 1908   1908   Testdorf     Otto         Falk, Ida\n"
    second, hit = nb.parse_document_cached(
        changed, DOC_URL, cache_dir=tmp_path
    )

    assert hit is False
    assert parser.calls == 2
    assert second.format is DocumentFormat.REG_FM
    assert nb.parsed_cache_stats()["memory_entries"] == 2


def test_url_change_is_a_miss_even_with_identical_content(tmp_path):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)

    _parse(tmp_path)
    second, hit = nb.parse_document_cached(
        REG_FM_TEXT, OTHER_URL, cache_dir=tmp_path
    )

    assert hit is False
    assert parser.calls == 2
    assert second.document_url == OTHER_URL
    assert _entry_path(tmp_path, url=OTHER_URL).is_file()


# ---------------------------------------------------------------------------
# Corrupt and foreign entries: warn, miss, re-parse, never trust
# ---------------------------------------------------------------------------


def test_corrupt_entry_is_a_warning_miss_and_is_healed(tmp_path, caplog):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)
    entry = _entry_path(tmp_path)
    entry.parent.mkdir(parents=True)
    entry.write_text("{ this is not json", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="odessa"):
        parsed, hit = _parse(tmp_path)

    assert hit is False
    assert parser.calls == 1
    assert parsed.records == SUBJECT_RECORDS
    assert "parsed-document cache corrupt" in caplog.text
    assert nb.parsed_cache_stats()["corrupt"] == 1

    # The failed read still healed the slot on the write path.
    payload = json.loads(entry.read_text(encoding="utf-8"))
    assert payload["source_sha256"] == nb.document_content_hash(REG_FM_TEXT)
    _, second_hit = _parse(tmp_path)
    assert second_hit is True
    assert parser.calls == 1


def _valid_payload() -> dict:
    return {
        "schema": nb.PARSED_CACHE_SCHEMA,
        "format": DocumentFormat.REG_FM.value,
        "parser_version": nb.PARSER_VERSION,
        "source_sha256": nb.document_content_hash(REG_FM_TEXT),
        "document_url": DOC_URL,
        "refusal_reason": None,
        "header_line_index": 2,
        "records": [
            {
                "row_index": 0,
                "raw_line": "Mustermann, Anna  1 Jan 1905  Testdorf",
                "role": "person",
                "kind": "birth",
                "name": "Mustermann, Anna",
                "sex": None,
                "birth_date": "1 Jan 1905",
                "birth_place": "Testdorf",
                "death_date": None,
                "death_place": None,
                "father": None,
                "mother": None,
                "spouse": None,
                "child": None,
                "event_date": None,
                "event_place": None,
            }
        ],
    }


CORRUPT_PAYLOADS = {
    "wrong-schema": lambda p: {**p, "schema": 0},
    "wrong-source-hash": lambda p: {**p, "source_sha256": "0" * 64},
    "wrong-parser-version": lambda p: {**p, "parser_version": "0"},
    "wrong-url": lambda p: {**p, "document_url": OTHER_URL},
    "unknown-format": lambda p: {**p, "format": "NOT-A-FORMAT"},
    "records-not-a-list": lambda p: {**p, "records": {}},
    "unknown-record-field": lambda p: {
        **p,
        "records": [{**p["records"][0], "invented": "value"}],
    },
    "record-row-index-not-int": lambda p: {
        **p,
        "records": [{**p["records"][0], "row_index": "0"}],
    },
    "record-line-not-str": lambda p: {
        **p,
        "records": [{**p["records"][0], "raw_line": 17}],
    },
    "header-index-not-int": lambda p: {**p, "header_line_index": "2"},
    "top-level-not-object": lambda p: [p],
}


@pytest.mark.parametrize("case", sorted(CORRUPT_PAYLOADS))
def test_untrusted_entry_payloads_are_skipped_with_a_warning(
    tmp_path, caplog, case
):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)
    entry = _entry_path(tmp_path)
    entry.parent.mkdir(parents=True)
    entry.write_text(
        json.dumps(CORRUPT_PAYLOADS[case](_valid_payload())), encoding="utf-8"
    )

    with caplog.at_level(logging.WARNING, logger="odessa"):
        parsed, hit = _parse(tmp_path)

    assert hit is False
    assert parser.calls == 1
    assert parsed.records == SUBJECT_RECORDS
    assert "parsed-document cache corrupt" in caplog.text
    assert nb.parsed_cache_stats()["corrupt"] == 1


def test_valid_entry_payload_round_trips_exactly(tmp_path):
    """The writer's own payload is accepted: the corrupt matrix proves the
    checks bite, this proves they do not reject honest entries."""

    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)
    first, _ = _parse(tmp_path)
    payload = json.loads(_entry_path(tmp_path).read_text(encoding="utf-8"))

    nb.clear_parsed_document_cache()
    second, hit = _parse(tmp_path)

    assert hit is True
    assert second == first
    assert payload["records"][0]["raw_line"] == first.records[0].raw_line


def test_unwritable_cache_dir_warns_and_still_returns_records(
    tmp_path, caplog
):
    """A filesystem failure is a lost optimisation, never a lost document."""

    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)
    (tmp_path / nb.PARSED_CACHE_DIRNAME).write_text(
        "a regular file where the cache directory belongs", encoding="utf-8"
    )

    with caplog.at_level(logging.WARNING, logger="odessa"):
        parsed, hit = _parse(tmp_path)

    assert hit is False
    assert parser.calls == 1
    assert parsed.records == SUBJECT_RECORDS
    assert "parsed-document cache write failed" in caplog.text
    assert "Mustermann" not in caplog.text
    # The in-process entry still served the next call.
    _, second_hit = _parse(tmp_path)
    assert second_hit is True
    assert parser.calls == 1


def test_unreadable_entry_warns_and_reparses(tmp_path, caplog):
    """An entry that cannot be read is a miss, not an error."""

    import os

    if os.geteuid() == 0:  # root reads a 0o000 file; the branch is untestable
        pytest.skip("permission-based read failure needs a non-root user")

    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)
    _parse(tmp_path)
    entry = _entry_path(tmp_path)
    entry.chmod(0o000)
    nb.clear_parsed_document_cache()
    try:
        with caplog.at_level(logging.WARNING, logger="odessa"):
            parsed, hit = _parse(tmp_path)
    finally:
        entry.chmod(0o644)

    assert hit is False
    assert parser.calls == 2
    assert parsed.records == SUBJECT_RECORDS
    assert "parsed-document cache unreadable" in caplog.text
    assert nb.parsed_cache_stats()["corrupt"] == 1


# ---------------------------------------------------------------------------
# The disable path and the registry-dependent refusals
# ---------------------------------------------------------------------------


def test_cache_dir_none_disables_the_cache_entirely(tmp_path):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)

    first, first_hit = _parse(None)
    second, second_hit = _parse(None)

    assert parser.calls == 2
    assert first_hit is False
    assert second_hit is False
    assert first == second
    stats = nb.parsed_cache_stats()
    assert stats["hit"] == 0
    assert stats["miss"] == 2
    assert stats["memory_entries"] == 0
    assert list(tmp_path.iterdir()) == []


def test_unknown_document_refusal_is_cached(tmp_path):
    first, first_hit = nb.parse_document_cached("", DOC_URL, cache_dir=tmp_path)
    second, second_hit = nb.parse_document_cached("", DOC_URL, cache_dir=tmp_path)

    assert first.format is DocumentFormat.UNKNOWN
    assert first.refusal_reason == REFUSAL_EMPTY_DOCUMENT
    assert first_hit is False
    assert second_hit is True
    assert second == first


def test_no_parser_refusal_is_never_cached(tmp_path):
    """The registry is process state, not document content: a parser
    registered after a refusal must take effect on the very next call."""

    first, first_hit = _parse(tmp_path)
    second, second_hit = _parse(tmp_path)

    assert first.refusal_reason == REFUSAL_NO_PARSER
    assert first.records == ()
    assert first_hit is False
    assert second_hit is False
    assert not (tmp_path / nb.PARSED_CACHE_DIRNAME).exists()

    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)
    parsed, hit = _parse(tmp_path)
    assert hit is False
    assert parser.calls == 1
    assert parsed.records == SUBJECT_RECORDS


def test_parser_refusal_is_named_and_cached(tmp_path):
    """A ``ParsingRefusal`` names a property of the document, not of the
    process, so -- unlike ``no-parser-registered``/``parser-error`` -- it is
    cached: re-reading the same bytes cannot change the answer."""
    nb.register_parser(DocumentFormat.EWZ, nb._parse_ewz_records)

    first, first_hit = nb.parse_document_cached(
        EWZ_SHORT_TEXT, DOC_URL, cache_dir=tmp_path
    )
    second, second_hit = nb.parse_document_cached(
        EWZ_SHORT_TEXT, DOC_URL, cache_dir=tmp_path
    )

    assert first.format is DocumentFormat.EWZ
    assert first.refusal_reason == nb.REFUSAL_EWZ_COLUMNS
    assert first.records == ()
    assert first_hit is False
    assert second_hit is True
    assert second == first
    assert (tmp_path / nb.PARSED_CACHE_DIRNAME).is_dir()


def test_parser_error_refusal_is_never_cached(tmp_path):
    parser = CountingParser(error=RuntimeError("boom"))
    nb.register_parser(DocumentFormat.REG_FM, parser)

    first, first_hit = _parse(tmp_path)
    second, second_hit = _parse(tmp_path)

    assert first.refusal_reason == REFUSAL_PARSER_ERROR
    assert first.records == ()
    assert first_hit is False
    assert second_hit is False
    assert parser.calls == 2
    assert not (tmp_path / nb.PARSED_CACHE_DIRNAME).exists()


# ---------------------------------------------------------------------------
# Bounded memory
# ---------------------------------------------------------------------------


def test_memory_cache_is_bounded_and_evicts_least_recently_used(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(nb, "_MEMORY_CACHE_MAX_ENTRIES", 2)
    # Memory-only: a no-op disk writer keeps the eviction assertion about the
    # LRU itself rather than a disk replay.
    monkeypatch.setattr(nb, "_write_disk_entry", lambda *args, **kwargs: None)
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)

    texts = [REG_FM_TEXT]
    texts.append(REG_FM_TEXT + "\nExtra line A\n")
    texts.append(REG_FM_TEXT + "\nExtra line B\n")
    for text in texts:
        nb.parse_document_cached(text, DOC_URL, cache_dir=tmp_path)

    assert nb.parsed_cache_stats()["memory_entries"] == 2
    assert parser.calls == 3

    # The first document was the least recently used, so it re-parses.
    _, hit = nb.parse_document_cached(texts[0], DOC_URL, cache_dir=tmp_path)
    assert hit is False
    assert parser.calls == 4
    assert nb.parsed_cache_stats()["memory_entries"] == 2


# ---------------------------------------------------------------------------
# The extraction seam reports the cache outcome
# ---------------------------------------------------------------------------


def test_candidates_report_cache_hit_and_log_it(tmp_path, caplog):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)

    with caplog.at_level(logging.DEBUG, logger="odessa"):
        first = nb.non_bessarabian_candidates(
            REG_FM_TEXT, "Anna", "Mustermann", DOC_URL, cache_dir=tmp_path
        )
        second = nb.non_bessarabian_candidates(
            REG_FM_TEXT, "Anna", "Mustermann", DOC_URL, cache_dir=tmp_path
        )

    assert parser.calls == 1
    assert first.cache_hit is False
    assert second.cache_hit is True
    assert len(first.person_facts) == 1
    assert second.person_facts == first.person_facts
    assert second.parent_child_facts == first.parent_child_facts
    assert "non-bessarabian document" in caplog.text
    assert "cache=miss" in caplog.text
    assert "cache=hit" in caplog.text
    # Provenance only: the per-document line never carries a name.
    assert "Mustermann" not in caplog.text
    assert "Mueller" not in caplog.text


def test_candidates_without_a_cache_dir_never_hit(tmp_path):
    parser = CountingParser()
    nb.register_parser(DocumentFormat.REG_FM, parser)

    first = nb.non_bessarabian_candidates(
        REG_FM_TEXT, "Anna", "Mustermann", DOC_URL
    )
    second = nb.non_bessarabian_candidates(
        REG_FM_TEXT, "Anna", "Mustermann", DOC_URL
    )

    assert first.cache_hit is False
    assert second.cache_hit is False
    assert parser.calls == 2
    assert second.person_facts == first.person_facts


def test_cached_document_is_a_parsed_document_with_provenance(tmp_path):
    """The cache returns the same type the parse path returns, so the seam
    needs no cache-specific branch."""

    nb.register_parser(DocumentFormat.REG_FM, CountingParser())
    first, _ = _parse(tmp_path)
    second, _ = _parse(tmp_path)

    assert isinstance(first, ParsedDocument)
    assert isinstance(second, ParsedDocument)
    assert second.format is DocumentFormat.REG_FM
    assert second.parser_version == nb.PARSER_VERSION
    assert second.document_url == DOC_URL
    assert second.refusal_reason is None
    assert isinstance(second.records, tuple)
    assert all(isinstance(r, ParsedRecord) for r in second.records)
