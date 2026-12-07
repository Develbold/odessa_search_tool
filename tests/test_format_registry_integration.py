"""M071/S06: the four parser modules wired into ``detect_document_format``.

The slice modules (``parsers_otherh``, ``parsers_prose_spouse_land``,
``parsers_war``, ``parsers_gedlist_ship``) ship their own batteries; this file
pins the *integration* only, through the production surface:

* detection claims each module's layouts in the documented order
  (EWZ first, then SHIP, WAR, LAND, kobbess) and names the header it
  found;
* the registry's dispatch table parses them into the cache-safe
  ``ParsedRecord`` rows, and the subject-relative projection emits what each
  module's own projection defines -- relationship claims as review
  candidates, never a ``MarriageFact``/``ParentChildFact`` edge;
* a warm parsed-document cache replays the identical projection (the cache
  stores records only, so the adapters must be lossless for everything the
  projection reads);
* the refusals keep their names, and the two header-ambiguity rules the
  registry already had are not weakened by the new signatures.

Every fixture is synthetic (INV-05): names come from the committed synthetic
pool and every place is the invented ``Testdorf`` / ``Alt Arcis`` /
``Neu Arcis``.  The fixed-width tables are rendered at explicit column starts
so the hybrid splitter sees the same geometry the real documents print.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool.candidate_facts import candidate_stable_id
from odessa_tool.non_bessarabian import (
    DocumentFormat,
    REFUSAL_AMBIGUOUS_HEADER,
    REFUSAL_CONFLICTING_HEADERS,
    REFUSAL_EMPTY_DOCUMENT,
    REFUSAL_MISSING_ROLES,
)

# ---------------------------------------------------------------------------
# Synthetic fixtures
# ---------------------------------------------------------------------------


def _render(starts: list[int], cells: list[str], width: int) -> str:
    """One fixed-width row: every cell placed at its column's start."""
    buffer = [" "] * width
    for start, cell in zip(starts, cells):
        for offset, char in enumerate(str(cell)):
            if start + offset < width:
                buffer[start + offset] = char
    return "".join(buffer).rstrip()


def _table(
    starts: list[int], header: list[str], rows: list[list[str]], width: int
) -> str:
    return "\n".join(
        [_render(starts, header, width)]
        + [_render(starts, row, width) for row in rows]
    )


# --- LAND: the land/plat parcel index (Twp + Rge + Section + a name band) ---

LAND_URL = "https://example.invalid/land/link/testland.txt"
LAND_TEXT = """\
Testdorf Land Index

Name/Last, First          Twp      Rge     Section(s)

Mustermann, Anna          151      67      12
Mueller, Johann           151      67      13
Weber, Maria              152      68      4
Adler, Karl               152      68      5
Vogt, Christian           153      69      6
"""

# --- WAR-MARRIAGE: the Captured German Documents couple index ---------------

WAR_MARRIAGE_URL = "https://example.invalid/war/reports/link/testcgd1m.txt"
WAR_MARRIAGE_STARTS = [0, 25, 30, 51, 54, 59, 62, 65, 79]
WAR_MARRIAGE_HEADER = [
    "Husband", "A", "Spouse", "B", "C", "D", "E", "Village", "Remarks"
]
WAR_MARRIAGE_ROWS = [
    ["Mustermann, Karl", "24", "Mueller, Anna", "22", "1928", "3", "1", "Testdorf", ""],
    ["Weber, Johann", "25", "Adler, Maria", "23", "1930", "2", "0", "Alt Arcis", ""],
    ["Kessler, Friedrich", "30", "Vogt, Christiana", "21", "1931", "1", "0", "Testdorf", ""],
    ["Rehberg, Wilhelm", "28", "Weber, Elisabeth", "24", "1932", "1", "0", "Neu Arcis", ""],
    ["Vogt, Christiana", "21", "Kessler, Georg", "22", "1933", "4", "2", "Testdorf", ""],
]
WAR_MARRIAGE_TEXT = "\n".join(
    [
        "Captured German Documents Index, Test Film, Marriages (T. Example)",
        "",
        "Legend:",
        "A - Age of Husband At Marriage",
        "C - Year Married",
        "",
        _table(WAR_MARRIAGE_STARTS, WAR_MARRIAGE_HEADER, WAR_MARRIAGE_ROWS, 120),
        "",
    ]
)

