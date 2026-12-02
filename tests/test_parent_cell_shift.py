"""Battery for the M076/S02 shifted-parent-cell re-attribution.

``docs/open_tasks.md`` section 87 records the "cell-shift" half of the
parent-cell residual: one person's records put a parent name in the wrong
cell -- the mother's name in the father cell, or the father's in the mother
cell.  A parent cell's role is the sex its labelled column states (``M`` from
a Father column / ``husband:`` / ``father:`` row, ``F`` from a Mother column /
``wife:`` / ``mother:`` row; sex is never guessed from the name -- D-14), and
sex is a statement-backed field, so a shifted cell leaves the parent node
holding **both** values while only the merge winner -- whichever document
arrived first -- decides the exported HUSB/WIFE slot.

``PersonGraph.reconcile_family_consistency`` now runs sub-pass 5c
(``reattribute_shifted_parent_cells``, rolled back field-side by
``--no-parent-cell-reattribution``).  This module pins the contract through
the shipped public surface -- ``get_or_create_person`` /
``merge_person_attrs`` / ``add_relationship`` then
``reconcile_family_consistency`` -- the same surface the crawl writes
through:

* the shifted name is re-attributed to its correct cell (the slice demo: a
  node whose father column names the mother exports her in the mother slot,
  and the father in the father slot);
* the move is gated on the source's own testimony -- only a document that
  states the complete, complementary parent pair corroborates a cell, while
  a document naming only the one cell (the shifted row) corroborates
  nothing;
* an ambiguous or unstated shape never moves: both cells corroborated,
  neither corroborated, one document stating both cell roles for the same
  name, a parent with a single stated cell, a child without both recorded
  parents, and a genuinely different parent name all leave every node exactly
  as it was (INV-02: never a guess);
* no edge is added, removed or re-pointed and no person is dropped -- only
  the recorded cell role (the sex winner) changes, with its statement store
  keeping both claims;
* the one-line ``[family-consistency]`` ledger entry names ids and years
  only, and the pass is idempotent;
* the field rollback leaves the wrong cell exactly as the crawl recorded it.

The before/after census over the real corpus is an operator measurement and
is not reproducible here, so the first half of this battery builds the shape
directly at graph level. The second half runs the REAL ``crawl.run_crawl``
orchestrator over synthetic family-sheet documents (transport stubbed the
way ``tests/test_crawl_budget.py`` and ``tests/test_crawl_cross_document_row.py``
do) and pins the exported CSV father/mother columns and GEDCOM HUSB/WIFE
slots -- the artifacts a reviewer actually reads -- so the repair is proven
on the shipped path, not only on a hand-built graph.

INV-05: every person, surname and place here is synthetic.  The surnames are
committed ``scripts/scan_personal_data.py`` ``SYNTHETIC_POOL`` entries
(``dornbrunn``, ``winteraue``, ``kienholz``) and the given names are pooled
too.
"""

from __future__ import annotations

import csv
import logging
from pathlib import Path

import pytest
from gedcom.parser import Parser

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.csv_export import _write_people_csv
from odessa_tool.gedcom_export import write_gedcom
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship, SearchHit
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_parent_cell_shift")

# Synthetic pool names only (INV-05).
SUBJECT = ("Wilhelm", "Dornbrunn")
WIFE = ("Katharina", "Kienholz")
MOTHER = ("Elisabeth", "Winteraue")
FATHER = ("Johann", "Winteraue")

#: The document that states the SHIFTED cell (one cell only) and the document
#: that states the complete, complementary parent pair.
_SHIFT_DOC = "https://example.invalid/parent_cell_shift_shifted.txt"
_PAIR_DOC = "https://example.invalid/parent_cell_shift_pair.txt"

_REATTRIBUTED_NOTE_FRAGMENT = "re-attributed from another document"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _evidence(url: str) -> Evidence:
    return Evidence(
        document_url=url,
        search_name="",
        category="",
        snippet_text="fixture",
        pattern_name="synthetic",
    )


