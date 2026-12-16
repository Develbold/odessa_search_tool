"""Byproduct recording pass contracts (M093/S02/T05, SPEC section 6).

The gate refuses a search slot, never a person (INV-03 / SCOPE-03): an
out-of-scope person who appears in a row of a fetched document keeps a node,
that row's facts and exactly one explanatory source note, and is never
searched. These tests run the real ``crawl.run_crawl`` orchestrator over
stubbed transport (the ``tests/test_crawl_eligibility_gate.py`` pattern:
monkeypatched ``crawl.discover_form`` / ``crawl.search_all_categories`` /
``crawl.fetch_document``), so the post-crawl pass is exercised against the
real graph the run produced with zero live requests.

INV-05: every name comes from ``SYNTHETIC_POOL``; the documents below are
synthetic rows of the same shape as the register fixtures.

Synthetic family shape (same as the S02 gate battery, minus the late link):

  Root: Otto Brenner.
  His parents: Friedrich Brenner + Marta Keller; his sibling August Brenner.
  His paternal grandparents: Wilhelm Brenner + Martha Fischer.
  His wife: Anna Weber; their children Karl and Emma.
  Anna's parents: Gustav Weber + Berta Keller (in-law parents, in scope).
  Anna's sibling Emil Weber -- out of the ring, the byproduct person.
"""

from __future__ import annotations

import json
import logging

from odessa_tool import crawl, kinship
from odessa_tool.config import CrawlConfig
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship, SearchHit
from odessa_tool.normalization import load_variant_table

# ---------------------------------------------------------------------------
# Synthetic fixture documents (all names from SYNTHETIC_POOL -- INV-05)
# ---------------------------------------------------------------------------

_URL_NUCLEAR = "https://example.invalid/otto_nuclear.txt"
_URL_PARENTS = "https://example.invalid/otto_parents.txt"
_URL_GRANDPARENTS = "https://example.invalid/friedrich_grandparents.txt"
_URL_ANNA_FAMILY = "https://example.invalid/weber_anna_family.txt"
# A second document naming the same out-of-scope family. Its URL sorts BEFORE
# _URL_ANNA_FAMILY on purpose, so a note that merely preserved arrival order
# would fail the sorted-order assertion.
_URL_ANNA_FAMILY_ALT = "https://example.invalid/anna_family_alt.txt"
_URL_EMIL_FAMILY = "https://example.invalid/weber_emil_family.txt"

_TEXT_NUCLEAR = (
    "husband:   Brenner        Otto             1 Jan 1890 Arzis\n"
    "wife:      Weber          Anna             1 Jan 1892 Arzis\n"
    "children:                 Karl             1 Jan 1920 Arzis\n"
    "children:                 Emma             1 Jan 1922 Arzis\n"
)

_TEXT_PARENTS = (
    "husband:   Brenner        Friedrich        1 Jan 1860 Arzis\n"
    "wife:      Keller         Marta            1 Jan 1862 Arzis\n"
    "children:                 Otto             1 Jan 1890 Arzis\n"
    "children:                 August           1 Jan 1893 Arzis\n"
)

_TEXT_GRANDPARENTS = (
    "husband:   Brenner        Wilhelm          1 Jan 1835 Arzis\n"
    "wife:      Fischer        Martha           1 Jan 1837 Arzis\n"
    "children:                 Friedrich        1 Jan 1860 Arzis\n"
)

# Anna is a child here, so her parents (the in-law parents Gustav/Berta) and
# her sibling Emil (out of the ring) are recorded from this row.
_TEXT_ANNA_FAMILY = (
    "husband:   Weber          Gustav           1 Jan 1860 Arzis\n"
    "wife:      Keller         Berta            1 Jan 1862 Arzis\n"
    "children:                 Anna             1 Jan 1892 Arzis\n"
    "children:                 Emil             1 Jan 1895 Arzis\n"
)

# Emil's own family sheet (override run): a wife and a child, both recorded as
# people but never enqueued because Emil is a terminal direct subject.
_TEXT_EMIL_FAMILY = (
    "husband:   Weber          Emil             1 Jan 1895 Arzis\n"
    "wife:      Weber          Pauline          1 Jan 1897 Arzis\n"
    "children:                 Konrad           1 Jan 1925 Arzis\n"
)