# --- WAR-BIRTH: the DAI birth/Ahnentafel index -------------------------------

WAR_BIRTH_URL = "https://example.invalid/war/dai/link/testdai305a.txt"
WAR_BIRTH_STARTS = [0, 24, 32, 38, 56, 76, 98]
WAR_BIRTH_HEADER = ["Last, First Name", "D/M", "Year", "Place", "Father", "Mother", "#"]
WAR_BIRTH_ROWS = [
    ["Mustermann, Karl", "12 Oct", "1888", "Testdorf", "Kessler, Friedrich", "Vogt, Christiana", "T81-305"],
    ["Weber, Johann", "", "1895", "Alt Arcis", "Kessler", "Vogt, Christiana", "T81-305"],
    ["Adler, Maria", "2 Feb", "1901", "Neu Arcis", "", "", "T81-305"],
    ["Kessler, Georg", "", "1903", "Testdorf", "Kessler, Friedrich", "", "T81-305"],
    ["Kessler, Friedrich", "4 Apr", "1864", "Testdorf", "", "", "T81-305"],
    ["Vogt, Christiana", "", "1868", "Testdorf", "", "", "T81-305"],
]
WAR_BIRTH_TEXT = "\n".join(
    [
        "Deutsches Auslands-Institut, DAI Film T81-305, Births",
        "",
        _table(WAR_BIRTH_STARTS, WAR_BIRTH_HEADER, WAR_BIRTH_ROWS, 140),
        "",
    ]
)

# --- SHIP: a flat emigration index -------------------------------------------

SHIP_URL = "https://example.invalid/ships/link/testdecl.txt"
SHIP_TEXT = """\
Testdorf Emigration Index

Last Name      First Name     Birth Date     Sex

Mustermann     Anna           12 Oct 1888    F
Mueller        Johann         4 Apr 1886     M
Weber          Maria          2 Feb 1890     F
Adler          Karl           1 Jan 1892     M
Vogt           Christian      3 Mar 1894     M
"""

# --- PROSE: the line-anchored narrative row ---------------------------------

PROSE_URL = "https://example.invalid/family/link/testobit.txt"
PROSE_TEXT = """\
Testdorf Obituary Index

Mustermann, Anna - 12 Aug 1888 - 3 Mar 1956, sp. Mueller, Johann
Mueller, Johann - 4 Apr 1886 - 2 Feb 1950, sp. Weber, Maria
Weber, Maria - 2 Feb 1890 - 1 Jan 1960, sp. Adler, Karl
Adler, Karl - 1 Jan 1892 - 5 May 1965
Vogt, Christian - 3 Mar 1894 - 6 Jun 1970, sp. Kessler, Anna
"""

# --- CHRONICLE: the given-first ``born`` narrative index --------------------

CHRONICLE_URL = "https://example.invalid/chronicle/link/testchronicle.txt"
CHRONICLE_TEXT = """\
Testdorf village chronicle, 1880-1920 (T. Example)

Anna Mustermann, born 12 Oct 1888 in Testdorf, son of Johann Mustermann and Maria Weber
Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler and Anna Kessler
Maria Weber, born 7 Jul 1894 in Testdorf, daughter of Karl Weber and Anna Vogt
Georg Kessler, born 21 Jan 1897 in Alt Arcis, son of Friedrich Kessler and Maria Rehberg
"""

# --- OTHERH/kobbess: the two-line husband/wife index ------------------------

