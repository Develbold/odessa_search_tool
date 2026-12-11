"""Byte-identical extraction regression guard (D-11), extended into the
per-document multi-subject battery (M011/S02 T01).

The original two-fixture battery pins ``extract_relatives`` output over
the synthetic ``tests/fixtures/`` corpus in a committed golden file, and
fails loudly rather than passing vacuously if that coverage ever drops
to zero. S02's refactor builds ONE shared per-document parse/scan/index
pass per document, so the bytes must be pinned over the exact shapes the
refactor risks regressing -- all pinned against the CURRENT (pre-
refactor) tree, before any refactor lands:

* the INV-01 multi-family shape -- one two-family document read by FIVE
  different subjects (the sheet-1 husband, the sheet-2 wife, the
  sheet-2 child, the sheet-1 grandparent, and the cross-sheet
  same-name Gustav, who is sheet 1's grandparent row AND sheet 2's
  husband at once). Same doc, five subject-relative readings: this is
  the boundary a shared per-document index must not disturb.
* a parseable REG-FM register read by a subject with multiple
  same-name rows (each row keeps its own emitted fact) and read by a
  subject its text never mentions (empty output as a negative pin).
* a death-kind register whose rows route their when-blob to the death
  fields, never the birth slots (T03's contract, at the golden level).
* a snippet-vs-full pair over the SAME register text -- the header
  line alone and the full document -- as two distinct golden keys
  (D-01's text-keyed discipline, proven at the output level).
* a document the subject does not mention at all (windows empty) --
  the no-hit path.

It proves less than the real corpus -- the before/after proof over the
private 243MB cache is the harness in plan 01-02, run locally against
the pre-phase commit -- but the multi-subject coverage above is exactly
what the S02 refactor touches, so byte-identity here plus the wall
record in scripts/measure_extraction_cost.py are the slice's guard.

INV-05 fixture discipline: every name in the synthetic documents below
is from SYNTHETIC_POOL_SURNAMES / SYNTHETIC_POOL_GIVEN (the sanctioned
Karl Stumpp live-test subject is the absent subject, exactly as he is
the existing fixture corpus's subject). The register/death-register
document literals are copies of the literals tests/test_memoization.py
and tests/test_registers_death_kind.py already carry, so no new
row-shaped naming decisions are introduced by this file.

Regenerating the golden file (from the repo root, after a deliberate,
contracted change to extraction output):

    python3 -c "import json, sys; sys.path.insert(0, '.'); \\
        import tests.test_extraction_golden as g; \\
        g.GOLDEN_PATH.write_text(json.dumps(g._generate(), indent='\\t', \\
        ensure_ascii=False) + '\\n', encoding='utf-8')"

The committed contract stays: the two original entries are byte-stable
forever, and any change to extraction output has to be argued and
re-reviewed against this battery, not silently regenerated.
"""

from __future__ import annotations

import json

from scripts.extraction_snapshot import snapshot_extraction

from .conftest import FIXTURES_DIR, load_fixture

GOLDEN_PATH = FIXTURES_DIR / "extraction_golden.json"

# -- synthetic documents for the S02 battery (INV-05: pool names only) ----

# (a) The INV-01 multi-family shape: the literal from
# tests/test_invariants.py's module head (own copy, same names -- both
# files pin the same scenario at different levels). Sheet 1 is the
# Wilhelm Rehberg / Elisabeth Kessler marriage; its father row (Gustav
# Rehberg) is also sheet 2's husband, so one document carries Gustav
# with two different subject-relative readings.
_SYNTHETIC_REHBERG_TWO_SHEETS = (
    "husband:   Rehberg         Wilhelm           11 Mar 1889 Rehberg\n"
    "wife:      Kessler         Elisabeth          2 Sep 1891 Kandel\n"
    "father:    Rehberg         Gustav             4 Jan 1861 Rehberg\n"
    "mother:    Vogt            Christine          9 Apr 1864 Sarata\n"
    "\n"
    "husband:   Rehberg         Gustav             4 Jan 1861 Rehberg    m. 3 Jun 1885 in Rehberg\n"
    "wife:      Baumann         Rosine             6 Jul 1863 Sarata\n"
    "children:                  Emil              17 Oct 1887 Rehberg\n"
    "father:    Rehberg         Konrad            15 Feb 1832 Rehberg\n"
    "mother:    Adler           Barbara           20 Nov 1835 Kandel\n"
)

