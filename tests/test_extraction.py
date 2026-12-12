import dataclasses
import logging

import pytest

from odessa_tool import crawl
from odessa_tool.extraction import _PersonRow, _split_date_place, extract_relatives, split_full_name
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table
from odessa_tool.parsers_prose_spouse_land import PSLFormat, detect_psl_layout
from .conftest import load_fixture


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Karl Stumpp", ("Karl", "Stumpp")),
        ("Friedrich Stumpp", ("Friedrich", "Stumpp")),
        ("Stumpp, Karl", ("Karl", "Stumpp")),
        ("Stumpp", ("", "Stumpp")),
        # A family-sheet row can carry a spouse cell that is None (the
        # katzbach replay crash) or whitespace-only; both are unsplittable
        # and must yield ("", "") so the marriage-pair loop skips them,
        # rather than crashing on .strip() or on words[-1].
        (None, ("", "")),
        ("   ", ("", "")),
    ],
)
def test_split_full_name(raw, expected):
    assert split_full_name(raw) == expected


def test_split_date_place_recognizes_german_months():
    # German month spellings that don't share an English prefix must split
    # into a date (not fall back to being the whole place).
    for blob, expected in {
        "5 Mai 1901 Neu Arcis": ("5 Mai 1901", "Neu Arcis"),
        "18 März 1830 Neu Arcis": ("18 März 1830", "Neu Arcis"),
        "18 Okt 1830": ("18 Okt 1830", None),
    }.items():
        assert _split_date_place(blob) == expected


def test_extract_relatives_family_group_sheet_labels():
    text = load_fixture("document_family_group_sheet.txt")
    result = extract_relatives(text, "Karl", "Stumpp", "https://odessa3.org/collections/families/stumpp.txt")

    by_pattern = {c.pattern_name: c for c in result.relatives}
    assert by_pattern["label_father"].raw_name == "Friedrich Stumpp"
    assert by_pattern["label_father"].relation_type == "parent-child"
    assert by_pattern["label_mother"].raw_name == "Christine Krieger"
    assert by_pattern["label_spouse"].raw_name == "Maria Mueller"
    assert by_pattern["label_spouse"].relation_type == "spouse"

    children_names = {
        c.raw_name for c in result.relatives if c.pattern_name == "label_children"
    }
    assert children_names == {"Hans Stumpp", "Elisabeth Stumpp", "Otto Stumpp"}

    # structured labels are high confidence
    assert all(c.confidence >= 0.85 for c in result.relatives)


def test_extract_relatives_german_narrative():
    text = load_fixture("document_german_narrative.txt")
    result = extract_relatives(text, "Katharina", "Mustermann", "https://odessa3.org/collections/church/friedenstal.txt")

    by_pattern = {c.pattern_name: c for c in result.relatives}
    assert by_pattern["de_tochter_der"].raw_name == "Johann Mustermann"
    assert by_pattern["de_schwester_von"].raw_name == "Anna Mustermann"
    assert result.self_surname_aliases == ["Musterfrau"]  # from "geb. Musterfrau"


def test_extract_relatives_narrative_wife_and_son_of():
    text = "Karl Stumpp, son of Friedrich Stumpp, was married to Maria Mueller in 1920."
    result = extract_relatives(text, "Karl", "Stumpp", "https://example.invalid/doc.txt")

    by_pattern = {c.pattern_name: c for c in result.relatives}
    assert by_pattern["en_son_of"].raw_name == "Friedrich Stumpp"
    assert by_pattern["en_married"].raw_name == "Maria Mueller"


def test_extract_relatives_narrative_name_stops_at_the_end_of_the_line():
    # Real rows from bipart3.txt. Karl Tannberg is the son of Jakob
    # TANNBERG -- the surname is in his own row's first column, not on
    # the page. Boris Farnmoor is a different man in the next record.
    # A name pattern that treats the newline as ordinary whitespace runs
    # off the end of the row and takes his surname, inventing "Jakob
    # Farnmoor" and hanging a real parent-child edge off him.
    text = (
        "TANNBERG, Karl        1861   97  249 2767876-2  Friedenstal  (Neusatz) son of Jakob\n"
        "FARNMOOR, Boris              92   35  2768086-1  Hoffnungstal\n"
    )
    result = extract_relatives(text, "Karl", "Tannberg", "https://example.invalid/bipart3.txt")

    assert not any("farnmoor" in c.raw_name.lower() for c in result.relatives)


def test_extract_relatives_narrative_name_still_spans_spaces_on_one_line():
    # The line-break guard must not stop a name being several words wide.
    text = "Karl Steinmark, son of Johann Gottlieb Steinmark, born 1861.\n"
    result = extract_relatives(text, "Karl", "Steinmark", "https://example.invalid/doc.txt")

    by_pattern = {c.pattern_name: c for c in result.relatives}
    assert by_pattern["en_son_of"].raw_name == "Johann Gottlieb Steinmark"


def test_extract_relatives_ignores_unrelated_blocks():
    text = (
        "Karl Stumpp was born in 1896.\n\n"
        "Unrelated paragraph about a different family entirely: "
        "son of Peter Placeholder, wife of Petra Placeholder.\n\n"
        "Karl Stumpp died in 1982."
    )
    result = extract_relatives(text, "Karl", "Stumpp", "https://example.invalid/doc.txt")
    names = {c.raw_name for c in result.relatives}
    # the unrelated paragraph is two blocks away from both Karl-Stumpp
    # mentions and outside the +/-1..3 block context window
    assert "Peter Placeholder" not in names
    assert "Petra Placeholder" not in names


def test_extract_relatives_requires_both_given_and_surname_in_large_flat_files():
    # Real ODESSA extraction files are often one huge table with no blank
    # lines at all. A common given name ("Karl") or surname ("Stumpp")
    # can occur many times totally unrelated to the actual search
    # subject -- matching a line on either alone (instead of requiring
    # both together) would spawn a false context window on every such
    # coincidental occurrence, several lines away from the real match.
    lines = [
        "Introduction filler with no relevant names at all.",
        "married to Woltried Sterbbrook said Karl Weber in his memoir.",  # "Karl" only -- unrelated Karl Weber, not our subject
        "Filler line one without any relevant names.",
        "Filler line two without any relevant names.",
        "Filler line three without any relevant names.",
        "Filler line four without any relevant names.",
        "Karl Stumpp was married to Maria Mueller in 1920.",  # the real subject -- both given and surname
    ]
    result = extract_relatives("\n".join(lines), "Karl", "Stumpp", "https://example.invalid/doc.txt")
    names = {c.raw_name for c in result.relatives}
    assert "Woltried Sterbbrook" not in names
    assert "Maria Mueller" in names  # the real match must still be found


