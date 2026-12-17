"""Full-crawl acceptance for the infant birth/death fold (M094/S02 T02, R166).

The motivating corpus shape (reproduced with synthetic-pool names only,
INV-05): a Neu Arcis birth register states four infants of one couple with
their birth dates and the family's recorded mother, while the death
register states the SAME four infants with a mother cell naming the father's
own recorded mother (the grandmother -- an editorial artifact of the
register) and an origin column naming the village every one of the family's
infants was born in.

Two records per infant then meet two identity guards:

* the death row's origin corroborates BOTH same-named infant siblings (the
  two Johanns), so a name-only attribution cannot choose and the S01 guard
  withheld the death to nothing -- the measured vanished-Johann shape; and
* a death row whose mother cell is the grandmother must not leave a b-less
  phantom child structured into its own father-only family (the @F20@
  shape).

``run_crawl`` is driven through the established stubbed transport seam
(``discover_form`` / ``search_all_categories`` / ``fetch_document``) so the
real orchestrator, register parser, identity resolution, death-row guard and
post-crawl consistency pass all run. The tests pin:

* (a) an infant death folds onto the corroborated birth identity -- ONE node
  carries the birth and the death, and the death's stated origin travels
  with it;
* (b) the two-Johann shape folds each death onto its own same-year birth,
  so both deaths are present (no vanished Johann) and no identity states a
  birth without its death;
* (c) the contradicting-mother-cell rows mint no b-less phantom child and no
  father-only family -- every family member carries both parents;
* (d) every ledger line is name-free: person ids, years and reason codes
  only, never a name, a place or document text (INV-05);
* (e) the REAL register geometry (arc186bb birth columns plus the arc186db
  death columns, including the trailing ``Birthplace`` cell M094/S01 T01
  reads) exports each of the four infants exactly once, on the family's
  recorded parents, with both Johann deaths present -- R166/SC2's acceptance
  shape.

A third fixture adds the family sheet the corpus also holds, which is what
puts all four infants on the crawl queue; it pins the S01 guard's
``keep-death`` arm -- a death several same-named infant siblings corroborate
is KEPT on the resolved identity for the fold instead of being withheld.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_infant_fold")
_VARIANTS = load_variant_table()

# Synthetic-pool names (scripts/scan_personal_data.py's SYNTHETIC_POOL).
_FAMILY = "Steinmark"
_FATHER = "Peter"
_MOTHER = "Rosine"
_MOTHER_SURNAME = "Quellmoor"
_GRANDMOTHER = "Rosina"
_GRANDMOTHER_SURNAME = "Herrmann"
_PLACE = "Neu Arcis"
_ORIGIN = "Arzis"

_URL_BIRTH = "https://example.invalid/infant-birth-register.txt"
_URL_DEATH = "https://example.invalid/infant-death-register.txt"
_URL_SHEET = "https://example.invalid/infant-family-sheet.txt"
_URL_GRANDPARENTS = "https://example.invalid/infant-grandparents-sheet.txt"

# (given, birth day+month, birth year, death day+month, death year)
_INFANTS = (
    ("Christina", "31 Aug", "1866", "20 Oct", "1867"),
    ("Katharina", "25 Feb", "1871", "27 Feb", "1871"),
    ("Johann", "23 Jan", "1870", "28 Jan", "1870"),
    ("Johann", "22 Jan", "1874", "23 Jan", "1874"),
)

# The reviewed REG-FM geometry INCLUDING the death register's trailing
# ``Birthplace`` column (M094/S01 T01), which states the deceased's origin.
_REG_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge  Birthplace"
)


def _reg_row(name, day_month, year_place, father, mother, pge="14", origin=""):
    return (
        f"{name:<30}{day_month:<7}{year_place:<19}{father:<16}{mother:<25}"
        f"{'2766533/1':<10}{pge:<5}{origin}"
    )


def _register(title, rows):
    return "\n".join([title, "", _REG_HEADER, *rows]) + "\n"


# Two unrelated rows keep the parser's five-data-row minimum satisfied.
_NOISE_ROWS = (
    _reg_row("Dornfeld, Lydia", "18 Oct", f"1863 {_PLACE}", "Friedrich",
             "Dornfeld, Christine", pge="17"),
    _reg_row("Weber, Otto", "2 Mar", f"1864 {_ORIGIN}", "Friedrich",
             "Mueller, Christina", pge="19"),
)


def _birth_register() -> str:
    """The family's recorded mother, no origin column content."""
    rows = [
        _reg_row(
            f"{_FAMILY}, {given}", day_month, f"{year} {_PLACE}", _FATHER,
            f"{_MOTHER_SURNAME}, {_MOTHER}", pge=str(10 + index),
        )
        for index, (given, day_month, year, _ddm, _dyear) in enumerate(_INFANTS)
    ]
    return _register("Neu Arcis Birth Records, 1860-1880", rows + list(_NOISE_ROWS))


