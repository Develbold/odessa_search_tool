"""Register record-kind honesty (T03 / M010 S01).

A death-register-shaped document's when-blob is a DEATH date; pre-T03 it
landed in the PersonFact's birth slots (plan-time probe .gsd/exec/3c084292
emitted ``birth_year='14 Feb 1921'`` from a synthetic aligned death
register) -- the mislabeled-poison half of the infant-death-row defect
class. The survey's step 3 (docs/vital_record_formats.md: "Derive the
record kind ... from the document's first line, and cross-check it against
the header tokens. If they disagree, or if the document has more than one
header line, bail out") is now implemented.

Pinned here:
* death-kind rows state death data and never birth data -- at the parsed
  row, the emitted fact, and the merged-person level;
* birth-kind output is byte-identical to the pre-T03 contract (golden);
* baptism-kind rows route as birth-kind (the survey's birth-event class);
* the three refusal classes (kind-undecidable, kind-disagrees,
  multi-section) log their reason codes and emit nothing;
* birth-kind register rows feed the record-context document map
  (T03 item 3) and death-kind rows feed nothing;
* the register-shaped infant reproduction (T02's degenerate split over a
  pure death register): the adult's real marriage survives and the row's
  death demonstrably never enters a birth slot.

All names are from SYNTHETIC_POOL (INV-05) -- the Weber/Mueller/Dornfeld/
Steinmark/Quellenfeld/Bergmann/Kessler families already used by the
tracked fixtures; the real-corpus acceptance is the operator's warm-cache
re-export at the main checkout, recorded in the slice plan, never
fabricated here.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl, registers, sanity
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import (
    ParentChildFact,
    PersonFact,
    _record_context_birth_data,
    extract_relatives,
)
from odessa_tool.graph import _canonical_identity_suffix
from odessa_tool.models import SearchHit
from odessa_tool.registers import (
    REFUSAL_KIND_DISAGREES,
    REFUSAL_KIND_UNDECIDABLE,
    REFUSAL_MULTI_SECTION,
    _derive_record_kind,
    _find_header,
    _parse_rows,
    _roles,
    register_candidates,
)

_LOG = logging.getLogger("test_registers_death_kind")
_URL = "https://example.invalid/register-refused.txt"

# The reviewed REG-FM column geometry (tests/test_registers.py's layout).
_REG_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge"
)


def _register_doc(title: str, rows: list[str]) -> str:
    return "\n".join([title, "", _REG_HEADER, *rows]) + "\n"


# A pure death register: the when-blob is the DEATH date. The first row is
# the register-shaped Bergmann pin: the deceased carries the same name as
# the father the row states (same given+surname), and the death date (29
# Sep 1853) sits BEFORE the adult's real 1878 marriage -- pre-T03 the date
# rode the birth slots; post-T03 it is death data on the split identity.
DEATH_REGISTER_DOC = _register_doc(
    "Neu Arcis Death Records, 1850-1860 (R. Vennhaus)",
    [
        "Weber, Friedrich             29 Sep 1853 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
        "Weber, Otto                   2 Mar 1854 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
        "Weber, Amalie                14 Nov 1855 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
        "Dornbrunn, Jakob             28 Dec 1856 Arzis         Adam            Quellmoor, Eva          1766532/1 109",
        "Steinmark, Magdalene         18 Jan 1858 Arzis         Friedrich       Quellenfeld, Christiana 2766533/1 14",
        "Quellenfeld, Christiana      23 Jun 1858 Arzis         Peter                                   2766533/1 14",
    ],
)
_DEATH_REGISTER_URL = "https://example.invalid/weber-death-register.txt"


# The real arc186db.txt death-register geometry: the header carries a
# "Birthplace" column (the deceased's origin) that _header_tokens fuses with
# the register page ("Pge Birthplace"), and pre-fix _roles' "place" substring
# folded BOTH into death_place, producing "Neu Arcis 29 Neu Arcis".
_DEATH_BIRTHPLACE_HEADER = (
    "Last, First                   Date   Year Place      Father     "
    "Mother                  Film/It   Pge Birthplace  Remarks"
)


def _death_birthplace_row(name, date, year_place, father, mother, film, pge_bp):
    return (
        f"{name:<30}{date:<7}{year_place:<16}{father:<11}"
        f"{mother:<24}{film:<10}{pge_bp:<16}"
    )


DEATH_BIRTHPLACE_DOC = "\n".join([
    "Neu Arcis Death Records, 1861-1880 (R. Vennhaus)",
    "",
    _DEATH_BIRTHPLACE_HEADER,
    _death_birthplace_row("Weber, Friedrich", "29 Sep", "1853 Arzis", "Friedrich", "Mueller, Christina", "1766533/1", "14  Arzis"),
    _death_birthplace_row("Weber, Otto", "2 Mar", "1854 Arzis", "Friedrich", "Mueller, Christina", "1766533/1", "14  Arzis"),
    _death_birthplace_row("Dornbrunn, Jakob", "28 Dec", "1856 Arzis", "Adam", "Quellmoor, Eva", "1766532/1", "109 Arzis"),
    _death_birthplace_row("Steinmark, Magdalene", "18 Jan", "1858 Arzis", "Friedrich", "Quellenfeld, Christiana", "2766533/1", "14  Arzis"),
    _death_birthplace_row("Quellenfeld, Christiana", "23 Jun", "1858 Arzis", "Peter", "", "2766533/1", "14  Arzis"),
]) + "\n"

# The register-shaped adult's own sheet: his birth data and his real 1878
# marriage -- the marriage the infant death row must not kill.
ADULT_SEED_DOC = (
    "husband:   Weber            Friedrich        1 Jan 1852 Arzis\n"
    "wife:      Mueller          Christina        1 Jan 1855 Arzis  m. 3 Jun 1878 in Arzis\n"
)
_ADULT_SEED_URL = "https://example.invalid/weber-seed.txt"

# A birth-kind register whose LAST Wilhelm row states no birth data (an
# undated entry): its mention routes against the birth data the record
# states for the name -- the T03 item-3 route.
BIRTH_DOC_DATA_LESS_ROW = _register_doc(
    "Neu Arcis Birth Records, 1850-1860 (R. Vennhaus)",
    [
        "Weber, Friedrich             29 Sep 1853 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
        "Weber, Wilhelm                3 Mar 1854 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
        "Weber, Wilhelm                                         Friedrich       Mueller, Christina      1766533/1 14",
        "Dornbrunn, Jakob             28 Dec 1856 Arzis         Adam            Quellmoor, Eva          1766532/1 109",
        "Steinmark, Magdalene         18 Jan 1858 Arzis         Friedrich       Quellenfeld, Christiana 2766533/1 14",
        "Quellenfeld, Christiana      23 Jun 1858 Arzis         Peter                                   2766533/1 14",
    ],
)
_DATA_LESS_ROW_URL = "https://example.invalid/weber-undated-row.txt"

# The three refusal classes (T03 item 1). Each is a register-shaped table;
# the kind gate refuses before any column geometry is trusted.
# kind-undecidable: the survey's "Film NN - a Koblenz Extraction" title
# class -- no kind vocabulary in the lines before the header.
KIND_UNDECIDABLE_DOC = _register_doc(
    "Film 1766533 - a Koblenz Extraction",
    [
        "Weber, Friedrich             29 Sep 1853 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
        "Weber, Otto                   2 Mar 1854 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
        "Weber, Amalie                14 Nov 1855 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
        "Dornbrunn, Jakob             28 Dec 1856 Arzis         Adam            Quellmoor, Eva          1766532/1 109",
        "Steinmark, Magdalene         18 Jan 1858 Arzis         Friedrich       Quellenfeld, Christiana 2766533/1 14",
        "Quellenfeld, Christiana      23 Jun 1858 Arzis         Peter                                   2766533/1 14",
    ],
)

# kind-disagrees, both directions: the header's own column vocabulary names
# the opposite EVENT class ("Date of Death" column on a first line claiming
# births; "Birth Date" column on a first line claiming deaths). A "Birth
# Place" column is deliberately NOT a disagreement on a death register
# (M050/S02): it names the deceased's origin, a when-column for that record
# kind, and the Bessarabian Village Death Records 187x shape depends on that
# exemption -- see tests/test_registers_bvd_death.py.
DISAGREEING_DEATH_COLUMN_DOC = "\n".join([
    "Neu Arcis Birth Records (synthetic)",
    "",
    "Last, First                   Date   Date of Death  Place         Father          Mother",
    "Weber, Friedrich             29 Sep 1853           Arzis         Friedrich       Mueller, Christina",
    "Weber, Otto                   2 Mar 1854           Arzis         Friedrich       Mueller, Christina",
    "Weber, Amalie                14 Nov 1855           Arzis         Friedrich       Mueller, Christina",
    "Dornbrunn, Jakob             28 Dec 1856           Arzis         Adam            Quellmoor, Eva",
    "Steinmark, Magdalene         18 Jan 1858           Arzis         Friedrich       Quellenfeld, Christiana",
    "Quellenfeld, Christiana      23 Jun 1858           Arzis         Peter",
]) + "\n"

DISAGREEING_BIRTH_COLUMN_DOC = "\n".join([
    "Neu Arcis Death Records (synthetic)",
    "",
    "Last, First     D/M   Year   Birth Date       Father          Mother",
    "Weber, Friedrich       1853   Arzis             Friedrich       Mueller, Christina",
    "Weber, Otto            1854   Arzis             Friedrich       Mueller, Christina",
    "Weber, Amalie          1855   Arzis             Friedrich       Mueller, Christina",
    "Dornbrunn, Jakob       1856   Arzis             Adam            Quellmoor, Eva",
    "Steinmark, Magdalene   1858   Arzis             Friedrich       Quellenfeld, Christiana",
    "Quellenfeld, Christiana 1858  Arzis             Peter",
]) + "\n"

# multi-section: two Father+Mother header lines in one document (the
# survey's snebgb-d births+deaths shape -- one geometry, two semantics).
# The title states exactly one kind so the undecidable rule cannot mask it.
MULTI_SECTION_DOC = "\n".join([
    "Neu Arcis Birth Records (synthetic)",
    "",
    _REG_HEADER,
    "Weber, Friedrich             29 Sep 1853 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
    "Weber, Otto                   2 Mar 1854 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
    "Weber, Amalie                14 Nov 1855 Arzis         Friedrich       Mueller, Christina      1766533/1 14",
    "Dornbrunn, Jakob             28 Dec 1856 Arzis         Adam            Quellmoor, Eva          1766532/1 109",
    "",
    "Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge",
    "Steinmark, Magdalene         18 Jan 1858 Arzis         Friedrich       Quellenfeld, Christiana 2766533/1 14",
    "Quellenfeld, Christiana      23 Jun 1858 Arzis         Peter                                   2766533/1 14",
]) + "\n"

_DOCS = {
    _DEATH_REGISTER_URL: DEATH_REGISTER_DOC,
    _ADULT_SEED_URL: ADULT_SEED_DOC,
    _DATA_LESS_ROW_URL: BIRTH_DOC_DATA_LESS_ROW,
}


def _patch(monkeypatch, hits_by_name):
    """Stub the transport for ONE scenario's search map (test_crawl_budget
    conventions: the real orchestrator over stubbed transport)."""
    monkeypatch.setattr(crawl, "discover_form", lambda s, logger: {})
    monkeypatch.setattr(
        crawl, "search_all_categories",
        lambda session, fc, g, s, logger, vf, mh, state=None: list(
            hits_by_name.get((g, s), [])
        ),
    )
    monkeypatch.setattr(
        crawl, "fetch_document", lambda s, url, logger: _DOCS.get(url, "")
    )


def _run_crawl(monkeypatch, given, surname, hits_by_name):
    _patch(monkeypatch, hits_by_name)
    return crawl.run_crawl(
        CrawlConfig(
            given_name=given, surname=surname, max_tree_search_depth=2,
            max_requests=100, contact="test@example.invalid",
            use_cache=False, cache_dir=None,
        ),
        _LOG,
    )


def _identities(graph, given, surname):
    return {
        suffix: person_id
        for (g, s, suffix), person_id in graph._identity_index.items()
        if (g, s) == (given, surname)
    }


# The birth-kind golden: the byte-identical contract for the reviewed
# fixture (tests/test_registers.py's _DOC), field by field.
_BIRTH_GOLDEN_DOC = (
    "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
    "\n"
    "Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge\n"
    "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14\n"
    "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14\n"
    "Steinmark, Pauline            25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14\n"
    "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109\n"
    "Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8\n"
    "Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14\n"
)
_MAGDALENE_RAW_ROW = (
    "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich"
    "       Quellenfeld, Christiana  2766533/1 14"
)
_GOLDEN_URL = "https://example.invalid/arc190ba.txt"


# ----------------------------------------------------------------------
# The kind derivation itself
# ----------------------------------------------------------------------

def _retitled(doc: str, title: str) -> str:
    return doc.replace(doc.splitlines()[0], title)


def test_kind_derivation_reads_the_document_leading_lines():
    index, header = _find_header(DEATH_REGISTER_DOC)
    assert _derive_record_kind(DEATH_REGISTER_DOC, index, header) == ("death", None)
    for title, want in (
        ("Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)", "birth"),
        ("Geburtsregister von Friedenstal", "birth"),
        ("Neu Arcis Birth and Death Records", None),  # more than one class named
        ("Film 1766533 - a Koblenz Extraction", None),  # the survey's no-kind class
    ):
        doc = _retitled(DEATH_REGISTER_DOC, title)
        index, header = _find_header(doc)
        kind, _reason = _derive_record_kind(doc, index, header)
        assert kind == want, (title, kind)


def test_german_kind_vocabulary():
    for title, want in (
        ("Geburtsregister von Arzis", "birth"),
        ("Geborene zu Neu Arcis, 1870-1880", "birth"),
        ("Todesfall-Register Neu Arcis", "death"),
        ("Sterberegister von Friedenstal", "death"),
        ("Gestorbene zu Arzis", "death"),
        ("Taufregister von Arzis", "baptism"),
    ):
        doc = _retitled(DEATH_REGISTER_DOC, title)
        index, header = _find_header(doc)
        kind, reason = _derive_record_kind(doc, index, header)
        assert kind == want and reason is None, (title, kind, reason)


# ----------------------------------------------------------------------
# (a) death-kind rows: death data, never birth data
# ----------------------------------------------------------------------

def test_death_kind_rows_state_death_data_and_never_birth_data():
    rows = _parse_rows(DEATH_REGISTER_DOC)
    assert rows, "the death-shaped register parses (kind=death)"
    assert all(r.birth_year is None and r.birth_place is None for r in rows), (
        "a death-kind row's dates must never sit in the birth slots"
    )
    assert all(r.death_year is not None for r in rows)
    deceased = next(r for r in rows if r.given == "Friedrich" and r.surname == "Weber")
    assert deceased.death_year == "29 Sep 1853"
    assert deceased.death_place == "Arzis"


def test_death_register_birthplace_column_does_not_enter_death_place():
    """The deceased's origin column ("Birthplace", fused with the register
    page as "Pge Birthplace") must not leak into death_place: a death-kind
    row states a single place with no page number and no doubled place (the
    "Neu Arcis 29 Neu Arcis" defect)."""
    rows = _parse_rows(DEATH_BIRTHPLACE_DOC)
    assert rows, "the death register with a Birthplace column parses (kind=death)"
    deceased = next(r for r in rows if r.given == "Friedrich" and r.surname == "Weber")
    assert deceased.death_year == "29 Sep 1853"
    assert deceased.death_place == "Arzis"
    for r in rows:
        assert r.death_place == "Arzis", r


def test_death_register_birthplace_column_parses_as_origin_place():
    """M094/S01 T01: the death register's "Pge Birthplace" column is the
    deceased's ORIGIN, read into ``_Row.origin_place`` with the page peeled
    off (never into ``birth_place`` -- a death row states no birth data)."""
    rows = _parse_rows(DEATH_BIRTHPLACE_DOC)
    assert rows
    assert all(r.origin_place == "Arzis" for r in rows), [r.origin_place for r in rows]
    assert all(r.birth_year is None and r.birth_place is None for r in rows)


def test_death_register_origin_round_trips_row_to_person_fact():
    """The emitted death fact carries the origin as ``origin_birth_place``
    and cites the row under ``birth_place`` (R015: the row is the evidence),
    while the fact's own birth slot stays None (record-kind honesty)."""
    result = register_candidates(DEATH_BIRTHPLACE_DOC, "Friedrich", "Weber", _DEATH_REGISTER_URL)
    deceased = next(f for f in result.person_facts if f.is_subject)
    assert deceased.origin_birth_place == "Arzis"
    assert deceased.birth_place is None
    assert deceased.death_place == "Arzis"
    assert deceased.evidence["birth_place"] == deceased.evidence["death_place"]
    # Parent-cell facts are not the row's own mention and carry no origin.
    assert all(
        f.origin_birth_place is None
        for f in result.person_facts if not f.is_subject
    )


