"""R192 (M097/S05/T03): a withheld parent-child edge must not suppress an
otherwise-supported death fact, and the impossible-fact withholding ships a
default-on field rollback.

Two shapes, both through the real reconcile/export seams:

1. **Withheld edge, supported death.** A person's marriage and one child edge
   postdate their stated death, but a second child edge that predates it was
   withheld before the reconcile (the crawl's ordinary edge gate, a merge, or
   any earlier pass). ``_relocate_impossible_family_death`` used to see only
   the surviving family, conclude the whole family follows the death, and
   withhold the death as "death-after-family". The withheld edge is absence of
   evidence, not evidence of absence: the death is otherwise supported and
   must stay. A withheld edge whose child is dated AFTER the death, or whose
   year is implausible for this parent, still leaves the borrowed-death
   decision intact.

2. **Impossible birth, supported death.** A garbage birth (later than every
   dated child) makes a death-before-birth pair. The death is the independent,
   otherwise-supported fact; the children prove the BIRTH false. The early
   death-before-birth withhold must defer so the later birth retraction can
   reject the birth instead of losing both facts.

The S05 field rollback (``impossible_fact_withholding``) restores the
pre-M097 behaviour exactly. All names are from the committed synthetic pool
(INV-05); ledger assertions require no name or URL in a log line.
"""

from __future__ import annotations

import logging
from pathlib import Path

from odessa_tool.cli import build_arg_parser
from odessa_tool.config import CrawlConfig
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Person, Relationship
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_withheld_edge_death_fact")
_URL = "https://example.invalid/synthetic-family.txt"
_URL_CHILD_A = "https://example.invalid/synthetic-child-a.txt"
_URL_CHILD_B = "https://example.invalid/synthetic-child-b.txt"


def _person(graph, given, surname, *, url=_URL, **attrs) -> Person:
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    if attrs:
        graph.merge_person_attrs(
            person.id, **attrs,
            fact_sources={
                field: FactSource(url, f"synthetic {field}")
                for field in attrs
            },
        )
    return person


def _edge(graph, a_id, b_id, rel_type="parent-child", url=_URL) -> None:
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=url,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="synthetic",
        ),
    ))


def _reconcile(graph):
    return graph.reconcile_family_consistency(_VARIANTS, _LOG)


def _changes(changes, action):
    return [change for change in changes if change.action == action]


def _indi_block(text: str, person_id: str) -> str:
    blocks = [
        "0 " + part
        for part in text.split("\n0 ")
        if part.startswith("@") and " INDI" in part.split("\n", 1)[0]
    ]
    for block in blocks:
        if f"\n1 _SID {person_id}\n" in block + "\n":
            return block
    raise AssertionError(f"no INDI record for {person_id} in export")


def _export(graph, tmp_path: Path) -> str:
    out_path = tmp_path / "synthetic.ged"
    write_gedcom(graph, out_path, min_confidence_for_structural_fam=0.5)
    return out_path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Shape 1: a withheld pre-death child edge must not suppress the death
# ---------------------------------------------------------------------------

def _withheld_edge_family(graph, *, withheld_child_year="1850"):
    """Parent death 1855; a child born 1850 whose edge is withheld, a child
    born 1880 whose edge survives, and a marriage in 1881. Only the withheld
    1850 child predates the death."""
    parent = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1810", death_year="1855", sex="M",
    )
    withheld_child = _person(
        graph, "Christian", "Ehrenhold", birth_year=withheld_child_year,
    )
    survivor_child = _person(
        graph, "Anna", "Ehrenhold", birth_year="1880", url=_URL_CHILD_B,
    )
    spouse = _person(graph, "Rosine", "Quellmoor", birth_year="1815", sex="F")
    _edge(graph, parent.id, withheld_child.id, url=_URL_CHILD_A)
    _edge(graph, parent.id, survivor_child.id, url=_URL_CHILD_B)
    _edge(graph, parent.id, spouse.id, "spouse")
    graph.record_marriage(parent.id, spouse.id, "1881", "Neu Arcis")
    graph.withhold_relationship(
        parent.id, withheld_child.id, "parent-child",
        "synthetic earlier edge withhold",
    )
    return parent, withheld_child, survivor_child


def test_a_withheld_pre_death_child_edge_does_not_suppress_the_death():
    graph = PersonGraph()
    parent, _withheld, _survivor = _withheld_edge_family(graph)

    changes = _reconcile(graph)

    # The death is otherwise supported by the 1850 child, so it stays ...
    assert parent.death_year == "1855"
    assert not _changes(changes, "withhold-death")
    assert graph.get_person(parent.id) is parent
    assert not any(
        "withheld this person's stated death" in note for note in parent.notes
    )
    # ... and only the unrelated earlier edge withhold is the record's shape.
    withheld_edges = _changes(changes, "withhold-edge")
    assert withheld_edges, changes
    assert all(change.person_id != parent.id for change in withheld_edges)


def test_the_supported_death_reaches_the_gedcom(tmp_path):
    graph = PersonGraph()
    parent, _withheld, _survivor = _withheld_edge_family(graph)

    _reconcile(graph)
    block = _indi_block(_export(graph, tmp_path), parent.id)

    assert "1 DEAT" in block
    assert "2 DATE 1855" in block


