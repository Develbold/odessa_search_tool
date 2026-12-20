"""Strict serialization and disk-store tests for the persistent extraction
cache (M090/S03/T01).

INV-05: every name and place below is drawn from the committed synthetic
lexicon (``scripts/scan_personal_data.py``'s ``SYNTHETIC_POOL_*``) -- there
is no real personal data in this file.

The cache is additive and unwired in T01: nothing in the crawl reads or
writes it yet, so these tests are the whole contract. They pin (a) each
serializer's byte-identical round trip, (b) its strict rejection of any
payload the writer did not produce (unknown keys, wrong types, malformed
containers -- never silently dropped), and (c) the disk layer's
miss/corrupt/write-failure behaviour: a bad entry or a failed write is a
miss and a name-free warning, never an exception.
"""

import json
from dataclasses import fields

import pytest

import odessa_tool.extraction as extraction
from odessa_tool.extraction import (
    EXTRACTION_CACHE_SCHEMA,
    _COUPLE_FIELDS,
    _FAMILY_SHEET_FIELDS,
    _PERSON_ROW_BOOL_FIELDS,
    _PERSON_ROW_DEATH_CONTEXT_FIELDS,
    _PERSON_ROW_STR_FIELDS,
    _Couple,
    _FamilySheet,
    _PersonRow,
    _content_sha256,
    _couple_from_dict,
    _couple_to_dict,
    _death_context_from_dict,
    _death_context_to_dict,
    _extraction_cache_entry_path,
    _extraction_cache_identity_key,
    _family_sheet_from_dict,
    _family_sheet_to_dict,
    _parsed_family_sheets,
    _parsed_family_sheets_from_dict,
    _parsed_family_sheets_to_dict,
    _parse_family_group_sheet_block,
    _person_row_from_dict,
    _person_row_to_dict,
    _read_extraction_entry,
    _scan_blocks,
    _scan_blocks_from_dict,
    _scan_blocks_to_dict,
    _write_extraction_entry,
    extraction_cache_stats,
    reset_extraction_cache_stats,
)
from odessa_tool.models import DeathContext

URL = "https://example.invalid/collections/families/synthetic.txt"

#: A two-block synthetic Koblenz-style family-group table.
DOCUMENT = (
    "Collection header prose, ignored by the sheet parser.\n"
    "husband:   Mustermann     Karl     1870 Friedenstal\n"
    "wife:      Mueller        Anna     1872 Arzis\n"
    "children:  Mustermann     Otto     1895 Friedenstal\n"
    "father:    Mustermann     Jakob    1840 Friedenstal\n"
    "mother:    Weber          Maria    1844 Arzis\n"
    "\n"
    "husband:   Quellenfeld    Emil     1880 Arzis\n"
    "wife:      Dornbrunn      Ida      1883 Arzis\n"
    "father:    Quellenfeld    Georg    1850 Friedenstal\n"
    "mother:    Bergholz       Eva      1853 Arzis\n"
)


def _assert_roundtrip(obj, to_dict, from_dict):
    """Round trip through real JSON text, byte-identical on the way back."""
    payload = to_dict(obj)
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    decoded = json.loads(encoded)
    assert from_dict(decoded) == obj
    assert (
        json.dumps(to_dict(from_dict(decoded)), sort_keys=True, ensure_ascii=False)
        == encoded
    )


# ---------------------------------------------------------------------------
# Field coverage: a serializer table must not silently omit a dataclass field
# ---------------------------------------------------------------------------


def test_person_row_serializer_covers_every_dataclass_field():
    declared = (
        set(_PERSON_ROW_STR_FIELDS)
        | set(_PERSON_ROW_BOOL_FIELDS)
        | set(_PERSON_ROW_DEATH_CONTEXT_FIELDS)
    )
    assert declared == {f.name for f in fields(_PersonRow)}


def test_couple_serializer_covers_every_dataclass_field():
    assert set(_couple_to_dict(_Couple())) == set(_COUPLE_FIELDS)
    assert set(_COUPLE_FIELDS) == {f.name for f in fields(_Couple)}


def test_family_sheet_serializer_covers_every_dataclass_field():
    assert set(_family_sheet_to_dict(_FamilySheet())) == set(_FAMILY_SHEET_FIELDS)
    assert set(_FAMILY_SHEET_FIELDS) == {f.name for f in fields(_FamilySheet)}


# ---------------------------------------------------------------------------
# Round trips
# ---------------------------------------------------------------------------


def test_death_context_roundtrip():
    for context in (
        DeathContext(war="World War I", kind="killed", year="1918"),
        DeathContext(war="World War II", kind="missing", year=None),
    ):
        _assert_roundtrip(context, _death_context_to_dict, _death_context_from_dict)