KOBBESS_URL = "https://example.invalid/bess/koblenz/link/testkob.txt"
KOBBESS_HUSBAND_HEADER = (
    "Husband Last, First".ljust(34)
    + "Born".ljust(8)
    + "Birthplace".ljust(36)
    + "Film Film/It".ljust(18)
    + "Village".ljust(18)
    + "Remarks"
)
KOBBESS_WIFE_HEADER = " Wife Last, First".ljust(34) + "Born".ljust(8) + "Birthplace"


def _kobbess_husband(name, born, birthplace, film="19", item="R57", village="Testdorf"):
    return (
        name.ljust(34)
        + born.ljust(8)
        + birthplace.ljust(36)
        + f"{film} {item}".ljust(18)
        + village.ljust(18)
    )


def _kobbess_wife(name, born, birthplace):
    return " " + name.ljust(33) + born.ljust(8) + birthplace


KOBBESS_TEXT = "\n".join(
    [
        "Testdorf Exodus Index",
        "",
        KOBBESS_HUSBAND_HEADER,
        KOBBESS_WIFE_HEADER,
        _kobbess_husband("Rehberg, Karl", "1855", "Testdorf"),
        _kobbess_wife("Mueller, Rosine", "1850", "Alt Arcis"),
        _kobbess_husband("Mustermann, Johann", "1886", "Testdorf"),
        _kobbess_wife("Weber, Magdalena", "1886", "Testdorf"),
        # The unreadable page: an unnameable wife leaves the husband's line a
        # person-only record about its own person.
        _kobbess_husband("Adler, Karl", "", "Testdorf"),
        _kobbess_wife("?", "", ""),
        _kobbess_husband("Kessler, Friedrich", "1888?", "Testdorf"),
        _kobbess_wife("Vogt, Christiana", "1880", "Neu Arcis"),
        _kobbess_husband("Vogt, Christian", "1870", "Testdorf"),
        _kobbess_wife("Kessler, Anna", "1872", "Testdorf"),
    ]
) + "\n"


# ---------------------------------------------------------------------------
# Detection: each module's layout is claimed, with its header
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "expected, text",
    [
        (DocumentFormat.LAND, LAND_TEXT),
        (DocumentFormat.WAR, WAR_MARRIAGE_TEXT),
        (DocumentFormat.WAR, WAR_BIRTH_TEXT),
        (DocumentFormat.SHIP, SHIP_TEXT),
        (DocumentFormat.PROSE, PROSE_TEXT),
        (DocumentFormat.CHRONICLE, CHRONICLE_TEXT),
        (DocumentFormat.OTHERH, KOBBESS_TEXT),
    ],
)
def test_each_module_layout_is_detected(expected, text):
    detection = nb.detect_document_format_details(text)
    assert detection.format is expected
    assert detection.reason is None
    if expected is DocumentFormat.PROSE:
        # PROSE is a whole-document bucket, not a table: there is no header.
        assert detection.header_line_index is None
        return
    assert detection.header_line_index is not None
    assert text.splitlines()[detection.header_line_index].strip()


def test_land_is_claimed_before_the_conflicting_header_refusal():
    """A parcel header is what the core refuses as ``conflicting-headers``
    (its front matter carries a second header-like line); the LAND signature
    names the layout instead of guessing between two tables."""
    from odessa_tool.parsers_prose_spouse_land import detect_psl_layout

    assert detect_psl_layout(LAND_TEXT).format is not None
    core = nb._detect_registry_core_details(LAND_TEXT)
    assert core.format is DocumentFormat.UNKNOWN
    assert core.reason == REFUSAL_CONFLICTING_HEADERS
    assert nb.detect_document_format(LAND_TEXT) is DocumentFormat.LAND


def test_war_is_claimed_ahead_of_the_register_role_rules():
    """A War marriage index is SPOUSE-shaped to the core (its Husband column
    names one half of the role pair, so the role-pair rule refuses it) and a
    War birth index is REG-FM-shaped; the collection marker is the stronger
    evidence, so the marker-gated War detector claims them first."""
    core_marriage = nb._detect_registry_core_details(WAR_MARRIAGE_TEXT)
    assert core_marriage.format is DocumentFormat.UNKNOWN
    assert core_marriage.reason == REFUSAL_MISSING_ROLES
    assert nb._detect_registry_core_details(WAR_BIRTH_TEXT).format is (
        DocumentFormat.REG_FM
    )
    assert nb.detect_document_format(WAR_MARRIAGE_TEXT) is DocumentFormat.WAR
    assert nb.detect_document_format(WAR_BIRTH_TEXT) is DocumentFormat.WAR