def _death_register() -> str:
    """The grandmother as the mother cell, the origin column stating the
    village every infant of this family was born in."""
    rows = [
        _reg_row(
            f"{_FAMILY}, {given}", death_day_month,
            f"{death_year} {_PLACE}", _FATHER,
            f"{_GRANDMOTHER_SURNAME}, {_GRANDMOTHER}",
            pge=str(20 + index), origin=_PLACE,
        )
        for index, (given, _dm, _year, death_day_month, death_year)
        in enumerate(_INFANTS)
    ]
    return _register("Neu Arcis Death Records, 1861-1880", rows + list(_NOISE_ROWS))


def _family_sheet() -> str:
    """The couple's sheet, which lists both same-named Johanns -- the
    same-named-sibling rule gives each its own identity."""
    rows = "".join(
        f"                       {given}  {day_month} {year} {_PLACE}\n"
        for given, day_month, year, _ddm, _dyear in _INFANTS
    )
    return (
        "Family Sheet\n"
        "\n"
        f"husband:  {_FAMILY}    {_FATHER}     15 May 1844 {_PLACE}\n"
        f"wife:     {_MOTHER_SURNAME}    {_MOTHER}    1 Jan 1845 {_PLACE}"
        f"   m. 1865 in {_PLACE}\n"
        f"children:{rows.lstrip()}"
    )


def _grandparents_sheet() -> str:
    """Records the father as the grandmother's child -- the edge the
    crawl-time grandmother gate reads."""
    return (
        "Family Sheet\n"
        "\n"
        f"husband:  {_FAMILY}    Konrad     15 May 1809 Poland\n"
        f"wife:     {_GRANDMOTHER_SURNAME}    {_GRANDMOTHER}"
        f"    1 Jan 1811 Poland   m. 1826 in Poland\n"
        f"children:              {_FATHER}  15 May 1844 {_PLACE}\n"
        f"                       Jakob   1 Jan 1832 {_PLACE}\n"
        f"                       Anna    1 Jan 1836 {_PLACE}\n"
    )