def test_extract_relatives_rejects_death_note_split_off_a_comma():
    # Real odessa3.org format: a child-list row's own internal comma
    # separates that child's marriage note from their death note, e.g.
    # "Anna Maria ... m. Georg Sternfeld, d. in Wittenberg" -- naive
    # comma-splitting on the CHILDREN: line must not turn "d. in
    # Wittenberg" into a fake second child.
    text = (
        "husband:   Widmer          Christian        11 Dec 1853 Wittenberg\n"
        "wife:      Moosbeck         Anna Maria        5 Apr 1856 Wittenberg\n"
        "children:  Rosine                       Wittenberg         m. Johann Morgenbach, d. in Wittenberg\n"
    )
    result = extract_relatives(text, "Christian", "Widmer", "https://example.invalid/albotak.txt")
    names = {c.raw_name for c in result.relatives}
    assert not any(n.lower().startswith("d. in") for n in names)
    assert "Wittenberg" not in names


def test_extract_relatives_rejects_oversized_paragraph_as_one_window():
    # A multi-thousand-line ODESSA extraction table sometimes has only
    # one or two incidental blank lines in the whole file (e.g.
    # separating a header from the data), which would otherwise make
    # "the rest of the file" look like one giant "paragraph". A single
    # incidental subject mention anywhere in it must not turn the entire
    # remainder of the document into one window -- that's how an
    # unrelated "X married Y" elsewhere in the table got misattributed
    # to the search subject in live testing.
    header = "Last, First    D/M   Born   Place   Father   Mother   Film#   Remarks\n"
    unrelated_rows = "\n".join(
        f"Filler, Person{i}          19{i:02d} Somewhere          16-R57/{i}"
        for i in range(30)
    )
    real_row = "Farnwald, Magdaline   18 Jul 1881 Schabolat   Adam   Stumpp, Elisabeth   m Karl Stumpp 1907\n"
    unrelated_married_row = "Heidebrunn, Rosina   16 Feb 1888 Paris   Ferdinand   Vennbruch, Dorothea   married Andreas Silberaue 30 Nov 1909\n"
    # one blank line total in the whole document -- just after the header
    text = header + "\n" + unrelated_rows + "\n" + real_row + unrelated_rows + "\n" + unrelated_married_row + unrelated_rows

    result = extract_relatives(text, "Karl", "Stumpp", "https://example.invalid/big.txt")
    names = {c.raw_name for c in result.relatives}
    assert "Andreas Silberaue" not in names


def test_extract_relatives_rejects_fixed_width_table_rows_as_names():
    # Real odessa3.org "Koblenz extraction" family tables reuse
    # "husband:"/"wife:"/"children:"/"father:"/"mother:" as row labels in
    # a fixed-width table, where the label is followed by a whole data
    # row (dates, places, remarks), not a clean name. label_spouse would
    # otherwise treat "husband:"/"wife:" lines as SPOUSE: <name> and
    # queue up garbage people from the raw row text.
    text = (
        "husband:   Farnwald         Adam              10 Aug 1846 Alexanderhilf         d. 1912 in Pawlowka\n"
        "wife:      Stumpp          Elisabetha        24 Feb 1849 Neuburg               d. 16 Aug 1931 in Pawlowka\n"
        "children:                  Magdaline                                          m. Karl Stumpp\n"
        "father:    Farnwald         Johann Adam\n"
        "mother:    no entry\n"
    )
    result = extract_relatives(text, "Karl", "Stumpp", "https://example.invalid/doc.txt")
    for candidate in result.relatives:
        assert len(candidate.raw_name) <= 60
        assert "  " not in candidate.raw_name
        assert not any(ch.isdigit() for ch in candidate.raw_name)


def test_extract_relatives_rejects_a_remark_in_the_name_cell():
    # A father:/mother: row whose name cell was left blank and a death
    # remark slid into it ("d. in <place>") must not mint a person named
    # by that remark -- the failure the "d. in Krasna" export showed. The
    # guard blanks the remark-shaped cell and the partial-name path rejects
    # what remains.
    text = (
        "husband:   Tannberg       Gottlieb          15 Dec 1904 Friedenstal\n"
        "wife:      Dornbrunn      Anna              20 Oct 1904 Wittenberg\n"
        "children:                  Otto              16 Aug 1926 Friedenstal\n"
        "father:    d. in Wittenberg\n"
    )
    result = extract_relatives(text, "Gottlieb", "Tannberg", "https://example.invalid/doc.txt")
    for pf in result.person_facts:
        raw = (pf.explicit_parts[0] or pf.explicit_parts[1]) if pf.explicit_parts else pf.raw_name
        assert raw and not raw.startswith("d. "), pf


def test_extract_relatives_reports_a_name_free_debug_line_when_a_name_cell_is_blanked(caplog):
    # M077/S01 observability: a remark-shaped name cell that is blanked is
    # counted once per document, and the DEBUG line carries no name or
    # place string (INV-05 review discipline).
    text = (
        "husband:   Tannberg       Gottlieb          15 Dec 1904 Friedenstal\n"
        "wife:      Dornbrunn      Anna              20 Oct 1904 Wittenberg\n"
        "children:                  Otto              16 Aug 1926 Friedenstal\n"
        "father:    Tannberg       d. in Krasna\n"
    )
    with caplog.at_level(logging.DEBUG, logger="odessa_tool.extraction"):
        extract_relatives(text, "Gottlieb", "Tannberg", "https://example.invalid/doc.txt")
    logged = caplog.text
    assert "[name-cell] remark_blanked=1" in logged
    # Name-free: neither the blanked remark fragment nor the subject names leak.
    assert "Krasna" not in logged
    assert "Gottlieb" not in logged
    assert "Tannberg" not in logged


def test_extract_relatives_empty_text_returns_empty_result():
    result = extract_relatives("", "Karl", "Stumpp", "")
    assert result.relatives == []
    assert result.self_surname_aliases == []


