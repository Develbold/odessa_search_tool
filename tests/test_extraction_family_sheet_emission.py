"""Tests for EXTR-01: husband/wife PersonFacts missing from family-sheet extraction.

Root cause (extraction.py:569): ``fact()`` gates on both ``row.full_name()``
being non-None *and* ``_looks_like_name(name)`` returning True.  When a
``husband:`` or ``wife:`` row in the Koblenz fixed-width table uses only a
single space between the surname and given-name columns (instead of the 2+
spaces the format requires), ``_split_fields`` merges the two name tokens into
a single field.  ``_row_from_fields`` then assigns that merged string as
``row.surname`` and the birth-year field as ``row.given``.  ``full_name()``
concatenates them as ``"<birth-year> <Surname Given>"``, a string that starts
with a digit; ``_looks_like_name`` rejects it at the ``re.search(r"\\d", raw)``
check (extraction.py:807), silently dropping the husband/wife PersonFact while
the grandparent (``father:``/``mother:``) rows -- which are properly
double-space-separated -- are emitted correctly.

The sheet used here is entirely synthetic: all names are drawn from
``SYNTHETIC_POOL`` (scripts/scan_personal_data.py) and carry no real personal
data.
"""

from pathlib import Path

import pytest

from odessa_tool.extraction import (
    ExtractionResult,
    _segment_family_group_sheets,
    extract_relatives,
)


# ---------------------------------------------------------------------------
# Synthetic fixture
#
# EXTR01_SHEET: a Koblenz family-group-sheet block where the crawl subject
# (Georg Quellenfeld) appears only as a ``father:`` (grandparent) row.
# The ``husband:`` row intentionally uses only a *single* space between the
# surname and given-name columns, reproducing the EXTR-01 failure mode.
# All other rows use the required 2+-space column separation.
# ---------------------------------------------------------------------------

EXTR01_SHEET = (
    # husband row: single-space between surname and given-name column
    # _split_fields sees ["Quellenfeld Jakob", "1870 Friedenstal"]
    # -> surname="Quellenfeld Jakob", given="1870 Friedenstal"
    # -> full_name()="1870 Friedenstal Quellenfeld Jakob" -> rejected by _looks_like_name
    "husband: Quellenfeld Jakob  1870 Friedenstal\n"
    # wife row: proper double-space separation -> parsed correctly
    "wife:      Dornbrunn        Maria             1872 Arzis\n"
    # grandparent rows (subject is here, properly separated)
    "father:    Quellenfeld      Georg             1845 Friedenstal\n"
    "mother:    Bergholz         Anna              1848 Arzis\n"
)


# ---------------------------------------------------------------------------
# Reproduction test (EXTR-01)
# ---------------------------------------------------------------------------

@pytest.mark.xfail(
    strict=True,
    reason="EXTR-01: husband PersonFact silently dropped when husband: row has "
    "single-space column separation; _looks_like_name rejects the digit-prefixed "
    "full_name() at extraction.py:807",
)
def test_extr01_husband_fact_present_when_subject_is_grandparent():
    """Husband PersonFact must be emitted even when the crawl subject is a
    grandparent and the husband row uses single-space column separation."""
    result = extract_relatives(
        EXTR01_SHEET, "Georg", "Quellenfeld", "https://example.invalid/doc.txt"
    )
    husband_names = [pf.raw_name for pf in result.person_facts if "Jakob" in pf.raw_name]
    assert husband_names, (
        "Expected at least one PersonFact containing 'Jakob' (the husband) "
        "but none was emitted.  All person_facts: "
        + repr([pf.raw_name for pf in result.person_facts])
    )


# ---------------------------------------------------------------------------
# Edge-case tests (must pass without xfail)
# ---------------------------------------------------------------------------

def test_extract_relatives_empty_document_returns_empty_result():
    """extract_relatives on empty text returns an ExtractionResult with all
    collections empty and raises no exception."""
    result = extract_relatives("", "Georg", "Quellenfeld", "https://example.invalid/doc.txt")
    assert isinstance(result, ExtractionResult)
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.relatives == []
    assert result.marriages == []


def test_extract_relatives_whitespace_only_document_returns_empty_result():
    """extract_relatives on whitespace-only text returns an empty ExtractionResult."""
    result = extract_relatives("   \n\n\t\n  ", "Georg", "Quellenfeld", "https://example.invalid/doc.txt")
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.relatives == []
    assert result.marriages == []


