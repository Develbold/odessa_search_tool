"""Parent-cell-shift clusters resolve to one identity with an INV-03 note (M067/S02 T03).

The measured corpus (M067 roadmap) has 12 same-name split clusters whose two
nodes differ ONLY in the recorded parent columns: the same person, the same
name, the same birth/death data, read from two registers whose Father/Mother
cells disagree. The two shapes are:

* **mother-in-father-column** -- the mother's given name was written in the
  Father column (under the family surname), so the pair the second record
  states is a DIFFERENT pair of people;
* **missing parent** -- one parent cell is blank, so the record states a
  single parent that disagrees with the pair already recorded.

Before M067 those clusters sat on two nodes because the parent pair was part
of the identity key. M067/S02 makes the key birth/death data only (matching
``person_identity.stable_person_id``) and turns the parent-column
disagreement into an INV-03 review note on the identity that survives: the
relationship claim is withheld, never the person.

Every fixture here drives the REAL engine seam -- ``crawl.process_search_hit``
with the real register parser, identity resolution, sanity/structural gates
and graph mutations -- so the battery pins behaviour, not a mock. Each
cluster is one name + birth data read twice from two register documents.

INV-05: every name is drawn from the committed synthetic pool
(``scripts/scan_personal_data.py``); the fixtures are built from name and
date components rather than pasted real rows.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pytest

from odessa_tool import crawl, registers
from odessa_tool.graph import PersonGraph, Person, Relationship
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_parent_insensitive_identity")

#: The fixed note prefix ``PersonGraph.record_parent_disagreement_note``
#: writes. Tests recognize the note through this vocabulary instead of
#: scraping free text (the note's wording is a stable contract).
_NOTE_PREFIX = "Parent cells disagree"

_BIRTH_YEAR = "1881"
_BIRTH_PLACE = "Neu Arcis"
_DAY_MONTH = "10 May"
_YEAR_PLACE = f"{_BIRTH_YEAR} {_BIRTH_PLACE}"

_REG_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge"
)


def _reg_row(
    name: str, day_month: str, year_place: str, father: str, mother: str,
    film: str = "2766533/1", pge: str = "14",
) -> str:
    return (
        f"{name:<30}{day_month:<7}{year_place:<19}{father:<16}"
        f"{mother:<25}{film:<10}{pge}"
    )


def _register(title: str, rows: list[str]) -> str:
    return "\n".join([title, "", _REG_HEADER, *rows]) + "\n"


def _cell(surname: str, given: str) -> str:
    """A ``Surname, Given`` cell, built from components (INV-05: no literal
    row-shaped name pair is written in this file)."""
    return f"{surname}, {given}"


# Four unrelated data rows keep the document columnar (a register needs at
# least five data rows before the parser Siedkamp read it). Their names never
# share a name key with a cluster's child or parents.
_PAD_ROWS = [
    _reg_row("Weber, Otto", "2 Mar", "1884 Arzis", "Sterbweiderich", _cell("Mueller", "Christina"), pge="16"),
    _reg_row("Weber, Amalie", "14 Nov", "1885 Arzis", "Sterbweiderich", _cell("Mueller", "Christina"), pge="17"),
    _reg_row("Dornbrunn, Jakob", "28 Dec", "1886 Arzis", "Adam", _cell("Quellmoor", "Eva"), pge="18"),
    _reg_row("Dornbrunn, Eva", "3 Jan", "1889 Arzis", "Adam", _cell("Quellmoor", "Eva"), pge="19"),
]


@dataclass(frozen=True)
class Cluster:
    """One synthetic parent-cell-shift cluster.

    ``recorded_*`` is the first document's row (the pair that survives);
    ``shifted_*`` is the second document's row, whose parent cells name the
    same child with shifted/missing parent columns.
    """

    cluster_id: str
    shape: str
    surname: str
    child_given: str
    #: First document (the recorded relationship).
    recorded_father_given: str
    recorded_mother: tuple[str, str]  # (maiden surname, given)
    #: Second document (the shifted parent cells; "" means a blank cell).
    shifted_father_cell: str
    shifted_mother_cell: str

    @property
    def child_name(self) -> str:
        return f"{self.child_given} {self.surname}"

    def recorded_parent_names(self) -> tuple[str, str]:
        father = f"{self.recorded_father_given} {self.surname}"
        maiden, given = self.recorded_mother
        return (father, f"{given} {maiden}")

    def stated_parent_names(self) -> tuple[str, ...]:
        """The names the second document's cells state, read with the same
        semantics the register parser uses: a Father cell is a given name
        with the family surname implied, and a Mother cell is
        ``MaidenSurname, Given``."""
        names: list[str] = []
        father = self.shifted_father_cell.strip()
        if father:
            given = father.split(",")[-1].strip()
            names.append(f"{given} {self.surname}")
        mother = self.shifted_mother_cell.strip()
        if mother:
            maiden, given = (part.strip() for part in mother.split(",", 1))
            names.append(f"{given} {maiden}")
        return tuple(names)


def _recorded_row(cluster: Cluster) -> str:
    maiden, given = cluster.recorded_mother
    return _reg_row(
        f"{cluster.surname}, {cluster.child_given}", _DAY_MONTH, _YEAR_PLACE,
        cluster.recorded_father_given, _cell(maiden, given),
    )


def _shifted_row(cluster: Cluster) -> str:
    return _reg_row(
        f"{cluster.surname}, {cluster.child_given}", _DAY_MONTH, _YEAR_PLACE,
        cluster.shifted_father_cell, cluster.shifted_mother_cell,
    )


def _document(cluster: Cluster, row: str, title: str) -> str:
    return _register(f"{title}, 1880-1890", [row, *_PAD_ROWS])


# ---------------------------------------------------------------------------
# The 12 clusters: 6 mother-in-father-column + 6 missing-parent
# ---------------------------------------------------------------------------
# Family surnames stay short (<= 8 chars) and a shifted Father cell is at most
# 14 chars, so every cell leaves the fixed-width gutters the register parser
# needs; ``test_fixture_rows_parse_into_the_intended_parent_cells`` pins that.
#
# Mother-in-father-column: the recorded mother's given name is written in the
# second document's Father column under the family surname, beside a different
# woman in the Mother column -- a complete but different stated pair.
_MOTHER_IN_FATHER_COLUMN = [
    Cluster(
        "mifc-tannberg", "mother-in-father-column", "Tannberg", "Johann",
        "Karl", ("Vogt", "Anna"),
        _cell("Tannberg", "Anna"), _cell("Adler", "Berta"),
    ),
    Cluster(
        "mifc-farnwald", "mother-in-father-column", "Farnwald", "Adele",
        "Bernhard", ("Rehberg", "Ida"),
        _cell("Farnwald", "Ida"), _cell("Kessler", "Magdalene"),
    ),
    Cluster(
        "mifc-sennholt", "mother-in-father-column", "Sennholt", "Emil",
        "Gustav", ("Braun", "Anna"),
        _cell("Sennholt", "Anna"), _cell("Fischer", "Barbara"),
    ),
    Cluster(
        "mifc-moosbeck", "mother-in-father-column", "Moosbeck", "Wilhelm",
        "Konrad", ("Woltdammmann", "Emma"),
        _cell("Moosbeck", "Emma"), _cell("Klein", "Magdalene"),
    ),
    Cluster(
        "mifc-kienholz", "mother-in-father-column", "Kienholz", "Magdalene",
        "Adam", ("Sauer", "Ida"),
        _cell("Kienholz", "Ida"), _cell("Herzog", "Pauline"),
    ),
    Cluster(
        "mifc-dornfeld", "mother-in-father-column", "Dornfeld", "Christian",
        "Sterbweiderich", ("Reich", "Eva"),
        _cell("Dornfeld", "Eva"), _cell("Krieger", "Johanna"),
    ),
]

# Missing parent: one cell of the second document is blank, so the row states
# ONE parent that disagrees with the recorded pair (the surviving cell is
# itself a shifted name -- the mother's given name under the family surname,
# or a different woman in the Mother column).
_MISSING_PARENT = [
    Cluster(
        "miss-farnmoor", "missing-parent", "Farnmoor", "Georg",
        "Karl", ("Vogt", "Anna"),
        _cell("Farnmoor", "Anna"), "",
    ),
    Cluster(
        "miss-vennhaus", "missing-parent", "Vennhaus", "Daniel",
        "Michael", ("Adler", "Berta"),
        _cell("Vennhaus", "Ida"), "",
    ),
    Cluster(
        "miss-dornaue", "missing-parent", "Dornaue", "Peter",
        "Andreas", ("Kessler", "Anna"),
        _cell("Dornaue", "Anna"), "",
    ),
    Cluster(
        "miss-ahlberg", "missing-parent", "Ahlberg", "Konrad",
        "Gottlieb", ("Braun", "Magdalene"),
        "", _cell("Fischer", "Amalie"),
    ),
    Cluster(
        "miss-moorfeld", "missing-parent", "Moorfeld", "Christian",
        "Heinrich", ("Woltdammmann", "Johanna"),
        "", _cell("Klein", "Sophie"),
    ),
    Cluster(
        "missbergWoltdammholz", "missing-parent", "Woltdammholz", "Wilhelm",
        "Ludwig", ("Herzog", "Ida"),
        "", _cell("Sauer", "Martha"),
    ),
]

CLUSTERS = _MOTHER_IN_FATHER_COLUMN + _MISSING_PARENT
_CLUSTER_IDS = [cluster.cluster_id for cluster in CLUSTERS]


# ---------------------------------------------------------------------------
# Engine-seam helpers
# ---------------------------------------------------------------------------

def _hit(
    graph: PersonGraph, subject: Person, text: str, url: str,
) -> None:
    """One (subject, document) unit through the real parser and crawl."""
    crawl.process_search_hit(
        graph, subject, subject.primary_given, subject.primary_surname,
        text, url, 0, config=None,
        variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


def _people_named(graph: PersonGraph, given: str, surname: str) -> list[Person]:
    return [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]


def _only_person_named(graph: PersonGraph, given: str, surname: str) -> Person:
    people = _people_named(graph, given, surname)
    assert len(people) == 1, (
        f"the cluster must resolve to ONE identity for {given} {surname}; "
        f"found {[person.id for person in people]}"
    )
    return people[0]


def _parent_names(graph: PersonGraph, person: Person) -> set[str]:
    by_id = {other.id: other for other in graph.people()}
    return {
        by_id[parent_id].display_name()
        for parent_id in graph.parents_of(person.id)
        if parent_id in by_id
    }


def _disagreement_notes(person: Person) -> list[str]:
    return [note for note in person.notes if note.startswith(_NOTE_PREFIX)]


def _seed_subject(graph: PersonGraph, cluster: Cluster) -> Person:
    subject = graph.get_or_create_person(
        cluster.child_given, cluster.surname, _VARIANTS, 0,
    )
    graph.merge_person_attrs(
        subject.id, birth_year=_BIRTH_YEAR, birth_place=_BIRTH_PLACE,
    )
    return subject


def _replay_cluster(cluster: Cluster) -> tuple[PersonGraph, Person, str]:
    """Record the first document's pair, then the shifted second document."""
    graph = PersonGraph()
    subject = _seed_subject(graph, cluster)
    subject_id = subject.id

    _hit(
        graph, subject,
        _document(cluster, _recorded_row(cluster), "Neu Arcis Birth Records"),
        f"https://example.invalid/{cluster.cluster_id}-recorded.txt",
    )
    survivor = _only_person_named(graph, cluster.child_given, cluster.surname)
    assert survivor.id == subject_id
    assert _parent_names(graph, survivor) == set(cluster.recorded_parent_names())

    _hit(
        graph, survivor,
        _document(cluster, _shifted_row(cluster), "Neu Arcis Birth Records"),
        f"https://example.invalid/{cluster.cluster_id}-shifted.txt",
    )
    return graph, _only_person_named(graph, cluster.child_given, cluster.surname), subject_id


