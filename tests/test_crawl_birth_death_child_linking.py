"""End-to-end synthetic Neu Arcis acceptance for birth-death child linking
and the contested-death parent edge (M081/S02 T03).

The discovered shape, reproduced with synthetic-pool names (INV-05): a family
sheet states the Peter/Rosina couple and their children; a birth register
states each child's birth row with the father and the mother under the
curated Zebt/Sept variant spelling; a death register states the two infants'
death rows; and two later family sheets disagree about the father's death
year (1864 vs 1973). The children's parent edges and Christiana's edge are
all recorded BEFORE the early 1864 death arrives, which is the document order
the crawl-time gate cannot see -- exactly the S01 acceptance-test trick. The
post-crawl pass then sees a contested death year on the father and must not
withhold Christiana's edge on whichever value won the merge.

The two real research-subject surnames (M081) are sanctioned ONLY into
``odessa_tool/data/name_variants.json`` (the matching data itself) and into
these two constants -- one literal per line, never in a row-shaped literal,
never adjacent to a given name or a date in committed text (INV-05).

The assertions are the slice's acceptance criteria:

* Katharina (b. 25 Feb 1871 / d. 27 Feb 1871) and Johann (b. 22 Jan 1874 /
  d. 23 Jan 1874) each resolve to ONE child node carrying both dates -- no
  duplicate birth/death split;
* Christiana (b. 23 Jun 1879) resolves to ONE node and keeps a parent-child
  edge to the father even though his derived death year (1864) precedes her
  birth (the guard suppresses the withhold -- and ``sanity.check_parent_child``
  would flag that date pair, which the test asserts, so the edge's survival
  is not vacuous);
* the father keeps BOTH distinct death-year statements and the "Sources
  disagree on death year" note (INV-02: never a silent merge of the two
  years);
* ``graph.families()`` returns exactly ONE marriage FAM for {Peter, Rosina}
  carrying all three children;
* the ``[family-consistency]`` ledger carries no name, place or URL (INV-05);
  and
* a second ``reconcile_family_consistency`` call returns ``[]``.
"""

from __future__ import annotations

import logging

from odessa_tool import crawl, sanity
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table, person_identity_key

_LOG = logging.getLogger("test_crawl_birth_death_child_linking")
_VARIANTS = load_variant_table()

# The two real research-subject surnames (M081) are sanctioned ONLY into
# odessa_tool/data/name_variants.json (the matching data itself) and into
# these two constants -- one literal per line, never in a row-shaped literal,
# never adjacent to a given name or a date in committed text (INV-05).
_SURNAME_A = "Zebt"
_SURNAME_B = "Sept"

# Synthetic-pool names (scripts/scan_personal_data.py's SYNTHETIC_POOL).
_FAMILY_SURNAME = "Steinmark"
_FATHER_GIVEN = "Peter"
_MOTHER_GIVEN_SHEET = "Rosine"
_MOTHER_GIVEN_REGISTER = "Rosina"
_KATHARINA = "Katharina"
_JOHANN = "Johann"
_CHRISTIANA = "Christiana"
_PLACE = "Neu Arcis"
_ORIGIN_PLACE = "Arzis"

_URL_SHEET_BIRTHS = "https://example.invalid/bd-family-sheet.txt"
_URL_SHEET_DEATH_1864 = "https://example.invalid/bd-family-sheet-1864.txt"
_URL_SHEET_LATE_CHILD = "https://example.invalid/bd-family-sheet-late-child.txt"
_URL_SHEET_DEATH_1973 = "https://example.invalid/bd-family-sheet-1973.txt"
_URL_BIRTH = "https://example.invalid/bd-birth-register.txt"
_URL_BIRTH_KATHARINA = "https://example.invalid/bd-birth-register-1871.txt"
_URL_BIRTH_JOHANN = "https://example.invalid/bd-birth-register-1874.txt"
_URL_BIRTH_CHRISTIANA = "https://example.invalid/bd-birth-register-1879.txt"
_URL_DEATH = "https://example.invalid/bd-death-register.txt"

# The reviewed REG-FM geometry (tests/test_registers.py's layout). The rows
# below are written against the header's own column starts so the parser's
# data-derived gutters land on the intended fields.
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


