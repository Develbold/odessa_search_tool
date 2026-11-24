"""M068/S02 parent-statement identity guard, end to end through the crawl.

The guard's graph-side comparison is pinned in
``tests/test_parent_statement_guard.py``; this battery proves the two crawl
seams that make it real:

* the comparison seam (``crawl.run_crawl``'s pcf loop) hands the graph the
  ROW's own reading of both parent cells, so a statement-differing pair still
  splits into distinct identities exactly as D214 did, and
* the record seam persists each parent cell's statement on the parent-child
  edge, so a later comparison reads what the record said instead of whatever
  node a duplicate lookup returned (``_recorded_parent_statements``).

Two synthetic family sheets share the child name Hans Brenner with different
stated parent pairs (Otto Brenner + Marta Kessler vs Sterbweiderich Brenner +
Katharina Weber). The second sheet is reached as a search hit for the child,
so its facts are the record's own statement about that name. Every name is
drawn from ``scripts/scan_personal_data.py``'s SYNTHETIC_POOL (INV-05).
"""

from __future__ import annotations

import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph, build_parent_statement
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table

_LOG = logging.getLogger("test_crawl_parent_statement_guard")

_DOC_A_URL = "https://example.invalid/parent_statement_a.txt"
_DOC_B_URL = "https://example.invalid/parent_statement_b.txt"

# Document A: the first family's sheet -- the child's default identity.
_DOC_A = "\n".join(
    [
        "Family group sheet extract, Sterbweideenstal (R. Vennhaus)",
        "",
        "husband:   Brenner       Otto        1880 Sterbweideenstal",
        "wife:      Kessler       Marta       1885 Sterbweideenstal",
        "children:                 Hans        1905 Sterbweideenstal",
    ]
)

# Document B: a DIFFERENT family's sheet stating the same child name with a
# different parent pair (same stated child birth data, so the pair is the
# only signal). Reached as a search hit for the child.
_DOC_B = "\n".join(
    [
        "Family group sheet extract, Tarutino (R. Vennhaus)",
        "",
        "husband:   Brenner       Sterbweiderich   1875 Sterbweideenstal",
        "wife:      Weber         Katharina   1880 Neu Arzis",
        "children:                 Hans        1905 Sterbweideenstal",
    ]
)

_VARIANTS = load_variant_table()

# The statements the two sheets state for their parent cells, built exactly
# as the crawl seam builds them (canonical name + the ROW's stated vitals).
_A_PAIR = frozenset(
    {
        build_parent_statement("Otto", "Brenner", "1880", "Sterbweideenstal", _VARIANTS),
        build_parent_statement("Marta", "Kessler", "1885", "Sterbweideenstal", _VARIANTS),
    }
)
_B_PAIR = frozenset(
    {
        build_parent_statement("Sterbweiderich", "Brenner", "1875", "Sterbweideenstal", _VARIANTS),
        build_parent_statement("Katharina", "Weber", "1880", "Neu Arzis", _VARIANTS),
    }
)


def _run_crawl(monkeypatch, *, guard_on: bool, observed: list | None = None) -> PersonGraph:
    documents = {_DOC_A_URL: _DOC_A, _DOC_B_URL: _DOC_B}

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Otto", "Brenner"):
            return [SearchHit(document_url=_DOC_A_URL, snippet=_DOC_A)]
        if (given, surname) == ("Hans", "Brenner"):
            # Document B is this name's other record: its own sheet states a
            # different parent pair for the same child name.
            return [SearchHit(document_url=_DOC_B_URL, snippet=_DOC_B)]
        return []

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    if observed is not None:
        # Observe (never replace) the comparison seam: every call the pcf
        # loop makes must carry the row's own pair statements when it has a
        # complete pair to compare.
        original = PersonGraph.resolve_child_identity_suffix_for_parent_conflict

        def recording(self, *args, **kwargs):
            observed.append(kwargs.get("parent_pair_statements"))
            return original(self, *args, **kwargs)

        monkeypatch.setattr(
            PersonGraph, "resolve_child_identity_suffix_for_parent_conflict", recording,
        )

    config = CrawlConfig(
        given_name="Otto",
        surname="Brenner",
        max_tree_search_depth=2,
        max_requests=200,
        contact="test@example.invalid",
        parent_statement_identity_guard=guard_on,
    )
    return crawl.run_crawl(config, _LOG)


