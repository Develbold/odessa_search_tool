"""M064/S03: the source-less mint guard and its field rollback.

The measured defect (the M064/S01 census's hollow same-name twin): identity
resolution can mint a competing same-name identity from a fact that carries
NO source document of its own for the vital data it states -- the
``document_url`` is empty, the models' documented honest-absence shape -- so
the split-off node is a claim nothing in the record evidences.

The guard (default ON, ``source_less_mint_guard`` /
``--no-source-less-mint-guard``) withholds that split: the fact routes to
the existing default identity, which receives an INV-03 note explaining the
withheld split, and exactly one name-free ``[identity-mint-guard]`` DEBUG
ledger line reports the reason and the two ids (the identity that kept the
fact and, when one exists, the identity the mint would have landed on).

What must NOT change:

- a fact WITH a source document (``source_less=False`` -- every
  extraction-produced fact on a live crawl) keeps minting exactly as today;
- the D074 record-context routing/minting contract is untouched (the record
  does state that data, in another block, and that behaviour is pinned by
  tests/test_record_context_identity.py);
- the guard's field rollback restores the pre-M064 minting byte-for-byte.

Every committed name is drawn from ``scripts/scan_personal_data.py``'s
SYNTHETIC_POOL (INV-05); the notes and ledger lines are asserted name-free.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.extraction import ExtractionResult, PersonFact
from odessa_tool.graph import PersonGraph, _composite_identity_suffix
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

VARIANTS = load_variant_table()

_GIVEN, _SURNAME = "August", "Quellenfeld"
_LOG = logging.getLogger("test_identity_mint_guard")


# ---------------------------------------------------------------------------
# Graph-level battery
# ---------------------------------------------------------------------------


def _graph_1882_default(
    *, guard_on: bool = True,
) -> tuple[PersonGraph, object]:
    """The default identity: "August Quellenfeld", born 1882 in Arzis.

    The default carries a document URL so it reads as the sourced keeper the
    census compares a hollow twin against -- the guard's note is the only
    difference the source-less fact is allowed to make.
    """
    graph = PersonGraph(source_less_mint_guard=guard_on)
    default = graph.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    graph.merge_person_attrs(
        default.id, birth_year="3 May 1882", birth_place="Arzis",
        sources=["https://example.invalid/graph-default.txt"],
    )
    return graph, default


def _identity_keys(graph: PersonGraph) -> set[str | None]:
    return {
        key[2] for key in graph._identity_index
        if key[0] == "august" and key[1] == "quellenfeld"
    }


def _guard_ledger_lines(caplog) -> list[str]:
    return [
        record.getMessage() for record in caplog.records
        if "[identity-mint-guard]" in record.getMessage()
    ]


def test_source_less_conflict_routes_to_default_instead_of_minting(caplog):
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph, default = _graph_1882_default()

    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1850", "Arzis", source_less=True,
    )

    # No minted suffix: the fact routes to the existing default identity.
    assert suffix is None
    assert _identity_keys(graph) == {None}, (
        "the source-less fact minted a competing same-name identity"
    )
    # The default keeps its own birth data (the conflicting datapoint never
    # overwrites a sourced value) and carries the INV-03 note.
    assert default.birth_year == "3 May 1882"
    assert any("source-less" in note for note in default.notes)
    lines = _guard_ledger_lines(caplog)
    assert len(lines) == 1, f"expected exactly one ledger line, got {lines}"
    assert "action=route" in lines[0]
    assert "reason=source-less-mint" in lines[0]
    assert f"person={default.id}" in lines[0]


def test_guard_ledger_names_the_two_ids_and_no_name(caplog):
    """The ledger line reports the two ids and never a name, place or URL."""
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph, default = _graph_1882_default()

    # A split-off identity already sits at the composite suffix the
    # source-less mint would reuse (M080/S01: the split key is the composite
    # digest, so the fixture is indexed under it directly), and it does NOT
    # positively agree with the source-less fact (the place differs), so the
    # guard's decision reaches the mint with a real ``related`` id at stake.
    variant_suffix = _composite_identity_suffix("1850", "Arzis", None, None)
    variant = graph.get_or_create_person(
        _GIVEN, _SURNAME, VARIANTS, 1, identity_suffix=variant_suffix,
    )
    graph.merge_person_attrs(variant.id, birth_year="1850", birth_place="Tarutino")

    # The source-less fact mints the SAME composite key, so the withhold's
    # ``related`` lookup names the variant -- while its differing place keeps
    # the two from positively agreeing.

    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1850", "Arzis", source_less=True,
    )
    assert suffix is None

    lines = _guard_ledger_lines(caplog)
    assert len(lines) == 1, lines
    line = lines[0]
    assert f"person={default.id}" in line
    assert f"related={variant.id}" in line
    for forbidden in (_GIVEN, _SURNAME, "Arzis", "Tarutino", "example.invalid"):
        assert forbidden not in line, f"{forbidden!r} leaked into the ledger line"


def test_rollback_restores_the_pre_m064_minting(caplog):
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph, default = _graph_1882_default(guard_on=False)

    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1850", "Arzis", source_less=True,
    )

    # Today's behaviour: the conflicting fact splits off its own identity.
    assert suffix == _composite_identity_suffix("1850", "Arzis", None, None)
    minted = graph.get_or_create_person(
        _GIVEN, _SURNAME, VARIANTS, 1, identity_suffix=suffix,
    )
    assert minted.id != default.id
    assert not any("source-less" in note for note in default.notes)
    assert _guard_ledger_lines(caplog) == []


def test_sourced_fact_still_mints_exactly_as_before():
    """The guard is scoped to source-less facts; a sourced conflict mints."""
    graph, default = _graph_1882_default()

    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1850", "Arzis", source_less=False,
    )

    assert suffix == _composite_identity_suffix("1850", "Arzis", None, None)
    minted = graph.get_or_create_person(
        _GIVEN, _SURNAME, VARIANTS, 1, identity_suffix=suffix,
    )
    assert minted.id != default.id
    assert not any("source-less" in note for note in default.notes)


def test_guard_note_is_written_once_and_each_mint_logs(caplog):
    """The note is written once; the ledger line is one per suppressed mint,
    so the number of withheld splits stays countable from the log."""
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph, default = _graph_1882_default()

    for _ in range(2):
        assert graph.resolve_identity_suffix(
            _GIVEN, _SURNAME, VARIANTS, "1850", "Arzis", source_less=True,
        ) is None

    notes = [note for note in default.notes if "source-less" in note]
    assert len(notes) == 1, notes
    assert len(_guard_ledger_lines(caplog)) == 2


def test_data_less_source_less_mention_is_untouched():
    graph, default = _graph_1882_default()

    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, None, None, source_less=True,
    ) is None
    assert not any("source-less" in note for note in default.notes)


def test_source_less_agreeing_fact_still_rejoins_the_variant(caplog):
    """A source-less fact that POSITIVELY agrees with one split-off variant
    rejoins it -- joining is not minting, so the guard never fires."""
    caplog.set_level(logging.INFO, logger="odessa_tool.graph")
    graph, _default = _graph_1882_default()
    variant_suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1850", "Tarutino",
    )
    variant = graph.get_or_create_person(
        _GIVEN, _SURNAME, VARIANTS, 1, identity_suffix=variant_suffix,
    )
    graph.merge_person_attrs(variant.id, birth_year="1850", birth_place="Tarutino")

    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1850", "Tarutino", source_less=True,
    )

    assert suffix == variant_suffix
    assert _guard_ledger_lines(caplog) == []
    assert any("[identity-rejoined]" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# Crawl seam (real orchestrator, stubbed transport)
# ---------------------------------------------------------------------------

_SEED_URL = "https://example.invalid/mint_guard_seed.txt"
_TWIN_URL = "https://example.invalid/mint_guard_twin.txt"

_SEED_DOC = (
    "husband:   Quellenfeld   August      3 May 1882 Arzis\n"
    "wife:      Dornbrunn     Berta       1885 Arzis\n"
)

# The second document states the conflicting 1850 datapoint but carries NO
# provenance of its own for it (the fact enters through the extraction seam
# with an empty ``document_url``) -- exactly the source-less fact shape.
_TWIN_DOC = (
    "husband:   Quellenfeld   August      1850 Arzis\n"
)


def _fake_extract_factory(real_extract, *, twin_document_url: str):
    """Delegate to the real extractor except for the twin document, whose
    source-less PersonFact enters through this seam (no bundled parser emits
    a fact with an empty ``document_url`` from live document text)."""

    def fake_extract(
        document_text, subject_given, subject_surname, document_url, **kwargs,
    ):
        if document_url == twin_document_url:
            result = ExtractionResult()
            result.person_facts.append(
                PersonFact(
                    "August Quellenfeld",
                    birth_year="1850",
                    birth_place="Arzis",
                    is_subject=True,
                    document_url="",  # source-less: nothing evidences the claim
                )
            )
            return result
        return real_extract(
            document_text, subject_given, subject_surname, document_url, **kwargs,
        )

    return fake_extract


def _run_crawl(monkeypatch, *, guard_on: bool) -> PersonGraph:
    documents = {_SEED_URL: _SEED_DOC, _TWIN_URL: _TWIN_DOC}

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits,
        state=None,
    ):
        if (given, surname) == (_GIVEN, _SURNAME):
            return [
                SearchHit(document_url=_SEED_URL, snippet=_SEED_DOC),
                SearchHit(document_url=_TWIN_URL, snippet=_TWIN_DOC),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)
    monkeypatch.setattr(
        crawl, "extract_relatives",
        _fake_extract_factory(crawl.extract_relatives, twin_document_url=_TWIN_URL),
    )

    config = CrawlConfig(
        given_name=_GIVEN,
        surname=_SURNAME,
        max_tree_search_depth=0,
        max_requests=20,
        contact="test@example.invalid",
        use_cache=False,
        cache_dir=None,
        source_less_mint_guard=guard_on,
    )
    return crawl.run_crawl(config, _LOG)


def _quellenfeld_people(graph: PersonGraph):
    return [
        person for person in graph.people()
        if person.primary_given == _GIVEN and person.primary_surname == _SURNAME
    ]


def test_crawl_seam_guard_on_withholds_the_competing_node(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph = _run_crawl(monkeypatch, guard_on=True)

    people = _quellenfeld_people(graph)
    assert len(people) == 1, (
        "the source-less fact minted a competing same-name node: "
        f"{[p.id for p in people]}"
    )
    assert any("source-less" in note for note in people[0].notes)
    suffixes = {
        key[2] for key in graph._identity_index
        if key[0] == "august" and key[1] == "quellenfeld"
    }
    assert suffixes == {None}
    assert any(
        "[identity-mint-guard]" in record.getMessage()
        for record in caplog.records
    )


def test_crawl_seam_rollback_restores_the_competing_node(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph = _run_crawl(monkeypatch, guard_on=False)

    people = _quellenfeld_people(graph)
    assert len(people) == 2, (
        "the rollback must restore today's minting (two same-name nodes), got "
        f"{[p.id for p in people]}"
    )
    assert not any(
        "[identity-mint-guard]" in record.getMessage()
        for record in caplog.records
    )


def test_cli_flag_and_config_field_default_on():
    from odessa_tool.cli import build_arg_parser

    parser = build_arg_parser()
    args = parser.parse_args(["--given", "August", "--surname", "Quellenfeld"])
    assert args.source_less_mint_guard is True
    args = parser.parse_args([
        "--given", "August", "--surname", "Quellenfeld",
        "--no-source-less-mint-guard",
    ])
    assert args.source_less_mint_guard is False
    assert CrawlConfig(given_name=_GIVEN, surname=_SURNAME).source_less_mint_guard is True


# ---------------------------------------------------------------------------
# T02: the agreeing-fact half of the same guard
# ---------------------------------------------------------------------------
# A fact whose stated birth data POSITIVELY agrees with the existing default
# identity (every stated pair conflict-free under the machinery's own
# comparisons, at least one stated pair exactly equal) is evidence of the same
# person, so the same default-on guard may not let it mint a competing
# identity. The one shape that reaches the mint path with agreeing birth data
# is the R099 death-event disagreement -- no birth year on either side, the
# same birth place, differently dated death events -- where the birth datum
# agrees and the dated death event does not. That agreement is ambiguous, so
# the split is withheld with an INV-03 note and the death disagreement lands
# as the ordinary M047/S03 reviewable note instead of a second node.
#
# What must NOT change: R099's death-register reach (no birth data stated on
# either side -- nothing to agree on, so the dated death event remains the only
# anchor and the split stands), and the rollback flag, which restores the split
# for the agreeing case as well.


_AGREEMENT_NOTE_FRAGMENT = "A birth datapoint positively agrees with this identity"


def _graph_place_only_default(*, guard_on: bool = True) -> tuple[PersonGraph, object]:
    """The default identity of the R099 shape: no birth year, born in Arzis,
    death 3 Sep 1876 -- the death event is its only dated anchor."""
    graph = PersonGraph(source_less_mint_guard=guard_on)
    default = graph.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    graph.merge_person_attrs(
        default.id, birth_place="Arzis", death_year="3 Sep 1876",
        sources=["https://example.invalid/graph-default.txt"],
    )
    return graph, default


def _agreement_ledger_lines(caplog) -> list[str]:
    return [
        record.getMessage() for record in caplog.records
        if "reason=ambiguous-birth-agreement" in record.getMessage()
    ]


def test_agreeing_fact_routes_to_the_default_and_never_mints(caplog):
    """The unambiguous agreeing fact: same birth year and place as the
    default, nothing pulling the other way. It routes to the default
    identity -- silently, because the guard has nothing to withhold."""
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph, default = _graph_1882_default()

    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, "1882", "Arzis", "1950",
    )

    assert suffix is None
    assert _identity_keys(graph) == {None}
    assert default.birth_year == "3 May 1882"
    assert not any(_AGREEMENT_NOTE_FRAGMENT in note for note in default.notes)
    assert _guard_ledger_lines(caplog) == []


def test_ambiguous_agreement_withholds_the_split_with_a_note(caplog):
    """Birth agreement and a differently dated death event point opposite
    ways: the split is withheld, the fact stays on the default, and the
    default carries the INV-03 note plus one name-free ledger line."""
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph, default = _graph_place_only_default()

    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, None, "Arzis", "1 Jan 1890",
    )

    assert suffix is None, "an agreeing fact minted a competing identity"
    assert _identity_keys(graph) == {None}
    notes = [note for note in default.notes if _AGREEMENT_NOTE_FRAGMENT in note]
    assert len(notes) == 1, notes
    lines = _agreement_ledger_lines(caplog)
    assert len(lines) == 1, lines
    line = lines[0]
    assert "action=route" in line
    assert f"person={default.id}" in line
    assert "related=-" in line
    for forbidden in (_GIVEN, _SURNAME, "Arzis", "example.invalid"):
        assert forbidden not in line, f"{forbidden!r} leaked into the ledger line"


def test_withheld_split_leaves_the_death_disagreement_as_a_note():
    """The withheld split is not the end of the story: the fact still merges
    onto the default (INV-03 keeps the person), and the death disagreement
    lands as the ordinary M047/S03 reviewable note -- one node, no second
    identity, and the first-seen death date wins."""
    graph, default = _graph_place_only_default()

    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, None, "Arzis", "1 Jan 1890",
    )
    graph.merge_person_attrs(
        default.id, birth_place="Arzis", death_year="1 Jan 1890",
    )

    assert suffix is None
    assert len(_quellenfeld_people(graph)) == 1
    assert default.death_year == "3 Sep 1876", "the first-seen date must win"
    assert any(
        note.startswith("Sources disagree on death year") for note in default.notes
    )


def test_ambiguous_note_is_written_once_and_each_mint_logs(caplog):
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph, default = _graph_place_only_default()

    for _ in range(2):
        assert graph.resolve_identity_suffix(
            _GIVEN, _SURNAME, VARIANTS, None, "Arzis", "1 Jan 1890",
        ) is None

    notes = [note for note in default.notes if _AGREEMENT_NOTE_FRAGMENT in note]
    assert len(notes) == 1, notes
    assert len(_agreement_ledger_lines(caplog)) == 2


def test_rollback_restores_the_death_event_split_for_the_agreeing_fact(caplog):
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph, default = _graph_place_only_default(guard_on=False)

    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, None, "Arzis", "1 Jan 1890",
    )

    assert suffix == _composite_identity_suffix(None, "Arzis", "1 Jan 1890", None), (
        "today's behaviour: the death event splits"
    )
    minted = graph.get_or_create_person(
        _GIVEN, _SURNAME, VARIANTS, 1, identity_suffix=suffix,
    )
    assert minted.id != default.id
    assert not any(_AGREEMENT_NOTE_FRAGMENT in note for note in default.notes)
    assert _guard_ledger_lines(caplog) == []


def test_death_register_shape_still_splits_with_the_guard_on():
    """R099's own reach: two death events for a name that states NO birth
    data at all. There is no stated pair to agree on, so the death event is
    the only anchor and the split stands."""
    graph = PersonGraph()
    default = graph.get_or_create_person(_GIVEN, _SURNAME, VARIANTS, 0)
    graph.merge_person_attrs(default.id, death_year="3 Sep 1876")

    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, None, None, "1 Jan 1878",
    ) == "1878"


def test_source_less_fact_with_agreeing_data_reports_the_agreement(caplog):
    """Precedence: the data agreement is the primary reason (it would
    withhold the split for a sourced fact too), so a source-less fact that
    also agrees is reported as the agreement, not as missing provenance."""
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph, default = _graph_place_only_default()

    assert graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, VARIANTS, None, "Arzis", "1 Jan 1890",
        source_less=True,
    ) is None

    lines = _guard_ledger_lines(caplog)
    assert len(lines) == 1, lines
    assert "reason=ambiguous-birth-agreement" in lines[0]
    assert "reason=source-less-mint" not in lines[0]
    assert len([n for n in default.notes if _AGREEMENT_NOTE_FRAGMENT in n]) == 1


# ---------------------------------------------------------------------------
# T02 crawl seam (real orchestrator, stubbed transport)
# ---------------------------------------------------------------------------

_AGREE_SEED_URL = "https://example.invalid/mint_guard_agree_seed.txt"
_AGREE_TWIN_URL = "https://example.invalid/mint_guard_agree_twin.txt"


def _agreeing_extract_factory(real_extract):
    """Both documents enter through the extraction seam as SOURCED facts (a
    live extraction always states its URL), so only the agreeing-fact half of
    the guard can be what withholds the split. Neither document is emitted by
    a bundled parser with this shape (a birth place and a death event, but no
    birth year), which is why the seam is stubbed rather than the text."""
    facts = {
        _AGREE_SEED_URL: ("Arzis", "3 Sep 1876"),
        _AGREE_TWIN_URL: ("Arzis", "1 Jan 1890"),
    }

    def fake_extract(
        document_text, subject_given, subject_surname, document_url, **kwargs,
    ):
        if document_url in facts:
            birth_place, death_year = facts[document_url]
            result = ExtractionResult()
            result.person_facts.append(
                PersonFact(
                    "August Quellenfeld",
                    birth_place=birth_place,
                    death_year=death_year,
                    is_subject=True,
                    document_url=document_url,
                )
            )
            return result
        return real_extract(
            document_text, subject_given, subject_surname, document_url, **kwargs,
        )

    return fake_extract


def _run_agreeing_crawl(monkeypatch, *, guard_on: bool) -> PersonGraph:
    documents = {_AGREE_SEED_URL: "seed", _AGREE_TWIN_URL: "twin"}

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits,
        state=None,
    ):
        if (given, surname) == (_GIVEN, _SURNAME):
            return [
                SearchHit(document_url=_AGREE_SEED_URL, snippet="seed"),
                SearchHit(document_url=_AGREE_TWIN_URL, snippet="twin"),
            ]
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)
    monkeypatch.setattr(
        crawl, "extract_relatives", _agreeing_extract_factory(crawl.extract_relatives),
    )

    config = CrawlConfig(
        given_name=_GIVEN,
        surname=_SURNAME,
        max_tree_search_depth=0,
        max_requests=20,
        contact="test@example.invalid",
        use_cache=False,
        cache_dir=None,
        source_less_mint_guard=guard_on,
    )
    return crawl.run_crawl(config, _LOG)


def test_crawl_seam_agreeing_fact_does_not_mint(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph = _run_agreeing_crawl(monkeypatch, guard_on=True)

    people = _quellenfeld_people(graph)
    assert len(people) == 1, (
        "the agreeing fact minted a competing same-name node: "
        f"{[(p.id, p.birth_place, p.death_year) for p in people]}"
    )
    assert any(_AGREEMENT_NOTE_FRAGMENT in note for note in people[0].notes)
    assert len(_agreement_ledger_lines(caplog)) == 1
    suffixes = {
        key[2] for key in graph._identity_index
        if key[0] == "august" and key[1] == "quellenfeld"
    }
    assert suffixes == {None}


def test_crawl_seam_rollback_restores_the_split_for_the_agreeing_fact(
    monkeypatch, caplog,
):
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph = _run_agreeing_crawl(monkeypatch, guard_on=False)

    people = _quellenfeld_people(graph)
    assert len(people) == 2, (
        "the rollback must restore today's death-event split, got "
        f"{[(p.id, p.birth_place, p.death_year) for p in people]}"
    )
    assert _guard_ledger_lines(caplog) == []
    assert not any(_AGREEMENT_NOTE_FRAGMENT in note for p in people for note in p.notes)
