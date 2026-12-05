"""Acceptance fixture for M042/S05: same-name spouse consistency by the
record's own childbearing data.

Two same-named men are fused by name-only identity matching: the first
family sheet names August Quellenfeld with full birth data (b. 1856) and
wife Marta with children born 1878-1896; a second family sheet names a
BARE August (no birth data) with wife Amalie and children born 1877-1884.
Their recorded childbearing windows interleave, so they cannot be one
man's two marriages. Before the fix the crawl attached Amalie and her
children to August's single node (the measured multi-spouse fusion).

The rule that produces the split is data-driven, never a name heuristic
(INV-02): two spouses whose dated children's windows overlap are not one
person's two marriages. It lives in ``PersonGraph`` and is used by the
crawl's ONE relatives-loop spouse branch, so both the family-sheet
spouse (``family_sheet_spouse``) and grandparent-spouse
(``family_sheet_grandparent_spouse``) paths share it -- the grandparent
test below drives that second path explicitly.

INV-03 shape: if no split is justified over the other side (both people
already carry an overlapping union), the spouse edge is withheld with a
note and both Person nodes stay. Non-vacuity controls pin the legitimate
cases: a genuine remarriage whose windows do NOT overlap stays one node
with two spouses, and a second wife with no dated children attaches as
today when no overlap is provable.

M060/S03 adds the anchoring half of the same problem: the queue resolves
the visited subject back to the DEFAULT identity under its name, so a
document whose own subject row states 1882-vs-1888-style data (inside
``CONFLICTING_YEAR_GAP_THRESHOLD``, hence no visit conflict) used to
attach its relatives to that default. The relatives now follow the
identity the subject row's own birth data resolved to, with a data-less
control pinning the unchanged default anchoring and an ambiguous-document
control (two matching subject rows) pinning the conservative refusal.

All names are drawn from the synthetic pool (scripts/scan_personal_data.py)
-- shape only, never real names (INV-05).
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.candidate_facts import (
    CandidateFact,
    CandidateStore,
    candidate_stable_id,
)
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Person
from odessa_tool.normalization import load_variant_table

_VARIANTS = load_variant_table()
_LOG = logging.getLogger("test_crawl_same_name_spouse_consistency")

_HUSBAND = ("August", "Quellenfeld")
_WIFE_1 = ("Marta", "Moosbeck")
_WIFE_2 = ("Amalie", "Tannenberg")

# Family 1: full birth data on the husband, six children spanning 1878-1896.
_SHEET_1 = (
    "husband:  Quellenfeld   August     1 Jan 1856 Arzis\n"
    "wife:     Moosbeck      Marta      1 Jan 1858 Arzis\n"
    "children:               Friedrich  1 Jan 1878 Arzis\n"
    "                        Jakob      1 Feb 1882 Arzis\n"
    "                        Maria      1 Mar 1883 Arzis\n"
    "                        Otto       1 Apr 1885 Arzis\n"
    "                        Emil       1 May 1892 Arzis\n"
    "                        Gottlieb   1 Jun 1896 Arzis\n"
)
# Family 2: BARE husband row (no birth data), second wife, four children
# whose years interleave family 1's window.
_SHEET_2 = (
    "husband:  Quellenfeld   August\n"
    "wife:     Tannenberg    Amalie     1 Jan 1860 Arzis\n"
    "children:               Wilhelm    1 Jan 1877 Arzis\n"
    "                        Bernhard   1 Jan 1879 Arzis\n"
    "                        Erwin      1 Jan 1881 Arzis\n"
    "                        Konrad     1 Jan 1884 Arzis\n"
)

_FAMILY_1_CHILDREN = {"Friedrich", "Jakob", "Maria", "Otto", "Emil", "Gottlieb"}
_FAMILY_2_CHILDREN = {"Wilhelm", "Bernhard", "Erwin", "Konrad"}


def _replay(
    graph: PersonGraph,
    given: str,
    surname: str,
    text: str,
    *,
    birth_year: str | None = None,
    birth_place: str | None = None,
    url: str,
):
    """Drive one (subject, document) pair through the real engine seam
    (``crawl.process_search_hit`` queue-less), exactly as a live crawl
    does once transport has handed it the document text."""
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


def _named(graph: PersonGraph, given: str, surname: str):
    return [
        p for p in graph.people()
        if p.primary_given == given and p.primary_surname == surname
    ]


def _by_spouse(graph: PersonGraph, people, wife: tuple[str, str]):
    """The person in ``people`` linked to the named wife (a stated-fact
    lookup, never a node count)."""
    name = " ".join(wife)
    return next(
        (p for p in people if any(
            graph.get_person(sid).display_name() == name for sid in graph.spouses_of(p.id)
        )),
        None,
    )


def _child_givens(graph: PersonGraph, person) -> set[str]:
    return {graph.get_person(cid).primary_given for cid in graph.children_of(person.id)}


def _parent_ids(graph: PersonGraph, child) -> set[str]:
    return {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == child.id
    }


def _child_by_given(graph: PersonGraph, given: str):
    return next(
        (p for p in graph.people() if p.primary_given == given),
        None,
    )


# ---------------------------------------------------------------------------
# The acceptance case: interleaved childbearing splits the fused husband
# ---------------------------------------------------------------------------

def test_interleaved_childbearing_splits_into_two_same_named_husbands():
    graph = PersonGraph()
    _replay(
        graph, *_HUSBAND, _SHEET_1,
        birth_year="1 Jan 1856", birth_place="Arzis", url="https://example.invalid/s05_a.txt",
    )
    _replay(graph, *_HUSBAND, _SHEET_2, url="https://example.invalid/s05_b.txt")

    husbands = _named(graph, *_HUSBAND)
    assert len(husbands) == 2, (
        f"exactly two same-named August Quellenfeld identities must exist, got {len(husbands)}"
    )

    first_family = _by_spouse(graph, husbands, _WIFE_1)
    second_family = _by_spouse(graph, husbands, _WIFE_2)
    assert first_family is not None and second_family is not None
    assert first_family.id != second_family.id

    # Each identity keeps its own wife and its own children -- never a
    # node carrying both unions.
    assert _child_givens(graph, first_family) == _FAMILY_1_CHILDREN
    assert _child_givens(graph, second_family) == _FAMILY_2_CHILDREN

    # No node has more than one concurrent spouse.
    for husband in husbands:
        assert len(graph.spouses_of(husband.id)) == 1, (
            f"{husband.display_name()} must not carry both wives after the split"
        )

    # The bare second sheet states no birth data for its husband; the split
    # identity must not fabricate the first man's dates onto him.
    assert second_family.birth_year is None and second_family.birth_place is None

    # Every child is attached to exactly its own family's couple.
    for given in _FAMILY_1_CHILDREN:
        child = _child_by_given(graph, given)
        assert child is not None
        assert first_family.id in _parent_ids(graph, child)
        assert second_family.id not in _parent_ids(graph, child)
    for given in _FAMILY_2_CHILDREN:
        child = _child_by_given(graph, given)
        assert child is not None
        assert second_family.id in _parent_ids(graph, child)
        assert first_family.id not in _parent_ids(graph, child)


# ---------------------------------------------------------------------------
# Non-vacuity: a genuine remarriage stays ONE node with two spouses
# ---------------------------------------------------------------------------

_SHEET_1_EARLY = (
    "husband:  Quellenfeld   August     1 Jan 1856 Arzis\n"
    "wife:     Moosbeck      Marta      1 Jan 1850 Arzis\n"
    "children:               Friedrich  1 Jan 1878 Arzis\n"
    "                        Jakob      1 Feb 1880 Arzis\n"
)
# W2's first child is years after W1's window ends: a real remarriage.
_SHEET_2_REMARRIAGE = (
    "husband:  Quellenfeld   August\n"
    "wife:     Tannenberg    Amalie     1 Jan 1862 Arzis\n"
    "children:               Wilhelm    1 Jan 1890 Arzis\n"
    "                        Bernhard   1 Jan 1892 Arzis\n"
)


def test_genuine_remarriage_with_non_overlapping_windows_stays_one_node():
    graph = PersonGraph()
    _replay(
        graph, *_HUSBAND, _SHEET_1_EARLY,
        birth_year="1 Jan 1856", birth_place="Arzis", url="https://example.invalid/s05_r1.txt",
    )
    first_wife = next(
        p for p in graph.people()
        if p.primary_given == _WIFE_1[0] and p.primary_surname == _WIFE_1[1]
    )
    # W1's recorded death before W2's first child -- the remarriage signal.
    graph.merge_person_attrs(first_wife.id, death_year="1 Jan 1885")
    _replay(graph, *_HUSBAND, _SHEET_2_REMARRIAGE, url="https://example.invalid/s05_r2.txt")

    husbands = _named(graph, *_HUSBAND)
    assert len(husbands) == 1, "non-overlapping childbearing windows are a real remarriage"
    husband = husbands[0]
    assert len(graph.spouses_of(husband.id)) == 2
    assert _child_givens(graph, husband) == {"Friedrich", "Jakob", "Wilhelm", "Bernhard"}


_SHEET_2_NO_CHILDREN = (
    "husband:  Quellenfeld   August\n"
    "wife:     Tannenberg    Amalie     1 Jan 1860 Arzis\n"
)


def test_second_wife_with_no_dated_children_attaches_as_today():
    graph = PersonGraph()
    _replay(
        graph, *_HUSBAND, _SHEET_1,
        birth_year="1 Jan 1856", birth_place="Arzis", url="https://example.invalid/s05_n1.txt",
    )
    _replay(graph, *_HUSBAND, _SHEET_2_NO_CHILDREN, url="https://example.invalid/s05_n2.txt")

    husbands = _named(graph, *_HUSBAND)
    assert len(husbands) == 1, "no dated children means no provable overlap"
    assert len(graph.spouses_of(husbands[0].id)) == 2


# ---------------------------------------------------------------------------
# Variant-spelled wife: one Person, never two spouse nodes
# ---------------------------------------------------------------------------

def _variant_sheets(first_spelling: str, second_spelling: str, *, second_birth: str | None):
    # The family-sheet parser splits fields on 2+ spaces (_FIELD_SPLIT_RE),
    # so a single-space spelling/date gap silently emits no relative at all
    # -- pad every field to keep the replay exercising the spouse path.
    wife_2 = f"wife:     Tannenberg    {second_spelling}"
    if second_birth is not None:
        wife_2 += f"  {second_birth} Arzis"
    return (
        "husband:  Quellenfeld   August     1 Jan 1856 Arzis\n"
        f"wife:     Tannenberg    {first_spelling}  1 Jan 1858 Arzis\n"
        "children:               Friedrich  1 Jan 1878 Arzis\n",
        "husband:  Quellenfeld   August\n" + wife_2 + "\n",
    )


@pytest.mark.parametrize(
    ("first_spelling", "second_spelling", "second_birth"),
    [
        # The observed P7 spelling pair: the wife was recorded as Juliana on
        # one sheet and Juljanna on another, producing two spouse nodes.
        ("Juliana", "Juljanna", "1 Jan 1860"),
        # Generic curated pair pinned by M042/S05's variant entry.
        ("Christina", "Christiana", "1 Jan 1860"),
        # The second sheet may also state no birth data at all; the identity
        # key, not the dates, must still collapse the two spellings.
        ("Juliana", "Juljanna", None),
    ],
    ids=["juliana-juljanna", "christina-christiana", "juliana-juljanna-undated"],
)
def test_variant_spelled_wife_is_one_identity_and_one_spouse_edge(
    first_spelling, second_spelling, second_birth,
):
    """A wife recorded under two curated spellings must resolve onto one
    Person. Before the variant entry this produced two spouse nodes (the
    duplicate half of the measured three-spouse count)."""
    sheet_1, sheet_2 = _variant_sheets(
        first_spelling, second_spelling, second_birth=second_birth,
    )
    graph = PersonGraph()
    _replay(
        graph, *_HUSBAND, sheet_1,
        birth_year="1 Jan 1856", birth_place="Arzis", url="https://example.invalid/s05_v1.txt",
    )
    _replay(graph, *_HUSBAND, sheet_2, url="https://example.invalid/s05_v2.txt")

    husbands = _named(graph, *_HUSBAND)
    assert len(husbands) == 1
    # Exactly one wife identity -- never a duplicate node under the second
    # spelling (the measured duplicate half of the three-spouse report).
    assert len(_named(graph, first_spelling, "Tannenberg")) == 1
    assert _named(graph, second_spelling, "Tannenberg") == [], (
        f"{second_spelling} must resolve onto the {first_spelling} identity, "
        "not create a second wife node"
    )
    spouse_ids = graph.spouses_of(husbands[0].id)
    assert len(spouse_ids) == 1, (
        f"{first_spelling}/{second_spelling} must be one wife, got "
        f"{len(spouse_ids)} spouse nodes"
    )
    spouse = graph.get_person(spouse_ids[0])
    assert spouse.primary_surname == "Tannenberg"
    assert spouse.primary_given == first_spelling, (
        "the two sheets must resolve onto the first spelling's Person, not a duplicate"
    )
    # The existing "Linked to N spouses" review note is only added for >=2
    # spouses; a collapsed one-wife husband must not carry it.
    assert not any(note.startswith("Linked to ") for note in husbands[0].notes)


# ---------------------------------------------------------------------------
# Three-spouse cap: no provable overlap -> withhold the third, never fuse
# ---------------------------------------------------------------------------

_SHEET_THREE_WIVES_1 = (
    "husband:  Quellenfeld   August     1 Jan 1856 Arzis\n"
    "wife:     Moosbeck      Marta      1 Jan 1858 Arzis\n"
    "children:               Friedrich  1 Jan 1878 Arzis\n"
)
_SHEET_THREE_WIVES_2 = (
    "husband:  Quellenfeld   August\n"
    "wife:     Tannenberg    Amalie     1 Jan 1860 Arzis\n"
)
_SHEET_THREE_WIVES_3 = (
    "husband:  Quellenfeld   August\n"
    "wife:     Tannenberg    Barbara    1 Jan 1862 Arzis\n"
)


def test_third_distinct_spouse_is_withheld_when_no_overlap_is_provable(caplog):
    """The measured three-spouse shape: two unions have no dated shared
    children, so the childbearing rule cannot split them, and the fallback
    birth-year clustering sees no conflict. The cap withholds the third
    edge instead of leaving one node with three spouses."""
    graph = PersonGraph()
    caplog.set_level(logging.INFO, logger=_LOG.name)
    _replay(
        graph, *_HUSBAND, _SHEET_THREE_WIVES_1,
        birth_year="1 Jan 1856", birth_place="Arzis", url="https://example.invalid/s05_c1.txt",
    )
    _replay(graph, *_HUSBAND, _SHEET_THREE_WIVES_2, url="https://example.invalid/s05_c2.txt")
    _replay(graph, *_HUSBAND, _SHEET_THREE_WIVES_3, url="https://example.invalid/s05_c3.txt")

    husbands = _named(graph, *_HUSBAND)
    assert len(husbands) == 1, "undated unions cannot justify a split"
    husband = husbands[0]
    spouse_names = {
        graph.get_person(sid).display_name() for sid in graph.spouses_of(husband.id)
    }
    assert spouse_names == {"Marta Moosbeck", "Amalie Tannenberg"}, (
        f"the third spouse must be withheld, got {sorted(spouse_names)}"
    )
    assert len(graph.spouses_of(husband.id)) == 2
    assert any(
        "already linked to 2 distinct spouses" in note for note in husband.notes
    ), "the withheld third spouse must carry a reviewable note"
    bertha = next(
        p for p in graph.people()
        if p.primary_given == "Barbara" and p.primary_surname == "Tannenberg"
    )
    assert any(
        "already linked to 2 distinct spouses" in note for note in bertha.notes
    ), "the withheld third spouse must carry the note on the spouse side too"
    # Slice verification: the withhold is not silent -- one INFO line names
    # the withheld edge and both endpoints, matching the spouse-withhold
    # vocabulary shared with the M042/S05 split refusal.
    withheld_logs = [
        record.getMessage() for record in caplog.records
        if record.levelno == logging.INFO
        and "Not linking" in record.getMessage()
        and "already linked to 2 distinct spouses" in record.getMessage()
    ]
    assert withheld_logs, "the withheld third spouse must emit an INFO log line"
    assert any(
        "Barbara Tannenberg" in line and "August Quellenfeld" in line
        for line in withheld_logs
    ), f"the INFO line must name both endpoints, got {withheld_logs}"


def test_repeat_spouse_evidence_at_the_cap_is_not_withheld():
    """The cap fires only for a NEW distinct spouse id. A document that
    repeats a union already recorded (same spouse identity, second evidence
    source) must not be withheld or annotated -- there is no third
    identity, so preserving the edge is required."""
    graph = PersonGraph()
    _replay(
        graph, *_HUSBAND, _SHEET_THREE_WIVES_1,
        birth_year="1 Jan 1856", birth_place="Arzis", url="https://example.invalid/s05_c1.txt",
    )
    _replay(graph, *_HUSBAND, _SHEET_THREE_WIVES_2, url="https://example.invalid/s05_c2.txt")
    # Replay the Marta union a second time: same spouse id, new evidence.
    _replay(graph, *_HUSBAND, _SHEET_THREE_WIVES_1, url="https://example.invalid/s05_c1_repeat.txt")

    husbands = _named(graph, *_HUSBAND)
    assert len(husbands) == 1, "repeat evidence must not create or split identity"
    husband = husbands[0]
    assert len(graph.spouses_of(husband.id)) == 2, (
        "the repeat evidence edge must keep the two recorded unions"
    )
    assert not any(
        "already linked to 2 distinct spouses" in note for note in husband.notes
    ), "a duplicate-evidence spouse edge must not be withheld by the cap"
    marta = next(
        p for p in graph.people()
        if p.primary_given == "Marta" and p.primary_surname == "Moosbeck"
    )
    assert not any(
        "already linked to 2 distinct spouses" in note for note in marta.notes
    ), "a duplicate-evidence spouse edge must not annotate the spouse side"


# ---------------------------------------------------------------------------
# INV-03: no split justified over the other side -> withhold with a note
# ---------------------------------------------------------------------------

_DOC_AMBIGUOUS_M = (
    "husband:  Quellenfeld   August     1 Jan 1856 Arzis\n"
    "wife:     Moosbeck      Marta      1 Jan 1858 Arzis\n"
    "children:               Friedrich  1 Jan 1878 Arzis\n"
    "                        Jakob      1 Jan 1885 Arzis\n"
)
_DOC_AMBIGUOUS_OTHER_COUPLE = (
    "husband:  Bergmann      Konrad     1 Jan 1850 Arzis\n"
    "wife:     Tannenberg    Amalie     1 Jan 1860 Arzis\n"
    "children:               Wilhelm    1 Jan 1879 Arzis\n"
    "                        Bernhard   1 Jan 1886 Arzis\n"
)
_DOC_AMBIGUOUS_TOGETHER = (
    "husband:  Quellenfeld   August\n"
    "wife:     Tannenberg    Amalie\n"
    "children:               Erwin      1 Jan 1882 Arzis\n"
    "                        Otto       1 Jan 1884 Arzis\n"
)


def test_ambiguous_overlap_on_both_sides_withholds_the_spouse_edge_with_a_note():
    graph = PersonGraph()
    _replay(
        graph, *_HUSBAND, _DOC_AMBIGUOUS_M,
        birth_year="1 Jan 1856", birth_place="Arzis", url="https://example.invalid/s05_w1.txt",
    )
    _replay(
        graph, *_WIFE_2, _DOC_AMBIGUOUS_OTHER_COUPLE,
        birth_year="1 Jan 1860", birth_place="Arzis", url="https://example.invalid/s05_w2.txt",
    )
    _replay(graph, *_HUSBAND, _DOC_AMBIGUOUS_TOGETHER, url="https://example.invalid/s05_w3.txt")

    # Non-vacuity: both people really carry their own earlier union.
    assert len(_named(graph, *_HUSBAND)) == 1
    assert len(_named(graph, *_WIFE_2)) == 1
    august = _named(graph, *_HUSBAND)[0]
    amalie = _named(graph, *_WIFE_2)[0]
    assert {graph.get_person(s).display_name() for s in graph.spouses_of(august.id)} == {
        "Marta Moosbeck"
    }
    assert {graph.get_person(s).display_name() for s in graph.spouses_of(amalie.id)} == {
        "Konrad Bergmann"
    }

    # Neither side is split arbitrarily: the proposed union is withheld and
    # both Person nodes stay (INV-03).
    assert amalie.id not in graph.spouses_of(august.id)
    assert august.id not in graph.spouses_of(amalie.id)
    assert any(
        "overlaps this proposed union" in note for note in august.notes
    ), "the withheld spouse edge must carry an explicit note"
    assert any(
        "overlaps this proposed union" in note for note in amalie.notes
    ), "the withheld spouse edge must carry an explicit note on both endpoints"


# ---------------------------------------------------------------------------
# The grandparent-spouse path shares the same resolution
# ---------------------------------------------------------------------------

# Grandparent sheet: the searched subject (August, BARE) is the father row of
# the sheet's husband Otto. Its grandparent parent-child fact gives Otto the
# pair (August, Amalie), so August's window with Amalie is {1879} -- inside
# family 1's 1878-1880 window. The spouse candidate is emitted with the
# family_sheet_grandparent_spouse pattern and must go through the same split.
_SHEET_GRANDPARENT = (
    "husband:  Quellenfeld   Otto       1 Jan 1879 Arzis\n"
    "wife:     Bergmann      Lina       1 Jan 1881 Arzis\n"
    "children:               Emil       1 Jan 1905 Arzis\n"
    "father:   Quellenfeld   August\n"
    "mother:   Tannenberg    Amalie     1 Jan 1860 Arzis\n"
)
_SHEET_1_TWO = (
    "husband:  Quellenfeld   August     1 Jan 1856 Arzis\n"
    "wife:     Moosbeck      Marta      1 Jan 1858 Arzis\n"
    "children:               Friedrich  1 Jan 1878 Arzis\n"
    "                        Jakob      1 Feb 1880 Arzis\n"
)


def test_grandparent_spouse_path_uses_the_same_concurrent_window_rule():
    graph = PersonGraph()
    _replay(
        graph, *_HUSBAND, _SHEET_1_TWO,
        birth_year="1 Jan 1856", birth_place="Arzis", url="https://example.invalid/s05_g1.txt",
    )
    _replay(graph, *_HUSBAND, _SHEET_GRANDPARENT, url="https://example.invalid/s05_g2.txt")

    husbands = _named(graph, *_HUSBAND)
    assert len(husbands) == 2, (
        "the grandparent-spouse path must split the fused husband, not attach a "
        "second concurrent wife"
    )
    first_family = _by_spouse(graph, husbands, _WIFE_1)
    second_family = _by_spouse(graph, husbands, _WIFE_2)
    assert first_family is not None and second_family is not None
    assert first_family.id != second_family.id
    assert _child_givens(graph, first_family) == {"Friedrich", "Jakob"}

    otto = _child_by_given(graph, "Otto")
    assert otto is not None
    assert second_family.id in _parent_ids(graph, otto)
    assert first_family.id not in _parent_ids(graph, otto)

    # The edge that produced the split really came from the grandparent
    # spouse pattern (the shared relatives-loop spouse branch).
    patterns = {
        rel.evidence.pattern_name for rel in graph.relationships()
        if rel.type == "spouse"
        and {rel.person_a, rel.person_b} == {second_family.id, _named(graph, *_WIFE_2)[0].id}
    }
    assert "family_sheet_grandparent_spouse" in patterns


# ---------------------------------------------------------------------------
# M060/S03 (T02): the document's relatives follow the subject ROW's own
# birth data when it resolves to an already-existing same-named identity
# ---------------------------------------------------------------------------
#
# The measured shape: the queue only stores (given, surname), so the visited
# node is the DEFAULT identity under the name (born 1882 here). This
# document's own subject row states 1888 -- inside
# CONFLICTING_YEAR_GAP_THRESHOLD of 1882, so ``subject_visit_conflict``
# reports nothing and the pre-T02 engine anchored the sheet's relatives at
# the 1882 default. But the 1888 identity already exists (it was split off
# by an earlier hard contradiction), and the facts loop routes the subject
# row's own birth data there through the exact-suffix rule (T01). The
# relatives must follow the fact they were extracted alongside.

_T02_GIVEN, _T02_SURNAME = "Johann", "Dornbrunn"
_T02_SPOUSE = ("Elisabetha", "Tannenberg")

# Grandparent-shaped sheet: the searched subject is the FATHER row, so the
# mother row is emitted as a family_sheet_grandparent_spouse candidate.
_T02_TEPLITZ_SHEET = (
    "husband:  Dornbrunn   Karl       1 Jan 1908 Arzis\n"
    "wife:     Moosbeck    Berta      1 Jan 1910 Arzis\n"
    "children:             Emil       1 Jan 1935 Arzis\n"
    "father:   Dornbrunn   Johann      1 Jan 1888 Arzis\n"
    "mother:   Tannenberg  Elisabetha  1 Jan 1890 Arzis\n"
)
# The reviewed E1 control: the same sheet with the subject row stating no
# birth data at all -- no identity signal, so the visited default anchors.
_T02_TEPLITZ_SHEET_DATA_LESS = (
    "husband:  Dornbrunn   Karl       1 Jan 1908 Arzis\n"
    "wife:     Moosbeck    Berta      1 Jan 1910 Arzis\n"
    "children:             Emil       1 Jan 1935 Arzis\n"
    "father:   Dornbrunn   Johann\n"
    "mother:   Tannenberg  Elisabetha  1 Jan 1890 Arzis\n"
)


def _t02_split_graph() -> tuple[PersonGraph, Person, Person]:
    """The already-split state: an 1882 default identity plus the existing
    1888 identity the earlier contradiction minted. The split itself is
    T01's subject (tests/test_identity_exact_suffix.py); this fixture starts
    from the state the BFS queue's name-only resolution produces."""
    graph = PersonGraph()
    default = graph.get_or_create_person(_T02_GIVEN, _T02_SURNAME, _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="3 May 1882")
    split_off = graph.get_or_create_person(
        _T02_GIVEN, _T02_SURNAME, _VARIANTS, 1, identity_suffix="1888",
    )
    graph.merge_person_attrs(split_off.id, birth_year="1888", birth_place="Arzis")
    return graph, default, split_off


