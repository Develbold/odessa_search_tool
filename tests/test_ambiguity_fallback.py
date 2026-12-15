"""Bounded one-hop affinal ambiguity fallback contracts (M093/S02/T06, SPEC
section 7).

The gate is name-blind at the search layer, so a blood ancestor whose name
collides with another identity can go under-searched.  D-07 accepts the INV-02
same-name risk and bounds the compensation: a *flagged* ancestor (a direct
ancestor whose name the graph already records as split) triggers a one-hop
affinal sweep -- its spouses, then their parents -- admitted as terminal
direct search subjects under a fixed request cap, with the admitted count
recorded in the scope artefact.

These tests run the real ``crawl.run_crawl`` orchestrator over stubbed
transport (the ``tests/test_crawl_eligibility_gate.py`` pattern: monkeypatched
``crawl.discover_form`` / ``crawl.search_all_categories`` /
``crawl.fetch_document``), so the per-iteration scheduler is exercised against
the real crawl loop and the real graph with zero live requests.

The identity-split class and the second-marriage neighbourhood are planted at
a controlled point inside the crawl (after Marta's own search) through the
graph's public ``get_or_create_person(identity_suffix=...)`` /
``add_relationship`` surface -- the same state a real same-name conflict and a
real second marriage produce, without depending on the extraction path that
already owns those behaviours.

INV-05: every name comes from ``SYNTHETIC_POOL``; the documents below are
synthetic rows of the same shape as the register fixtures.

Synthetic family shape:

  Root: Otto Brenner.
  His parents: Friedrich Brenner + Marta Keller; his sibling August Brenner.
  His paternal grandparents: Wilhelm Brenner + Martha Fischer.
  His wife: Anna Weber; their children Karl and Emma.
  Planted mid-crawl: Friedrich's second wife Christine Brenner and her parents
  Konrad Fischer + Pauline Fischer (the one-hop affinal neighbourhood), plus
  the identity-split class on Friedrich's name (a same-named split-off
  identity).
"""

from __future__ import annotations

import json
import logging

from odessa_tool import crawl
from odessa_tool.config import CrawlConfig
from odessa_tool.models import Evidence, Relationship, SearchHit
from odessa_tool.normalization import load_variant_table, person_identity_key
from odessa_tool.tui import CrawlState

# ---------------------------------------------------------------------------
# Synthetic fixture documents (all names from SYNTHETIC_POOL -- INV-05)
# ---------------------------------------------------------------------------

_URL_NUCLEAR = "https://example.invalid/otto_nuclear.txt"
_URL_PARENTS = "https://example.invalid/otto_parents.txt"
_URL_GRANDPARENTS = "https://example.invalid/friedrich_grandparents.txt"
_URL_CHRISTINE_FAMILY = "https://example.invalid/christine_family.txt"
_URL_PLANTED = "https://example.invalid/planted_edges.txt"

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

# Christine's own family sheet.  The husband row repeats Friedrich's recorded
# birth data exactly (so her search can never split his identity) and the
# children rows are the terminal-contract probe: they are recorded at depth+1
# and must never be searched.
_TEXT_CHRISTINE_FAMILY = (
    "husband:   Brenner        Friedrich        1 Jan 1860 Arzis\n"
    "wife:      Brenner        Christine          1 Jan 1870 Arzis\n"
    "children:                 Gustav           1 Jan 1896 Arzis\n"
    "children:                 Berta            1 Jan 1898 Arzis\n"
)

# The ancestors' own neighbourhood: every person the un-flagged gated crawl
# already searches in this fixture.
_BASE_SEARCHED = {
    "Otto Brenner",
    "Friedrich Brenner",
    "Marta Keller",
    "Wilhelm Brenner",
    "Martha Fischer",
    "Karl Brenner",
    "Emma Brenner",
    "Anna Weber",
    "August Brenner",
}

# The one-hop affinal neighbourhood the fallback exists to admit.
_FALLBACK_SEARCHED = {"Christine Brenner", "Konrad Fischer", "Pauline Fischer"}