def _person(graph: PersonGraph, name: tuple[str, str], birth_year: str | None = None):
    given, surname = name
    person = graph.get_or_create_person(given, surname, VARIANTS, 1)
    if birth_year:
        graph.merge_person_attrs(person.id, birth_year=birth_year)
    return person


def _state_cell(graph: PersonGraph, person, sex: str, url: str) -> None:
    """Record one labelled CELL role for ``person`` as that document states
    it -- exactly what a ``father:`` / ``mother:`` row or a register column
    does through the crawl (sex is a statement-backed field, so the claim and
    its document survive even when a later claim wins the merge)."""
    graph.merge_person_attrs(
        person.id,
        sex=sex,
        fact_sources={"sex": FactSource(url, "fixture row", note="")},
    )


def _link_parent(graph: PersonGraph, parent, child, url: str = _PAIR_DOC) -> None:
    graph.add_relationship(Relationship(
        type="parent-child",
        person_a=parent.id,
        person_b=child.id,
        confidence=0.9,
        evidence=_evidence(url),
    ))


def _marry(graph: PersonGraph, first, second) -> None:
    graph.add_relationship(Relationship(
        type="spouse",
        person_a=first.id,
        person_b=second.id,
        confidence=0.9,
        evidence=_evidence(_PAIR_DOC),
    ))


def _family_slots(graph: PersonGraph, child_id: str) -> tuple[str | None, str | None]:
    """The child's exported ``(father, mother)`` person ids -- the HUSB/WIFE
    slots ``families()`` derives from the parents' recorded sex, which is
    what the CSV's father/mother columns and GEDCOM's HUSB/WIFE print."""
    for family in graph.families(min_confidence=0.0):
        if child_id in family.child_ids:
            return family.husb_id, family.wife_id
    raise AssertionError(f"no family group for child {child_id}")


def _build(graph: PersonGraph, *, shift_sex: str, pair_sex: str):
    """One child with a complete pair recorded, where the shifted document
    labels ONE parent name with the wrong cell role.

    ``shift_sex`` is the role the shifted document states for the first
    parent; ``pair_sex`` the role the complete-pair document states for it.
    """
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    shifted_parent = _person(graph, MOTHER, "1842")
    co_parent = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    # The shifted document names only the one cell (that is what makes it a
    # shifted row), and the complete-pair document states the pair.
    _state_cell(graph, shifted_parent, shift_sex, _SHIFT_DOC)
    _state_cell(graph, shifted_parent, pair_sex, _PAIR_DOC)
    _state_cell(graph, co_parent, "F" if pair_sex == "M" else "M", _PAIR_DOC)
    _link_parent(graph, shifted_parent, child)
    _link_parent(graph, co_parent, child, _SHIFT_DOC if shift_sex else _PAIR_DOC)
    return {
        "child": child,
        "wife": wife,
        "shifted_parent": shifted_parent,
        "co_parent": co_parent,
    }


def _reattribution_changes(changes) -> list:
    return [change for change in changes if change.action == "reattribute-parent"]


# ---------------------------------------------------------------------------
# The slice demo: a shifted name moves to its correct cell
# ---------------------------------------------------------------------------


def test_mother_in_father_cell_is_re_attributed_to_the_mother_cell():
    """The demo: the father column names the mother, so she exports as the
    mother and the record's real father takes the father slot."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="M", pair_sex="F")

    graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert nodes["shifted_parent"].sex == "F"
    husb_id, wife_id = _family_slots(graph, nodes["child"].id)
    assert wife_id == nodes["shifted_parent"].id, "the mother must sit in the wife slot"
    assert husb_id == nodes["co_parent"].id, "the father must sit in the husband slot"


def test_father_in_mother_cell_is_re_attributed_to_the_father_cell():
    """The mirror shape: the mother column names the father."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="F", pair_sex="M")

    graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert nodes["shifted_parent"].sex == "M"
    husb_id, wife_id = _family_slots(graph, nodes["child"].id)
    assert husb_id == nodes["shifted_parent"].id
    assert wife_id == nodes["co_parent"].id