_Siedstift_SHEET = (
    "husband:   Tannberg       Gottlieb          15 Dec 1904 Friedenstal   m. 1 May 1925 in Friedenstal\n"
    "wife:      Steinmark        Lydia             20 Oct 1904 Neu Arzis\n"
    "children:                  Otto              16 Aug 1926 Friedenstal\n"
    "                           Emma              15 May 1929 Friedenstal           d. 1929\n"
    "father:    Tannberg       Karl               1 Mar 1860 Friedenstal           d. 1923 in Friedenstal\n"
    "mother:    Kienholz          Katharina         22 Sep 1880 Neusatz               d. in Neu Friedenstal\n"
    "father:    Steinmark        Friedrich         28 Jun 1880                       d. Jul 1931 in Friedenstal\n"
    "mother:    Quellenfeld            Christiana        23 Jun 1881 Neu Arzis\n"
)


def test_extract_relatives_infers_sex_from_husband_wife_labels():
    result = extract_relatives(_Siedstift_SHEET, "Lydia", "Steinmark", "https://example.invalid/doc.txt")
    sex_by_name = {pf.raw_name: pf.sex for pf in result.person_facts}
    assert sex_by_name["Gottlieb Tannberg"] == "M"
    assert sex_by_name["Lydia Steinmark"] == "F"
    # children's sex isn't inferable from a family sheet -- must stay unknown
    assert sex_by_name["Otto Tannberg"] is None


def test_extract_relatives_links_both_parents_to_every_child_regardless_of_subject():
    # Real-world bug: when the crawl subject only matches the wife's row,
    # the children must still get linked to the husband too, not just to
    # the subject -- this doesn't depend on ever separately crawling the
    # husband as his own subject on this same document.
    for subject_given, subject_surname in (("Lydia", "Steinmark"), ("Gottlieb", "Tannberg")):
        result = extract_relatives(_Siedstift_SHEET, subject_given, subject_surname, "https://example.invalid/doc.txt")
        pairs = {(pcf.parent_name, pcf.child_name) for pcf in result.parent_child_facts}
        assert ("Gottlieb Tannberg", "Otto Tannberg") in pairs
        assert ("Lydia Steinmark", "Otto Tannberg") in pairs
        assert ("Gottlieb Tannberg", "Emma Tannberg") in pairs
        assert ("Lydia Steinmark", "Emma Tannberg") in pairs


def test_extract_relatives_links_both_spouses_own_parents_regardless_of_subject():
    # Real-world bug: Gottlieb's own parents (father:/mother: rows right
    # after his row) were parsed off the sheet but silently dropped
    # whenever the subject matched the *wife's* row instead of his --
    # only the subject's own side's grandparents ever got linked.
    for subject_given, subject_surname in (("Lydia", "Steinmark"), ("Gottlieb", "Tannberg")):
        result = extract_relatives(_Siedstift_SHEET, subject_given, subject_surname, "https://example.invalid/doc.txt")
        pairs = {(pcf.parent_name, pcf.child_name) for pcf in result.parent_child_facts}
        assert ("Karl Tannberg", "Gottlieb Tannberg") in pairs
        assert ("Katharina Kienholz", "Gottlieb Tannberg") in pairs
        assert ("Friedrich Steinmark", "Lydia Steinmark") in pairs
        assert ("Christiana Quellenfeld", "Lydia Steinmark") in pairs


def test_extract_relatives_recognizes_subject_named_only_as_grandparent():
    # Real-world bug: when the crawl subject appears in this sheet only as
    # a father:/mother: (grandparent) row -- e.g. Katharina Kienholz, named
    # here only as Gottlieb Tannberg's mother -- the whole sheet used to
    # be treated as irrelevant and skipped, silently dropping her own fact,
    # her spouse, and the entire husband/wife/children family this sheet
    # actually describes.
    result = extract_relatives(_Siedstift_SHEET, "Katharina", "Kienholz", "https://example.invalid/doc.txt")

    subject_facts = [pf for pf in result.person_facts if pf.is_subject]
    assert len(subject_facts) == 1
    assert subject_facts[0].raw_name == "Katharina Kienholz"
    assert subject_facts[0].birth_year == "22 Sep 1880"
    assert subject_facts[0].birth_place == "Neusatz"

    spouse = next(c for c in result.relatives if c.raw_name == "Karl Tannberg")
    assert spouse.relation_type == "spouse"
    assert spouse.birth_year == "1 Mar 1860"

    pairs = {(pcf.parent_name, pcf.child_name) for pcf in result.parent_child_facts}
    assert ("Karl Tannberg", "Gottlieb Tannberg") in pairs
    assert ("Katharina Kienholz", "Gottlieb Tannberg") in pairs
    assert ("Gottlieb Tannberg", "Otto Tannberg") in pairs
    assert ("Lydia Steinmark", "Otto Tannberg") in pairs
    assert ("Friedrich Steinmark", "Lydia Steinmark") in pairs
    assert ("Christiana Quellenfeld", "Lydia Steinmark") in pairs


def test_extract_relatives_merges_person_facts_instead_of_keeping_only_the_first():
    # Real-world bug: a large real ODESSA document mentions the same
    # person in more than one family-group sheet -- once as a bare child
    # in their own parents' sheet (a children: row never carries sex),
    # and again, later in the same document, as "wife:"/"husband:" in
    # their own marriage record (which does carry sex). The old dedup
    # kept only the first-seen fact and silently discarded the rest,
    # so whichever fields only the later occurrence had (like sex) were
    # lost even though both occurrences describe the same real person.
    text = (
        # Lydia appears first as a bare child, no sex derivable here.
        "husband:   Mustermann      Peter             1870 Friedenstal\n"
        "wife:      Beispiel        Anna              1875 Friedenstal\n"
        "children:                  Lydia             20 Oct 1904 Neu Arzis\n"
        "\n"
        # ...and again, later in the document, as "wife:" -- sex="F" is
        # only derivable here.
        "husband:   Tannberg       Gottlieb          15 Dec 1904 Friedenstal\n"
        "wife:      Mustermann      Lydia             20 Oct 1904 Neu Arzis\n"
    )
    result = extract_relatives(text, "Lydia", "Mustermann", "https://example.invalid/doc.txt")
    facts_by_name = {pf.raw_name: pf for pf in result.person_facts}
    assert len(facts_by_name) == len(result.person_facts), "must not emit two facts for the same person"
    assert facts_by_name["Lydia Mustermann"].sex == "F"
    assert facts_by_name["Lydia Mustermann"].birth_year == "20 Oct 1904"