def test_person_row_roundtrip_with_every_field_populated():
    row = _PersonRow(
        given="Anna",
        surname="Mustermann",
        birth_year="1872",
        birth_place="Arzis",
        death_year="1944",
        death_place="Friedenstal",
        sex="F",
        marriage_year="1893",
        marriage_place="Arzis",
        death_context=DeathContext(war="World War I", kind="died", year="1918"),
        death_context_remark="d. in WW",
        raw="children:  Mustermann     Anna     1872 Arzis    d. in WW",
        spouse_remark_name="Otto Mustermann",
        spouse_death_year="1940",
        spouse_death_place="Arzis",
        marriage_remark_name="Emil Quellenfeld",
        emigration_destination="Canada",
        emigration_year="1910",
        emigration_suppressed_birth_place=True,
        name_cell_blanked=True,
    )
    payload = _person_row_to_dict(row)
    assert set(payload) == {f.name for f in fields(_PersonRow)}
    assert payload["death_context"] == {
        "war": "World War I",
        "kind": "died",
        "year": "1918",
    }
    assert payload["emigration_suppressed_birth_place"] is True
    assert payload["name_cell_blanked"] is True
    _assert_roundtrip(row, _person_row_to_dict, _person_row_from_dict)


def test_empty_person_row_roundtrip_defaults_missing_fields():
    row = _person_row_from_dict({"given": "Otto"})
    assert row.given == "Otto"
    assert row.surname is None
    assert row.death_context is None
    assert row.emigration_suppressed_birth_place is False
    assert row.name_cell_blanked is False
    _assert_roundtrip(row, _person_row_to_dict, _person_row_from_dict)


def test_couple_roundtrip_with_unreconcilable_pairs():
    father = _PersonRow(given="Jakob", surname="Mustermann")
    mother = _PersonRow(given="Maria", surname="Weber")
    couple = _Couple(
        husband=_PersonRow(given="Karl", surname="Mustermann", birth_year="1870"),
        extra_husbands=[_PersonRow(given="Emil", surname="Mustermann")],
        wives=[_PersonRow(given="Anna", surname="Mueller")],
        children=[
            _PersonRow(given="Otto", surname="Mustermann", birth_year="1895"),
            _PersonRow(given="Berta", surname="Mustermann", birth_year="1898"),
        ],
        husband_father=_PersonRow(given="Jakob", surname="Mustermann"),
        husband_mother=_PersonRow(given="Maria", surname="Weber"),
        wife_father=_PersonRow(given="Georg", surname="Bergholz"),
        wife_mother=None,
        # Both shapes the parser can produce: a full pair and a one-sided pair.
        unreconcilable_pairs=[(father, mother), (None, mother)],
    )
    payload = _couple_to_dict(couple)
    assert payload["unreconcilable_pairs"][1] == [None, _person_row_to_dict(mother)]
    _assert_roundtrip(couple, _couple_to_dict, _couple_from_dict)


def test_family_sheet_from_the_real_parser_roundtrips():
    sheet = _parse_family_group_sheet_block(DOCUMENT.splitlines()[:6])
    assert sheet is not None
    assert sheet.couples  # the multi-family grouping is populated
    _assert_roundtrip(sheet, _family_sheet_to_dict, _family_sheet_from_dict)


def test_scan_blocks_roundtrip():
    blocks = _scan_blocks(DOCUMENT)
    assert len(blocks) == 4
    payload = _scan_blocks_to_dict(blocks)
    assert set(payload) == {
        "paragraphs_raw",
        "paragraphs_normalized",
        "lines_stripped",
        "lines_normalized",
    }
    _assert_roundtrip(blocks, _scan_blocks_to_dict, _scan_blocks_from_dict)


def test_parsed_family_sheets_roundtrip_with_and_without_a_sheet():
    parsed = _parsed_family_sheets(DOCUMENT)
    assert len(parsed) == 2
    _assert_roundtrip(
        parsed, _parsed_family_sheets_to_dict, _parsed_family_sheets_from_dict
    )
    # The sheet-is-None shape must survive too: a block that parses to no
    # family still carries its lines.
    empty_block = ((("collection header prose",), None),)
    _assert_roundtrip(
        empty_block, _parsed_family_sheets_to_dict, _parsed_family_sheets_from_dict
    )


