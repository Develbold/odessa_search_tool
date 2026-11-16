"""Tests for ``odessa_tool/non_bessarabian.py`` -- the content-sniffed format
registry and the format-neutral record model (M053/S02/T01).

Every fixture below is synthetic: surnames and given names come from the
committed synthetic pool (``scripts/scan_personal_data.py``) and places are
invented, per INV-05.  The fixtures are built to the shapes documented in
``docs/vital_record_formats.md`` -- fixed-width column headers, the GEDLIST
legend, the ``oo`` sigil -- because the detector's job is to recognise those
shapes and refuse everything it cannot name.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool.non_bessarabian import (
    DocumentFormat,
    ParsedDocument,
    ParsedRecord,
    REFUSAL_AMBIGUOUS_HEADER,
    REFUSAL_CONFLICTING_HEADERS,
    REFUSAL_EMPTY_DOCUMENT,
    REFUSAL_MISSING_ROLES,
    REFUSAL_NO_PARSER,
    REFUSAL_PARSER_ERROR,
)

# ---------------------------------------------------------------------------
# Synthetic fixtures, one per format family
# ---------------------------------------------------------------------------

REG_FM_TEXT = """\
Testdorf Birth Records, 1900-1910

Last, First                  Date          Year   Place        Father       Mother

Mustermann, Anna            1 Jan 1905   1905   Testdorf     Johann       Mueller, Maria
Mueller, Johann             2 Feb 1906   1906   Testdorf     Karl         Weber, Anna
Weber, Maria                3 Mar 1907   1907   Testdorf     Gustav       Adler, Elisabeth
"""

MARR_TEXT = """\
Testdorf Marriage Register, 1930-1939

Groom Last, First     Date          Year  Place      Bride Last, First    Film/It   Pg  Reg  Remarks

Mustermann, Anna      1 Jan 1930   1930  Testdorf   Mueller, Johann     1234567   1   2    note
Mueller, Johann       2 Feb 1931   1931  Testdorf   Weber, Maria        1234567   2   3    note
Weber, Maria          3 Mar 1932   1932  Testdorf   Adler, Karl         1234567   3   4    note
"""

REG_P_TEXT = """\
Testdorf Death Records, 1880-1889

Last, First                  Date          Year   Place        Parents                Film/It   Pg

Mustermann, Anna            1 Jan 1880   1880   Testdorf     Johann Mustermann      1234567   1
Mueller, Johann             2 Feb 1881   1881   Testdorf     Karl/Maria Mueller     1234567   2
Weber, Maria                3 Mar 1882   1882   Testdorf     Gustav/Anna Weber      1234567   3
"""

EWZ_TEXT = """\
Testdorf Resettlement Index

Last, First                  D/M       Year   Birth Place        Film             Frame   Remarks

Mustermann, Anna            1 Jan 1902 1902  Testdorf          A1234EWZ50-E062   2578    note
Mueller, Johann             2 Feb 1903 1903  Testdorf          A1234EWZ50-E061   1698    note
Weber, Maria                3 Mar 1904 1904  Testdorf          A1234EWZ50-E060   1228    note
"""

GEDLIST_TEXT = """\
Testdorf Village List

* = Born, + = Died, c = Christened, b = Buried

Mustermann, Anna * 1807 * Testdorf + 1884 + Testdorf
Mueller, Johann * 4 Apr 1817 * Testdorf + 20 Aug 1817 + Testdorf
Weber, Maria * 5 Feb 1862 * Testdorf + 10 Feb 1932 + Testdorf
"""

CEM_TEXT = """\
Testdorf Cemetery Listings

Last, First        Death        Cemetery        Section   Lot    Row

Mustermann, Anna   1 Jan 1950   Testdorf        A         12     3
Mueller, Johann    2 Feb 1951   Testdorf        A         13     4
Weber, Maria       3 Mar 1952   Testdorf        B         14     5
"""

SPOUSE_TEXT = """\
Testdorf Household Index

