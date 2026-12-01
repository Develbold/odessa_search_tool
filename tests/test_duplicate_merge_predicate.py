"""M064/S02: the duplicate-merge predicate's agreeing-restatement case.

The predicate (``PersonGraph._duplicate_merge_allowed``) already collapsed a
same-name duplicate that carried no vital facts of its own, and already
refused a bare same-name node standing beside two *different* data-bearing
accounts (INV-02: picking one would be a guess). What it could not do is
recognise the third shape: a twin that RESTATES the survivor's vital data --
a strict subset of it, agreeing on every field it states -- and holds no
family of its own. That twin adds no second account of a person, yet it was
counted as a competing data-bearing identity and stayed split forever.

Pinned here, over the real ``PersonGraph`` with synthetic names only (INV-05):

1. the agreeing restatement with no shared parent or child collapses through
   ``_merge_duplicate_identities`` as ``reason=duplicate-identity``, keeping
   the survivor's family, and the DEBUG ledger reports ids and reasons only;
2. a twin that ADDS a vital datum the survivor lacks (a borrowed death)
   stays split -- new information is a person, not a restatement;
3. two data-bearing identities stating genuinely different birth years never
   merge;
4. the allowance is scoped: a pair sharing a parent is decided by the
   pre-existing parent-pair rules, never by the restatement rule, and a third
   identity holding a distinct account keeps the pair refused.

Every name and place here comes from the committed synthetic pool (INV-05).
"""

from __future__ import annotations

import ast
import logging
from pathlib import Path

from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import DeathContext, Evidence
from odessa_tool.normalization import load_variant_table
from tests.test_invariants import (
    _IDENTITY_PATH_MODULES,
    _find_denylisted_identity_imports,
)

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_duplicate_merge_predicate")

_GIVEN, _SURNAME = "Gerhard", "Heidegrund"
_PLACE = "Sarata"
_FATHER = ("Jakob", "Heidegrund")
_WIFE = ("Katharina", "Lichtenfeld")
_URL = "https://example.invalid/m064-duplicate-predicate.txt"


def _person(graph: PersonGraph, given: str, surname: str, *, suffix=None, **attrs):
    person = graph.get_or_create_person(
        given, surname, _VARIANTS, 0, identity_suffix=suffix,
    )
    if attrs:
        graph.merge_person_attrs(person.id, **attrs)
    return person


def _edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str = "parent-child"):
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=_URL,
            search_name="",
            category="",
            snippet_text="synthetic row",
            pattern_name="synthetic",
        ),
    ))


def _merges(changes):
    return [
        change for change in changes
        if change.action == "merge-identity" and change.reason == "duplicate-identity"
    ]


def _restatement_pair(*, twin_birth_year: str = "1882", with_family: bool = True):
    """The shape under test: a survivor stating a full birth reading and
    (by default) holding a family, beside a twin that restates only its birth
    year and holds no family and no parents of its own."""
    graph = PersonGraph()
    keeper = _person(
        graph, _GIVEN, _SURNAME,
        birth_year="1 Jan 1882", birth_place=_PLACE, sex="M",
    )
    twin = _person(
        graph, _GIVEN, _SURNAME, suffix="twin",
        birth_year=twin_birth_year, sex="M",
    )
    if not with_family:
        return graph, keeper, twin
    wife = _person(graph, *_WIFE, birth_year="1884", sex="F")
    _edge(graph, keeper.id, wife.id, "spouse")
    for given, year in (("Marta", "1903"), ("Christiana", "1905")):
        child = _person(graph, given, _SURNAME, suffix=year, birth_year=year)
        _edge(graph, keeper.id, child.id)
    return graph, keeper, twin


# ---------------------------------------------------------------------------
# 1. The agreeing restatement collapses
# ---------------------------------------------------------------------------