def test_extract_relatives_splits_same_named_sons_on_death_before_birth():
    # M032 docs §37 Case 2: a father's sheet lists two same-named sons, the
    # adult (b. 1907) and an infant whose death year (1890) precedes the
    # adult's birth year (1907) -- a physical impossibility the birth-only
    # conflict check misses because the 13y birth gap sits inside the 18y
    # threshold. The cross-row merge used to fuse them first-wins, leaking
    # the infant's death onto the adult. Now the death-before-birth signal
    # splits them at extraction time.
    text = (
        "husband:   Quellenfeld      Karl             1 Jan 1850 Arzis\n"
        "wife:      Moosbeck         Anna             1 Jan 1855 Arzis\n"
        "children:                  August           1 Jan 1907 Arzis\n"
        "                           August           1 Jan 1894 Arzis             d. 1890\n"
    )
    result = extract_relatives(text, "Karl", "Quellenfeld", "https://example.invalid/doc.txt")
    august_facts = [pf for pf in result.person_facts if pf.raw_name == "August Quellenfeld"]
    assert len(august_facts) == 2, [(pf.birth_year, pf.death_year, pf.identity_suffix) for pf in august_facts]
    by_birth = {pf.birth_year: pf for pf in august_facts}
    adult = by_birth["1 Jan 1907"]
    infant = by_birth["1 Jan 1894"]
    assert adult.identity_suffix is None
    assert adult.death_year is None
    assert infant.identity_suffix == "1894"
    assert infant.death_year == "1890"


def test_extract_relatives_splits_same_named_people_on_birth_conflict():
    # M032 Friedrich-no-children root cause: one document holds the adult
    # Friedrich (b. 8 Jan 1894, husband) and a same-named infant Friedrich
    # (b. 1 May 1914, d. 4 May 1914) as a child in a sibling's sheet. The
    # 20y birth gap exceeds CONFLICTING_YEAR_GAP_THRESHOLD=18, so the
    # cross-row merge must split them rather than fuse first-wins into
    # `birth='8 Jan 1894' death='4 May 1914'` (which poisoned the adult
    # with the infant's death and refused his marriage/children). The
    # death-before-birth signal does NOT fire here -- the infant's death
    # (1914) is AFTER the adult's birth (1894) -- so the birth-conflict
    # split is the only fix.
    text = (
        "husband:   Weber           Friedrich        8 Jan 1894 Friedenstal\n"
        "wife:      Mueller         Maria            3 Jun 1894 Friedenstal\n"
        "children:                  Hulda            29 Oct 1919\n"
        "\n"
        "husband:   Weber           Jakob            27 Jul 1889 Friedenstal\n"
        "wife:      Bergmann        Wilhelmine       22 Jul 1891 Bendery\n"
        "children:                  Friedrich        1 May 1914             d. 4 May 1914\n"
    )
    result = extract_relatives(text, "Friedrich", "Weber", "https://example.invalid/doc.txt")
    friedrich_facts = [pf for pf in result.person_facts if pf.raw_name == "Friedrich Weber"]
    assert len(friedrich_facts) == 2, [
        (pf.birth_year, pf.death_year, pf.identity_suffix) for pf in friedrich_facts
    ]
    by_birth = {pf.birth_year: pf for pf in friedrich_facts}
    adult = by_birth["8 Jan 1894"]
    infant = by_birth["1 May 1914"]
    assert adult.identity_suffix is None
    assert adult.death_year is None
    assert infant.identity_suffix == "1914"
    assert infant.death_year == "4 May 1914"


def test_extract_relatives_spouse_candidate_carries_birth_data():
    # Real-world bug: a spouse candidate (e.g. "wife: Kienholz Katharina")
    # only ever carried a raw name string, with no birth data -- so the
    # crawl had no way to tell two different same-named spouses (from
    # unrelated marriage records) apart, and a spouse link could attach
    # to the wrong one. The candidate must carry the named spouse's own
    # birth year/place, straight off the parsed row, whichever side
    # (husband or wife) the subject matches.
    text = (
        "husband:   Moorheide          Gottlieb Christian       28 Sep 1864 Sarata\n"
        "wife:      Kienholz          Katharina                12 Apr 1868 Sarata\n"
    )
    result = extract_relatives(text, "Gottlieb Christian", "Moorheide", "https://example.invalid/sarata.txt")
    spouse = next(c for c in result.relatives if c.raw_name == "Katharina Kienholz")
    assert spouse.birth_year == "12 Apr 1868"
    assert spouse.birth_place == "Sarata"

    result2 = extract_relatives(text, "Katharina", "Kienholz", "https://example.invalid/sarata.txt")
    spouse2 = next(c for c in result2.relatives if c.raw_name == "Gottlieb Christian Moorheide")
    assert spouse2.birth_year == "28 Sep 1864"
    assert spouse2.birth_place == "Sarata"


def test_extract_relatives_tags_only_the_subjects_own_row_as_is_subject():
    # The subject's own birth/death fact -- whichever row (husband/wife/
    # child) actually matched the crawl subject's name -- must be
    # identifiable among result.person_facts, so the crawl loop can check
    # it against whatever's already recorded for the subject it resolved
    # from the BFS queue (see PersonGraph.subject_visit_conflict).
    result = extract_relatives(_Siedstift_SHEET, "Lydia", "Steinmark", "https://example.invalid/doc.txt")
    subject_facts = [pf for pf in result.person_facts if pf.is_subject]
    assert len(subject_facts) == 1
    assert subject_facts[0].raw_name == "Lydia Steinmark"
    assert subject_facts[0].birth_year == "20 Oct 1904"
    assert subject_facts[0].birth_place == "Neu Arzis"

    result_husband = extract_relatives(_Siedstift_SHEET, "Gottlieb", "Tannberg", "https://example.invalid/doc.txt")
    husband_subject_facts = [pf for pf in result_husband.person_facts if pf.is_subject]
    assert len(husband_subject_facts) == 1
    assert husband_subject_facts[0].raw_name == "Gottlieb Tannberg"

    text_child_subject = (
        "husband:   Widmer          Christian        11 Dec 1853 Wittenberg\n"
        "wife:      Moosbeck         Anna Maria        5 Apr 1856 Wittenberg\n"
        "children:                  Magdaline         1 Jan 1882 Wittenberg\n"
    )
    result_child = extract_relatives(text_child_subject, "Magdaline", "Widmer", "https://example.invalid/doc.txt")
    child_subject_facts = [pf for pf in result_child.person_facts if pf.is_subject]
    assert len(child_subject_facts) == 1
    assert child_subject_facts[0].raw_name == "Magdaline Widmer"
    assert child_subject_facts[0].birth_year == "1 Jan 1882"


