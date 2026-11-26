"""M069/S01 pins: an extraction suffix never duplicates an agreeing default.

Extraction's within-document same-name split is graph-free: it suffixes one
same-named row of a document from that row's own birth data so two rows of one
document cannot merge. The suffix is a *document-local* disambiguator, not a
claim that a person already recorded from another subject's pass is a
different person. When the same document is re-parsed under a second subject
(subject matching is name-only across the document), the first-listed
same-named row wins the unsuffixed slot and a later row -- possibly the one
the graph already holds as its default -- receives a birth-data suffix, minting
a duplicate node for one real person (the measured Alide shape: four exported
records for three people).

The guard is positive evidence only, using
``_fact_positively_agrees_with_variant`` (the machinery's own comparison,
INV-02): a differing year, a differing place, no stated data on either side,
or no default identity keeps the suffix exactly as before. It also narrows the
M060/S03 exact-suffix rejoin so an already-minted split variant cannot shadow
an agreeing default.

INV-05: every name and place is drawn from ``scripts/scan_personal_data.py``'s
synthetic pool (Steinmark / Tannberg / Quellenfeld / Friedenstal / Neu Arzis).
synthetic pool (Steinmark / Tannberg / Quellenfeld / Sterbweideenstal / Neu Arzis).
synthetic pool (Steinmark / Tannberg / Quellenfeld / Friedenstal / Neu Arzis).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_agreeing_suffix_rejoin")
_VARIANTS = load_variant_table()

_URL = "https://example.invalid/agreeing_suffix.txt"

# Two family sheets in ONE document. The 1938 child is listed first: that is
# what makes extraction give it the unsuffixed slot on a re-parse and suffix
# the 1937 child, even though the graph already holds the 1937 child as its
# default (created from the second sheet during an earlier subject's pass).
_DOC = "\n".join(
    [
        "Film 7     R57neu/1351",
        "           Last            First              d/mo  Year Place                 Remarks",
        "husband:   Steinmark     Andreas           18 Dec 1910 Friedenstal           m. 27 Nov 1936 in Friedenstal",
        "wife:      Tannberg      Marta              7 Mar 1914 Friedenstal",
        "children:                 Adele            25 Oct 1937 Friedenstal",
        "                          Alide             18 Aug 1929 Friedenstal           d. 18 Aug 1929",
        "                          Andreas           12 Jul 1939 Friedenstal",
        "",
        "Film 6     R57neu/1350b",
        "           Last            First              d/mo  Year Place                 Remarks",
        "husband:   Steinmark     Jakob             13 May 1907 Friedenstal           m. 16 May 1928 in Arzis",
        "wife:      Quellenfeld   Magdalena         18 Jan 1908 Neu Arzis",
        "children:                 Maria             31 Aug 1928 Friedenstal",
        "                          Arnold            26 Jun 1930 Friedenstal",
        "                          Erwin             17 Jan 1933 Friedenstal",
        "                          Alide             17 Feb 1937 Friedenstal",
        "husband:   Steinmark     Andreas           18 Dec 1910 Sterbweideenstal           m. 27 Nov 1936 in Sterbweideenstal",
        "wife:      Tannberg      Marta              7 Mar 1914 Sterbweideenstal",
        "children:                 Adele            25 Oct 1937 Sterbweideenstal",
        "                          Alide             18 Aug 1929 Sterbweideenstal           d. 18 Aug 1929",
        "                          Andreas           12 Jul 1939 Sterbweideenstal",
        "",
        "Film 6     R57neu/1350b",
        "           Last            First              d/mo  Year Place                 Remarks",
        "husband:   Steinmark     Jakob             13 May 1907 Sterbweideenstal           m. 16 May 1928 in Arzis",
        "wife:      Quellenfeld   Magdalena         18 Jan 1908 Neu Arzis",
        "children:                 Maria             31 Aug 1928 Sterbweideenstal",
        "                          Arnold            26 Jun 1930 Sterbweideenstal",
        "                          Erwin             17 Jan 1933 Sterbweideenstal",
        "                          Alide             17 Feb 1937 Sterbweideenstal",
        "husband:   Steinmark     Andreas           18 Dec 1910 Friedenstal           m. 27 Nov 1936 in Friedenstal",
        "wife:      Tannberg      Marta              7 Mar 1914 Friedenstal",
        "children:                 Adele            25 Oct 1937 Friedenstal",
        "                          Alide             18 Aug 1929 Friedenstal           d. 18 Aug 1929",
        "                          Andreas           12 Jul 1939 Friedenstal",
        "",
        "Film 6     R57neu/1350b",
        "           Last            First              d/mo  Year Place                 Remarks",
        "husband:   Steinmark     Jakob             13 May 1907 Friedenstal           m. 16 May 1928 in Arzis",
        "wife:      Quellenfeld   Magdalena         18 Jan 1908 Neu Arzis",
        "children:                 Maria             31 Aug 1928 Friedenstal",
        "                          Arnold            26 Jun 1930 Friedenstal",
        "                          Erwin             17 Jan 1933 Friedenstal",
        "                          Alide             17 Feb 1937 Friedenstal",
        "",
    ]
)


def _process(graph: PersonGraph, given: str, surname: str) -> None:
    person = graph.get_or_create_person(given, surname, _VARIANTS, 0)
    crawl.process_search_hit(
        graph, person, given, surname, _DOC, _URL, 0,
        config=None, variant_table=_VARIANTS, logger=_LOG, queue=None,
    )


def _alide_nodes(graph: PersonGraph) -> list:
    return [
        person for person in graph.people()
        if person.primary_given == "Alide" and person.primary_surname == "Steinmark"
    ]


def test_reparse_under_a_second_subject_does_not_duplicate_the_default():
    graph = PersonGraph()
    _process(graph, "Magdalena", "Quellenfeld")   # creates Alide 1937 default
    _process(graph, "Alide", "Steinmark")         # re-parses the document
    nodes = _alide_nodes(graph)
    assert [person.birth_year for person in nodes].count("17 Feb 1937") == 1
    assert sorted(person.birth_year for person in nodes) == [
        "17 Feb 1937", "18 Aug 1929",
    ]
    default = next(person for person in nodes if person.birth_year == "17 Feb 1937")
    assert graph.parents_of(default.id)  # the real family is still linked


def test_rollback_restores_the_duplicate():
    graph = PersonGraph(agreeing_suffix_rejoin=False)
    _process(graph, "Magdalena", "Quellenfeld")
    _process(graph, "Alide", "Steinmark")
    nodes = _alide_nodes(graph)
    assert [person.birth_year for person in nodes].count("17 Feb 1937") == 2


def test_agreeing_default_drops_a_birth_year_suffix():
    graph = PersonGraph()
    default = graph.get_or_create_person("Alide", "Steinmark", _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "1937", "Friedenstal", "1937",
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Sterbweideenstal")
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "1937", "Sterbweideenstal", "1937",
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "1937", "Friedenstal", "1937",
    ) is None


def test_a_different_year_keeps_the_suffix():
    graph = PersonGraph()
    default = graph.get_or_create_person("Alide", "Steinmark", _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "13 May 1933", "Friedenstal", "1933",
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Sterbweideenstal")
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "13 May 1933", "Sterbweideenstal", "1933",
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "13 May 1933", "Friedenstal", "1933",
    ) == "1933"


def test_a_different_place_keeps_the_suffix():
    graph = PersonGraph()
    default = graph.get_or_create_person("Alide", "Steinmark", _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Sterbweideenstal")
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "1937", "Neu Arzis", "1937",
    ) == "1937"


def test_no_default_or_no_stated_data_keeps_the_suffix():
    empty = PersonGraph()
    assert empty.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "1937", "Friedenstal", "1937",
        "Alide", "Steinmark", _VARIANTS, "1937", "Sterbweideenstal", "1937",
        "Alide", "Steinmark", _VARIANTS, "1937", "Friedenstal", "1937",
    ) == "1937"

    graph = PersonGraph()
    default = graph.get_or_create_person("Alide", "Steinmark", _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_place="Friedenstal")
    graph.merge_person_attrs(default.id, birth_place="Sterbweideenstal")
    graph.merge_person_attrs(default.id, birth_place="Friedenstal")
    # Year silence on the default is not agreement.
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "1937", None, "1937",
    ) == "1937"

    # No suffix at all, and a non-matchable name, pass through.
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "1937", "Friedenstal", None,
    ) is None
    assert graph.resolve_extraction_suffix(
        "", "Steinmark", _VARIANTS, "1937", "Friedenstal", "1937",
        "Alide", "Steinmark", _VARIANTS, "1937", "Sterbweideenstal", None,
    ) is None
    assert graph.resolve_extraction_suffix(
        "", "Steinmark", _VARIANTS, "1937", "Sterbweideenstal", "1937",
        "Alide", "Steinmark", _VARIANTS, "1937", "Friedenstal", None,
    ) is None
    assert graph.resolve_extraction_suffix(
        "", "Steinmark", _VARIANTS, "1937", "Friedenstal", "1937",
    ) == "1937"


def test_rollback_keeps_an_agreeing_suffix():
    graph = PersonGraph(agreeing_suffix_rejoin=False)
    default = graph.get_or_create_person("Alide", "Steinmark", _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "1937", "Friedenstal", "1937",
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Sterbweideenstal")
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "1937", "Sterbweideenstal", "1937",
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    assert graph.resolve_extraction_suffix(
        "Alide", "Steinmark", _VARIANTS, "1937", "Friedenstal", "1937",
    ) == "1937"


def _mint_variant(graph: PersonGraph, suffix: str, birth_year: str) -> str:
    variant = graph.get_or_create_person(
        "Alide", "Steinmark", _VARIANTS, 1, identity_suffix=suffix,
    )
    graph.merge_person_attrs(variant.id, birth_year=birth_year, birth_place="Friedenstal")
    graph.merge_person_attrs(variant.id, birth_year=birth_year, birth_place="Sterbweideenstal")
    graph.merge_person_attrs(variant.id, birth_year=birth_year, birth_place="Friedenstal")
    return variant.id


def test_exact_suffix_rejoin_does_not_shadow_an_agreeing_default(caplog):
    graph = PersonGraph()
    default = graph.get_or_create_person("Alide", "Steinmark", _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    _mint_variant(graph, "1937", "17 Feb 1937")
    with caplog.at_level(logging.DEBUG, logger="odessa_tool.graph"):
        assert graph.resolve_identity_suffix(
            "Alide", "Steinmark", _VARIANTS, "17 Feb 1937", "Friedenstal",
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Sterbweideenstal")
    _mint_variant(graph, "1937", "17 Feb 1937")
    with caplog.at_level(logging.DEBUG, logger="odessa_tool.graph"):
        assert graph.resolve_identity_suffix(
            "Alide", "Steinmark", _VARIANTS, "17 Feb 1937", "Sterbweideenstal",
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    _mint_variant(graph, "1937", "17 Feb 1937")
    with caplog.at_level(logging.DEBUG, logger="odessa_tool.graph"):
        assert graph.resolve_identity_suffix(
            "Alide", "Steinmark", _VARIANTS, "17 Feb 1937", "Friedenstal",
        ) is None
    assert any("[agreeing-suffix] action=prefer-default" in record.message
               for record in caplog.records)


def test_exact_suffix_rejoin_still_reaches_a_variant_the_default_does_not_state():
    """The M060/S03 contract is untouched when the default really differs."""
    graph = PersonGraph()
    default = graph.get_or_create_person("Alide", "Steinmark", _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="1888", birth_place="Friedenstal")
    variant_id = _mint_variant(graph, "1883", "1883")
    suffix = graph.resolve_identity_suffix(
        "Alide", "Steinmark", _VARIANTS, "1883", "Friedenstal",
    graph.merge_person_attrs(default.id, birth_year="1888", birth_place="Sterbweideenstal")
    variant_id = _mint_variant(graph, "1883", "1883")
    suffix = graph.resolve_identity_suffix(
        "Alide", "Steinmark", _VARIANTS, "1883", "Sterbweideenstal",
    graph.merge_person_attrs(default.id, birth_year="1888", birth_place="Friedenstal")
    variant_id = _mint_variant(graph, "1883", "1883")
    suffix = graph.resolve_identity_suffix(
        "Alide", "Steinmark", _VARIANTS, "1883", "Friedenstal",
    )
    assert suffix is not None
    rejoined = graph.get_or_create_person(
        "Alide", "Steinmark", _VARIANTS, 1, identity_suffix=suffix,
    )
    assert rejoined.id == variant_id


def test_rollback_restores_the_exact_suffix_shadowing():
    graph = PersonGraph(agreeing_suffix_rejoin=False)
    default = graph.get_or_create_person("Alide", "Steinmark", _VARIANTS, 0)
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    variant_id = _mint_variant(graph, "1937", "17 Feb 1937")
    suffix = graph.resolve_identity_suffix(
        "Alide", "Steinmark", _VARIANTS, "17 Feb 1937", "Friedenstal",
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Sterbweideenstal")
    variant_id = _mint_variant(graph, "1937", "17 Feb 1937")
    suffix = graph.resolve_identity_suffix(
        "Alide", "Steinmark", _VARIANTS, "17 Feb 1937", "Sterbweideenstal",
    graph.merge_person_attrs(default.id, birth_year="17 Feb 1937", birth_place="Friedenstal")
    variant_id = _mint_variant(graph, "1937", "17 Feb 1937")
    suffix = graph.resolve_identity_suffix(
        "Alide", "Steinmark", _VARIANTS, "17 Feb 1937", "Friedenstal",
    )
    assert suffix is not None
    rejoined = graph.get_or_create_person(
        "Alide", "Steinmark", _VARIANTS, 1, identity_suffix=suffix,
    )
    assert rejoined.id == variant_id


def test_cli_and_config_plumbing_and_readme_documentation():
    """The rollback is a real switch: default on, CLI off, documented."""
    from pathlib import Path

    from odessa_tool.cli import build_arg_parser
    from odessa_tool.config import CrawlConfig

    parser = build_arg_parser()
    default_args = parser.parse_args(["--given", "Lydia", "--surname", "Steinmark", "--contact", "x@example.invalid"])
    assert default_args.agreeing_suffix_rejoin is True
    off_args = parser.parse_args([
        "--given", "Lydia", "--surname", "Steinmark", "--contact", "x@example.invalid",
        "--no-agreeing-suffix-rejoin",
    ])
    assert off_args.agreeing_suffix_rejoin is False
    assert CrawlConfig(given_name="Lydia", surname="Steinmark").agreeing_suffix_rejoin is True

    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "--no-agreeing-suffix-rejoin" in readme
    assert "document-local disambiguator" in readme