def test_agreeing_restatement_without_parent_or_child_merges():
    graph, keeper, twin = _restatement_pair()
    assert keeper.id != twin.id
    # The predicate itself: the pair is one account restated in both
    # directions of comparison (the twin is the subset).
    assert graph._states_only_agreed_vital_facts(twin.id, keeper.id) is True
    assert graph._states_only_agreed_vital_facts(keeper.id, twin.id) is False

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    merges = _merges(changes)
    assert len(merges) == 1, [change.action for change in changes]
    assert merges[0].person_id == keeper.id
    assert merges[0].related_ids == (twin.id,)

    survivors = [
        person for person in graph.people()
        if person.primary_given == _GIVEN and person.primary_surname == _SURNAME
    ]
    assert len(survivors) == 1, [p.display_name() for p in survivors]
    survivor = survivors[0]
    assert survivor.id == keeper.id
    assert twin.id not in {person.id for person in graph.people()}
    # The survivor keeps the family the twin never had.
    assert graph.children_of(survivor.id)
    assert graph.spouses_of(survivor.id)


def test_merge_ledger_reports_reason_and_ids_only(caplog):
    graph, keeper, twin = _restatement_pair()

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph.reconcile_family_consistency(_VARIANTS, _LOG)

    lines = [
        record.getMessage() for record in caplog.records
        if "[family-consistency]" in record.getMessage()
    ]
    merge_lines = [
        line for line in lines
        if "action=merge-identity" in line and "reason=duplicate-identity" in line
    ]
    assert len(merge_lines) == 1, lines
    line = merge_lines[0]
    assert f"person={keeper.id}" in line
    assert f"related={twin.id}" in line
    # INV-05: the ledger carries ids, reason and stated years only -- never a
    # name, a place or a document path.
    for forbidden in (_GIVEN, _SURNAME, _PLACE, "example.invalid"):
        assert forbidden not in line, line


def test_restatement_merge_is_idempotent():
    graph, _, _ = _restatement_pair()
    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    before = (
        len(graph.people()),
        sorted(rel.person_a + rel.person_b for rel in graph.relationships()),
    )

    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []
    after = (
        len(graph.people()),
        sorted(rel.person_a + rel.person_b for rel in graph.relationships()),
    )
    assert after == before


# ---------------------------------------------------------------------------
# 2. A twin that adds a vital datum stays a second person
# ---------------------------------------------------------------------------

def test_twin_carrying_a_foreign_death_year_stays_split():
    """A death the survivor does not state is new information about a
    person, not a restatement: the pair stays split (INV-03 keeps both
    nodes)."""
    graph, keeper, twin = _restatement_pair()
    graph.merge_person_attrs(twin.id, death_year="1 Jan 1950")

    allowed = graph._duplicate_merge_allowed(
        keeper.id, twin.id, [keeper.id, twin.id],
    )
    assert allowed is False
    assert graph._states_only_agreed_vital_facts(twin.id, keeper.id) is False

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _merges(changes) == []
    assert {person.id for person in graph.people()} >= {keeper.id, twin.id}
    assert graph.get_person(twin.id).death_year == "1 Jan 1950"


def test_twin_carrying_a_foreign_birth_place_stays_split():
    graph, keeper, twin = _restatement_pair()
    graph.merge_person_attrs(twin.id, birth_place="Arzis")

    assert graph._duplicate_merge_allowed(
        keeper.id, twin.id, [keeper.id, twin.id],
    ) is False
    assert _merges(graph.reconcile_family_consistency(_VARIANTS, _LOG)) == []
    assert len([
        person for person in graph.people()
        if person.primary_given == _GIVEN and person.primary_surname == _SURNAME
    ]) == 2


def test_twin_carrying_a_foreign_death_context_stays_split():
    """A war-death context the survivor lacks is a stated datum of its own,
    so the pair is not one account restated."""
    graph, keeper, twin = _restatement_pair()
    graph.merge_person_attrs(
        twin.id,
        death_context=DeathContext(war="World War I", kind="killed"),
    )

    assert graph._states_only_agreed_vital_facts(twin.id, keeper.id) is False
    assert graph._duplicate_merge_allowed(
        keeper.id, twin.id, [keeper.id, twin.id],
    ) is False