_URL = "https://example.invalid/leipzig.txt"


def test_extract_relatives_blank_birth_column_does_not_swallow_a_death_remark():
    # A Koblenz row whose birth date/place column is empty: _split_fields
    # collapses runs of spaces, so the remarks column shifts left into
    # the slot the birth cell would have occupied.
    doc = (
        "husband:   Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
        "wife:      Steinmark        Magdalena         25 Dec 1894 Friedenstal\n"
        "father:    Ahrensfeld          Georg             10 Mar 1842 Leipzig\n"
        "mother:    Dornbrunn           Maria                                                d. 1899 in Leipzig\n"
    )
    result = extract_relatives(doc, "Adam", "Ahrensfeld", _URL)
    maria = next(pf for pf in result.person_facts if pf.raw_name == "Maria Dornbrunn")
    assert maria.birth_year is None
    assert maria.birth_place is None
    assert maria.death_year == "1899"
    assert maria.death_place == "Leipzig"


def test_extract_relatives_blank_birth_column_still_records_the_marriage():
    doc = (
        "husband:   Ahrensfeld          Adam                                                m. 27 Jan 1892 in Arzis\n"
        "wife:      Dornbrunn           Maria             30 Sep 1887 Freudenfeld\n"
        "children:                  Johann            24 Feb 1898 Leipzig\n"
    )
    result = extract_relatives(doc, "Adam", "Ahrensfeld", _URL)
    assert result.marriages
    assert result.marriages[0].marriage_year == "27 Jan 1892"
    assert result.marriages[0].marriage_place == "Arzis"


def test_extract_relatives_place_only_birth_cell_is_still_a_birth_place():
    # Guard against the remark check over-firing: a birth cell carrying
    # only a place, with no date, is still a birth place.
    doc = (
        "husband:   Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
        "wife:      Steinmark        Magdalena         25 Dec 1894 Friedenstal\n"
        "father:    Ahrensfeld          Georg             Leipzig\n"
        "mother:    Dornbrunn           Maria             Freudenfeld\n"
    )
    result = extract_relatives(doc, "Adam", "Ahrensfeld", _URL)
    georg = next(pf for pf in result.person_facts if pf.raw_name == "Georg Ahrensfeld")
    assert georg.birth_year is None
    assert georg.birth_place == "Leipzig"


def test_extract_relatives_row_with_both_a_birth_cell_and_a_remark_keeps_both():
    doc = (
        "husband:   Ahrensfeld          Adam               7 Dec 1870 Leipzig    d. 15 May 1914 in Leipzig\n"
        "wife:      Dornbrunn           Maria             30 Sep 1887 Freudenfeld\n"
    )
    result = extract_relatives(doc, "Adam", "Ahrensfeld", _URL)
    adam = next(pf for pf in result.person_facts if pf.raw_name == "Adam Ahrensfeld")
    assert adam.birth_year == "7 Dec 1870"
    assert adam.birth_place == "Leipzig"
    assert adam.death_year == "15 May 1914"
    assert adam.death_place == "Leipzig"


def test_extract_relatives_death_remark_glued_to_the_birth_date_is_not_a_birth_place():
    # No place column at all, and only a single space before the remark,
    # so it glues onto the birth cell instead of splitting off as a field.
    doc = (
        "husband:   Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
        "wife:      Dornbrunn           Maria             30 Sep 1887 Freudenfeld\n"
        "father:    Tannenfeld        Gottlieb          27 Feb 1849 d. 29 Oct 1870\n"
        "mother:    Tannenfeld        Christine         11 Feb 1866 Brienne\n"
    )
    result = extract_relatives(doc, "Adam", "Ahrensfeld", _URL)
    gottlieb = next(pf for pf in result.person_facts if pf.raw_name == "Gottlieb Tannenfeld")
    assert gottlieb.birth_year == "27 Feb 1849"
    assert gottlieb.birth_place is None
    assert gottlieb.death_year == "29 Oct 1870"


def test_extract_relatives_keeps_an_abbreviated_place_that_reads_like_a_remark():
    # "b. Warsaw" is German "bei Warsaw" (near Warsaw), and "M. Neustadt"
    # an abbreviated place name -- neither is a remark, and both are real
    # birth places that must survive.
    doc = (
        "husband:   Ahrensfeld          Adam               7 Dec 1870 Leipzig\n"
        "wife:      Dornbrunn           Maria             30 Sep 1887 Freudenfeld\n"
        "father:    Sennholt      Konrath           10 Mar 1802 M. Neustadt\n"
        "mother:    Sennholt      Christina                1805 b. Warsaw\n"
    )
    result = extract_relatives(doc, "Adam", "Ahrensfeld", _URL)
    christina = next(pf for pf in result.person_facts if pf.raw_name == "Christina Sennholt")
    konrath = next(pf for pf in result.person_facts if pf.raw_name == "Konrath Sennholt")
    assert christina.birth_year == "1805" and christina.birth_place == "b. Warsaw"
    assert konrath.birth_year == "10 Mar 1802" and konrath.birth_place == "M. Neustadt"


def test_extract_relatives_reads_a_columnar_register_document():
    # Registers are fixed-width tables, not Koblenz family sheets, and
    # they are the bulk of what the crawl fetches. extract_relatives has
    # to reach them too, or they stay invisible to the crawl.
    doc = (
        "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
        "\n"
        "Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge\n"
        "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14\n"
        "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14\n"
        "Steinmark, Pauline            25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14\n"
        "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109\n"
        "Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8\n"
        "Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14\n"
    )
    result = extract_relatives(doc, "Magdalene", "Steinmark", _URL)
    magdalene = next(pf for pf in result.person_facts if pf.raw_name == "Magdalene Steinmark")
    assert magdalene.birth_year == "18 Jan 1908"
    assert magdalene.birth_place == "Neu Arcis"
    parents = {p.parent_name for p in result.parent_child_facts if p.child_name == "Magdalene Steinmark"}
    assert parents == {"Friedrich Steinmark", "Christiana Quellenfeld"}


# ----------------------------------------------------------------------
# D053: prose spouse patterns must not bind on columnar registers
# ----------------------------------------------------------------------


_REG_HEADER = "Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge"


def _register_doc_with_wife_of_remark() -> str:
    """A REG-FM-shaped document whose remarks column carries wife-of prose
    -- the measured Class-4 shape: the prose capture names a relation of
    some row's person, attributed to whichever same-named person matched
    the window's name column."""
    return "\n".join([
        "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)",
        "",
        _REG_HEADER,
        "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14  Wife/Friedrich Weber",
        "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14  wife of Jakob Bergmann",
        "Steinmark, Pauline            25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14",
        "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109",
        "Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8",
        "Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14",
    ])