Last, First        Birth Year   Spouse             Marriage Year

Mustermann, Anna   1905         Mueller, Johann    1930
Mueller, Johann    1906         Weber, Maria       1931
Weber, Maria       1907         Adler, Karl        1932
"""

Sterbhagen_TEXT = """\
Testdorf Village Families

Mustermann, Anna oo Mueller, Johann
Weber, Maria oo Adler, Karl
Kessler, Magdalena oo Vogt, Christian
"""

OTHERH_TEXT = """\
Testdorf Household Index

House No    Family    Persons    Notes

12          one       3          note
13          two       4          note
"""

PROSE_TEXT = """\
Testdorf Parish History

The parish was founded in the eighteenth century. Its registers were kept
by the local pastor and later copied into the district archive. No table of
names follows this paragraph.
"""

AMBIGUOUS_TEXT = """\
Testdorf Mixed Index

Groom Last, First    Bride Last, First    Father    Mother    Date    Year

Mustermann, Anna     Mueller, Johann      Karl      Maria     1 Jan   1930
Mueller, Johann      Weber, Maria         Gustav    Anna      2 Feb   1931
Weber, Maria         Adler, Karl          Peter     Elisabeth 3 Mar   1932
"""

CONFLICTING_TEXT = """\
Testdorf Combined Volume

* = Born, + = Died, c = Christened, b = Buried

Last, First                  Date          Year   Place        Father       Mother

Mustermann, Anna            1 Jan 1905   1905   Testdorf     Johann       Mueller, Maria
Mueller, Johann             2 Feb 1906   1906   Testdorf     Karl         Weber, Anna
"""

MULTI_SECTION_TEXT = """\
Testdorf Combined Register

Last, First        Date        Year   Place      Father     Mother

Mustermann, Anna   1 Jan 1905  1905   Testdorf   Johann     Mueller, Maria
Mueller, Johann    2 Feb 1906  1906   Testdorf   Karl       Weber, Anna

Last, First        Date        Year   Place      Father     Mother

Weber, Maria       3 Mar 1907  1907   Testdorf   Gustav     Adler, Elisabeth
Adler, Karl        4 Apr 1908  1908   Testdorf   Peter      Vogt, Anna
"""

MISSING_ROLES_TEXT = """\
Testdorf Fragment

Last, First        Date        Year   Place      Father