# The terminal-contract probe: children named by Christine's own document.
_BEYOND_THE_HOP = {"Gustav Brenner", "Berta Brenner"}


def _docs() -> dict[str, str]:
    return {
        _URL_NUCLEAR: _TEXT_NUCLEAR,
        _URL_PARENTS: _TEXT_PARENTS,
        _URL_GRANDPARENTS: _TEXT_GRANDPARENTS,
        _URL_CHRISTINE_FAMILY: _TEXT_CHRISTINE_FAMILY,
    }


def _hits() -> dict[tuple[str, str], list[SearchHit]]:
    return {
        ("Otto", "Brenner"): [
            SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
            SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
        ],
        ("Friedrich", "Brenner"): [
            SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS),
        ],
        ("Christine", "Brenner"): [
            SearchHit(document_url=_URL_CHRISTINE_FAMILY, snippet=_TEXT_CHRISTINE_FAMILY),
        ],
    }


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


# ---------------------------------------------------------------------------
# The mid-crawl planting: one flagged ancestor + its one-hop neighbourhood
# ---------------------------------------------------------------------------

def _plant(graph, variant_table, *, wife_suffix: str | None = None,
           plain_name_collides: bool = False) -> dict:
    """Plant the split-identity class and Friedrich's second marriage.

    Mirrors exactly the graph state a real same-name conflict and a real
    second marriage leave behind: a split-off identity indexed under a
    canonical suffix for the ancestor's name (the *only* trigger the fallback
    reads) plus recorded spouse/parent edges for a second wife and her
    parents.  Public graph surface only -- nothing here touches the fallback.

    ``wife_suffix`` records the second wife as a split-off ``(given, surname,
    suffix)`` identity with no default-key slot (review required change 1,
    class (a)); ``plain_name_collides`` additionally records a DIFFERENT
    plain ``Christine /Brenner/`` (Otto's blood aunt) so the wife's default
    key resolves to that other identity instead of only ``None`` -- either
    way the pop contract cannot serve the wife and the neighbour must be
    skipped, not enqueued.
    """
    evidence = Evidence(
        document_url=_URL_PLANTED,
        search_name="synthetic fixture",
        category="",
        snippet_text="",
        pattern_name="fixture",
    )
    friedrich = graph.get_or_create_person("Friedrich", "Brenner", variant_table, 1)
    aunt_id = None
    if plain_name_collides:
        # A DIFFERENT plain Christine Brenner (Otto's blood aunt), created
        # FIRST so the write-once identity index hands the default
        # (Christine, Brenner) slot to her: the wife's default key then
        # resolves to the aunt, and an enqueued default-key entry would
        # serve the wrong person or nothing at all.
        aunt_id = graph.get_or_create_person(
            "Christine", "Brenner", variant_table, 1,
        )
    christine = graph.get_or_create_person(
        "Christine", "Brenner", variant_table, 1,
        identity_suffix=wife_suffix,
    )
    konrad = graph.get_or_create_person("Konrad", "Fischer", variant_table, 2)
    pauline = graph.get_or_create_person("Pauline", "Fischer", variant_table, 2)

    # A same-named split-off identity: the graph's own identity-split class.
    split = graph.get_or_create_person(
        "Friedrich", "Brenner", variant_table, 1, identity_suffix="1881-05-05",
    )
    graph.add_relationship(
        Relationship(
            type="spouse", person_a=friedrich.id, person_b=christine.id,
            confidence=1.0, evidence=evidence,
        )
    )
    for parent in (konrad, pauline):
        graph.add_relationship(
            Relationship(
                type="parent-child", person_a=parent.id, person_b=christine.id,
                confidence=1.0, evidence=evidence,
            )
        )
    return {
        "friedrich": friedrich.id,
        "christine": christine.id,
        "aunt": aunt_id,
        "konrad": konrad.id,
        "pauline": pauline.id,
        "split": split.id,
        # The trigger class as the scheduler will read it: the graph records a
        # split-off identity under the ancestor's canonical name.  Captured at
        # plant time because a later post-crawl pass is free to merge the
        # by-then fact-less isolated placeholder away -- which is exactly why
        # the trigger must be read per iteration, not once at the end.
        "variants_at_plant": len(
            graph.identity_variants("Friedrich", "Brenner", variant_table)
        ),
        "split_is_indexed": split.id in {
            person.id for person in graph.identity_variants(
                "Friedrich", "Brenner", variant_table,
            )
        },
    }