def _t02_replay(graph: PersonGraph, visited: Person, text: str, url: str):
    crawl.process_search_hit(
        graph, visited, _T02_GIVEN, _T02_SURNAME, text, url, 0,
        config=None, variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


def _spouse_of(graph: PersonGraph, given: str, surname: str) -> set[str]:
    person = next(
        (p for p in graph.people() if p.primary_given == given and p.primary_surname == surname),
        None,
    )
    assert person is not None
    return set(graph.spouses_of(person.id))


def test_grandparent_spouse_edge_lands_on_the_resolved_subject_identity(caplog):
    graph, default, split_off = _t02_split_graph()
    caplog.set_level(logging.INFO, logger=_LOG.name)

    _t02_replay(graph, default, _T02_TEPLITZ_SHEET, "https://example.invalid/t02_gp.txt")

    # No new identity: the subject row's own data routed to the existing
    # 1888 node, and the spouse edge followed it there.
    assert len(_named(graph, _T02_GIVEN, _T02_SURNAME)) == 2
    assert split_off.id in _spouse_of(graph, *_T02_SPOUSE), (
        "the grandparent-spouse edge must land on the identity the subject "
        "row's own 1888 birth data resolved to"
    )
    assert default.id not in _spouse_of(graph, *_T02_SPOUSE), (
        "the 1882 default must not collect the 1888 identity's spouse"
    )
    # Observability: the re-anchor is one explicit INFO line.
    assert any(
        "routing this document's relatives there" in record.getMessage()
        for record in caplog.records
        if record.levelno == logging.INFO
    ), "the relative re-anchor must be visible in the run log"
    # Nothing was contradicted, so the default keeps no visit-conflict note.
    assert not any(
        "not linked to this person" in note for note in default.notes
    ), "a non-conflicting exact-suffix anchor must not write an INV-03 conflict note"


def test_data_less_subject_row_keeps_the_visited_default_anchor():
    """The reviewed E1 control: a subject row with no birth data of its own
    carries no identity signal, so the old default anchoring is unchanged."""
    graph, default, split_off = _t02_split_graph()

    _t02_replay(
        graph, default, _T02_TEPLITZ_SHEET_DATA_LESS,
        "https://example.invalid/t02_gp_dataless.txt",
    )

    assert len(_named(graph, _T02_GIVEN, _T02_SURNAME)) == 2
    assert default.id in _spouse_of(graph, *_T02_SPOUSE), (
        "a data-less subject row must still anchor at the visited default"
    )
    assert split_off.id not in _spouse_of(graph, *_T02_SPOUSE)


# A document that names TWO rows matching the searched name -- one sheet's
# husband, another sheet's child in a same-surnamed family -- that resolve to
# different same-named identities. Which identity the document's relatives
# belong to is the document's own ambiguity, so the anchor signal is dropped
# and the visited default keeps them (INV-02: never guess between two real
# people). This is the shape the Friedrich two-sheet fixture has (an adult and
# his same-named nephew/grandson in one compilation).
_T02_AMBIGUOUS_SHEET = (
    "husband:  Dornbrunn   Johann      1 Jan 1888 Arzis\n"
    "wife:     Tannenberg  Elisabetha  1 Jan 1890 Arzis\n"
    "\n"
    "husband:  Dornbrunn   Karl        1 Jan 1860 Arzis\n"
    "wife:     Bergmann    Berta       1 Jan 1862 Arzis\n"
    "children:             Johann      1 Jan 1914 Arzis\n"
)


def test_two_subject_rows_resolving_elsewhere_keep_the_visited_default_anchor():
    graph, default, split_off = _t02_split_graph()

    _t02_replay(graph, default, _T02_AMBIGUOUS_SHEET, "https://example.invalid/t02_amb.txt")

    spouses = _spouse_of(graph, *_T02_SPOUSE)
    assert default.id in spouses, (
        "an ambiguous document (two matching subject rows, two identities) must "
        "keep the historic visited-node anchor"
    )
    assert split_off.id not in spouses


# ---------------------------------------------------------------------------
# M080/S02 (T02): the data-less chronological gate on the APPLY path
# ---------------------------------------------------------------------------
#
# The document path's spouse candidates carry a marriage year or enough
# structured data for ``sanity.check_marriage``; a review-store SPOUSE
# candidate that states neither a marriage year nor either person's birth
# data has only the two resolved Person years to go on. When those are a
# biological generation apart the union is withheld (INV-03: edge only, both
# people stay, a reviewable note on each endpoint), never fused onto the
# same-named spouse of another generation. Everything here runs through the
# real ``apply_accepted_candidates`` seam.

_GAP_SPOUSE_URL = "https://example.invalid/s05_gap_spouse.txt"
_GAP_SPOUSE_SNIPPET = "Johann Mueller | Anna Weber | Arzis"


def _gap_spouse_candidate(**overrides) -> CandidateFact:
    """A SPOUSE row stating no marriage year and no birth data of its own."""
    fields = dict(
        format="SPOUSE",
        kind="spouse",
        role="husband",
        subject_name="Johann Mueller",
        relative_name="Anna Weber",
        document_url=_GAP_SPOUSE_URL,
        row_index=0,
        evidence_snippet=_GAP_SPOUSE_SNIPPET,
    )
    fields.update(overrides)
    return CandidateFact(**fields)


def _accepted_store(tmp_path, fact: CandidateFact) -> CandidateStore:
    store = CandidateStore(tmp_path / "candidates.jsonl")
    store.record_candidate(fact)
    store.set_status(candidate_stable_id(fact), "accepted")
    return store


def _spouse_gap_graph(subject_year: str | None, relative_year: str | None):
    graph = PersonGraph()
    subject = graph.get_or_create_person("Johann", "Mueller", _VARIANTS, 0)
    graph.merge_person_attrs(subject.id, birth_year=subject_year)
    relative = graph.get_or_create_person("Anna", "Weber", _VARIANTS, 0)
    graph.merge_person_attrs(relative.id, birth_year=relative_year)
    return graph, subject, relative


def _chronological_ledger_lines(caplog) -> list[str]:
    return [
        record.getMessage() for record in caplog.records
        if "[candidate-ledger]" in record.getMessage()
        and "decision=withhold" in record.getMessage()
        and "reason=chronological-gap" in record.getMessage()
    ]


def test_data_less_spouse_candidate_with_a_generation_gap_is_withheld(tmp_path, caplog):
    """The E5 Johann Mueller shape: an undated union whose resolved birth
    years are 64 years apart is not one marriage. The edge is withheld, both
    Person nodes stay, both carry the reviewable note, and one name-free
    ledger line records the decision."""
    graph, subject, relative = _spouse_gap_graph("1874", "1810")
    fact = _gap_spouse_candidate()
    store = _accepted_store(tmp_path, fact)

    with caplog.at_level(logging.DEBUG, logger=_LOG.name):
        result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.withheld
    assert outcome.code == crawl.CANDIDATE_WITHHOLD_SPOUSE_BIRTH_GAP
    assert outcome.decision == crawl.CANDIDATE_APPLY_WITHHELD
    assert not list(graph.relationships()), "no FAMS edge may be added"

    # INV-03: the failed check rejects the edge, never the person.
    assert {person.id for person in graph.people()} == {subject.id, relative.id}
    for person in (subject, relative):
        assert any(
            "Not linked as spouse" in note
            and "no marriage year" in note
            and "years apart" in note
            for note in person.notes
        ), f"the withheld edge must carry its note on {person.id}"

    # Slice verification: one ledger line naming the reason and the two ids,
    # and never a name, year or snippet (INV-05 / the M050 convention).
    lines = _chronological_ledger_lines(caplog)
    assert len(lines) == 1, lines
    (line,) = lines
    assert f"subject={subject.id}" in line
    assert f"relative={relative.id}" in line
    for forbidden in (
        "Johann", "Mueller", "Anna", "Weber",
        "1874", "1810", _GAP_SPOUSE_SNIPPET,
    ):
        assert forbidden not in line, f"{forbidden!r} leaked into the ledger line"


def test_data_less_spouse_candidate_with_plausible_years_is_not_withheld(tmp_path):
    """Non-vacuity: a data-less union 6 years apart is plausible and stays."""
    graph, subject, relative = _spouse_gap_graph("1874", "1880")
    fact = _gap_spouse_candidate()
    store = _accepted_store(tmp_path, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.applied
    assert outcome.decision == crawl.CANDIDATE_APPLY_APPLIED
    (rel,) = list(graph.relationships())
    assert rel.type == "spouse"
    assert {rel.person_a, rel.person_b} == {subject.id, relative.id}
    assert all(not person.notes for person in graph.people())


def test_spouse_candidate_with_stated_birth_data_is_not_withheld_by_the_gate(tmp_path):
    """A candidate whose row states both birth years is corroborated: the
    years agree with the graph, so the union is applied and the gate leaves
    no note behind."""
    graph, subject, relative = _spouse_gap_graph("1874", "1880")
    fact = _gap_spouse_candidate(
        subject_birth_year=1874, relative_birth_year=1880,
    )
    store = _accepted_store(tmp_path, fact)

    result = crawl.apply_accepted_candidates(graph, store, _VARIANTS, _LOG)

    (outcome,) = result.applied
    assert outcome.decision == crawl.CANDIDATE_APPLY_APPLIED
    assert len(list(graph.relationships())) == 1
    assert all(not person.notes for person in graph.people())