# (b) The REG-FM register: the column geometry (header + row alignment
# that actually parses) copied from tests/test_memoization.py's
# _REGISTER_DOC literal; one extra "Steinmark, Lydia" row appended (same
# alignment, its own birth data) so the matched subject has multiple
# same-name rows -- the per-row fact shape the S02 shared register
# identity map must not disturb.
_SYNTHETIC_REGISTER_FULL = """Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
Steinmark, Lydia               2 May 1911 Friedental    Friedrich       Quellenfeld, Christiana  2766533/1 14
"""

# (d) The D-01 snippet-vs-full pair: the register document's header line
# alone (tests/test_memoization.py's _REGISTER_SNIPPET precedent), held
# as its own text entry beside the full document above. Derived from the
# same literal so the pair can never drift into two different documents.
_SYNTHETIC_REGISTER_SNIPPET = (
    _SYNTHETIC_REGISTER_FULL.splitlines()[2] + "\n"
)

# (c) The death-kind register: the literal from
# tests/test_registers_death_kind.py (weber/dornbrunn/steinmark/
# quellenfeld synthetic rows), whose when-blobs route to the DEATH
# fields, never the birth slots.
_SYNTHETIC_DEATH_REGISTER = """Neu Arcis Death Records, 1850-1860 (R. Vennhaus)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Weber, Friedrich             29 Sep 1853 Arzis         Friedrich       Mueller, Christina      1766533/1 14
Weber, Otto                   2 Mar 1854 Arzis         Friedrich       Mueller, Christina      1766533/1 14
Weber, Amalie                14 Nov 1855 Arzis         Friedrich       Mueller, Christina      1766533/1 14
Dornbrunn, Jakob             28 Dec 1856 Arzis         Adam            Quellmoor, Eva          1766532/1 109
Steinmark, Magdalene         18 Jan 1858 Arzis         Friedrich       Quellenfeld, Christiana 2766533/1 14
Quellenfeld, Christiana      23 Jun 1858 Arzis         Peter                                    2766533/1 14
"""

# The absent subject (entries b-full and e): the sanctioned
# docs/test_subjects.md live-test figure, used exactly the way the two
# original fixture entries already use him -- nowhere inside a
# document's text, so nothing he reads emits anything.
_SYNTHETIC_DOCS = {
    "synthetic_rehberg_two_sheets": _SYNTHETIC_REHBERG_TWO_SHEETS,
    "synthetic_register_full": _SYNTHETIC_REGISTER_FULL,
    "synthetic_register_snippet": _SYNTHETIC_REGISTER_SNIPPET,
    "synthetic_death_register": _SYNTHETIC_DEATH_REGISTER,
}

# -- the battery ----------------------------------------------------------
#
# (doc_id, given, surname); doc_id names a tests/fixtures/*.txt loader key
# (the two original entries, whose serialized output must stay byte-
# identical) or a key into _SYNTHETIC_DOCS (this task's additions). The
# key scheme extends the original "{fixture}|{given}|{surname}" pattern
# with the stable doc id in the fixture-name slot.
GOLDEN_SUBJECTS = [
    # -- the two original entries (contract: byte-identical forever) --
    ("document_family_group_sheet.txt", "Karl", "Stumpp"),
    ("document_german_narrative.txt", "Katharina", "Mustermann"),
    # -- (a) INV-01: one two-family document, FIVE subject-relative --
    # -- readings, each its own golden key --
    ("synthetic_rehberg_two_sheets", "Wilhelm", "Rehberg"),
    ("synthetic_rehberg_two_sheets", "Rosine", "Baumann"),
    ("synthetic_rehberg_two_sheets", "Emil", "Rehberg"),
    ("synthetic_rehberg_two_sheets", "Christine", "Vogt"),
    ("synthetic_rehberg_two_sheets", "Gustav", "Rehberg"),
    # -- (b) register: matched subject with multiple same-name rows, --
    # -- and the absent-subject negative pin (empty output) --
    ("synthetic_register_full", "Lydia", "Steinmark"),
    ("synthetic_register_full", "Karl", "Stumpp"),
    # -- (d) the same register's header-line-only snippet under the --
    # -- same subject: a second, distinct key (D-01 text-keyed pair) --
    ("synthetic_register_snippet", "Lydia", "Steinmark"),
    # -- (c) death-kind register, read by the subject its rows name --
    ("synthetic_death_register", "Friedrich", "Weber"),
    # -- (e) no-hit path: a family-sheet document the subject never --
    # -- mentions at all (windows empty) --
    ("synthetic_rehberg_two_sheets", "Karl", "Stumpp"),
]

_ABSENT_GIVEN = "Karl"
_ABSENT_SURNAME = "Stumpp"