# ---------------------------------------------------------------------------
# 0. Fixture self-check: the fixed-width rows state what the cases assume
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cluster", CLUSTERS, ids=_CLUSTER_IDS)
def test_fixture_rows_parse_into_the_intended_parent_cells(cluster):
    """A long cell can shift the register's fixed-width gutters and silently
    parse the wrong people (the trap this battery hit while being written).
    Assert the parser reads exactly the cells each case declares, so a future
    fixture edit cannot make a cluster pass vacuously."""
    recorded = registers.register_candidates(
        _document(cluster, _recorded_row(cluster), "Neu Arcis Birth Records"),
        cluster.child_given, cluster.surname,
        f"https://example.invalid/{cluster.cluster_id}-recorded.txt",
    )
    assert {
        fact.parent_name for fact in recorded.parent_child_facts
        if fact.child_name == cluster.child_name
    } == set(cluster.recorded_parent_names())

    shifted = registers.register_candidates(
        _document(cluster, _shifted_row(cluster), "Neu Arcis Birth Records"),
        cluster.child_given, cluster.surname,
        f"https://example.invalid/{cluster.cluster_id}-shifted.txt",
    )
    assert {
        fact.parent_name for fact in shifted.parent_child_facts
        if fact.child_name == cluster.child_name
    } == set(cluster.stated_parent_names())