def test_re_attribution_records_one_name_free_change_with_a_review_note():
    """One ledger row, ids and years only, and one INV-03 note on the
    corrected person -- both statements stay in the store."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="M", pair_sex="F")

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    reattributed = _reattribution_changes(changes)
    assert len(reattributed) == 1
    change = reattributed[0]
    assert change.reason == "shifted-parent-cell"
    assert change.person_id == nodes["shifted_parent"].id
    assert change.related_ids[0] == nodes["child"].id
    # Name-free: the ledger payload carries ids and stated years only.
    assert not any(
        token in change.reason for token in ("Elisabeth", "Johann", "Winteraue")
    )
    assert any(
        _REATTRIBUTED_NOTE_FRAGMENT in note
        for note in nodes["shifted_parent"].notes
    )
    # Nothing is lost: both cell claims stay in the statement store.
    stated = sorted(
        statement.value
        for statement in nodes["shifted_parent"].statements_for("sex")
    )
    assert stated == ["F", "M"]


def test_re_attribution_adds_no_edge_and_drops_no_person():
    """The repair changes a cell role only: the parent set and the person
    count are exactly what the sources resolved."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="M", pair_sex="F")
    people_before = {person.id for person in graph.people()}
    parents_before = set(graph.parents_of(nodes["child"].id))
    edges_before = len(list(graph.relationships()))

    graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert {person.id for person in graph.people()} == people_before
    assert set(graph.parents_of(nodes["child"].id)) == parents_before
    assert len(list(graph.relationships())) == edges_before


def test_re_attribution_is_idempotent():
    """A second reconcile finds the corroborated value already winning."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="M", pair_sex="F")
    graph.reconcile_family_consistency(VARIANTS, _LOG)

    second = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(second) == []
    husb_id, wife_id = _family_slots(graph, nodes["child"].id)
    assert (husb_id, wife_id) == (nodes["co_parent"].id, nodes["shifted_parent"].id)


# ---------------------------------------------------------------------------
# Negative surface: nothing is guessed, nothing genuinely different moves
# ---------------------------------------------------------------------------


def test_genuinely_different_parent_name_never_moves():
    """A parent name the record never pairs complementarily stays put.

    The child's parents are recorded as a same-sex pair by the only document
    that states both (two ``father:`` cells), so no complete complementary
    couple exists and the shifted-looking name is not re-attributed.
    """
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    first = _person(graph, MOTHER, "1842")
    second = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    _state_cell(graph, first, "M", _SHIFT_DOC)
    _state_cell(graph, second, "M", _PAIR_DOC)
    _link_parent(graph, first, child)
    _link_parent(graph, second, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert first.sex == "M"


def test_two_records_stating_opposite_complete_pairs_are_left_ambiguous():
    """Both cell roles corroborated: the records disagree about the couple,
    so there is no source testimony to re-attribute from."""
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    first = _person(graph, MOTHER, "1842")
    second = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    # Document one states (first=M, second=F); document two states the
    # opposite complete pair.
    _state_cell(graph, first, "M", _SHIFT_DOC)
    _state_cell(graph, second, "F", _SHIFT_DOC)
    _state_cell(graph, first, "F", _PAIR_DOC)
    _state_cell(graph, second, "M", _PAIR_DOC)
    _link_parent(graph, first, child)
    _link_parent(graph, second, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert first.sex == "M"


def test_one_document_stating_both_cell_roles_corroborates_neither():
    """A document naming the same parent name in both cells cannot say which
    cell is right, so it is not evidence for either."""
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    first = _person(graph, MOTHER, "1842")
    second = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    _state_cell(graph, first, "M", _SHIFT_DOC)
    _state_cell(graph, first, "F", _SHIFT_DOC)
    _state_cell(graph, second, "M", _SHIFT_DOC)
    _link_parent(graph, first, child)
    _link_parent(graph, second, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert first.sex == "M"


def test_parent_with_a_single_stated_cell_is_not_a_shift():
    """One stated cell role is not a contradiction: there is nothing to
    re-attribute."""
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    first = _person(graph, MOTHER, "1842")
    second = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    _state_cell(graph, first, "M", _SHIFT_DOC)
    _state_cell(graph, second, "M", _PAIR_DOC)
    _link_parent(graph, first, child)
    _link_parent(graph, second, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert first.sex == "M"


def test_child_with_only_one_recorded_parent_is_not_a_shift():
    """A one-parent family has no opposite cell to be consistent with -- that
    shape belongs to the missing-parent pass (sub-pass 5b)."""
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    parent = _person(graph, MOTHER, "1842")
    _marry(graph, child, wife)
    _state_cell(graph, parent, "M", _SHIFT_DOC)
    _state_cell(graph, parent, "F", _PAIR_DOC)
    _link_parent(graph, parent, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert parent.sex == "M"


def test_unsexed_co_parent_corroborates_nothing():
    """A co-parent with no stated cell role cannot make the pair complete, so
    the shifted reading is left alone rather than guessed."""
    graph = PersonGraph()
    child = _person(graph, SUBJECT, "1867")
    wife = _person(graph, WIFE, "1870")
    first = _person(graph, MOTHER, "1842")
    second = _person(graph, FATHER, "1840")
    _marry(graph, child, wife)
    _state_cell(graph, first, "M", _SHIFT_DOC)
    _state_cell(graph, first, "F", _PAIR_DOC)
    _link_parent(graph, first, child)
    _link_parent(graph, second, child)

    changes = graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert _reattribution_changes(changes) == []
    assert first.sex == "M"


def test_rollback_switch_keeps_the_wrong_cell():
    """``--no-parent-cell-reattribution`` restores the pre-S02 slotting."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex="M", pair_sex="F")

    changes = graph.reconcile_family_consistency(
        VARIANTS, _LOG, reattribute_shifted_parent_cells=False,
    )

    assert _reattribution_changes(changes) == []
    assert nodes["shifted_parent"].sex == "M"
    husb_id, _wife_id = _family_slots(graph, nodes["child"].id)
    assert husb_id == nodes["shifted_parent"].id