# ---------------------------------------------------------------------------
# Strict rejection: a payload the writer did not produce is a ValueError
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"given": "Anna", "bogus_field": "x"},  # unknown key
        {"given": 5},  # wrong type
        {"emigration_suppressed_birth_place": "yes"},  # wrong bool type
        {"name_cell_blanked": 1},  # int is not bool
        {"death_context": "World War I"},  # nested context not an object
        {"death_context": {"war": 1, "kind": "died"}},  # nested wrong type
        {"death_context": {"war": "World War I", "kind": "died", "x": 1}},
        ["not", "an", "object"],
    ],
)
def test_person_row_from_dict_rejects_malformed_payloads(payload):
    with pytest.raises(ValueError):
        _person_row_from_dict(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"husband": {}, "unknown": 1},
        {"husband": {}, "wives": "Anna"},  # not a list
        {"husband": {}, "wives": ["Anna"]},  # entry not an object
        {"husband": {}, "unreconcilable_pairs": "x"},
        {"husband": {}, "unreconcilable_pairs": [["a"]]},  # not a pair
        {"husband": {}, "unreconcilable_pairs": [["a", "b"]]},  # rows not objects
        "not an object",
    ],
)
def test_couple_from_dict_rejects_malformed_payloads(payload):
    with pytest.raises(ValueError):
        _couple_from_dict(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"husbands": [], "unknown": 1},
        {"husbands": "Karl"},  # not a list
        {"husbands": [], "couples": {}},  # not a list
        {"husbands": [], "couples": [{"children": []}]},  # couple missing keys
        None,
    ],
)
def test_family_sheet_from_dict_rejects_malformed_payloads(payload):
    with pytest.raises(ValueError):
        _family_sheet_from_dict(payload)


@pytest.mark.parametrize(
    "payload",
    [
        {"paragraphs_raw": []},  # missing the other three
        {**{name: [] for name in (
            "paragraphs_raw",
            "paragraphs_normalized",
            "lines_stripped",
            "lines_normalized",
        )}, "extra": []},
        {
            "paragraphs_raw": "not a list",
            "paragraphs_normalized": [],
            "lines_stripped": [],
            "lines_normalized": [],
        },
        {
            "paragraphs_raw": [1],
            "paragraphs_normalized": [],
            "lines_stripped": [],
            "lines_normalized": [],
        },
    ],
)
def test_scan_blocks_from_dict_rejects_malformed_payloads(payload):
    with pytest.raises(ValueError):
        _scan_blocks_from_dict(payload)


@pytest.mark.parametrize(
    "payload",
    [
        "not a list",
        [["lines"]],  # not a pair
        [["lines", None, None]],  # three items
        [[1, None]],  # non-string line
        [[["lines"], {}]],  # sheet not an object
    ],
)
def test_parsed_family_sheets_from_dict_rejects_malformed_payloads(payload):
    with pytest.raises(ValueError):
        _parsed_family_sheets_from_dict(payload)


def test_death_context_from_dict_rejects_malformed_payloads():
    for payload in (
        {"war": "World War I"},  # missing kind
        {"war": "World War I", "kind": "died", "year": 1918},
        {"war": "World War I", "kind": "died", "extra": 1},
    ):
        with pytest.raises(ValueError):
            _death_context_from_dict(payload)


# ---------------------------------------------------------------------------
# Identity keys
# ---------------------------------------------------------------------------


def test_identity_key_is_deterministic_and_content_sensitive():
    sha = _content_sha256(DOCUMENT)
    key = _extraction_cache_identity_key(URL, sha)
    assert key == _extraction_cache_identity_key(URL, sha)
    assert len(key) == 64
    assert key != _extraction_cache_identity_key(URL + "?x", sha)
    assert key != _extraction_cache_identity_key(URL, sha + "0")


def test_identity_key_changes_with_the_cache_version(monkeypatch):
    sha = _content_sha256(DOCUMENT)
    before = _extraction_cache_identity_key(URL, sha)
    monkeypatch.setattr(extraction, "EXTRACTION_CACHE_VERSION", "2")
    assert _extraction_cache_identity_key(URL, sha) != before


def test_content_sha256_treats_none_as_empty_text():
    assert _content_sha256(None) == _content_sha256("")


def test_entry_path_is_a_document_and_artifact_specific_file(tmp_path):
    path = _extraction_cache_entry_path(tmp_path, "abc", "scan_blocks")
    assert path == (
        tmp_path / "extraction_cache" / "abc__scan_blocks.json"
    )
    assert path != _extraction_cache_entry_path(tmp_path, "abc", "parsed_family_sheets")


# ---------------------------------------------------------------------------
# Disk layer
# ---------------------------------------------------------------------------


def _key(document_text: str = DOCUMENT) -> str:
    return _extraction_cache_identity_key(URL, _content_sha256(document_text))


def _write(tmp_path, artifact_name, payload, *, url=URL, text=DOCUMENT):
    _write_extraction_entry(
        tmp_path,
        _key(text),
        artifact_name,
        payload,
        document_url=url,
        source_sha256=_content_sha256(text),
    )