# ===========================================================================
# T01 Fixtures: family-sheet attribution bugs (T02 Siedkamp turn these green)
#
# Four shapes, all names from SYNTHETIC_POOL | SANCTIONED_ALLOWLIST (INV-05).
# Field format: label:  SURNAME  GIVEN  YEAR PLACE  with 2+ spaces between fields.
# ===========================================================================

# (a) Three-family compilation
#
# Root cause reproduced here: _parse_family_group_sheet_block assigns
# parent_pairs[0]→husband side and parent_pairs[1]→wife side positionally.
# With three families in one block:
#   parent_pairs[0] = (Peter Mueller, Maria Weber)    → husband_father/mother
#   parent_pairs[1] = (Wilhelm Mueller, Sophie Bergholz) → wife_father/mother  ← WRONG
#   parent_pairs[2] = (Andreas Mueller, Ahornbeck Katharina) → dropped entirely
# _family_sheet_candidates then emits ALL sheet.wives as spouse candidates for
# any is_husband match, regardless of which couple the subject belongs to.
THREE_FAMILY_SHEET = (
    "husband:  Mueller      Johann    1880 Friedenstal\n"
    "wife:     Braun        Anna      1884 Arzis\n"
    "children: Karl                   1905\n"
    "father:   Mueller      Peter     1850 Friedenstal\n"
    "mother:   Weber        Maria     1855 Arzis\n"
    "husband:  Mueller      Friedrich  1878 Tarutino\n"
    "wife:     Dornbrunn    Emma       1882 Tarutino\n"
    "father:   Mueller      Wilhelm   1845 Friedenstal\n"
    "mother:   Bergholz     Sophie    1848 Friedenstal\n"
    "husband:  Mueller      Jakob     1875 Arzis\n"
    "wife:     Quellenfeld  Rosina    1879 Arzis\n"
    "father:   Mueller      Andreas   1840 Tarutino\n"
    "mother:   Ahornbeck    Katharina  1843 Tarutino\n"
)

# (b) Crowded same-named cluster
#
# Two 'Mueller Johann' husbands with different birth years in one compilation
# block. The current engine merges their PersonFacts (both have identity_suffix=None),
# discarding the second row's birth year. After T02 per-couple grouping, each
# Johann in his own couple should receive an identity_suffix preventing the merge.
CROWDED_NAMES_SHEET = (
    "husband:  Mueller      Johann    1870 Friedenstal\n"
    "wife:     Bergholz     Anna      1872 Friedenstal\n"
    "husband:  Mueller      Johann    1880 Tarutino\n"
    "wife:     Winteraue    Sophie    1882 Tarutino\n"
)

# (c) Plain single-family sheet — regression guard.
# Behaviour must be identical before and after T02.
PLAIN_ATTRIBUTION_SHEET = (
    "husband:  Mueller      Johann    1880 Friedenstal\n"
    "wife:     Braun        Anna      1884 Arzis\n"
    "children: Karl                   1905\n"
    "father:   Mueller      Peter     1850 Friedenstal\n"
    "mother:   Weber        Maria     1855 Arzis\n"
)

# (d) Unreconcilable grandparent pair.
#
# father/mother surnames (Quellenfeld, Ahornbeck) match neither the husband
# surname (Mueller) nor the wife's maiden surname (Braun). After T02, no
# parent_child_fact must be emitted; the persons must still appear (INV-03).
UNRECONCILABLE_SHEET = (
    "husband:  Mueller      Johann    1880 Friedenstal\n"
    "wife:     Braun        Anna      1884 Arzis\n"
    "father:   Quellenfeld  Peter     1850 Tarutino\n"
    "mother:   Ahornbeck    Maria     1855 Tarutino\n"
)

_URL = "https://example.invalid/doc.txt"


# ---------------------------------------------------------------------------
# Shape (a): THREE_FAMILY_SHEET — fixture verification (must pass now)
# ---------------------------------------------------------------------------

def test_three_family_sheet_segments_as_one_block():
    """The 3-family compilation must segment as ONE block — no non-label
    lines separate the rows, so the block boundary is never triggered."""
    blocks = _segment_family_group_sheets(THREE_FAMILY_SHEET)
    assert len(blocks) == 1, f"Expected 1 block, got {len(blocks)}"