# The five subjects of entry (a), one shared doc id: the INV-01 battery's
# spine, and the boundary downstream slices must keep byte-identical.
_MULTI_FAMILY_DOC_ID = "synthetic_rehberg_two_sheets"
_MULTI_FAMILY_SUBJECTS = (
    ("Wilhelm", "Rehberg"),   # sheet 1's husband
    ("Rosine", "Baumann"),    # sheet 2's wife
    ("Emil", "Rehberg"),      # sheet 2's child (surname via family fallback)
    ("Christine", "Vogt"),    # sheet 1's grandparent (father row ... mother)
    ("Gustav", "Rehberg"),    # sheet 1's father row AND sheet 2's husband
)


def _doc(doc_id: str) -> tuple[str, str]:
    """(document_text, document_url) for a golden entry's doc id."""
    if doc_id.endswith(".txt"):
        # The original fixture-file entries keep their URL shape (the
        # fixture name IS the url suffix), which is what the committed
        # golden bytes were generated with.
        return load_fixture(doc_id), f"https://example.invalid/{doc_id}"
    return _SYNTHETIC_DOCS[doc_id], f"https://example.invalid/{doc_id}.txt"


def _generate() -> dict[str, str]:
    generated = {}
    for doc_id, given, surname in GOLDEN_SUBJECTS:
        text, url = _doc(doc_id)
        generated[f"{doc_id}|{given}|{surname}"] = snapshot_extraction(
            text, given, surname, url
        )
    return generated


def test_extraction_output_matches_golden():
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    generated = _generate()
    for key, expected in golden.items():
        assert generated.get(key) == expected, f"extraction output changed for {key}"


def test_golden_coverage_is_not_vacuous():
    # A golden file that covered zero fixtures, or an entry that quietly
    # stopped being generated, must fail here rather than reporting
    # agreement over nothing.
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    generated = _generate()
    assert set(golden) == set(generated)
    assert len(golden) == len(GOLDEN_SUBJECTS)


def test_the_two_original_fixture_entries_stay_in_the_battery():
    # The pre-S02 contract: the original two fixture-file entries keep
    # their original keys and stay golden, whatever else gets added.
    assert ("document_family_group_sheet.txt", "Karl", "Stumpp") in GOLDEN_SUBJECTS
    assert ("document_german_narrative.txt", "Katharina", "Mustermann") in GOLDEN_SUBJECTS
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    assert "document_family_group_sheet.txt|Karl|Stumpp" in golden
    assert "document_german_narrative.txt|Katharina|Mustermann" in golden


def test_the_multi_family_document_is_golden_per_subject():
    # (a) The INV-01 battery's spine: one doc id read by all five
    # subjects, every reading a distinct golden key.
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    for given, surname in _MULTI_FAMILY_SUBJECTS:
        key = f"{_MULTI_FAMILY_DOC_ID}|{given}|{surname}"
        assert key in golden, f"missing the INV-01 multi-subject pin {key}"


def test_the_cross_sheet_subject_sees_both_sheets_only_relative_to_himself():
    # (a) The strongest one-line INV-01 statement in the battery, at the
    # generated (not only committed) level: Gustav -- sheet 1's father
    # row and sheet 2's husband at once -- sees facts from BOTH sheets
    # (his own married couple, his son Emil, his parents Konrad/Barbara
    # from sheet 2 AND his son Wilhelm's sheet-1 family), while the
    # sheet-2-only subjects (Rosine, Emil) never see sheet 1's rows and
    # the sheet-1 husband never sees sheet 2's family.
    generated = _generate()

    def _names(key):
        d = json.loads(generated[f"{_MULTI_FAMILY_DOC_ID}|{key}"])
        return {f["raw_name"] for f in d["person_facts"]}

    gustav = _names("Gustav|Rehberg")
    assert "Rosine Baumann" in gustav, "sheet 2's wife must be in Gustav's reading"
    assert "Emil Rehberg" in gustav, "sheet 2's child must be in Gustav's reading"
    assert "Konrad Rehberg" in gustav, "sheet 2's grandparent must be in Gustav's reading"
    assert "Wilhelm Rehberg" in gustav, "sheet 1's row must be in Gustav's reading"
    assert "Christine Vogt" in gustav, "sheet 1's other grandparent as well"
    assert "Elisabeth Kessler" in gustav, "sheet 1's wife completes the cross-sheet reading"

    emil = _names("Emil|Rehberg")
    assert "Gustav Rehberg" in emil and "Rosine Baumann" in emil
    assert "Wilhelm Rehberg" not in emil, "sheet 1's husband is not Emil's fact"
    assert "Christine Vogt" not in emil, "sheet 1's grandparent is not Emil's fact"

    wilhelm = _names("Wilhelm|Rehberg")
    assert "Elisabeth Kessler" in wilhelm and "Gustav Rehberg" in wilhelm
    assert "Rosine Baumann" not in wilhelm, "sheet 2's wife is not Wilhelm's fact"
    assert "Emil Rehberg" not in wilhelm, "sheet 2's child is not Wilhelm's fact"


