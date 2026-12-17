"""M055/S05/T02: accepted review candidates applied through the existing gates.

The non-Bessarabian relationship parsers (SPOUSE, RENZ, OTHERH/glueckbm) emit
``CandidateFact`` rows behind the review gate and never touch the graph.  This
suite proves the *other* half of that contract: an ACCEPTED candidate becomes
the same ``RelationCandidate``/``Relationship`` shapes the document path
emits, passes through the same identity resolution and sanity/structural
checks, and a rejected or pending one reaches nothing -- no node, no edge, no
GEDCOM line.

Graph-level assertions only: the real ``apply_accepted_candidates`` pass (and
one end-to-end ``run_crawl`` with stubbed transport) is exercised, never a
mocked internal.

Every name and place is drawn from the committed synthetic pool
(``scripts/scan_personal_data.py``); no real personal data is carried
(INV-05).  All transport is stubbed and the on-disk cache is disabled.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.candidate_facts import CandidateFact, CandidateStore, candidate_stable_id
from odessa_tool.config import CrawlConfig
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship, SearchHit
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_candidate_application")
_LOG.addHandler(logging.NullHandler())

_SPOUSE_URL = "https://example.invalid/docs/spouse-candidates-01"
_PARENT_URL = "https://example.invalid/docs/parent-child-candidates-01"
_MARRIAGE_URL = "https://example.invalid/docs/marriage-candidates-01"
_SNIPPET = "Wilhelm Gruneberg | Anna Brauer | Koblenz"


# ---------------------------------------------------------------------------
# Synthetic candidate builders
# ---------------------------------------------------------------------------


def make_spouse(**overrides) -> CandidateFact:
    """A well-formed synthetic SPOUSE candidate."""
    fields = dict(
        format="SPOUSE",
        kind="spouse",
        role="husband",
        subject_name="Wilhelm Gruneberg",
        relative_name="Anna Brauer",
        document_url=_SPOUSE_URL,
        row_index=0,
        evidence_snippet=_SNIPPET,
        subject_birth_year=1895,
        relative_birth_year=1898,
    )
    fields.update(overrides)
    return CandidateFact(**fields)


def make_parent_child(**overrides) -> CandidateFact:
    """A well-formed synthetic parent-anchored parent-child candidate."""
    fields = dict(
        format="OTHERH",
        kind="parent-child",
        role="father",
        subject_name="Sterbweiderich Steinmark",
        relative_name="Lydia Steinmark",
        document_url=_PARENT_URL,
        row_index=1,
        evidence_snippet="Steinmark, Lydia | Sterbweiderich | Christiana",
        relative_birth_year=1883,
    )
    fields.update(overrides)
    return CandidateFact(**fields)


def make_marriage(**overrides) -> CandidateFact:
    """A well-formed synthetic direction-free marriage candidate."""
    fields = dict(
        format="RENZ",
        kind="marriage",
        role="spouse",
        subject_name="Sterbweiderich Steinmark",
        relative_name="Christiana Dornfeld",
        document_url=_MARRIAGE_URL,
        row_index=2,
        evidence_snippet="Sterbweiderich Steinmark --- Christiana Dornfeld 1875 Arzis",
        marriage_year=1875,
        marriage_place="Arzis",
    )
    fields.update(overrides)
    return CandidateFact(**fields)


def _store(tmp_path, *facts: CandidateFact) -> CandidateStore:
    """A store holding *facts*, every one recorded as a pending candidate."""
    store = CandidateStore(tmp_path / "candidates.jsonl")
    for fact in facts:
        store.record_candidate(fact)
    return store


def _accept(store: CandidateStore, fact: CandidateFact) -> str:
    """Accept one recorded candidate and return its stable id."""
    candidate_id = candidate_stable_id(fact)
    store.set_status(candidate_id, "accepted")
    return candidate_id


def _reject(store: CandidateStore, fact: CandidateFact) -> str:
    """Reject one recorded candidate and return its stable id."""
    candidate_id = candidate_stable_id(fact)
    store.set_status(candidate_id, "rejected")
    return candidate_id


def _person(graph: PersonGraph, given: str, surname: str, *args, **kwargs):
    """A person node through the graph's ordinary identity seam."""
    return graph.get_or_create_person(given, surname, _VARIANTS, *args, **kwargs)


