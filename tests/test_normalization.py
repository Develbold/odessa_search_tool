import json
from importlib import resources
from pathlib import Path

from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import (
    PersonKey,
    canonical_place,
    load_variant_table,
    normalize_display_casing,
    normalize_name,
    normalize_place,
    person_identity_key,
)


def test_normalize_name_strips_diacritics_and_case():
    assert normalize_name("Müller") == "muller"
    # punctuation (including hyphens) is stripped, not preserved -- this
    # is intentional so "Anna-Maria" and "Anna Maria" normalize the same
    assert normalize_name("  Käthe-Marie  ") == "kathemarie"


def test_normalize_name_empty():
    assert normalize_name("") == ""


def test_normalize_name_is_memoized():
    # D-12: a repeated call is served from the memo, and every test starts
    # with the memo empty (D-07's autouse fixture) so these counts are
    # exact rather than accumulated across the suite.
    normalize_name("muller")
    normalize_name("muller")
    info = normalize_name.cache_info()
    assert info.hits == 1
    assert info.misses == 1
    assert info.maxsize == 2_000_000

    assert normalize_name("Müller") == "muller"
    assert normalize_name("") == ""
    assert normalize_name("  Käthe-Marie  ") == "kathemarie"


def test_normalize_name_memo_starts_empty_per_test():
    # A test that calls nothing sees an empty memo -- proves the autouse
    # clearing fixture runs before this test, not just after the one above.
    info = normalize_name.cache_info()
    assert info.hits == 0
    assert info.misses == 0


def test_variant_table_merges_known_surname_spellings():
    table = load_variant_table()
    key1 = person_identity_key("Johann", "Steinmark", table)
    key2 = person_identity_key("Johann", "Steynmark", table)
    assert key1 == key2


def test_variant_table_merges_known_given_name_spellings():
    table = load_variant_table()
    key1 = person_identity_key("Karl", "Stumpp", table)
    key2 = person_identity_key("Carl", "Stumpp", table)
    assert key1 == key2


def test_variant_table_does_not_merge_unrelated_people():
    table = load_variant_table()
    karl_stumpp = person_identity_key("Karl", "Stumpp", table)
    karl_steinmark = person_identity_key("Karl", "Steinmark", table)
    peter_stumpp = person_identity_key("Peter", "Stumpp", table)
    assert karl_stumpp != karl_steinmark
    assert karl_stumpp != peter_stumpp


def test_new_given_name_variant_pairs_merge():
    # Every transliteration variant added to given_name_groups must resolve
    # onto the same identity key as its canonical spelling, whichever order
    # the two spellings arrive in. Surname is synthetic (INV-05); only the
    # given-name pair is under test.
    table = load_variant_table()
    surname = "Mustermann"
    pairs = [
        ("Pauline", "Paulina"),
        ("Elisabeth", "Elisabetha"),
        ("Wilhelmine", "Wilhelmina"),
        ("Wilhelm", "Wilehelm"),
        ("Rosine", "Rosina"),
        ("Henriette", "Henrietta"),
        ("Sophie", "Sophia"),
        ("Luise", "Luisa"),
        ("Louise", "Louisa"),
        ("Justine", "Justina"),
        ("Euphrosine", "Euphrosina"),
        ("Euphrosine", "Euphrosyne"),
        ("Euphrosine", "Euphrosyna"),
        ("Jakob", "Jacob"),
        ("Artur", "Arthur"),
        ("Josef", "Joseph"),
        ("Emanuel", "Imanuel"),
        ("Emanuel", "Immanuel"),
        ("Emanuel", "Emmanuel"),
        ("Simon", "Simion"),
        ("Lydia", "Lidia"),
        ("Katharina", "Katharine"),
        ("Juliana", "Juljanna"),
        ("Salome", "Salomea"),
        ("Karoline", "Karolina"),
    ]
    for canonical, variant in pairs:
        key_canonical = person_identity_key(canonical, surname, table)
        key_variant = person_identity_key(variant, surname, table)
        assert key_canonical == key_variant, f"{canonical}/{variant} should merge"
        # The shared side of the key is the canonical spelling's normalized form.
        assert key_variant.given == normalize_name(canonical)