_RING_NAMES = {
    "Otto Brenner",
    "Friedrich Brenner",
    "Marta Keller",
    "August Brenner",
    "Wilhelm Brenner",
    "Martha Fischer",
    "Karl Brenner",
    "Emma Brenner",
    "Anna Weber",
    "Gustav Weber",
    "Berta Keller",
}


def _docs() -> dict[str, str]:
    return {
        _URL_NUCLEAR: _TEXT_NUCLEAR,
        _URL_PARENTS: _TEXT_PARENTS,
        _URL_GRANDPARENTS: _TEXT_GRANDPARENTS,
        _URL_ANNA_FAMILY: _TEXT_ANNA_FAMILY,
        _URL_ANNA_FAMILY_ALT: _TEXT_ANNA_FAMILY,
        _URL_EMIL_FAMILY: _TEXT_EMIL_FAMILY,
    }


def _hits(
    *, emil_doc: bool = False, extra_anna_doc: bool = False,
) -> dict[tuple[str, str], list[SearchHit]]:
    anna_hits = [SearchHit(document_url=_URL_ANNA_FAMILY, snippet=_TEXT_ANNA_FAMILY)]
    if extra_anna_doc:
        anna_hits.append(
            SearchHit(document_url=_URL_ANNA_FAMILY_ALT, snippet=_TEXT_ANNA_FAMILY)
        )
    hits = {
        ("Otto", "Brenner"): [
            SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
            SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
        ],
        ("Friedrich", "Brenner"): [
            SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS),
        ],
        ("Anna", "Weber"): anna_hits,
    }
    if emil_doc:
        hits[("Emil", "Weber")] = [
            SearchHit(document_url=_URL_EMIL_FAMILY, snippet=_TEXT_EMIL_FAMILY),
        ]
    return hits


def _config(tmp_path, **overrides) -> CrawlConfig:
    values = dict(
        given_name="Otto",
        surname="Brenner",
        max_tree_search_depth=2,
        max_generations=5,
        max_requests=500,
        search_strategy="direct-first",
        contact="test@example.invalid",
        output_dir=tmp_path,
    )
    values.update(overrides)
    return CrawlConfig(**values)


def _install_stubs(monkeypatch, hits, docs) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        calls.append((given, surname))
        return hits.get((given, surname), [])

    def fake_fetch_document(session, url, logger):
        return docs.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)
    return calls


def _run(config, monkeypatch, *, extra_anna_doc: bool = False):
    hits = _hits(
        emil_doc=("Emil", "Weber") in config.search_subjects,
        extra_anna_doc=extra_anna_doc,
    )
    calls = _install_stubs(monkeypatch, hits, _docs())
    graph = crawl.run_crawl(config, logging.getLogger("test_byproduct_notes"))
    return calls, graph


def _root(graph):
    return next(
        person for person in graph.people()
        if "Otto" in person.given_names and "Brenner" in person.surnames
    )


def _person(graph, given: str, surname: str):
    return next(
        person for person in graph.people()
        if given in person.given_names and surname in person.surnames
    )


def _byproduct_notes(graph) -> list[tuple[str, str]]:
    """Every (display name, note) pair carrying the byproduct prefix."""
    return [
        (person.display_name(), note)
        for person in graph.people()
        for note in person.notes
        if note.startswith(crawl.OUT_OF_SCOPE_NOTE_PREFIX)
    ]


def _scope_summary(tmp_path, config) -> dict:
    path = tmp_path / f"{config.export_base_name}{crawl.SCOPE_SUMMARY_SUFFIX}"
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. Node + row facts + one note survive a refused search slot
# ---------------------------------------------------------------------------