def _relationships(graph: PersonGraph) -> list[tuple[str, str, str, str]]:
    """(type, person_a, person_b, pattern) for every edge, sorted."""
    return sorted(
        (rel.type, rel.person_a, rel.person_b, rel.evidence.pattern_name)
        for rel in graph.relationships()
    )


# ---------------------------------------------------------------------------
# Accepted candidates: the documents path's shapes, through the gates
# ---------------------------------------------------------------------------


def test_accepted_spouse_candidate_creates_one_edge_through_the_gates(tmp_path):
    """An accepted spouse candidate becomes the document path's spouse edge."""
    graph = PersonGraph()
    subject = _person(graph, "Wilhelm", "Gruneberg", 0)
    graph.merge_person_attrs(subject.id, birth_year="1895")

    fact = make_spouse()
    store = _store(tmp_path, fact)
    candidate_id = _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert result.counts() == {
        crawl.CANDIDATE_APPLY_APPLIED: 1,
        crawl.CANDIDATE_APPLY_ALREADY_APPLIED: 0,
        crawl.CANDIDATE_APPLY_WITHHELD: 0,
        crawl.CANDIDATE_APPLY_SKIPPED: 0,
    }
    (outcome,) = result.applied
    assert outcome.candidate_id == candidate_id
    assert outcome.kind == "spouse"

    rels = list(graph.relationships())
    assert len(rels) == 1
    (rel,) = rels
    assert rel.type == "spouse"
    assert {rel.person_a, rel.person_b} == {subject.id, _person(graph, "Anna", "Brauer", 0).id}
    # Same evidence shape the document path builds: the pattern names the
    # format and kind, the snippet is the row's verbatim text.
    assert rel.evidence.pattern_name == "non_bessarabian_spouse_spouse_candidate"
    assert rel.evidence.document_url == _SPOUSE_URL
    assert rel.evidence.snippet_text == _SNIPPET
    assert rel.confidence == 0.85
    # No gate note on an admitted edge.
    assert all(not person.notes for person in graph.people())


def test_accepted_parent_child_candidate_points_parent_to_child(tmp_path):
    """The parent-anchored row yields the document path's parent -> child edge."""
    graph = PersonGraph()
    parent = _person(graph, "Sterbweiderich", "Steinmark", 0)
    graph.merge_person_attrs(parent.id, birth_year="1850")
    child = _person(graph, "Lydia", "Steinmark", 1)
    graph.merge_person_attrs(child.id, birth_year="1883")

    fact = make_parent_child()
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert len(result.applied) == 1
    (rel,) = list(graph.relationships())
    assert rel.type == "parent-child"
    assert rel.person_a == parent.id
    assert rel.person_b == child.id
    assert rel.evidence.pattern_name == "non_bessarabian_otherh_parent_child_candidate"
    # The child's stated birth data was merged exactly as the document path
    # merges an admitted candidate's own row data.
    assert graph.get_person(child.id).birth_year == "1883"


def test_mother_role_candidate_also_points_parent_to_child(tmp_path):
    """A mother-anchored row maps to the same parent direction as a father row."""
    graph = PersonGraph()
    mother = _person(graph, "Christiana", "Dornfeld", 0)
    graph.merge_person_attrs(mother.id, birth_year="1858")
    child = _person(graph, "Magdalene", "Steinmark", 1)
    graph.merge_person_attrs(child.id, birth_year="1883")

    fact = make_parent_child(
        role="mother",
        subject_name="Christiana Dornfeld",
        relative_name="Magdalene Steinmark",
    )
    store = _store(tmp_path, fact)
    _accept(store, fact)

    crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (rel,) = list(graph.relationships())
    assert rel.type == "parent-child"
    assert rel.person_a == mother.id
    assert rel.person_b == child.id


def test_accepted_marriage_candidate_records_union_and_its_data(tmp_path):
    """A marriage candidate builds the spouse edge and records the union."""
    graph = PersonGraph()
    groom = _person(graph, "Sterbweiderich", "Steinmark", 0)
    bride = _person(graph, "Christiana", "Dornfeld", 0)

    fact = make_marriage()
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert len(result.applied) == 1
    (rel,) = list(graph.relationships())
    assert rel.type == "spouse"
    assert {rel.person_a, rel.person_b} == {groom.id, bride.id}
    assert rel.evidence.pattern_name == "non_bessarabian_renz_marriage_candidate"

    (recorded,) = graph.recorded_marriages()
    a_id, b_id, year, place, provenance = recorded
    assert {a_id, b_id} == {groom.id, bride.id}
    assert (year, place) == ("1875", "Arzis")
    assert provenance["marriage_year"].document_url == _MARRIAGE_URL