def _hans_identities(graph: PersonGraph) -> list:
    return [
        person for person in graph.people()
        if person.primary_given == "Hans" and person.primary_surname == "Brenner"
    ]


def _parent_ids(graph: PersonGraph, person_id: str) -> set[str]:
    return {
        rel.person_a for rel in graph.relationships()
        if rel.type == "parent-child" and rel.person_b == person_id
    }


def _statement_bearing_hans(graph: PersonGraph) -> dict[frozenset, object]:
    """The Hans Brenner identities keyed by their recorded parent statements."""
    by_statements = {}
    for person in _hans_identities(graph):
        statements = graph._recorded_parent_statements(person.id)
        if statements is not None:
            by_statements[statements] = person
    return by_statements


def test_statement_differing_parent_pair_still_splits(monkeypatch):
    """D214's split is preserved: a different parent pair is a different family."""
    graph = _run_crawl(monkeypatch, guard_on=True)

    by_statements = _statement_bearing_hans(graph)
    assert _A_PAIR in by_statements, (
        "the first sheet's parent pair was not persisted on a Hans identity: "
        f"{ {tuple(sorted(s)) for s in by_statements} }"
    )
    assert _B_PAIR in by_statements, (
        "the second sheet's differing parent pair did not split off a distinct "
        f"identity: { {tuple(sorted(s)) for s in by_statements} }"
    )
    default_hans, split_hans = by_statements[_A_PAIR], by_statements[_B_PAIR]
    assert default_hans.id != split_hans.id
    # Each identity keeps exactly its own stated pair -- two edges, two
    # statements, no cross-contamination.
    for person, expected in ((default_hans, _A_PAIR), (split_hans, _B_PAIR)):
        assert graph._recorded_parent_statements(person.id) == expected
        assert len(_parent_ids(graph, person.id)) == 2


def test_comparison_seam_carries_the_row_stated_pair(monkeypatch):
    """The split came from the STATEMENT comparison, not the node-id fallback."""
    observed: list = []
    _run_crawl(monkeypatch, guard_on=True, observed=observed)

    complete = [pair for pair in observed if pair is not None]
    assert complete, "the pcf loop never handed the graph a complete parent pair"
    assert all(len(pair) == 2 for pair in complete), complete
    assert _B_PAIR in {frozenset(pair) for pair in complete}, (
        "the second sheet's stated pair never reached the comparison seam: "
        f"{[frozenset(p) for p in complete]}"
    )


def test_rollback_flag_restores_the_node_id_path(monkeypatch, caplog):
    """``parent_statement_identity_guard=False`` keeps the pre-M068 behavior."""
    caplog.set_level(logging.DEBUG, logger=_LOG.name)
    caplog.set_level(logging.DEBUG, logger="odessa_tool.graph")
    graph = _run_crawl(monkeypatch, guard_on=False)

    # The field rollback reached the graph the crawl actually used.
    assert graph.parent_statement_identity_guard is False
    # The node-id comparison also splits this pair (the ids differ), so the
    # rollback changes the comparison, not the outcome here.
    assert _A_PAIR in _statement_bearing_hans(graph)
    assert _B_PAIR in _statement_bearing_hans(graph)
    # No statement-mode refusal, hence no ledger line.
    assert not [
        record for record in caplog.records
        if "[parent-statement]" in record.getMessage()
    ]


def test_cli_flag_and_config_field_default_on():
    from odessa_tool.cli import build_arg_parser

    parser = build_arg_parser()
    args = parser.parse_args(["--given", "Otto", "--surname", "Brenner"])
    assert args.parent_statement_identity_guard is True
    args = parser.parse_args([
        "--given", "Otto", "--surname", "Brenner",
        "--no-parent-statement-identity-guard",
    ])
    assert args.parent_statement_identity_guard is False
    assert CrawlConfig(given_name="Otto", surname="Brenner").parent_statement_identity_guard is True