def test_out_of_scope_row_person_gets_node_facts_and_one_note(monkeypatch, tmp_path):
    """Emil (sibling of the affinal Anna) is never searched, yet keeps his
    node, the row fact the document stated, and exactly one note."""
    config = _config(tmp_path)
    calls, graph = _run(config, monkeypatch)

    assert ("Emil", "Weber") not in calls, (
        "an out-of-scope person must never get a search slot"
    )

    emil = _person(graph, "Emil", "Weber")
    assert emil is not None, "INV-03: the refused search slot must not drop the node"

    # The row's facts survive: the child row stated a birth date, sourced from
    # the family sheet that named him.
    emil_statements = list(emil.statements.values())
    assert any(
        statement.field == "birth_year"
        and "1895" in str(statement.value)
        and statement.document_url == _URL_ANNA_FAMILY
        for statement in emil_statements
    ), "the byproduct person must keep the row facts the document stated"
    assert any(
        statement.field == "birth_place"
        and statement.document_url == _URL_ANNA_FAMILY
        for statement in emil_statements
    )
    assert "1895" in (emil.birth_year or "")

    assert len(emil.notes) == 1, "exactly one note per person, never one per document"
    note = emil.notes[0]
    assert note.startswith(crawl.OUT_OF_SCOPE_NOTE_PREFIX)
    assert _URL_ANNA_FAMILY in note

    # And he is the only byproduct person in this fixture.
    assert [name for name, _note in _byproduct_notes(graph)] == ["Emil Weber"]


# ---------------------------------------------------------------------------
# 2. The note text: prefix, separator, sorted distinct URLs
# ---------------------------------------------------------------------------

def test_note_lists_each_source_document_once_in_sorted_order(monkeypatch, tmp_path):
    """A person stated by two documents is named once per document, sorted.

    The alternate URL sorts before the primary one, so arrival order and note
    order differ -- the sort is what the assertion measures.
    """
    config = _config(tmp_path)
    _calls, graph = _run(config, monkeypatch, extra_anna_doc=True)

    emil = _person(graph, "Emil", "Weber")
    assert len(emil.notes) == 1
    expected_urls = ", ".join(
        sorted([_URL_ANNA_FAMILY, _URL_ANNA_FAMILY_ALT])
    )
    assert emil.notes[0] == (
        f"{crawl.OUT_OF_SCOPE_NOTE_PREFIX}; source document(s): {expected_urls}"
    ), "the note must deduplicate and lexicographically sort its source URLs"
    # Sorted order really is the reverse of the arrival/fixture order here.
    assert _URL_ANNA_FAMILY_ALT in emil.notes[0].split(": ", 1)[1].split(", ")[0]
    assert emil.notes[0].count(_URL_ANNA_FAMILY_ALT) == 1
    assert emil.notes[0].count(_URL_ANNA_FAMILY) == 1
    assert emil.notes[0].count("document(s):") == 1


# ---------------------------------------------------------------------------
# 3. The mandatory searched-set exclusion
# ---------------------------------------------------------------------------

def test_searched_person_never_gets_a_byproduct_note(monkeypatch, tmp_path):
    """A person outside the final ring but searched in this run is not noted.

    The override admits the out-of-scope Emil as a terminal direct search, so
    he is searched *and* outside the final ring -- exactly the hazard a late
    re-scope creates (a person searched before the ring shed them). The node
    must not carry a "not searched" note. His unsearched relatives, recorded
    from his own document, are the genuine byproduct class and are noted.
    """
    config = _config(
        tmp_path,
        search_subjects=(("Emil", "Weber"),),
        allow_out_of_scope_subject=True,
    )
    calls, graph = _run(config, monkeypatch)

    assert ("Emil", "Weber") in calls, "the override must search the subject"
    emil = _person(graph, "Emil", "Weber")
    assert emil.id not in kinship.blood_scope_ids(graph, _root(graph).id), (
        "the searched subject is outside the final ring, so only the searched "
        "set can keep the note off him"
    )
    assert not any(
        note.startswith(crawl.OUT_OF_SCOPE_NOTE_PREFIX) for note in emil.notes
    ), "a searched person must never be labelled 'not searched'"

    noted_names = {name for name, _note in _byproduct_notes(graph)}
    assert noted_names == {"Pauline Weber", "Konrad Weber"}, (
        "the unsearched relatives recorded from the terminal subject's document "
        "are the byproduct class"
    )


# ---------------------------------------------------------------------------
# 4. The returned count is the artefact's byproduct_notes
# ---------------------------------------------------------------------------

