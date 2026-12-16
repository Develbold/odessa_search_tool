"""Acceptance battery for the blood-affinal eligibility gate in the crawl loop
(M093/S02, SPEC section 13.1).

These tests run the real ``crawl.run_crawl`` orchestrator over stubbed
transport (the ``tests/test_crawl_direct_first.py`` pattern: monkeypatched
``crawl.discover_form`` / ``crawl.search_all_categories`` /
``crawl.fetch_document``), so the gate's single pop site, the pre-flight
refusal, the override and the counts-only scope artefact are exercised
end-to-end with zero live requests.

INV-05: every name comes from ``SYNTHETIC_POOL`` (Brenner/Keller/Fischer/Weber;
Otto/Friedrich/Marta/Wilhelm/Martha/Karl/Emma/August/Anna/Gustav/Berta/Emil/
Georg/Wilhelmine/Pauline). Synthetic family shape:

  Root: Otto Brenner.
  His parents: Friedrich Brenner + Marta Keller; his sibling August Brenner.
  His paternal grandparents: Wilhelm Brenner + Martha Fischer.
  His wife: Anna Weber; their children Karl and Emma.
  Anna's parents: Gustav Weber + Berta Keller; Anna's sibling Emil Weber
  (out of the ring: sibling of an affinal person).
  Berta's own parents: Georg Keller + Wilhelmine Keller; Berta's sibling
  Marta Keller (the same Marta who is Otto's mother -- the late discovery).
"""

from __future__ import annotations

import json
import logging

import pytest

from odessa_tool import crawl, kinship
from odessa_tool.config import CrawlConfig
from odessa_tool.models import SearchHit

# ---------------------------------------------------------------------------
# Synthetic fixture documents (all names from SYNTHETIC_POOL -- INV-05)
# ---------------------------------------------------------------------------

_URL_NUCLEAR = "https://example.invalid/otto_nuclear.txt"
_URL_PARENTS = "https://example.invalid/otto_parents.txt"
_URL_GRANDPARENTS = "https://example.invalid/friedrich_grandparents.txt"
_URL_ANNA_FAMILY = "https://example.invalid/anna_family.txt"
_URL_EMIL_FAMILY = "https://example.invalid/emil_family.txt"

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

# Anna's family sheet.  Anna is a child here, so her parents (Gustav/Berta,
# in-law parents) and her sibling Emil (out of the ring) are recorded.
_TEXT_ANNA_FAMILY = (
    "husband:   Weber          Gustav           1 Jan 1860 Arzis\n"
    "wife:      Keller         Berta            1 Jan 1862 Arzis\n"
    "children:                 Anna             1 Jan 1892 Arzis\n"
    "children:                 Emil             1 Jan 1895 Arzis\n"
)

# The same document plus a second family block in which Berta is a child and
# Marta is her sibling.  When Berta's own search reads it, the parent edges
# make Berta a blood relative of Marta (Otto's mother), which ripples outward
# to Berta's children Anna and Emil.
_TEXT_ANNA_FAMILY_WITH_LATE_LINK = _TEXT_ANNA_FAMILY + (
    "\n"
    "husband:   Keller         Georg            1 Jan 1835 Arzis\n"
    "wife:      Keller         Wilhelmine       1 Jan 1837 Arzis\n"
    "children:                 Berta            1 Jan 1862 Arzis\n"
    "children:                 Marta            1 Jan 1862 Arzis\n"
)

# Emil's own family sheet (override test): a wife and a child, both of whom
# are recorded as people but never enqueued because Emil is a terminal
# direct subject at max_tree_search_depth.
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

_FULL_DIRECT_FIRST_ORDER = [
    ("Otto", "Brenner"),
    ("Friedrich", "Brenner"),
    ("Marta", "Keller"),
    ("Wilhelm", "Brenner"),
    ("Martha", "Fischer"),
    ("Karl", "Brenner"),
    ("Emma", "Brenner"),
    ("Anna", "Weber"),
    ("August", "Brenner"),
    ("Gustav", "Weber"),
    ("Berta", "Keller"),
    ("Emil", "Weber"),
]


def _docs(late_link: bool = False) -> dict[str, str]:
    return {
        _URL_NUCLEAR: _TEXT_NUCLEAR,
        _URL_PARENTS: _TEXT_PARENTS,
        _URL_GRANDPARENTS: _TEXT_GRANDPARENTS,
        _URL_ANNA_FAMILY: (
            _TEXT_ANNA_FAMILY_WITH_LATE_LINK if late_link else _TEXT_ANNA_FAMILY
        ),
        _URL_EMIL_FAMILY: _TEXT_EMIL_FAMILY,
    }