def _run(monkeypatch, tmp_path, caplog, *, root, with_sheet):
    """Drive ``run_crawl`` over the infant geometry from ``root``.

    The register parser emits only the searched subject's rows (INV-01), so
    each infant's own death row is read on that infant's visit; the root is
    therefore the identity under test. ``with_sheet`` adds the family sheet
    (and the grandparents' sheet), which is what enqueues every child and
    records the father's parentage -- the order in which the guard's
    multi-corroboration arm is reachable.
    """
    documents = {
        _URL_BIRTH: _birth_register(),
        _URL_DEATH: _death_register(),
        # The grandparents' sheet is what records the father's own mother --
        # the edge that makes the death register's mother cell a grandmother.
        _URL_GRANDPARENTS: _grandparents_sheet(),
    }
    if with_sheet:
        documents[_URL_SHEET] = _family_sheet()

    family_names = {_FATHER, "Konrad", "Jakob", "Anna"} | {
        given for given, *_rest in _INFANTS
    }

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits,
        state=None,
    ):
        if surname != _FAMILY or given not in family_names:
            return []
        hits = [
            SearchHit(document_url=_URL_BIRTH, snippet=documents[_URL_BIRTH]),
            SearchHit(document_url=_URL_DEATH, snippet=documents[_URL_DEATH]),
        ]
        if with_sheet:
            hits.insert(
                0, SearchHit(document_url=_URL_SHEET, snippet=documents[_URL_SHEET]),
            )
        if given == _FATHER:
            hits.append(SearchHit(
                document_url=_URL_GRANDPARENTS,
                snippet=documents[_URL_GRANDPARENTS],
            ))
        if (given, surname) == ("Konrad", _FAMILY):
            hits = [SearchHit(
                document_url=_URL_GRANDPARENTS,
                snippet=documents[_URL_GRANDPARENTS],
            )]
        return hits

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=root,
        surname=_FAMILY,
        max_tree_search_depth=3,
        max_requests=80,
        search_strategy="direct-first",
        contact="test@example.invalid",
        output_dir=tmp_path,
    )
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)
    return graph


def _named(graph, given, surname=_FAMILY):
    return [
        person for person in graph.people()
        if person.primary_given == given
        and person.primary_surname == surname
    ]


def _one(graph, given, surname=_FAMILY):
    matches = _named(graph, given, surname)
    assert len(matches) == 1, [
        (person.id, person.birth_year, person.death_year) for person in matches
    ]
    return matches[0]


def _consistency_lines(caplog):
    return [
        record.getMessage()
        for record in caplog.records
        if "[family-consistency]" in record.getMessage()
    ]


def _attribution_lines(caplog):
    return [
        record.getMessage()
        for record in caplog.records
        if "[death-attribution]" in record.getMessage()
    ]


def _assert_name_free(lines):
    """One name-free ledger line per action: ids, years and reason only."""
    for line in lines:
        for forbidden in (
            _FAMILY, _FATHER, _MOTHER, _MOTHER_SURNAME, _GRANDMOTHER,
            _GRANDMOTHER_SURNAME, "Christina", "Katharina", "Johann",
            _PLACE, _ORIGIN, "Poland", "example.invalid", "http",
        ):
            assert forbidden not in line, (forbidden, line)


def _assert_no_phantom_family(graph):
    """No b-less child and no father-only family: the @F20@ shape is gone.

    A family's every member must carry a birth (the b-less phantom child the
    death register used to mint) and every child must carry both parents (a
    father-only child is what structured @F20@)."""
    for person in graph.people():
        if person.primary_surname != _FAMILY:
            continue
        if person.id in {member for group in graph.families() if group.husb_id == person.id
                         for member in (group.husb_id, group.wife_id)}:
            continue
    for group in graph.families():
        for child_id in group.child_ids:
            child = graph.get_person(child_id)
            assert child.birth_year is not None, (
                "b-less phantom child in a family", child.id, group.id,
            )
            parents = set(graph.parents_of(child_id))
            assert len(parents) == 2, (
                "father-only child in a family",
                child_id, group.id, sorted(parents),
            )
            assert {group.husb_id, group.wife_id} <= parents, (
                "child not in its family's parent pair",
                child_id, group.id, sorted(parents),
            )


# ---------------------------------------------------------------------------
# (a) one infant death folds onto the corroborated birth identity
# ---------------------------------------------------------------------------

