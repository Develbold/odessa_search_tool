"""M097/S04 (R191): register-variant rows of ONE child collapse to one
identity at mint time.

Two register volumes transcribe the same child.  Each row states the same
name, the same full birth date, the same birth place and the same two parent
names, but the identity suffix the engine mints for such a row is
document-local: one volume keys the child on its resolved parent pair, the
other on a birth-year collision suffix (or on nothing).  The same child is
therefore minted twice, and when one row's parent edge is then refused by an
ordinary gate the second identity keeps only the other parent -- the
"mother-only half family" the export shows beside the child's real family.
The existing post-crawl merges cannot repair it: they require the two
identities' recorded parent SETS to agree, and one of them records one
parent.

The fix is a parent-pair+birth identity key consulted at identity-mint time:
a mention stating the same name key, the same FULL birth date, the same birth
place and the same two parent names as an identity already minted in this run
joins that identity instead of minting a second one.  INV-02 is unchanged --
the key is exact canonical equality of the record's own stated fields (no
similarity, no tolerance, no name guessing), and anything partial (a missing
date component, a missing place, fewer than two named parents) is not a key
at all, so those mentions keep the historic routing.

Shapes:

* collapse: two volumes, one child, identical name/date/place/pair -> ONE
  identity carrying both parents, one family, no half family;
* rollback: ``register_variant_dedup = False`` restores the pre-fix pair of
  identities (including the mother-only half family);
* conflicting birth data (a differing day, a differing place) -> never
  merged;
* distinct parent pairs -> never merged;
* a year-only row -> not a key, never merged;
* wiring: the default-on ``CrawlConfig`` field and its ``--no-...`` CLI flag.

Every surname/given name is invented (INV-05); extraction is replaced by
fixed facts for the two synthetic volumes and no transport runs.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.cli import build_arg_parser
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import ExtractionResult, ParentChildFact, PersonFact
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_register_variant_dedup")

_VOLUME_ONE = "https://example.invalid/register-volume-one.txt"
_VOLUME_TWO = "https://example.invalid/register-volume-two.txt"

_FATHER = ("Gottlieb", "Kienholz")
_MOTHER = ("Rosina", "Quellmoor")
_OTHER_FATHER = ("Konrad", "Dornfeld")
_CHILD = ("Otto Emil", "Kienholz")

_BIRTH_DATE = "15 Apr 1919"
_BIRTH_PLACE = "Sarata"

# The two document-local identity suffixes one child can be minted under: the
# pair-keyed suffix of a volume whose same-named rows are not separable, and
# the birth-year collision suffix of a volume that disambiguates the row
# within its own document.
_PAIR_SUFFIX = "register-parents gottlieb kienholz rosina quellmoor"
_YEAR_SUFFIX = "1919"

_ROW_CHILD = "Kienholz, Otto Emil        15 Apr 1919  Sarata"
_ROW_FATHER = "father:    Kienholz        Gottlieb"
_ROW_MOTHER = "mother:    Quellmoor        Rosina"


def _parent_cell(
    url: str,
    parent: tuple[str, str],
    other: tuple[str, str],
    sex: str,
    suffix: str | None,
    *,
    birth_date: str,
    birth_place: str,
) -> ParentChildFact:
    """One parent cell of a register row: the fact's own side plus the row's
    opposite cell, both carrying the row's child birth data and the same
    document-local child identity suffix."""
    return ParentChildFact(
        parent_name=f"{parent[0]} {parent[1]}",
        child_name=f"{_CHILD[0]} {_CHILD[1]}",
        document_url=url,
        evidence_snippet=_ROW_CHILD,
        child_evidence_text=_ROW_CHILD,
        parent_evidence_text=_ROW_FATHER if sex == "M" else _ROW_MOTHER,
        child_birth_year=birth_date,
        child_birth_place=birth_place,
        child_identity_suffix=suffix,
        child_identity_source="parent-pair" if suffix else None,
        co_parent_name=f"{other[0]} {other[1]}",
        parent_cell_only=True,
        parent_sex=sex,
        parent_cell_origin="register",
    )


def _extraction_for(
    url: str,
    *,
    second_birth: str = _BIRTH_DATE,
    second_place: str = _BIRTH_PLACE,
    second_father: tuple[str, str] = _FATHER,
) -> ExtractionResult:
    """The fixed extraction of each synthetic register volume.

    Volume one states the row under the pair-keyed suffix and both parent
    cells.  Volume two states the SAME row (same name, same full date, same
    place, same two parent names) under its own birth-year suffix; its
    father-side fact is refused by the ordinary chronological gate -- the
    transcription's father cell resolves to a father recorded as dead before
    this child's birth -- so only the mother edge is left to record.  That is
    the state this test starts from: the row still states the pair through
    the opposite cell the mother-side fact carries.
    """
    if url == _VOLUME_ONE:
        return ExtractionResult(
            person_facts=[PersonFact(
                raw_name=f"{_CHILD[0]} {_CHILD[1]}",
                birth_year=_BIRTH_DATE,
                birth_place=_BIRTH_PLACE,
                identity_suffix=_PAIR_SUFFIX,
                identity_source="parent-pair",
                document_url=_VOLUME_ONE,
                evidence={
                    "birth_year": _ROW_CHILD,
                    "birth_place": _ROW_CHILD,
                },
            )],
            parent_child_facts=[
                _parent_cell(
                    _VOLUME_ONE, _FATHER, _MOTHER, "M", _PAIR_SUFFIX,
                    birth_date=_BIRTH_DATE, birth_place=_BIRTH_PLACE,
                ),
                _parent_cell(
                    _VOLUME_ONE, _MOTHER, _FATHER, "F", _PAIR_SUFFIX,
                    birth_date=_BIRTH_DATE, birth_place=_BIRTH_PLACE,
                ),
            ],
        )
    assert url == _VOLUME_TWO
    return ExtractionResult(
        person_facts=[PersonFact(
            raw_name=f"{_CHILD[0]} {_CHILD[1]}",
            birth_year=second_birth,
            birth_place=second_place,
            identity_suffix=_YEAR_SUFFIX,
            identity_source="parent-pair",
            document_url=_VOLUME_TWO,
            evidence={
                "birth_year": _ROW_CHILD,
                "birth_place": _ROW_CHILD,
            },
        )],
        parent_child_facts=[
            _parent_cell(
                _VOLUME_TWO, _MOTHER, second_father, "F", _YEAR_SUFFIX,
                birth_date=second_birth, birth_place=second_place,
            ),
        ],
    )


def _replay(monkeypatch, *, dedup: bool = True, **second_row) -> PersonGraph:
    """Drive the real engine seam once per synthetic volume, in order.

    Volume one runs first, so the child's pair-keyed identity (and its full
    family) exists before volume two's row is read.
    """

    def fake_extract(document_text, given, surname, document_url, **kwargs):
        return _extraction_for(document_url, **second_row)

    monkeypatch.setattr(crawl, "extract_relatives", fake_extract)
    graph = PersonGraph(register_variant_dedup=dedup)
    variant_table = load_variant_table()
    subject = graph.get_or_create_person(*_FATHER, variant_table, 0)
    for url in (_VOLUME_ONE, _VOLUME_TWO):
        crawl.process_search_hit(
            graph, subject, _FATHER[0], _FATHER[1], "synthetic document text",
            url, 0, config=None, variant_table=variant_table, logger=_LOG,
            queue=None,
        )
    return graph


def _children(graph: PersonGraph) -> list:
    return [
        person for person in graph.people()
        if person.primary_given == _CHILD[0]
        and person.primary_surname == _CHILD[1]
    ]


def _parent_names(graph: PersonGraph, child_id: str) -> set[str]:
    return {
        graph.get_person(parent_id).display_name()
        for parent_id in graph.parents_of(child_id)
    }


def _child_families(graph: PersonGraph, child_id: str) -> list:
    return [fam for fam in graph.families() if child_id in fam.child_ids]


def _mother_only_children(graph: PersonGraph, mother_name: str) -> list:
    return [
        person for person in _children(graph)
        if _parent_names(graph, person.id) == {mother_name}
    ]


# ---------------------------------------------------------------------------
# 1. The collapse
# ---------------------------------------------------------------------------

def test_two_volumes_of_one_register_row_collapse_to_one_identity(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    graph = _replay(monkeypatch)

    children = _children(graph)
    assert len(children) == 1, (
        "the two volumes transcribe ONE child (same name, same full birth "
        f"date, same place, same parent pair); got {len(children)} identities"
    )
    child = children[0]

    # The child keeps one family carrying BOTH parents, and no same-named
    # identity is left holding only the mother (the half family is gone).
    father_name = f"{_FATHER[0]} {_FATHER[1]}"
    mother_name = f"{_MOTHER[0]} {_MOTHER[1]}"
    assert _parent_names(graph, child.id) == {father_name, mother_name}
    families = _child_families(graph, child.id)
    assert len(families) == 1
    assert child.id in families[0].child_ids
    assert _mother_only_children(graph, mother_name) == []

    # One name-free ledger line records the mint-time rejoin (INV-05: person
    # id plus an opaque digest only).
    ledger = [
        record.getMessage() for record in caplog.records
        if "[register-variant]" in record.getMessage()
    ]
    assert ledger, "the mint-time rejoin must be reviewable in the run log"
    for line in ledger:
        for forbidden in (
            _CHILD[0], _CHILD[1], _FATHER[0], _FATHER[1],
            _MOTHER[0], _MOTHER[1], "1919", _BIRTH_PLACE,
            _VOLUME_ONE, _VOLUME_TWO,
        ):
            assert forbidden not in line, f"ledger line must stay name-free: {line}"


def test_rollback_restores_the_pre_fix_duplicate_and_half_family(monkeypatch):
    graph = _replay(monkeypatch, dedup=False)

    children = _children(graph)
    assert len(children) == 2, (
        "with the field rollback the pre-M097 routing must be restored "
        "exactly: the second volume mints its own identity"
    )
    father_name = f"{_FATHER[0]} {_FATHER[1]}"
    mother_name = f"{_MOTHER[0]} {_MOTHER[1]}"
    parent_sets = {frozenset(_parent_names(graph, child.id)) for child in children}
    assert frozenset({father_name, mother_name}) in parent_sets
    assert frozenset({mother_name}) in parent_sets, (
        "the rollback must reproduce the mother-only half family exactly"
    )
    half_family_children = _mother_only_children(graph, mother_name)
    assert len(half_family_children) == 1
    half_families = _child_families(graph, half_family_children[0].id)
    assert len(half_families) == 1
    assert half_families[0].wife_id is None or half_families[0].husb_id is None


# ---------------------------------------------------------------------------
# 2. Refusals -- the key is exact, so anything different stays split
# ---------------------------------------------------------------------------

def test_conflicting_birth_day_is_never_merged(monkeypatch):
    graph = _replay(monkeypatch, second_birth="16 Apr 1919")

    assert len(_children(graph)) == 2, (
        "a differing birth DAY is conflicting birth data: INV-02 forbids "
        "merging on the within-threshold tolerance"
    )


def test_conflicting_birth_place_is_never_merged(monkeypatch):
    graph = _replay(monkeypatch, second_place="Neu Arcis")

    assert len(_children(graph)) == 2


def test_distinct_parent_pair_is_never_merged(monkeypatch):
    graph = _replay(monkeypatch, second_father=_OTHER_FATHER)

    children = _children(graph)
    assert len(children) == 2, (
        "the two rows state different fathers, so they are different "
        "families' statements about one name -- never one child"
    )
    mother_name = f"{_MOTHER[0]} {_MOTHER[1]}"
    assert mother_name in _parent_names(graph, children[1].id) | _parent_names(
        graph, children[0].id,
    )


def test_year_only_birth_data_is_not_a_key(monkeypatch):
    """Only a full recorded date plus a place keys the rejoin: a year-only
    row is the twin-ambiguous shape and keeps the historic routing."""
    graph = _replay(monkeypatch, second_birth="1919")

    assert len(_children(graph)) == 2


# ---------------------------------------------------------------------------
# 3. Wire-level: the default-on field rollback and its CLI flag
# ---------------------------------------------------------------------------

def test_config_default_is_on_and_cli_flag_rolls_back():
    assert CrawlConfig(
        given_name="Otto Emil", surname="Kienholz", contact="test@example.invalid",
    ).register_variant_dedup is True

    parser = build_arg_parser()
    defaults = parser.parse_args([])
    rolled_back = parser.parse_args(["--no-register-variant-dedup"])

    assert defaults.register_variant_dedup is True
    assert rolled_back.register_variant_dedup is False