def test_a_war_marker_does_not_override_ewz():
    """The War category is 98 % the EWZ resettlement index; the EWZ parser owns
    its ``gest.`` death reading and must keep the document."""
    ewz_header = (
        "Last, First".ljust(31)
        + "D/M".ljust(6)
        + "Year Birth Place".ljust(48)
        + "Film".ljust(16)
        + "Frame Remarks"
    )
    rows = [
        "Mustermann, Anna".ljust(30)
        + "24 Mar".ljust(7)
        + "1902 Testdorf".ljust(48)
        + "A3342EWZ50-E062".ljust(16)
        + "2578  geb. Falion"
    ] * 5
    text = "\n".join(
        [
            "Deutsches Auslands-Institut, EWZ Resettlement Index",
            "",
            ewz_header,
            "",
            *rows,
            "",
        ]
    )
    assert nb.detect_document_format(text) is DocumentFormat.EWZ


def test_kobbess_is_claimed_over_the_missing_roles_refusal():
    """A kobbess husband header names Husband without the Wife word on the same
    line, so the role-pair rule refuses it as ``missing-roles`` today; the
    module's content signature claims it as the OTHERH bucket."""
    core = nb._detect_registry_core_details(KOBBESS_TEXT)
    assert core.format is DocumentFormat.UNKNOWN
    assert core.reason == REFUSAL_MISSING_ROLES
    assert nb.detect_document_format(KOBBESS_TEXT) is DocumentFormat.OTHERH


def test_chronicle_claims_ahead_of_the_prose_fallback():
    """The core reads a chronicle compilation as PROSE (narrative text with no
    table); the given-first ``born`` row signature is stronger evidence and
    claims it as CHRONICLE."""
    assert nb._detect_registry_core_details(CHRONICLE_TEXT).format is (
        DocumentFormat.PROSE
    )
    detection = nb.detect_document_format_details(CHRONICLE_TEXT)
    assert detection.format is DocumentFormat.CHRONICLE
    assert detection.reason is None
    # The claimed header index is the first given-first ``born`` row, not the
    # title line the scan skips.
    index = detection.header_line_index
    assert index is not None
    assert CHRONICLE_TEXT.splitlines()[index].startswith("Anna Mustermann, born")


def test_prose_obituary_stays_prose():
    """A ``Surname, Given`` obituary is not re-bucketed by the chronicle
    consult: the given-first anchor never matches it."""
    assert nb.detect_document_format(PROSE_TEXT) is DocumentFormat.PROSE


def test_chronicle_is_registered_and_parses_without_refusal():
    """S01 was detection only; S03 wires the parser, so a claimed CHRONICLE
    document now yields flat records instead of the intermediate
    ``no-parser-registered`` refusal (MEM1209)."""
    assert DocumentFormat.CHRONICLE in nb.registered_formats()
    parsed = nb.parse_document(CHRONICLE_TEXT, CHRONICLE_URL)
    assert parsed.format is DocumentFormat.CHRONICLE
    assert parsed.refusal_reason is None
    assert parsed.records
    assert all(record.raw_line for record in parsed.records)


# ---------------------------------------------------------------------------
# Registration and refusal names
# ---------------------------------------------------------------------------


def test_all_four_modules_contribute_a_registered_format():
    registered = set(nb.registered_formats())
    assert {
        DocumentFormat.OTHERH,   # parsers_otherh (kobbess half)
        DocumentFormat.PROSE,    # parsers_prose_spouse_land
        DocumentFormat.LAND,     # parsers_prose_spouse_land
        DocumentFormat.WAR,      # parsers_war
        DocumentFormat.SHIP,     # parsers_gedlist_ship
    } <= registered


