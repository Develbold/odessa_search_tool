"""Tests for the guarded non-Bessarabian parser seam in ``extract_relatives``
(M053/S02/T03).

T01 built the registry and T02 the parsed-document cache; this file pins the
*seam* between them and the engine:

* with no parser registered -- this slice's state, and every default crawl --
  the call contributes nothing and extraction output is byte-identical to the
  pre-seam engine;
* a registered parser's records reach ``ExtractionResult`` through the same
  person/parent-child/marriage lists the sheet and register paths fill, with
  the same no-double-count discipline;
* the call happens *after* ``register_candidates`` (the shape-specific parsers
  keep first claim on the documents they own);
* the per-document DEBUG line names format/rows/cache/version/refusal and
  never a person's name.

Fixtures are synthetic (INV-05): the names are the committed synthetic pool's,
the place is invented, and no test touches the network or a real cache.  The
parsed-document cache is process-local and keyed on URL, so each test uses its
own URL and clears the LRU around itself.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool import registers
from odessa_tool.extraction import extract_relatives
from odessa_tool.non_bessarabian import (
    DocumentFormat,
    NonBessarabianResult,
    ParsedRecord,
    REFUSAL_PARSER_ERROR,
)

# ---------------------------------------------------------------------------
# Synthetic fixtures
# ---------------------------------------------------------------------------

#: A family-group sheet block (the sheet path emits real facts from it) plus
#: two conflicting columnar headers.  Detection refuses the whole document as
#: ``conflicting-headers``, so the seam must contribute nothing while the
#: sheet path's output is untouched.
UNKNOWN_TEXT = """\
FAMILY GROUP RECORD

husband:   Weber           Otto             1 Jan 1900 Arzis
wife:      Mueller         Anna             1 Jan 1902 Arzis
children:                  Karl             1 Jan 1925 Arzis

Last, First                  Date          Year   Place        Father       Mother

Mustermann, Anna            1 Jan 1905   1905   Testdorf     Johann       Mueller, Maria
Mueller, Johann             2 Feb 1906   1906   Testdorf     Karl         Weber, Anna
Weber, Maria                3 Mar 1907   1907   Testdorf     Gustav       Adler, Elisabeth

Groom Last, First     Date          Year  Place      Bride Last, First    Film/It   Pg  Reg  Remarks

Mustermann, Anna      1 Jan 1930   1930  Testdorf   Mueller, Johann     1234567   1   2    note
Mueller, Johann       2 Feb 1931   1931  Testdorf   Weber, Maria        1234567   2   3    note
Weber, Maria          3 Mar 1932   1932  Testdorf   Adler, Karl         1234567   3   4    note
"""

#: A clean REG-FM table: detection names it, and a registered parser can read
#: it.  REG-FM has no parser registered by default (EWZ/GEDLIST/CEM/SPOUSE
#: are the import-time registrations), so tests install one when needed.
REG_FM_TEXT = """\
Testdorf Birth Records, 1900-1910

Last, First                  Date          Year   Place        Father       Mother