def test_without_the_withheld_edge_the_borrowed_death_is_still_withheld():
    # Negative control: the guard reads the withheld edge, it is not a blanket
    # "never withhold a death-after-family". Without that child the family
    # really does follow the death and the death is withheld as before.
    graph = PersonGraph()
    parent = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1810", death_year="1855", sex="M",
    )
    child = _person(graph, "Anna", "Ehrenhold", birth_year="1880")
    spouse = _person(graph, "Rosine", "Quellmoor", birth_year="1815", sex="F")
    _edge(graph, parent.id, child.id)
    _edge(graph, parent.id, spouse.id, "spouse")
    graph.record_marriage(parent.id, spouse.id, "1881", "Neu Arcis")

    changes = _reconcile(graph)

    assert parent.death_year is None
    withheld = _changes(changes, "withhold-death")
    assert len(withheld) == 1
    assert withheld[0].reason == "death-after-family"
    assert graph.get_person(parent.id) is parent


def test_a_withheld_post_death_child_edge_does_not_protect_the_death():
    # A child born after the death cannot support it: the withheld year is
    # after the generation threshold, so the borrowed-death decision stands.
    graph = PersonGraph()
    parent, _withheld, _survivor = _withheld_edge_family(
        graph, withheld_child_year="1900",
    )

    changes = _reconcile(graph)

    assert parent.death_year is None
    withheld = _changes(changes, "withhold-death")
    assert len(withheld) == 1
    assert withheld[0].reason == "death-after-family"


def test_an_implausible_withheld_child_year_does_not_protect_the_death():
    # A child born before the parent's own plausible childbearing floor is a
    # misattributed edge, not evidence about the death.
    graph = PersonGraph()
    parent, _withheld, _survivor = _withheld_edge_family(
        graph, withheld_child_year="1700",
    )

    changes = _reconcile(graph)

    assert parent.death_year is None
    assert len(_changes(changes, "withhold-death")) == 1


# ---------------------------------------------------------------------------
# Shape 2: a death before a birth the children prove false
# ---------------------------------------------------------------------------

def _contradicted_birth_family(graph):
    """Father birth 1950 is later than both children (1900, 1910); the death
    1930 is consistent with the children and is the supporting fact."""
    parent = _person(
        graph, "Gottlieb", "Ehrenhold",
        birth_year="1950", death_year="1930", birth_place="Leipzig", sex="M",
    )
    child_a = _person(
        graph, "Christian", "Ehrenhold", birth_year="1900", url=_URL_CHILD_A,
    )
    child_b = _person(
        graph, "Anna", "Ehrenhold", birth_year="1910", url=_URL_CHILD_B,
    )
    _edge(graph, parent.id, child_a.id, url=_URL_CHILD_A)
    _edge(graph, parent.id, child_b.id, url=_URL_CHILD_B)
    return parent, child_a, child_b


def test_the_birth_is_withheld_and_the_independent_death_stays():
    graph = PersonGraph()
    parent, child_a, child_b = _contradicted_birth_family(graph)

    changes = _reconcile(graph)

    assert parent.birth_year is None
    assert parent.death_year == "1930"
    withheld_births = _changes(changes, "withhold-birth")
    assert len(withheld_births) == 1
    assert withheld_births[0].reason == "birth-after-children"
    assert not _changes(changes, "withhold-death")
    # The edges the garbage birth contradicted survive with the person.
    assert _has_parent_edge(graph, parent.id, child_a.id)
    assert _has_parent_edge(graph, parent.id, child_b.id)


def _has_parent_edge(graph, parent_id, child_id) -> bool:
    return any(
        rel.type == "parent-child"
        and rel.person_a == parent_id
        and rel.person_b == child_id
        for rel in graph.relationships()
    )


def test_the_independent_death_reaches_the_gedcom(tmp_path):
    graph = PersonGraph()
    parent, _child_a, _child_b = _contradicted_birth_family(graph)

    _reconcile(graph)
    block = _indi_block(_export(graph, tmp_path), parent.id)

    assert "1 DEAT" in block
    assert "2 DATE 1930" in block
    assert "1 BIRT" not in block
    assert "2 DATE 1950" not in block


# ---------------------------------------------------------------------------
# Shape 3: the default-on field rollback
# ---------------------------------------------------------------------------

def test_rollback_restores_the_pre_fix_withheld_edge_death_withhold():
    graph = PersonGraph(impossible_fact_withholding=False)
    parent, _withheld, _survivor = _withheld_edge_family(graph)

    changes = _reconcile(graph)

    assert parent.death_year is None
    withheld = _changes(changes, "withhold-death")
    assert len(withheld) == 1
    assert withheld[0].reason == "death-after-family"


def test_rollback_restores_the_pre_fix_contradicted_birth_shape():
    graph = PersonGraph(impossible_fact_withholding=False)
    parent, _child_a, _child_b = _contradicted_birth_family(graph)

    changes = _reconcile(graph)

    # The pre-M097 engine withheld the death (not the birth) and then the
    # edges the birth contradicted -- both sides of the old outcome.
    assert parent.birth_year == "1950"
    assert parent.death_year is None
    assert len(_changes(changes, "withhold-death")) == 1
    assert not _changes(changes, "withhold-birth")


def test_config_default_is_on_and_cli_flag_rolls_back():
    assert CrawlConfig(
        given_name="Gottlieb", surname="Ehrenhold",
        contact="test@example.invalid",
    ).impossible_fact_withholding is True

    parser = build_arg_parser()
    defaults = parser.parse_args([])
    rolled_back = parser.parse_args(["--no-impossible-fact-withholding"])

    assert defaults.impossible_fact_withholding is True
    assert rolled_back.impossible_fact_withholding is False


def test_the_flag_travels_on_the_graph():
    assert PersonGraph().impossible_fact_withholding is True
    assert (
        PersonGraph(impossible_fact_withholding=False)
        .impossible_fact_withholding is False
    )
