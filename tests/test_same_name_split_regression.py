"""Same-name split regression battery (M067/S04 T01).

The measured corpus is the Lydia Musterberg crawl's same-name split review:
**28 wrongly-split clusters (61 nodes, 53 blood relatives)** and **16
correctly-split groups**. M067 made ``PersonGraph``'s identity key
birth/death data only (matching ``person_identity.stable_person_id``), so a
parent-cell shift or a missing parent edge no longer mints a duplicate node;
the disagreement becomes an INV-03 review note instead. S02 proved the 12
parent-cell-shift shapes through the register crawl seam, and S03
re-derived the date-less register-sibling carve-out that must keep two
genuinely different birthless people apart.

This battery is the corpus-shaped regression net: one case per reviewed
cluster shape, so a future identity-key change cannot quietly re-split the
reviewed clusters or fuse the reviewed distinct groups.

The 28 split clusters are reproduced in the four shapes the slice plan
names; the counts below are this battery's designed partition of that
corpus (the review's evidence column records each shape, and its dominant
signature -- 12 of 28 -- is the parent-cell shift):

* ``parent-cell-shift`` (12) -- same name and identical birth data, read
  twice from registers whose Father/Mother cells disagree: the mother
  written in the father column, or one parent cell blank. Replaying the
  second document must leave ONE identity carrying exactly one
  ``Parent cells disagree`` note.
* ``birth-year-variance`` (8) -- same name, a close-but-different birth
  date (a day-level difference, or a year gap inside
  ``CONFLICTING_YEAR_GAP_THRESHOLD``), and the historical parent-pair
  identity token on the unsourced copy. The token is now inert at the
  index, so the replay must leave ONE identity.
* ``place-variance`` (4) -- same name, same date, a place spelling the
  curated place groups fold to one token ("Neu Arcis" / "Neu Arzis"). The
  replay must leave ONE identity. A genuinely DIFFERENT birth place is a
  hard difference under INV-02 and stays distinct (the review's own verdict
  rules call that a correct split); ``test_control_*`` pins that boundary.
* ``no-birth-data-sibling`` (4) -- the milestone's explicit exception: two
  same-named people with no birth data and disjoint recorded parent
  columns are two real siblings. They must stay TWO identities (never
  fused), and each replay must land on its own node (never a third
  duplicate).

The 16 correctly-split groups are reproduced as groups of 2-4 same-named
people distinguished by a hard difference: birth years more than
``CONFLICTING_YEAR_GAP_THRESHOLD`` apart, or distinct death years with no
birth anchor (the death-register shape). Every member must keep its own
node.

Replay surface: ``_mention`` is the exact pair of production calls the
crawl's fact loop makes (``crawl.py``: ``resolve_identity_suffix`` then
``get_or_create_person(identity_suffix=...)`` plus ``merge_person_attrs``),
and the parent-cell cases additionally drive the third-parent gate's
``resolve_child_identity_suffix_for_parent_conflict`` and the sibling cases
drive ``resolve_sibling_identity_suffix_for_parent_collision`` -- the real
identity machinery, no mocks. Three ``test_*_through_the_crawl_seam`` cases
then replay representative variance clusters through the real family-sheet
parser and ``crawl.process_search_hit`` so the graph-level helper is
anchored to the engine.

INV-05: every name is drawn from the committed synthetic pool
(``scripts/scan_personal_data.py``); names are built from components, never
written as row-shaped literals.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pytest

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph, Relationship
from odessa_tool.models import Evidence, Person
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_same_name_split_regression")

#: The fixed note prefix ``PersonGraph.record_parent_disagreement_note``
#: writes; tests recognize the note through this vocabulary (its wording is
#: a stable contract, not free text).
_NOTE_PREFIX = "Parent cells disagree"

#: The note ``get_or_create_person`` writes on an identity that was split
#: off by a suffix; its absence is how a merged cluster proves it did not
#: split.
_SPLIT_NOTE_FRAGMENT = "Identity kept distinct"

#: A curated-place spelling pair (``normalize_place`` folds each pair to one
#: token). Used by the place-variance clusters.
_PLACE_SPELLINGS = (
    ("Neu Arcis", "Neu Arzis"),
    ("Sterbweideenstal", "Sterbweideensthal"),
    ("Alt Arcis", "Alt Arzis"),
    ("Gnadental", "Gnadenthal"),
)


# ---------------------------------------------------------------------------
# Replay helpers: the production identity calls the crawl's fact loop makes
# ---------------------------------------------------------------------------

def _evidence() -> Evidence:
    return Evidence(
        document_url="https://example.invalid/same-name-split-fixture.txt",
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def _mention(
    graph: PersonGraph,
    given: str,
    surname: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
    identity_suffix: str | None = None,
) -> Person:
    """One document's mention of a person, through the real identity path.

    Mirrors ``crawl.py``'s fact loop: the fact's own data goes through
    ``resolve_identity_suffix``, the resulting suffix goes to
    ``get_or_create_person``, and the stated vitals merge onto the node.
    ``identity_suffix`` lets a case supply an explicit suffix, exactly as a
    candidate's own ``identity_suffix`` does at the crawl seam (a date-less
    register row's ``register-parents ...`` token, or an imported stale
    ``parents-...`` token).
    """
    suffix = identity_suffix
    if suffix is None:
        suffix = graph.resolve_identity_suffix(
            given, surname, _VARIANTS, birth_year, birth_place,
            death_year, death_place,
        )
    person = graph.get_or_create_person(
        given, surname, _VARIANTS, 0, identity_suffix=suffix,
    )
    attrs = {
        "birth_year": birth_year,
        "birth_place": birth_place,
        "death_year": death_year,
        "death_place": death_place,
    }
    stated = {name: value for name, value in attrs.items() if value}
    if stated:
        graph.merge_person_attrs(person.id, **stated)
    return person


def _people_named(graph: PersonGraph, given: str, surname: str) -> list[Person]:
    return [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]


def _split_notes(person: Person) -> list[str]:
    return [note for note in person.notes if note.startswith(_NOTE_PREFIX)]


def _kept_distinct_notes(person: Person) -> list[str]:
    return [note for note in person.notes if _SPLIT_NOTE_FRAGMENT in note]


def _link_parent(graph: PersonGraph, parent: Person, child: Person) -> None:
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.85,
        evidence=_evidence(),
    ))


# ---------------------------------------------------------------------------
# The 28 split clusters
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ParentCellShiftCluster:
    """One reviewed parent-cell-shift cluster.

    ``recorded_parents`` is the first document's pair (the relationship that
    survives); ``stated_parents`` is what the second document's shifted cells
    resolve to -- two people for a shifted pair, one for a blank cell.
    """

    cluster_id: str
    shape: str  # "mother-in-father-column" | "missing-parent"
    given: str
    surname: str
    recorded_parents: tuple[tuple[str, str], ...]
    stated_parents: tuple[tuple[str, str], ...]
    birth_year: str = "10 May 1881"
    birth_place: str = "Neu Arcis"

    @property
    def display(self) -> str:
        return f"{self.given} {self.surname}"


# 12 reviewed parent-cell-shift shapes: six shifted pairs, six blank cells.
# Each row of the review is one sourced copy plus an unsourced copy whose
# only difference is a missing parent edge or the mother written in the
# father column.
PARENT_CELL_SHIFT_CLUSTERS = (
    ParentCellShiftCluster(
        "parent-cell-tannberg", "mother-in-father-column", "Johann", "Tannberg",
        (("Konrad", "Tannberg"), ("Anna", "Vogt")),
        (("Anna", "Tannberg"), ("Berta", "Adler")),
    ),
    ParentCellShiftCluster(
        "parent-cell-farnwald", "mother-in-father-column", "Adele", "Farnwald",
        (("Bernhard", "Farnwald"), ("Ida", "Rehberg")),
        (("Ida", "Farnwald"), ("Magdalene", "Kessler")),
    ),
    ParentCellShiftCluster(
        "parent-cell-sennholt", "mother-in-father-column", "Emil", "Sennholt",
        (("Gustav", "Sennholt"), ("Anna", "Braun")),
        (("Anna", "Sennholt"), ("Barbara", "Fischer")),
    ),
    ParentCellShiftCluster(
        "parent-cell-moosbeck", "mother-in-father-column", "Wilhelm", "Moosbeck",
        (("Konrad", "Moosbeck"), ("Emma", "Woltdammmann")),
        (("Emma", "Moosbeck"), ("Magdalene", "Klein")),
    ),
    ParentCellShiftCluster(
        "parent-cell-kienholz", "mother-in-father-column", "Magdalene", "Kienholz",
        (("Adam", "Kienholz"), ("Ida", "Sauer")),
        (("Ida", "Kienholz"), ("Pauline", "Herzog")),
    ),
    ParentCellShiftCluster(
        "parent-cell-dornfeld", "mother-in-father-column", "Christian", "Dornfeld",
        (("Sterbweiderich", "Dornfeld"), ("Eva", "Reich")),
        (("Eva", "Dornfeld"), ("Johanna", "Krieger")),
    ),
    ParentCellShiftCluster(
        "missing-parent-farnmoor", "missing-parent", "Georg", "Farnmoor",
        (("Karl", "Farnmoor"), ("Anna", "Vogt")),
        (("Anna", "Farnmoor"),),
    ),
    ParentCellShiftCluster(
        "missing-parent-vennhaus", "missing-parent", "Daniel", "Vennhaus",
        (("Michael", "Vennhaus"), ("Berta", "Adler")),
        (("Ida", "Vennhaus"),),
    ),
    ParentCellShiftCluster(
        "missing-parent-dornaue", "missing-parent", "Peter", "Dornaue",
        (("Andreas", "Dornaue"), ("Anna", "Kessler")),
        (("Anna", "Dornaue"),),
    ),
    ParentCellShiftCluster(
        "missing-parent-ahlberg", "missing-parent", "Konrad", "Ahlberg",
        (("Gottlieb", "Ahlberg"), ("Magdalene", "Braun")),
        (("Amalie", "Fischer"),),
    ),
    ParentCellShiftCluster(
        "missing-parent-moorfeld", "missing-parent", "Christian", "Moorfeld",
        (("Heinrich", "Moorfeld"), ("Johanna", "Woltdammmann")),
        (("Sophie", "Klein"),),
    ),
    ParentCellShiftCluster(
        "missing-parentbergWoltdammholz", "missing-parent", "Wilhelm", "Woltdammholz",
        (("Ludwig", "Woltdammholz"), ("Ida", "Herzog")),
        (("Martha", "Sauer"),),
    ),
)

_PCS_IDS = [cluster.cluster_id for cluster in PARENT_CELL_SHIFT_CLUSTERS]


@dataclass(frozen=True)
class BirthVarianceCluster:
    """One reviewed birth-year-variance cluster.

    The two readings differ only by a day, or by a year gap inside
    ``CONFLICTING_YEAR_GAP_THRESHOLD``; the unsourced copy also carried the
    historical parent-pair identity token, which is now inert.
    """

    cluster_id: str
    given: str
    surname: str
    first_birth: str
    second_birth: str
    birth_place: str
    stale_parent_pair: tuple[str, str]

    @property
    def stale_token(self) -> str:
        father, mother = self.stale_parent_pair
        return f"parents-{father}-{mother}".lower()


# 8 reviewed birth-year-variance shapes: four day-level, four year-level.
BIRTH_VARIANCE_CLUSTERS = (
    BirthVarianceCluster(
        "variance-day-magdalena", "Magdalena", "Tannberg",
        "1 Jan 1906", "18 Jan 1906", "Neu Arcis", ("Sterbweiderich", "Christiana"),
    ),
    BirthVarianceCluster(
        "variance-day-adele", "Adele", "Farnwald",
        "3 Aug 1936", "12 Aug 1936", "Sterbweideenstal", ("Jakob", "Magdalena"),
    ),
    BirthVarianceCluster(
        "variance-day-otto", "Otto", "Sennholt",
        "16 Aug 1924", "19 Aug 1924", "Sterbweideenstal", ("Lydia", "Gottlieb"),
    ),
    BirthVarianceCluster(
        "variance-day-martha", "Martha", "Moosbeck",
        "15 Feb 1914", "20 Feb 1914", "Sterbweideenstal", ("Sterbweiderich", "Christiana"),
    ),
    BirthVarianceCluster(
        "variance-year-pauline", "Pauline", "Kienholz",
        "25 Oct 1907", "25 Oct 1908", "Neu Arcis", ("Sterbweiderich", "Christiana"),
    ),
    BirthVarianceCluster(
        "variance-year-emma", "Emma", "Dornfeld",
        "15 Jan 1904", "20 Jan 1905", "Neu Arcis", ("Sterbweiderich", "Christiana"),
    ),
    BirthVarianceCluster(
        "variance-year-ida", "Ida", "Farnmoor",
        "10 Sep 1923", "12 Sep 1924", "Alt Arcis", ("Johann", "Magdalena"),
    ),
    BirthVarianceCluster(
        "variance-year-erwin", "Erwin", "Vennhaus",
        "17 Jan 1933", "19 Jan 1934", "Sterbweideenstal", ("Jakob", "Magdalene"),
    ),
)

_BV_IDS = [cluster.cluster_id for cluster in BIRTH_VARIANCE_CLUSTERS]


@dataclass(frozen=True)
class PlaceVarianceCluster:
    """One reviewed place-variance cluster: same name and date, a place
    spelling the curated place groups fold to one token."""

    cluster_id: str
    given: str
    surname: str
    birth_year: str
    first_place: str
    second_place: str


PLACE_VARIANCE_CLUSTERS = tuple(
    PlaceVarianceCluster(
        f"place-variance-{surname.lower()}", given, surname,
        "9 Mar 1909", first_place, second_place,
    )
    for (surname, given, first_place, second_place) in (
        ("Dornaue", "Mathilde", "Neu Arcis", "Neu Arzis"),
        ("Ahlberg", "Caecilie", "Sterbweideenstal", "Sterbweideensthal"),
        ("Moorfeld", "Daniel", "Alt Arcis", "Alt Arzis"),
        ("Woltdammholz", "Edmund", "Gnadental", "Gnadenthal"),
    )
)

_PV_IDS = [cluster.cluster_id for cluster in PLACE_VARIANCE_CLUSTERS]


@dataclass(frozen=True)
class BirthlessSiblingCluster:
    """One reviewed no-birth-data sibling cluster: two same-named people, no
    birth data on either side, disjoint recorded parent columns. The register
    parent column is the only disambiguator, so they are two real siblings."""

    cluster_id: str
    given: str
    surname: str
    first_parents: tuple[tuple[str, str], ...]
    second_parents: tuple[tuple[str, str], ...]

    def suffix(self, parents: tuple[tuple[str, str], ...]) -> str:
        return "register-parents " + " ".join(
            f"{given} {surname}".lower() for given, surname in parents
        )


BIRTHLESS_SIBLING_CLUSTERS = (
    BirthlessSiblingCluster(
        "sibling-vennbruch", "Maria", "Vennbruch",
        (("Karl", "Vennbruch"), ("Anna", "Vogt")),
        (("Bernhard", "Moorfeld"), ("Berta", "Adler")),
    ),
    BirthlessSiblingCluster(
        "sibling-silberaue", "Alide", "Silberaue",
        (("Jakob", "Silberaue"), ("Magdalena", "Rehberg")),
        (("Immanuel", "Kessler"), ("Elisabeth", "Braun")),
    ),
    BirthlessSiblingCluster(
        "sibling-morgenbach", "Erwin", "Morgenbach",
        (("Alfred", "Morgenbach"), ("Lydia", "Fischer")),
        (("Adam", "Sternfeld"), ("Christina", "Klein")),
    ),
    BirthlessSiblingCluster(
        "sibling-sternhagen", "Ida", "Sternhagen",
        (("Wilhelm", "Sternhagen"), ("Emma", "Sauer")),
        (("Gustav", "Herzog"), ("Pauline", "Reich")),
    ),
)

_BS_IDS = [cluster.cluster_id for cluster in BIRTHLESS_SIBLING_CLUSTERS]

#: All 28 reviewed split clusters, in the review's own grouping.
SPLIT_CLUSTER_COUNT = (
    len(PARENT_CELL_SHIFT_CLUSTERS)
    + len(BIRTH_VARIANCE_CLUSTERS)
    + len(PLACE_VARIANCE_CLUSTERS)
    + len(BIRTHLESS_SIBLING_CLUSTERS)
)


@dataclass(frozen=True)
class DistinctGroup:
    """One reviewed correctly-split group: same-named people separated by a
    hard difference that must never fuse.

    ``birth_years`` entries are spaced more than
    ``CONFLICTING_YEAR_GAP_THRESHOLD`` apart; ``death_years`` entries state no
    birth data at all (the death-register shape).
    """

    group_id: str
    given: str
    surname: str
    birth_years: tuple[str, ...] = ()
    death_years: tuple[str, ...] = ()
    birth_place: str = "Neu Arcis"
    death_place: str = "Neu Arcis"


def _distinct_group(group_id: str, given: str, surname: str, *birth_years: str) -> DistinctGroup:
    return DistinctGroup(group_id, given, surname, birth_years=birth_years)


def _death_group(group_id: str, given: str, surname: str, *death_years: str) -> DistinctGroup:
    return DistinctGroup(group_id, given, surname, death_years=death_years)


# 16 reviewed correctly-split groups: 10 birth-year groups and 6
# death-year groups. Years inside one group are always more than
# CONFLICTING_YEAR_GAP_THRESHOLD apart (or differ as death events), which is
# exactly the review's "hard difference" verdict.
DISTINCT_GROUPS = (
    _distinct_group("distinct-Sterbweiderich", "Sterbweiderich", "Farnwald", "1850", "1875", "1900", "1925"),
    _distinct_group("distinct-johann", "Johann", "Sennholt", "1852", "1880"),
    _distinct_group("distinct-wilhelm", "Wilhelm", "Moosbeck", "1844", "1872"),
    _distinct_group("distinct-elwire", "Elwire", "Kienholz", "1855", "1883", "1911"),
    _distinct_group("distinct-emma", "Emma", "Dornfeld", "1846", "1871", "1896"),
    _distinct_group("distinct-christiana", "Christiana", "Dornaue", "1840", "1866", "1892"),
    _distinct_group("distinct-alide", "Alide", "Ahlberg", "1901", "1931"),
    _distinct_group("distinct-andreas", "Andreas", "Moorfeld", "1856", "1885", "1914"),
    _distinct_group("distinct-daniel", "Daniel", "Woltdammholz", "1843", "1870"),
    _distinct_group("distinct-maria", "Maria", "Vennbruch", "1848", "1877", "1906", "1935"),
    _death_group("distinct-otto", "Otto", "Silberaue", "1867", "1890"),
    _death_group("distinct-gotthilf", "Gotthilf", "Morgenbach", "1851", "1874", "1897"),
    _death_group("distinct-juliana", "Juliana", "Sternhagen", "1858", "1882"),
    _death_group("distinct-rosina", "Rosina", "Quirlbach", "1860", "1885", "1907"),
    _death_group("distinct-christina", "Christina", "Winteraue", "1849", "1873", "1899", "1921"),
    _death_group("distinct-karoline", "Karoline", "Sommerweide", "1853", "1879"),
)

_DG_IDS = [group.group_id for group in DISTINCT_GROUPS]


# ---------------------------------------------------------------------------
# 0. Battery composition: the reviewed corpus shape is what is under test
# ---------------------------------------------------------------------------

def test_battery_covers_the_reviewed_corpus_shape():
    """The review measured 28 split clusters and 16 correctly-split groups.
    Pin the battery's own shape so a future edit cannot quietly drop a
    reviewed cluster and leave the regression net smaller than the corpus it
    guards."""
    assert SPLIT_CLUSTER_COUNT == 28, SPLIT_CLUSTER_COUNT
    assert len(DISTINCT_GROUPS) == 16
    assert len(PARENT_CELL_SHIFT_CLUSTERS) == 12
    assert len(BIRTH_VARIANCE_CLUSTERS) == 8
    assert len(PLACE_VARIANCE_CLUSTERS) == 4
    assert len(BIRTHLESS_SIBLING_CLUSTERS) == 4
    assert {cluster.shape for cluster in PARENT_CELL_SHIFT_CLUSTERS} == {
        "mother-in-father-column", "missing-parent",
    }
    # The reviewed "12 of 28" signature: 12 parent-cell shifts.
    assert len({cluster.cluster_id for cluster in (
        *PARENT_CELL_SHIFT_CLUSTERS,
        *BIRTH_VARIANCE_CLUSTERS,
        *PLACE_VARIANCE_CLUSTERS,
        *BIRTHLESS_SIBLING_CLUSTERS,
    )}) == 28
    # Every distinct group really is a same-named group with a hard
    # difference (no group accidentally tests a single-person no-op).
    for group in DISTINCT_GROUPS:
        assert len(group.birth_years) + len(group.death_years) >= 2, group.group_id
        assert not (group.birth_years and group.death_years), group.group_id


# ---------------------------------------------------------------------------
# 1. Parent-cell shift: one identity plus one INV-03 note (12 clusters)
# ---------------------------------------------------------------------------

def _replay_parent_cell_shift(
    cluster: ParentCellShiftCluster,
) -> tuple[PersonGraph, Person, tuple[Person, ...], tuple[Person, ...]]:
    graph = PersonGraph()
    child = _mention(
        graph, cluster.given, cluster.surname,
        birth_year=cluster.birth_year, birth_place=cluster.birth_place,
    )
    recorded = tuple(
        graph.get_or_create_person(given, surname, _VARIANTS, 0)
        for given, surname in cluster.recorded_parents
    )
    for parent in recorded:
        _link_parent(graph, parent, child)
    stated = tuple(
        graph.get_or_create_person(given, surname, _VARIANTS, 0)
        for given, surname in cluster.stated_parents
    )

    # The crawl's third-parent gate: the shifted cells name parents the child
    # already exceeds, so the caller asks for the child's identity suffix.
    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        cluster.given, cluster.surname, _VARIANTS, stated[0].id,
        cluster.birth_year, cluster.birth_place,
        parent_pair_ids=tuple(parent.id for parent in stated) if len(stated) == 2 else None,
        note_single_parent=True,
    )
    assert suffix is None, (
        f"{cluster.cluster_id}: a parent-cell disagreement must not mint an "
        f"identity suffix (got {suffix!r})"
    )
    # The document mention then resolves with that suffix -- the crawl calls
    # get_or_create_person with whatever resolve_identity_suffix returned.
    survivor = graph.get_or_create_person(
        cluster.given, cluster.surname, _VARIANTS, 1, identity_suffix=suffix,
    )
    return graph, survivor, recorded, stated


@pytest.mark.parametrize("cluster", PARENT_CELL_SHIFT_CLUSTERS, ids=_PCS_IDS)
def test_parent_cell_shift_leaves_one_identity_and_one_note(cluster):
    """The reviewed parent-cell-shift cluster is ONE person after the
    replay: the shifted cells withhold the relationship and leave exactly one
    reviewable note naming both sides, never a duplicate node."""
    graph, survivor, recorded, stated = _replay_parent_cell_shift(cluster)

    assert _people_named(graph, cluster.given, cluster.surname) == [survivor]
    assert survivor.display_name() == cluster.display
    notes = _split_notes(survivor)
    assert len(notes) == 1, (
        f"{cluster.cluster_id}: one disagreement leaves exactly one note, "
        f"not one per candidate parent: {notes}"
    )
    note = notes[0]
    for parent in stated:
        assert parent.display_name() in note, (
            f"{cluster.cluster_id}: the note must name the parent the shifted "
            f"document states ({parent.display_name()}): {note}"
        )
    for parent in recorded:
        assert parent.display_name() in note, (
            f"{cluster.cluster_id}: the note must name the recorded parent it "
            f"disagrees with ({parent.display_name()}): {note}"
        )
    assert "withheld, never the person" in note
    assert "INV-03" in note
    assert _kept_distinct_notes(survivor) == [], (
        f"{cluster.cluster_id}: a merged cluster must not carry a split note"
    )
    # The recorded relationship is what survives; the shifted parents never
    # became the child's parents.
    recorded_ids = {parent.id for parent in recorded}
    assert set(graph.parents_of(survivor.id)) == recorded_ids


@pytest.mark.parametrize("cluster", PARENT_CELL_SHIFT_CLUSTERS, ids=_PCS_IDS)
def test_replaying_the_shifted_cells_neither_splits_nor_grows_the_note(cluster):
    """A re-crawl replays the same document many times; identity resolution is
    stable and the disagreement is deduplicated review metadata, not an
    event log."""
    graph, survivor, recorded, _stated = _replay_parent_cell_shift(cluster)
    survivor_id = survivor.id

    # Second replay of the same shifted reading through the same gate.
    stated_given, stated_surname = cluster.stated_parents[0]
    replayed = graph.get_or_create_person(stated_given, stated_surname, _VARIANTS, 0)
    suffix = graph.resolve_child_identity_suffix_for_parent_conflict(
        cluster.given, cluster.surname, _VARIANTS, replayed.id,
        cluster.birth_year, cluster.birth_place,
        parent_pair_ids=tuple(
            graph.get_or_create_person(given, surname, _VARIANTS, 0).id
            for given, surname in cluster.stated_parents
        ) if len(cluster.stated_parents) == 2 else None,
        note_single_parent=True,
    )
    again = graph.get_or_create_person(
        cluster.given, cluster.surname, _VARIANTS, 1, identity_suffix=suffix,
    )
    assert again.id == survivor_id
    assert len(_split_notes(again)) == 1
    assert _people_named(graph, cluster.given, cluster.surname) == [survivor]
    assert set(graph.parents_of(survivor_id)) == {parent.id for parent in recorded}


# ---------------------------------------------------------------------------
# 2. Birth-year variance: the close-but-different copies merge (8 clusters)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cluster", BIRTH_VARIANCE_CLUSTERS, ids=_BV_IDS)
def test_birth_year_variance_merges_to_one_identity(cluster):
    """Same name and a day-level or within-tolerance year difference, with
    the unsourced copy's historical ``parents-...`` identity token. That
    token is inert at the index, so the replay leaves ONE identity -- and no
    split note, proving nothing minted a variant."""
    graph = PersonGraph()
    first = _mention(
        graph, cluster.given, cluster.surname,
        birth_year=cluster.first_birth, birth_place=cluster.birth_place,
    )
    second = _mention(
        graph, cluster.given, cluster.surname,
        birth_year=cluster.second_birth, birth_place=cluster.birth_place,
        identity_suffix=cluster.stale_token,
    )

    assert first.id == second.id
    assert _people_named(graph, cluster.given, cluster.surname) == [first]
    assert _kept_distinct_notes(first) == [], (
        f"{cluster.cluster_id}: the close year must not mint a split identity"
    )
    # The incumbent date survives; the close variant is a note-level
    # disagreement at most (never an overwrite by the later copy).
    assert first.birth_year == cluster.first_birth


# ---------------------------------------------------------------------------
# 3. Place-spelling variance: the curated-fold spellings merge (4 clusters)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cluster", PLACE_VARIANCE_CLUSTERS, ids=_PV_IDS)
def test_place_spelling_variance_merges_to_one_identity(cluster):
    """Same name and date, a place spelling the curated place groups fold to
    one token: one identity, no split note."""
    graph = PersonGraph()
    first = _mention(
        graph, cluster.given, cluster.surname,
        birth_year=cluster.birth_year, birth_place=cluster.first_place,
    )
    second = _mention(
        graph, cluster.given, cluster.surname,
        birth_year=cluster.birth_year, birth_place=cluster.second_place,
    )

    assert first.id == second.id
    assert _people_named(graph, cluster.given, cluster.surname) == [first]
    assert _kept_distinct_notes(first) == []
    # Places are stored under the curated group's canonical spelling, so the
    # two spellings cannot masquerade as two people in an export either.
    assert first.birth_place == cluster.first_place


# ---------------------------------------------------------------------------
# 4. No-birth-data siblings: genuinely distinct, and never a third node
# ---------------------------------------------------------------------------

def _siblings(
    cluster: BirthlessSiblingCluster,
) -> tuple[PersonGraph, Person, Person, Person]:
    graph = PersonGraph()
    default = graph.get_or_create_person(cluster.given, cluster.surname, _VARIANTS, 0)
    first = _mention(
        graph, cluster.given, cluster.surname,
        identity_suffix=cluster.suffix(cluster.first_parents),
    )
    second = _mention(
        graph, cluster.given, cluster.surname,
        identity_suffix=cluster.suffix(cluster.second_parents),
    )
    for person, parents in (
        (first, cluster.first_parents), (second, cluster.second_parents),
    ):
        for given, surname in parents:
            parent = graph.get_or_create_person(given, surname, _VARIANTS, 0)
            _link_parent(graph, parent, person)
    return graph, default, first, second


@pytest.mark.parametrize("cluster", BIRTHLESS_SIBLING_CLUSTERS, ids=_BS_IDS)
def test_birthless_siblings_stay_two_identities(cluster):
    """The milestone's explicit exception: two same-named people with no birth
    data and disjoint recorded parent columns are two real siblings. The
    sibling PAIR stays two identities (beside the bare-name default the crawl
    starts from) -- the split is correct, and the fusion INV-02 forbids does
    not happen."""
    graph, _default, first, second = _siblings(cluster)

    assert first.id != second.id
    assert len(_people_named(graph, cluster.given, cluster.surname)) == 3, (
        "the bare-name default plus the two parent-column siblings; the "
        "sibling pair itself must never fuse"
    )
    assert _kept_distinct_notes(first) and _kept_distinct_notes(second), (
        "each parent-column identity must carry the kept-distinct note"
    )
    assert first.birth_year is None and first.birth_place is None
    assert second.birth_year is None and second.birth_place is None
    # The two recorded parent columns are genuinely disjoint (non-vacuity:
    # the carve-out is only justified when the columns differ).
    assert set(graph.parents_of(first.id)).isdisjoint(graph.parents_of(second.id))


@pytest.mark.parametrize("cluster", BIRTHLESS_SIBLING_CLUSTERS, ids=_BS_IDS)
def test_birthless_sibling_replay_routes_to_its_own_identity(cluster):
    """A re-mention of either sibling must land on ITS OWN parent-column
    identity -- never fuse into the other sibling, never mint a third
    same-named sibling. This is the S03 carve-out seen from the review's
    cluster."""
    graph, default, first, second = _siblings(cluster)

    for other, expected in ((first, second), (second, first)):
        routed = graph.resolve_sibling_identity_suffix_for_parent_collision(
            cluster.given, cluster.surname, _VARIANTS,
            other_id=other.id, current_id=default.id,
        )
        assert routed == cluster.suffix(
            cluster.second_parents if expected is second else cluster.first_parents
        ), (
            f"{cluster.cluster_id}: the date-less carve-out must route the "
            "sibling mention to the OTHER parent-column identity"
        )
        again = graph.get_or_create_person(
            cluster.given, cluster.surname, _VARIANTS, 1,
            identity_suffix=routed,
        )
        assert again.id == expected.id
        assert again.id != other.id

    assert len(_people_named(graph, cluster.given, cluster.surname)) == 3


# ---------------------------------------------------------------------------
# 5. The 16 correctly-split groups: distinct people stay distinct
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("group", DISTINCT_GROUPS, ids=_DG_IDS)
def test_correctly_split_group_stays_distinct(group):
    """Every reviewed correctly-split group keeps one node per real person: a
    far-apart birth year or a distinct dated death event is a hard
    difference, never a merge."""
    graph = PersonGraph()
    members = []
    if group.birth_years:
        for year in group.birth_years:
            members.append(_mention(
                graph, group.given, group.surname,
                birth_year=year, birth_place=group.birth_place,
            ))
        expected_anchors = set(group.birth_years)
        actual_anchors = {
            person.birth_year for person in _people_named(
                graph, group.given, group.surname,
            )
        }
        assert actual_anchors == expected_anchors
    else:
        for year in group.death_years:
            members.append(_mention(
                graph, group.given, group.surname,
                death_year=year, death_place=group.death_place,
            ))
        expected_anchors = set(group.death_years)
        actual_anchors = {
            person.death_year for person in _people_named(
                graph, group.given, group.surname,
            )
        }
        assert actual_anchors == expected_anchors

    people = _people_named(graph, group.given, group.surname)
    assert len(people) == len(group.birth_years) + len(group.death_years), (
        f"{group.group_id}: every distinct person must keep its own node, "
        f"got {[(p.id, p.birth_year, p.death_year) for p in people]}"
    )
    assert {person.id for person in members} == {person.id for person in people}
    split_members = [person for person in people if _kept_distinct_notes(person)]
    assert len(split_members) == len(people) - 1, (
        f"{group.group_id}: every member but the first (default) identity is a "
        "split identity and must carry the kept-distinct note, got "
        f"{[(p.id, p.birth_year, p.death_year) for p in people]}"
    )


# ---------------------------------------------------------------------------
# 6. Non-vacuity controls: the battery's one-node assertions mean something
# ---------------------------------------------------------------------------

def test_control_far_apart_birth_year_still_splits():
    """A birth-year gap beyond CONFLICTING_YEAR_GAP_THRESHOLD is a hard
    difference: the same replay shape that merges a reviewed variance cluster
    MUST split here, so the merge assertions above are not vacuous."""
    graph = PersonGraph()
    first = _mention(
        graph, "Sterbweiderich", "Silberaue", birth_year="1878", birth_place="Neu Arcis",
    )
    second = _mention(
        graph, "Sterbweiderich", "Silberaue", birth_year="1939", birth_place="Neu Arcis",
    )

    assert first.id != second.id
    assert len(_people_named(graph, "Sterbweiderich", "Silberaue")) == 2


def test_control_genuinely_different_birth_place_stays_distinct():
    """A genuinely different birth place is a hard difference under INV-02
    (the review's own verdict rules call it a correct split) -- only the
    curated place-SPELLING variance merges. Pinning the boundary keeps the
    place-variance assertions from claiming more than the identity key
    promises."""
    graph = PersonGraph()
    first = _mention(
        graph, "Otto", "Quirlbach", birth_year="1924", birth_place="Sterbweideenstal",
    )
    second = _mention(
        graph, "Otto", "Quirlbach", birth_year="1924", birth_place="Kloestitz",
    )

    assert first.id != second.id
    assert len(_people_named(graph, "Otto", "Quirlbach")) == 2


def test_control_the_retired_parent_pair_token_cannot_split_again():
    """The mechanism that produced the reviewed duplicates -- a parent pair
    as an identity suffix -- is inert at the index. A stale ``parents-...``
    token resolves to the default identity, so a re-crawl from an imported
    index cannot re-split a merged cluster."""
    graph = PersonGraph()
    person = _mention(
        graph, "Christiana", "Winteraue",
        birth_year="23 Jun 1879", birth_place="Neu Arcis",
    )
    stale = _mention(
        graph, "Christiana", "Winteraue",
        identity_suffix="parents-peter-Siedkamp-rosina-zept",
    )

    assert stale.id == person.id
    assert _people_named(graph, "Christiana", "Winteraue") == [person]


# ---------------------------------------------------------------------------
# 7. Engine seam: representative shapes through the real crawl pipeline
# ---------------------------------------------------------------------------

def _family_sheet(child: str, year: str, place: str) -> str:
    """One family sheet for the synthetic Tannberg family, whose child row is
    the only thing a variance case varies."""
    return (
        f"husband:   Tannberg        Konrad           1 Jan 1870 {place}\n"
        f"wife:      Vogt            Anna             1 Jan 1873 {place}\n"
        f"children:                  {child:<16} {year} {place}\n"
    )


def _crawl_seam_replay(sheets: tuple[str, ...]) -> PersonGraph:
    """Drive the real family-sheet parser, extraction and graph mutations
    through ``crawl.process_search_hit`` -- the engine seam S02's
    parent-cell battery established. No transport, no mocks."""
    graph = PersonGraph()
    subject = graph.get_or_create_person("Konrad", "Tannberg", _VARIANTS, 0)
    graph.merge_person_attrs(
        subject.id, birth_year="1 Jan 1870", birth_place="Neu Arcis",
    )
    for index, text in enumerate(sheets):
        crawl.process_search_hit(
            graph, subject, "Konrad", "Tannberg", text,
            f"https://example.invalid/split-regression-sheet-{index}.txt", 0,
            config=None, variant_table=_VARIANTS, logger=_LOG, queue=None,
        )
    return graph


def test_birth_year_variance_merges_through_the_crawl_seam():
    """The close-but-different child rows a re-crawl reads are ONE child:
    the parser, extraction and graph identity path together, not just the
    graph helper."""
    graph = _crawl_seam_replay((
        _family_sheet("Emil", "1 Jan 1906", "Neu Arcis"),
        _family_sheet("Emil", "18 Jan 1908", "Neu Arcis"),
    ))

    emils = _people_named(graph, "Emil", "Tannberg")
    assert len(emils) == 1, [person.id for person in emils]
    assert emils[0].birth_year == "1 Jan 1906"


def test_place_spelling_variance_merges_through_the_crawl_seam():
    """The curated place-spelling variance is ONE child through the real
    engine seam."""
    graph = _crawl_seam_replay((
        _family_sheet("Emil", "1 Jan 1906", "Neu Arcis"),
        _family_sheet("Emil", "1 Jan 1906", "Neu Arzis"),
    ))

    emils = _people_named(graph, "Emil", "Tannberg")
    assert len(emils) == 1, [person.id for person in emils]
    assert emils[0].birth_place == "Neu Arcis"


def test_both_variance_readings_together_stay_one_child_through_the_crawl_seam():
    """The full cluster replay: two copies plus the variant reading still one
    child, so the merge is stable under re-crawl order."""
    graph = _crawl_seam_replay((
        _family_sheet("Emil", "1 Jan 1906", "Neu Arcis"),
        _family_sheet("Emil", "18 Jan 1908", "Neu Arcis"),
        _family_sheet("Emil", "1 Jan 1906", "Neu Arzis"),
    ))

    emils = _people_named(graph, "Emil", "Tannberg")
    assert len(emils) == 1, [person.id for person in emils]