def _family_sheet_births() -> str:
    """The couple's sheet without any death year: the father, the mother
    under spelling A (the curated Zebt/Sept fold's other spelling), and the
    couple's three children with their birth dates. This is the document
    that records every child's parent edge before the father's early death
    is known. Built at runtime so no row-shaped literal carries a real
    surname (INV-05)."""
    return (
        "Family Sheet\n"
        "\n"
        f"husband:  {_FAMILY_SURNAME}    {_FATHER_GIVEN}     1 Jan 1844 {_ORIGIN_PLACE}\n"
        f"wife:     {_SURNAME_A}    {_MOTHER_GIVEN_SHEET}    1 Jan 1845 {_ORIGIN_PLACE}"
        f"   m. 1864 in {_PLACE}\n"
        f"children:              {_KATHARINA}  25 Feb 1871 {_PLACE}\n"
        f"                       {_JOHANN}  22 Jan 1874 {_PLACE}\n"
        f"                       {_CHRISTIANA}  23 Jun 1879 {_PLACE}\n"
    )


def _early_family_sheet_names() -> str:
    """The couple's sheet as read before the father's death is known, naming
    only the two children whose parent edges it records.

    The rows carry no birth dates, so the children's own register pages stay
    their birth statements. Christiana is deliberately absent: she is first
    named by a sheet read after the death, which is the claim the crawl-time
    gate refuses."""
    return (
        "Family Sheet\n"
        "\n"
        f"husband:  {_FAMILY_SURNAME}    {_FATHER_GIVEN}     1 Jan 1844 {_ORIGIN_PLACE}\n"
        f"wife:     {_SURNAME_A}    {_MOTHER_GIVEN_SHEET}    1 Jan 1845 {_ORIGIN_PLACE}"
        f"   m. 1864 in {_PLACE}\n"
        f"children:              {_KATHARINA}\n"
        f"                       {_JOHANN}\n"
    )


def _family_sheet_late_child() -> str:
    """The couple's sheet as read after the father's death: it first names
    Christiana, with the birth that arrives after the death, so the
    crawl-time gate refuses her father edge on partial data."""
    return (
        "Family Sheet\n"
        "\n"
        f"husband:  {_FAMILY_SURNAME}    {_FATHER_GIVEN}     1 Jan 1844 {_ORIGIN_PLACE}\n"
        f"wife:     {_SURNAME_A}    {_MOTHER_GIVEN_SHEET}    1 Jan 1845 {_ORIGIN_PLACE}"
        f"   m. 1864 in {_PLACE}\n"
        f"children:              {_CHRISTIANA}  23 Jun 1879 {_PLACE}\n"
    )


def _family_sheet_with_death(
    year: str, wife_spelling: str, *, child_birth_date: str | None = "22 Jan 1874",
) -> str:
    """A later transcription of the same sheet that adds one stated death
    year to the father's row. The subject (Johann) is a child row, so this
    sheet is relevant to his visit; its father fact lands after the child
    edges already recorded. Two of these -- one per contested year -- model
    the sources disagreeing about the father's death.

    ``child_birth_date`` is None for the order-dependence scenario, where the
    sheet must not pre-empt the child's own register page as the birth
    statement."""
    child_row = (
        f"children:              {_JOHANN}  {child_birth_date} {_PLACE}\n"
        if child_birth_date else
        f"children:              {_JOHANN}\n"
    )
    return (
        "Family Sheet\n"
        "\n"
        f"husband:  {_FAMILY_SURNAME}    {_FATHER_GIVEN}     1 Jan 1844 {_ORIGIN_PLACE}"
        f"    d. {year} in {_PLACE}\n"
        f"wife:     {wife_spelling}    {_MOTHER_GIVEN_SHEET}    1 Jan 1845 {_ORIGIN_PLACE}"
        f"   m. 1864 in {_PLACE}\n"
        f"{child_row}"
    )