def test_a_columnar_register_row_wife_of_prose_mints_no_spouse_candidate():
    """D053: en_wife_of on a columnar register row emits no spouse
    candidate -- the Class-4 male-male spouse edge cannot arise from a
    register document's remarks column."""
    doc = _register_doc_with_wife_of_remark()
    result = extract_relatives(doc, "Magdalene", "Steinmark", _URL)

    spouses = [c for c in result.relatives if c.relation_type == "spouse"]
    assert spouses == [], [c.pattern_name for c in spouses]
    # The register's own row facts still flow (the register path is
    # unaffected by the gate).
    magdalene = next(pf for pf in result.person_facts if pf.raw_name == "Magdalene Steinmark")
    assert magdalene.birth_year == "18 Jan 1908"
    parents = {p.parent_name for p in result.parent_child_facts if p.child_name == "Magdalene Steinmark"}
    assert parents == {"Friedrich Steinmark", "Christiana Quellenfeld"}


def test_prose_spouse_patterns_still_bind_outside_columnar_registers():
    """The gate is scoped to columnar-register documents: the same wife-of
    prose on a narrative document still yields the spouse candidate -- for
    the phrase's own sentence. The second sentence names Berta as the wife,
    so its couple is Berta's, not the subject's (the anchor guard keeps the
    incidental sister mention from minting a second spouse edge)."""
    text = (
        "Anna Mueller, wife of Otto Weber, was born 1 Jan 1902 in Arzis.\n"
        "Her sister Berta, wife of Jakob Bergmann, lived nearby."
    )
    result = extract_relatives(text, "Anna", "Mueller", "https://example.invalid/prose.txt")
    wife_of = [c for c in result.relatives if c.pattern_name == "en_wife_of"]
    assert {c.raw_name for c in wife_of} == {"Otto Weber"}


def test_the_family_sheet_and_register_paths_are_unaffected_on_a_register_class_document():
    """A document carrying BOTH a columnar header and a Koblenz sheet:
    the D053 gate withholds prose spouse candidates only -- the structured
    family-sheet candidates and the register's own row facts still flow.
    The subject anchors both halves: the register row and the sheet's
    wife row share her name."""
    doc = "\n".join([
        "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)",
        "",
        _REG_HEADER,
        "Steinmark, Lydia              20 Oct 1904 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14",
        "Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14  wife of Jakob Bergmann",
        "Steinmark, Pauline            25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14",
        "Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109",
        "Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8",
        "Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14",
        "",
        "husband:   Bergmann        Jakob            1 Jan 1898 Tarutino",
        "wife:      Steinmark       Magdalene        18 Jan 1908 Neu Arcis",
        "children:                  Berta            1 Jan 1930 Neu Arcis",
    ])
    result = extract_relatives(doc, "Magdalene", "Steinmark", _URL)
    # The sheet's spouse candidate (structured path) is emitted.
    assert any(c.pattern_name == "family_sheet_spouse" and c.raw_name == "Jakob Bergmann"
               for c in result.relatives)
    # The prose wife-of candidate (remarks column) is withheld.
    assert not any(c.relation_type == "spouse" and c.pattern_name.startswith("en_")
                   for c in result.relatives)
    # The register's row facts still flow: the subject's own register row
    # and both named parents from its columns.
    magdalene = next(pf for pf in result.person_facts if pf.raw_name == "Magdalene Steinmark")
    assert magdalene.birth_year == "18 Jan 1908"
    register_parents = {p.parent_name for p in result.parent_child_facts
                        if p.child_name == "Magdalene Steinmark"}
    assert {"Friedrich Steinmark", "Christiana Quellenfeld"} <= register_parents


def test_non_spouse_prose_patterns_still_bind_on_columnar_registers():
    """The recorded scope (extends D053): spouse prose patterns only.
    Parent-child and sibling prose matches on a columnar register keep
    their current behaviour -- their existing date-gap sanity backstops
    cover them, and the review session measured no incorrect verdicts in
    those classes."""
    doc = "\n".join([
        "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)",
        "",
        _REG_HEADER,
        "Steinmark, Otto              1 Jan 1900 Arzis    Gustav          Weber, Anna              2766533/1 14  son of Gustav Weber; brother of Karl Weber",
        "Steinmark, Magdalene         18 Jan 1908 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14",
        "Steinmark, Pauline           25 Oct 1909 Neu Arcis     Friedrich       Quellenfeld, Christiana  2766533/1 14",
        "Dornfeld, Jakob              28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109",
        "Achterberg, Jakob             7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8",
        "Quellenfeld, Christiana      23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14",
    ])
    result = extract_relatives(doc, "Otto", "Steinmark", _URL)
    patterns = {c.pattern_name for c in result.relatives}
    assert "en_son_of" in patterns
    assert "en_brother_of" in patterns
    assert not any(c.relation_type == "spouse" for c in result.relatives)


# ----------------------------------------------------------------------
# D053/M078/S01: the prose-spouse withhold also covers the PROSE layout
# (line-anchored cemetery/obituary indexes and family-history narrative
# rows).  Fixtures use the committed synthetic-name pool so they stay
# outside the personal-data watchlist (INV-05); the shapes are the
# measured ones -- line-anchored rows in family-name-first anchor form,
# with a spouse phrase in a row that belongs to that row's own anchor.
# ----------------------------------------------------------------------


def _prose_layout_cemetery_doc() -> str:
    """A line-anchored cemetery index: every row opens with its own
    family-name-first anchor, and the spouse phrases name relations of the
    row anchors -- not of the crawl subject."""
    return "\n".join([
        "Tannberg, Karl: born 1896 Tarutino.",
        "Dornfeld, Wilhelm: husband of Rosine Quellmoor, 1900.",
        "Quellmoor, Rosine: born 1878 Tarutino.",
        "Bergmann, Jakob: married Anna Mueller, 1918.",
        "Mueller, Anna: born 1880 Tarutino.",
        "Weber, Otto: son of Gustav Weber, 1905.",
        "Krieger, Christine: wife of Emil Bergmann, 1920.",
    ])