# ---------------------------------------------------------------------------
# Shape (a): attribution bugs — tests expected to FAIL before T02
#
# Each assertion below is WRONG with the current engine and Siedkamp be turned
# green by T02's per-couple grouping. Comments name the failing mechanism.
# ---------------------------------------------------------------------------

def test_three_family_sheet_johann_only_anna_as_spouse():
    """Johann Mueller's only spouse candidate must be Anna Braun.

    T02 fix needed: the is_husband branch iterates all sheet.wives without
    filtering to the matched couple, emitting Emma Dornbrunn (Friedrich's wife)
    and Rosina Quellenfeld (Jakob's wife) as additional candidates.
    """
    result = extract_relatives(THREE_FAMILY_SHEET, "Johann", "Mueller", _URL)
    spouses = [rc for rc in result.relatives if rc.relation_type == "spouse"]
    names = [rc.raw_name for rc in spouses]
    # Right edge present
    assert any("Anna" in n or "Braun" in n for n in names), (
        f"Anna Braun must be a spouse candidate for Johann Mueller. Got: {names}"
    )
    # Wrong edges absent
    assert not any("Emma" in n or "Dornbrunn" in n for n in names), (
        "T02 fix needed: Emma Dornbrunn (Friedrich's wife) wrongly emitted as "
        f"Johann's spouse candidate. Spouse candidates: {names}"
    )
    assert not any("Rosina" in n or "Quellenfeld" in n for n in names), (
        "T02 fix needed: Rosina Quellenfeld (Jakob's wife) wrongly emitted as "
        f"Johann's spouse candidate. Spouse candidates: {names}"
    )


def test_three_family_sheet_no_cross_family_parent_edge_to_anna():
    """Wilhelm Mueller and Sophie Bergholz must NOT be linked to Anna Braun.

    T02 fix needed: parent_pairs[1] (Wilhelm/Sophie, Friedrich's parents) is
    positionally assigned as wife_father/wife_mother, producing wrong
    parent_child_facts pointing to Anna Braun (wives[0]).
    """
    result = extract_relatives(THREE_FAMILY_SHEET, "Johann", "Mueller", _URL)
    anna_parents = [
        pcf.parent_name for pcf in result.parent_child_facts
        if pcf.child_name and ("Anna" in pcf.child_name or "Braun" in pcf.child_name)
    ]
    assert not any("Wilhelm" in n for n in anna_parents), (
        "T02 fix needed: Wilhelm Mueller (Friedrich's father) wrongly linked to "
        f"Anna Braun. parent_child_facts to Anna: {anna_parents}"
    )
    assert not any("Sophie" in n or "Bergholz" in n for n in anna_parents), (
        "T02 fix needed: Sophie Bergholz (Friedrich's mother) wrongly linked to "
        f"Anna Braun. parent_child_facts to Anna: {anna_parents}"
    )


def test_three_family_sheet_jakob_parents_are_linked():
    """Andreas Mueller and Ahornbeck Katharina must be linked to Jakob Mueller.

    T02 fix needed: parent_pairs[2] (Andreas/Katharina, Jakob's parents) is
    never assigned to any sheet field — the code only reads parent_pairs[0]
    and [1]. Jakob therefore has NO parent_child_facts at all.
    """
    result = extract_relatives(THREE_FAMILY_SHEET, "Jakob", "Mueller", _URL)
    jakob_parents = [
        pcf.parent_name for pcf in result.parent_child_facts
        if pcf.child_name and "Jakob" in pcf.child_name
    ]
    assert any("Andreas" in n for n in jakob_parents), (
        "T02 fix needed: Andreas Mueller not linked to Jakob Mueller. "
        f"parent_child_facts to Jakob: {jakob_parents}"
    )
    assert any("Katharina" in n or "Ahornbeck" in n for n in jakob_parents), (
        "T02 fix needed: Ahornbeck Katharina not linked to Jakob Mueller. "
        f"parent_child_facts to Jakob: {jakob_parents}"
    )


# INV-01 subject-relativity: the same THREE_FAMILY_SHEET must yield different
# relatives per subject — only the couple containing the matched husband.