def test_death_register_without_a_birthplace_column_has_no_origin():
    """A death register with no Birthplace/Born column yields origin None at
    the row and the fact -- every existing death row is unchanged."""
    rows = _parse_rows(DEATH_REGISTER_DOC)
    assert rows and all(r.origin_place is None for r in rows)
    result = register_candidates(DEATH_REGISTER_DOC, "Friedrich", "Weber", _DEATH_REGISTER_URL)
    assert all(f.origin_birth_place is None for f in result.person_facts)
    assert set(next(f for f in result.person_facts if f.is_subject).evidence) == {
        "death_year", "death_place",
    }


def test_birth_kind_keeps_birthplace_label_as_a_when_column():
    """Death-kind-only: retitled as a birth register, the same "Pge
    Birthplace" column stays a when-column (the pre-T01 parse, byte for
    byte) and no origin is read."""
    doc = _retitled(DEATH_BIRTHPLACE_DOC, "Neu Arcis Birth Records, 1861-1880 (R. Vennhaus)")
    rows = _parse_rows(doc)
    assert rows and all(r.origin_place is None for r in rows)
    assert all(r.birth_year is not None and r.birth_place is not None for r in rows)


def test_born_label_is_an_origin_role_only_for_death_kind():
    """The "Birthplace" spelling stays a when-column on a birth register
    (byte-identical), while the "Born"/"Pge Born" spelling maps to the
    death-kind origin role and to nothing on a birth register -- exactly as
    before T01."""
    birthplace = ["Last, First", "Date", "Year Place", "Father", "Mother", "Birthplace"]
    death = _roles(birthplace, "death")
    assert death is not None and death.get("origin") == 5
    assert 5 not in death["when"]
    birth = _roles(birthplace, "birth")
    assert birth is not None and "origin" not in birth
    assert 5 in birth["when"]

    born = ["Last, First", "Date", "Year Place", "Father", "Mother", "Pge Born"]
    death = _roles(born, "death")
    assert death is not None and death.get("origin") == 5
    assert 5 not in death["when"]
    birth = _roles(born, "birth")
    assert birth is not None and "origin" not in birth