def test_rollback_flag_is_documented_and_reaches_the_config(tmp_path, monkeypatch):
    """The revert path D215 needs: flag, README row, config field, real crawl."""
    from pathlib import Path

    from odessa_tool import cli

    readme = (Path(__file__).resolve().parent.parent / "README.md").read_text(
        encoding="utf-8",
    )
    row = next(
        line for line in readme.splitlines()
        if line.lstrip().startswith("| `--no-parent-statement-identity-guard`")
    )
    assert "Do not compare parent statements" in row
    assert "restores today's node-id comparison exactly" in row
    # The prose paragraph carries the rule itself, not just the flag table.
    prose = readme.replace("\n", " ")
    assert "Same-named child, different parent pair" in prose
    assert "[parent-statement]" in prose

    captured = {}

    def fake_run_crawl(config, logger, state=None, **kwargs):
        captured["config"] = config
        return PersonGraph()

    monkeypatch.setattr(cli, "run_crawl", fake_run_crawl)
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)

    exit_code = cli.main([
        "--given", "Otto", "--surname", "Brenner",
        "--contact", "test@example.invalid",
        "--no-parent-statement-identity-guard",
        "--output-dir", str(tmp_path), "--formats", "csv", "--yes",
    ])

    assert exit_code == 0
    assert captured["config"].parent_statement_identity_guard is False


# ---------------------------------------------------------------------------
# Record seam source: the ROW's own stated values, never D074 context
# ---------------------------------------------------------------------------
# D074 record-context birth data is identity-routing metadata attached to a
# side whose own row states none; it is never merged into the person and never
# exported. The persisted statement must be "as the row states it", so a
# context-supplied year may route the identity but must never appear on the
# edge (MEM1170). The fact enters through the extraction seam, which is the
# only way to state a context year without a full second block.


_CONTEXT_DOC = "\n".join(
    [
        "Family group sheet extract, Sterbweideenstal (R. Vennhaus)",
        "",
        "husband:   Brenner       Otto        1880 Sterbweideenstal",
        "wife:      Kessler       Marta       1885 Sterbweideenstal",
        "children:                 Anna        1910 Sterbweideenstal",
    ]
)


def test_record_seam_persists_the_row_statement_not_the_context_fallback(monkeypatch):
    from odessa_tool.extraction import ExtractionResult, ParentChildFact

    doc_url = "https://example.invalid/parent_statement_context.txt"
    real_extract = crawl.extract_relatives

    def fake_extract(document_text, subject_given, subject_surname, document_url, **kwargs):
        if document_url != doc_url:
            return real_extract(
                document_text, subject_given, subject_surname, document_url, **kwargs,
            )
        result = ExtractionResult()
        # The parent cell states NO birth data of its own; the record's other
        # block states 1880 for that canonical name (the D074 routing shape).
        result.parent_child_facts.append(
            ParentChildFact(
                "Brenner, Otto", "Kessler, Anna", doc_url, "husband: Brenner Otto",
                parent_context_birth_year="1880",
                parent_context_birth_place="Sterbweideenstal",
                child_birth_year="1910",
            )
        )
        return result

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        if (given, surname) == ("Otto", "Brenner"):
            return [SearchHit(document_url=doc_url, snippet=_CONTEXT_DOC)]
        return []

    def fake_fetch_document(session, url, logger):
        return _CONTEXT_DOC if url == doc_url else ""

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)
    monkeypatch.setattr(crawl, "extract_relatives", fake_extract)

    graph = crawl.run_crawl(
        CrawlConfig(
            given_name="Otto", surname="Brenner",
            max_tree_search_depth=1, max_requests=50,
            contact="test@example.invalid",
        ),
        _LOG,
    )

    anna = next(
        person for person in graph.people()
        if person.primary_given == "Anna" and person.primary_surname == "Kessler"
    )
    statements = graph._recorded_parent_statements(anna.id)
    assert statements == frozenset(
        {build_parent_statement("Otto", "Brenner", None, None, _VARIANTS)}
    ), statements
    # D074 context data is routing metadata only -- it is never merged onto
    # the person -- so the statement above is the only thing the record
    # stated about this parent cell.
    parent = graph.get_person(next(iter(_parent_ids(graph, anna.id))))
    assert parent.birth_year is None