@pytest.mark.parametrize(
    ("shift_sex", "pair_sex", "expected_sex"),
    [("M", "F", "F"), ("F", "M", "M")],
)
def test_both_shift_directions_resolve_with_the_corroborated_cell(
    shift_sex: str, pair_sex: str, expected_sex: str,
):
    """The two measured directions, parametrized so neither can silently
    become a no-op."""
    graph = PersonGraph()
    nodes = _build(graph, shift_sex=shift_sex, pair_sex=pair_sex)

    graph.reconcile_family_consistency(VARIANTS, _LOG)

    assert nodes["shifted_parent"].sex == expected_sex


# ---------------------------------------------------------------------------
# Crawl-level end-to-end: the shift as ``crawl.run_crawl`` resolves it
# ---------------------------------------------------------------------------
#
# Everything above builds the graph by hand.  This half runs the real
# orchestrator over synthetic family-group-sheet documents and reads the
# artifacts a reviewer opens: the people CSV's father/mother columns and
# GEDCOM's HUSB/WIFE slots.  A family sheet's ``father:``/``mother:`` rows
# name the HUSBAND's (or wife's) parents -- the crawl links them to the
# couple's side by the father row's surname (exact match only, INV-02), so
# the subject below must carry the same surname as the parent rows for the
# edges to exist at all.  The shifted document labels exactly ONE parent
# cell (that is what a shifted row looks like: the mother's married name in
# the father column, the mother row absent), and the second document states
# the complete pair.

#: Shared head: the subject ``Wilhelm Winteraue`` as the block's husband, so
#: the ``father:``/``mother:`` rows are HIS parents.
_SHEET_HEAD = (
    "husband:  Winteraue    Wilhelm     1867 Sarata\n"
    "wife:     Kienholz     Katharina   1870 Sarata\n"
    "children: Winteraue    Emma        1895 Sarata\n"
)

