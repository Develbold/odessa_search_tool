"""Byte-identity battery for the M090/S02 ``normalize_name`` rewrite.

The rewrite is cost-only: an ASCII fast-path that skips NFKD + the
per-character combining-mark genexpr, and a ``str.translate`` deletion
table on the non-ASCII path. This module pins the rewrite to the *old*
genexpr pipeline verbatim (``_reference_normalize``), so any behavioural
drift -- on ASCII or non-ASCII input alike -- fails here rather than
silently changing extracted output (INV-01: extraction is byte-defined
by normalization).

All inputs are synthetic; no real personal data (INV-05).
"""

import unicodedata

from odessa_tool.normalization import _strip_combining_table, normalize_name


def _reference_normalize(raw: str) -> str:
    """The pre-M090/S02 implementation, verbatim.

    NFKD -> per-character combining-mark genexpr -> lowercase -> the two
    ``re.sub`` tail steps. Deliberately a local copy: if this file ever
    imports the new internals, it stops being an independent pin.
    """
    import re

    if not raw:
        return ""
    decomposed = unicodedata.normalize("NFKD", raw)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    lowered = stripped.lower()
    cleaned = re.sub(r"[^a-z0-9\s]", "", lowered)
    return re.sub(r"\s+", " ", cleaned).strip()


#: ASCII inputs covering the register-row shapes normalize_name sees:
#: names, a full row of text, punctuation, all-caps, mixed whitespace,
#: digits, and the empty string.
ASCII_INPUTS = [
    "",
    "Muller",
    "MULLER",
    "muller",
    "Karl Stumpp",
    "  Karl   Stumpp  ",
    "Anna-Maria",
    "Anna Maria",
    "O'Brien",
    "Rehberg, Karl (1896-1982)",  # pool-clean register row shape
    "\tKarl\tStumpp\n",
    "Row 14: KARL STUMPP, geb. 1896 in Odessa; verh. mit ANNA MARIA",
    "12345",
    "a",
    "   ",
]


def test_ascii_fast_path_is_byte_identical_to_old_genexpr_pipeline():
    for raw in ASCII_INPUTS:
        assert normalize_name(raw) == _reference_normalize(raw), raw


#: Non-ASCII inputs -- precomposed and decomposed forms, marks that NFKD
#: leaves attached to a non-ASCII base, and non-ASCII punctuation.
NON_ASCII_INPUTS = [
    "Müller",
    "  Käthe-Marie  ",
    "é",
    "e\u0301",
    "Øre",
    "Straße",
    "Łódź",
    "  Müller   Karl  ",
    "MÜLLER",
]


def test_non_ascii_path_is_byte_identical_to_old_genexpr_pipeline():
    for raw in NON_ASCII_INPUTS:
        assert normalize_name(raw) == _reference_normalize(raw), raw


def test_non_ascii_combining_mark_strip():
    assert normalize_name("Müller") == "muller"
    # diacritics stripped, punctuation stripped, whitespace collapsed
    assert normalize_name("  Käthe-Marie  ") == "kathemarie"
    # precomposed vs decomposed agree
    assert normalize_name("é") == normalize_name("e\u0301") == "e"


def test_strip_combining_table_membership_matches_unicodedata():
    table = _strip_combining_table()
    sample = [
        ord("a"),  # plain ASCII letter -- no combining class
        ord("Z"),  # plain ASCII letter -- no combining class
        0x0301,  # COMBINING ACUTE ACCENT -- combining class 230
        0x0308,  # COMBINING DIAERESIS -- combining class 230
        0x00E9,  # precomposed é -- non-combining
        0x00FC,  # precomposed ü -- non-combining
        0x0141,  # Ł -- non-combining non-ASCII letter
        0x20AC,  # € -- non-combining non-ASCII symbol
    ]
    for cp in sample:
        expected = unicodedata.combining(chr(cp)) != 0
        assert (cp in table) is expected, hex(cp)
    # The table maps to None so str.translate *deletes* each mark.
    assert table.get(0x0301, "absent") is None
    assert ord("a") not in table


def test_normalize_name_memo_contract_intact():
    assert normalize_name.cache_info().maxsize == 2_000_000
    before = normalize_name.cache_info()
    normalize_name("Muller")
    after_miss = normalize_name.cache_info()
    normalize_name("Muller")
    after_hit = normalize_name.cache_info()
    assert after_miss.misses == before.misses + 1
    assert after_hit.hits == after_miss.hits + 1


def test_empty_and_whitespace_only_collapse_to_empty():
    assert normalize_name("") == ""
    assert normalize_name("   ") == ""
    assert normalize_name("\t\n\r") == ""
    assert normalize_name(" \u00a0 ") == ""