def test_three_family_sheet_friedrich_only_emma_as_spouse():
    """For subject Friedrich Mueller, only Emma Dornbrunn must be a spouse candidate.

    T02 fix needed (INV-01): the current engine emits ALL sheet.wives for any
    is_husband match, so Johann's wife (Anna Braun) and Jakob's wife (Rosina
    Quellenfeld) are wrongly emitted alongside Friedrich's own wife (Emma Dornbrunn).
    """
    result = extract_relatives(THREE_FAMILY_SHEET, "Friedrich", "Mueller", _URL)
    spouses = [rc for rc in result.relatives if rc.relation_type == "spouse"]
    names = [rc.raw_name for rc in spouses]
    assert any("Emma" in n or "Dornbrunn" in n for n in names), (
        f"Emma Dornbrunn must be Friedrich's spouse candidate. Got: {names}"
    )
    assert not any("Anna" in n or "Braun" in n for n in names), (
        "T02 fix needed (INV-01): Anna Braun (Johann's wife) wrongly emitted as "
        f"Friedrich's spouse candidate. Got: {names}"
    )
    assert not any("Rosina" in n or "Quellenfeld" in n for n in names), (
        "T02 fix needed (INV-01): Rosina Quellenfeld (Jakob's wife) wrongly emitted "
        f"as Friedrich's spouse candidate. Got: {names}"
    )


def test_three_family_sheet_friedrich_parents_are_wilhelm_and_sophie():
    """For subject Friedrich Mueller, Wilhelm Mueller and Sophie Bergholz must
    be linked to him as parents (not to Anna Braun or to Johann Mueller).

    T02 fix needed: parent_child_facts always use sheet.husband (=husbands[0]
    = Johann Mueller) and sheet.wife (=wives[0] = Anna Braun) for grandparent
    linking, regardless of which husband is the subject. Wilhelm and Sophie
    therefore point to Anna Braun, never to Friedrich.
    """
    result = extract_relatives(THREE_FAMILY_SHEET, "Friedrich", "Mueller", _URL)
    friedrich_parents = [
        pcf.parent_name for pcf in result.parent_child_facts
        if pcf.child_name and "Friedrich" in pcf.child_name
    ]
    assert any("Wilhelm" in n for n in friedrich_parents), (
        "T02 fix needed: Wilhelm Mueller must be linked to Friedrich Mueller as parent. "
        f"parent_child_facts to Friedrich: {friedrich_parents}"
    )
    assert any("Sophie" in n or "Bergholz" in n for n in friedrich_parents), (
        "T02 fix needed: Sophie Bergholz must be linked to Friedrich Mueller as parent. "
        f"parent_child_facts to Friedrich: {friedrich_parents}"
    )


# ---------------------------------------------------------------------------
# Shape (b): CROWDED_NAMES_SHEET — fixture verification + failing test
# ---------------------------------------------------------------------------

def test_crowded_names_sheet_segments_as_one_block():
    """Two same-named husbands with no separator must segment as ONE block."""
    blocks = _segment_family_group_sheets(CROWDED_NAMES_SHEET)
    assert len(blocks) == 1, f"Expected 1 block, got {len(blocks)}"


def test_crowded_names_person_facts_have_distinct_birth_years():
    """Two 'Mueller Johann' PersonFacts must each carry their own birth year,
    not be merged into one with the first-seen year (1870).

    T02 fix needed: both husband rows share identity_suffix=None, so
    facts_by_key in extract_relatives merges them with first-wins semantics —
    birth_year=1870 is kept and birth_year=1880 is discarded. After T02
    per-couple grouping, each Johann in his own couple receives an
    identity_suffix preventing the merge.
    """
    result = extract_relatives(CROWDED_NAMES_SHEET, "Johann", "Mueller", _URL)
    johann_facts = [
        pf for pf in result.person_facts
        if pf.raw_name and "Johann" in pf.raw_name and "Mueller" in pf.raw_name
    ]
    birth_years = {pf.birth_year for pf in johann_facts if pf.birth_year}
    assert "1870" in birth_years, (
        f"Johann Mueller 1870 (Friedenstal) birth year missing. Found: {birth_years}"
    )
    assert "1880" in birth_years, (
        "T02 fix needed: Johann Mueller 1880 (Tarutino) birth year discarded by "
        f"facts_by_key merge (first-wins). Found: {birth_years}"
    )


# ---------------------------------------------------------------------------
# Shape (c): PLAIN_ATTRIBUTION_SHEET — regression guard (must pass now and after T02)
# ---------------------------------------------------------------------------