#: The mother's name in the FATHER cell; no mother row (the shifted shape).
_SHIFTED_MOTHER_IN_FATHER = _SHEET_HEAD + (
    "father:   Winteraue    Elisabeth   1842 Sarata\n"
)
#: The father's name in the MOTHER cell; no father row.
_SHIFTED_FATHER_IN_MOTHER = _SHEET_HEAD + (
    "mother:   Winteraue    Johann      1840 Sarata\n"
)
#: The document stating the complete, complementary pair -- the testimony
#: the reconciliation gates on.
_COMPLETE_PAIR = _SHEET_HEAD + (
    "father:   Winteraue    Johann      1840 Sarata\n"
    "mother:   Winteraue    Elisabeth   1842 Sarata\n"
)
#: Two documents stating OPPOSITE complete pairs: both cell roles are
#: corroborated, so the records disagree about the couple and nothing moves.
_OPPOSITE_PAIR = _SHEET_HEAD + (
    "father:   Winteraue    Elisabeth   1842 Sarata\n"
    "mother:   Winteraue    Johann      1840 Sarata\n"
)
#: A genuinely different mother beside the shifted-looking father cell: the
#: father cell names Elisabeth, the complete pair names Johann + Marta, so
#: Elisabeth's cell has no complementary co-parent statement behind it and
#: she must stay where the source put her.
_DIFFERENT_PARENT_A = _SHEET_HEAD + (
    "father:   Winteraue    Elisabeth   1842 Sarata\n"
)
_DIFFERENT_PARENT_B = _SHEET_HEAD + (
    "father:   Winteraue    Johann      1840 Sarata\n"
    "mother:   Kienholz     Marta       1844 Sarata\n"
)

_URL_A = "https://example.invalid/parent_cell_crawl_a.txt"
_URL_B = "https://example.invalid/parent_cell_crawl_b.txt"

_CRAWL_LOG = logging.getLogger("test_parent_cell_shift_crawl")
_CRAWL_COUPLE = ("Wilhelm", "Winteraue")
_SAME_SEX_FAMILY_NOTE_FRAGMENT = "same recorded sex"


class _LedgerCapture(logging.Handler):
    """Collect the pass's name-free DEBUG ``[family-consistency]`` lines."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if "[family-consistency]" in message:
            self.lines.append(message)


def _run_crawl(
    monkeypatch,
    documents: list[tuple[str, str]],
    *,
    output_dir: Path,
    reattribute: bool = True,
) -> tuple[PersonGraph, list[str]]:
    """Run the real orchestrator over ``documents`` (URL, text) for the
    subject couple; return the finished graph and the pass's ledger lines.

    ``output_dir`` is mandatory: ``run_crawl`` always writes its tier
    histogram, so every call must redirect that write into the test's tmp
    dir instead of the gitignored ``odessa_results/``."""
    hits = [SearchHit(document_url=url, snippet=text) for url, text in documents]
    by_url = dict(documents)

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits,
        state=None,
    ):
        if (given, surname) == _CRAWL_COUPLE:
            return list(hits)
        return []

    def fake_fetch_document(session, url, logger):
        return by_url.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_CRAWL_COUPLE[0],
        surname=_CRAWL_COUPLE[1],
        # One category, shallow depth: these documents are the subject's own
        # hits, and every discovered relative searches to no hits.
        max_tree_search_depth=1,
        max_generations=2,
        max_requests=50,
        contact="test@example.invalid",
        use_cache=False,
        cache_dir=None,
        output_dir=output_dir,
        # Keep the test side-effect free: the kinship export writes files.
        kinship_graph=False,
        reattribute_shifted_parent_cells=reattribute,
    )

    capture = _LedgerCapture()
    previous_level = _CRAWL_LOG.level
    _CRAWL_LOG.addHandler(capture)
    _CRAWL_LOG.setLevel(logging.DEBUG)
    try:
        graph = crawl.run_crawl(config, _CRAWL_LOG)
    finally:
        _CRAWL_LOG.removeHandler(capture)
        _CRAWL_LOG.setLevel(previous_level)
    return graph, capture.lines


def _crawl_person(graph: PersonGraph, given: str):
    matches = [p for p in graph.people() if p.primary_given == given]
    assert len(matches) == 1, (
        f"expected exactly one {given}, got {[p.display_name() for p in matches]}"
    )
    return matches[0]


def _csv_person_row(graph: PersonGraph, tmp_path: Path, given: str, surname: str) -> dict:
    """The exported people-CSV row for one person -- the artifact a reviewer
    reads.  ``father``/``mother`` come from ``graph.families()``, i.e. from
    each parent's recorded sex (D-14)."""
    path = tmp_path / "people.csv"
    _write_people_csv(graph, path, 0.0)
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["given_name"] == given and row["surname"] == surname:
                return row
    raise AssertionError(f"no CSV row for {given} {surname}")