def test_prose_layout_cemetery_row_husband_of_mints_no_spouse_candidate(caplog):
    """M078/S01: a PROSE-layout cemetery row 'Dornfeld, Wilhelm: husband of
    Rosine Quellmoor' belongs to Wilhelm Dornfeld, not to a subject who
    merely shares the context window.  The subject-relative prose spouse
    patterns must emit no candidate for Karl Tannberg."""
    doc = _prose_layout_cemetery_doc()
    assert detect_psl_layout(doc).format is PSLFormat.PROSE

    with caplog.at_level(logging.INFO, logger="odessa_tool.extraction"):
        result = extract_relatives(doc, "Karl", "Tannberg", _URL)

    spouses = [c for c in result.relatives if c.relation_type == "spouse"]
    assert spouses == [], [c.pattern_name for c in spouses]
    # The withhold is observable through the existing name-free count; the
    # log states the document class but never the withheld names.
    assert "prose-spouse gate: withheld" in caplog.text
    assert "prose layout: True" in caplog.text
    assert "Quellmoor" not in caplog.text
    assert "Mueller" not in caplog.text


def _prose_layout_family_history_doc() -> str:
    """A line-anchored family-history narrative: the 'He married ...' line
    continues the preceding row anchor, so it states that anchor's
    marriage, not the subject's."""
    return "\n".join([
        "Tannberg, Karl: born 1896 Tarutino.",
        "Tannberg, Karl: farmed near Arzis.",
        "He married Katharina Krieger, 1918.",
        "Krieger, Katharina: born 1899 Arzis.",
        "Tannberg, Wilhelm: born 1920 Arzis.",
        "Tannberg, Anna: born 1922 Arzis.",
        "Krieger, Emil: born 1870 Arzis.",
    ])


def test_prose_layout_family_history_married_row_mints_no_en_married_candidate():
    """M078/S01: on a PROSE-layout family-history document the en_married
    'He married Katharina Krieger' phrase is not a subject-relative
    statement, so no en_married spouse candidate is emitted."""
    doc = _prose_layout_family_history_doc()
    assert detect_psl_layout(doc).format is PSLFormat.PROSE

    result = extract_relatives(doc, "Karl", "Tannberg", _URL)

    assert not any(c.pattern_name == "en_married" for c in result.relatives)
    assert not any(c.relation_type == "spouse" for c in result.relatives)

    # Control: the same phrase in a non-PROSE narrative does emit the
    # candidate, so the absence above is the gate rather than a pattern
    # mismatch (Q7 negative-test non-vacuity).
    control = "Karl Tannberg was born in 1896.\nHe married Katharina Krieger, 1918."
    control_result = extract_relatives(control, "Karl", "Tannberg", _URL)
    assert {c.pattern_name for c in control_result.relatives} >= {"en_married"}


def test_prose_layout_gate_still_binds_outside_prose_layout_documents():
    """The gate is scoped to the PROSE layout: the same subject-relative
    'wife of' prose on a non-PROSE narrative document still yields the
    spouse candidate for the sentence that names the subject (and no
    couple for the sibling sentence that names Berta instead)."""
    text = (
        "Anna Mueller, wife of Otto Weber, was born 1 Jan 1902 in Arzis.\n"
        "Her sister Berta, wife of Jakob Bergmann, lived nearby."
    )
    assert detect_psl_layout(text).format is not PSLFormat.PROSE

    result = extract_relatives(text, "Anna", "Mueller", "https://example.invalid/prose.txt")

    wife_of = [c for c in result.relatives if c.pattern_name == "en_wife_of"]
    assert {c.raw_name for c in wife_of} == {"Otto Weber"}