def _install_stubs(
    monkeypatch, calls, append_log, requests_per_search, planted, *,
    wife_suffix: str | None = None, plain_name_collides: bool = False,
) -> None:
    hits = _hits()
    docs = _docs()

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None,
    ):
        calls.append((given, surname))
        if requests_per_search:
            # A live search costs POSTs; a cache replay costs none.  The cap is
            # measured on the session's own request counter either way.
            session.request_count += requests_per_search
        # Plant once, when Marta's own search runs: both of Otto's parents
        # exist in the graph and are already in ``visited_identities`` (the
        # crawl adds the identity before searching), so the planted split
        # class and second marriage cannot re-admit either of them.  The next
        # iteration's fallback step is the first one that can see the plant.
        if (given, surname) == ("Marta", "Keller") and not planted:
            planted.update(_plant(
                state.graph, state.variant_table,
                wife_suffix=wife_suffix, plain_name_collides=plain_name_collides,
            ))
        return hits.get((given, surname), [])

    def fake_fetch_document(session, url, logger):
        return docs.get(url, "")

    class RecordingQueue(crawl.SearchQueue):
        """Real SearchQueue, recording every appended entry."""

        def append(self, entry):
            append_log.append((entry[0], entry[1]))
            super().append(entry)

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)
    monkeypatch.setattr(crawl, "SearchQueue", RecordingQueue)


def _run(
    config, monkeypatch, *, requests_per_search: int = 0,
    wife_suffix: str | None = None, plain_name_collides: bool = False,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]], dict, object]:
    calls: list[tuple[str, str]] = []
    append_log: list[tuple[str, str]] = []
    planted: dict = {}
    _install_stubs(
        monkeypatch, calls, append_log, requests_per_search, planted,
        wife_suffix=wife_suffix, plain_name_collides=plain_name_collides,
    )
    # The CrawlState is a pure observer (tui.py): passing it changes nothing
    # about the crawl, and it exposes the run's own graph to the stubbed
    # search seam so the fixture can plant its mid-crawl state.
    graph = crawl.run_crawl(
        config, logging.getLogger("test_ambiguity_fallback"), state=CrawlState(),
    )
    return calls, append_log, planted, graph


def _root(graph):
    return next(
        person for person in graph.people()
        if "Otto" in person.given_names and "Brenner" in person.surnames
    )


def _scope_summary(config) -> dict:
    path = config.output_dir / f"{config.export_base_name}{crawl.SCOPE_SUMMARY_SUFFIX}"
    return json.loads(path.read_text(encoding="utf-8"))


def _identity_key_counts(graph, pairs) -> dict[tuple[str, str], int]:
    """How many People the graph keeps under each canonical identity key."""
    variant_table = load_variant_table()
    counts = {pair: 0 for pair in pairs}
    for person in graph.people():
        key = person_identity_key(
            person.primary_given, person.primary_surname, variant_table,
        )
        identity = (key.given, key.surname)
        if identity in counts:
            counts[identity] += 1
    return counts


# ---------------------------------------------------------------------------
# 1. A flagged ancestor triggers exactly the one-hop affinal sweep
# ---------------------------------------------------------------------------

