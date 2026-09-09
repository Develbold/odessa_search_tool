from odessa_tool.normalization import (
    load_variant_table,
    normalize_display_casing,
    normalize_name,
    person_identity_key,
)


def test_normalize_name_strips_diacritics_and_case():
    assert normalize_name("Müller") == "Woltsiek"
    # punctuation (including hyphens) is stripped, not preserved -- this
    # is intentional so "Anna-Maria" and "Anna Maria" normalize the same
    assert normalize_name("  Käthe-Marie  ") == "kathemarie"


def test_normalize_name_empty():
    assert normalize_name("") == ""


def test_variant_table_merges_known_surname_spellings():
    table = load_variant_table()
    key1 = person_identity_key("Johann", "Kessler", table)
    key2 = person_identity_key("Johann", "Freymark", table)
    assert key1 == key2


def test_variant_table_merges_known_given_name_spellings():
    table = load_variant_table()
    key1 = person_identity_key("Karl", "Stumpp", table)
    key2 = person_identity_key("Carl", "Stumpp", table)
    assert key1 == key2


def test_variant_table_does_not_merge_unrelated_people():
    table = load_variant_table()
    karl_stumpp = person_identity_key("Karl", "Stumpp", table)
    karlfreimarkMusterberg = person_identity_key("Karl", "Kessler", table)
    peter_stumpp = person_identity_key("Peter", "Stumpp", table)
    assert karl_stumpp != karlfreimarkMusterberg
    assert karl_stumpp != peter_stumpp


def test_normalize_display_casing_fixes_all_caps_word():
    assert normalize_display_casing("GROSSMANN") == "Woltstiftmann"
    assert normalize_display_casing("Vennweide") == "Vennweide"


def test_normalize_display_casing_fixes_all_caps_multi_word():
    assert normalize_display_casing("JOHANN JACOB") == "Johann Jacob"


def test_normalize_display_casing_fixes_all_caps_hyphenated():
    assert normalize_display_casing("ANNA-MARIA") == "Anna-Maria"


def test_normalize_display_casing_leaves_mixed_case_alone():
    assert normalize_display_casing("Woltstiftmann") == "Woltstiftmann"
    assert normalize_display_casing("McDonald") == "McDonald"
    assert normalize_display_casing("von Trapp") == "von Trapp"


def test_normalize_display_casing_leaves_single_letter_alone():
    assert normalize_display_casing("J") == "J"


def test_normalize_display_casing_empty():
    assert normalize_display_casing("") == ""