def test_no_field_can_be_written_onto_a_shared_family_sheet_row_the_frozen_row_guard():
    """D-08, the family-sheet mirror of registers'
    ``test_no_sex_can_be_written_onto_a_shared_row_the_frozen_row_guard``
    (tests/test_registers.py:176-186): one document's rows are parsed once
    and the exact same _PersonRow objects are handed to every subject who
    reads the document (``_parsed_family_sheets``), so a writable field
    would leak one subject's parse into another's -- a write that would
    otherwise silently corrupt a later subject's extraction. frozen=True
    turns any such write into a loud FrozenInstanceError at the point it
    happens instead."""
    row = _PersonRow(
        given="Wilhelm", surname="Ahrensfeld", birth_year="24 Feb 1898",
        birth_place="Leipzig", raw="husband:   Ahrensfeld       Wilhelm",
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.sex = "M"

    # Every parsed field is likewise write-once-at-construction.
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.birth_year = "1 Jan 1900"
    with pytest.raises(dataclasses.FrozenInstanceError):
        row.surname = "Other"


# ----------------------------------------------------------------------
# M026/S01/T02: same-named sibling clique regression (INV-02 split by
# birth data). The family_sheet_sibling candidate now carries its row's
# own birth data (T01), so two same-named children with different birth
# data resolve to two distinct Person nodes and the crawl subject gets a
# sibling edge to BOTH -- the full clique, not a star collapsed onto the
# default identity. All names are SYNTHETIC_POOL names (INV-05).
# ----------------------------------------------------------------------

_SIBLING_LOGGER = logging.getLogger("test_extraction_sibling_clique")
_SIBLING_LOGGER.addHandler(logging.NullHandler())

_SIBLING_CLIQUE_SHEET = (
    "husband:   Weber           Gustav          1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna            1 Jan 1902 Arzis\n"
    "children:                  Karl            1 Jan 1925 Arzis\n"
    "                           Otto            1 Jan 1927 Arzis\n"
    "                           Otto            1 Jan 1929 Sarata\n"
)


def _visit_hit(graph, given, surname, text, url, table, depth=0):
    """Drive one family sheet through the real engine seam
    (``crawl.process_search_hit`` with ``queue=None``), the offline
    convention also used by tests/test_crawl_budget.py."""
    person = graph.get_or_create_person(given, surname, table, depth)
    crawl.process_search_hit(
        graph, person, given, surname, text, url, depth, None, table,
        _SIBLING_LOGGER, queue=None,
    )
    return person


def test_same_named_siblings_receive_both_sibling_edges_as_a_clique():
    table = load_variant_table()
    graph = PersonGraph()

    karl = _visit_hit(
        graph, "Karl", "Weber", _SIBLING_CLIQUE_SHEET,
        "https://example.invalid/weber_siblings.txt", table,
    )

    # The two "Otto Weber" children are split into two distinct Person
    # nodes by their conflicting birth places (Arzis vs Sarata).
    ottos = [
        p for p in graph.people()
        if p.primary_given == "Otto" and p.primary_surname == "Weber"
    ]
    assert len(ottos) == 2, [(p.birth_year, p.birth_place) for p in ottos]
    otto_ids = {p.id for p in ottos}

    # Karl (the subject child) must hold a sibling edge to BOTH same-named
    # siblings, and every such edge must flow through the SiblingFact path
    # (pattern family_sheet_sibling_fact) -- not the now-removed
    # subject-is-sibling candidate, which carried no birth data and so
    # collapsed both Ottos onto the default identity, dropping one edge
    # and leaving a star instead of a clique (M029/S02).
    sibling_ids = set()
    sibling_patterns = set()
    for rel in graph.relationships():
        if rel.type != "sibling":
            continue
        if rel.person_a == karl.id:
            sibling_ids.add(rel.person_b)
            sibling_patterns.add(rel.evidence.pattern_name)
        elif rel.person_b == karl.id:
            sibling_ids.add(rel.person_a)
            sibling_patterns.add(rel.evidence.pattern_name)
    assert sibling_ids == otto_ids, (sibling_ids, otto_ids)
    assert sibling_patterns == {"family_sheet_sibling_fact"}, sibling_patterns


# ----------------------------------------------------------------------
# M029/S01/T05: the family-sheet sibling clique. A single visit with the
# PARENT as the subject must link every child to every sibling (a full
# clique), not a star around whichever child the crawl happened to search.
# The root cause is that a child's full name almost never appears as a
# contiguous phrase in the source (the child row carries only the given
# name), so searching a child by name finds nothing and the old
# subject-is-sibling path -- which only fired when a child was the subject
# -- left the clique as a star. All names are SYNTHETIC_POOL names (INV-05).
# ----------------------------------------------------------------------

_SIBLING_CLIQUE_PARENT_SHEET = (
    "husband:   Weber           Gustav          1 Jan 1900 Arzis\n"
    "wife:      Mueller         Anna            1 Jan 1902 Arzis\n"
    "children:                  Karl            1 Jan 1925 Arzis\n"
    "                           Otto            1 Jan 1927 Arzis\n"
    "                           Berta           1 Jan 1929 Arzis\n"
)


def test_parent_visit_links_every_child_to_every_sibling_as_a_clique():
    table = load_variant_table()
    graph = PersonGraph()

    # The subject is the WIFE (a parent), not any child.
    _visit_hit(
        graph, "Anna", "Mueller", _SIBLING_CLIQUE_PARENT_SHEET,
        "https://example.invalid/weber_parent_clique.txt", table,
    )

    children = [
        p for p in graph.people()
        if p.primary_surname == "Weber"
        and p.primary_given in ("Karl", "Otto", "Berta")
    ]
    assert len(children) == 3, [(p.primary_given, p.id) for p in children]
    child_ids = {p.id for p in children}

    # Every child must hold a sibling edge to BOTH of the other two
    # children -- a full 3-edge clique, not a star.
    neighbors: dict[str, set[str]] = {pid: set() for pid in child_ids}
    for rel in graph.relationships():
        if rel.type != "sibling":
            continue
        if rel.person_a in child_ids and rel.person_b in child_ids:
            neighbors[rel.person_a].add(rel.person_b)
            neighbors[rel.person_b].add(rel.person_a)
    for pid, others in neighbors.items():
        assert others == child_ids - {pid}, (pid, others)


def test_sibling_facts_are_deduped_across_blocks():
    # M029/S01/T03: the same couple transcribed into two family-sheet
    # blocks of one compilation document emits the same child pair twice;
    # extract_relatives must fold it into a single SiblingFact per
    # (sibling_a, sibling_b, document_url) pair -- a duplicate sibling
    # edge is noise, not signal. Names are SYNTHETIC_POOL names (INV-05).
    sheet = (
        "husband:   Weber           Gustav          1 Jan 1900 Arzis\n"
        "wife:      Mueller         Anna            1 Jan 1902 Arzis\n"
        "children:                  Karl            1 Jan 1925 Arzis\n"
        "                           Otto            1 Jan 1927 Arzis\n"
    )
    document = sheet + "\nsome unrelated prose line about the village\n\n" + sheet

    result = extract_relatives(
        document, "Anna", "Mueller", "https://example.invalid/weber_dup.txt",
    )

    pairs = [
        (sf.sibling_a_name, sf.sibling_b_name, sf.document_url)
        for sf in result.sibling_facts
    ]
    # The full clique is one unordered pair (Karl<->Otto), emitted once.
    assert pairs == [
        ("Karl Weber", "Otto Weber", "https://example.invalid/weber_dup.txt"),
    ], pairs


def test_extract_relatives_does_not_split_a_table_remark_into_a_place_name():
    # Reported bug: a fabricated person named after a place in the GEDCOM.
    # The regression uses a different two-token place so the fixture does not
    # re-introduce the operator's polluted name-list token.
    # The subject window here matches because "Christine" is the wife's
    # given name and "Dornfeld" is the child's married surname -- two
    # different people in one table block -- so label_children sees the
    # row. Comma-splitting it must not hand "South Dakota" to the name
    # guard as a free-standing, capitalised, digit-free "name".
    text = (
        "Film 11    R57neu/1395\n"
        "           Last            First               d/mo  Year Place                 Remarks\n"
        "husband:   Farnwald        Adam               16 Jul 1861 Friedenstal           m. 9 Dec 1882 in Tarutino, d. 26 Jan 1904 in Friedenstal\n"
        "wife:      Steinmark       Christine          11 Jul 1860 Friedenstal           wid. Farnwald, marr. Hintz, d. 1 Mar 1941 in Friedenstal\n"
        "children:                  Rosine             1885 Friedenstal               m. Karl Dornfeld, 1910 to Halliday, South Dakota\n"
        "                           Sophia             1888 Friedenstal               m. Friedrich Hintz, d. 1927\n"
        "father:    Farnwald        Wilhelm            24 May 1831 Friedenstal\n"
        "mother:    Steinmark       Justine            23 Jul 1836 Friedenstal\n"
        "\n"
        "Film 11    R57neu/1396\n"
        "husband:   Kessler         Karl               1 Jan 1900 Friedenstal\n"
    )
    result = extract_relatives(
        text, "Christine", "Dornfeld", "https://example.invalid/leipzig.txt",
    )
    names = {c.raw_name for c in result.relatives}
    assert "South Dakota" not in names
    # the table row's real child is handled by the family-sheet parser, not
    # by a comma-split prose candidate
    assert "Rosine" not in names