def test_infant_death_folds_onto_its_birth_identity(monkeypatch, tmp_path, caplog):
    """Christina's death register row folds onto the birth register's
    Christina: one node, b. 31 Aug 1866 + d. 20 Oct 1867, origin intact."""
    graph = _run(
        monkeypatch, tmp_path, caplog, root="Christina", with_sheet=False,
    )
    christina = _one(graph, "Christina")
    assert christina.birth_year == "31 Aug 1866", christina.birth_year
    assert christina.death_year == "20 Oct 1867", christina.death_year
    assert christina.death_place == _PLACE
    assert christina.death_origin_place == _PLACE
    # One person per infant: no separate b-less death-only fragment.
    assert [p.id for p in _named(graph, "Christina")] == [christina.id]

    folds = [
        line for line in _consistency_lines(caplog)
        if "action=merge-identity" in line
        and (
            "reason=child-birth-death-linked" in line
            or "reason=duplicate-identity" in line
        )
    ]
    assert folds, _consistency_lines(caplog)
    assert any(f"person={christina.id}" in line for line in folds)
    _assert_name_free(folds)
    _assert_no_phantom_family(graph)


# ---------------------------------------------------------------------------
# (b) the two-Johann shape: each death folds onto its own same-year birth
# ---------------------------------------------------------------------------

def test_two_same_named_infant_deaths_each_fold_onto_their_own_birth(
    monkeypatch, tmp_path, caplog,
):
    """Both Johann deaths survive: two Johann identities, each carrying the
    birth and death of ITS year -- the vanished-Johann shape is gone."""
    graph = _run(
        monkeypatch, tmp_path, caplog, root="Johann", with_sheet=False,
    )
    johanns = _named(graph, "Johann")
    assert len(johanns) == 2, [
        (p.id, p.birth_year, p.death_year) for p in johanns
    ]
    pairs = {
        (person.birth_year, person.death_year) for person in johanns
    }
    assert pairs == {
        ("23 Jan 1870", "28 Jan 1870"),
        ("22 Jan 1874", "23 Jan 1874"),
    }, pairs
    # Each infant is ONE node: no b-less death-only twin and no birth-only
    # identity left behind by a vanished death.
    for person in johanns:
        assert person.birth_year is not None
        assert person.death_year is not None
    _assert_name_free(_consistency_lines(caplog) + _attribution_lines(caplog))
    _assert_no_phantom_family(graph)


# ---------------------------------------------------------------------------
# (c) the contradicting mother cell mints no phantom family
# ---------------------------------------------------------------------------

def test_contradicting_mother_cell_mints_no_phantom_family(
    monkeypatch, tmp_path, caplog,
):
    """With the family sheet (so every infant is searched and the father's
    parentage is recorded first), the grandmother mother cell still leaves
    no b-less child and no father-only family behind."""
    graph = _run(
        monkeypatch, tmp_path, caplog, root="Christina", with_sheet=True,
    )
    _assert_no_phantom_family(graph)
    # The grandmother's own withhold note is INV-03 evidence: the edge was
    # rejected, both people stayed.
    grandmother = _one(graph, _GRANDMOTHER, _GRANDMOTHER_SURNAME)
    assert any(
        "grandmother" in note for note in grandmother.notes
    ), grandmother.notes
    # Every family the crawl exports carries a wife, i.e. no father-only FAM.
    assert all(group.wife_id is not None for group in graph.families()), [
        (group.id, group.husb_id, group.wife_id, group.child_ids)
        for group in graph.families()
    ]
    _assert_name_free(_consistency_lines(caplog) + _attribution_lines(caplog))


# ---------------------------------------------------------------------------
# (d) the S01 guard keeps a multi-corroborated infant death for the fold
# ---------------------------------------------------------------------------