def test_parser_version_was_bumped_so_a_warm_cache_resniffs():
    # The cache keys on this value; a document cached under the old
    # classification must be re-sniffed for the new formats to ever appear.
    assert nb.PARSER_VERSION != "3"


def test_an_unclaimed_otherh_bucket_table_still_refuses_by_name():
    text = (
        "Testdorf Household Index\n\n"
        "House No    Family    Persons    Notes\n\n"
        "12          one       3          note\n"
        "13          two       4          note\n"
    )
    parsed = nb.parse_document(text, "https://example.invalid/doc.txt")
    assert parsed.format is DocumentFormat.OTHERH
    assert parsed.records == ()
    assert parsed.refusal_reason == "otherh-layout-unreadable"
    assert parsed.refusal_reason not in nb._UNCACHEABLE_REFUSALS


def test_an_empty_document_is_still_the_named_empty_refusal():
    for text in (None, "", "   \n\n\t\n"):
        detection = nb.detect_document_format_details(text)
        assert detection.format is DocumentFormat.UNKNOWN
        assert detection.reason == REFUSAL_EMPTY_DOCUMENT


def test_the_two_header_ambiguity_rules_are_not_weakened():
    two_tables = (
        "Testdorf Combined Volume\n\n"
        "Last, First        Date        Year   Place      Father     Mother\n\n"
        "Mustermann, Anna   1 Jan 1905  1905   Testdorf   Johann     Mueller, Maria\n"
        "Mueller, Johann    2 Feb 1906  1906   Testdorf   Karl       Weber, Anna\n\n"
        "Last, First        Date        Year   Place      Father     Mother\n\n"
        "Weber, Maria       3 Mar 1907  1907   Testdorf   Gustav     Adler, Elisabeth\n"
        "Adler, Karl        4 Apr 1908  1908   Testdorf   Peter      Vogt, Anna\n"
    )
    detection = nb.detect_document_format_details(two_tables)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_CONFLICTING_HEADERS

    groom_and_bride_and_parents = (
        "Testdorf Mixed Index\n\n"
        "Groom Last, First    Bride Last, First    Father    Mother    Date    Year\n\n"
        "Mustermann, Anna     Mueller, Johann      Karl      Maria     1 Jan   1930\n"
        "Mueller, Johann      Weber, Maria         Gustav    Anna      2 Feb   1931\n"
        "Weber, Maria         Adler, Karl          Peter     Elisabeth 3 Mar   1932\n"
    )
    detection = nb.detect_document_format_details(groom_and_bride_and_parents)
    assert detection.format is DocumentFormat.UNKNOWN
    assert detection.reason == REFUSAL_AMBIGUOUS_HEADER


# ---------------------------------------------------------------------------
# Projection: person facts only for the row's own person (INV-01)
# ---------------------------------------------------------------------------


def test_land_yields_a_name_mention_fact_for_the_subject_row():
    result = nb.non_bessarabian_candidates(LAND_TEXT, "Anna", "Mustermann", LAND_URL)
    assert result.format is DocumentFormat.LAND
    assert result.refusal_reason is None
    assert [fact.raw_name for fact in result.person_facts] == ["Mustermann, Anna"]
    fact = result.person_facts[0]
    assert (fact.birth_year, fact.birth_place, fact.death_year, fact.death_place) == (
        None,
        None,
        None,
        None,
    )
    assert result.candidates == []


def test_war_birth_yields_the_childs_birth_fact_and_parent_candidates():
    result = nb.non_bessarabian_candidates(
        WAR_BIRTH_TEXT, "Karl", "Mustermann", WAR_BIRTH_URL
    )
    assert result.format is DocumentFormat.WAR
    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert fact.raw_name == "Mustermann, Karl"
    assert (fact.birth_year, fact.birth_place) == ("1888", "Testdorf")
    # Two fully-named parent cells are two review candidates, anchored on the
    # parent and carrying the child's stated birth.
    assert len(result.candidates) == 2
    assert {candidate.subject_name for candidate in result.candidates} == {
        "Kessler, Friedrich",
        "Vogt, Christiana",
    }
    assert all(candidate.kind == "parent-child" for candidate in result.candidates)
    assert all(candidate.role == "parent" for candidate in result.candidates)
    assert all(
        candidate.relative_name == "Mustermann, Karl"
        and candidate.relative_birth_year == 1888
        for candidate in result.candidates
    )