# ---------------------------------------------------------------------------
# 1. Every cluster: one node, the first pair kept, one INV-03 note
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cluster", CLUSTERS, ids=_CLUSTER_IDS)
def test_parent_cell_shift_resolves_to_one_identity_with_a_note(cluster):
    """The cluster's two readings are one person (the identity key is
    birth/death data only), the recorded pair survives, and the shifted cells
    leave exactly one reviewable INV-03 note instead of a split."""
    graph, survivor, subject_id = _replay_cluster(cluster)

    assert survivor.id == subject_id, "the shifted parent cells must not mint a node"
    assert _parent_names(graph, survivor) == set(cluster.recorded_parent_names()), (
        "the first recorded pair survives; the shifted relationship is withheld"
    )

    notes = _disagreement_notes(survivor)
    assert len(notes) == 1, (
        "one parent-cell disagreement leaves exactly one note (not one per "
        f"candidate parent): {notes}"
    )
    note = notes[0]
    for stated_name in cluster.stated_parent_names():
        assert stated_name in note, (
            f"the note must name the parent the shifted row states "
            f"({stated_name}): {note}"
        )
    for recorded_name in cluster.recorded_parent_names():
        assert recorded_name in note, (
            f"the note must name the recorded parents it disagrees with "
            f"({recorded_name}): {note}"
        )
    assert "withheld, never the person" in note
    assert "INV-03" in note