def test_a_hollow_node_is_never_a_restatement():
    graph, keeper, _twin = _restatement_pair()
    hollow = _person(graph, _GIVEN, _SURNAME, suffix="hollow")

    assert graph._states_only_agreed_vital_facts(hollow.id, keeper.id) is False
    assert graph._states_only_agreed_vital_facts(keeper.id, hollow.id) is False


# ---------------------------------------------------------------------------
# 3. Different stated birth years never merge
# ---------------------------------------------------------------------------

def test_two_data_bearing_nodes_with_different_birth_years_never_merge():
    graph, keeper, twin = _restatement_pair(twin_birth_year="1888")
    assert twin.birth_year == "1888"

    allowed = graph._duplicate_merge_allowed(
        keeper.id, twin.id, [keeper.id, twin.id],
    )
    assert allowed is False

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _merges(changes) == []
    assert len([
        person for person in graph.people()
        if person.primary_given == _GIVEN and person.primary_surname == _SURNAME
    ]) == 2


# ---------------------------------------------------------------------------
# 4. The allowance's boundaries
# ---------------------------------------------------------------------------

def test_agreeing_restatement_sharing_a_parent_now_merges():
    """M077: the same-content evidence collapses two data-bearing, family-less
    identities that share a parent name and agree on birth data. The legacy
    parent-pair allowance refused them because neither side was hollow; the
    evidence model treats the shared parent plus the agreeing vitals as the
    positive link, and the different-parent/direct-edge/twin guards still
    refuse a genuinely different statement (pinned in
    ``tests/test_identity_evidence.py``)."""
    graph, keeper, twin = _restatement_pair(with_family=False)
    father = _person(graph, *_FATHER, birth_year="1855", sex="M")
    for person in (keeper, twin):
        _edge(graph, father.id, person.id)

    assert graph.parents_of(keeper.id) == graph.parents_of(twin.id)
    assert graph._duplicate_merge_allowed(
        keeper.id, twin.id, [keeper.id, twin.id],
        variant_table=_VARIANTS,
    ) is True

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert len(_merges(changes)) == 1
    assert len([
        person for person in graph.people()
        if person.primary_given == _GIVEN and person.primary_surname == _SURNAME
    ]) == 1


def test_a_third_distinct_account_keeps_the_pair_refused():
    """One account plus restatements is licence to collapse; a third identity
    stating a datum the pair does not (a different birth place) is a second
    account, so the pair is a choice between people again (INV-02)."""
    graph, keeper, twin = _restatement_pair()
    other = _person(
        graph, _GIVEN, _SURNAME, suffix="other",
        birth_year="1882", birth_place="Arzis", sex="M",
    )

    group = [keeper.id, twin.id, other.id]
    assert graph._duplicate_merge_allowed(keeper.id, twin.id, group) is False

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _merges(changes) == []
    assert {person.id for person in graph.people()} >= {keeper.id, twin.id, other.id}


def test_a_hollow_duplicate_beside_two_accounts_is_still_refused():
    """The pre-existing INV-02 refusal the new allowance must not weaken: a
    bare same-name node beside two distinct data-bearing accounts stays
    split, because picking one of them would be a guess."""
    graph = PersonGraph()
    first = _person(
        graph, _GIVEN, _SURNAME, suffix="first",
        birth_year="1 Jan 1882", birth_place=_PLACE, sex="M",
    )
    second = _person(
        graph, _GIVEN, _SURNAME, suffix="second",
        birth_year="1882", birth_place="Arzis", sex="M",
    )
    hollow = _person(graph, _GIVEN, _SURNAME, suffix="hollow")

    assert graph._duplicate_merge_allowed(
        hollow.id, first.id, [hollow.id, first.id, second.id],
    ) is False
    assert graph._duplicate_merge_allowed(
        hollow.id, second.id, [hollow.id, first.id, second.id],
    ) is False