def test_war_birth_parent_view_reaches_the_same_candidate():
    """D201: the claim is content-derived, so the child's visit and the
    parent's visit yield the identical candidate id."""
    child = nb.non_bessarabian_candidates(
        WAR_BIRTH_TEXT, "Karl", "Mustermann", WAR_BIRTH_URL
    )
    parent = nb.non_bessarabian_candidates(
        WAR_BIRTH_TEXT, "Friedrich", "Kessler", WAR_BIRTH_URL
    )
    child_ids = {candidate_stable_id(candidate) for candidate in child.candidates}
    parent_ids = {candidate_stable_id(candidate) for candidate in parent.candidates}
    assert child_ids & parent_ids


def test_war_marriage_yields_a_candidate_and_no_person_fact():
    result = nb.non_bessarabian_candidates(
        WAR_MARRIAGE_TEXT, "Karl", "Mustermann", WAR_MARRIAGE_URL
    )
    assert result.format is DocumentFormat.WAR
    assert result.person_facts == []
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.kind == "marriage"
    assert candidate.role == "spouse"
    # Endpoints are sorted, so either spouse's visit yields this same claim.
    assert {candidate.subject_name, candidate.relative_name} == {
        "Mustermann, Karl",
        "Mueller, Anna",
    }
    assert candidate.marriage_year == 1928


def test_prose_yields_a_candidate_for_a_stated_relationship():
    result = nb.non_bessarabian_candidates(PROSE_TEXT, "Anna", "Mustermann", PROSE_URL)
    assert result.format is DocumentFormat.PROSE
    assert result.person_facts == []
    assert [candidate.kind for candidate in result.candidates] == ["marriage"]
    assert {result.candidates[0].subject_name, result.candidates[0].relative_name} == {
        "Mustermann, Anna",
        "Mueller, Johann",
    }
    # No date is read by this grammar, so no marriage event is invented.
    assert result.candidates[0].marriage_year is None


def test_prose_name_only_row_yields_a_vital_free_person_fact():
    result = nb.non_bessarabian_candidates(PROSE_TEXT, "Karl", "Adler", PROSE_URL)
    assert result.format is DocumentFormat.PROSE
    assert [fact.raw_name for fact in result.person_facts] == ["Adler, Karl"]
    fact = result.person_facts[0]
    assert (fact.birth_year, fact.birth_place, fact.death_year, fact.death_place) == (
        None,
        None,
        None,
        None,
    )
    # No relationship candidate is minted from that person's *own* row; the one
    # candidate seen here is the other statement its name participates in (the
    # earlier row's ``sp. Adler, Karl``), which INV-01 attributes from either
    # endpoint.
    assert [candidate.kind for candidate in result.candidates] == ["marriage"]
    assert {result.candidates[0].subject_name, result.candidates[0].relative_name} == {
        "Adler, Karl",
        "Weber, Maria",
    }


def test_kobbess_person_line_yields_its_own_birth_fact():
    result = nb.non_bessarabian_candidates(KOBBESS_TEXT, "Karl", "Adler", KOBBESS_URL)
    assert result.format is DocumentFormat.OTHERH
    assert [(fact.raw_name, fact.birth_place) for fact in result.person_facts] == [
        ("Adler, Karl", "Testdorf")
    ]
    assert result.candidates == []