def test_accepted_spouse_candidate_is_checked_against_the_recorded_marriage(tmp_path):
    """A spouse candidate runs sanity against a marriage the graph already holds.

    The document path consults its ``marriage_by_pair`` index; the apply pass
    must consult the graph's recorded marriage for the same reason.  Here the
    recorded marriage falls after the subject's death, so the edge is withheld
    even though the candidate row states no marriage data of its own.
    """
    graph = PersonGraph()
    subject = _person(graph, "Wilhelm", "Gruneberg", 0)
    graph.merge_person_attrs(subject.id, birth_year="1850", death_year="1890")
    spouse = _person(graph, "Anna", "Brauer", 0)
    graph.record_marriage(subject.id, spouse.id, "1900", None)

    fact = make_spouse(subject_birth_year=1850, relative_birth_year=1870)
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert len(result.withheld) == 1
    (outcome,) = result.withheld
    assert outcome.code == crawl.CANDIDATE_WITHHOLD_SANITY
    assert not list(graph.relationships())
    # INV-03: the failed check rejects the edge, never the person.
    assert len(list(graph.people())) == 2
    assert any(
        "Not linked as spouse" in note for note in graph.get_person(spouse.id).notes
    )


# ---------------------------------------------------------------------------
# Rejected and pending candidates reach nothing
# ---------------------------------------------------------------------------


def test_rejected_candidate_adds_no_node_edge_or_gedcom_line(tmp_path):
    """A rejected candidate leaves the graph and the GEDCOM export untouched."""
    graph = PersonGraph()
    subject = _person(graph, "Wilhelm", "Gruneberg", 0)

    fact = make_spouse()
    store = _store(tmp_path, fact)
    _reject(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert len(result.skipped) == 1
    assert result.skipped[0].code == "status-rejected"
    assert not result.applied and not result.withheld
    assert [person.id for person in graph.people()] == [subject.id]
    assert not list(graph.relationships())
    assert not graph.recorded_marriages()

    out = tmp_path / "rejected.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")
    assert "Anna" not in text
    assert "Brauer" not in text
    assert "FAM" not in text