Mustermann, Anna   1 Jan 1905  1905   Testdorf   Johann
Mueller, Johann    2 Feb 1906  1906   Testdorf   Karl
"""


ALL_RECOGNISED_FIXTURES = [
    (DocumentFormat.REG_FM, REG_FM_TEXT),
    (DocumentFormat.MARR, MARR_TEXT),
    (DocumentFormat.REG_P, REG_P_TEXT),
    (DocumentFormat.EWZ, EWZ_TEXT),
    (DocumentFormat.GEDLIST, GEDLIST_TEXT),
    (DocumentFormat.CEM, CEM_TEXT),
    (DocumentFormat.SPOUSE, SPOUSE_TEXT),
    (DocumentFormat.Sterbhagen, Sterbhagen_TEXT),
    (DocumentFormat.OTHERH, OTHERH_TEXT),
    (DocumentFormat.PROSE, PROSE_TEXT),
]


# ---------------------------------------------------------------------------
# Detection: one fixture per family
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("expected, text", ALL_RECOGNISED_FIXTURES)
def test_detects_each_documented_format(expected, text):
    assert nb.detect_document_format(text) is expected


@pytest.mark.parametrize("expected, text", ALL_RECOGNISED_FIXTURES)
def test_details_carry_the_header_position(expected, text):
    detection = nb.detect_document_format_details(text)
    assert detection.format is expected
    assert detection.reason is None
    if expected in (DocumentFormat.PROSE,):
        assert detection.header_line_index is None
    else:
        assert detection.header_line_index is not None
        header = text.splitlines()[detection.header_line_index]
        assert header.strip()


def test_format_values_are_json_ready_string_values():
    # The parsed-document cache (T02) serializes the format; a str-valued
    # enum keeps the on-disk shape stable and readable.
    assert DocumentFormat.REG_FM == "REG-FM"
    assert DocumentFormat.UNKNOWN == "UNKNOWN"


def test_prose_is_recognised_not_refused():
    detection = nb.detect_document_format_details(PROSE_TEXT)
    assert detection.format is DocumentFormat.PROSE
    assert detection.reason is None


# ---------------------------------------------------------------------------
# Fail-closed detection: UNKNOWN with a specific reason
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["", "   \n\n\t\n"])
def test_empty_document_is_unknown_with_named_reason(text):
    detection = nb.detect_document_format_details(text)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_EMPTY_DOCUMENT


def test_ambiguous_header_is_unknown():
    detection = nb.detect_document_format_details(AMBIGUOUS_TEXT)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_AMBIGUOUS_HEADER


def test_two_families_in_one_document_are_conflicting_headers():
    detection = nb.detect_document_format_details(CONFLICTING_TEXT)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_CONFLICTING_HEADERS


def test_two_sections_of_one_family_are_conflicting_headers():
    detection = nb.detect_document_format_details(MULTI_SECTION_TEXT)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_CONFLICTING_HEADERS


def test_header_with_missing_roles_is_unknown():
    detection = nb.detect_document_format_details(MISSING_ROLES_TEXT)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_MISSING_ROLES


def test_two_unrecognised_headers_are_conflicting_not_otherh():
    text = OTHERH_TEXT + "\n" + OTHERH_TEXT.split("\n", 2)[2]
    detection = nb.detect_document_format_details(text)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_CONFLICTING_HEADERS


# ---------------------------------------------------------------------------
# No URL dispatch
# ---------------------------------------------------------------------------


def test_detection_takes_no_url_and_parse_ignores_it(monkeypatch):
    """The same text classifies the same under unrelated URLs, and a header
    that would look natural under a register URL is still classified from its
    own content."""
    monkeypatch.setitem(nb._PARSERS, DocumentFormat.REG_FM, lambda text: ())
    ewz_url = "https://example.invalid/war/ewz/link/ewzms131.txt"
    bess_url = "https://example.invalid/bess/arcis/link/arc190ba.txt"
    assert (
        nb.parse_document(REG_FM_TEXT, ewz_url).format
        is nb.parse_document(REG_FM_TEXT, bess_url).format
        is DocumentFormat.REG_FM
    )


def test_detect_document_format_has_no_url_parameter():
    import inspect

    assert list(inspect.signature(nb.detect_document_format).parameters) == ["text"]


# ---------------------------------------------------------------------------
# Parsing: no parser registered, dispatch, version stamp
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("expected, text", ALL_RECOGNISED_FIXTURES)
def test_no_registered_parser_returns_empty_records_with_named_refusal(
    expected, text
):
    parsed = nb.parse_document(text, "https://example.invalid/doc.txt")
    assert parsed.format is expected
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_NO_PARSER
    assert parsed.document_url == "https://example.invalid/doc.txt"


def test_unknown_never_reaches_a_registered_parser(monkeypatch):
    """A parser cannot be registered for UNKNOWN, and none runs for it even
    when other parsers exist -- the fail-closed guarantee."""
    called: list[str] = []
    monkeypatch.setitem(
        nb._PARSERS,
        DocumentFormat.PROSE,
        lambda text: called.append(text) or (),
    )
    parsed = nb.parse_document("", "https://example.invalid/doc.txt")
    assert parsed.format is DocumentFormat.UNKNOWN
    assert parsed.refusal_reason == REFUSAL_EMPTY_DOCUMENT
    assert called == []


def test_register_parser_rejects_unknown():
    with pytest.raises(ValueError):
        nb.register_parser(DocumentFormat.UNKNOWN, lambda text: ())


def test_parser_version_is_carried_through():
    parsed = nb.parse_document(REG_FM_TEXT, "https://example.invalid/doc.txt", "v7")
    assert parsed.parser_version == "v7"
    # A refusal carries it too: a cache key cannot depend on parse success.
    unknown = nb.parse_document("", "https://example.invalid/doc.txt", "v7")
    assert unknown.parser_version == "v7"
    assert unknown.refusal_reason == REFUSAL_EMPTY_DOCUMENT


def test_registered_parser_is_dispatched(monkeypatch):
    records = (
        ParsedRecord(
            row_index=0,
            raw_line="Mustermann, Anna",
            kind="birth",
            name="Mustermann, Anna",
            birth_date="1 Jan 1905",
            birth_place="Testdorf",
        ),
    )
    monkeypatch.setitem(nb._PARSERS, DocumentFormat.REG_FM, lambda text: records)
    parsed = nb.parse_document(REG_FM_TEXT)
    assert parsed.format is DocumentFormat.REG_FM
    assert parsed.records == records
    assert parsed.refusal_reason is None
    assert nb.registered_formats() == (DocumentFormat.REG_FM,)


def test_register_and_unregister_parser_are_the_public_switch(monkeypatch):
    monkeypatch.setattr(nb, "_PARSERS", dict(nb._PARSERS))
    nb.register_parser(DocumentFormat.REG_FM, lambda text: ())
    assert DocumentFormat.REG_FM in nb.registered_formats()
    nb.unregister_parser(DocumentFormat.REG_FM)
    assert nb.registered_formats() == ()


def test_parser_returning_the_wrong_type_is_refused(monkeypatch):
    monkeypatch.setitem(
        nb._PARSERS, DocumentFormat.REG_FM, lambda text: ({"name": "x"},)
    )
    parsed = nb.parse_document(REG_FM_TEXT)
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_PARSER_ERROR


def test_parser_exception_is_refused_and_never_propagates(monkeypatch):
    def boom(_text):
        raise RuntimeError("synthetic parser failure")

    monkeypatch.setitem(nb._PARSERS, DocumentFormat.REG_FM, boom)
    parsed = nb.parse_document(REG_FM_TEXT, "https://example.invalid/doc.txt")
    assert parsed.format is DocumentFormat.REG_FM
    assert parsed.records == ()
    assert parsed.refusal_reason == REFUSAL_PARSER_ERROR


# ---------------------------------------------------------------------------
# The extraction seam: empty today, real through the same projection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("expected, text", ALL_RECOGNISED_FIXTURES)
def test_candidates_are_empty_today_for_every_recognised_format(expected, text):
    result = nb.non_bessarabian_candidates(
        text, "Anna", "Mustermann", "https://example.invalid/doc.txt"
    )
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []
    assert result.format is expected
    assert result.refusal_reason == REFUSAL_NO_PARSER
    assert result.cache_hit is False


def test_candidates_refuse_an_unknown_document_without_a_parser():
    result = nb.non_bessarabian_candidates(
        "", "Anna", "Mustermann", "https://example.invalid/doc.txt"
    )
    assert result.format is DocumentFormat.UNKNOWN
    assert result.refusal_reason == REFUSAL_EMPTY_DOCUMENT
    assert result.person_facts == []


def test_a_registered_parser_projects_subject_relative_facts(monkeypatch):
    """The seam is real: records flow through the same subject-relative
    projection the register path uses (INV-01), and a stranger's row emits
    nothing."""
    monkeypatch.setitem(
        nb._PARSERS,
        DocumentFormat.REG_FM,
        lambda text: (
            ParsedRecord(
                row_index=0,
                raw_line="Mustermann, Anna  1 Jan 1905  Testdorf  Johann  Mueller, Maria",
                kind="birth",
                name="Mustermann, Anna",
                birth_date="1 Jan 1905",
                birth_place="Testdorf",
                father="Johann",
                mother="Mueller, Maria",
            ),
            ParsedRecord(
                row_index=1,
                raw_line="Mueller, Johann  2 Feb 1906  Testdorf  Karl  Weber, Anna",
                kind="birth",
                name="Mueller, Johann",
                birth_date="2 Feb 1906",
                birth_place="Testdorf",
                father="Karl",
                mother="Weber, Anna",
            ),
        ),
    )
    result = nb.non_bessarabian_candidates(
        REG_FM_TEXT,
        "Anna",
        "Mustermann",
        "https://example.invalid/doc.txt",
        subject_birth_year="1905",
    )
    assert result.format is DocumentFormat.REG_FM
    assert result.refusal_reason is None
    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert fact.raw_name == "Mustermann, Anna"
    assert fact.birth_year == "1905"
    assert fact.is_subject is True
    # INV-01: the stranger's row emits no fact.
    assert all(f.raw_name != "Mueller, Johann" for f in result.person_facts)
    # The subject's parent cells emit the document's own parent-child edges.
    parents = {f.parent_name for f in result.parent_child_facts}
    assert parents == {"Johann", "Mueller, Maria"}
    assert {f.parent_sex for f in result.parent_child_facts} == {"M", "F"}
    assert all(f.child_name == "Mustermann, Anna" for f in result.parent_child_facts)


def test_projection_emits_a_marriage_when_the_subject_is_either_side(monkeypatch):
    monkeypatch.setitem(
        nb._PARSERS,
        DocumentFormat.SPOUSE,
        lambda text: (
            ParsedRecord(
                row_index=0,
                raw_line="Mueller, Johann  1906  Mustermann, Anna  1930",
                kind="marriage",
                name="Mueller, Johann",
                birth_date="1906",
                spouse="Mustermann, Anna",
                event_date="1930",
                event_place="Testdorf",
            ),
        ),
    )
    result = nb.non_bessarabian_candidates(
        SPOUSE_TEXT, "Anna", "Mustermann", "https://example.invalid/doc.txt"
    )
    assert len(result.marriages) == 1
    marriage = result.marriages[0]
    assert marriage.spouse_a == "Mustermann, Anna"
    assert marriage.spouse_b == "Mueller, Johann"
    assert marriage.marriage_year == "1930"
    assert marriage.marriage_place == "Testdorf"


def test_projection_deduplicates_repeated_rows(monkeypatch):
    record = ParsedRecord(
        row_index=0,
        raw_line="Mustermann, Anna  1 Jan 1905  Testdorf",
        kind="birth",
        name="Mustermann, Anna",
        birth_date="1 Jan 1905",
        birth_place="Testdorf",
    )
    monkeypatch.setitem(
        nb._PARSERS, DocumentFormat.REG_FM, lambda text: (record, record)
    )
    result = nb.non_bessarabian_candidates(
        REG_FM_TEXT, "Anna", "Mustermann", "https://example.invalid/doc.txt"
    )
    assert len(result.person_facts) == 1


# ---------------------------------------------------------------------------
# Observability: one name-free per-document line
# ---------------------------------------------------------------------------


def test_debug_line_names_format_rows_cache_version_and_refusal(caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(
            REG_FM_TEXT,
            "Anna",
            "Mustermann",
            "https://example.invalid/doc.txt",
        )
    text = caplog.text
    assert "non-bessarabian document" in text
    assert "format=REG-FM" in text
    assert "rows=0" in text
    assert "cache=miss" in text
    assert "parser_version=1" in text
    assert "refusal=no-parser-registered" in text
    # The slice's log line is provenance, never personal data.
    assert "Mustermann" not in text
    assert "Anna" not in text


def test_unknown_documents_do_not_log(caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(
            "", "Anna", "Mustermann", "https://example.invalid/doc.txt"
        )
    assert "non-bessarabian document" not in caplog.text