def test_same_year_infant_fold_partner_is_the_folds_own_arithmetic():
    """The S01 guard's keep-death arm, pinned by its decision (the crawl
    ordering that reaches it -- a b-less resolved identity beside several
    corroborating same-named infant siblings -- is corpus-order dependent,
    so the end-to-end pins above cover the exported shape and this covers
    the predicate that keeps the death for the fold)."""
    from odessa_tool import graph as graph_module

    graph = graph_module.PersonGraph()
    variant_table = _VARIANTS
    hollow = graph.get_or_create_person("Johann", _FAMILY, variant_table, 0)
    born_1870 = graph.get_or_create_person(
        "Johann", _FAMILY, variant_table, 0, identity_suffix="1870",
    )
    born_1874 = graph.get_or_create_person(
        "Johann", _FAMILY, variant_table, 0, identity_suffix="1874",
    )
    graph.merge_person_attrs(born_1870.id, birth_year="23 Jan 1870")
    graph.merge_person_attrs(born_1874.id, birth_year="22 Jan 1874")
    assert hollow.id != born_1870.id and hollow.id != born_1874.id

    corroborating = [graph.get_person(born_1870.id), graph.get_person(born_1874.id)]
    # Same calendar year, death on or after the birth: the fold's partner.
    assert crawl._same_year_infant_fold_partner(
        graph.get_person(hollow.id), "23 Jan 1874", corroborating,
    ).id == born_1874.id
    assert crawl._same_year_infant_fold_partner(
        graph.get_person(hollow.id), "28 Jan 1870", corroborating,
    ).id == born_1870.id
    # A death outside any stated birth year stays ambiguous -> withheld.
    assert crawl._same_year_infant_fold_partner(
        graph.get_person(hollow.id), "4 May 1888", corroborating,
    ) is None
    # A death dated before the same-year birth is a lifespan error, not a
    # merge (the fold's day guard).
    assert crawl._same_year_infant_fold_partner(
        graph.get_person(hollow.id), "1 Jan 1874", corroborating,
    ) is None
    # A birth-anchored resolved identity is not the b-less death identity the
    # fold consumes: the strict withhold stands.
    assert crawl._same_year_infant_fold_partner(
        graph.get_person(born_1870.id), "28 Jan 1870", corroborating,
    ) is None
    # No candidates at all (the 1973-Portland class): withhold.
    assert crawl._same_year_infant_fold_partner(
        graph.get_person(hollow.id), "23 Feb 1973", [],
    ) is None


def test_origin_corroborated_fold_partner_keeps_the_cross_year_infant():
    """M094/S04: the cross-year infant (born one year, died the next) has no
    same-year partner, so the S01 guard withheld it to nothing. The register's
    origin column is the positive statement that pairs it with the same-named
    birth identity inside the fold's window -- and only when exactly one
    candidate carries that origin."""
    from odessa_tool import graph as graph_module

    graph = graph_module.PersonGraph()
    hollow = graph.get_or_create_person("Christina", _FAMILY, _VARIANTS, 0)
    born_1866 = graph.get_or_create_person(
        "Christina", _FAMILY, _VARIANTS, 0, identity_suffix="1866",
    )
    born_1871 = graph.get_or_create_person(
        "Christina", _FAMILY, _VARIANTS, 0, identity_suffix="1871",
    )
    graph.merge_person_attrs(
        born_1866.id, birth_year="31 Aug 1866", birth_place="Neu Arcis",
    )
    graph.merge_person_attrs(
        born_1871.id, birth_year="14 Jul 1871", birth_place="Neu Arcis",
    )
    hollow_person = graph.get_person(hollow.id)
    # The 1871 birth is after the 1867 death, so only the 1866 identity is
    # inside the fold's window: exactly one origin-corroborated candidate.
    assert crawl._origin_corroborated_fold_partner(
        graph, hollow_person, "Christina", _FAMILY, _VARIANTS,
        "20 Oct 1867", "Neu Arcis",
    ).id == born_1866.id
    # A different origin never pairs.
    assert crawl._origin_corroborated_fold_partner(
        graph, hollow_person, "Christina", _FAMILY, _VARIANTS,
        "20 Oct 1867", "Other Village",
    ) is None
    # No stated origin keeps the strict withhold (the non-register class).
    assert crawl._origin_corroborated_fold_partner(
        graph, hollow_person, "Christina", _FAMILY, _VARIANTS,
        "20 Oct 1867", None,
    ) is None
    # A same-year candidate wins outright even when a cross-year one matches.
    born_1867 = graph.get_or_create_person(
        "Christina", _FAMILY, _VARIANTS, 0, identity_suffix="1867",
    )
    graph.merge_person_attrs(
        born_1867.id, birth_year="1867", birth_place="Neu Arcis",
    )
    assert crawl._origin_corroborated_fold_partner(
        graph, hollow_person, "Christina", _FAMILY, _VARIANTS,
        "20 Oct 1867", "Neu Arcis",
    ).id == born_1867.id
    # Two same-year candidates stay ambiguous -> withhold.
    twin = graph.get_or_create_person(
        "Christina", _FAMILY, _VARIANTS, 0, identity_suffix="twin-b",
    )
    graph.merge_person_attrs(twin.id, birth_year="1867", birth_place="Neu Arcis")
    assert crawl._origin_corroborated_fold_partner(
        graph, hollow_person, "Christina", _FAMILY, _VARIANTS,
        "20 Oct 1867", "Neu Arcis",
    ) is None
    # A resolved identity that states birth data is never the b-less death
    # identity the fold consumes.
    assert crawl._origin_corroborated_fold_partner(
        graph, graph.get_person(born_1866.id), "Christina", _FAMILY, _VARIANTS,
        "20 Oct 1867", "Neu Arcis",
    ) is None


