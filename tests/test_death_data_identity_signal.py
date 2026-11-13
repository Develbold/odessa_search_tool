"""Death-data identity split signal (M032/S01/T01).

The fused-spouse defect: a same-named infant's death year leaks onto the
adult (husband) identity, and sanity.check_marriage then rejects the
adult's real later marriage. The birth-data-only conflict check cannot
split them because the infant's own stated birth year sits inside
CONFLICTING_YEAR_GAP_THRESHOLD=18 of the adult's -- the ONLY signal that
they are two people is the death-before-birth impossibility (an infant
who died in 1890 cannot be a man born in 1907).

These unit tests pin the resolve_identity_suffix change: death data
participates as a split signal, so a fact whose death year precedes the
default identity's birth year (or whose birth year postdates the
default's recorded death year) splits instead of fusing -- while a death
year that neither precedes the default's birth nor conflicts with an
already-recorded death keeps routing to the default (the ordinary hot
path, unchanged).

M050/S03 adds one more death signal on top of M032: when neither
identity states a birth year (the death event is the only dated anchor),
different death years are two identities (R099, the P240/P249 shape).
That reversal of the M047/S03 note-only policy is pinned here for the
birth-less identity and in tests/test_identity_death_event_split.py for
the full matrix; a birth-anchored identity still gets the note, never a
split (tests/test_identity_death_only_split.py).

Every name is drawn from the committed synthetic pool (INV-05) --
"August Quellenfeld" is this defect's synthetic stand-in, the same pool
test_identity_split_rejoin.py uses.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool import sanity
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Person, SearchHit
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()


def _quellenfeld_graph() -> tuple[PersonGraph, Person]:
    """A graph holding only the default "August Quellenfeld", no facts
    merged yet -- each test merges the vital data its scenario needs."""
    graph = PersonGraph()
    default = graph.get_or_create_person("August", "Quellenfeld", VARIANTS, 0)
    return graph, default


def _resolve(
    graph: PersonGraph,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
) -> str | None:
    """The crawl's fact-consumption entry point (odessa_tool/crawl.py's
    person_facts loop) with death data threaded through."""
    return graph.resolve_identity_suffix(
        "August", "Quellenfeld", VARIANTS,
        birth_year, birth_place, death_year, death_place,
    )


def _mention(
    graph: PersonGraph,
    birth_year: str | None = None,
    birth_place: str | None = None,
    death_year: str | None = None,
    death_place: str | None = None,
) -> Person:
    """Resolve the suffix, mint-or-reuse the node, and merge the fact's own
    vital data -- mirrors the person_facts loop exactly."""
    suffix = _resolve(graph, birth_year, birth_place, death_year, death_place)
    person = graph.get_or_create_person("August", "Quellenfeld", VARIANTS, 1, identity_suffix=suffix)
    graph.merge_person_attrs(
        person.id,
        birth_year=birth_year, birth_place=birth_place,
        death_year=death_year, death_place=death_place,
    )
    return person


def _same_named(graph: PersonGraph) -> list[Person]:
    return [
        p for p in graph.people()
        if p.primary_given == "August" and p.primary_surname == "Quellenfeld"
    ]


# -- (a) death-before-birth split: the fact states a death year that
# precedes the default identity's birth year, so they are two people even
# though the fact's own stated birth data sits inside the 18y threshold.


def test_death_before_birth_splits_and_keeps_death_off_the_default():
    graph, default = _quellenfeld_graph()
    graph.merge_person_attrs(default.id, birth_year="1 Jan 1907", birth_place="Arzis")

    # The infant: born 1889 (17y from the adult, inside the 18y threshold so
    # birth data alone does NOT split), died 1890 (before the adult's 1907
    # birth -- the physical impossibility that is the whole signal).
    suffix = _resolve(graph, birth_year="1 Jan 1889", death_year="1890")
    assert suffix == "1889", suffix
    infant = graph.get_or_create_person(
        "August", "Quellenfeld", VARIANTS, 1, identity_suffix=suffix,
    )
    graph.merge_person_attrs(infant.id, birth_year="1 Jan 1889", death_year="1890")

    assert infant.id != default.id
    assert len(_same_named(graph)) == 2
    # The death lands on the infant, never the default.
    assert infant.death_year == "1890"
    assert infant.birth_year == "1 Jan 1889"
    assert default.death_year is None and default.death_place is None
    assert default.birth_year == "1 Jan 1907"


# -- (b) reverse death-before-birth: the default already carries a death
# year that precedes the fact's birth year.


def test_reverse_death_before_birth_splits():
    graph, default = _quellenfeld_graph()
    # The default is the infant: died 1890, no birth data of its own.
    graph.merge_person_attrs(default.id, death_year="1890")

    suffix = _resolve(graph, birth_year="1 Jan 1907")
    assert suffix == "1907", suffix
    adult = graph.get_or_create_person(
        "August", "Quellenfeld", VARIANTS, 1, identity_suffix=suffix,
    )
    graph.merge_person_attrs(adult.id, birth_year="1 Jan 1907")

    assert adult.id != default.id
    assert len(_same_named(graph)) == 2
    assert adult.birth_year == "1 Jan 1907"
    assert adult.death_year is None
    assert default.death_year == "1890"


# -- (c) a death year that conflicts with the default's recorded death
# year: on a birth-less identity that IS a split signal (M050/S03, R099);
# on a birth-anchored identity it stays the ordinary merge-conflict note
# (the existing test_review_replay lifespan fixture pins that side, see
# tests/test_identity_death_event_split.py).


def test_death_year_conflict_on_a_birth_less_identity_splits():
    """M050/S03 (R099): a birth-less identity's only dated anchor is its
    death event, so a different death year is a different person -- the
    P240/P249 shape. (A birth-anchored identity keeps the M047/S03
    note-only policy: tests/test_identity_death_only_split.py.)"""
    graph, default = _quellenfeld_graph()
    graph.merge_person_attrs(default.id, death_year="1900")

    suffix = _resolve(graph, death_year="1950")
    assert suffix == "1950", suffix
    other = _mention(graph, death_year="1950")
    assert other.id != default.id
    assert default.death_year == "1900"
    assert other.death_year == "1950"
    assert len(_same_named(graph)) == 2
    assert any(n.startswith("Identity kept distinct") for n in other.notes)


# -- (d) a death-only fact (no birth data at all) that death-before-birth
# conflicts returns a death-data suffix, not None.


def test_death_only_fact_death_before_birth_returns_a_death_suffix():
    graph, default = _quellenfeld_graph()
    graph.merge_person_attrs(default.id, birth_year="1 Jan 1907")

    suffix = _resolve(graph, death_year="1890")
    assert suffix == "1890", suffix
    infant = graph.get_or_create_person(
        "August", "Quellenfeld", VARIANTS, 1, identity_suffix=suffix,
    )
    graph.merge_person_attrs(infant.id, death_year="1890")

    assert infant.id != default.id
    assert infant.death_year == "1890"
    assert infant.birth_year is None
    assert default.death_year is None


# -- (e) no-regression guards: a death year that neither precedes the
# default's birth nor conflicts with a recorded death routes to the
# default (the ordinary hot path).


def test_consistent_death_year_routes_to_the_default():
    graph, default = _quellenfeld_graph()
    graph.merge_person_attrs(default.id, birth_year="1 Jan 1907")

    # A death year AFTER the default's birth is physically consistent.
    assert _resolve(graph, death_year="1980") is None
    assert len(_same_named(graph)) == 1


def test_within_threshold_death_year_conflict_does_not_split():
    graph, default = _quellenfeld_graph()
    graph.merge_person_attrs(default.id, birth_year="1 Jan 1907", death_year="1980")

    # One year off the recorded death is source noise, not a second person.
    assert _resolve(graph, death_year="1981") is None
    assert len(_same_named(graph)) == 1
    assert default.death_year == "1980"


def test_unparseable_death_data_never_splits():
    # A death value from which no year can be read (the _death_precedes_birth
    # strictness: both sides must parse) is not evidence of anything, so it
    # routes to the default -- never a death-before-birth split on garbage.
    graph, default = _quellenfeld_graph()
    graph.merge_person_attrs(default.id, birth_year="1 Jan 1907")

    assert _resolve(graph, death_year="unknown") is None
    assert _resolve(graph, death_place="Arzis") is None
    assert len(_same_named(graph)) == 1


def test_death_year_equal_to_birth_year_does_not_split():
    # Same-year death/birth is ordinary source noise, not an impossibility
    # (_death_precedes_birth uses strict death < birth, never death <= birth).
    graph, default = _quellenfeld_graph()
    graph.merge_person_attrs(default.id, birth_year="1 Jan 1907")

    assert _resolve(graph, death_year="1907") is None
    assert len(_same_named(graph)) == 1


# ----------------------------------------------------------------------
# Crawl-level: the Sterbweiderich-no-children defect (extraction-merge split).
# A single document holds two family sheets: the adult Sterbweiderich as the
# husband of one sheet, and a same-named infant Sterbweiderich (b. 1914, d.
# 1914) as a child in the adult's brother's sheet. The extraction merge
# used to fuse them first-wins (the adult's birth + the infant's death),
# poisoning the adult so check_marriage/check_parent_child rejected his
# wife and children. Now the conflicting birth data (1894 vs 1914, a 20y
# gap beyond the 18y threshold) splits them at extraction time.
# ----------------------------------------------------------------------

FRIEDSterbweideRICH_DOC = (
    # Sheet A: the adult Sterbweiderich is the husband, married 1918 (a year
    # AFTER the infant's 1914 death, so a leaked death would refuse it),
    # with five children all born after 1918.
    "husband:   Weber           Sterbweiderich        8 Jan 1894 Sterbweideenstal\n"
    "wife:      Mueller         Maria            3 Jun 1894 Sterbweideenstal  m. 12 Apr 1918 in Sterbweideenstal\n"
    "children:                  Hulda            29 Oct 1919\n"
    "                           Alma              3 Jun 1921\n"
    "                           Otto              1 Jan 1923\n"
    "                           Emma              1 Jan 1925\n"
    "                           Karl              1 Jan 1927\n"
    "\n"
    # Sheet B: the infant Sterbweiderich is a child in his uncle Jakob's sheet.
    "husband:   Weber           Jakob            27 Jul 1889 Sterbweideenstal\n"
    "wife:      Woltdammmann        Wilhelmine       22 Jul 1891 Woltkuhley\n"
    "children:                  Sterbweiderich        1 May 1914             d. 4 May 1914\n"
)
FRIEDSterbweideRICH_URL = "https://example.invalid/weber-Sterbweiderich.txt"

# The death-before-birth case (T01's resolve_identity_suffix signal): two
# same-named sons in TWO documents. The adult (b. 1907, married 1928) and
# the infant (b. 1889, d. 1890) sit only 18 years apart in birth -- inside
# CONFLICTING_YEAR_GAP_THRESHOLD, so birth data alone does NOT split them
# -- but the infant's death year (1890) precedes the adult's birth (1907),
# the physical impossibility that IS the split signal. Two documents are
# essential: a single document would let extraction's same-document merge
# fuse them first-wins before resolve_identity_suffix ever sees two facts.
# The infant's row deliberately states NO birth place: a matching birth
# place would positively agree with the adult's and gate the
# death-before-birth signal off as a same-person lifespan error instead of
# a split (the design's own predicate, not a test convenience).
_DEATH_BEFORE_BIRTH_ADULT_DOC = (
    "husband:   Weber           Sterbweiderich        1 Jan 1907 Arzis\n"
    "wife:      Mueller         Maria            1 Jan 1910 Arzis  m. 3 Jun 1928 in Arzis\n"
)
_DEATH_BEFORE_BIRTH_INFANT_DOC = (
    "husband:   Weber           Jakob            1 Jan 1860 Arzis\n"
    "wife:      Woltdammmann        Wilhelmine       1 Jan 1862 Arzis\n"
    "children:                  Sterbweiderich        1 Jan 1889             d. 1890 in Arzis\n"
)
_DEATH_BEFORE_BIRTH_ADULT_URL = "https://example.invalid/weber-adult.txt"
_DEATH_BEFORE_BIRTH_INFANT_URL = "https://example.invalid/weber-infant.txt"

_DOCS = {
    FRIEDSterbweideRICH_URL: FRIEDSterbweideRICH_DOC,
    _DEATH_BEFORE_BIRTH_ADULT_URL: _DEATH_BEFORE_BIRTH_ADULT_DOC,
    _DEATH_BEFORE_BIRTH_INFANT_URL: _DEATH_BEFORE_BIRTH_INFANT_DOC,
}


def _fake_discover_form(session, logger):
    return {}


def _make_search(hits_by_name):
    def fake_search_all_categories(session, fc, given, surname, logger, vf, mh, state=None):
        return list(hits_by_name.get((given, surname), []))
    return fake_search_all_categories


def _fake_fetch(session, url, logger):
    return _DOCS.get(url, "")


def _patch(monkeypatch, hits_by_name):
    monkeypatch.setattr(crawl, "discover_form", _fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", _make_search(hits_by_name))
    monkeypatch.setattr(crawl, "fetch_document", _fake_fetch)


def _config(given, surname):
    return CrawlConfig(
        given_name=given, surname=surname,
        max_tree_search_depth=2, max_requests=100,
        contact="test@example.invalid", use_cache=False, cache_dir=None,
    )


def _identities(graph, given, surname):
    """{canonical suffix: person id} under one canonical name key."""
    key = (given.lower(), surname.lower())
    return {
        suffix: person_id
        for (g, s, suffix), person_id in graph._identity_index.items()
        if (g, s) == key
    }


def _split_identity(graph, ids):
    """The non-default identity under a name; None when there is none."""
    for suffix, person_id in ids.items():
        if suffix is not None:
            return suffix, person_id
    return None, None


def _spouse_ids(graph, person_id):
    ids = set()
    for rel in graph.relationships():
        if rel.type == "spouse" and person_id in (rel.person_a, rel.person_b):
            ids |= {rel.person_a, rel.person_b}
    ids.discard(person_id)
    return ids


def _parent_child_edges(graph):
    return {
        (r.person_a, r.person_b)
        for r in graph.relationships()
        if r.type == "parent-child"
    }


def test_Sterbweiderich_children_attach_and_infant_stays_distinct(monkeypatch):
    _patch(monkeypatch, {
        ("Sterbweiderich", "Weber"): [SearchHit(document_url=FRIEDSterbweideRICH_URL, snippet="")],
    })
    graph = crawl.run_crawl(
        _config("Sterbweiderich", "Weber"),
        logging.getLogger("test_death_data_identity_signal"),
    )
    ids = _identities(graph, "Sterbweiderich", "weber")
    assert None in ids and len(ids) == 2, ids
    adult = graph._people[ids[None]]
    _suffix, infant_id = _split_identity(graph, ids)
    infant = graph._people[infant_id]

    # The infant's death no longer leaks onto the adult.
    assert adult.birth_year == "8 Jan 1894"
    assert adult.death_year is None and adult.death_place is None
    assert infant.birth_year == "1 May 1914"
    assert infant.death_year == "4 May 1914"

    # The adult's 1918 marriage is recorded and passes check_marriage.
    # Pre-fix the leaked death (4 May 1914) refused the marriage year 1918
    # ("marriage year 1918 is after Sterbweiderich Weber's death year 1914").
    wife = next(p for p in graph.people() if p.primary_surname == "Mueller")
    assert wife.id in _spouse_ids(graph, adult.id), "the adult's marriage was not recorded"
    assert sanity.check_marriage(adult, wife, "12 Apr 1918") is None

    # All five children link to the adult (no 'parent died N years before
    # child's birth' rejection from the leaked 1914 death).
    child_names = {"Hulda", "Alma", "Otto", "Emma", "Karl"}
    children = [
        p for p in graph.people()
        if p.primary_given in child_names and p.primary_surname == "Weber"
    ]
    assert len(children) == 5, [(p.id, p.primary_given, p.birth_year) for p in children]
    edges = _parent_child_edges(graph)
    for child in children:
        assert (adult.id, child.id) in edges, child.display_name()


def test_death_before_birth_marriage_survives(monkeypatch):
    _patch(monkeypatch, {
        ("Sterbweiderich", "Weber"): [
            SearchHit(document_url=_DEATH_BEFORE_BIRTH_ADULT_URL, snippet=""),
            SearchHit(document_url=_DEATH_BEFORE_BIRTH_INFANT_URL, snippet=""),
        ],
    })
    graph = crawl.run_crawl(
        _config("Sterbweiderich", "Weber"),
        logging.getLogger("test_death_data_identity_signal"),
    )
    ids = _identities(graph, "Sterbweiderich", "weber")
    assert None in ids and len(ids) == 2, ids
    adult = graph._people[ids[None]]
    _suffix, infant_id = _split_identity(graph, ids)
    infant = graph._people[infant_id]

    # The infant's death (1890) lands on the infant, never the adult.
    assert adult.birth_year == "1 Jan 1907"
    assert adult.death_year is None and adult.death_place is None
    assert infant.death_year == "1890"

    # The adult's 1928 marriage survives check_marriage: the infant's 1890
    # death no longer fuses onto the adult (b. 1907), so there is no
    # "marriage year 1928 is after ... death year 1890" refusal.
    wife = next(p for p in graph.people() if p.primary_surname == "Mueller")
    assert wife.id in _spouse_ids(graph, adult.id), "the adult's marriage was not recorded"
    assert sanity.check_marriage(adult, wife, "3 Jun 1928") is None
