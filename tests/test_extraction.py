import pytest

from odessa_tool.extraction import extract_relatives, split_full_name
from .conftest import load_fixture


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Karl Stumpp", ("Karl", "Stumpp")),
        ("Sterbweiderich Stumpp", ("Sterbweiderich", "Stumpp")),
        ("Stumpp, Karl", ("Karl", "Stumpp")),
        ("Stumpp", ("", "Stumpp")),
    ],
)
def test_split_full_name(raw, expected):
    assert split_full_name(raw) == expected


def test_extract_relatives_family_group_sheet_labels():
    text = load_fixture("document_family_group_sheet.txt")
    result = extract_relatives(text, "Karl", "Stumpp", "https://odessa3.org/collections/families/stumpp.txt")

    by_pattern = {c.pattern_name: c for c in result.relatives}
    assert by_pattern["label_father"].raw_name == "Sterbweiderich Stumpp"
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
    result = extract_relatives(text, "Katharina", "Mustermann", "https://odessa3.org/collections/church/Sterbweideenstal.txt")

    by_pattern = {c.pattern_name: c for c in result.relatives}
    assert by_pattern["de_tochter_der"].raw_name == "Johann Mustermann"
    assert by_pattern["de_schwester_von"].raw_name == "Anna Mustermann"
    assert result.self_surname_aliases == ["Musterfrau"]  # from "geb. Musterfrau"


def test_extract_relatives_narrative_wife_and_son_of():
    text = "Karl Stumpp, son of Sterbweiderich Stumpp, was married to Maria Mueller in 1920."
    result = extract_relatives(text, "Karl", "Stumpp", "https://example.invalid/doc.txt")

    by_pattern = {c.pattern_name: c for c in result.relatives}
    assert by_pattern["en_son_of"].raw_name == "Sterbweiderich Stumpp"
    assert by_pattern["en_married"].raw_name == "Maria Mueller"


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


def test_extract_relatives_rejects_fixed_width_table_rows_as_names():
    # Real odessa3.org "Koblenz extraction" family tables reuse
    # "husband:"/"wife:"/"children:"/"father:"/"mother:" as row labels in
    # a fixed-width table, where the label is followed by a whole data
    # row (dates, places, remarks), not a clean name. label_spouse would
    # otherwise treat "husband:"/"wife:" lines as SPOUSE: <name> and
    # queue up garbage people from the raw row text.
    text = (
        "husband:   Falk         Adam              10 Aug 1844 Alexanderhilf         d. 1912 in Pawlowka\n"
        "wife:      Stumpp          Elisabetha        24 Feb 1847 Neuburg               d. 16 Aug 1929 in Pawlowka\n"
        "children:                  Magdaline                                          m. Karl Stumpp\n"
        "father:    Falk         Johann Adam\n"
        "mother:    no entry\n"
    )
    result = extract_relatives(text, "Karl", "Stumpp", "https://example.invalid/doc.txt")
    for candidate in result.relatives:
        assert len(candidate.raw_name) <= 60
        assert "  " not in candidate.raw_name
        assert not any(ch.isdigit() for ch in candidate.raw_name)


def test_extract_relatives_empty_text_returns_empty_result():
    result = extract_relatives("", "Karl", "Stumpp", "")
    assert result.relatives == []
    assert result.self_surname_aliases == []