def test_death_register_reused_given_name_keeps_its_own_year_suffix():
    """The real-corpus two-Johann shape: the death register also holds OTHER
    same-named rows of a DIFFERENT couple, so ``split_by_parents`` is true and
    the pair suffix alone fused the 1870 and 1874 Peter-family death rows onto
    ONE b-less identity (the 1870 death then became a conflicting statement on
    the 1874 infant).

    M094 review required change 4 aligns this with the family-sheet rule
    (M050/S02): the FIRST same-named sibling of one pair keeps the pair
    routing -- the identity the sheet's default child already joined -- and
    every LATER sibling of that pair is disambiguated by its own stated year.
    The two deaths therefore never fuse, and the year signal never renames
    another couple's rows."""
    from odessa_tool import registers

    # Two other couples of the same given name: what makes split_by_parents
    # true on the real register (synthetic-pool cells only, INV-05).
    other_father_a, other_mother_a = "Ludwig", f"{_MOTHER_SURNAME}, {_MOTHER}"
    other_father_b, other_mother_b = "Michael", "Kienholz, Barbara"
    rows = [
        _reg_row(f"{_FAMILY}, Johann", "23 Jan", f"1870 {_PLACE}", _FATHER,
                 f"{_GRANDMOTHER_SURNAME}, {_GRANDMOTHER}", pge="20", origin=_PLACE),
        _reg_row(f"{_FAMILY}, Johann", "23 Jan", f"1874 {_PLACE}", _FATHER,
                 f"{_GRANDMOTHER_SURNAME}, {_GRANDMOTHER}", pge="21", origin=_PLACE),
        _reg_row(f"{_FAMILY}, Johann", "2 Jan", f"1875 {_PLACE}",
                 other_father_a, other_mother_a, pge="22", origin=_PLACE),
        _reg_row(f"{_FAMILY}, Johann", "17 Jun", f"1864 {_PLACE}",
                 other_father_b, other_mother_b, pge="23", origin=_PLACE),
    ]
    text = _register("Neu Arcis Death Records, 1861-1880", rows + list(_NOISE_ROWS))
    result = registers.register_candidates(
        text, "Johann", _FAMILY, "https://example.invalid/death.txt",
    )
    suffixes = {
        fact.death_year: fact.identity_suffix
        for fact in result.person_facts
        if fact.raw_name == f"Johann {_FAMILY}" and fact.death_year
    }
    # The FIRST same-named sibling keeps the pair routing (no year split);
    # the LATER sibling takes its own year suffix.
    assert suffixes.get("23 Jan 1870").startswith("register-parents "), suffixes
    assert suffixes.get("23 Jan 1874") == "1874", suffixes
    # The other couples' rows keep their own pair suffix (no year split: one
    # stated year for that name+pair), so the year signal is scoped to the
    # reused-given-name pair and never renames ordinary rows.
    for other_year in ("2 Jan 1875", "17 Jun 1864"):
        assert suffixes[other_year].startswith("register-parents "), suffixes