def test_register_vs_sheet_pauline_paulina_split_resolves():
    # The real defect: a register wrote the given name one way and the family
    # sheet the other ("Pauline" vs "Paulina"), splitting one woman into two
    # nodes (P5/P12). The given_name_groups fix must merge them onto one
    # identity key. The real family's surname is deliberately not committed
    # here (INV-05); the surname is synthetic, but the given-name split is
    # exactly the one that split.
    table = load_variant_table()
    key_register = person_identity_key("Pauline", "Mustermann", table)
    key_sheet = person_identity_key("Paulina", "Mustermann", table)
    assert key_register == key_sheet
    assert key_register.given == "pauline"


def test_register_vs_sheet_salome_salomea_split_resolves():
    # The same defect shape as Pauline/Paulina, found on the operator corpus:
    # one household block lists the child as "Salome", another lists the same
    # child (same birth date and place) as "Salomea", so the name-only
    # identity key split one person into two nodes. The curated group must
    # merge the two spellings. The surname is synthetic (INV-05); only the
    # given-name pair is under test.
    table = load_variant_table()
    key_sheet = person_identity_key("Salome", "Mustermann", table)
    key_register = person_identity_key("Salomea", "Mustermann", table)
    assert key_sheet == key_register
    assert key_sheet.given == "salome"


def test_karoline_karolina_split_resolves():
    # The mother-name half of the same operator-corpus defect: one document
    # writes "Karoline", another "Karolina", which split the mother into two
    # identities while her child was also split by the Salome/Salomea
    # spelling. Synthetic surname only (INV-05).
    table = load_variant_table()
    assert person_identity_key("Karoline", "Mustermann", table) == person_identity_key(
        "Karolina", "Mustermann", table
    )


def test_given_name_variants_do_not_merge_different_names():
    # Mirrors test_variant_table_does_not_merge_unrelated_people: a genuinely
    # different given name under the same surname still yields two distinct
    # keys -- variant groups merge spellings, never distinct names.
    table = load_variant_table()
    pauline = person_identity_key("Pauline", "Mustermann", table)
    wilhelmine = person_identity_key("Wilhelmine", "Mustermann", table)
    assert pauline != wilhelmine


def test_a_one_letter_typo_group_is_merge_only_and_never_a_search_expansion():
    # The Farndhorst-fragment fix (quick task 18): one register block states the
    # same groom with a one-letter typo ("Wilehelm") beside the canonical
    # spelling. The curated group fuses the two spellings for identity, but
    # the search-facing normalization is variant-free BY CONSTRUCTION:
    # normalize_name still distinguishes the raw tokens, person display
    # keeps source spelling (there is no person-name canonicalizer -- only
    # canonical_place is one), and the crawler's search names are built from
    # person.display_name(), so a typo group can never widen a query.
    from odessa_tool.graph import PersonGraph

    table = load_variant_table()
    canonical_key = person_identity_key("Wilhelm", "Mustermann", table)
    typo_key = person_identity_key("Wilehelm", "Mustermann", table)
    assert typo_key == canonical_key
    assert typo_key.given == normalize_name("Wilhelm")
    # search-facing: the raw token stays its own normalized token, exactly
    # what a search query is built from.
    assert normalize_name("Wilehelm") == "wilehelm" != "wilhelm"

    # Graph collapse: the canonical row arrives first (the connected node's
    # family rows), then the typo row joins the same node instead of minting
    # a fragment. The primary name keeps the canonical spelling because that
    # is what the first-created node carried -- the table never rewrites it.
    graph = PersonGraph()
    clean = graph.get_or_create_person("Wilhelm", "Mustermann", table, 1)
    fragment = graph.get_or_create_person("Wilehelm", "Mustermann", table, 1)
    assert clean.id == fragment.id
    assert clean.primary_given == "Wilhelm"
    assert clean.given_names == {"Wilhelm", "Wilehelm"}
    assert clean.display_name() == "Wilhelm Mustermann"