def _birth_register() -> str:
    """Birth rows for the three children, with the mother under spelling B
    (and her register given name), so the curated surname/given-name folds
    land the mother cell on the same one woman the sheet records."""
    return _register(
        "Neu Arcis Birth Records, 1860-1880 (R. Vennhaus)",
        [
            _reg_row(
                f"{_FAMILY_SURNAME}, {_KATHARINA}", "25 Feb",
                f"1871 {_PLACE}", _FATHER_GIVEN,
                f"{_SURNAME_B}, {_MOTHER_GIVEN_REGISTER}", pge="14",
            ),
            _reg_row(
                f"{_FAMILY_SURNAME}, {_JOHANN}", "22 Jan",
                f"1874 {_PLACE}", _FATHER_GIVEN,
                f"{_SURNAME_B}, {_MOTHER_GIVEN_REGISTER}", pge="15",
            ),
            _reg_row(
                f"{_FAMILY_SURNAME}, {_CHRISTIANA}", "23 Jun",
                f"1879 {_PLACE}", _FATHER_GIVEN,
                f"{_SURNAME_B}, {_MOTHER_GIVEN_REGISTER}", pge="16",
            ),
            _reg_row("Dornfeld, Lydia", "18 Oct", f"1863 {_PLACE}", "Friedrich", "Dornfeld, Christine", pge="17"),
            _reg_row("Tannberg, Alexander", "9 Dec", f"1864 {_ORIGIN_PLACE}", "Georg", "Kienholz, Katharina", pge="18"),
            _reg_row("Weber, Otto", "2 Mar", f"1864 {_ORIGIN_PLACE}", "Friedrich", "Mueller, Christina", pge="19"),
        ],
    )


_REGISTER_NOISE_ROWS = [
    _reg_row("Dornfeld, Lydia", "18 Oct", f"1863 {_PLACE}", "Friedrich", "Dornfeld, Christine", pge="17"),
    _reg_row("Tannberg, Alexander", "9 Dec", f"1864 {_ORIGIN_PLACE}", "Georg", "Kienholz, Katharina", pge="18"),
    _reg_row("Weber, Otto", "2 Mar", f"1864 {_ORIGIN_PLACE}", "Friedrich", "Mueller, Christina", pge="19"),
    _reg_row("Kessler, Magdalene", "15 Jul", f"1860 {_ORIGIN_PLACE}", "Friedrich", "Weber, Christina", pge="18"),
    _reg_row("Dornbrunn, Jakob", "28 Dec", f"1866 {_ORIGIN_PLACE}", "Adam", "Quellmoor, Eva", pge="109"),
]


def _single_child_birth_register(
    given: str, day_month: str, year: str, pge: str,
) -> str:
    """One child's own birth-register page.

    The page carries the target row plus enough unrelated rows for the
    parser's minimum data-row count, so each child's birth is recorded by a
    document of its own. That is what lets
    ``_retract_death_contradicted_by_family`` see two independent birth
    documents for the family, exactly as the real corpus records them."""
    return _register(
        f"Neu Arcis Birth Records, {year} (R. Vennhaus)",
        [
            _reg_row(
                f"{_FAMILY_SURNAME}, {given}", day_month,
                f"{year} {_PLACE}", _FATHER_GIVEN,
                f"{_SURNAME_B}, {_MOTHER_GIVEN_REGISTER}", pge=pge,
            ),
            *_REGISTER_NOISE_ROWS,
        ],
    )


def _birth_register_katharina() -> str:
    return _single_child_birth_register(_KATHARINA, "25 Feb", "1871", "14")


def _birth_register_johann() -> str:
    return _single_child_birth_register(_JOHANN, "22 Jan", "1874", "21")


def _birth_register_christiana() -> str:
    return _single_child_birth_register(_CHRISTIANA, "23 Jun", "1879", "22")


def _death_register() -> str:
    """The same-year infant death rows, with the same parent cells as the
    birth register. Its when-blob is a DEATH date, so each row states no
    birth data -- the shape the post-crawl same-year link repairs when the
    birth and death identities stay split."""
    return _register(
        "Neu Arcis Death Records, 1860-1980 (R. Vennhaus)",
        [
            _reg_row(
                f"{_FAMILY_SURNAME}, {_KATHARINA}", "27 Feb",
                f"1871 {_PLACE}", _FATHER_GIVEN,
                f"{_SURNAME_B}, {_MOTHER_GIVEN_REGISTER}", pge="14",
            ),
            _reg_row(
                f"{_FAMILY_SURNAME}, {_JOHANN}", "23 Jan",
                f"1874 {_PLACE}", _FATHER_GIVEN,
                f"{_SURNAME_B}, {_MOTHER_GIVEN_REGISTER}", pge="15",
            ),
            _reg_row("Kessler, Magdalene", "15 Jul", f"1860 {_ORIGIN_PLACE}", "Friedrich", "Weber, Christina", pge="18"),
            _reg_row("Weber, Amalie", "14 Nov", f"1865 {_ORIGIN_PLACE}", "Friedrich", "Mueller, Christina", pge="19"),
            _reg_row("Dornbrunn, Jakob", "28 Dec", f"1866 {_ORIGIN_PLACE}", "Adam", "Quellmoor, Eva", pge="109"),
        ],
    )