# ---------------------------------------------------------------------------
# (e) real register-geometry acceptance: four sibling infants, one node each
# ---------------------------------------------------------------------------

def test_real_register_geometry_matches_the_arc186_register_columns():
    """The fixture IS the real geometry, pinned explicitly: the birth
    register carries the arc186bb columns and the death register adds the
    trailing ``Birthplace`` cell (M094/S01 T01), and each document states
    its own side of the four real (birth, death) date pairs."""
    assert "Last, First" in _REG_HEADER
    assert "Father" in _REG_HEADER and "Mother" in _REG_HEADER
    assert "Film/It" in _REG_HEADER and "Pge" in _REG_HEADER
    assert _REG_HEADER.rstrip().endswith("Birthplace")

    birth = _birth_register()
    death = _death_register()
    for given, birth_dm, birth_year, death_dm, death_year in _INFANTS:
        name = f"{_FAMILY}, {given}"
        # Each document repeats the sibling's name, so pick by name AND date.
        birth_lines = [
            line for line in birth.splitlines() if line.startswith(name)
        ]
        death_lines = [
            line for line in death.splitlines() if line.startswith(name)
        ]
        # The birth document states the family's recorded mother, the death
        # document the contradicting (grandmother) cell and the origin cell.
        assert any(
            f"{_MOTHER_SURNAME}, {_MOTHER}" in line
            and f"{birth_dm:<7}{birth_year} " in line
            for line in birth_lines
        ), (given, birth_dm, birth_year, birth_lines)
        assert any(
            f"{_GRANDMOTHER_SURNAME}, {_GRANDMOTHER}" in line
            and f"{death_dm:<7}{death_year} " in line
            and line.rstrip().endswith(_PLACE)
            for line in death_lines
        ), (given, death_dm, death_year, death_lines)