def test_pending_candidate_is_skipped_without_touching_the_graph(tmp_path):
    """A recorded but undecided candidate is counted, never applied."""
    graph = PersonGraph()
    subject = _person(graph, "Wilhelm", "Gruneberg", 0)

    fact = make_spouse()
    store = _store(tmp_path, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.skipped
    assert outcome.code == "status-pending"
    assert outcome.status == "pending"
    assert [person.id for person in graph.people()] == [subject.id]
    assert not list(graph.relationships())


# ---------------------------------------------------------------------------
# The gates are not bypassed
# ---------------------------------------------------------------------------


def test_accepted_parent_child_candidate_failing_the_gap_check_is_withheld(tmp_path):
    """An accepted candidate cannot outvote the chronological gate.

    The mother states a birth year *after* the child's -- an impossible
    parent-child gap.  Both Person nodes stay (INV-03), the edge does not,
    and a GEDCOM export has the individuals but no family.
    """
    graph = PersonGraph()
    mother = _person(graph, "Christiana", "Dornfeld", 0)
    graph.merge_person_attrs(mother.id, birth_year="1900")

    fact = make_parent_child(
        role="mother",
        subject_name="Christiana Dornfeld",
        relative_name="Magdalene Steinmark",
    )
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.withheld
    assert outcome.code == crawl.CANDIDATE_WITHHOLD_SANITY
    assert "below the plausible minimum" in (outcome.reason or "")
    assert not list(graph.relationships())
    child = _person(graph, "Magdalene", "Steinmark", 1)
    assert any("Not linked as parent-child" in note for note in child.notes)

    out = tmp_path / "withheld.ged"
    write_gedcom(graph, out)
    text = out.read_text(encoding="utf-8")
    assert "Magdalene" in text  # the person is kept
    assert "FAM" not in text  # but no family was formed


def test_accepted_parent_child_candidate_failing_the_structural_check_is_withheld(tmp_path):
    """An accepted candidate cannot create an ancestor cycle.

    ``Sterbweiderich`` is already recorded as ``Lydia``'s parent; a candidate
    asserting the reverse would make someone their own ancestor, so the
    structural gate withholds it exactly as it does on the document path.
    """
    graph = PersonGraph()
    parent = _person(graph, "Sterbweiderich", "Steinmark", 0)
    child = _person(graph, "Lydia", "Steinmark", 0)
    graph.add_relationship(
        Relationship(
            type="parent-child",
            person_a=parent.id,
            person_b=child.id,
            confidence=0.9,
            evidence=Evidence(
                document_url="https://example.invalid/prior",
                search_name="Lydia Steinmark",
                category="",
                snippet_text="prior",
                pattern_name="family_sheet_parent_child_fact",
            ),
        )
    )

    # The candidate reverses the direction: Lydia is stated as the parent.
    fact = make_parent_child(
        subject_name="Lydia Steinmark",
        relative_name="Sterbweiderich Steinmark",
        relative_birth_year=1850,
    )
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.withheld
    assert outcome.code == crawl.CANDIDATE_WITHHOLD_STRUCTURAL
    assert "own ancestor" in (outcome.reason or "")
    # Only the pre-existing edge remains.
    assert _relationships(graph) == [
        ("parent-child", parent.id, child.id, "family_sheet_parent_child_fact"),
    ]


# ---------------------------------------------------------------------------
# Death-before-birth: the parent's RESOLVED dated death (R167, S03)
# ---------------------------------------------------------------------------


def _parent_and_child(
    graph: PersonGraph, *, death_year: str | None,
) -> tuple:
    """A parent carrying *death_year* and a data-less child node.

    The parent's birth year (1840) is far enough from every child year the
    tests state that the birth-gap arm stays silent -- only the death arm
    can withhold -- and the child starts with no birth data so the
    candidate's own stated year is the only one in play.
    """
    parent = _person(graph, "Sterbweiderich", "Steinmark", 0)
    graph.merge_person_attrs(parent.id, birth_year="1840", death_year=death_year)
    child = _person(graph, "Lydia", "Steinmark", 0)
    return parent, child


def test_parent_dated_death_before_child_birth_withholds_the_edge(tmp_path):
    """A parent who died in 1864 cannot have a child stated born in 1870.

    The F5 impossible-children shape: the parent's RESOLVED dated death
    precedes the child's stated birth by more than the one-year posthumous
    allowance.  The edge is withheld, both Person nodes stay, and INV-03's
    note naming the measured gap is left on BOTH endpoints.
    """
    graph = PersonGraph()
    parent, child = _parent_and_child(graph, death_year="1864")

    fact = make_parent_child(relative_birth_year=1870)
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.withheld
    assert outcome.code == crawl.CANDIDATE_WITHHOLD_SANITY
    assert "parent died" in (outcome.reason or "")
    assert "before child's birth" in (outcome.reason or "")
    assert "6y" in (outcome.reason or "")
    assert not list(graph.relationships())
    # INV-03: both endpoints keep a reviewable note; neither node was lost.
    for person in (parent, child):
        assert any(
            "Not linked as parent-child" in note
            for note in graph.get_person(person.id).notes
        )


def test_parent_death_one_year_before_child_birth_keeps_the_edge(tmp_path):
    """The equal-to-boundary gap (1y) is the allowed posthumous window.

    ``child_birth.year - parent_death.year == MAX_POSTHUMOUS_BIRTH_YEARS``
    must not withhold: the check fires only when the gap EXCEEDS the
    allowance, so the edge is applied.
    """
    graph = PersonGraph()
    parent, child = _parent_and_child(graph, death_year="1869")

    fact = make_parent_child(relative_birth_year=1870)
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.applied
    assert outcome.code == "ok"
    (edge,) = list(graph.relationships())
    assert (edge.person_a, edge.person_b, edge.type) == (
        parent.id, child.id, "parent-child",
    )
    assert not result.withheld


def test_missing_parent_death_year_stays_silent(tmp_path):
    """No recorded death is no evidence of one: the edge is applied."""
    graph = PersonGraph()
    _parent, _child = _parent_and_child(graph, death_year=None)

    fact = make_parent_child(relative_birth_year=1870)
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert len(result.applied) == 1
    assert not result.withheld
    assert len(list(graph.relationships())) == 1


def test_unparseable_parent_death_year_stays_silent(tmp_path):
    """A death year ``parse_date`` cannot read is not a measured death.

    ``death_year="circa 1864"`` parses to None, so the death arm has no
    date to compare and stays silent -- the candidate is applied.
    """
    graph = PersonGraph()
    _parent, _child = _parent_and_child(graph, death_year="circa 1864")

    fact = make_parent_child(relative_birth_year=1870)
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert len(result.applied) == 1
    assert not result.withheld
    assert len(list(graph.relationships())) == 1


def test_death_before_birth_withhold_logs_one_name_free_ledger_line(
    tmp_path, caplog,
):
    """One `[candidate-ledger]` withhold line, ids only (INV-05).

    The line is the ``chronological-gap`` vocabulary with the two person
    ids -- never a name, a place or a document snippet.
    """
    graph = PersonGraph()
    parent, child = _parent_and_child(graph, death_year="1864")

    fact = make_parent_child(relative_birth_year=1870)
    store = _store(tmp_path, fact)
    _accept(store, fact)

    with caplog.at_level(logging.DEBUG):
        crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    ledger = [
        record.getMessage() for record in caplog.records
        if "[candidate-ledger]" in record.getMessage()
    ]
    withhold_lines = [
        line for line in ledger
        if "decision=withhold" in line and "reason=chronological-gap" in line
    ]
    assert len(withhold_lines) == 1
    (line,) = withhold_lines
    assert f"subject={parent.id}" in line
    assert f"relative={child.id}" in line
    for leaked in (
        "Sterbweiderich", "Lydia", "Steinmark", _SNIPPET, "Arzis",
        fact.evidence_snippet,
    ):
        assert leaked not in line


def test_death_before_birth_withhold_is_read_only_for_edges_and_identity(tmp_path):
    """The chronology refuse keeps both nodes and adds no edge or identity.

    Every person present before the pass is present after it, the edge set
    is untouched (``topology_version`` unchanged) and no node was minted
    (``identity_version`` unchanged) -- the withhold itself is a pure note
    on the two existing endpoints.
    """
    graph = PersonGraph()
    parent, child = _parent_and_child(graph, death_year="1864")
    people_before = sorted(person.id for person in graph.people())
    topology_before = graph.topology_version
    identity_before = graph.identity_version

    fact = make_parent_child(relative_birth_year=1870)
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert len(result.withheld) == 1
    assert sorted(person.id for person in graph.people()) == people_before
    assert {parent.id, child.id} <= {person.id for person in graph.people()}
    assert not list(graph.relationships())
    assert graph.topology_version == topology_before
    assert graph.identity_version == identity_before


def test_same_sex_spouse_candidate_is_withheld_with_a_note(tmp_path):
    """The document path's same-sex spouse guard also guards a review accept."""
    graph = PersonGraph()
    subject = _person(graph, "Wilhelm", "Gruneberg", 0)
    graph.merge_person_attrs(subject.id, sex="M")
    spouse = _person(graph, "Gustav", "Brauer", 0)
    graph.merge_person_attrs(spouse.id, sex="M")

    fact = make_spouse(relative_name="Gustav Brauer")
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.withheld
    assert outcome.code == crawl.CANDIDATE_WITHHOLD_SPOUSE_SEX
    assert not list(graph.relationships())
    assert any("Not linked as spouse" in note for note in graph.get_person(spouse.id).notes)


def test_identity_conflict_routes_the_relative_to_the_stated_identity(tmp_path):
    """Identity resolution happens before the edge: no wrong same-named node.

    Two ``Anna Brauer`` identities exist.  The default carries a conflicting
    birth year; the candidate states the other identity's year, so the edge
    must attach to the split-off identity -- never to the default, and never
    by name similarity (INV-02).
    """
    graph = PersonGraph()
    subject = _person(graph, "Wilhelm", "Gruneberg", 0)
    graph.merge_person_attrs(subject.id, birth_year="1895")

    default_anna = _person(graph, "Anna", "Brauer", 0)
    graph.merge_person_attrs(default_anna.id, birth_year="1870")
    split_anna = graph.get_or_create_person(
        "Anna", "Brauer", _VARIANTS, 1, identity_suffix="1898",
    )
    graph.merge_person_attrs(split_anna.id, birth_year="1898")
    assert split_anna.id != default_anna.id

    fact = make_spouse()
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert len(result.applied) == 1
    (rel,) = list(graph.relationships())
    assert {rel.person_a, rel.person_b} == {subject.id, split_anna.id}
    assert default_anna.id not in {rel.person_a, rel.person_b}


def test_identity_ambiguity_withholds_a_data_less_parent_child_candidate(tmp_path):
    """No birth data plus two same-named identities is a guess, so no edge."""
    graph = PersonGraph()
    parent = _person(graph, "Sterbweiderich", "Steinmark", 0)
    graph.merge_person_attrs(parent.id, birth_year="1850")
    default_child = _person(graph, "Lydia", "Steinmark", 0)
    split_child = graph.get_or_create_person(
        "Lydia", "Steinmark", _VARIANTS, 1, identity_suffix="1883",
    )
    assert split_child.id != default_child.id

    fact = make_parent_child(relative_birth_year=None)
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.withheld
    assert outcome.code == crawl.CANDIDATE_WITHHOLD_IDENTITY
    assert "more than one same-named identity" in (outcome.reason or "")
    assert not list(graph.relationships())
    # Both candidate endpoints still exist (INV-03), including the default.
    assert default_child.id in {person.id for person in graph.people()}


def test_unknown_parent_child_role_is_withheld_fail_closed(tmp_path):
    """An unmapped direction label never guesses its way onto a node pair."""
    graph = PersonGraph()
    _person(graph, "Sterbweiderich", "Steinmark", 0)

    fact = make_parent_child(role="cousin")
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.withheld
    assert outcome.code == crawl.CANDIDATE_WITHHOLD_UNKNOWN_ROLE
    # Nothing beyond the pre-existing subject node was minted.
    assert len(list(graph.people())) == 1
    assert not list(graph.relationships())


def test_partial_candidate_name_is_withheld_before_any_node_is_minted(tmp_path):
    """A single-word endpoint is not an identity: no node, no edge."""
    graph = PersonGraph()
    _person(graph, "Wilhelm", "Gruneberg", 0)

    fact = make_spouse(relative_name="Anna")
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.withheld
    assert outcome.code == crawl.CANDIDATE_WITHHOLD_PARTIAL_NAME
    assert len(list(graph.people())) == 1
    assert not list(graph.relationships())


def test_candidate_whose_endpoints_are_one_identity_is_withheld(tmp_path):
    """A self-claim never becomes a self-edge.

    A stored row whose two names resolve onto one person states no
    relationship (a person is not their own spouse), so it is withheld
    before ``add_relationship`` even though no other gate would fire.
    """
    graph = PersonGraph()
    _person(graph, "Anna", "Brauer", 0)

    fact = make_spouse(subject_name="Anna Brauer", relative_name="Anna Brauer")
    store = _store(tmp_path, fact)
    _accept(store, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.withheld
    assert outcome.code == crawl.CANDIDATE_WITHHOLD_SAME_IDENTITY
    assert len(list(graph.people())) == 1
    assert not list(graph.relationships())


# ---------------------------------------------------------------------------
# Idempotence and the stable-id key
# ---------------------------------------------------------------------------


def test_applying_twice_is_idempotent_and_keyed_by_the_stable_id(tmp_path):
    """A second pass reports already-applied and leaves the graph identical."""
    graph = PersonGraph()
    subject = _person(graph, "Wilhelm", "Gruneberg", 0)
    graph.merge_person_attrs(subject.id, birth_year="1895")

    spouse = make_spouse()
    marriage = make_marriage()
    parent_child = make_parent_child()
    store = _store(tmp_path, parent_child, spouse, marriage)
    ids = {_accept(store, fact) for fact in (spouse, marriage, parent_child)}

    first = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)
    first_people = sorted(person.id for person in graph.people())
    first_edges = _relationships(graph)
    first_marriages = graph.recorded_marriages()

    assert len(first.applied) == 3
    assert {outcome.candidate_id for outcome in first.applied} == ids

    second = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert len(second.already_applied) == 3
    assert not second.applied and not second.withheld
    assert {outcome.candidate_id for outcome in second.already_applied} == ids
    assert sorted(person.id for person in graph.people()) == first_people
    assert _relationships(graph) == first_edges
    assert graph.recorded_marriages() == first_marriages


def test_rejected_after_accept_does_not_retract_the_applied_edge(tmp_path):
    """The pass reads the newest status; a later reject adds nothing new.

    The store is append-only, so the accepted line stays in history.  What
    matters here is that re-running the pass with the newest status rejected
    is a no-op -- it never removes an already-present node or edge.
    """
    graph = PersonGraph()
    subject = _person(graph, "Wilhelm", "Gruneberg", 0)
    graph.merge_person_attrs(subject.id, birth_year="1895")

    fact = make_spouse()
    store = _store(tmp_path, fact)
    _accept(store, fact)
    crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)
    assert len(list(graph.relationships())) == 1

    _reject(store, fact)
    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    assert len(result.skipped) == 1
    assert len(list(graph.relationships())) == 1