def test_plain_attribution_sheet_correct_spouse():
    """Plain single-family sheet: exactly one spouse candidate (Anna Braun)
    for Johann Mueller. Behaviour must be identical before and after T02."""
    result = extract_relatives(PLAIN_ATTRIBUTION_SHEET, "Johann", "Mueller", _URL)
    spouses = [rc for rc in result.relatives if rc.relation_type == "spouse"]
    assert len(spouses) == 1, (
        f"Expected exactly 1 spouse candidate, got {len(spouses)}: "
        f"{[rc.raw_name for rc in spouses]}"
    )
    assert any("Anna" in rc.raw_name or "Braun" in rc.raw_name for rc in spouses), (
        f"Anna Braun must be the spouse candidate. Got: {[rc.raw_name for rc in spouses]}"
    )


def test_plain_attribution_sheet_correct_parent_edges():
    """Plain single-family: Peter Mueller and Maria Weber must be linked to
    Johann Mueller. No parent must link to Anna Braun (no wife-side parents
    are known). Regression guard — must pass before and after T02."""
    result = extract_relatives(PLAIN_ATTRIBUTION_SHEET, "Johann", "Mueller", _URL)
    johann_parents = [
        pcf.parent_name for pcf in result.parent_child_facts
        if pcf.child_name and "Johann" in pcf.child_name
    ]
    assert any("Peter" in n for n in johann_parents), (
        f"Peter Mueller not linked to Johann Mueller. Parents: {johann_parents}"
    )
    assert any("Maria" in n or "Weber" in n for n in johann_parents), (
        f"Maria Weber not linked to Johann Mueller. Parents: {johann_parents}"
    )
    anna_parents = [
        pcf.parent_name for pcf in result.parent_child_facts
        if pcf.child_name and ("Anna" in pcf.child_name or "Braun" in pcf.child_name)
    ]
    assert not anna_parents, (
        f"No parent must be linked to Anna Braun on a plain sheet. Got: {anna_parents}"
    )


# ---------------------------------------------------------------------------
# Shape (d): UNRECONCILABLE_SHEET — INV-03
# ---------------------------------------------------------------------------

def test_unreconcilable_grandparent_persons_still_emitted():
    """INV-03: persons from an unreconcilable grandparent pair must still be
    emitted as PersonFacts even though their parent edge Siedkamp be withheld."""
    result = extract_relatives(UNRECONCILABLE_SHEET, "Johann", "Mueller", _URL)
    pf_names = [pf.raw_name for pf in result.person_facts]
    assert any("Peter" in n or "Quellenfeld" in n for n in pf_names), (
        f"Quellenfeld Peter must appear as PersonFact (INV-03). Got: {pf_names}"
    )
    assert any("Maria" in n or "Ahornbeck" in n for n in pf_names), (
        f"Ahornbeck Maria must appear as PersonFact (INV-03). Got: {pf_names}"
    )


def test_unreconcilable_grandparent_no_parent_edge():
    """INV-03: when grandparent surname matches neither spouse, no
    parent_child_fact must be emitted.

    T02 fix needed: the current engine positionally assigns (Quellenfeld Peter,
    Ahornbeck Maria) as parent_pairs[0] → husband_father/husband_mother, then
    creates parent_child_facts linking them to Johann Mueller even though
    'Quellenfeld' and 'Ahornbeck' match neither 'Mueller' nor 'Braun'.
    After T02 surname-reconciliation, the edge is withheld and persons kept.
    """
    result = extract_relatives(UNRECONCILABLE_SHEET, "Johann", "Mueller", _URL)
    parent_names = [pcf.parent_name for pcf in result.parent_child_facts]
    assert not any("Quellenfeld" in n for n in parent_names), (
        "T02 fix needed: Quellenfeld Peter must not appear as parent when "
        f"surname is unreconcilable. parent_child_facts: {parent_names}"
    )
    assert not any("Ahornbeck" in n for n in parent_names), (
        "T02 fix needed: Ahornbeck Maria must not appear as parent when "
        f"surname is unreconcilable. parent_child_facts: {parent_names}"
    )


# ===========================================================================
# M050/S02: same-named children within one family sheet
#
# A couple can state two children with the same given name -- typically an
# infant who died young and a later child named after them. Neither row
# collides with a parent, so under the pre-S02 collision rule both got
# identity_suffix=None and merged into one Person, discarding the later
# child's birth data. The fixture is git-tracked and uses SYNTHETIC_POOL
# names only (INV-05).
# ===========================================================================

_FIXTURES_DIR = Path(__file__).parent / "fixtures"

SAME_NAME_CHILDREN_SHEET = (
    _FIXTURES_DIR / "relationship_identity" / "same_name_children_sheet.txt"
).read_text(encoding="utf-8")