def test_juljanna_and_juliana_resolve_to_the_same_identity():
    # M044/S01 regression: the observed P7 spelling "Juljanna" must not
    # create a second wife identity beside "Juliana" -- that duplicate half
    # inflated the reported three-spouse count. Surname is synthetic
    # (INV-05); only the given-name spellings are under test.
    table = load_variant_table()
    juliana = person_identity_key("Juliana", "Mustermann", table)
    juljanna = person_identity_key("Juljanna", "Mustermann", table)
    assert juljanna == juliana
    # The shared side of the key is the canonical spelling's normalized form.
    assert juljanna.given == normalize_name("Juliana")


def test_normalize_place_merges_known_place_spellings():
    # The Koblenz sheets write "Arzis", the registers "Arcis" -- the same
    # Bessarabian village, and the reason one person split into two nodes.
    assert normalize_place("Neu Arzis") == normalize_place("Neu Arcis")
    assert normalize_place("Kloestitz") == normalize_place("Klostitz")


def test_normalize_place_merges_friedenstal_friedensthahl():
    # "friedensthahl" (double-h) caused identity splits because it was not in
    # the curated group alongside "friedenstal" / "friedensthal".
    assert normalize_place("Friedenstal") == normalize_place("Friedensthahl")
    assert normalize_place("Friedensthal") == normalize_place("Friedensthahl")


def test_normalize_place_maps_era_renames_to_their_colonies():
    # Malojaroslawetz I / II are the Soviet renames of two distinct colonies:
    # I = Wittenberg (Malul Mare), II = Alt-Posttal (Malu Mic). The bare
    # spelling is ambiguous between the two colonies and stays ungrouped, so
    # it matches only itself -- a duplicate is better than a false merge
    # (INV-02; PR #27 refinement on the §102 merges).
    assert normalize_place("Malojaroslawetz II") == normalize_place("Alt Posttal")
    assert normalize_place("Malojaroslawetz I") == normalize_place("Wittenberg")
    assert normalize_place("Malojaroslawetz") != normalize_place("Alt Posttal")
    assert normalize_place("Malojaroslawetz") != normalize_place("Wittenberg")


def test_normalize_place_keeps_malojaroslawetz_colonies_apart():
    # Malojaroslawetz I and II are distinct colonies renamed from two distinct
    # German colonies; the place discriminator must never fuse them.
    assert normalize_place("Malojaroslawetz I") != normalize_place("Malojaroslawetz II")
    assert normalize_place("Alt Posttal") != normalize_place("Wittenberg")


def test_normalize_place_merges_naslawtscha_naslautscha():
    # The Naslautscha household's place is spelled with a "w" in at least one
    # Koblenz sheet; without the pair the same village split into two place
    # identities, which split same-named people apart.
    assert normalize_place("Naslawtscha") == normalize_place("Naslautscha")
    assert normalize_place("Naslawtscha") == normalize_place("Naslautsche")


def test_normalize_place_keeps_different_villages_apart():
    # A differing Alt/Neu qualifier is a different village however close
    # the spelling -- these groups are curated for exactly this reason.
    assert normalize_place("Neu Arcis") != normalize_place("Alt Arcis")
    assert normalize_place("Freudental") != normalize_place("Friedenstal")


def test_normalize_place_falls_back_to_plain_normalization():
    assert normalize_place("  Sarata ") == normalize_name("Sarata")


def test_canonical_place_returns_the_first_listed_spelling():
    # The NAMING form a place is stored/exported under: the first spelling
    # its curated group declares canonical, verbatim in the reviewed display
    # casing (house style: title case, Roman-numeral suffixes upper).
    # Identity comparison uses normalize_place; naming uses this.
    assert canonical_place("Neu Arzis") == "Neu Arcis"
    assert canonical_place("Neu Arcis") == "Neu Arcis"
    assert canonical_place("Arcis") == "Arzis"
    assert canonical_place("Friedenstal") == "Friedenstal"
    assert canonical_place("Sarata") == "Sarata"
    assert canonical_place("Glueckstal") == "Glueckstal"


def test_canonical_place_preserves_an_ungrouped_place():
    # A place no group lists is returned exactly as given -- casing and
    # punctuation preserved, never lowercased.
    assert canonical_place("Neusatz") == "Neusatz"
    assert canonical_place("Tarutino") == "Tarutino"