def test_death_kind_candidates_emit_death_facts_with_no_birth_data_and_context_free_pcfs():
    result = register_candidates(DEATH_REGISTER_DOC, "Friedrich", "Weber", _DEATH_REGISTER_URL)
    # Exactly two facts named Friedrich Weber: the row's own mention
    # (subject, death data) and the father cell's mention (sex M, nothing).
    weber_facts = [f for f in result.person_facts if f.raw_name == "Friedrich Weber"]
    assert len(weber_facts) == 2
    father_fact, deceased_fact = sorted(weber_facts, key=lambda f: f.is_subject)
    assert father_fact.sex == "M" and father_fact.death_year is None \
        and father_fact.birth_year is None
    assert father_fact.context_birth_year is None and father_fact.context_birth_place is None
    assert deceased_fact.is_subject
    assert deceased_fact.birth_year is None and deceased_fact.birth_place is None
    assert deceased_fact.death_year == "29 Sep 1853" and deceased_fact.death_place == "Arzis"
    # The death row's evidence keys follow the fields it states (R015).
    assert set(deceased_fact.evidence) == {"death_year", "death_place"}
    # Death-kind rows feed the context map nothing, so even these data-less
    # mentions carry no context (a pure death register states no birth data).
    assert deceased_fact.context_birth_year is None and deceased_fact.context_birth_place is None
    # Both parent-child facts carry NO child birth data and no child
    # context -- the register describes a death, not a birth.
    pcfs = [p for p in result.parent_child_facts if p.child_name == "Friedrich Weber"]
    assert {p.parent_name for p in pcfs} == {"Friedrich Weber", "Christina Mueller"}
    assert all(
        p.child_birth_year is None and p.child_birth_place is None
        and p.child_context_birth_year is None and p.child_context_birth_place is None
        for p in pcfs
    )
    assert all(p.parent_birth_year is None and p.parent_context_birth_year is None for p in pcfs)