def test_apply_ledger_logs_counts_and_codes_never_names_or_snippets(tmp_path, caplog):
    """The pass's own log lines stay name-free (INV-05 review discipline)."""
    graph = PersonGraph()
    _person(graph, "Wilhelm", "Gruneberg", 0)

    # An admitted spouse plus a candidate the gap gate withholds, so the
    # capture covers both ledger shapes.
    christiana = _person(graph, "Christiana", "Dornfeld", 0)
    graph.merge_person_attrs(christiana.id, birth_year="1900")
    accepted = make_spouse()
    withheld = make_parent_child(
        role="mother",
        subject_name="Christiana Dornfeld",
        relative_name="Magdalene Steinmark",
        relative_birth_year=1883,
    )
    store = _store(tmp_path, accepted, withheld)
    _accept(store, accepted)
    _accept(store, withheld)

    with caplog.at_level(logging.DEBUG):
        crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "[candidate-apply]" in messages
    assert "Accepted-candidate application:" in messages
    for name in (
        "Wilhelm", "Gruneberg", "Anna", "Brauer", _SNIPPET,
        "Christiana", "Dornfeld", "Magdalene", "Steinmark",
    ):
        assert name not in messages


# ---------------------------------------------------------------------------
# Crawl integration: a re-run lands on the same graph
# ---------------------------------------------------------------------------