@pytest.mark.parametrize("cluster", CLUSTERS, ids=_CLUSTER_IDS)
def test_replaying_the_shifted_document_does_not_grow_the_note_or_split(cluster):
    """A re-crawl replays a record many times; the disagreement is review
    metadata, not an event log, and identity resolution is stable across
    replays."""
    graph, survivor, subject_id = _replay_cluster(cluster)

    _hit(
        graph, survivor,
        _document(cluster, _shifted_row(cluster), "Neu Arcis Birth Records"),
        f"https://example.invalid/{cluster.cluster_id}-shifted.txt",
    )
    replayed = _only_person_named(graph, cluster.child_given, cluster.surname)
    assert replayed.id == subject_id
    assert len(_disagreement_notes(replayed)) == 1
    assert _parent_names(graph, replayed) == set(cluster.recorded_parent_names())


# ---------------------------------------------------------------------------
# 2. The mechanism the split used: a stale/imported parent-pair suffix
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cluster", CLUSTERS, ids=_CLUSTER_IDS)
def test_the_retired_parent_pair_suffix_cannot_mint_a_second_node(cluster):
    """Before M067 the split was minted from the parent pair
    (``parents-<father>-<mother>``). Those tokens can still sit in an
    imported index, so the index must map one to the default identity instead
    of a duplicate node -- the direct, non-vacuous pin that the cluster's
    historical split mechanism is inert."""
    graph = PersonGraph()
    subject = _seed_subject(graph, cluster)
    father = f"{cluster.recorded_father_given}-{cluster.surname}".lower()
    maiden, given = cluster.recorded_mother
    token = f"parents-{father}-{given}-{maiden}".lower()

    same = graph.get_or_create_person(
        cluster.child_given, cluster.surname, _VARIANTS, 1,
        identity_suffix=token,
    )

    assert same.id == subject.id, (
        "a parent-pair identity suffix is not birth/death data and must not "
        "split this person"
    )
    assert _only_person_named(graph, cluster.child_given, cluster.surname).id == subject.id


# ---------------------------------------------------------------------------
# 3. The single-parent note is gate-scoped (no per-candidate note spam)
# ---------------------------------------------------------------------------

def _evidence() -> Evidence:
    return Evidence(
        document_url="https://example.invalid/parent-insensitive-fixture.txt",
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def test_single_parent_note_requires_the_third_parent_gate_opt_in():
    """The missing-parent note is recorded only when the caller states the
    fact's claim was already rejected structurally (crawl's 3rd-parent gate).
    The per-candidate child-identity probe is silent by default, so a
    complete pair cannot collect one note per candidate parent."""
    graph = PersonGraph()
    child = graph.get_or_create_person("Adele", "Tannberg", _VARIANTS, 0)
    for given, surname in (("Bernhard", "Tannberg"), ("Rosina", "Rehberg")):
        parent = graph.get_or_create_person(given, surname, _VARIANTS, 0)
        graph.add_relationship(Relationship(
            type="parent-child", person_a=parent.id, person_b=child.id,
            confidence=0.85, evidence=_evidence(),
        ))
    shifted = graph.get_or_create_person("Magdalene", "Kessler", _VARIANTS, 0)

    assert graph.resolve_child_identity_suffix_for_parent_conflict(
        "Adele", "Tannberg", _VARIANTS, shifted.id, _BIRTH_YEAR, _BIRTH_PLACE,
    ) is None
    assert _disagreement_notes(child) == [], (
        "the per-candidate probe must not record a note by itself"
    )

    assert graph.resolve_child_identity_suffix_for_parent_conflict(
        "Adele", "Tannberg", _VARIANTS, shifted.id, _BIRTH_YEAR, _BIRTH_PLACE,
        note_single_parent=True,
    ) is None
    notes = _disagreement_notes(child)
    assert len(notes) == 1, notes
    assert "Magdalene Kessler" in notes[0]
    assert "Bernhard Tannberg" in notes[0] and "Rosina Rehberg" in notes[0]
    assert _only_person_named(graph, "Adele", "Tannberg").id == child.id