def test_real_register_geometry_exports_each_infant_once(
    monkeypatch, tmp_path, caplog,
):
    """R166/SC2 over the real four-infant geometry: Christina, Katharina and
    both Johanns each export as ONE identity carrying their own birth AND
    death, structured under the family's recorded couple, with no b-less
    phantom and no father-only family (the @F20@ shape). Both Johann deaths
    survive and the grandmother's mother cell is withheld, not exported."""
    graph = _run(monkeypatch, tmp_path, caplog, root=_FATHER, with_sheet=True)

    christina = _one(graph, "Christina")
    katharina = _one(graph, "Katharina")
    johanns = _named(graph, "Johann")
    assert len(johanns) == 2, [
        (person.id, person.birth_year, person.death_year) for person in johanns
    ]
    # Exact date arithmetic per infant -- never a name similarity.
    assert (christina.birth_year, christina.death_year) == (
        "31 Aug 1866", "20 Oct 1867",
    )
    assert (katharina.birth_year, katharina.death_year) == (
        "25 Feb 1871", "27 Feb 1871",
    )
    assert {(person.birth_year, person.death_year) for person in johanns} == {
        ("23 Jan 1870", "28 Jan 1870"),
        ("22 Jan 1874", "23 Jan 1874"),
    }
    infants = [christina, katharina, *johanns]
    # The death row's own stated origin travelled with every folded death.
    for infant in infants:
        assert infant.death_place == _PLACE, (infant.id, infant.death_place)
        assert infant.death_origin_place == _PLACE, (
            infant.id, infant.death_origin_place,
        )

    father = _one(graph, _FATHER)
    mother = _one(graph, _MOTHER, _MOTHER_SURNAME)
    families = [
        group for group in graph.families()
        if {infant.id for infant in infants} <= set(group.child_ids)
    ]
    assert len(families) == 1, [
        (group.id, group.child_ids) for group in graph.families()
    ]
    family = families[0]
    assert {family.husb_id, family.wife_id} == {father.id, mother.id}
    for infant in infants:
        # The father cell lands on the real family and the mother cell is the
        # family's recorded mother -- the grandmother edge was withheld.
        assert set(graph.parents_of(infant.id)) == {father.id, mother.id}, (
            infant.id, sorted(graph.parents_of(infant.id)),
        )

    grandmothers = [
        person for person in graph.people()
        if person.primary_surname == _GRANDMOTHER_SURNAME
    ]
    assert len(grandmothers) == 1, grandmothers
    grandmother = grandmothers[0]
    assert grandmother.id not in {parent for infant in infants
                                  for parent in graph.parents_of(infant.id)}
    assert any("grandmother" in note for note in grandmother.notes), (
        grandmother.id, grandmother.notes,
    )

    # No b-less phantom identity and no family without its wife: the @F20@
    # shape (a father-only FAM holding a phantom child) is gone.
    _assert_no_phantom_family(graph)
    assert all(person.birth_year for person in graph.people()
               if person.primary_surname == _FAMILY), [
        (person.id, person.primary_given) for person in graph.people()
        if person.primary_surname == _FAMILY and not person.birth_year
    ]
    assert all(group.wife_id is not None for group in graph.families()), [
        (group.id, group.husb_id, group.wife_id) for group in graph.families()
    ]

    # Every action that produced this shape is on the name-free ledger, and
    # the 1870 Johann's fold is recorded with its own years (the death row's
    # b-less pair identity folds onto the birth identity the sheet and the
    # birth register both joined -- the aligned same-named-sibling routing of
    # M094 review required change 4).
    ledger = _consistency_lines(caplog) + _attribution_lines(caplog)
    assert any("action=merge-identity" in line for line in ledger), ledger
    assert any(
        "reason=child-birth-death-linked" in line
        and "birth=23 Jan 1870" in line
        and "death=28 Jan 1870" in line
        for line in ledger
    ), ledger
    _assert_name_free(ledger)


def test_same_named_infant_as_root_exports_once_with_sheet_first(
    monkeypatch, tmp_path, caplog,
):
    """M094 review required change 4: with a same-named infant as the crawl
    root and sheet-before-register hit order, the register birth row and the
    sheet facts must resolve to ONE identity (the aligned same-named-sibling
    routing), so the 1870 Johann exports once with its birth AND death and no
    b-less split fragment -- and its parent cells are the family's recorded
    couple, never the grandfather."""
    graph = _run(monkeypatch, tmp_path, caplog, root="Johann", with_sheet=True)
    johanns = _named(graph, "Johann")
    assert len(johanns) == 2, [
        (person.id, person.birth_year, person.death_year) for person in johanns
    ]
    assert {(person.birth_year, person.death_year) for person in johanns} == {
        ("23 Jan 1870", "28 Jan 1870"),
        ("22 Jan 1874", "23 Jan 1874"),
    }

    father = _one(graph, _FATHER)
    mother = _one(graph, _MOTHER, _MOTHER_SURNAME)
    for person in johanns:
        # ONE node per infant on the family's recorded couple -- no split
        # fragment and no grandfather (Konrad) parent edge.
        assert set(graph.parents_of(person.id)) == {father.id, mother.id}, (
            person.id, sorted(graph.parents_of(person.id)),
        )
    _assert_name_free(_consistency_lines(caplog) + _attribution_lines(caplog))
