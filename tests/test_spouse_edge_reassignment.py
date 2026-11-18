"""Post-crawl spouse-edge endpoint repair (M060/S03 T03).

A spouse edge built from a family-sheet row carries the row's OWN stated
birth data on its ``Evidence`` (``candidate_person_id`` /
``candidate_birth_year`` / ``candidate_birth_place``). When a later
document splits the same-name group further, the endpoint the edge was
resolved onto can end up contradicted by its own source row. Prevention
cannot repair an edge that is already in the graph, so
``PersonGraph.reconcile_family_consistency`` re-decides it from that
recorded statement:

- the current endpoint must conflict under ``_describe_conflict`` (the
  machinery's own comparison -- a within-tolerance year difference or a
  missing side is not a conflict);
- exactly one same-named identity must positively agree with the stated
  data, in which case the edge and its recorded marriage move there;
- zero or several agreeing identities withhold the edge with an INV-03
  note (the edge goes, both Person nodes stay).

Fixtures are synthetic-pool names only (INV-05). The shapes mirror the
measured export: an 1882 default identity beside an 1888 identity, a
grandparent-sheet spouse edge, and an ambiguous same-named group.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph, Relationship, build_relationship
from odessa_tool.models import Evidence, Person, RelationCandidate
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_spouse_edge_reassignment")
_URL = "https://example.invalid/spouse-repair.txt"


def _person(graph: PersonGraph, given: str, surname: str, *, suffix: str | None = None, **attrs):
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0, identity_suffix=suffix)
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _spouse_edge(
    graph: PersonGraph,
    partner_id: str,
    candidate_id: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    pattern: str = "family_sheet_grandparent_spouse",
) -> None:
    """Record a spouse edge whose source row states the given data for the
    candidate endpoint (the endpoint it resolved onto)."""
    a_id, b_id = sorted((partner_id, candidate_id), key=lambda pid: int(pid[1:]))
    graph.add_relationship(Relationship(
        type="spouse",
        person_a=a_id,
        person_b=b_id,
        confidence=0.85,
        evidence=Evidence(
            document_url=_URL,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name=pattern,
            candidate_person_id=candidate_id,
            candidate_birth_year=birth_year,
            candidate_birth_place=birth_place,
        ),
    ))


def _spouse_of(graph: PersonGraph, person_id: str) -> list[str]:
    return graph.spouses_of(person_id)


def _has_spouse_edge(graph: PersonGraph, a_id: str, b_id: str) -> bool:
    pair = frozenset({a_id, b_id})
    return any(
        rel.type == "spouse" and frozenset({rel.person_a, rel.person_b}) == pair
        for rel in graph.relationships()
    )


def _changes(changes, action):
    return [change for change in changes if change.action == action]


# ---------------------------------------------------------------------------
# The measured shape: the edge sits on the same-named default, the row's
# own data names the already-existing split identity.
# ---------------------------------------------------------------------------

def test_mismatched_spouse_edge_moves_to_the_agreeing_same_named_identity():
    """The P27--P335 shape: a grandparent-sheet spouse edge resolved onto a
    same-named default while the row's own stated 1888/Arzis data describes
    an existing 1888 identity. The post-crawl pass moves the edge there."""
    graph = PersonGraph()
    # The searched subject on the document (the other endpoint).
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="13 Jun 1890", birth_place="Arzis")
    # The same-named candidate endpoint the edge was resolved onto: the
    # b.1882 default (born elsewhere, so the row's own place contradicts it).
    default = _person(graph, "Johann", "Dornbrunn", birth_year="21 Feb 1882", birth_place="Sarata")
    # The identity the row's own data actually describes -- it exists now,
    # minted by an earlier hard contradiction in the same crawl.
    split_off = _person(
        graph, "Johann", "Dornbrunn", suffix="1888",
        birth_year="1888", birth_place="Arzis",
    )
    _spouse_edge(
        graph, wife.id, default.id,
        birth_year="1888", birth_place="Arzis",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_spouse_edge(graph, wife.id, split_off.id), (
        "the edge must move to the identity the row's own stated data describes"
    )
    assert not _has_spouse_edge(graph, wife.id, default.id), (
        "the contradicted default must keep its node but lose the edge"
    )
    # INV-03: the person node survives; nothing is deleted.
    assert default.id in {person.id for person in graph.people()}
    moves = _changes(changes, "reassign-spouse")
    assert len(moves) == 1
    assert moves[0].reason == "candidate-birth-data"
    assert moves[0].person_id == split_off.id
    assert set(moves[0].related_ids) == {default.id, wife.id}
    assert moves[0].birth_year == "1888"

    # The edge's provenance travels with it: same confidence, pattern,
    # document, and a re-pointed candidate endpoint.
    moved = next(
        rel for rel in graph.relationships()
        if rel.type == "spouse" and {rel.person_a, rel.person_b} == {wife.id, split_off.id}
    )
    assert moved.evidence.document_url == _URL
    assert moved.evidence.pattern_name == "family_sheet_grandparent_spouse"
    assert moved.evidence.candidate_person_id == split_off.id
    assert moved.evidence.candidate_birth_year == "1888"
    assert moved.confidence == 0.85


def test_reassign_spouse_logs_a_name_free_ledger_line(caplog):
    graph = PersonGraph()
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="1890", birth_place="Arzis")
    default = _person(graph, "Johann", "Dornbrunn", birth_year="1882", birth_place="Sarata")
    _person(
        graph, "Johann", "Dornbrunn", suffix="1888",
        birth_year="1888", birth_place="Arzis",
    )
    _spouse_edge(graph, wife.id, default.id, birth_year="1888", birth_place="Arzis")

    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    ledger = [record.getMessage() for record in caplog.records]
    assert any("action=reassign-spouse" in line for line in ledger), (
        f"the move must write one family-consistency ledger line, got {ledger}"
    )
    # The ledger is the name-free surface: ids, a reason code and years only.
    line = next(line for line in ledger if "action=reassign-spouse" in line)
    assert "Johann" not in line and "Dornbrunn" not in line
    assert "Elisabetha" not in line and "Tannenberg" not in line
    assert _URL not in line


# ---------------------------------------------------------------------------
# Ambiguity and zero-agreement refusals (INV-03: edge rejected, people kept)
# ---------------------------------------------------------------------------

def test_two_agreeing_same_named_identities_withhold_the_edge_with_a_note():
    graph = PersonGraph()
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="1890")
    default = _person(graph, "Johann", "Dornbrunn", birth_year="1882", birth_place="Sarata")
    # Two distinct same-named identities, each vouching for one stated datum
    # (year and place respectively) -- suffixes are canonicalized by their
    # own key, so these stay separate nodes instead of re-hashing together.
    _person(graph, "Johann", "Dornbrunn", suffix="1888", birth_year="1888")
    _person(graph, "Johann", "Dornbrunn", suffix="Arzis", birth_place="Arzis")
    _spouse_edge(graph, wife.id, default.id, birth_year="1888", birth_place="Arzis")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_spouse_edge(graph, wife.id, default.id)
    for person in (wife, default):
        assert person.id in {p.id for p in graph.people()}, "INV-03: the person node stays"
    assert any(
        "Family consistency pass withheld the spouse edge" in note
        and "more than one same-named identity agrees" in note
        for note in default.notes
    ), "the ambiguous refusal must be reviewable on the contradicted endpoint"
    assert any(
        "Family consistency pass withheld the spouse edge" in note
        for note in wife.notes
    ), "INV-03 notes both endpoints"
    withheld = _changes(changes, "withhold-spouse")
    assert len(withheld) == 1
    assert withheld[0].reason == "ambiguous-candidate-identity"


def test_no_agreeing_identity_withholds_the_edge_with_a_note():
    """The row states data no same-named identity vouches for: nowhere to
    move, so the edge is rejected rather than kept on a contradicted node."""
    graph = PersonGraph()
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="1890")
    default = _person(graph, "Johann", "Dornbrunn", birth_year="1882", birth_place="Sarata")
    _spouse_edge(graph, wife.id, default.id, birth_year="1888", birth_place="Arzis")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert not _has_spouse_edge(graph, wife.id, default.id)
    assert any(
        "no same-named identity agrees" in note for note in default.notes
    )
    withheld = _changes(changes, "withhold-spouse")
    assert len(withheld) == 1
    assert withheld[0].reason == "no-agreeing-identity"


# ---------------------------------------------------------------------------
# Non-vacuity: legitimate and under-determined edges are untouched
# ---------------------------------------------------------------------------

def test_large_year_gap_alone_moves_to_the_agreeing_identity():
    """A year difference beyond the typo/calendar tolerance is a conflict on
    its own (no place needed), and the exact 1888 identity is the one
    agreeing identity."""
    graph = PersonGraph()
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="1890")
    wrong = _person(graph, "Johann", "Dornbrunn", birth_year="1840")
    split_off = _person(graph, "Johann", "Dornbrunn", suffix="1888", birth_year="1888")
    _spouse_edge(graph, wife.id, wrong.id, birth_year="1888")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_spouse_edge(graph, wife.id, split_off.id)
    assert not _has_spouse_edge(graph, wife.id, wrong.id)
    assert len(_changes(changes, "reassign-spouse")) == 1


def test_legitimate_spouse_edge_whose_endpoint_matches_the_row_is_untouched():
    graph = PersonGraph()
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="1890")
    husband = _person(graph, "Johann", "Dornbrunn", suffix="1888", birth_year="1888", birth_place="Arzis")
    _spouse_edge(graph, wife.id, husband.id, birth_year="1888", birth_place="Arzis")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_spouse_edge(graph, wife.id, husband.id)
    assert _changes(changes, "reassign-spouse") == []
    assert _changes(changes, "withhold-spouse") == []
    assert not any("Family consistency pass" in note for note in husband.notes)


def test_within_tolerance_year_difference_is_not_a_conflict():
    """1882 vs 1888 is inside CONFLICTING_YEAR_GAP_THRESHOLD: source noise,
    not a merged-identity signal. The pass must not move on it."""
    graph = PersonGraph()
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="1890")
    default = _person(graph, "Johann", "Dornbrunn", birth_year="21 Feb 1882")
    _person(graph, "Johann", "Dornbrunn", suffix="1888", birth_year="1888")
    _spouse_edge(graph, wife.id, default.id, birth_year="1888")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_spouse_edge(graph, wife.id, default.id)
    assert _changes(changes, "reassign-spouse") == []
    assert _changes(changes, "withhold-spouse") == []


def test_edge_without_recorded_candidate_data_is_untouched():
    """An export/edge written before the candidate fields existed carries no
    statement to re-decide from; silence is never a conflict."""
    graph = PersonGraph()
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="1890")
    default = _person(graph, "Johann", "Dornbrunn", birth_year="1882", birth_place="Sarata")
    _spouse_edge(graph, wife.id, default.id)

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_spouse_edge(graph, wife.id, default.id)
    assert _changes(changes, "reassign-spouse") == []


def test_non_spouse_edge_with_candidate_data_is_ignored():
    """The pass owns spouse endpoints only; a parent-child edge's candidate
    data (if ever stamped) must never re-point a parent."""
    graph = PersonGraph()
    parent = _person(graph, "Johann", "Dornbrunn", birth_year="1882", birth_place="Sarata")
    child = _person(graph, "Karl", "Dornbrunn", birth_year="1910")
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.85,
        evidence=Evidence(
            document_url=_URL,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="family_sheet_parent_child_fact",
            candidate_person_id=parent.id,
            candidate_birth_year="1888",
            candidate_birth_place="Arzis",
        ),
    ))

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert any(
        rel.type == "parent-child" and rel.person_a == parent.id
        for rel in graph.relationships()
    )
    assert _changes(changes, "reassign-spouse") == []


# ---------------------------------------------------------------------------
# Idempotency and the recorded marriage
# ---------------------------------------------------------------------------

def test_second_reconcile_call_is_a_no_op():
    graph = PersonGraph()
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="1890")
    default = _person(graph, "Johann", "Dornbrunn", birth_year="1882", birth_place="Sarata")
    split_off = _person(
        graph, "Johann", "Dornbrunn", suffix="1888",
        birth_year="1888", birth_place="Arzis",
    )
    _spouse_edge(graph, wife.id, default.id, birth_year="1888", birth_place="Arzis")

    first = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    state = {
        (rel.type, rel.person_a, rel.person_b)
        for rel in graph.relationships()
    }
    second = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert len(_changes(first, "reassign-spouse")) == 1
    assert second == [], "a second pass must find nothing left to do"
    assert {
        (rel.type, rel.person_a, rel.person_b)
        for rel in graph.relationships()
    } == state
    assert _has_spouse_edge(graph, wife.id, split_off.id)


def test_recorded_marriage_moves_with_the_stranded_edge():
    """The union's recorded marriage is provenance of the couple, so it must
    follow the moved endpoint instead of staying on a pair with no edge."""
    graph = PersonGraph()
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="1890")
    default = _person(graph, "Johann", "Dornbrunn", birth_year="1882", birth_place="Sarata")
    split_off = _person(
        graph, "Johann", "Dornbrunn", suffix="1888",
        birth_year="1888", birth_place="Arzis",
    )
    _spouse_edge(graph, wife.id, default.id, birth_year="1888", birth_place="Arzis")
    graph.record_marriage(default.id, wife.id, "1909", "Arzis")

    graph.reconcile_family_consistency(_VARIANTS, _LOG)

    recorded = {(a, b): (year, place) for a, b, year, place, _ in graph.recorded_marriages()}
    moved_key = tuple(sorted((split_off.id, wife.id)))
    old_key = tuple(sorted((default.id, wife.id)))
    assert recorded.get(moved_key) == ("1909", "Arzis")
    assert old_key not in recorded


def test_missing_candidate_endpoint_is_skipped_conservatively():
    """A recorded endpoint id that no longer names a Person (an older graph
    shape) cannot be re-decided without guessing: leave the edge alone."""
    graph = PersonGraph()
    wife = _person(graph, "Elisabetha", "Tannenberg", birth_year="1890")
    default = _person(graph, "Johann", "Dornbrunn", birth_year="1882", birth_place="Sarata")
    _spouse_edge(graph, wife.id, default.id, birth_year="1888", birth_place="Arzis")
    # Simulate a stale record: the stored endpoint id names nobody.
    for _, _, data in graph.g.edges(data=True):
        data["rel"].evidence.candidate_person_id = "P999999"

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _has_spouse_edge(graph, wife.id, default.id)
    assert _changes(changes, "reassign-spouse") == []
    assert _changes(changes, "withhold-spouse") == []


# ---------------------------------------------------------------------------
# Where the recorded statement comes from: the real edge-building seams
# ---------------------------------------------------------------------------

def test_build_relationship_stamps_the_candidates_own_data_on_a_spouse_edge():
    """Only the candidate's OWN row data is recorded -- never the D074
    record-context fallback, which says nothing about the endpoint -- and
    non-spouse edges carry nothing."""
    subject = Person(id="P1", primary_given="Elisabetha", primary_surname="Tannenberg")
    relative = Person(id="P2", primary_given="Johann", primary_surname="Dornbrunn")
    candidate = RelationCandidate(
        raw_name="Johann Dornbrunn",
        relation_type="spouse",
        role="subject-is-spouse",
        confidence=0.85,
        pattern_name="family_sheet_spouse",
        evidence_snippet="synthetic row",
        document_url=_URL,
        birth_year="1888",
        birth_place="Arzis",
        context_birth_year="1870",
        context_birth_place="Sarata",
    )

    spouse_edge = build_relationship(subject, relative, candidate)
    assert spouse_edge.evidence.candidate_person_id == "P2"
    assert spouse_edge.evidence.candidate_birth_year == "1888"
    assert spouse_edge.evidence.candidate_birth_place == "Arzis"

    child_candidate = RelationCandidate(
        raw_name="Karl Dornbrunn",
        relation_type="parent-child",
        role="subject-is-parent",
        confidence=0.85,
        pattern_name="family_sheet_parent_child_fact",
        evidence_snippet="synthetic row",
        document_url=_URL,
        birth_year="1888",
    )
    child_edge = build_relationship(subject, relative, child_candidate)
    assert child_edge.evidence.candidate_person_id is None
    assert child_edge.evidence.candidate_birth_year is None
    assert child_edge.evidence.candidate_birth_place is None


# The teplitz-shaped sheet from the T02 acceptance battery: the searched
# subject is the father row (his own 1888 data re-anchors the document), the
# mother row becomes a family_sheet_grandparent_spouse candidate.
_TEPLITZ_SHEET = (
    "husband:  Dornbrunn   Karl       1 Jan 1908 Arzis\n"
    "wife:     Moosbeck    Berta      1 Jan 1910 Arzis\n"
    "children:             Emil       1 Jan 1935 Arzis\n"
    "father:   Dornbrunn   Johann      1 Jan 1888 Arzis\n"
    "mother:   Tannenberg  Elisabetha  1 Jan 1890 Arzis\n"
)


def test_real_engine_stamps_the_candidate_data_on_the_recorded_spouse_edge():
    """End to end through the crawl seam: the grandparent-spouse edge built
    by ``process_search_hit`` carries the mother row's own stated data, so a
    later post-crawl pass can re-decide the endpoint from the edge alone."""
    graph = PersonGraph()
    default = _person(graph, "Johann", "Dornbrunn", birth_year="21 Feb 1882")
    split_off = _person(
        graph, "Johann", "Dornbrunn", suffix="1888",
        birth_year="1888", birth_place="Arzis",
    )
    crawl.process_search_hit(
        graph, default, "Johann", "Dornbrunn", _TEPLITZ_SHEET,
        "https://example.invalid/t03_teplitz.txt", 0,
        config=None, variant_table=_VARIANTS, logger=_LOG, queue=None,
    )

    spouse_edges = [
        rel for rel in graph.relationships()
        if rel.type == "spouse" and rel.evidence.pattern_name == "family_sheet_grandparent_spouse"
    ]
    assert len(spouse_edges) == 1, (
        f"the sheet must record exactly one grandparent-spouse edge, got {len(spouse_edges)}"
    )
    evidence = spouse_edges[0].evidence
    elisabetha = next(
        person for person in graph.people()
        if person.primary_given == "Elisabetha" and person.primary_surname == "Tannenberg"
    )
    assert evidence.candidate_person_id == elisabetha.id
    assert evidence.candidate_birth_year == "1 Jan 1890"
    assert evidence.candidate_birth_place == "Arzis"
    # T02's anchor routing already put the edge on the 1888 identity, so the
    # repair finds nothing to do -- this pins the stamping, not the move.
    assert graph.spouses_of(elisabetha.id) == [split_off.id]
    assert split_off.id != default.id