def _hits(
    *, emil_doc: bool = False,
) -> dict[tuple[str, str], list[SearchHit]]:
    hits = {
        ("Otto", "Brenner"): [
            SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
            SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
        ],
        ("Friedrich", "Brenner"): [
            SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS),
        ],
        ("Anna", "Weber"): [
            SearchHit(document_url=_URL_ANNA_FAMILY, snippet=_TEXT_ANNA_FAMILY),
        ],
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


def _run(config, monkeypatch) -> tuple[list[tuple[str, str]], object]:
    hits = _hits(
        emil_doc=("Emil", "Weber") in config.search_subjects,
    )
    docs = _docs()
    calls = _install_stubs(monkeypatch, hits, docs)
    graph = crawl.run_crawl(config, logging.getLogger("test_crawl_eligibility_gate"))
    return calls, graph


def _root(graph):
    return next(
        person for person in graph.people()
        if "Otto" in person.given_names and "Brenner" in person.surnames
    )


def _ring_names(graph) -> set[str]:
    root = _root(graph)
    return {
        graph.get_person(person_id).display_name()
        for person_id in kinship.blood_scope_ids(graph, root.id)
    }


def _scope_summary(tmp_path, config) -> dict:
    path = tmp_path / f"{config.export_base_name}{crawl.SCOPE_SUMMARY_SUFFIX}"
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. The section-2.1 decision table, over the stubbed orchestrator
# ---------------------------------------------------------------------------

def test_gated_crawl_searches_only_the_scope_ring(monkeypatch, tmp_path):
    """Every searched person is in the ring; the out-of-ring sibling is not.

    Fixture A: the only recorded out-of-scope relative is Emil Weber (sibling
    of the affinal Anna).  The gated search set must equal the ring exactly,
    and Emil must be refused (recorded in ``excluded_candidates``) rather
    than served.
    """
    config = _config(tmp_path)
    calls, graph = _run(config, monkeypatch)
    searched_names = {f"{given} {surname}" for given, surname in calls}

    assert ("Emil", "Weber") not in calls, (
        "the sibling of an affinal person is out of the ring and must not be searched"
    )
    assert searched_names == _RING_NAMES, (
        f"gated search set must be exactly the scope ring; "
        f"missing={_RING_NAMES - searched_names}, extra={searched_names - _RING_NAMES}"
    )
    assert _ring_names(graph) == _RING_NAMES
    assert searched_names == _ring_names(graph)

    summary = _scope_summary(tmp_path, config)
    assert summary["gate_scope"] == "gated"
    # SPEC section 3.3: the accumulator is sticky and whole-order-scanned,
    # so the count is the deterministic number of distinct names the gate
    # refused at least once.  In this fixture that includes the ten
    # ring names whose queue entries were transiently unresolvable (or
    # out-of-ring) in an earlier graph version, plus Emil -- the artefact
    # no longer depends on how far a serving walk happened to reach.
    assert summary["excluded_candidates"] == 11, (
        "deterministic sticky count: every name refused at least once, "
        "regardless of arrival order or later re-scoping"
    )
    assert summary["blood"] + summary["affinal"] + summary["in_law_parents"] == summary["total"]


# ---------------------------------------------------------------------------
# 2. The section-4.1 late-discovery ripple
# ---------------------------------------------------------------------------

def test_late_discovered_blood_relative_reshapes_the_ring(monkeypatch, tmp_path):
    """A retained pending entry is admitted once the ring grows around it.

    Fixture B adds a second family block that only Berta's own search reads.
    Until then Emil (Anna's sibling) is out of the ring and stays pending in
    the queue; after Berta's document links Berta to the blood line, Berta,
    Anna and Emil all enter the ring and the retained Emil entry is served.

    The queue's own pre-pop snapshot is the evidence: Emil is still in
    ``__len__``'s pending set when Berta is popped, and is served only after
    her, so the mechanism is the per-pop re-classification plus the memo's
    version key -- never a repair pass or a deleted entry.
    """
    docs = _docs(late_link=True)
    hits = _hits()
    hits[("Berta", "Keller")] = [
        SearchHit(document_url=_URL_ANNA_FAMILY, snippet=_TEXT_ANNA_FAMILY_WITH_LATE_LINK),
    ]
    calls: list[tuple[str, str]] = []
    history: list[dict] = []

    class RecordingQueue(crawl.SearchQueue):
        """Real SearchQueue, snapshotting the pending set before each pop."""

        def popleft(self):
            pending = set(self._arrival)
            snapshot = {
                "pending_before": {(g, s) for g, s, _ in pending},
                "entry": None,
            }
            history.append(snapshot)
            entry = super().popleft()
            snapshot["entry"] = (entry[0], entry[1])
            return entry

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
    monkeypatch.setattr(crawl, "SearchQueue", RecordingQueue)

    config = _config(tmp_path)
    graph = crawl.run_crawl(config, logging.getLogger("test_crawl_eligibility_gate"))

    assert ("Emil", "Weber") in calls
    berta_index = calls.index(("Berta", "Keller"))
    emil_index = calls.index(("Emil", "Weber"))
    assert berta_index < emil_index, (
        "the late link is recorded by Berta's search, so Emil must be served after her"
    )

    # Emil was pending (retained, not deleted) before Berta was ever popped.
    berta_pops = [
        i for i, snap in enumerate(history)
        if snap["entry"] == ("Berta", "Keller")
    ]
    assert berta_pops, "Berta must be popped"
    assert any(
        ("Emil", "Weber") in history[i]["pending_before"]
        for i in berta_pops
    ), "Emil's entry must remain pending (retained) when Berta is served"

    assert _ring_names(graph) == _RING_NAMES | {
        "Emil Weber", "Georg Keller", "Wilhelmine Keller",
    }
    summary = _scope_summary(tmp_path, config)
    assert summary["gate_scope"] == "gated"
    assert summary["total"] == len(kinship.blood_scope_ids(graph, _root(graph).id))
    assert summary["total"] > len(_RING_NAMES)