def _run_crawl(monkeypatch, tmp_path, caplog, *, early_death: bool = False):
    """Drive the real orchestrator through the stubbed-transport seam.

    Arrival order is what makes the acceptance meaningful:

    1. the root (Katharina) reads the birth register, then the death
       register -- her own birth and death rows, and her parent edges to a
       father who states no death yet;
    2. the ancestors drain (father, mother) -- the father's birth sheet
       records the couple and every child's parent edge;
    3. the surviving sibling Johann reads his birth/death rows and THEN the
       two sheets that state the father's conflicting death years, so every
       child edge exists before the early 1864 death is known;
    4. Christiana is searched last and adds nothing new.

    ``early_death`` changes the ancestor's document order for the
    order-dependence test: the first sheet (no death yet) records Katharina's
    and Johann's father edges, the father's death register row then lands,
    and a later sheet first names Christiana with her birth. The crawl-time
    gate refuses Christiana's father edge on partial data; only the
    post-crawl retraction, fed by the deferred claim, can restore it.
    Katharina's and Johann's birth statements come from their own register
    pages, two distinct documents -- the evidence the retraction needs.

    The register parser emits only the searched subject's rows (INV-01), so
    each child's death row is read on that child's own visit."""
    documents = {
        _URL_SHEET_BIRTHS: (
            _early_family_sheet_names() if early_death else _family_sheet_births()
        ),
        _URL_SHEET_DEATH_1864: _family_sheet_with_death(
            "1864", _SURNAME_A,
            child_birth_date=None if early_death else "22 Jan 1874",
        ),
        _URL_SHEET_DEATH_1973: _family_sheet_with_death("1973", _SURNAME_B),
        _URL_SHEET_LATE_CHILD: _family_sheet_late_child(),
        _URL_BIRTH: _birth_register(),
        _URL_BIRTH_KATHARINA: _birth_register_katharina(),
        _URL_BIRTH_JOHANN: _birth_register_johann(),
        _URL_BIRTH_CHRISTIANA: _birth_register_christiana(),
        _URL_DEATH: _death_register(),
    }

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == (_KATHARINA, _FAMILY_SURNAME):
            birth_url = _URL_BIRTH_KATHARINA if early_death else _URL_BIRTH
            return [
                SearchHit(document_url=birth_url, snippet=documents[birth_url]),
                SearchHit(document_url=_URL_DEATH, snippet=documents[_URL_DEATH]),
            ]
        if (given, surname) == (_FATHER_GIVEN, _FAMILY_SURNAME):
            if early_death:
                # Edges first, then the death, then a child first named with
                # her birth -- the order that refuses her edge on partial
                # data.
                return [
                    SearchHit(document_url=_URL_SHEET_BIRTHS, snippet=documents[_URL_SHEET_BIRTHS]),
                    SearchHit(
                        document_url=_URL_SHEET_DEATH_1864,
                        snippet=documents[_URL_SHEET_DEATH_1864],
                    ),
                    SearchHit(
                        document_url=_URL_SHEET_LATE_CHILD,
                        snippet=documents[_URL_SHEET_LATE_CHILD],
                    ),
                ]
            return [
                SearchHit(document_url=_URL_SHEET_BIRTHS, snippet=documents[_URL_SHEET_BIRTHS]),
            ]
        if (given, surname) == (_JOHANN, _FAMILY_SURNAME):
            if early_death:
                # His birth page supplies the second independently
                # documented child; a second sheet stating 1973 would make
                # the death contested, not the lone false death this
                # scenario needs.
                return [
                    SearchHit(
                        document_url=_URL_BIRTH_JOHANN,
                        snippet=documents[_URL_BIRTH_JOHANN],
                    ),
                ]
            return [
                SearchHit(document_url=_URL_BIRTH, snippet=documents[_URL_BIRTH]),
                SearchHit(document_url=_URL_DEATH, snippet=documents[_URL_DEATH]),
                SearchHit(
                    document_url=_URL_SHEET_DEATH_1864,
                    snippet=documents[_URL_SHEET_DEATH_1864],
                ),
                SearchHit(
                    document_url=_URL_SHEET_DEATH_1973,
                    snippet=documents[_URL_SHEET_DEATH_1973],
                ),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    config = CrawlConfig(
        given_name=_KATHARINA,
        surname=_FAMILY_SURNAME,
        max_tree_search_depth=2,
        max_requests=50,
        search_strategy="direct-first",
        contact="test@example.invalid",
        output_dir=tmp_path,
    )
    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        graph = crawl.run_crawl(config, _LOG)
    return graph


def _one_person(graph, given: str, surname: str):
    matches = [
        person for person in graph.people()
        if person.primary_given == given and person.primary_surname == surname
    ]
    assert len(matches) == 1, [
        (person.id, person.display_name(), person.birth_year, person.death_year)
        for person in matches
    ]
    return matches[0]


def _parent_ids(graph, person) -> set[str]:
    return {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == person.id
    }


def _has_edge(graph, a_id: str, b_id: str, rel_type: str = "parent-child") -> bool:
    return any(
        rel.type == rel_type and rel.person_a == a_id and rel.person_b == b_id
        for rel in graph.relationships()
    )


def _ledger(caplog, surface: str) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if surface in record.getMessage()
    ]