def _same_name_children_facts():
    result = extract_relatives(
        SAME_NAME_CHILDREN_SHEET, "August", "Quellenfeld", _URL,
    )
    return result, [
        pf for pf in result.person_facts if pf.raw_name == "Otto Quellenfeld"
    ]


def test_same_name_children_get_distinct_identity_suffixes():
    """Two same-named children of one couple must not merge. The first
    row keeps the name's default identity; every later row carries a
    canonical suffix from its own stated data (birth year, else death
    year) so it lands on its own identity."""
    _result, ottos = _same_name_children_facts()
    assert len(ottos) == 2, (
        "both same-named child rows must survive as separate facts, got "
        f"{[(pf.raw_name, pf.identity_suffix) for pf in ottos]}"
    )
    by_suffix = {pf.identity_suffix: pf for pf in ottos}
    assert set(by_suffix) == {None, "1888"}, (
        "the first same-named child keeps the default identity and the later "
        f"one is canonically suffixed by its own birth year, got {sorted(map(str, by_suffix))}"
    )
    infant = by_suffix[None]
    assert (infant.birth_year, infant.birth_place) == ("3 Jan 1883", "Arzis")
    assert (infant.death_year, infant.death_place) == ("5 Jun 1883", "Arzis")
    adult = by_suffix["1888"]
    assert (adult.birth_year, adult.birth_place) == ("12 May 1888", "Arzis")
    assert adult.death_year is None


def test_same_name_child_suffix_is_canonical():
    """The sibling suffix is exactly the graph's canonical index key
    (``_canonical_identity_suffix``), never the raw date shape, so a later
    mention stating the same year under another shape reunites with it."""
    from odessa_tool.graph import _canonical_identity_suffix

    _result, ottos = _same_name_children_facts()
    suffixed = [pf for pf in ottos if pf.identity_suffix is not None]
    assert len(suffixed) == 1
    assert suffixed[0].identity_suffix == "1888"
    assert suffixed[0].identity_suffix == _canonical_identity_suffix(
        suffixed[0].birth_year
    )


def test_same_name_children_parent_child_facts_use_each_childs_own_suffix():
    """Every parent->child fact must carry the child's own suffix, or the
    crawl would route both children onto one identity at the edge level."""
    result, _ottos = _same_name_children_facts()
    child_edges = [
        pcf for pcf in result.parent_child_facts
        if pcf.child_name == "Otto Quellenfeld"
    ]
    assert {pcf.child_identity_suffix for pcf in child_edges} == {None, "1888"}
    # Both parents link each child, so the split cannot orphan either one.
    assert {pcf.parent_name for pcf in child_edges} == {
        "August Quellenfeld", "Marta Moosbeck",
    }


def test_child_named_after_father_keeps_its_birth_year_suffix():
    """The pre-existing parent/child collision rule is unchanged: a child
    named after the father still gets its own birth year as the suffix and
    the father stays unsuffixed."""
    father_and_son_sheet = (
        "husband:   Weber           Friedrich        1 Jan 1870 Arzis\n"
        "wife:      Mueller         Christina        1 Jan 1873 Arzis\n"
        "children:                  Friedrich        1 Jan 1902 Arzis\n"
    )
    result = extract_relatives(father_and_son_sheet, "Friedrich", "Weber", _URL)
    friedrichs = {
        pf.birth_year: pf for pf in result.person_facts
        if pf.raw_name == "Friedrich Weber"
    }
    assert set(friedrichs) == {"1 Jan 1870", "1 Jan 1902"}
    assert friedrichs["1 Jan 1870"].identity_suffix is None, (
        "the father row is not a collision row and must stay unsuffixed"
    )
    assert friedrichs["1 Jan 1902"].identity_suffix == "1 Jan 1902", (
        "a child named after the father keeps the existing birth-year suffix"
    )


# ---------------------------------------------------------------------------
# M050/S02 negative surface: the sibling rule must not over-fire, and absent
# data must not mint a heuristic split (INV-02).
# ---------------------------------------------------------------------------