def test_flagged_ancestor_triggers_the_one_hop_affinal_sweep(monkeypatch, tmp_path):
    """The spouses of the flagged ancestor and their parents are admitted --
    and nothing beyond them.

    The planted neighbourhood is reachable through no enqueue seam except the
    fallback, so its appearance in the search set is the sweep's own doing.
    Christine's document names two children; as a terminal direct subject she is
    searched for her own facts and her children are recorded at depth+1 and
    never searched (the M085 terminal contract).
    """
    config = _config(tmp_path)
    calls, _appends, planted, _graph = _run(config, monkeypatch)
    searched = {f"{given} {surname}" for given, surname in calls}

    assert planted, "the fixture must have planted the flagged ancestor mid-crawl"
    assert _FALLBACK_SEARCHED <= searched, (
        "the flagged ancestor's spouses and their parents must be admitted; "
        f"missing={_FALLBACK_SEARCHED - searched}"
    )
    assert searched == _BASE_SEARCHED | _FALLBACK_SEARCHED, (
        f"the sweep is one hop only; extra={searched - _BASE_SEARCHED - _FALLBACK_SEARCHED}"
    )
    assert not (_BEYOND_THE_HOP & searched), (
        "relatives named by a terminal direct subject are never searched"
    )

    # The ancestor really was flagged by the graph's identity-split class
    # (never by a name-similarity test), and the sweep is the fallback's.
    assert planted["variants_at_plant"] == 1
    assert planted["split_is_indexed"]
    summary = _scope_summary(config)
    assert summary["gate_scope"] == "gated"
    assert summary["fallback_searches"] == len(_FALLBACK_SEARCHED)


# ---------------------------------------------------------------------------
# 2. The request cap bounds the sweep; an admitted person always finishes
# ---------------------------------------------------------------------------

def test_fallback_respects_the_request_cap(monkeypatch, tmp_path):
    """Enqueues stop at the request-count delta bound, and an already-enqueued
    person finishes even though their own search overshoots the cap."""
    config = _config(
        tmp_path, ambiguity_fallback_max_requests=1, max_requests=2000,
    )
    calls, _appends, _planted, _graph = _run(
        config, monkeypatch, requests_per_search=48,
    )
    searched = {f"{given} {surname}" for given, surname in calls}

    # The first admitted person's search is what pushes the delta past the
    # bound -- INV-04's soft-budget policy wins, so they are not abandoned and
    # the sweep resumes no further.
    assert "Christine Brenner" in searched
    assert "Konrad Fischer" not in searched
    assert "Pauline Fischer" not in searched

    summary = _scope_summary(config)
    assert summary["fallback_searches"] == 1
    assert summary["fallback_cap"] == 1

    # The bound is the session's own request delta, so ordinary traversal
    # requests count against it too: by the time the first admitted person's
    # search finishes, the delta already exceeds a 96-request bound and the
    # sweep admits nothing further.  The cap measures requests, not admissions.
    measured_dir = tmp_path / "measured"
    measured = _config(
        measured_dir, ambiguity_fallback_max_requests=96, max_requests=2000,
    )
    calls_measured, _appends_m, _planted_m, _graph_m = _run(
        measured, monkeypatch, requests_per_search=48,
    )
    searched_measured = {f"{given} {surname}" for given, surname in calls_measured}
    assert "Christine Brenner" in searched_measured, (
        "an already-admitted person finishes even when their search crosses "
        "the bound"
    )
    assert "Pauline Fischer" not in searched_measured
    summary_measured = _scope_summary(measured)
    assert summary_measured["fallback_searches"] == 1
    assert summary_measured["fallback_cap"] == 96

    # A value of 0 disables the fallback: a distinct rollback from the gate.
    disabled_dir = tmp_path / "disabled"
    disabled = _config(
        disabled_dir, ambiguity_fallback_max_requests=0, max_requests=2000,
    )
    calls_disabled, _appends_d, _planted_d, _graph_d = _run(
        disabled, monkeypatch, requests_per_search=48,
    )
    searched_disabled = {f"{given} {surname}" for given, surname in calls_disabled}
    assert not (_FALLBACK_SEARCHED & searched_disabled)
    assert _BASE_SEARCHED <= searched_disabled, (
        "disabling the fallback must not restore a different traversal"
    )
    summary_disabled = _scope_summary(disabled)
    assert summary_disabled["fallback_searches"] == 0
    assert summary_disabled["gate_scope"] == "gated"


# ---------------------------------------------------------------------------
# 3. Admission is idempotent per ancestor
# ---------------------------------------------------------------------------