def test_normalize_display_casing_fixes_all_caps_word():
    assert normalize_display_casing("GROSSMANN") == "Grossmann"
    assert normalize_display_casing("Vennweide") == "Vennweide"


def test_normalize_display_casing_fixes_all_caps_multi_word():
    assert normalize_display_casing("JOHANN JACOB") == "Johann Jacob"


def test_normalize_display_casing_fixes_all_caps_hyphenated():
    assert normalize_display_casing("ANNA-MARIA") == "Anna-Maria"


def test_normalize_display_casing_leaves_mixed_case_alone():
    assert normalize_display_casing("Grossmann") == "Grossmann"
    assert normalize_display_casing("McDonald") == "McDonald"
    assert normalize_display_casing("von Trapp") == "von Trapp"


def test_normalize_display_casing_leaves_single_letter_alone():
    assert normalize_display_casing("J") == "J"


def test_normalize_display_casing_empty():
    assert normalize_display_casing("") == ""


def _reviewed_place_groups() -> list[list[str]]:
    """The groups as a human reviews them: one per line, comma-separated,
    canonical first, '#' starting a comment."""
    path = Path(__file__).resolve().parent.parent / "docs" / "place_groups_review.txt"
    groups = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        groups.append([n.strip() for n in line.split(",") if n.strip()])
    return groups


def test_place_groups_match_the_reviewed_list():
    # The JSON is the machine's copy; docs/place_groups_review.txt is the
    # one a human actually reviews. A group that reaches identity matching
    # without passing through that review is the failure this guards.
    shipped = json.loads(
        (resources.files("odessa_tool") / "data" / "name_variants.json").read_text(encoding="utf-8")
    )["place_groups"]
    assert shipped == _reviewed_place_groups()


def test_every_place_group_is_usable():
    for group in _reviewed_place_groups():
        assert len(group) > 1, f"a one-name group merges nothing: {group}"
        normalized = [normalize_name(n) for n in group]
        # The reviewed list carries display casing (Title Case, Roman-numeral
        # suffixes upper); only case may differ from the normalized form.
        assert normalized == [n.lower() for n in group], (
            f"spellings must be normalized apart from case: {group}"
        )
        assert len(set(normalized)) == len(normalized), f"repeated spelling: {group}"


def test_no_place_belongs_to_two_groups():
    seen = {}
    for group in _reviewed_place_groups():
        for name in group:
            key = normalize_name(name)
            assert key not in seen, f"{name!r} is in both {seen[key]} and {group}"
            seen[key] = group


def test_every_tal_place_has_tahl_variant():
    # Guard for the S02 tahl sweep (D054): every tal-ending member of every
    # curated group must have its "tahl" sibling in the same group.
    import re

    for group in _reviewed_place_groups():
        for member in group:
            if re.search(r"tal\b", member):
                tahl = re.sub(r"tal\b", "tahl", member)
                assert tahl in group, (
                    f"{member!r} has no tahl variant {tahl!r} in group {group}"
                )


def test_tahl_spelling_canonicalizes_to_same_place_as_tal():
    # Unit test: a tahl spelling merges onto the same identity as its tal form.
    assert normalize_place("Gnadentahl") == normalize_place("Gnadental")
    assert normalize_place("Hoffnungstahl") == normalize_place("Hoffnungstal")
    assert normalize_place("Freudentahl") == normalize_place("Freudental")
    assert normalize_place("Korntahl") == normalize_place("Korntal")
    assert normalize_place("Korntahl I") == normalize_place("Korntal I")
    assert normalize_place("Friedenstahl") == normalize_place("Friedenstal")


# ---------------------------------------------------------------------------
# PersonKey.is_matchable (D-08 / INV-02)
# ---------------------------------------------------------------------------

def test_person_key_is_matchable_when_both_parts_present():
    table = load_variant_table()
    key = person_identity_key("Georg", "Sterbstift", table)
    assert key.is_matchable is True


def test_person_key_is_not_matchable_when_given_empty():
    key = PersonKey(given="", surname="Sterbstift")
    assert key.is_matchable is False


def test_person_key_is_not_matchable_when_surname_empty():
    key = PersonKey(given="Georg", surname="")
    assert key.is_matchable is False