def _gedcom_family_parents(path: Path, child_name: str) -> tuple[str | None, str | None]:
    """The ``(HUSB, WIFE)`` names on the FAM where ``child_name`` is a CHIL
    -- GEDCOM's own slots, read back through a real parser.

    GEDCOM's NAME value carries the surname in slashes (``Wilhelm
    /Winteraue/``); the parser splits it into a ``(given, surname)`` tuple,
    so names are compared as a plain space-joined full name."""
    def tidy(text: str) -> str:
        return " ".join(text.replace("/", " ").split())

    def full_name(element) -> str:
        parts = element.get_name()
        if isinstance(parts, str):
            return tidy(parts)
        return tidy(" ".join(str(part) for part in parts))

    parser = Parser()
    parser.parse_file(str(path), strict=False)
    root = parser.get_root_child_elements()
    names = {
        element.get_pointer(): full_name(element)
        for element in root
        if element.get_tag() == "INDI"
    }
    wanted = tidy(child_name)
    for family in root:
        if family.get_tag() != "FAM":
            continue
        children = [
            child.get_value()
            for child in family.get_child_elements()
            if child.get_tag() == "CHIL"
        ]
        if not any(names.get(child) == wanted for child in children):
            continue
        husbands = [
            names.get(child.get_value())
            for child in family.get_child_elements()
            if child.get_tag() == "HUSB"
        ]
        wives = [
            names.get(child.get_value())
            for child in family.get_child_elements()
            if child.get_tag() == "WIFE"
        ]
        return (husbands[0] if husbands else None, wives[0] if wives else None)
    raise AssertionError(f"no GEDCOM FAM records {child_name} as a child")


def _reattribute_ledger(lines: list[str]) -> list[str]:
    return [line for line in lines if "action=reattribute-parent" in line]


# ---------------------------------------------------------------------------
# The slice demo through the shipped path
# ---------------------------------------------------------------------------


def test_crawl_re_attributes_mother_in_father_cell_in_the_exports(monkeypatch, tmp_path):
    """The demo end to end: the father cell names the mother, and both the
    CSV's father/mother columns and GEDCOM's HUSB/WIFE slots export her as
    the mother."""
    graph, _ledger = _run_crawl(
        monkeypatch,
        [(_URL_A, _SHIFTED_MOTHER_IN_FATHER), (_URL_B, _COMPLETE_PAIR)],
        output_dir=tmp_path / "out",
    )
    mother = _crawl_person(graph, "Elisabeth")
    father = _crawl_person(graph, "Johann")
    child = _crawl_person(graph, "Wilhelm")

    assert mother.sex == "F"
    assert father.sex == "M"

    row = _csv_person_row(graph, tmp_path, "Wilhelm", "Winteraue")
    assert row["father"] == father.display_name()
    assert row["mother"] == mother.display_name()
    # The INV-03 review note lands on the corrected person -- where a
    # reviewer reading the CSV looks for the flag on HER row.
    mother_row = _csv_person_row(graph, tmp_path, "Elisabeth", "Winteraue")
    assert _REATTRIBUTED_NOTE_FRAGMENT in mother_row["notes"]

    gedcom_path = tmp_path / "family.ged"
    write_gedcom(graph, gedcom_path, min_confidence_for_structural_fam=0.0)
    husb, wife = _gedcom_family_parents(gedcom_path, child.display_name())
    assert husb == father.display_name()
    assert wife == mother.display_name()