def test_fallback_is_idempotent_per_ancestor(monkeypatch, tmp_path):
    """Repeated iterations admit no duplicate: each neighbour is enqueued once
    and searched once, however many loop iterations follow."""
    config = _config(tmp_path)
    calls, appends, _planted, _graph = _run(config, monkeypatch)

    for given, surname in (("Christine", "Brenner"), ("Konrad", "Fischer"),
                           ("Pauline", "Fischer")):
        assert appends.count((given, surname)) == 1, (
            f"{given} {surname} was enqueued more than once across iterations"
        )
        assert calls.count((given, surname)) == 1, (
            f"{given} {surname} was searched more than once"
        )

    # The scheduler's own count is the neighbourhood size, not a per-iteration
    # accumulation.
    assert _scope_summary(config)["fallback_searches"] == len(_FALLBACK_SEARCHED)


# ---------------------------------------------------------------------------
# 4. Provenance counts
# ---------------------------------------------------------------------------

def test_fallback_records_provenance_counts(monkeypatch, tmp_path):
    """``fallback_searches`` and ``fallback_cap`` carry the scheduler's own
    numbers in the scope artefact."""
    config = _config(tmp_path, ambiguity_fallback_max_requests=96)
    _calls, _appends, _planted, _graph = _run(config, monkeypatch)

    summary = _scope_summary(config)
    assert summary["fallback_searches"] == len(_FALLBACK_SEARCHED)
    assert summary["fallback_cap"] == 96
    # Counts only: the artefact stays INV-05-safe -- no person, name or URL.
    assert not any(
        isinstance(value, str) and value not in {"gated", "gated-override", "full"}
        for value in summary.values()
    )
    assert list(summary) == [
        "gate_scope", "blood", "affinal", "in_law_parents", "total",
        "excluded_candidates", "byproduct_notes", "fallback_searches",
        "fallback_cap",
    ]


# ---------------------------------------------------------------------------
# 5. The fallback never changes identity resolution
# ---------------------------------------------------------------------------

def test_fallback_never_changes_identity_resolution(monkeypatch, tmp_path):
    """No merge and no split follows a fallback search: every participating
    identity keeps exactly the node count it had without the sweep.

    The companion run is the same fixture with the fallback disabled by its
    own ``--ambiguity-fallback-max-requests 0`` rollback, so the two graphs
    differ only in whether the sweep ran.
    """
    config = _config(tmp_path)
    calls, _appends, planted, graph = _run(config, monkeypatch)

    companion = _config(
        tmp_path / "no_fallback", ambiguity_fallback_max_requests=0,
    )
    _calls_c, _appends_c, _planted_c, graph_companion = _run(companion, monkeypatch)
    # The companion run's search set is the base traversal, i.e. the sweep
    # really did not run there.
    assert {"Christine Brenner", "Konrad Fischer", "Pauline Fischer"}.isdisjoint(
        {f"{given} {surname}" for given, surname in _calls_c}
    )

    pairs = {
        ("Friedrich", "Brenner"),
        ("Christine", "Brenner"),
        ("Konrad", "Fischer"),
        ("Pauline", "Fischer"),
    }
    assert _identity_key_counts(graph, pairs) == _identity_key_counts(
        graph_companion, pairs
    ), "the fallback must neither merge nor split a participating identity"

    # The planted split class is untouched by the sweep, and each fallback
    # subject keeps the exact node it was planted as.
    assert planted["variants_at_plant"] == 1
    assert planted["split_is_indexed"]
    for planted_key in ("christine", "konrad", "pauline"):
        person = graph.get_person(planted[planted_key])
        assert person.primary_surname == ("Brenner" if planted_key == "christine" else "Fischer")

    # The fallback searched names only: each subject was searched under its
    # own exact recorded name, never a variant spelling.
    assert ("Christine", "Brenner") in calls
    assert ("Konrad", "Fischer") in calls
    assert ("Pauline", "Fischer") in calls


# ---------------------------------------------------------------------------
# 6. The rollback leaves the scheduler inert
# ---------------------------------------------------------------------------

