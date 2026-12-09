"""Fix 2/A' unit tests.

The crawl records a parent-cell's labelled sex (D-14) and
``reconcile_family_consistency`` applies it to a still-unsexed parent AFTER
the parent-cell shift repair (sub-pass 5c), so a pair of co-parents that
would otherwise be two unsexed people becomes judgeable by the same-sex
co-parent guard instead of rendering an arbitrary HUSB/WIFE couple. The apply
only fills a gap: a parent the repair already re-attributed (or deliberately
left ambiguous) is never overwritten.

INV-05: synthetic names only.
"""

from __future__ import annotations

import logging

from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_parent_cell_sex_apply")

_DOC = "https://example.invalid/doc.txt"


def _evidence():
    return Evidence(
        document_url=_DOC,
        search_name="",
        category="",
        snippet_text="",
        pattern_name="family_sheet_parent_child_fact",
        note="",
    )


def _fact_source(evidence_text: str = "the parent-cell row") -> FactSource:
    return FactSource(_DOC, evidence_text)


def _parent_child(graph: PersonGraph, parent_name, child_name):
    parent = graph.get_or_create_person(*parent_name, _VARIANTS, 0)
    child = graph.get_or_create_person(*child_name, _VARIANTS, 0)
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.85,
        evidence=_evidence(),
    ))
    return parent, child


def test_parent_cell_sex_is_applied_to_an_unsexed_parent():
    graph = PersonGraph()
    parent, _child = _parent_child(graph, ("Otto", "Brenner"), ("Anna", "Brenner"))
    assert graph.get_person(parent.id).sex is None

    graph.record_parent_cell_sex(parent.id, "M", _fact_source())
    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert graph.get_person(parent.id).sex == "M"


def test_parent_cell_sex_does_not_overwrite_an_existing_sex():
    graph = PersonGraph()
    parent, _child = _parent_child(graph, ("Otto", "Brenner"), ("Anna", "Brenner"))
    # A cell the shift repair already re-attributed (or another source already
    # stated) must win; the late claim fills only a gap, never overwrites.
    graph.get_person(parent.id).sex = "F"

    graph.record_parent_cell_sex(parent.id, "M", _fact_source())
    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert graph.get_person(parent.id).sex == "F"


def test_parent_cell_sex_claims_are_consumed():
    graph = PersonGraph()
    parent, _child = _parent_child(graph, ("Otto", "Brenner"), ("Anna", "Brenner"))
    graph.record_parent_cell_sex(parent.id, "M", _fact_source())
    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    assert graph._parent_cell_sex_claims == []

    # A second reconcile finds no claim, so it stays idempotent.
    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    assert graph.get_person(parent.id).sex == "M"


def test_parent_cell_sex_carries_its_source():
    # The applied sex must keep the document and matched row it came from,
    # so the export cites the source instead of flagging a source-less gap.
    graph = PersonGraph()
    parent, _child = _parent_child(graph, ("Otto", "Brenner"), ("Anna", "Brenner"))
    graph.record_parent_cell_sex(parent.id, "M", _fact_source("husband: Otto Brenner 1841"))
    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    winner = graph.get_person(parent.id).winner_statement("sex")
    assert winner is not None
    assert winner.document_url == _DOC
    assert winner.evidence and winner.evidence[0].evidence_text == "husband: Otto Brenner 1841"