_SHEET = (
    "husband:   Weber           Otto             1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna             1 Jan 1902 Arzis\n"
    "children:                  Karl             1 Jan 1925 Arzis\n"
)
_SHEET_URL = "https://example.invalid/otto_family.txt"


def _stub_transport(monkeypatch) -> None:
    """Offline transport: the subject's own sheet is the only hit."""
    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Otto", "Weber"):
            return [SearchHit(document_url=_SHEET_URL, snippet=_SHEET)]
        return []

    def fake_fetch_document(session, url, logger):
        return _SHEET if url == _SHEET_URL else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)


def _run(store: CandidateStore, output_dir) -> PersonGraph:
    config = CrawlConfig(
        given_name="Otto",
        surname="Weber",
        max_tree_search_depth=1,
        max_requests=5,
        contact="test@example.invalid",
        cache_dir=None,
        use_cache=False,
        output_dir=output_dir,
    )
    return crawl.run_crawl(
        config, _LOG, candidate_store=store,
    )


def test_run_crawl_applies_accepted_candidates_before_the_post_crawl_passes(
    monkeypatch, tmp_path,
):
    """The real orchestrator folds an accepted candidate into its graph.

    ``Berta Vogt`` is named by no document in the crawl; only an accepted
    review candidate states the union.  She still enters the graph because
    ``run_crawl`` applies the store, and a second run with the same store
    yields the same shape (the stable-id idempotence, end to end).
    """
    _stub_transport(monkeypatch)

    accepted = make_spouse(
        subject_name="Otto Weber",
        relative_name="Berta Vogt",
        subject_birth_year=None,
        relative_birth_year=None,
        document_url="https://example.invalid/review/spouse-otto-berta",
    )
    rejected = make_spouse(
        subject_name="Otto Weber",
        relative_name="Sabine Kessler",
        subject_birth_year=None,
        relative_birth_year=None,
        document_url="https://example.invalid/review/spouse-otto-sabine",
    )
    store = _store(tmp_path, accepted, rejected)
    _accept(store, accepted)
    _reject(store, rejected)

    first = _run(store, tmp_path)
    people_first = sorted(person.display_name() for person in first.people())
    edges_first = _relationships(first)

    assert "Berta Vogt" in people_first
    assert "Sabine Kessler" not in people_first
    assert any(
        rel_type == "spouse"
        and "non_bessarabian_spouse_spouse_candidate" == pattern
        for rel_type, _a, _b, pattern in edges_first
    )

    second = _run(store, tmp_path)
    assert sorted(person.display_name() for person in second.people()) == people_first
    assert _relationships(second) == edges_first