def test_ungated_run_never_enqueues_a_fallback_subject(monkeypatch, tmp_path):
    """``--no-blood-eligibility-gate`` enqueues no fallback subject at all."""
    config = _config(tmp_path, blood_eligibility_gate=False)
    calls, appends, _planted, _graph = _run(config, monkeypatch)
    searched = {f"{given} {surname}" for given, surname in calls}

    assert not (_FALLBACK_SEARCHED & searched), (
        "the fallback exists to compensate for the gate; with the rollback set "
        "the ungated traversal must be the pre-gate traversal exactly"
    )
    for given, surname in (("Christine", "Brenner"), ("Konrad", "Fischer"),
                           ("Pauline", "Fischer")):
        assert (given, surname) not in appends

    summary = _scope_summary(config)
    assert summary["gate_scope"] == "full"
    assert summary["fallback_searches"] == 0

# ---------------------------------------------------------------------------
# 6. Unservable neighbours are skipped, never enqueued (review required
#    change 1: the wedge classes)
# ---------------------------------------------------------------------------

def test_fallback_skips_a_split_identity_spouse_and_continues(monkeypatch, tmp_path):
    """A second wife recorded only as a ``(given, surname, suffix)`` identity
    has no default-key slot: the pop-time resolve can never serve her, so a
    default-key enqueue would be refused at every pop and the sweep would
    wait on it forever (review class (a)).

    The scheduler skips her at admit time instead; her parents -- plain
    identities the pop contract CAN serve -- are still admitted and served,
    so the sweep continues, and the artefact counts only searches that
    actually happened."""
    config = _config(tmp_path)
    calls, append_log, _planted, _graph = _run(
        config, monkeypatch, wife_suffix="1870-01-01",
    )

    wife_key = person_identity_key("Christine", "Brenner", load_variant_table())
    assert wife_key.is_matchable
    assert ("Christine", "Brenner") not in calls, (
        "the split-identity wife is unresolvable as a default-key entry and "
        "must be skipped, not enqueued and wedged on"
    )
    assert ("Christine", "Brenner") not in append_log
    assert ("Konrad", "Fischer") in calls and ("Pauline", "Fischer") in calls, (
        "the sweep must continue past the skipped candidate to her parents"
    )
    assert ("Gustav", "Brenner") not in calls and ("Berta", "Brenner") not in calls, (
        "the terminal contract holds for the neighbours that were served"
    )
    summary = _scope_summary(config)
    assert summary["fallback_searches"] == 2, (
        "the artefact counts only the two served neighbour searches"
    )


def test_fallback_skips_a_default_key_collision_neighbour(monkeypatch, tmp_path):
    """A second wife whose canonical name collides with a different identity
    that holds the write-once default-key slot must not be enqueued either:
    the pop would resolve the default key to the slot holder (a DIFFERENT
    person -- Otto's blood aunt, recorded first), so serving the entry would
    search the wrong person and the scheduler would wait on an identity the
    search never visits (review class (a)'s collision form).

    The skip is name-free and the sweep continues to the servable parents."""
    config = _config(tmp_path)
    calls, _append_log, planted, _graph = _run(
        config, monkeypatch, wife_suffix="1870-01-01", plain_name_collides=True,
    )

    assert ("Christine", "Brenner") not in calls, (
        "the colliding-name wife is not servable through the default key and "
        "must be skipped"
    )
    assert ("Konrad", "Fischer") in calls and ("Pauline", "Fischer") in calls, (
        "the sweep continues past the skipped candidate"
    )
    # Plant-time identity proof: the colliding aunt is recorded first and
    # holds the default-key slot; the wife carries the suffix identity.  The
    # aunt may be merged away post-crawl (a fact-less isolated placeholder),
    # so the ids are asserted from the plant snapshot, never from the graph.
    assert planted["aunt"] is not None and planted["aunt"] != planted["christine"], (
        "the fixture planted the aunt before the wife, so the write-once "
        "default slot belongs to the aunt"
    )
    assert planted["christine"] is not None
    summary = _scope_summary(config)
    assert summary["fallback_searches"] == 2