def test_crawl_re_attributes_father_in_mother_cell_in_the_exports(monkeypatch, tmp_path):
    """The mirror shape: the mother cell names the father.

    Without the re-attribution both recorded parents are exported with the
    same sex, and ``families()`` falls back to the person-id tiebreak plus a
    "same recorded sex" review note.  With it, the father's recorded sex is
    ``M`` and the family carries no such note -- the difference the CSV/GEDCOM
    slots cannot show on their own because the tiebreak happens to agree.
    """
    graph, _ledger = _run_crawl(
        monkeypatch,
        [(_URL_A, _SHIFTED_FATHER_IN_MOTHER), (_URL_B, _COMPLETE_PAIR)],
        output_dir=tmp_path / "out",
    )
    father = _crawl_person(graph, "Johann")
    mother = _crawl_person(graph, "Elisabeth")
    child = _crawl_person(graph, "Wilhelm")

    assert father.sex == "M"
    assert mother.sex == "F"

    family = next(
        fam for fam in graph.families(min_confidence=0.0) if child.id in fam.child_ids
    )
    assert not any(_SAME_SEX_FAMILY_NOTE_FRAGMENT in note for note in family.notes)
    assert family.husb_id == father.id
    assert family.wife_id == mother.id

    father_row = _csv_person_row(graph, tmp_path, "Johann", "Winteraue")
    assert _REATTRIBUTED_NOTE_FRAGMENT in father_row["notes"]


def test_crawl_ledger_entry_is_name_free_and_keeps_both_cell_claims(
    monkeypatch, tmp_path,
):
    """One name-free ledger line, ids and stated years only; the INV-03
    review note lands on the corrected person and both cell claims stay in
    the statement store."""
    graph, ledger = _run_crawl(
        monkeypatch,
        [(_URL_A, _SHIFTED_MOTHER_IN_FATHER), (_URL_B, _COMPLETE_PAIR)],
        output_dir=tmp_path / "out",
    )
    mother = _crawl_person(graph, "Elisabeth")

    rows = _reattribute_ledger(ledger)
    assert len(rows) == 1
    assert "reason=shifted-parent-cell" in rows[0]
    assert f"person={mother.id}" in rows[0]
    for name in ("Elisabeth", "Johann", "Winteraue"):
        assert name not in rows[0]
    assert any(_REATTRIBUTED_NOTE_FRAGMENT in note for note in mother.notes)
    stated = sorted(statement.value for statement in mother.statements_for("sex"))
    assert stated == ["F", "M"]


def test_crawl_parent_cell_shift_export_is_document_order_independent(
    monkeypatch, tmp_path,
):
    """The same two documents must export the same HUSB/WIFE slots in
    either arrival order.

    The shifted cell is repaired from the document that states the complete
    pair, not decided by which document the crawl happened to read first.
    This is the regression the post-crawl same-sex withhold exists to keep:
    a check at edge-add time saw only the first document's cell role, so it
    rejected the true parent and left the export order-dependent."""
    observed = []
    for label, documents in (
        ("shifted-first", [(_URL_A, _SHIFTED_MOTHER_IN_FATHER), (_URL_B, _COMPLETE_PAIR)]),
        ("complete-first", [(_URL_B, _COMPLETE_PAIR), (_URL_A, _SHIFTED_MOTHER_IN_FATHER)]),
    ):
        out_dir = tmp_path / label
        out_dir.mkdir()
        graph, _ledger = _run_crawl(
            monkeypatch, documents, output_dir=out_dir / "crawl",
        )
        mother = _crawl_person(graph, "Elisabeth")
        father = _crawl_person(graph, "Johann")
        row = _csv_person_row(graph, out_dir, "Wilhelm", "Winteraue")
        observed.append(
            (mother.sex, father.sex, row["father"], row["mother"])
        )

    expected = ("F", "M", "Johann Winteraue", "Elisabeth Winteraue")
    assert observed == [expected, expected], (
        "the exported parent slots changed with document arrival order: "
        f"{observed}"
    )