def test_two_identical_data_bearing_identities_each_with_a_family_never_merge():
    """Identical stated data is not enough on its own: two surviving fathers
    with their own wives and children share no relative, so neither is
    redundant and the pair stays two people (INV-02)."""
    graph = PersonGraph()
    people = []
    for suffix, wife, child in (
        ("first", ("Marta", "Moosbeck"), ("Christiana", "1903")),
        ("second", ("Lydia", "Braun"), ("Gottlieb", "1904")),
    ):
        father = _person(
            graph, _GIVEN, _SURNAME, suffix=suffix,
            birth_year="1882", birth_place=_PLACE, sex="M",
        )
        spouse = _person(graph, *wife, birth_year="1884", sex="F")
        _edge(graph, father.id, spouse.id, "spouse")
        child_person = _person(
            graph, child[0], _SURNAME, suffix=child[1], birth_year=child[1],
        )
        _edge(graph, father.id, child_person.id)
        people.append(father)

    assert graph._states_only_agreed_vital_facts(
        people[0].id, people[1].id,
    ) is True, "identical data is a restatement in both directions"
    assert graph._duplicate_merge_allowed(
        people[0].id, people[1].id, [people[0].id, people[1].id],
    ) is False, "redundancy, not the data comparison, is what refuses here"

    assert _merges(graph.reconcile_family_consistency(_VARIANTS, _LOG)) == []
    assert len([
        person for person in graph.people()
        if person.primary_given == _GIVEN and person.primary_surname == _SURNAME
    ]) == 2