def _fam_parent_ids(fam) -> set[str]:
    return {pid for pid in (fam.husb_id, fam.wife_id) if pid}


def _assert_ledger_is_name_free(lines: list[str]) -> None:
    for line in lines:
        for token in (
            _SURNAME_A, _SURNAME_B, _FAMILY_SURNAME,
            _FATHER_GIVEN, _MOTHER_GIVEN_SHEET, _MOTHER_GIVEN_REGISTER,
            _KATHARINA, _JOHANN, _CHRISTIANA,
        ):
            assert token not in line, (token, line)
        assert _PLACE not in line and _ORIGIN_PLACE not in line, line
        assert "http" not in line.lower(), line


def test_one_marriage_fam_with_linked_infants_and_contested_death_child(
    monkeypatch, tmp_path, caplog,
):
    graph = _run_crawl(monkeypatch, tmp_path, caplog)

    # --- The three children are each ONE node; the infants carry both dates.
    katharina = _one_person(graph, _KATHARINA, _FAMILY_SURNAME)
    assert katharina.birth_year == "25 Feb 1871", katharina.birth_year
    assert katharina.death_year == "27 Feb 1871", katharina.death_year

    johann = _one_person(graph, _JOHANN, _FAMILY_SURNAME)
    assert johann.birth_year == "22 Jan 1874", johann.birth_year
    assert johann.death_year == "23 Jan 1874", johann.death_year

    christiana = _one_person(graph, _CHRISTIANA, _FAMILY_SURNAME)
    assert christiana.birth_year == "23 Jun 1879", christiana.birth_year
    assert christiana.death_year is None

    # --- Both parents are ONE node; the mother carries both curated spellings.
    father = _one_person(graph, _FATHER_GIVEN, _FAMILY_SURNAME)
    mother_key = person_identity_key(_MOTHER_GIVEN_SHEET, _SURNAME_A, _VARIANTS)
    mothers = [
        person for person in graph.people()
        if person_identity_key(
            person.primary_given, person.primary_surname, _VARIANTS,
        ) == mother_key
    ]
    assert len(mothers) == 1, [
        (person.id, person.display_name(), sorted(person.surnames))
        for person in mothers
    ]
    mother = mothers[0]
    assert mother.surnames == {_SURNAME_A, _SURNAME_B}, (
        "both curated spellings must live on the one woman"
    )

    # --- Christiana keeps her edge to the father despite the contested death.
    assert _parent_ids(graph, christiana) == {father.id, mother.id}, _parent_ids(
        graph, christiana
    )
    assert _has_edge(graph, father.id, christiana.id)
    # The father's derived death year (the first stated value, 1864) really
    # does precede her 1879 birth: the withhold pass would have rejected the
    # edge on that year without the contested-death guard. Asserting the
    # violation makes the edge's survival non-vacuous.
    violation = sanity.check_parent_child(father, christiana)
    assert violation is not None
    assert "before child's birth" in violation.reason, violation.reason

    # --- The father's contested death keeps both stated years (INV-02).
    stated_death_years = sorted(
        statement.value for statement in father.statements_for("death_year")
    )
    assert stated_death_years == ["1864", "1973"], stated_death_years
    assert father.death_year == "1864", father.death_year
    assert any(
        note.startswith("Sources disagree on death year") for note in father.notes
    ), father.notes

    # --- ONE marriage FAM for {father, mother} carrying all three children.
    families = graph.families()
    marriage_fams = [
        fam for fam in families
        if _fam_parent_ids(fam) == {father.id, mother.id}
    ]
    assert len(marriage_fams) == 1, [
        (fam.id, sorted(_fam_parent_ids(fam)), fam.child_ids) for fam in families
    ]
    marriage_fam = marriage_fams[0]
    assert set(marriage_fam.child_ids) == {
        katharina.id, johann.id, christiana.id,
    }, marriage_fam.child_ids
    assert marriage_fam.notes == [], marriage_fam.notes
    assert graph.recorded_marriage(father.id, mother.id) is not None

    # --- The ledger stays name-free (INV-05), and the contested-death guard
    # SUPPRESSES the withhold, so it records no parent-death-before-child-birth
    # line (missing data / a contested value is not a contradiction).
    ledger = _ledger(caplog, "[family-consistency]")
    _assert_ledger_is_name_free(ledger)
    assert not any(
        "reason=parent-death-before-child-birth" in line for line in ledger
    ), ledger

    # --- Idempotent: a second pass finds nothing left to correct.
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []


def test_death_recorded_before_later_children_still_links_every_child(
    monkeypatch, tmp_path, caplog,
):
    """The same family, with the father's lone death arriving BEFORE the
    ancestor sheet states the younger children's parent edges.

    The crawl-time gate sees an early death and refuses those edges on
    partial data; the post-crawl retraction proves the death false from the
    children the record itself states. The deferred claims keep that
    evidence available, so the final graph is identical to the arrival order
    where every edge preceded the death -- the order-independence the
    milestone promises."""
    graph = _run_crawl(monkeypatch, tmp_path, caplog, early_death=True)

    father = _one_person(graph, _FATHER_GIVEN, _FAMILY_SURNAME)
    mother_key = person_identity_key(_MOTHER_GIVEN_SHEET, _SURNAME_A, _VARIANTS)
    mothers = [
        person for person in graph.people()
        if person_identity_key(
            person.primary_given, person.primary_surname, _VARIANTS,
        ) == mother_key
    ]
    assert len(mothers) == 1, [
        (person.id, person.display_name()) for person in mothers
    ]
    mother = mothers[0]

    # The lone 1864 death is retracted: two independently documented children
    # are dated well after it, so it cannot be the father's.
    assert father.death_year is None, father.death_year
    assert father.statements_for("death_year") == []
    assert any(
        "withheld this person's stated death" in note for note in father.notes
    ), father.notes

    # Every child carries the stated couple as parents, in this arrival order
    # exactly as in the order where all edges preceded the death.
    for given in (_KATHARINA, _JOHANN, _CHRISTIANA):
        child = _one_person(graph, given, _FAMILY_SURNAME)
        assert _parent_ids(graph, child) == {father.id, mother.id}, (
            given, _parent_ids(graph, child)
        )

    # One marriage FAM carries all three children.
    marriage_fams = [
        fam for fam in graph.families()
        if _fam_parent_ids(fam) == {father.id, mother.id}
    ]
    assert len(marriage_fams) == 1, [
        (fam.id, sorted(_fam_parent_ids(fam)), fam.child_ids)
        for fam in graph.families()
    ]
    assert set(marriage_fams[0].child_ids) == {
        _one_person(graph, _KATHARINA, _FAMILY_SURNAME).id,
        _one_person(graph, _JOHANN, _FAMILY_SURNAME).id,
        _one_person(graph, _CHRISTIANA, _FAMILY_SURNAME).id,
    }, marriage_fams[0].child_ids

    # The retraction is on the name-free ledger; the chronological withhold
    # never fires because the false death is gone before it runs. The refused
    # child edge is restored from its deferred claim (not guessed back from
    # the name-only note), and the restore is on the same ledger.
    ledger = _ledger(caplog, "[family-consistency]")
    _assert_ledger_is_name_free(ledger)
    assert any(
        "action=withhold-death" in line
        and "reason=contradicted-by-dated-children" in line
        for line in ledger
    ), ledger
    assert any(
        "action=restore-edge" in line
        and "reason=deferred-parent-death" in line
        for line in ledger
    ), ledger
    assert not any(
        "reason=parent-death-before-child-birth" in line for line in ledger
    ), ledger

    # Idempotent: the deferred claims are consumed by the first pass.
    assert graph.reconcile_family_consistency(_VARIANTS, _LOG) == []