Mustermann, Anna            1 Jan 1905   1905   Testdorf     Johann       Mueller, Maria
Mueller, Johann             2 Feb 1906   1906   Testdorf     Karl         Weber, Anna
Weber, Maria                3 Mar 1907   1907   Testdorf     Gustav       Adler, Elisabeth
"""

UNKNOWN_URL = "https://example.invalid/seam/unknown.txt"
REG_FM_URL = "https://example.invalid/seam/births.txt"

SUBJECT_GIVEN = "Anna"
SUBJECT_SURNAME = "Mustermann"

SUBJECT_RECORD = ParsedRecord(
    row_index=4,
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
    spouse="Mueller, Johann",
    event_date="1930",
    event_place="Testdorf",
)


@pytest.fixture(autouse=True)
def _clean_parsed_cache():
    """The LRU and its counters are process-lifetime; keep tests independent."""
    nb.clear_parsed_document_cache()
    nb.reset_parsed_cache_stats()
    yield
    nb.clear_parsed_document_cache()
    nb.reset_parsed_cache_stats()


def _snapshot(result) -> str:
    """A stable serialisation of an ``ExtractionResult`` for byte comparison."""
    return json.dumps(asdict(result), sort_keys=True, ensure_ascii=False)


def _empty_seam(*_args, **_kwargs) -> NonBessarabianResult:
    return NonBessarabianResult()


def _seam_messages(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if "non-bessarabian document:" in record.getMessage()
    ]


# ---------------------------------------------------------------------------
# No parser registered: the default path is a no-op
# ---------------------------------------------------------------------------


def test_unknown_document_emits_no_facts_and_matches_the_pre_seam_output(monkeypatch):
    """A refused document changes nothing, even though the sheet path still
    reads its family block: the seam is additive only."""
    assert nb.detect_document_format(UNKNOWN_TEXT) is DocumentFormat.UNKNOWN

    real = extract_relatives(
        UNKNOWN_TEXT, SUBJECT_GIVEN, "Mueller", UNKNOWN_URL,
    )
    # The document is not otherwise inert: prove the comparison is not vacuous.
    assert real.person_facts, "fixture must exercise the sheet path"

    monkeypatch.setattr(nb, "non_bessarabian_candidates", _empty_seam)
    baseline = extract_relatives(
        UNKNOWN_TEXT, SUBJECT_GIVEN, "Mueller", UNKNOWN_URL,
    )

    assert _snapshot(real) == _snapshot(baseline)


def test_a_recognised_format_with_no_parser_registered_adds_no_facts(monkeypatch):
    assert nb.detect_document_format(REG_FM_TEXT) is DocumentFormat.REG_FM

    real = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
    )
    monkeypatch.setattr(nb, "non_bessarabian_candidates", _empty_seam)
    baseline = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
    )

    assert _snapshot(real) == _snapshot(baseline)
    # And the module's own seam agrees: none of the three lists gained a row.
    assert real.person_facts == baseline.person_facts
    assert real.parent_child_facts == baseline.parent_child_facts
    assert real.marriages == baseline.marriages


def test_cache_dir_none_writes_no_parsed_entry(tmp_path):
    missing = tmp_path / "cache"
    extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
        cache_dir=None,
    )
    assert not missing.exists()
    assert not (tmp_path / "parsed_documents").exists()


# ---------------------------------------------------------------------------
# A registered parser feeds the same lists through the same seam
# ---------------------------------------------------------------------------


def test_a_registered_parser_flows_through_extract_relatives(monkeypatch):
    baseline = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
    )
    monkeypatch.setitem(
        nb._PARSERS, DocumentFormat.REG_FM, lambda _text: (SUBJECT_RECORD,)
    )

    result = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
    )

    new_people = result.person_facts[len(baseline.person_facts):]
    assert len(new_people) == 1
    person = new_people[0]
    assert person.raw_name == "Mustermann, Anna"
    assert person.birth_year == "1905"
    assert person.birth_place == "Testdorf"
    assert person.is_subject is True
    assert person.document_url == REG_FM_URL

    new_edges = result.parent_child_facts[len(baseline.parent_child_facts):]
    assert {(edge.parent_name, edge.child_name) for edge in new_edges} == {
        ("Johann", "Mustermann, Anna"),
        ("Mueller, Maria", "Mustermann, Anna"),
    }
    assert all(edge.child_birth_year == "1905" for edge in new_edges)

    new_marriages = result.marriages[len(baseline.marriages):]
    assert len(new_marriages) == 1
    marriage = new_marriages[0]
    assert {marriage.spouse_a, marriage.spouse_b} == {
        "Mustermann, Anna",
        "Mueller, Johann",
    }
    assert marriage.marriage_year == "1930"
    assert marriage.marriage_place == "Testdorf"


def test_the_projection_and_the_fold_do_not_double_count(monkeypatch):
    """Repeated identical parser rows and a repeated parse emit one fact."""
    monkeypatch.setitem(
        nb._PARSERS,
        DocumentFormat.REG_FM,
        lambda _text: (SUBJECT_RECORD, SUBJECT_RECORD),
    )

    result = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
    )
    assert [f.raw_name for f in result.person_facts].count("Mustermann, Anna") == 1
    assert len(result.marriages) == 1

    # A second reading of the same document (another subject on it, or the
    # same subject again) must not append the facts a second time.
    again = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
    )
    assert _snapshot(again) == _snapshot(result)


def test_the_seam_runs_after_register_candidates(monkeypatch):
    order: list[str] = []
    real_register = registers.register_candidates
    real_seam = nb.non_bessarabian_candidates

    def traced_register(*args, **kwargs):
        order.append("register_candidates")
        return real_register(*args, **kwargs)

    def traced_seam(*args, **kwargs):
        order.append("non_bessarabian_candidates")
        return real_seam(*args, **kwargs)

    monkeypatch.setattr(registers, "register_candidates", traced_register)
    monkeypatch.setattr(nb, "non_bessarabian_candidates", traced_seam)

    extract_relatives(REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL)

    assert order == ["register_candidates", "non_bessarabian_candidates"]


def test_the_configured_cache_dir_is_forwarded_and_reused(monkeypatch, tmp_path):
    seen: list[object] = []
    real_seam = nb.non_bessarabian_candidates

    def traced_seam(*args, **kwargs):
        seen.append(kwargs.get("cache_dir"))
        return real_seam(*args, **kwargs)

    monkeypatch.setattr(nb, "non_bessarabian_candidates", traced_seam)
    monkeypatch.setitem(
        nb._PARSERS, DocumentFormat.REG_FM, lambda _text: (SUBJECT_RECORD,)
    )

    first = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
        cache_dir=tmp_path,
    )
    second = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
        cache_dir=tmp_path,
    )

    assert seen and all(path == tmp_path for path in seen)
    assert nb.parsed_cache_stats()["hit"] >= 1
    assert (tmp_path / "parsed_documents").is_dir()
    assert _snapshot(second) == _snapshot(first)


def test_the_live_crawl_forwards_cache_dir_only_when_the_cache_is_enabled(
    monkeypatch, tmp_path
):
    """The engine's wiring: a queue-carrying call passes the configured
    cache root, `use_cache=False` passes None -- and the queue-less replay
    path reads no config at all (pinned by test_crawl_replay_seam)."""
    from collections import deque

    from odessa_tool import crawl
    from odessa_tool.config import CrawlConfig
    from odessa_tool.graph import PersonGraph
    from odessa_tool.normalization import load_variant_table

    seen: list[object] = []
    real_seam = nb.non_bessarabian_candidates

    def traced_seam(*args, **kwargs):
        seen.append(kwargs.get("cache_dir"))
        return real_seam(*args, **kwargs)

    monkeypatch.setattr(nb, "non_bessarabian_candidates", traced_seam)
    table = load_variant_table()

    def _visit(use_cache: bool) -> None:
        config = CrawlConfig(
            given_name=SUBJECT_GIVEN,
            surname=SUBJECT_SURNAME,
            contact="test@example.invalid",
            max_tree_search_depth=1,
            cache_dir=tmp_path,
            use_cache=use_cache,
        )
        graph = PersonGraph()
        person = graph.get_or_create_person(
            SUBJECT_GIVEN, SUBJECT_SURNAME, table, 0
        )
        crawl.process_search_hit(
            graph, person, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_TEXT,
            REG_FM_URL, 0, config, table, logging.getLogger("test_seam"),
            queue=deque(), visited_identities=set(),
        )

    _visit(use_cache=True)
    _visit(use_cache=False)

    assert seen == [tmp_path, None]


# ---------------------------------------------------------------------------
# Failure paths: a broken parser is a refusal, never an extraction failure
# ---------------------------------------------------------------------------


def test_a_raising_parser_never_reaches_the_caller(monkeypatch):
    no_parser = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
    )

    def boom(_text):
        raise RuntimeError("synthetic parser failure")

    monkeypatch.setitem(nb._PARSERS, DocumentFormat.REG_FM, boom)
    result = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
    )
    assert _snapshot(result) == _snapshot(no_parser)

    parsed, _hit = nb.parse_document_cached(REG_FM_TEXT, REG_FM_URL)
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_PARSER_ERROR


def test_a_parser_violating_the_record_contract_contributes_nothing(monkeypatch):
    monkeypatch.setitem(
        nb._PARSERS, DocumentFormat.REG_FM, lambda _text: ({"name": "x"},)
    )
    result = extract_relatives(
        REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
    )
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []


# ---------------------------------------------------------------------------
# Observability: one name-free line per recognised document
# ---------------------------------------------------------------------------


def test_debug_line_is_emitted_for_a_recognised_document_without_names(
    monkeypatch, caplog
):
    monkeypatch.setitem(
        nb._PARSERS, DocumentFormat.REG_FM, lambda _text: (SUBJECT_RECORD,)
    )
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        extract_relatives(
            REG_FM_TEXT, SUBJECT_GIVEN, SUBJECT_SURNAME, REG_FM_URL,
        )

    lines = _seam_messages(caplog)
    assert len(lines) == 1
    line = lines[0]
    assert "format=REG-FM" in line
    assert "rows=1" in line
    assert "cache=miss" in line
    assert f"parser_version={nb.PARSER_VERSION}" in line
    assert "refusal=none" in line
    assert REG_FM_URL in line
    # Never a name: neither the subject's nor the document's other people's.
    for name in ("Mustermann", "Anna", "Johann", "Mueller"):
        assert name not in line


def test_no_debug_line_for_a_refused_document(caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        extract_relatives(UNKNOWN_TEXT, SUBJECT_GIVEN, "Mueller", UNKNOWN_URL)
    assert _seam_messages(caplog) == []