def test_byproduct_note_count_is_in_the_scope_artefact(monkeypatch, tmp_path):
    config = _config(tmp_path)
    _calls, graph = _run(config, monkeypatch)

    recorded = _byproduct_notes(graph)
    summary = _scope_summary(tmp_path, config)

    assert len(recorded) == 1
    assert summary["byproduct_notes"] == len(recorded), (
        "the scope artefact must record the pass's own returned count"
    )
    # The nine fixed-order keys stay intact around the new value.
    assert list(summary) == [
        "gate_scope", "blood", "affinal", "in_law_parents", "total",
        "excluded_candidates", "byproduct_notes", "fallback_searches",
        "fallback_cap",
    ]
    assert summary["gate_scope"] == "gated"


# ---------------------------------------------------------------------------
# 5. Deterministic note bytes across runs
# ---------------------------------------------------------------------------

def test_byproduct_note_text_is_deterministic_across_runs(monkeypatch, tmp_path):
    first_dir = tmp_path / "run1"
    second_dir = tmp_path / "run2"
    first_dir.mkdir()
    second_dir.mkdir()
    _first_calls, first_graph = _run(_config(first_dir), monkeypatch)
    _install_stubs(monkeypatch, _hits(), _docs())
    second_graph = crawl.run_crawl(
        _config(second_dir), logging.getLogger("test_byproduct_notes"),
    )

    first_notes = _byproduct_notes(first_graph)
    second_notes = _byproduct_notes(second_graph)
    assert first_notes == second_notes, (
        "two runs over the same documents must produce identical note bytes"
    )
    assert len(first_notes) == 1, "the fixture must actually exercise the pass"


# ---------------------------------------------------------------------------
# 6. The rollback skips the pass entirely
# ---------------------------------------------------------------------------

def test_ungated_run_writes_no_byproduct_notes(monkeypatch, tmp_path):
    """With --no-blood-eligibility-gate there is no scope in force, so no
    person may be labelled as excluded by one; the ungated export shape is
    unchanged."""
    config = _config(tmp_path, blood_eligibility_gate=False)
    calls, graph = _run(config, monkeypatch)

    assert ("Emil", "Weber") in calls, "the rollback searches the full graph"
    assert _byproduct_notes(graph) == [], (
        "an ungated run must never write an out-of-scope note"
    )
    summary = _scope_summary(tmp_path, config)
    assert summary["gate_scope"] == "full"
    assert summary["byproduct_notes"] == 0


# ---------------------------------------------------------------------------
# 7. Boundaries of the two non-obvious conditions
# ---------------------------------------------------------------------------

def test_person_without_a_document_statement_or_in_scope_gets_no_note():
    """Neither half of the predicate is decorative.

    A person in the ring is skipped even when they carry document-sourced
    facts (they were simply not searched -- depth or budget, never exclusion),
    and an out-of-scope person carrying no fact statement with a document URL
    is skipped because the note would have no source to name. The pass is
    called directly, so this is a pure predicate boundary rather than a crawl
    shape.
    """
    graph = PersonGraph()
    table = load_variant_table()
    root = graph.get_or_create_person("Otto", "Brenner", table, 0)
    child = graph.get_or_create_person("Karl", "Brenner", table, 1)
    graph.add_relationship(
        Relationship(
            "parent-child", root.id, child.id, 1.0,
            Evidence(_URL_NUCLEAR, "Otto Brenner", "Bessarabian Collection",
                     "children: Karl", "family_sheet_parent_child"),
        )
    )
    graph.merge_person_attrs(
        child.id,
        fact_sources={"birth_year": FactSource(_URL_NUCLEAR, "children: Karl")},
        birth_year="1 Jan 1920",
    )
    # Out of the ring and unsearched, but nothing in the document stated a fact
    # about this person, so the note would name no source at all.
    stranger = graph.get_or_create_person("Emil", "Weber", table, 1)
    assert stranger.statements == {}

    noted = crawl.record_out_of_scope_byproducts(
        graph, root.id, {root.id}, logging.getLogger("test_byproduct_notes"),
    )

    assert noted == 0
    assert child.notes == [], "an in-scope person is never labelled excluded"
    assert stranger.notes == [], "no document-sourced fact means no source note"