def test_snippet_and_full_text_pin_distinct_keys():
    # (d) D-01 at the output level: the same subject over the register
    # doc's header-line-only snippet and over the full document are two
    # distinct golden keys -- never one shared entry.
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    assert "synthetic_register_full|Lydia|Steinmark" in golden
    assert "synthetic_register_snippet|Lydia|Steinmark" in golden


def test_register_same_name_rows_each_keep_their_own_fact():
    # (b) The subject's multiple same-name rows: Lydia's two rows (each
    # with its own birth data) must both appear as their own subject
    # facts, with each row's own date on its own fact -- the per-row
    # identity/selection shape the S02 shared register identity map must
    # not disturb.
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    d = json.loads(golden["synthetic_register_full|Lydia|Steinmark"])
    subject_facts = [f for f in d["person_facts"] if f["is_subject"]]
    assert sorted(f["birth_year"] for f in subject_facts) == [
        "2 May 1911", "20 Oct 1904",
    ], subject_facts
    # And the row's stated birth data must NOT ride the death slots.
    assert all(f["death_year"] is None for f in subject_facts)


def test_death_kind_register_pins_the_death_fields():
    # (c) The death register's subject fact carries the row's when-blob
    # as DEATH data (T03's contract), with the birth slots empty.
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    d = json.loads(golden["synthetic_death_register|Friedrich|Weber"])
    deceased = next(f for f in d["person_facts"] if f["is_subject"])
    assert deceased["birth_year"] is None and deceased["birth_place"] is None
    assert deceased["death_year"] == "29 Sep 1853" and deceased["death_place"] == "Arzis"


def test_absent_subject_entries_pin_the_no_hit_path():
    # (b, e) The no-hit pins: the absent subject over the register full
    # text and over the never-mentioning sheet document both emit
    # nothing -- compared against the true empty serialization so a
    # future refactor that starts emitting for a subject the text never
    # mentions fails here, loudly.
    empty = json.dumps(
        json.loads(
            snapshot_extraction("", _ABSENT_GIVEN, _ABSENT_SURNAME, "https://example.invalid/empty.txt")
        ),
        sort_keys=True, ensure_ascii=False,
    )
    golden = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    assert golden["synthetic_register_full|Karl|Stumpp"] == empty
    assert golden["synthetic_rehberg_two_sheets|Karl|Stumpp"] == empty


def test_golden_file_serialization_shape_is_the_committed_convention():
    # The regeneration one-liner in this module's docstring writes
    # json.dumps(indent="\t") + a trailing newline; a regeneration with
    # a different serializer would turn this file's diff into noise
    # across every entry, which this catches in the suite.
    raw = GOLDEN_PATH.read_text(encoding="utf-8")
    golden = json.loads(raw)
    expected = json.dumps(golden, indent="\t", ensure_ascii=False) + "\n"
    assert raw == expected, "golden file must stay on its committed serialization shape"


def test_a_sides_own_row_is_omitted_while_empty_on_the_snapshot_contract():
    """``ParentChildFact``'s two evidence-row fields follow the snapshot's
    additive optional contract: omitted while empty, so every pre-existing
    golden entry keeps its exact bytes. A register row IS its own snippet,
    so its facts carry no side row (the crawl cites the snippet); a
    family-sheet parent row is an isolated row the crawl cites, and the key
    appears for it."""
    register_text, register_url = _doc("synthetic_register_full")
    register = json.loads(
        snapshot_extraction(register_text, "Lydia", "Steinmark", register_url)
    )
    assert register["parent_child_facts"], "the register must carry facts for the check to bite"
    for fact in register["parent_child_facts"]:
        assert "parent_evidence_text" not in fact, fact
        assert "child_evidence_text" not in fact, fact

    sheet_text, sheet_url = _doc("synthetic_rehberg_two_sheets")
    sheet = json.loads(
        snapshot_extraction(sheet_text, "Rosine", "Baumann", sheet_url)
    )
    stated = [f for f in sheet["parent_child_facts"] if "parent_evidence_text" in f]
    assert stated, "a family-sheet fact must carry the parent cell's own row"
    assert all(
        fact["parent_evidence_text"].startswith(
            ("husband:", "wife:", "father:", "mother:")
        )
        for fact in stated
    ), stated