def test_baptism_kind_rows_route_as_birth_kind():
    doc = _retitled(DEATH_REGISTER_DOC, "Taufregister von Arzis")
    rows = _parse_rows(doc)
    assert rows and all(r.death_year is None for r in rows)
    assert rows[0].birth_year == "29 Sep 1853" and rows[0].birth_place == "Arzis"


def test_birth_kind_rows_keep_the_pre_t03_slots_and_no_death_fields():
    rows = _parse_rows(_BIRTH_GOLDEN_DOC)
    assert rows
    assert all(
        r.birth_year is not None and r.death_year is None and r.death_place is None
        for r in rows
    )


# ----------------------------------------------------------------------
# (b) the birth-kind golden: byte-identical emission
# ----------------------------------------------------------------------

def test_birth_kind_register_emission_is_byte_identical_golden():
    """Every field of the emitted facts for the reviewed birth-kind fixture
    equals the pre-T03 contract: birth data in the birth slots, per-field
    row evidence, no death fields, sex from the labelled column (D-14),
    the surname-inference note display-only -- and no context anywhere,
    because every row states its own birth data."""
    result = register_candidates(_BIRTH_GOLDEN_DOC, "Magdalene", "Steinmark", _GOLDEN_URL)
    assert result.person_facts == [
        PersonFact(
            "Magdalene Steinmark", "18 Jan 1908", "Neu Arcis", None, None, None, None, True,
            document_url=_GOLDEN_URL,
            evidence={"birth_year": _MAGDALENE_RAW_ROW, "birth_place": _MAGDALENE_RAW_ROW},
        ),
        PersonFact(
            raw_name="Friedrich Steinmark", sex="M", document_url=_GOLDEN_URL,
            evidence={"sex": _MAGDALENE_RAW_ROW},
            evidence_notes={"sex": "(father's surname inferred from the family surname)"},
            # M060/S02: a parent cell's fact is not the row's own mention --
            # the row names the child -- so crawl.py's provenance guard is
            # exempt for it (the flag is False, not the old default).
            row_name_is_fact_subject=False,
        ),
        PersonFact(
            raw_name="Christiana Quellenfeld", sex="F", document_url=_GOLDEN_URL,
            evidence={"sex": _MAGDALENE_RAW_ROW},
            # M060/S02: parent-cell fact, same exemption as the father above.
            row_name_is_fact_subject=False,
        ),
    ]
    assert result.parent_child_facts == [
        ParentChildFact(
            "Friedrich Steinmark", "Magdalene Steinmark", _GOLDEN_URL, _MAGDALENE_RAW_ROW,
            child_birth_year="18 Jan 1908", child_birth_place="Neu Arcis",
            evidence_note="(father's surname inferred from the family surname)",
            # M042/S04: the row's opposite column names this child's other
            # parent -- the record's own parent pair.
            co_parent_name="Christiana Quellenfeld",
            # R089 (M042/S06): a register Father/Mother column is a
            # parent-cell discovery.
            parent_cell_only=True,
            # M050/S04 T04: the labelled column's sex and the register
            # origin tag (crawl routing metadata).
            parent_sex="M",
            parent_cell_origin="register",
        ),
        ParentChildFact(
            "Christiana Quellenfeld", "Magdalene Steinmark", _GOLDEN_URL, _MAGDALENE_RAW_ROW,
            child_birth_year="18 Jan 1908", child_birth_place="Neu Arcis",
            co_parent_name="Friedrich Steinmark",
            parent_cell_only=True,
            parent_sex="F",
            parent_cell_origin="register",
        ),
    ]