def test_person_key_is_not_matchable_when_both_empty():
    key = PersonKey(given="", surname="")
    assert key.is_matchable is False


# ---------------------------------------------------------------------------
# Non-merge property (INV-02): two rows missing the same part, sharing the
# other, on two different documents, must stay two separate Person nodes.
# ---------------------------------------------------------------------------

_VARIANTS = load_variant_table()


def _graph_with_two_partial_persons(
    doc1_given: str, doc1_surname: str,
    doc2_given: str, doc2_surname: str,
) -> PersonGraph:
    g = PersonGraph()
    g.get_or_create_person(doc1_given, doc1_surname, _VARIANTS, depth=1)
    g.get_or_create_person(doc2_given, doc2_surname, _VARIANTS, depth=1)
    return g


def test_two_persons_missing_surname_sharing_given_stay_separate():
    # Both have "Katharina" given; surname missing (empty).
    # They come from different documents and must NOT merge.
    g = _graph_with_two_partial_persons("Katharina", "", "Katharina", "")
    people = list(g.people())
    assert len(people) == 2, "two partial rows sharing only a given name must stay as two nodes"


def test_two_persons_missing_given_sharing_surname_stay_separate():
    # Both have "Kessler" surname; given missing (empty).
    g = _graph_with_two_partial_persons("", "Kessler", "", "Kessler")
    people = list(g.people())
    assert len(people) == 2, "two partial rows sharing only a surname must stay as two nodes"


# ---------------------------------------------------------------------------
# Encoding edges
# ---------------------------------------------------------------------------

def test_placeholder_case_insensitive_gives_partial_person():
    """A placeholder in either column (checked case-insensitively) must
    still produce a PersonFact with explicit_parts, not be silently dropped."""
    from odessa_tool.extraction import _is_placeholder

    for value in ("Unknown", "UNKNOWN", "N/A", "n/a", "None", "NONE", "?", "no entry", "NO ENTRY"):
        assert _is_placeholder(value), f"{value!r} should be recognised as a placeholder"


def test_placeholder_with_leading_trailing_whitespace():
    from odessa_tool.extraction import _is_placeholder

    assert _is_placeholder("  unknown  ")
    assert _is_placeholder("  ?  ")


def test_surviving_part_with_diacritics_yields_one_person():
    # A given name with diacritics in a partially-named row still creates one Person.
    g = PersonGraph()
    person = g.get_or_create_person("Käthe", "", _VARIANTS, depth=1)
    assert person.primary_given == "Käthe"


def test_surviving_part_all_caps_is_normalized():
    # ALL-CAPS surviving part passes through normalize_display_casing.
    g = PersonGraph()
    person = g.get_or_create_person("GROSSMANN", "", _VARIANTS, depth=1)
    # normalize_display_casing converts ALL-CAPS to title case
    assert person.primary_given == "Grossmann"


# ---------------------------------------------------------------------------
# Surname variant group integrity guards (mirrors the place-group guards).
# Surnames have no reviewed-list file and none is created: the shipped JSON
# is the only copy, so these guards read it directly.
# ---------------------------------------------------------------------------


def _shipped_surname_groups() -> list[list[str]]:
    shipped = json.loads(
        (resources.files("odessa_tool") / "data" / "name_variants.json").read_text(encoding="utf-8")
    )["surname_groups"]
    return shipped


def test_every_surname_group_is_usable():
    for group in _shipped_surname_groups():
        assert len(group) > 1, f"a one-name group merges nothing: {group}"
        normalized = [normalize_name(n) for n in group]
        # The surname file is Title-case by house style (like the place
        # groups), so "already normalized" is checked apart from case: no
        # spelling may carry diacritics, punctuation or whitespace that
        # normalization would have to strip.
        assert normalized == [n.lower() for n in group], (
            f"spellings must already be normalized apart from case: {group}"
        )
        assert len(set(normalized)) == len(normalized), f"repeated spelling: {group}"


def test_no_surname_belongs_to_two_groups():
    seen = {}
    for group in _shipped_surname_groups():
        for name in group:
            assert name not in seen, f"{name!r} is in both {seen[name]} and {group}"
            seen[name] = group