def test_repeated_restatements_of_one_account_collapse_to_one_node():
    """Two agreeing restatements beside one account are still one account:
    the pair rule must not deadlock just because the group has three
    members."""
    graph, keeper, twin = _restatement_pair()
    second_twin = _person(
        graph, _GIVEN, _SURNAME, suffix="twin2", birth_year="1882", sex="M",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    merges = _merges(changes)
    assert len(merges) == 2, [change.action for change in changes]
    survivors = [
        person for person in graph.people()
        if person.primary_given == _GIVEN and person.primary_surname == _SURNAME
    ]
    assert len(survivors) == 1, [p.display_name() for p in survivors]
    assert survivors[0].id == keeper.id
    assert {twin.id, second_twin.id}.isdisjoint(
        {person.id for person in graph.people()},
    )


# ---------------------------------------------------------------------------
# 5. The foreign-datum withhold is explained, not silent (INV-03)
# ---------------------------------------------------------------------------

_NOTE_MARKER = (
    "Identity kept distinct from another same-named person: their stated "
    "vital facts agree"
)


def _withhold_notes(graph: PersonGraph) -> dict[str, list[str]]:
    return {
        person.id: [note for note in person.notes if note.startswith(_NOTE_MARKER)]
        for person in graph.people()
    }


def test_foreign_datum_withhold_records_an_inv_03_note_on_both_nodes():
    """The pair stays split AND says why: the INV-03 shape keeps both people
    with an explanatory note instead of leaving two same-named nodes with no
    recorded reason. The note names the one-sided field labels, never a name,
    a place value or a document path (INV-05)."""
    graph, keeper, twin = _restatement_pair()
    graph.merge_person_attrs(twin.id, death_year="1 Jan 1950")

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    assert _merges(changes) == []
    assert {person.id for person in graph.people()} >= {keeper.id, twin.id}
    notes = _withhold_notes(graph)
    assert len(notes[keeper.id]) == 1, notes
    assert len(notes[twin.id]) == 1, notes
    assert notes[keeper.id] == notes[twin.id], "both endpoints explain the same refusal"
    note = notes[keeper.id][0]
    assert "death year" in note
    assert "not a restatement" in note
    for forbidden in (_GIVEN, _SURNAME, _PLACE, "1950", "example.invalid"):
        assert forbidden not in note, note


def test_foreign_datum_withhold_is_reported_in_the_family_consistency_ledger(caplog):
    """The slice's observability contract: the existing [family-consistency]
    DEBUG ledger reports the withhold reason with ids and reasons only."""
    graph, keeper, twin = _restatement_pair()
    graph.merge_person_attrs(twin.id, death_year="1 Jan 1950")

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph.reconcile_family_consistency(_VARIANTS, _LOG)

    lines = [
        record.getMessage() for record in caplog.records
        if "[family-consistency]" in record.getMessage()
    ]
    withhold_lines = [
        line for line in lines
        if "action=withhold-merge" in line
        and "reason=duplicate-vital-datum" in line
    ]
    assert len(withhold_lines) == 1, lines
    line = withhold_lines[0]
    assert f"person={keeper.id}" in line
    assert f"related={twin.id}" in line
    for forbidden in (_GIVEN, _SURNAME, _PLACE, "example.invalid"):
        assert forbidden not in line, line


def test_the_withhold_note_and_ledger_line_are_written_once():
    graph, keeper, twin = _restatement_pair()
    graph.merge_person_attrs(twin.id, death_year="1 Jan 1950")

    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    before = _withhold_notes(graph)

    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []
    after = _withhold_notes(graph)
    assert after == before
    assert len(after[keeper.id]) == 1
    assert len(after[twin.id]) == 1


def test_no_withhold_note_without_one_sided_vital_data():
    """The note is scoped to the shape it explains. A contradiction (two
    different stated birth years), a third distinct account, and a hollow
    twin are all refusals for OTHER reasons, and must not collect a note
    blaming one-sided data."""
    graph, keeper, twin = _restatement_pair(twin_birth_year="1888")
    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    assert _withhold_notes(graph).get(keeper.id, []) == []
    assert _withhold_notes(graph).get(twin.id, []) == []

    graph, keeper, twin = _restatement_pair()
    other = _person(
        graph, _GIVEN, _SURNAME, suffix="other",
        birth_year="1882", birth_place="Arzis", sex="M",
    )
    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    notes = _withhold_notes(graph)
    assert notes[keeper.id] == []
    assert notes[twin.id] == []
    assert notes[other.id] == []

    graph, keeper, _twin = _restatement_pair()
    hollow = _person(graph, _GIVEN, _SURNAME, suffix="hollow")
    graph.reconcile_family_consistency(_VARIANTS, _LOG)
    # The pre-existing hollow-duplicate collapse consumes the bare node; no
    # node is left to carry a note and the keeper gains none.
    assert hollow.id not in {person.id for person in graph.people()}
    assert _withhold_notes(graph)[keeper.id] == []


def test_shared_child_pair_is_decided_by_the_shared_neighbour_rule_not_the_allowance():
    """The restatement allowance never reaches a pair holding a shared child:
    with different stated birth years the pair stays split, and neither node
    collects a one-sided-data note (the refusal is the year contradiction,
    not new data)."""
    graph = PersonGraph()
    first = _person(
        graph, _GIVEN, _SURNAME, suffix="first",
        birth_year="1882", sex="M",
    )
    second = _person(
        graph, _GIVEN, _SURNAME, suffix="second",
        birth_year="1888", sex="M",
    )
    child = _person(graph, "Marta", _SURNAME, suffix="1905", birth_year="1905")
    for father in (first, second):
        _edge(graph, father.id, child.id)

    assert graph.children_of(first.id) == graph.children_of(second.id)
    assert graph._duplicate_merge_allowed(
        first.id, second.id, [first.id, second.id],
    ) is False
    assert graph._restatement_blocked_by_new_data(
        first.id, second.id, [first.id, second.id],
    ) == []

    assert _merges(graph.reconcile_family_consistency(_VARIANTS, _LOG)) == []
    notes = _withhold_notes(graph)
    assert notes[first.id] == []
    assert notes[second.id] == []


# ---------------------------------------------------------------------------
# 6. INV-02: the identity path's comparisons stay exact (mechanical pin)
# ---------------------------------------------------------------------------

# Names that signal a fuzzy/edit-distance comparison. The import denylist in
# tests/test_invariants.py catches a banned LIBRARY; this scan additionally
# catches a same-named helper DEFINED inside an identity module (a local
# ``_name_similarity`` needs no import and would slip past a denylist).
_SIMILARITY_NAME_TOKENS = (
    "similar", "distance", "levenshtein", "fuzz", "phonetic",
    "soundex", "metaphone", "jaro", "winkler",
)


def _similarity_named_definitions(module_path: Path) -> list[str]:
    """AST-walk one source module for a definition or call whose name reads
    as a similarity/edit-distance comparison. Comments and docstrings are
    ignored, so the prose explaining why similarity is banned never trips
    the guard (the same reason test_invariants.py walks the AST)."""
    tree = ast.parse(
        module_path.read_text(encoding="utf-8"), filename=str(module_path),
    )
    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if any(token in node.name.lower() for token in _SIMILARITY_NAME_TOKENS):
                findings.append(
                    f"{module_path}: defines similarity-shaped "
                    f"{node.name!r} (line {node.lineno})"
                )
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            else:
                continue
            if any(token in name.lower() for token in _SIMILARITY_NAME_TOKENS):
                findings.append(
                    f"{module_path}: calls similarity-shaped {name!r} "
                    f"(line {node.lineno})"
                )
    return findings


def test_inv_02_no_similarity_function_is_imported_into_the_identity_path():
    """Mechanical INV-02 pin over the identity modules: no denylisted
    edit-distance library is imported and no similarity-shaped comparison is
    defined or called anywhere in them. The module list is the existing
    INV-02 guard's, so extending the identity path cannot leave this pin
    behind."""
    assert _IDENTITY_PATH_MODULES, "the identity-path tripwire has nothing to check"
    for module_path in _IDENTITY_PATH_MODULES:
        assert module_path.exists(), (
            f"{module_path} does not exist -- a tripwire pointed at a missing "
            "path impersonates protection"
        )
    findings = [
        finding
        for module_path in _IDENTITY_PATH_MODULES
        for finding in (
            _find_denylisted_identity_imports(module_path)
            + _similarity_named_definitions(module_path)
        )
    ]
    assert findings == [], findings


def test_inv_02_the_similarity_name_scanner_fires_on_a_local_helper(tmp_path):
    """The pin's own bite: a module that DEFINES a similarity helper imports
    nothing, so only the name scan can catch it."""
    violating = tmp_path / "violating_identity_module.py"
    violating.write_text(
        "def name_similarity(a, b):\n"
        "    return 1.0\n"
        "\n"
        "\n"
        "SCORE = name_similarity('Gerhard', 'Gerhardt')\n",
        encoding="utf-8",
    )

    assert _find_denylisted_identity_imports(violating) == [], (
        "the import denylist cannot see a locally defined helper -- that is "
        "exactly the gap this scan exists to close"
    )
    findings = _similarity_named_definitions(violating)
    assert any("name_similarity" in finding for finding in findings), findings

    clean = tmp_path / "clean_identity_module.py"
    clean.write_text(
        "# No edit distance or similarity measure decides identity here.\n"
        "def same_birth_year(a, b):\n"
        "    return a == b\n",
        encoding="utf-8",
    )
    assert _similarity_named_definitions(clean) == [], (
        "the prose explaining why similarity is banned must not trip the scan"
    )


# ---------------------------------------------------------------------------
# 7. One vital-fact vocabulary (mechanical pin)
# ---------------------------------------------------------------------------

def test_the_vital_fact_vocabulary_is_the_predicate_vocabulary():
    """One tuple drives ``_has_vital_facts``, the agreeing-subset test and the
    withheld-restatement note. A vital field added to only one of them would
    let a datum slip past the restatement test -- pin the tuple itself."""
    from odessa_tool.graph import _VITAL_FIELD_LABELS

    assert [field for field, _label in _VITAL_FIELD_LABELS] == [
        "birth_year", "birth_place", "death_year", "death_place", "death_context",
    ]
    assert all(label for _field, label in _VITAL_FIELD_LABELS)

    graph = PersonGraph()
    bare = _person(graph, _GIVEN, _SURNAME, suffix="bare")
    assert graph._has_vital_facts(bare) is False
    for field_name, _label in _VITAL_FIELD_LABELS:
        person = _person(graph, _GIVEN, _SURNAME, suffix=f"only-{field_name}")
        value = (
            DeathContext(war="World War I", kind="killed")
            if field_name == "death_context"
            else "1882"
        )
        graph.merge_person_attrs(person.id, **{field_name: value})
        assert graph._has_vital_facts(person) is True, field_name