def test_write_then_read_roundtrips_through_disk(tmp_path):
    reset_extraction_cache_stats()
    payload = _scan_blocks_to_dict(_scan_blocks(DOCUMENT))
    _write(tmp_path, "scan_blocks", payload)
    path = _extraction_cache_entry_path(tmp_path, _key(), "scan_blocks")
    assert path.is_file()
    # The entry carries its own provenance next to the artifact payload.
    entry = json.loads(path.read_text(encoding="utf-8"))
    assert entry["schema"] == EXTRACTION_CACHE_SCHEMA
    assert entry["source_sha256"] == _content_sha256(DOCUMENT)
    assert entry["document_url"] == URL

    result = _read_extraction_entry(
        tmp_path,
        _key(),
        "scan_blocks",
        expected_url=URL,
        expected_sha=_content_sha256(DOCUMENT),
    )
    assert result == payload
    assert _scan_blocks_from_dict(result) == _scan_blocks(DOCUMENT)
    assert extraction_cache_stats() == {"hit": 1, "miss": 0, "corrupt": 0}


def test_missing_entry_is_an_ordinary_miss(tmp_path):
    reset_extraction_cache_stats()
    assert (
        _read_extraction_entry(
            tmp_path,
            _key(),
            "scan_blocks",
            expected_url=URL,
            expected_sha=_content_sha256(DOCUMENT),
        )
        is None
    )
    assert extraction_cache_stats() == {"hit": 0, "miss": 1, "corrupt": 0}


def test_foreign_schema_is_a_corrupt_miss(tmp_path):
    reset_extraction_cache_stats()
    payload = _scan_blocks_to_dict(_scan_blocks(DOCUMENT))
    _write(tmp_path, "scan_blocks", payload)
    path = _extraction_cache_entry_path(tmp_path, _key(), "scan_blocks")
    entry = json.loads(path.read_text(encoding="utf-8"))
    entry["schema"] = EXTRACTION_CACHE_SCHEMA + 1
    path.write_text(json.dumps(entry), encoding="utf-8")

    assert (
        _read_extraction_entry(
            tmp_path,
            _key(),
            "scan_blocks",
            expected_url=URL,
            expected_sha=_content_sha256(DOCUMENT),
        )
        is None
    )
    assert extraction_cache_stats() == {"hit": 0, "miss": 0, "corrupt": 1}


def test_url_and_hash_mismatch_are_corrupt_misses(tmp_path):
    reset_extraction_cache_stats()
    payload = _scan_blocks_to_dict(_scan_blocks(DOCUMENT))
    _write(tmp_path, "scan_blocks", payload)
    sha = _content_sha256(DOCUMENT)

    assert (
        _read_extraction_entry(
            tmp_path, _key(), "scan_blocks", expected_url=URL + "?x", expected_sha=sha
        )
        is None
    )
    assert (
        _read_extraction_entry(
            tmp_path, _key(), "scan_blocks", expected_url=URL, expected_sha="0" * 64
        )
        is None
    )
    assert extraction_cache_stats() == {"hit": 0, "miss": 0, "corrupt": 2}


def test_unparseable_entry_is_a_corrupt_miss(tmp_path):
    reset_extraction_cache_stats()
    _write(tmp_path, "scan_blocks", _scan_blocks_to_dict(_scan_blocks(DOCUMENT)))
    path = _extraction_cache_entry_path(tmp_path, _key(), "scan_blocks")
    path.write_text("not json at all", encoding="utf-8")

    assert (
        _read_extraction_entry(
            tmp_path,
            _key(),
            "scan_blocks",
            expected_url=URL,
            expected_sha=_content_sha256(DOCUMENT),
        )
        is None
    )
    assert extraction_cache_stats()["corrupt"] == 1


def test_write_failure_is_a_warning_never_an_exception(tmp_path):
    # A regular file where the cache directory should go: mkdir fails.
    blocker = tmp_path / "blocked"
    blocker.write_text("not a directory", encoding="utf-8")
    reset_extraction_cache_stats()
    _write_extraction_entry(
        blocker,
        "abc",
        "scan_blocks",
        {"any": "payload"},
        document_url=URL,
        source_sha256=_content_sha256(DOCUMENT),
    )
    # Nothing written, nothing raised, no counter touched (write failures
    # are not read-side corruptions).
    assert extraction_cache_stats() == {"hit": 0, "miss": 0, "corrupt": 0}


def test_reset_extraction_cache_stats_zeroes_the_counters(tmp_path):
    _read_extraction_entry(
        tmp_path,
        _key(),
        "scan_blocks",
        expected_url=URL,
        expected_sha=_content_sha256(DOCUMENT),
    )
    assert extraction_cache_stats()["miss"] == 1
    reset_extraction_cache_stats()
    assert extraction_cache_stats() == {"hit": 0, "miss": 0, "corrupt": 0}


def test_stats_are_a_copy_not_the_live_counter():
    reset_extraction_cache_stats()
    snapshot = extraction_cache_stats()
    snapshot["hit"] = 99
    assert extraction_cache_stats() == {"hit": 0, "miss": 0, "corrupt": 0}