# ---------------------------------------------------------------------------
# The satellite surname variant group (R030, the first satellite
# finding): either spelling must resolve to the same identity in both
# directions, and a different given name under the same surname pair must
# never merge. The two real research-subject surnames live ONLY in
# odessa_tool/data/name_variants.json and in the two module constants below
# (one literal per line) -- never in a row-shaped literal, never adjacent to
# a given name or a date in committed text (INV-05/MEM012; the triage note
# is recorded in docs/open_tasks.md section 14).
# ---------------------------------------------------------------------------

_SURNAME_A = "Schimke"
_SURNAME_B = "Vennried"


def test_variant_table_merges_the_satellite_surname_spellings():
    table = load_variant_table()
    norm_a = normalize_name(_SURNAME_A)
    norm_b = normalize_name(_SURNAME_B)
    # The group's canonical (first) entry is spelling A.
    assert table.resolve_surname(norm_a) == norm_a
    assert table.resolve_surname(norm_b) == norm_a


def test_satellite_surname_identity_key_is_equal_in_both_orders():
    # The same given name under either spelling is one identity, whichever
    # order the two spellings arrive in.
    table = load_variant_table()
    key_a_then_b = person_identity_key("Friedrich", _SURNAME_A, table)
    key_b = person_identity_key("Friedrich", _SURNAME_B, table)
    assert key_a_then_b == key_b
    assert key_b == person_identity_key("Friedrich", _SURNAME_A, table)
    # The shared side of the key is the canonical spelling's normalized form.
    assert key_b.surname == normalize_name(_SURNAME_A)


def test_satellite_surname_group_does_not_merge_different_given_names():
    # Mirrors test_variant_table_does_not_merge_unrelated_people: a different
    # given name under the same surname pair yields two distinct keys.
    table = load_variant_table()
    key_friedrich = person_identity_key("Friedrich", _SURNAME_A, table)
    key_wilhelm = person_identity_key("Wilhelm", _SURNAME_B, table)
    assert key_friedrich != key_wilhelm


# ---------------------------------------------------------------------------
# The umlaut transliteration pair (M060/S06). German records write the same
# surname with the umlaut spelled out as ``ue`` and without it at all, so the
# two spellings are one name -- the explicit curated entry the variant table
# exists for (INV-02's one sanctioned mechanism, never a similarity
# heuristic). One literal per line, per the house shape above: never in a
# row-shaped literal, never beside a given name or a date in committed text.
# ---------------------------------------------------------------------------

_UMLAUT_SURNAME_A = "Ahlstift"
_UMLAUT_SURNAME_B = "Ahldamm"


def test_umlaut_transliteration_surname_pair_is_one_identity():
    table = load_variant_table()
    norm_a = normalize_name(_UMLAUT_SURNAME_A)
    norm_b = normalize_name(_UMLAUT_SURNAME_B)
    # The group's canonical (first) entry is spelling A.
    assert table.resolve_surname(norm_a) == norm_a
    assert table.resolve_surname(norm_b) == norm_a
    assert person_identity_key("Friedrich", _UMLAUT_SURNAME_B, table) == (
        person_identity_key("Friedrich", _UMLAUT_SURNAME_A, table)
    )


# ---------------------------------------------------------------------------
# The mother-cell surname pair (M081/S01). One Neu Arcis family writes the
# mother's surname one way in the family sheet and the other way in a
# register row, which split the stated couple into two identities and
# exported a duplicate FAM under the second spelling. The fixed pair is the
# curated-table answer (INV-02's one sanctioned merge mechanism), never a
# similarity heuristic. One literal per line, per the house shape above:
# never in a row-shaped literal, never beside a given name or a date in
# committed text.
# ---------------------------------------------------------------------------

_MOTHER_SURNAME_A = "Sept"
_MOTHER_SURNAME_B = "Zebt"