def test_crawl_rollback_keeps_the_shifted_cell_in_the_export(monkeypatch, tmp_path):
    """``--no-parent-cell-reattribution`` leaves the exported father slot
    holding the mother's name, exactly as the crawl recorded it."""
    graph, ledger = _run_crawl(
        monkeypatch,
        [(_URL_A, _SHIFTED_MOTHER_IN_FATHER), (_URL_B, _COMPLETE_PAIR)],
        output_dir=tmp_path / "out",
        reattribute=False,
    )
    mother = _crawl_person(graph, "Elisabeth")
    child = _crawl_person(graph, "Wilhelm")

    assert _reattribute_ledger(ledger) == []
    assert mother.sex == "M"
    row = _csv_person_row(graph, tmp_path, "Wilhelm", "Winteraue")
    assert row["father"] == mother.display_name()
    assert row["mother"] == _crawl_person(graph, "Johann").display_name()
    assert _REATTRIBUTED_NOTE_FRAGMENT not in row["notes"]


# ---------------------------------------------------------------------------
# Negative surface through the shipped path
# ---------------------------------------------------------------------------


def test_crawl_genuinely_different_parent_name_stays_put(monkeypatch, tmp_path):
    """A father cell naming Elisabeth beside a complete pair naming Johann and
    Marta: Elisabeth has no complementary co-parent statement behind HER
    cell, so the pass re-attributes nothing and flips no recorded sex.

    The third parent is routed by the parent-pair identity splitter
    (M067/S03) into its own identity before this pass runs -- which is
    exactly why this pass must stay silent rather than try to reconcile
    two names the record never placed face to face.
    """
    graph, ledger = _run_crawl(
        monkeypatch,
        [(_URL_A, _DIFFERENT_PARENT_A), (_URL_B, _DIFFERENT_PARENT_B)],
        output_dir=tmp_path / "out",
    )
    elisabeth = _crawl_person(graph, "Elisabeth")
    marta = _crawl_person(graph, "Marta")
    johann = _crawl_person(graph, "Johann")

    assert _reattribute_ledger(ledger) == []
    assert elisabeth.sex == "M"
    assert marta.sex == "F"
    assert johann.sex == "M"
    assert not any(
        _REATTRIBUTED_NOTE_FRAGMENT in note
        for person in graph.people()
        for note in person.notes
    )
    assert _csv_person_row(graph, tmp_path, "Elisabeth", "Winteraue")["sex"] == "M"


def test_crawl_opposite_complete_pairs_are_left_ambiguous(monkeypatch, tmp_path):
    """Two records stating opposite complete pairs corroborate BOTH cell
    roles for each parent: there is no source testimony to re-attribute
    from, so the pass records nothing and loses no claim."""
    graph, ledger = _run_crawl(
        monkeypatch,
        [(_URL_A, _COMPLETE_PAIR), (_URL_B, _OPPOSITE_PAIR)],
        output_dir=tmp_path / "out",
    )
    father = _crawl_person(graph, "Johann")
    mother = _crawl_person(graph, "Elisabeth")

    assert _reattribute_ledger(ledger) == []
    # Whichever document arrived first still owns the slot; nothing moved.
    assert (father.sex, mother.sex) == ("M", "F")
    assert father.notes == []
    assert mother.notes == []
    assert sorted(s.value for s in father.statements_for("sex")) == ["F", "M"]
    assert sorted(s.value for s in mother.statements_for("sex")) == ["F", "M"]
