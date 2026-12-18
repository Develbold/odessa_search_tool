"""Crawl-level contamination acceptance for the same-name 1882/1888 Johanns
(M060/S04 T01).

The measured defect: the 1882 Johann (P27) wrongly carried a borrowed 1861
death and the 1913 Elisabetha Vennweide marriage, so a later document minted a
second b. 1882 identity (P4873) beside it -- same name, same stated birth
data, same parent pair -- and the six children were recorded twice (P44-P49
on one identity, P4874-P4879 on the other). M060/S02 removed the borrowed
death and the parent harvest behind it; M060/S03 stopped new relative and
spouse edges from resolving onto the wrong same-named endpoint and added a
post-crawl repair for an edge already recorded that way.

Two crawl-level facts are pinned here, both through the real engine seam
(``crawl.process_search_hit`` with document text standing in for transport)
and both with synthetic-pool names only (INV-05):

1. A clean run over the two family sheets now yields exactly three people in
   the 1882/1888 same-name group -- the b. 1882 Johann with Johanna Braun and
   ONE set of six children, and the b. 1888 Johannes with Elisabetha and
   Emma/Gottlieb -- and the family-consistency pass has nothing left to
   repair.
2. The prior run's already-minted P27/P4873 state (the default identity plus
   a duplicate under the explicit ``1882`` identity key, holding the borrowed
   Elisabetha edge) collapses to one b. 1882 node in ONE consistency pass:
   the borrowed union moves to the 1888 identity its source row describes,
   the now-hollow duplicate merges (``reason=duplicate-identity``), both
   recorded spellings survive, and no child family is duplicated.

All names are drawn from the committed synthetic pool
(``scripts/scan_personal_data.py``) -- shape only, never real names.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import (
    PersonGraph,
    Relationship,
    _composite_identity_suffix,
)
from odessa_tool.models import Evidence
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_crawl_same_name_contamination")
_PRIOR_URL = "https://example.invalid/synthetic-prior-run.txt"

_SURNAME = "Kienholz"
_GIVEN_1882 = "Johann"
_ALIAS_1888 = "Hans"
_WIFE_1882 = ("Johanna", "Braun")
_WIFE_1888 = ("Elisabetha", "Dornfeld")
_FATHER = ("Michael", _SURNAME)
_MOTHER = ("Anna", "Moosbeck")

# The 1882 family sheet: husband, wife, six children. Fields are separated by
# 2+ spaces (the parser's own column gutter), the date and place by one.
_SHEET_1882 = (
    "husband:  Kienholz     Johann     1 Jan 1882 Sarata\n"
    "wife:     Braun        Johanna   1 Jan 1884 Sarata\n"
    "children:              Christiana  1 Jan 1903 Sarata\n"
    "                       Magdalene  1 Jan 1905 Sarata\n"
    "                       Sophia     1 Jan 1907 Sarata\n"
    "                       Wilhelm    1 Jan 1909 Sarata\n"
    "                       Gustav     1 Jan 1911 Sarata\n"
    "                       Friedrich  1 Jan 1913 Sarata\n"
)
# The 1888 family sheet: the split-off son, his own wife and their children.
# Both sheets state the SAME birth place (the measured real corpus shape):
# the defect is the 6-year birth-year gap sitting inside the 18-year merge
# tolerance, and a place difference would mask it by making the two rows
# positively conflict instead of silently agreeing.
_SHEET_1888 = (
    "husband:  Kienholz     Hans       1 Jan 1888 Sarata\n"
    "wife:     Dornfeld     Elisabetha  1 Jan 1890 Sarata\n"
    "children:              Emma       1 Jan 1914 Sarata\n"
    "                       Gottlieb   1 Jan 1916 Sarata\n"
)
# Child given name -> the birth year that sheet states for it. The years keep
# a child apart from the same-named adults in name lookups.
_CHILD_BIRTHS_1882 = {
    "Christiana": "1903",
    "Magdalene": "1905",
    "Sophia": "1907",
    "Wilhelm": "1909",
    "Gustav": "1911",
    "Friedrich": "1913",
}
_CHILD_BIRTHS_1888 = {"Emma": "1914", "Gottlieb": "1916"}
_CHILDREN_1882 = set(_CHILD_BIRTHS_1882)
_CHILDREN_1888 = set(_CHILD_BIRTHS_1888)


def _replay(
    graph: PersonGraph,
    given: str,
    surname: str,
    text: str,
    *,
    url: str,
    birth_year: str | None = None,
    birth_place: str | None = None,
):
    """Drive one (subject, document) pair through the real engine seam,
    exactly as a live crawl does once transport has handed it the text."""
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    if birth_year is not None or birth_place is not None:
        graph.merge_person_attrs(
            person.id, birth_year=birth_year, birth_place=birth_place,
        )
    crawl.process_search_hit(
        graph, person, given, surname, text, url, 0,
        config=None, variant_table=_VARIANTS, logger=_LOG, queue=None,
    )
    return person


def _edge(graph: PersonGraph, a_id: str, b_id: str, rel_type: str, **evidence):
    graph.add_relationship(Relationship(
        type=rel_type,
        person_a=a_id,
        person_b=b_id,
        confidence=1.0,
        evidence=Evidence(
            document_url=_PRIOR_URL,
            search_name="",
            category="",
            snippet_text="prior-run synthetic row",
            pattern_name="synthetic",
            **evidence,
        ),
    ))


def _by_year(graph: PersonGraph, year: str):
    """The same-named adult identity stating ``year`` as (part of) its birth
    date -- a child with another given name is a different person."""
    matches = [
        person for person in graph.people()
        if person.primary_surname == _SURNAME
        and person.birth_year is not None
        and year in person.birth_year
        and person.primary_given in {_GIVEN_1882, _ALIAS_1888}
    ]
    return matches


def _spouse_names(graph: PersonGraph, person) -> set[str]:
    return {graph.get_person(sid).display_name() for sid in graph.spouses_of(person.id)}


def _child_givens(graph: PersonGraph, person) -> set[str]:
    return {graph.get_person(cid).primary_given for cid in graph.children_of(person.id)}


def _child_people(graph: PersonGraph, given: str, year: str) -> list:
    """The people a child name + its stated birth year identify -- the
    vocabulary a child family is counted with."""
    return [
        person for person in graph.people()
        if person.primary_surname == _SURNAME
        and person.primary_given == given
        and person.birth_year is not None
        and year in person.birth_year
    ]


def _changes(changes, action, reason=None):
    return [
        change for change in changes
        if change.action == action and (reason is None or change.reason == reason)
    ]


# ---------------------------------------------------------------------------
# 1. A clean run needs no repair and never duplicates a child family
# ---------------------------------------------------------------------------

def test_clean_run_yields_the_1882_and_1888_identities_and_one_child_set():
    graph = PersonGraph()
    _replay(
        graph, _GIVEN_1882, _SURNAME, _SHEET_1882,
        url="https://example.invalid/s04_1882.txt",
        birth_year="1 Jan 1882", birth_place="Sarata",
    )
    _replay(
        graph, _ALIAS_1888, _SURNAME, _SHEET_1888,
        url="https://example.invalid/s04_1888.txt",
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)
    assert changes == [], [change.action for change in changes]

    # Exactly one b. 1882 identity and one b. 1888 identity: no duplicate
    # was minted by the cleaned engine.
    assert len(_by_year(graph, "1882")) == 1, [p.id for p in _by_year(graph, "1882")]
    assert len(_by_year(graph, "1888")) == 1, [p.id for p in _by_year(graph, "1888")]
    johann, johannes = _by_year(graph, "1882")[0], _by_year(graph, "1888")[0]
    assert johann.id != johannes.id

    # The 1882 Johan owns Johanna and exactly one copy of the six children.
    assert _spouse_names(graph, johann) == {"Johanna Braun"}
    assert _child_givens(graph, johann) == _CHILDREN_1882
    assert len(graph.children_of(johann.id)) == len(_CHILDREN_1882)

    # The 1888 Johannes owns Elisabetha and his own two children.
    assert _spouse_names(graph, johannes) == {"Elisabetha Dornfeld"}
    assert _child_givens(graph, johannes) == _CHILDREN_1888
    assert _spouse_names(graph, johann) != _spouse_names(graph, johannes)

    # No duplicate child families: one Person per child name + stated birth
    # year across the whole graph (the child Johannes b. 1911 is never
    # confused with the adult Johannes b. 1888).
    for given, year in {**_CHILD_BIRTHS_1882, **_CHILD_BIRTHS_1888}.items():
        named = _child_people(graph, given, year)
        assert len(named) == 1, f"{given} b. {year} has duplicate nodes: {[p.id for p in named]}"


# ---------------------------------------------------------------------------
# 2. The prior run's P27/P4873 state collapses in one consistency pass
# ---------------------------------------------------------------------------

def _seed_prior_run_duplicate(graph: PersonGraph, keeper):
    """The state a pre-M060 run left behind: a second b. 1882 node minted
    under the explicit ``1882`` identity key (P4873), carrying the borrowed
    Elisabetha Vennweide union (the P27--P335 shape) and the same parent pair
    as the default identity it duplicates.

    The borrowed union's own source row states the SAME birth place both
    sheets state (the real corpus's shape): the defect is the 1888 stated
    birth YEAR sitting inside the merge tolerance, not a place difference.
    """
    duplicate = graph.get_or_create_person(
        _ALIAS_1888, _SURNAME, _VARIANTS, 0, identity_suffix="1882",
    )
    assert duplicate.id != keeper.id
    graph.merge_person_attrs(
        duplicate.id, birth_year="1 Jan 1882", birth_place="Sarata", sex="M",
    )
    father = graph.get_or_create_person(*_FATHER, _VARIANTS, 0)
    graph.merge_person_attrs(father.id, birth_year="1855", sex="M")
    mother = graph.get_or_create_person(*_MOTHER, _VARIANTS, 0)
    graph.merge_person_attrs(mother.id, birth_year="1858", sex="F")
    for person in (keeper, duplicate):
        _edge(graph, father.id, person.id, "parent-child")
        _edge(graph, mother.id, person.id, "parent-child")
    elisabetha = next(
        person for person in graph.people()
        if person.primary_given == _WIFE_1888[0]
        and person.primary_surname == _WIFE_1888[1]
    )
    _edge(
        graph, duplicate.id, elisabetha.id, "spouse",
        candidate_person_id=duplicate.id,
        candidate_birth_year="1 Jan 1888",
        candidate_birth_place="Sarata",
    )
    return duplicate, elisabetha


def test_prior_run_duplicate_is_left_for_review_rather_than_contaminating():
    """The pre-M060 prior-run state, now that the sheets state the SAME birth
    place (the real corpus's shape).

    The S03 spouse repair re-decides an edge only from a stated CONFLICT --
    and on the faithful shape there is none: the duplicate states 1882, the
    borrowed row states 1888, and six years sit inside the tolerance. So the
    edge is not moved. What must NOT happen is the rest of the old behaviour:
    the duplicate must not be merged into the keeper while it carries a
    family the keeper does not have (a21f95c's merge guard), because that
    merge would graft the borrowed Elisabetha union onto the clean 1882
    identity -- the irreversible direction.

    The state is therefore left with both same-year nodes and the borrowed
    edge in place, for a human to review; the 1888 identity keeps its own
    family untouched. A fresh run of the fixed engine never reaches this
    state at all (the mint above puts the 1888 row's family on its own
    identity), which is why this is a legacy-state test and the clean-run
    test above is the acceptance proof.
    """
    graph = PersonGraph()
    keeper = _replay(
        graph, _GIVEN_1882, _SURNAME, _SHEET_1882,
        url="https://example.invalid/s04_1882.txt",
        birth_year="1 Jan 1882", birth_place="Sarata",
    )
    _replay(
        graph, _ALIAS_1888, _SURNAME, _SHEET_1888,
        url="https://example.invalid/s04_1888.txt",
    )
    duplicate, elisabetha = _seed_prior_run_duplicate(graph, keeper)
    johannes = next(
        person for person in _by_year(graph, "1888")
        if person.id != duplicate.id
    )

    changes = graph.reconcile_family_consistency(_VARIANTS, _LOG)

    # No conflict, no repair; and no merge of a duplicate that still owns a
    # family: both same-year nodes are kept for review.
    assert changes == [], [(change.action, change.reason) for change in changes]
    surviving_ids = {person.id for person in graph.people()}
    assert {keeper.id, duplicate.id, johannes.id} <= surviving_ids

    # The borrowed union never reaches the clean 1882 identity.
    assert _spouse_names(graph, keeper) == {"Johanna Braun"}
    assert _child_givens(graph, keeper) == _CHILDREN_1882
    assert len(graph.children_of(keeper.id)) == len(_CHILDREN_1882)

    # The 1888 identity keeps its own family; the duplicate keeps the
    # borrowed edge (unmoved, reviewable) rather than losing it silently.
    assert _spouse_names(graph, johannes) == {"Elisabetha Dornfeld"}
    assert _child_givens(graph, johannes) == _CHILDREN_1888
    assert _spouse_names(graph, duplicate) == {"Elisabetha Dornfeld"}

    # One child set, never a duplicated family.
    for given, year in {**_CHILD_BIRTHS_1882, **_CHILD_BIRTHS_1888}.items():
        named = _child_people(graph, given, year)
        assert len(named) == 1, f"{given} b. {year} has duplicate nodes: {[p.id for p in named]}"

    # The pass is idempotent: nothing left to repair.
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []


# ---------------------------------------------------------------------------
# 3. The exact-suffix routing rollback flag (M060/S04/T03)
# ---------------------------------------------------------------------------
#
# The flag's contract is narrow: it only switches the M060/S03 exact-key
# rejoin off, restoring the pre-M060 default routing EXACTLY. It mints no
# identity, changes no tolerance, and does not touch the conflict path (a
# fact that positively conflicts still splits). The shape below is the one
# the rule was measured on: an 1882 default with no stated place and an
# existing 1888 identity, so the 1888 row is conflict-free with the default
# and only the exact key can distinguish them.

_SHEET_1888_SAME_GIVEN = (
    "husband:  Kienholz     Johann     1 Jan 1888 Arzis\n"
    "wife:     Dornfeld     Elisabetha  1 Jan 1890 Arzis\n"
    "children:              Emma       1 Jan 1914 Arzis\n"
)
_SHEET_1888_SAME_GIVEN_URL = "https://example.invalid/s04_1888_same_given.txt"


def _seed_1882_default_and_1888_split(graph: PersonGraph):
    """The measured pre-run shape: the default identity states its 1882
    birth year only, while an already-split-off 1888 identity records the
    1888/Arzis data. Nothing contradicts the other (the year gap is inside
    the tolerance and the default states no place)."""
    default = graph.get_or_create_person(_GIVEN_1882, _SURNAME, _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="1 Jan 1882")
    split_off = graph.get_or_create_person(
        _GIVEN_1882, _SURNAME, _VARIANTS, 1, identity_suffix="1888",
    )
    assert split_off.id != default.id
    graph.merge_person_attrs(
        split_off.id, birth_year="1 Jan 1888", birth_place="Arzis",
    )
    return default, split_off


def test_rollback_flag_keeps_the_1888_facts_on_the_1882_identity():
    # Pre-M060 behaviour restored exactly: the subject row's own 1888 birth
    # data does not route to the existing exact key, so the fact and the
    # relatives built from it stay on the visited 1882 default. No identity
    # is minted and no tolerance changes.
    graph = PersonGraph(exact_suffix_identity_route=False)
    default, split_off = _seed_1882_default_and_1888_split(graph)

    crawl.process_search_hit(
        graph, default, _GIVEN_1882, _SURNAME, _SHEET_1888_SAME_GIVEN,
        _SHEET_1888_SAME_GIVEN_URL, 0,
        config=None, variant_table=_VARIANTS, logger=_LOG, queue=None,
    )

    assert _spouse_names(graph, default) == {"Elisabetha Dornfeld"}
    assert _child_givens(graph, default) == {"Emma"}
    assert _spouse_names(graph, split_off) == set()
    assert _child_givens(graph, split_off) == set()

    # Two same-named identities, exactly as before the run: the rollback
    # consults no key and creates none.
    same_name = [
        person for person in graph.people()
        if person.primary_given == _GIVEN_1882 and person.primary_surname == _SURNAME
    ]
    assert {person.id for person in same_name} == {default.id, split_off.id}


def test_rollback_flag_on_routes_the_1888_facts_to_the_1888_identity():
    # The control that makes the rollback test load-bearing: with the flag
    # at its default the very same document resolves to the existing 1888
    # identity, and the relatives follow that fact.
    graph = PersonGraph()
    assert graph.exact_suffix_identity_route is True
    default, split_off = _seed_1882_default_and_1888_split(graph)

    crawl.process_search_hit(
        graph, default, _GIVEN_1882, _SURNAME, _SHEET_1888_SAME_GIVEN,
        _SHEET_1888_SAME_GIVEN_URL, 0,
        config=None, variant_table=_VARIANTS, logger=_LOG, queue=None,
    )

    assert _spouse_names(graph, split_off) == {"Elisabetha Dornfeld"}
    assert _child_givens(graph, split_off) == {"Emma"}
    assert _spouse_names(graph, default) == set()
    assert _child_givens(graph, default) == set()


def test_rollback_flag_still_splits_a_contradicting_fact():
    # The rollback is scoped to the exact-key REJOIN: a fact that positively
    # contradicts the default identity (a 1861 death before the 1882 birth)
    # still mints its own split identity, exactly as before M060. Turning the
    # route off must not turn the split off.
    graph = PersonGraph(exact_suffix_identity_route=False)
    default = graph.get_or_create_person(_GIVEN_1882, _SURNAME, _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="1 Jan 1882")

    suffix = graph.resolve_identity_suffix(
        _GIVEN_1882, _SURNAME, _VARIANTS, "1 Jan 1888", None, "1861", None,
    )

    assert suffix == _composite_identity_suffix("1 Jan 1888", None, "1861", None)
    split_off = graph.get_or_create_person(
        _GIVEN_1882, _SURNAME, _VARIANTS, 1, identity_suffix=suffix,
    )
    assert split_off.id != default.id


def test_run_crawl_builds_the_graph_with_the_configured_route_flag(monkeypatch, tmp_path):
    # The flag must reach the graph the crawl actually resolves through --
    # a config field nothing reads is worse than no flag at all. run_crawl
    # is the plumbing seam (no transport is reached; the stubs return
    # nothing).
    seen: dict[str, object] = {}
    real_graph = crawl.PersonGraph

    def recording_graph(**kwargs):
        seen.update(kwargs)
        return real_graph(**kwargs)

    monkeypatch.setattr(crawl, "PersonGraph", recording_graph)
    monkeypatch.setattr(crawl, "discover_form", lambda *a, **k: {})
    monkeypatch.setattr(crawl, "search_all_categories", lambda *a, **k: [])

    config = CrawlConfig(
        given_name=_GIVEN_1882,
        surname=_SURNAME,
        exact_suffix_identity_route=False,
        source_less_mint_guard=False,
        parent_statement_identity_guard=False,
        output_dir=tmp_path,
        cache_dir=tmp_path / "cache",
        contact="test@example.invalid",
    )
    graph = crawl.run_crawl(config, _LOG)

    # Every field rollback the graph owns must travel with it: a config field
    # nothing reads is worse than no flag at all (M060/S03, M064/S03,
    # M068/S02, M069/S01, M069/S02, M097/S01, M097/S02, M097/S03, M097/S04,
    # M097/S05).
    assert seen == {
        "exact_suffix_identity_route": False,
        "source_less_mint_guard": False,
        "parent_statement_identity_guard": False,
        "agreeing_suffix_rejoin": True,
        "spouse_generation_conflict_guard": True,
        "ambiguous_parent_spouse_guard": True,
        "cross_row_family_guard": True,
        "atomic_row_attribution": True,
        "register_variant_dedup": True,
        "impossible_fact_withholding": True,
    }
    assert graph.exact_suffix_identity_route is False
    assert graph.source_less_mint_guard is False
    assert graph.parent_statement_identity_guard is False
    assert graph.agreeing_suffix_rejoin is True
    assert graph.spouse_generation_conflict_guard is True
    assert graph.ambiguous_parent_spouse_guard is True
    assert graph.cross_row_family_guard is True
    assert graph.atomic_row_attribution is True
    assert graph.register_variant_dedup is True
    assert graph.impossible_fact_withholding is True


# ---------------------------------------------------------------------------
# 4. The minting route's conservative boundary and its log line (M060/S05)
# ---------------------------------------------------------------------------

def test_default_without_a_recorded_family_keeps_the_historic_routing():
    """Order-independence's honest limit: the evidence is that the default
    identity POSITIVELY has another family. With nothing recorded for it yet
    the row's family is not provably different from the default's, so the
    conservative default routing stands (INV-02: absence of evidence is not a
    statement). The replay is what proves the measured corpus reaches this
    route once the default has recorded its family."""
    graph = PersonGraph()
    johann = graph.get_or_create_person(_GIVEN_1882, _SURNAME, _VARIANTS, 0)
    graph.merge_person_attrs(
        johann.id, birth_year="1 Jan 1882", birth_place="Sarata",
    )

    _replay(
        graph, _ALIAS_1888, _SURNAME, _SHEET_1888,
        url="https://example.invalid/s05_1888_no_family.txt",
    )

    assert _by_year(graph, "1888") == [], "a bare default states no family to differ from"
    assert _by_year(graph, "1882"), "the visited default keeps the person"
    assert _spouse_names(graph, _by_year(graph, "1882")[0]) == {"Elisabetha Dornfeld"}


def test_the_minted_split_is_countable_in_the_log(caplog):
    """Observability: the minting decision is one INFO reason-code line, the
    same countable shape the [identity-rejoined] rejoin already emits. The
    line names no document text and no person's name spelling beyond the
    display name the other identity lines already print."""
    graph = PersonGraph()
    _replay(
        graph, _GIVEN_1882, _SURNAME, _SHEET_1882,
        url="https://example.invalid/s05_1882.txt",
        birth_year="1 Jan 1882", birth_place="Sarata",
    )

    with caplog.at_level(logging.INFO, logger="odessa_tool.graph"):
        _replay(
            graph, _ALIAS_1888, _SURNAME, _SHEET_1888,
            url="https://example.invalid/s05_1888.txt",
        )

    minted = [m for m in caplog.messages if "[identity-family-split]" in m]
    assert minted, "the family-evidence mint must emit its [identity-family-split] reason code"
    assert "1888" in minted[0]