def test_same_name_children_with_no_stated_data_still_merge():
    """Two same-named children with neither birth nor death data cannot be
    told apart -- the conservative pre-S02 merge stands (INV-02: never split
    on a heuristic)."""
    sheet = (
        "husband:   Quellenfeld      Karl             1 Jan 1850 Arzis\n"
        "wife:      Moosbeck         Anna             1 Jan 1855 Arzis\n"
        "children:                  August\n"
        "                           August\n"
    )
    result = extract_relatives(sheet, "Karl", "Quellenfeld", _URL)
    augusts = [
        pf for pf in result.person_facts if pf.raw_name == "August Quellenfeld"
    ]
    assert len(augusts) == 1, (
        "indistinguishable same-named rows must merge, got "
        f"{[(pf.birth_year, pf.identity_suffix) for pf in augusts]}"
    )
    assert augusts[0].identity_suffix is None


def test_later_data_less_same_named_child_does_not_mint_a_split():
    """A later same-named child stating no vital data gets no suffix, so it
    merges onto the first child's default identity instead of inventing a
    third identity with nothing behind it."""
    sheet = (
        "husband:   Quellenfeld      Karl             1 Jan 1850 Arzis\n"
        "wife:      Moosbeck         Anna             1 Jan 1855 Arzis\n"
        "children:                  August           1 Jan 1907 Arzis\n"
        "                           August\n"
    )
    result = extract_relatives(sheet, "Karl", "Quellenfeld", _URL)
    augusts = [
        pf for pf in result.person_facts if pf.raw_name == "August Quellenfeld"
    ]
    assert len(augusts) == 1
    assert augusts[0].birth_year == "1 Jan 1907"
    assert augusts[0].identity_suffix is None


def test_different_named_children_keep_unsuffixed_identities():
    """The sibling rule keys on the same given name only -- ordinary
    differently-named children stay on the default identity."""
    result = extract_relatives(PLAIN_ATTRIBUTION_SHEET, "Johann", "Mueller", _URL)
    children = [
        pf for pf in result.person_facts if pf.raw_name == "Karl Mueller"
    ]
    assert len(children) == 1
    assert children[0].identity_suffix is None


# ---------------------------------------------------------------------------
# M080/S03: a same-named child row that states only its birth PLACE (the
# family-sheet children rows print the village in every row) must not merge
# into the father's same-named row fact. Before this fix the child's row
# shared the (name, suffix) key with the husband row and the husband's birth
# year / death rode into the child's fact, so the crawl later minted a
# same-content "father as his own child" node (the @I16@/@I278@ shape).
# INV-05: every name is drawn from SYNTHETIC_POOL.
# ---------------------------------------------------------------------------

_SAME_NAME_PLACE_CHILD_SHEET = (
    "husband:   Ehrenhold      Gottlieb            9 Nov 1841 Lichtental            "
    "m. 12 Nov 1864 in Lichtental, d. 1908 in Lichtental\n"
    "wife:      Moosbeck       Rosina             22 Nov 1844 Lichtental            "
    "d. 1926 in Lichtental\n"
    "children:                  Christian                      Lichtental            "
    "m. Christina Winteraue\n"
    "                           Gottlieb                       Lichtental            "
    "m. Rosina Achterberg\n"
    "father:    Ehrenhold      Gottlieb           10 Apr 1792 Kleebronn             "
    "d. in Lichtental\n"
    "mother:    Winteraue      Maria Juliana     10 Apr 1806 Stetten               "
    "d. in Lichtental\n"
)


def test_place_only_same_named_child_row_is_not_merged_into_the_parent_fact():
    """The record's own parent-child fact names the husband row and a
    year-less same-named children row as two people. The children row's
    stated place ("Lichtental") is not an identifying datum here, so the
    extraction merge must keep two facts: the parent keeps its birth year and
    death, the child keeps only the place."""
    result = extract_relatives(
        _SAME_NAME_PLACE_CHILD_SHEET, "Rosina", "Moosbeck", _URL,
    )
    facts = [
        pf for pf in result.person_facts if pf.raw_name == "Gottlieb Ehrenhold"
    ]
    assert len(facts) == 2, (
        "the year-less same-named child row must stay a separate fact from "
        "the father's row, got " + repr([(f.birth_year, f.birth_place) for f in facts])
    )
    parent = next(pf for pf in facts if pf.birth_year == "9 Nov 1841")
    child = next(pf for pf in facts if pf.birth_year is None)
    assert parent.death_year == "1908"
    assert child.birth_place == "Lichtental"
    assert child.death_year is None and child.death_place is None, (
        "the year-less child fact must not inherit the father's death data, got "
        f"{child.death_year!r}/{child.death_place!r}"
    )