def test_birth_kind_golden_survives_full_extraction_with_context_never_attached():
    result = extract_relatives(_BIRTH_GOLDEN_DOC, "Magdalene", "Steinmark", _GOLDEN_URL)
    magdalene = next(pf for pf in result.person_facts if pf.raw_name == "Magdalene Steinmark")
    assert magdalene.birth_year == "18 Jan 1908" and magdalene.death_year is None
    assert magdalene.context_birth_year is None and magdalene.context_birth_place is None


# ----------------------------------------------------------------------
# (c) the three refusal classes
# ----------------------------------------------------------------------

def test_kind_undecidable_document_refuses_and_logs(caplog):
    assert _parse_rows(KIND_UNDECIDABLE_DOC) == []
    assert registers._refusal_reason(KIND_UNDECIDABLE_DOC) == REFUSAL_KIND_UNDECIDABLE
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        result = register_candidates(KIND_UNDECIDABLE_DOC, "Friedrich", "Weber", _URL)
    assert not result.person_facts and not result.parent_child_facts
    assert any(
        REFUSAL_KIND_UNDECIDABLE in m and _URL in m for m in caplog.messages
    ), f"Expected a DEBUG refusal log with reason and URL, got: {caplog.messages}"


def test_kind_disagrees_document_refuses_and_logs_both_directions(caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        for doc in (DISAGREEING_DEATH_COLUMN_DOC, DISAGREEING_BIRTH_COLUMN_DOC):
            assert _parse_rows(doc) == []
            assert registers._refusal_reason(doc) == REFUSAL_KIND_DISAGREES
            result = register_candidates(doc, "Friedrich", "Weber", _URL)
            assert not result.person_facts and not result.parent_child_facts
    assert any(
        REFUSAL_KIND_DISAGREES in m and _URL in m for m in caplog.messages
    ), f"Expected a DEBUG refusal log with {REFUSAL_KIND_DISAGREES} and URL, got: {caplog.messages}"


def test_multi_section_document_refuses_and_logs(caplog):
    assert _parse_rows(MULTI_SECTION_DOC) == []
    assert registers._refusal_reason(MULTI_SECTION_DOC) == REFUSAL_MULTI_SECTION
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        result = register_candidates(MULTI_SECTION_DOC, "Friedrich", "Weber", _URL)
    assert not result.person_facts and not result.parent_child_facts
    assert any(
        REFUSAL_MULTI_SECTION in m and _URL in m for m in caplog.messages
    ), f"Expected a DEBUG refusal log with reason and URL, got: {caplog.messages}"


def test_refusal_reason_codes_match_the_vocabulary_strings():
    assert REFUSAL_KIND_UNDECIDABLE == "kind-undecidable"
    assert REFUSAL_KIND_DISAGREES == "kind-disagrees"
    assert REFUSAL_MULTI_SECTION == "multi-section"


# ----------------------------------------------------------------------
# (d) the register-shaped infant reproduction, end to end
# ----------------------------------------------------------------------

def test_death_register_infant_reproduction_leaves_the_adult_unpoisoned(monkeypatch):
    graph = _run_crawl(monkeypatch, "Friedrich", "Weber", {
        ("Friedrich", "Weber"): [
            SearchHit(document_url=_ADULT_SEED_URL, snippet=""),
            SearchHit(document_url=_DEATH_REGISTER_URL, snippet=""),
        ],
        ("Christina", "Mueller"): [],
    })
    ids = _identities(graph, "friedrich", "weber")
    assert None in ids and len(ids) == 2, ids
    adult = graph._people[ids[None]]
    suffix, split_id = next((s, pid) for s, pid in ids.items() if s is not None)
    infant = graph._people[split_id]

    # The split identity carries the row's when-blob as DEATH data and NO
    # birth data; the adult carries neither.
    assert suffix == _canonical_identity_suffix(f"distinct-from-{adult.id}")
    assert infant.birth_year is None and infant.birth_place is None
    assert infant.death_year == "29 Sep 1853" and infant.death_place == "Arzis"
    assert adult.birth_year == "1 Jan 1852" and adult.death_year is None \
        and adult.death_place is None

    # The row's death date demonstrably never entered a birth slot anywhere
    # in this graph: no person carries a day-month-shaped birth string.
    assert all("Sep" not in (p.birth_year or "") for p in graph.people())

    # The record's parent-child edge is built between the two identities,
    # and the father-cell mention did NOT fuse onto the infant (T03's
    # event-row mark on the degenerate guard): the split carries no sex.
    edges = {
        (r.person_a, r.person_b)
        for r in graph.relationships() if r.type == "parent-child"
    }
    assert (adult.id, split_id) in edges
    assert infant.sex is None

    # The adult's real 1878 marriage survives the infant's 1853 death.
    wife = next(p for p in graph.people() if p.primary_surname == "Mueller")
    spouse_ids = set()
    for rel in graph.relationships():
        if rel.type == "spouse" and adult.id in (rel.person_a, rel.person_b):
            spouse_ids.update((rel.person_a, rel.person_b))
    spouse_ids.discard(adult.id)
    assert wife.id in spouse_ids, (wife.display_name(), spouse_ids)
    assert sanity.check_marriage(adult, wife, "3 Jun 1878") is None


# ----------------------------------------------------------------------
# T03 item 3: register rows join the record-context document map
# ----------------------------------------------------------------------

def test_birth_kind_register_rows_feed_the_document_map():
    """The builder's document-level map carries a birth-kind register's
    stated birth data under the same canonical keys (T03 item 3); a death
    register's rows feed nothing (they state no birth data of their own --
    skipped naturally by the data-less-row guard)."""
    _blocks, doc_map = _record_context_birth_data(BIRTH_DOC_DATA_LESS_ROW)
    assert doc_map[("wilhelm", "weber")] == [("3 Mar 1854", "Arzis")]

    _blocks, doc_map = _record_context_birth_data(DEATH_REGISTER_DOC)
    assert doc_map == {}


def test_data_less_birth_kind_row_mention_takes_the_records_stated_birth_data():
    """The item-3 route: an undated birth-kind row's mention (and its pcf
    child side) carries the birth data the SAME record states for the name;
    the data-stating row's own fact never carries context (own data wins)."""
    result = register_candidates(BIRTH_DOC_DATA_LESS_ROW, "Wilhelm", "Weber", _DATA_LESS_ROW_URL)
    facts = [f for f in result.person_facts if f.raw_name == "Wilhelm Weber"]
    assert len(facts) == 2
    dated = next(f for f in facts if f.birth_year is not None)
    data_less = next(f for f in facts if f.birth_year is None)
    assert dated.birth_year == "3 Mar 1854" and dated.context_birth_year is None
    assert data_less.context_birth_year == "3 Mar 1854"
    assert data_less.context_birth_place == "Arzis"
    # Both Wilhelm rows share their stated parents, so no row pair is
    # provably different and no parentage is withheld for them.
    pcfs = [p for p in result.parent_child_facts if p.child_name == "Wilhelm Weber"]
    assert len(pcfs) == 4, "each row's father and mother are both emitted"
    dated_pcfs = [p for p in pcfs if p.child_birth_year is not None]
    data_less_pcfs = [p for p in pcfs if p.child_birth_year is None]
    assert len(dated_pcfs) == 2 and all(p.child_context_birth_year is None for p in dated_pcfs)
    assert all(
        p.child_context_birth_year == "3 Mar 1854" and p.child_context_birth_place == "Arzis"
        for p in data_less_pcfs
    )