def test_kobbess_couple_yields_a_marriage_candidate_not_an_edge():
    result = nb.non_bessarabian_candidates(
        KOBBESS_TEXT, "Karl", "Rehberg", KOBBESS_URL
    )
    assert result.format is DocumentFormat.OTHERH
    assert result.person_facts == []
    assert [candidate.kind for candidate in result.candidates] == ["marriage"]
    assert result.marriages == []
    assert result.parent_child_facts == []


def test_ship_yields_the_subject_rows_birth_fact():
    result = nb.non_bessarabian_candidates(SHIP_TEXT, "Anna", "Mustermann", SHIP_URL)
    assert result.format is DocumentFormat.SHIP
    assert [(fact.raw_name, fact.birth_year, fact.sex) for fact in result.person_facts] == [
        ("Mustermann, Anna", "1888", "F")
    ]


# ---------------------------------------------------------------------------
# The review gate: a relationship claim is never a graph edge
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, given, surname, url",
    [
        (WAR_BIRTH_TEXT, "Karl", "Mustermann", WAR_BIRTH_URL),
        (WAR_MARRIAGE_TEXT, "Karl", "Mustermann", WAR_MARRIAGE_URL),
        (PROSE_TEXT, "Anna", "Mustermann", PROSE_URL),
        (KOBBESS_TEXT, "Karl", "Rehberg", KOBBESS_URL),
        (LAND_TEXT, "Anna", "Mustermann", LAND_URL),
        (SHIP_TEXT, "Anna", "Mustermann", SHIP_URL),
    ],
)
def test_no_new_format_creates_a_graph_edge(text, given, surname, url):
    result = nb.non_bessarabian_candidates(text, given, surname, url)
    assert result.parent_child_facts == []
    assert result.marriages == []


# ---------------------------------------------------------------------------
# The cache stores records only: a warm replay must project identically
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, given, surname, url",
    [
        (WAR_BIRTH_TEXT, "Karl", "Mustermann", WAR_BIRTH_URL),
        (WAR_MARRIAGE_TEXT, "Karl", "Mustermann", WAR_MARRIAGE_URL),
        (PROSE_TEXT, "Anna", "Mustermann", PROSE_URL),
        (KOBBESS_TEXT, "Karl", "Adler", KOBBESS_URL),
        (LAND_TEXT, "Anna", "Mustermann", LAND_URL),
        (SHIP_TEXT, "Anna", "Mustermann", SHIP_URL),
    ],
)
def test_a_warm_cache_replays_the_identical_projection(
    tmp_path, text, given, surname, url
):
    first = nb.non_bessarabian_candidates(
        text, given, surname, url, cache_dir=tmp_path
    )
    second = nb.non_bessarabian_candidates(
        text, given, surname, url, cache_dir=tmp_path
    )
    assert second.cache_hit is True
    assert [f.raw_name for f in second.person_facts] == [
        f.raw_name for f in first.person_facts
    ]
    assert [
        (f.birth_year, f.birth_place, f.death_year, f.death_place)
        for f in second.person_facts
    ] == [
        (f.birth_year, f.birth_place, f.death_year, f.death_place)
        for f in first.person_facts
    ]
    assert [
        (c.kind, c.role, c.subject_name, c.relative_name)
        for c in second.candidates
    ] == [
        (c.kind, c.role, c.subject_name, c.relative_name)
        for c in first.candidates
    ]


# ---------------------------------------------------------------------------
# Observability: the per-document line names the new formats, never a person
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, format_name, url",
    [
        (LAND_TEXT, "LAND", LAND_URL),
        (WAR_BIRTH_TEXT, "WAR", WAR_BIRTH_URL),
        (SHIP_TEXT, "SHIP", SHIP_URL),
        (PROSE_TEXT, "PROSE", PROSE_URL),
        (KOBBESS_TEXT, "OTHERH", KOBBESS_URL),
    ],
)
def test_the_debug_line_names_the_format_and_no_person(caplog, text, format_name, url):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(text, "Anna", "Mustermann", url)
    logged = caplog.text
    assert f"format={format_name}" in logged
    assert url in logged
    assert "Mustermann" not in logged
    assert "Anna" not in logged