def test_mother_cell_surname_pair_is_one_identity():
    table = load_variant_table()
    norm_a = normalize_name(_MOTHER_SURNAME_A)
    norm_b = normalize_name(_MOTHER_SURNAME_B)
    # The group's canonical (first) entry is spelling A.
    assert table.resolve_surname(norm_a) == norm_a
    assert table.resolve_surname(norm_b) == norm_a
    # Both spellings fold onto one key, whichever order they arrive in, and
    # the shared surname side is the canonical (first) spelling.
    key_a = person_identity_key("Friedrich", _MOTHER_SURNAME_A, table)
    key_b = person_identity_key("Friedrich", _MOTHER_SURNAME_B, table)
    assert key_a == key_b
    assert key_b == person_identity_key("Friedrich", _MOTHER_SURNAME_A, table)
    assert key_b.surname == normalize_name(_MOTHER_SURNAME_A)


def test_mother_cell_surname_pair_does_not_merge_different_given_names():
    # Mirrors test_satellite_surname_group_does_not_merge_different_given_names:
    # the pair merges spellings, never distinct people.
    table = load_variant_table()
    key_friedrich = person_identity_key("Friedrich", _MOTHER_SURNAME_A, table)
    key_wilhelm = person_identity_key("Wilhelm", _MOTHER_SURNAME_B, table)
    assert key_friedrich != key_wilhelm


# ---------------------------------------------------------------------------
# The local, gitignored variant-table override. The operator's real family
# surname spellings (which INV-05 forbids from tracked history) are merged
# onto the shipped table at load time from a repo-root file (or an explicit
# ODESSA_VARIANTS_OVERRIDE path). These tests exercise the MECHANISM with a
# synthetic surname pair -- never a real family name -- so the tracked suite
# stays free of personal data.
# ---------------------------------------------------------------------------

_LOCAL_SURNAME_A = "Examplemann"
_LOCAL_SURNAME_B = "Exampleman"


def _shipped_path() -> Path:
    return resources.files("odessa_tool") / "data" / "name_variants.json"


def test_local_override_merges_an_additional_surname_group(tmp_path: Path):
    local = tmp_path / "variants.local.json"
    local.write_text(
        json.dumps({"surname_groups": [[_LOCAL_SURNAME_A, _LOCAL_SURNAME_B]]}),
        encoding="utf-8",
    )
    table = load_variant_table(path=_shipped_path(), local_path=local)

    norm_a = normalize_name(_LOCAL_SURNAME_A)
    norm_b = normalize_name(_LOCAL_SURNAME_B)
    # The local group's canonical (first) entry wins for both spellings.
    assert table.resolve_surname(norm_a) == norm_a
    assert table.resolve_surname(norm_b) == norm_a
    # The shipped groups still resolve unchanged.
    assert table.resolve_surname(normalize_name("Sept")) == normalize_name("Sept")
    assert table.resolve_surname(normalize_name("Zebt")) == normalize_name("Sept")
    # A local spelling that redefines a shipped spelling would override it,
    # but here the shipped surname map is untouched for unrelated names.
    assert table.resolve_surname(normalize_name("Stumpp")) == normalize_name("Stumpp")


def test_local_override_is_optional_when_file_is_absent(tmp_path: Path):
    table = load_variant_table(path=_shipped_path(), local_path=tmp_path / "nope.json")
    # The synthetic pair is not in the shipped table, so each spelling is its own.
    assert table.resolve_surname(normalize_name(_LOCAL_SURNAME_A)) == normalize_name(_LOCAL_SURNAME_A)
    assert table.resolve_surname(normalize_name(_LOCAL_SURNAME_B)) == normalize_name(_LOCAL_SURNAME_B)


def test_local_override_is_discovered_from_env(tmp_path: Path, monkeypatch):
    local = tmp_path / "variants.local.json"
    local.write_text(
        json.dumps({"surname_groups": [[_LOCAL_SURNAME_A, _LOCAL_SURNAME_B]]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("ODESSA_VARIANTS_OVERRIDE", str(local))
    table = load_variant_table(path=_shipped_path())
    assert table.resolve_surname(normalize_name(_LOCAL_SURNAME_B)) == normalize_name(_LOCAL_SURNAME_A)


def test_local_override_env_missing_file_is_silently_absent(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ODESSA_VARIANTS_OVERRIDE", str(tmp_path / "does-not-exist.json"))
    table = load_variant_table(path=_shipped_path())
    # No error, and no synthetic merge happens.
    assert table.resolve_surname(normalize_name(_LOCAL_SURNAME_A)) == normalize_name(_LOCAL_SURNAME_A)