# ---------------------------------------------------------------------------
# 3. Pre-flight refusal of an explicit out-of-scope subject
# ---------------------------------------------------------------------------

def test_out_of_scope_explicit_subject_fails_before_any_request(monkeypatch, tmp_path):
    """``EligibilityRefusalError`` is raised before discover_form or a search."""
    calls: list[tuple[str, str]] = []
    discover_calls: list[bool] = []

    def fake_discover_form(session, logger):
        discover_calls.append(True)
        return {}

    def fake_search_all_categories(*args, **kwargs):
        calls.append((args[2], args[3]))
        return []

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", lambda session, url, logger: "")

    config = _config(tmp_path, search_subjects=(("Emil", "Weber"),))
    with pytest.raises(crawl.EligibilityRefusalError) as excinfo:
        crawl.run_crawl(config, logging.getLogger("test_crawl_eligibility_gate"))

    message = str(excinfo.value)
    assert "Eligibility refusal" in message
    assert "Emil" in message and "Weber" in message
    assert "outside" in message
    assert calls == [], "no search may run after a pre-flight refusal"
    assert discover_calls == [], (
        "the refusal must happen before discover_form issues the first request"
    )
    assert not (
        tmp_path / f"{config.export_base_name}{crawl.SCOPE_SUMMARY_SUFFIX}"
    ).exists(), "a refused run writes no artefact"


# ---------------------------------------------------------------------------
# 4. The documented override: one terminal direct subject
# ---------------------------------------------------------------------------

def test_allow_out_of_scope_subject_runs_a_terminal_direct_search(monkeypatch, tmp_path):
    """The override searches the subject's own facts, records relatives, and
    enqueues none; the gate state is ``gated-override``."""
    config = _config(
        tmp_path,
        search_subjects=(("Emil", "Weber"),),
        allow_out_of_scope_subject=True,
    )
    calls, graph = _run(config, monkeypatch)
    searched = set(calls)

    assert ("Emil", "Weber") in searched, "the override must search the subject"
    assert ("Pauline", "Weber") not in searched, (
        "a terminal direct subject's relatives are recorded, never enqueued"
    )
    assert ("Konrad", "Weber") not in searched

    people = list(graph.people())
    assert any("Pauline" in person.given_names for person in people), (
        "the subject's relative must still keep a node and its row facts"
    )
    assert any("Konrad" in person.given_names for person in people)

    summary = _scope_summary(tmp_path, config)
    assert summary["gate_scope"] == "gated-override"
    # The override subject is out of the ring, so it is not counted in total.
    assert summary["total"] == len(kinship.blood_scope_ids(graph, _root(graph).id))


# ---------------------------------------------------------------------------
# 5. The rollback: gate off = the full pre-gate traversal shape
# ---------------------------------------------------------------------------

def test_flag_off_replays_the_full_traversal_shape(monkeypatch, tmp_path):
    """With the gate off the queue has no predicate, so Emil is searched and
    the direct-first pop sequence is the full pre-gate order."""
    config = _config(tmp_path, blood_eligibility_gate=False)
    calls, _graph = _run(config, monkeypatch)

    assert calls == _FULL_DIRECT_FIRST_ORDER, (
        "gate-off must replay the full pre-gate traversal order byte-for-byte"
    )
    assert ("Emil", "Weber") in calls

    summary = _scope_summary(tmp_path, config)
    assert summary["gate_scope"] == "full"
    assert summary["excluded_candidates"] == 0
    assert summary["byproduct_notes"] == 0
    assert summary["fallback_searches"] == 0
