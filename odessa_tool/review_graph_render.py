"""On-demand rendering of one review-explorer family graph.

The review export deliberately does not render family SVGs any more: one
matplotlib page per family-edged person is the dominant export cost, and a
review session usually opens only a handful of people. This module rebuilds
the one-hop family graph from the review index alone and renders it through
the same byte-deterministic matplotlib body the exporter uses, so a graph is
produced only when the explorer actually asks for it.

The review index is self-contained (R036): it carries every person, every
relationship and every primitive node/edge attribute the exporter's flat
graph needs. Nothing here reads the crawl cache or the network, and nothing
here writes to disk; the bytes go straight back to the explorer's response.

Parity contract: ``_person_node_attrs`` / ``_relationship_edge_attrs`` in
graph_export own the attribute vocabulary, and ``_ImmediateFamilyIndex`` owns
the one-hop selection rule. The builders below restate that rule over the
index, and ``tests/test_review_explorer.py`` pins the node/edge set so the
two can never drift apart. Relationship order comes from the index (it is
sorted there), so an export-time SVG and a lazily rendered SVG for the same
family may draw parallel edges in a different z-order; the graph set, labels
and links are identical.

Import is deliberately lazy in ``review_explorer``: that module stays
stdlib-only at import time, and this one pulls in networkx + matplotlib only
when a graph is actually requested.
"""

from __future__ import annotations

import networkx as nx

from .graph_export import _render_person_svg_bytes_from_flat
from .person_identity import stable_person_id

#: The node attributes graph_export._person_node_attrs writes, keyed by the
#: review-index fact field that carries each vital value.
_FACT_NODE_FIELDS = (
    ("sex", "sex"),
    ("birth_year", "birth_year"),
    ("birth_place", "birth_place"),
    ("death_year", "death_year"),
    ("death_place", "death_place"),
)


class NoFamilyEdges(ValueError):
    """The person exists but has no relationship edge, so there is no family
    sheet to draw (the exporter's ``no-family-edges`` reason)."""


def has_family_edges(index: dict, person_id: str) -> bool:
    """True when the person appears in at least one relationship -- exactly
    the exporter's ``family_index.endpoint_ids`` membership test."""
    return any(
        rel.get("person_a") == person_id or rel.get("person_b") == person_id
        for rel in index.get("relationships") or ()
    )


def _fact_value(person: dict, field: str) -> str:
    """The index fact value for one vital field, or "" when absent. The
    index stores vitals as fact objects; the graph renderer's node attrs
    need the bare value."""
    for fact in person.get("facts") or ():
        if fact.get("field") == field:
            return fact.get("value") or ""
    return ""


def _person_node_attrs(person: dict) -> dict:
    """The index-side mirror of graph_export._person_node_attrs: the same
    primitive keys and the same stringification rules, so a sheet rendered
    from the index labels nodes exactly like the exporter's sheet.

    ``stable_id`` is the D150 cross-crawl content id. The exporter gets it
    from ``PersonGraph.person_stable_id``; this mirror prefers an explicit
    ``stable_id`` on the index person entry when a newer index carries one
    and otherwise derives the identical value from the indexed name and
    vital facts, so a lazily rendered sheet keeps byte-parity with the
    export-time sheet either way."""
    attrs = {
        "stable_id": person.get("stable_id") or stable_person_id(
            person.get("primary_given") or "",
            person.get("primary_surname") or "",
            birth_year=_fact_value(person, "birth_year"),
            birth_place=_fact_value(person, "birth_place"),
            death_year=_fact_value(person, "death_year"),
            death_place=_fact_value(person, "death_place"),
        ),
        "label": (
            f"{person.get('primary_given') or ''} {person.get('primary_surname') or ''}"
        ).strip(),
        "given_names": ", ".join(sorted(person.get("given_names") or ())),
        "surnames": ", ".join(sorted(person.get("surnames") or ())),
        "depth_discovered": person.get("depth_discovered", 0),
        "sources": ", ".join(person.get("sources") or ()),
    }
    for attr, field in _FACT_NODE_FIELDS:
        attrs[attr] = _fact_value(person, field)
    return attrs


def _relationship_edge_attrs(rel: dict) -> dict:
    """The index-side mirror of graph_export._relationship_edge_attrs."""
    evidence = rel.get("evidence") or {}
    return {
        "type": rel.get("type") or "",
        "confidence": rel.get("confidence", 0),
        "pattern": evidence.get("pattern_name") or "",
        "source_url": evidence.get("document_url") or "",
        "evidence": (evidence.get("evidence_text") or "")[:300],
    }


def immediate_family_from_index(index: dict, person_id: str) -> nx.MultiDiGraph:
    """The person plus their exact one-hop family, built from the review
    index with the same selection rule as graph_export._ImmediateFamilyIndex:

    - family nodes are the subject and the other endpoint of each of the
      subject's incident edges;
    - family edges are the incident edges of every family member, restricted
      to edges whose BOTH endpoints are family members (which keeps the
      parents' spouse edge on a child's sheet and drops an edge into an
      out-of-family relative);
    - nodes are added in sorted id order, edges in index order.

    A missing person entry is tolerated as a bare node, mirroring the
    exporter's flattening. An unknown subject id raises KeyError; a person
    with no relationships raises NoFamilyEdges (there is nothing to draw).
    """
    people_by_id = {person["id"]: person for person in index.get("people") or ()}
    if person_id not in people_by_id:
        raise KeyError(person_id)

    relationships = index.get("relationships") or ()
    incident: dict[str, list[int]] = {}
    for seq, rel in enumerate(relationships):
        incident.setdefault(rel["person_a"], []).append(seq)
        incident.setdefault(rel["person_b"], []).append(seq)

    if not incident.get(person_id):
        raise NoFamilyEdges(person_id)

    family_ids = {person_id}
    for seq in incident[person_id]:
        rel = relationships[seq]
        if rel["person_a"] == person_id and rel["person_b"] != person_id:
            family_ids.add(rel["person_b"])
        elif rel["person_b"] == person_id and rel["person_a"] != person_id:
            family_ids.add(rel["person_a"])

    family_seqs: set[int] = set()
    for fid in family_ids:
        family_seqs.update(incident.get(fid, ()))

    flat = nx.MultiDiGraph()
    for pid in sorted(family_ids):
        person = people_by_id.get(pid)
        if person is None:
            flat.add_node(pid)  # bare node, as the exporter's flattening does
        else:
            flat.add_node(pid, **_person_node_attrs(person))
    for seq in sorted(family_seqs):
        rel = relationships[seq]
        if rel["person_a"] in family_ids and rel["person_b"] in family_ids:
            flat.add_edge(rel["person_a"], rel["person_b"], **_relationship_edge_attrs(rel))
    return flat


def render_person_svg_bytes(index: dict, person_id: str) -> bytes:
    """Render one person's one-hop family sheet to SVG bytes.

    Raises KeyError for an unknown person, NoFamilyEdges for a person with no
    relationships, and whatever the matplotlib renderer raises on failure --
    the explorer maps each to an honest HTTP response.
    """
    flat = immediate_family_from_index(index, person_id)
    return _render_person_svg_bytes_from_flat(flat, person_id)
