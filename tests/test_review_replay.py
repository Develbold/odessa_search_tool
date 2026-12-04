"""The offline whole-graph replay (M004/S03 T02): parser, rebuild,
judgment indexes, honesty gates.

Fixture strategy (the MEM033 pattern of tests/test_review_harness.py):
a REAL export is built through the real CLI with the transport stubbed
(``crawl.discover_form`` / ``crawl.search_all_categories`` /
``crawl.fetch_document`` monkeypatched -- the orchestrator runs against
stub transport, the logic under test is never mocked). The corpus is
designed so one CLI run produces every INV-03 judgment kind:

- a family sheet whose father row is born 85y before the husband row
  (>MAX_FATHER_CHILD_GAP_YEARS) -> a parent-child sheet rejection note;
- a sheet whose subject row states death before birth -> a
  "Sanity check:" lifespan flag;
- a sheet whose wife row carries an under-age marriage remark -> a
  marriage refusal (on both spouses) plus a relatives-loop spouse
  rejection;
- a same-named second sheet (born 1870) -> an identity split
  ("Identity kept distinct") plus a visit-conflict note on the default
  node;
- a bare death-year repeat -> a "Sources disagree on death year" note
  (M047/S03: a death-only discrepancy never reads as a merged identity).

The export is then replayed with ``review_replay.replay_graph`` and
asserted: every judgment kind reproduces (both sides parsed with the
same parser), the replay is deterministic, it is an honest superset
(a person mentioned only via a cross-product pair the crawl never ran
exists), truncated/rotted stores flag ``corpus_readability``, the
replay logger is silent, and the export dir is byte-identical across
replays (annotation-only). Parser pins build the identity-note strings
through graph.py's own producers. Synthetic pool names only (INV-05).

MEM103: the CLI fixture detaches the "odessa" logger handlers after
``cli.main`` (the review-harness/replay path never calls setup_logging,
and a leftover file handler would grow the CLI's search log).
"""

from __future__ import annotations

import json
import logging
import types
from functools import lru_cache
from pathlib import Path

import pytest

from odessa_tool import cli, crawl, review_harness as rh
from odessa_tool import review_replay as rr
from odessa_tool.graph import PersonGraph, _composite_identity_suffix
from odessa_tool.models import SearchHit
from odessa_tool.normalization import load_variant_table, person_identity_key

# The seven documents, named so their sorted order (A..G) is the order
# both the original crawl's hit list and the replay's cross-product use
# -- the replay processes the same per-(subject, url) pairs in the same
# sorted order, which keeps this corpus's judgment identities stable
# between the two.
_URL_A = "https://example.invalid/replay_a_annamarriage.txt"
_URL_B = "https://example.invalid/replay_b_heinrich_lifespan.txt"
_URL_C = "https://example.invalid/replay_c_heinrich_prose.txt"
_URL_D = "https://example.invalid/replay_d_merge.txt"
_URL_E = "https://example.invalid/replay_e_register.txt"
_URL_F = "https://example.invalid/replay_f_sheet.txt"
_URL_G = "https://example.invalid/replay_g_wilhelm2.txt"

# The main family sheet. The father row (Gustav, 1810) pairs with the
# husband row (Wilhelm, 1895): an 85y gap above the plausible maximum
# (75y), so the engine refuses that parent-child link and leaves the
# sheet-rejection note on the child -- the MEM128 constraint (the
# grandparent row pairs only with the husband row; there is no mother
# row here, so no second gap enters the picture).
_SHEET_TEXT = (
    "husband:   Gruneberg       Wilhelm          15 Dec 1895 Waldheim   d. 1942\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1922\n"
    "children:                  Heinrich         12 Jul 1923 Waldheim\n"
    "father:    Gruneberg       Gustav           1 Jan 1810 Friedenstal\n"
)

# Anna's own marriage sheet: the wife row's marriage remark (1905) is
# 4 years after her stated birth (1901), below the plausible minimum
# (12y), so the marriage is refused on both spouses and the spouse
# candidate is rejected. (The wife row keeps Anna's maiden surname:
# the sheet must be "about" the searched subject Anna Brauer to emit.)
_ANNAMARR_TEXT = (
    "husband:   Fischer         Ludwig           1 Jan 1890 Arzis\n"
    "wife:      Brauer          Anna             3 Mar 1901 Tarutino     m. 1905\n"
)

# A sheet whose subject row states death (1900) before birth (1923):
# the lifespan flag.
_LIFESPAN_TEXT = (
    "husband:   Gruneberg       Heinrich         12 Jul 1923 Waldheim   d. 1900\n"
)

# Prose: spawns the Lydia Steinmark spouse candidate from Heinrich's own
# search, which is what surfaces the register for her.
_PROSE_TEXT = "Heinrich Gruneberg married Lydia Steinmark in 1926.\n"

# A bare death-year repeat for Heinrich (no birth stated):
# resolve_identity_suffix has no birth data to split on, so the value
# merges into his default node and the conflicting death year (1900
# from _URL_B vs 1942 here) leaves the death-data disagreement note
# (M047/S03) -- never a "Possible distinct person merged" note.
# Deliberately on Heinrich and not on the root subject: a conflicting
# death year on Wilhelm's node would also refuse the main sheet's
# marriage and reject its parent-child edge whenever this document is
# processed first -- a cross-order coupling that differs between the
# crawl's hit order and the replay's sorted cross-product, which would
# make the corpus's judgment identities order-dependent.
_MERGE_TEXT = (
    "husband:   Gruneberg       Heinrich         d. 1942\n"
)

# A second family sheet whose husband shares the root subject's exact
# name but was born 1870: the same-named identity split plus the
# visit-conflict note on the default node.
_WILHELM2_TEXT = (
    "husband:   Gruneberg       Wilhelm          1870 Waldheim\n"
    "children:                  Magdalene         1899 Waldheim\n"
)


# The M047/S01 kept-with-conflict corpus: two documents whose marriage
# and death statements come from DIFFERENT files. Doc A records the
# wife's death (1890); doc B records the couple's marriage (1900). The
# death year is therefore external to the marriage document, so the
# crawl keeps the marriage and leaves a "kept with death/marriage
# conflict" note on both spouses (D047). URLs sort A before B, which is
# also the replay cross-product's processing order.
_CONFLICT_DEATH_URL = "https://example.invalid/replay_conflict_a_death.txt"
_CONFLICT_MARRIAGE_URL = "https://example.invalid/replay_conflict_b_marriage.txt"
_CONFLICT_DEATH_TEXT = (
    "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg\n"
    "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg   d. 1890 in Wittenberg\n"
    "children:                  Emil              1 Jan 1892 Wittenberg\n"
)
_CONFLICT_MARRIAGE_TEXT = (
    "husband:   Tannenfeld      Gottlieb          2 Feb 1862 Wittenberg   m. 12 Jun 1900 in Wittenberg\n"
    "wife:      Dornbrunn       Anna Maria        5 Apr 1870 Wittenberg\n"
    "children:                  Emil              1 Jan 1892 Wittenberg\n"
)
_CONFLICT_INDEX_NAME = "Tannenfeld_Gottlieb_review.json"


def _reg_row(last_first: str, date: str, place: str, father: str, mother: str,
             film: str = "2766533/1 14") -> str:
    """One fixed-width register row on the committed column grid."""
    return f"{last_first:<30}{date:<12}{place:<15}{father:<16}{mother:<25}{film}"


# A columnar vital register with the required minimum of 5 data rows.
# Lydia Steinmark's row is the subject-relevant one; Christiana's own
# row is what the cross-product pair (Christiana, _URL_E) -- a pair the
# original crawl never ran -- turns into Peter Quellenfeld.
_REG_TEXT = (
    "Neu Arcis Birth Records, 1900-1920 (R. Vennhaus)\n"
    "\n"
    "Last, First                   Date         Year Place      Father          "
    "Mother                   Film/It\n"
    + _reg_row("Steinmark, Lydia", "20 Oct 1904", "Neu Arcis", "Friedrich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Magdalene", "18 Jan 1908", "Neu Arcis", "Friedrich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Heinrich", "5 Apr 1902", "Neu Arcis", "Friedrich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Steinmark, Wilhelm", "9 Sep 1906", "Neu Arcis", "Friedrich",
               "Quellenfeld, Christiana") + "\n"
    + _reg_row("Quellenfeld, Christiana", "23 Jun 1881", "Neu Arcis", "Peter", "") + "\n"
)

_INDEX_NAME = "Gruneberg_Wilhelm_review.json"


def _stub_transport(monkeypatch) -> None:
    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Wilhelm", "Gruneberg"):
            # Sorted-url order (F, G): the same order the replay's
            # cross-product uses for this subject's documents.
            return [
                SearchHit(document_url=_URL_F, snippet=_SHEET_TEXT),
                SearchHit(document_url=_URL_G, snippet=_WILHELM2_TEXT),
            ]
        if (g, s) == ("Heinrich", "Gruneberg"):
            # Sorted-url order (B, C, D).
            return [
                SearchHit(document_url=_URL_B, snippet=_LIFESPAN_TEXT),
                SearchHit(document_url=_URL_C, snippet=_PROSE_TEXT),
                SearchHit(document_url=_URL_D, snippet=_MERGE_TEXT),
            ]
        if (g, s) == ("Anna", "Brauer"):
            return [SearchHit(document_url=_URL_A, snippet=_ANNAMARR_TEXT)]
        if (g, s) == ("Lydia", "Steinmark"):
            return [SearchHit(document_url=_URL_E, snippet=_REG_TEXT)]
        return []

    def fake_fetch(session, url, logger):
        return {
            _URL_A: _ANNAMARR_TEXT,
            _URL_B: _LIFESPAN_TEXT,
            _URL_C: _PROSE_TEXT,
            _URL_D: _MERGE_TEXT,
            _URL_E: _REG_TEXT,
            _URL_F: _SHEET_TEXT,
            _URL_G: _WILHELM2_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)


def _detach_odessa_handlers() -> None:
    for handler in list(logging.getLogger("odessa").handlers):
        logging.getLogger("odessa").removeHandler(handler)
        handler.close()


@pytest.fixture()
def exported(monkeypatch, tmp_path: Path) -> types.SimpleNamespace:
    """A real review export built through the real CLI, transport stubbed."""
    _stub_transport(monkeypatch)
    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0
    _detach_odessa_handlers()
    index_path = tmp_path / _INDEX_NAME
    assert index_path.is_file(), "the CLI run must produce the review index"
    return types.SimpleNamespace(
        index_path=index_path,
        index=json.loads(index_path.read_text(encoding="utf-8")),
        export_root=tmp_path,
    )


def _stub_conflict_transport(monkeypatch) -> None:
    """Transport stub for the two-document kept-conflict corpus."""

    def fake_discover_form(session, logger):
        return {}

    def fake_search(session, form_config, g, s, logger, village_filter, max_hits, state=None):
        if (g, s) == ("Gottlieb", "Tannenfeld"):
            return [
                SearchHit(document_url=_CONFLICT_DEATH_URL, snippet=_CONFLICT_DEATH_TEXT),
                SearchHit(document_url=_CONFLICT_MARRIAGE_URL, snippet=_CONFLICT_MARRIAGE_TEXT),
            ]
        return []

    def fake_fetch(session, url, logger):
        return {
            _CONFLICT_DEATH_URL: _CONFLICT_DEATH_TEXT,
            _CONFLICT_MARRIAGE_URL: _CONFLICT_MARRIAGE_TEXT,
        }.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch)


@pytest.fixture()
def conflict_exported(monkeypatch, tmp_path: Path) -> types.SimpleNamespace:
    """A real review export whose corpus produces a kept-with-conflict
    marriage note on both spouses (the M047/S01 shape)."""
    _stub_conflict_transport(monkeypatch)
    assert cli.main([
        "--given", "Gottlieb", "--surname", "Tannenfeld",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0
    _detach_odessa_handlers()
    index_path = tmp_path / _CONFLICT_INDEX_NAME
    assert index_path.is_file(), "the CLI run must produce the review index"
    return types.SimpleNamespace(
        index_path=index_path,
        index=json.loads(index_path.read_text(encoding="utf-8")),
        export_root=tmp_path,
    )


def _load(exported: types.SimpleNamespace):
    return rh.load_review_export(exported.index_path)


def _snapshot(root: Path) -> list[tuple[str, int, int]]:
    """(relative name, size, mtime_ns) of every file -- the read-only proof."""
    return sorted(
        (str(path.relative_to(root)), path.stat().st_size, path.stat().st_mtime_ns)
        for path in root.rglob("*")
        if path.is_file()
    )


def _export_warnings(export):
    """The export's INV-03 notes parsed by the SAME parser the replay
    uses: (person_id, warning entry, parsed judgment or None)."""
    rows = []
    for person_id in sorted(export.people_by_id):
        person = export.people_by_id[person_id]
        for warning in (person.get("warnings") or []):
            parsed = rr.parse_warning_note(warning["text"], export.variant_table)
            rows.append((person_id, warning, parsed))
    return rows


def _judgment_identities(replay: rr.GraphReplay) -> set[tuple]:
    return {judgment.identity for judgment in replay.rejections}


def _export_judgment_identity(export, person_id: str, parsed) -> tuple | None:
    """The export warning's match identity, shaped exactly like
    WarningJudgment.identity (the owner is the export person's key)."""
    if parsed is None:
        return None
    owner = export.person_keys[person_id]
    return (parsed.kind, parsed.rel_type, owner, parsed.endpoints,
            parsed.url, parsed.pattern)


def _key(export, given: str, surname: str):
    return person_identity_key(given, surname, export.variant_table)


def _graph_projection(replay: rr.GraphReplay):
    """(people, relationships) in a stable order: everything the engine
    writes, projected to comparable tuples."""
    people = sorted(
        (
            p.id, p.display_name(), p.birth_year, p.birth_place,
            p.death_year, p.death_place, tuple(p.notes), tuple(sorted(p.sources)),
        )
        for p in replay.graph.people()
    )
    rels = sorted(
        (
            r.type, r.person_a, r.person_b, r.evidence.document_url,
            r.evidence.pattern_name,
        )
        for r in replay.graph.relationships()
    )
    return people, rels


# ----------------------------------------------------------------------
# Judgment reproduction through the real engine
# ----------------------------------------------------------------------


def test_replay_reproduces_every_export_judgment_kind(exported):
    """Every INV-03 judgment kind the corpus produced (and every export
    warning parses to) is reproduced in the replayed graph's notes; both
    sides are parsed with the same parser, and the stable per-kind
    identities match exactly."""
    export = _load(exported)
    replay = rr.replay_graph(export)

    export_rows = _export_warnings(export)
    # The corpus produced every kind: five judgment kinds plus the
    # identity-note marker (two of the four identity-note producers).
    produced = {parsed.kind for _pid, _w, parsed in export_rows if parsed is not None}
    assert produced == {
        rr.KIND_PARENT_CHILD_REJECTION,
        rr.KIND_RELATIVE_REJECTION,
        rr.KIND_MARRIAGE_REFUSAL,
        rr.KIND_VISIT_CONFLICT,
        rr.KIND_LIFESPAN_FLAG,
        rr.KIND_IDENTITY_NOTE,
    }

    # Kind-level reproduction: every parsed export warning's kind is
    # carried by the replayed graph's parsed notes.
    replay_kinds = {judgment.kind for judgment in replay.rejections}
    assert produced <= replay_kinds, "the replay must reproduce every judgment kind"

    # Identity-level reproduction: every export warning that parses is
    # matched in the replayed graph by endpoints + type + url + pattern
    # (INV-02 keys, reason ignored). The export's warning document_url
    # is parsed by the exporter's own regex -- for the visit conflict it
    # is None while the replay parses the url out of the note text, so
    # the identity comparison uses the PARSED url for both sides.
    replay_identities = _judgment_identities(replay)
    unmatched = []
    for person_id, _warning, parsed in export_rows:
        if parsed is None:
            continue
        identity = _export_judgment_identity(export, person_id, parsed)
        if identity not in replay_identities:
            unmatched.append((person_id, identity))
    assert not unmatched, f"unreproduced export judgments: {unmatched}"


def _replay_identities_for_check(replay):
    return _judgment_identities(replay)


def test_per_kind_indexes_carry_the_stable_judgments(exported):
    """The per-kind judgment indexes are keyed exactly the way the
    harness's per-kind questions match."""
    export = _load(exported)
    replay = rr.replay_graph(export)

    wilhelm = _key(export, "Wilhelm", "Gruneberg")
    gustav = _key(export, "Gustav", "Gruneberg")
    anna = _key(export, "Anna", "Brauer")
    ludwig = _key(export, "Ludwig", "Fischer")
    heinrich = _key(export, "Heinrich", "Gruneberg")

    # Sheet rejection: ordered (parent -> child) pair + url.
    assert (gustav, wilhelm, _URL_F) in replay.sheet_rejections
    # Relative rejection: type + pattern + url + unordered key pair.
    assert ("spouse", "family_sheet_spouse", _URL_A,
            frozenset((anna, ludwig))) in replay.relative_rejections
    # Marriage refusal: the unordered key pair, on either side.
    assert frozenset((anna, ludwig)) in replay.marriage_refusals
    # Lifespan flag: any "Sanity check:" note on the owner key.
    assert heinrich in replay.lifespan_flags
    # Visit conflict: owner key + the url parsed from the note text.
    assert (wilhelm, _URL_G) in replay.visit_conflicts
    # Linked edges: the recorded parent-child pairs are ordered, and the
    # Wilhelms' families carry their edges.
    assert (gustav, wilhelm) not in replay.parent_child_pairs, \
        "the rejected parent-child pair must NOT appear as a linked edge"
    assert (wilhelm, _key(export, "Heinrich", "Gruneberg")) \
        in replay.parent_child_pairs
    # Recorded marriages: the sheet's Wilhelm x Anna marriage.
    assert _sorted_marriage_pair(wilhelm, _key(export, "Anna", "Brauer")) \
        in replay.recorded_marriages
    # The refused marriage is NOT recorded.
    assert _sorted_marriage_pair(anna, ludwig) not in replay.recorded_marriages


def _sorted_marriage_pair(key_a, key_b):
    a, b = (key_a.given, key_a.surname), (key_b.given, key_b.surname)
    return (key_a, key_b) if a <= b else (key_b, key_a)


def test_identity_notes_are_recognized_but_not_replayed(exported):
    """The identity-layer notes are carried as their own kind with the
    owner key, deliberately without endpoints/url/pattern: the replay
    module exposes the canonical identity index and the harness asks the
    split/rejoin/merge question against it (M006/S01 for the split kind,
    M070/S01 for the rest), so nothing about the note is parsed here."""
    export = _load(exported)
    replay = rr.replay_graph(export)
    wilhelm = _key(export, "Wilhelm", "Gruneberg")

    identity_notes = [j for j in replay.rejections if j.kind == rr.KIND_IDENTITY_NOTE]
    assert identity_notes, "the corpus must produce identity-layer notes"
    # The split note lives on the root subject's split node; the
    # merge-conflict repeat lands on Heinrich (see _MERGE_TEXT).
    assert {j.owner for j in identity_notes} == {
        _key(export, "Wilhelm", "Gruneberg"), _key(export, "Heinrich", "Gruneberg"),
    }
    for judgment in identity_notes:
        assert judgment.endpoints == () and judgment.url is None and judgment.pattern is None
    # Both identity-note producers this corpus provokes are represented
    # (the second is the M047/S03 death-only disagreement note -- a death
    # conflict never produces "Possible distinct person merged" any more).
    prefixes_seen = {
        "Identity kept distinct": any(j.note.startswith("Identity kept distinct") for j in identity_notes),
        "Sources disagree on death year": any(
            j.note.startswith("Sources disagree on death year") for j in identity_notes),
    }
    assert all(prefixes_seen.values()), prefixes_seen


def test_replay_identity_index_mirrors_the_live_canonical_index(exported):
    """M070/S01: the replay's identity index is the graph's own index,
    keyed exactly as ``get_or_create_person`` keys it -- canonical name
    plus canonical suffix -- so the identity-note questions answer against
    the live population instead of a harness-side approximation."""
    export = _load(exported)
    replay = rr.replay_graph(export)

    # The replay publishes a copy, not a live view: mutating it cannot
    # change the graph's identity routing.
    snapshot = replay.graph.identity_index_snapshot()
    assert replay.identity_index == snapshot

    # Inverse views agree in both directions.
    assert set(replay.identity_keys_by_person) == set(snapshot.values())
    for index_key, person_id in snapshot.items():
        assert replay.identity_keys_by_person[person_id] == index_key

    # The fixture's same-named split survives as two canonical keys under
    # one name; ``identity_keys_for`` is the question the harness asks.
    wilhelm = _key(export, "Wilhelm", "Gruneberg")
    wilhelm_keys = replay.identity_keys_for(wilhelm)
    assert len(wilhelm_keys) == 2
    assert {key[2] for key in wilhelm_keys} == {
        None,
        _composite_identity_suffix("1870", "Waldheim", None, None),
    }
    # A name the replay never saw has no identity at all.
    assert replay.identity_keys_for(
        rh.person_identity_key("Nobody", "Nowhere", export.variant_table)
    ) == ()

    # The published index is a COPY: a caller's write cannot reach the
    # graph's routing table.
    replay.identity_index[("nobody", "nowhere", None)] = "P999"
    assert replay.graph.identity_index_snapshot() == snapshot

    # Canonical-suffix folding is the live helper's own rule: the full
    # date and the bare year are one identity, not two.
    graph = PersonGraph()
    table = load_variant_table()
    dated = graph.get_or_create_person("Magdalene", "Gruneberg", table, 0, identity_suffix="22 Sep 1899")
    year_only = graph.get_or_create_person("Magdalene", "Gruneberg", table, 0, identity_suffix="1899")
    assert dated is year_only
    magdalene_keys = [
        key for key in graph.identity_index_snapshot()
        if key[:2] == (
            person_identity_key("Magdalene", "Gruneberg", table).given,
            person_identity_key("Magdalene", "Gruneberg", table).surname,
        )
    ]
    assert magdalene_keys == [(*magdalene_keys[0][:2], "1899")]


def test_identity_index_keys_are_exactly_the_live_get_or_create_keys(exported):
    """M070/S01/T03: every published index key is a key the live
    ``get_or_create_person`` computes and matches -- re-entering it returns
    the indexed person (idempotent), the graph's inverse reports it back,
    the suffix is already canonical, and the indexed population is exactly
    the matchable replayed people.  A replay-side reconstruction that
    drifted from the live key would fail each of those."""
    from odessa_tool.graph import _canonical_identity_suffix

    export = _load(exported)
    replay = rr.replay_graph(export)
    table = export.variant_table

    indexed_ids: set[str] = set()
    for (given, surname, suffix), person_id in replay.identity_index.items():
        assert suffix is None or suffix == _canonical_identity_suffix(suffix), (
            "an index suffix must already be canonical"
        )
        # Re-entering the published key through the live function returns
        # the indexed person: the key IS the live key.
        person = replay.graph.get_or_create_person(
            given, surname, table, 0, identity_suffix=suffix,
        )
        assert person.id == person_id
        assert replay.graph.identity_index_key_for_person(person_id) == (
            given, surname, suffix,
        )
        assert replay.identity_keys_by_person[person_id] == (given, surname, suffix)
        person_key = replay.person_keys[person_id]
        assert (person_key.given, person_key.surname) == (given, surname)
        indexed_ids.add(person_id)
    assert indexed_ids, "the fixture must populate the identity index"

    # The population is exactly the matchable replayed people: every
    # matchable person is indexed once, and a D-08 partial name (never
    # indexable) is not.
    for person in replay.graph.people():
        if replay.person_keys[person.id].is_matchable:
            assert person.id in indexed_ids, (
                f"matchable person {person.id} must be indexed"
            )
        else:
            assert person.id not in indexed_ids, (
                f"non-matchable person {person.id} must never be indexed"
            )


# ----------------------------------------------------------------------
# Determinism, honesty, silence
# ----------------------------------------------------------------------


def test_replay_is_deterministic_across_calls(exported):
    """Two replay_graph calls build byte-for-byte identical graph state
    and identical indexes: same people/edges/notes/person ids."""
    export = _load(exported)
    first = rr.replay_graph(export)
    second = rr.replay_graph(export)

    assert _graph_projection(first) == _graph_projection(second)
    assert first.person_keys == second.person_keys
    assert first.rejections == second.rejections
    assert _judgment_identities(first) == _judgment_identities(second)
    for field_name in (
        "parent_child_pairs", "edge_records", "edge_types_by_pair",
        "recorded_marriages", "sheet_rejections", "relative_rejections",
        "marriage_refusals", "marriage_conflicts", "lifespan_flags",
        "visit_conflicts",
        "corpus_readability",
    ):
        assert getattr(first, field_name) == getattr(second, field_name), field_name


def test_replayed_graph_is_an_honest_superset(exported):
    """The cross-product is a superset of the crawl's processed pairs, so
    the replayed graph can carry people the original crawl never
    produced: Peter Quellenfeld is named only as the father column of
    Christiana's own register row, and the register was only ever
    processed with Lydia as subject (her father/mother rows) -- the pair
    (Christiana, _URL_E) exists only in the cross-product."""
    export = _load(exported)
    replay = rr.replay_graph(export)

    export_keys = {export.person_keys[person_id] for person_id in export.people_by_id}
    replay_keys = set(replay.person_keys.values())
    # The document that names Peter (the register) is stored, and
    # Christiana is an export person, so her key is a replay subject.
    peter = _key(export, "Peter", "Quellenfeld")
    assert peter not in export_keys
    assert peter in replay_keys, (
        "a person mentioned only via a cross-product pair the crawl never ran "
        "must exist in the replayed graph"
    )
    # ...and the honest-superset claim is strict on the other side too:
    # every export person's key exists in the replayed graph.
    assert export_keys <= replay_keys
    # The superset pair produced a real parent-child edge through the
    # engine (Peter -> Christiana), never present in the export.
    christiana = _key(export, "Christiana", "Quellenfeld")
    assert (peter, christiana) in replay.parent_child_pairs


def test_replayed_graph_has_no_generation_assignments_or_bfs_growth(exported):
    """set_generation_root is never called and queue=None: judgments do
    not consult generations, so the replayed graph carries none."""
    export = _load(exported)
    replay = rr.replay_graph(export)
    assert list(replay.graph.people()), "the replay must produce people"
    assert all(
        replay.graph.generation(person.id) is None
        for person in replay.graph.people()
    )


def test_replay_writes_nothing_annotation_only(exported):
    """The replay is annotation-only extended to the whole export: the
    export directory is byte-identical (name, size, mtime) across two
    replay runs, with no new paths."""
    export = _load(exported)
    before = _snapshot(exported.export_root)
    assert before, "the export must hold files to protect"

    rr.replay_graph(export)
    rr.replay_graph(export)
    assert _snapshot(exported.export_root) == before


def test_replay_logger_is_silent(exported):
    """The replay's logger is silent by construction: the module's own
    configuration is exactly one NullHandler with no propagation, the
    only handlers beyond it belong to pytest's own capture machinery
    (which attaches itself to every non-propagating logger), and a
    replay leaves no log file behind (D040; the MEM103 leftover-handler
    hazard pinned)."""
    logger = logging.getLogger("odessa.review_replay")
    own_null = [h for h in logger.handlers if type(h) is logging.NullHandler]
    assert len(own_null) == 1, (
        "the module's own configuration must attach exactly one NullHandler"
    )
    foreign = [h for h in logger.handlers
               if h not in own_null and not type(h).__module__.startswith("_pytest")]
    assert foreign == [], f"a non-pytest handler was attached to the replay logger: {foreign}"
    assert logger.propagate is False

    export = _load(exported)
    before = _snapshot(exported.export_root)
    rr.replay_graph(export)
    assert _snapshot(exported.export_root) == before, "no log file may appear"


# ----------------------------------------------------------------------
# The corpus_readability honesty gate
# ----------------------------------------------------------------------


def _restyle_as_capped_export(index_path: Path, max_chars: int) -> None:
    """Rewrite a whole-store review export into the byte shape the
    pre-S02 capped writer produced, so the reader gates keep proving
    old capped exports (pre-S02 stores already on disk) honest once
    the write-side truncation mechanism is gone.

    One global cap, the old writer's own rule (truncated = full_chars >
    max_chars): every kind=document/snippet index entry whose full
    text exceeds the cap gets its store file rewritten (text = the
    prefix text[:max_chars], truncated true, stored_chars = max_chars,
    full_chars keeping the TRUE full length from the whole export) and
    its index entry flipped (truncated true, stored_chars = max_chars,
    full_chars unchanged).  Entries at or under the cap are left whole
    -- the old writer stored those untouched -- and kind=absent entries
    are never restyled (they carry no file and null markers).
    Serialization mirrors review_export.py's writers: store files
    compact json.dumps(sort_keys=True, ensure_ascii=False) plus a
    trailing newline, the index indent=2 sort_keys plus a trailing
    newline.  Only the export's own files under tmp_path are rewritten
    (INV-05: the fixtures are synthetic)."""
    index = json.loads(index_path.read_text(encoding="utf-8"))
    documents_dir = index_path.parent / index["documents_dir"]
    for entry in index["documents"]:
        if entry["kind"] == "absent":
            continue
        assert entry["truncated"] is False, "the input must be a whole export"
        if entry["full_chars"] <= max_chars:
            continue
        store_path = documents_dir / entry["document"]
        payload = json.loads(store_path.read_text(encoding="utf-8"))
        payload["text"] = payload["text"][:max_chars]
        payload["truncated"] = True
        payload["stored_chars"] = max_chars
        store_path.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        entry["truncated"] = True
        entry["stored_chars"] = max_chars
    index_path.write_text(
        json.dumps(index, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def test_truncated_store_flags_corpus_readability(monkeypatch, tmp_path: Path):
    """A capped store in the pre-S02 byte shape, hand-crafted: the
    whole-store CLI export is restyled after the fact, because the
    write-side truncation flag is going away while old capped exports
    already on disk stay a reader contract.  The provoking father row
    falls beyond the cut, so the replay reproduces NO sheet rejection
    for it and corpus_readability flags every truncated url -- the
    state that can fabricate a lift claim (MEM110), which the gate
    exists to catch."""
    _stub_transport(monkeypatch)
    lines = _SHEET_TEXT.splitlines()
    max_chars = len(lines[0]) + len(lines[1]) + 10  # father row beyond the cut
    assert cli.main([
        "--given", "Wilhelm", "--surname", "Gruneberg",
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--yes",
    ]) == 0
    _detach_odessa_handlers()
    index_path = tmp_path / _INDEX_NAME
    _restyle_as_capped_export(index_path, max_chars)
    index = json.loads(index_path.read_text(encoding="utf-8"))

    fgs_entry = next(d for d in index["documents"] if d["url"] == _URL_F)
    assert fgs_entry["truncated"] is True
    stored = json.loads(
        (tmp_path / index["documents_dir"] / fgs_entry["document"]).read_text(encoding="utf-8")
    )["text"]
    assert "15 Dec 1895" in stored, "the husband row must survive the cut"
    assert "Gustav" not in stored, "the provoking father row must fall beyond the cut"

    export = rh.load_review_export(index_path)
    replay = rr.replay_graph(export)

    # The two documents longer than the cut are truncated and flagged;
    # the shorter ones stored whole stay readable.
    assert _URL_F in replay.corpus_readability
    assert _URL_E in replay.corpus_readability
    assert _URL_A not in replay.corpus_readability, (
        "a document shorter than the cut is stored whole, not truncated"
    )
    gustav = _key(export, "Gustav", "Gruneberg")
    wilhelm = _key(export, "Wilhelm", "Gruneberg")
    assert (gustav, wilhelm, _URL_F) not in replay.sheet_rejections, (
        "the replayed (truncated-text) graph must not carry the judgment whose "
        "provoking row was cut"
    )
    assert replay.sheet_rejections == frozenset()


def test_rotted_store_file_flags_corpus_readability(exported):
    """A store file that vanishes after the export: the url is flagged,
    its (subject, url) pairs are skipped honestly (the register-only
    superset person never appears), and the replay still rebuilds the
    pairs whose text is intact."""
    export = _load(exported)
    baseline = rr.replay_graph(export)
    peter = _key(export, "Peter", "Quellenfeld")
    assert peter in set(baseline.person_keys.values())

    store_entry = next(d for d in exported.index["documents"] if d["url"] == _URL_E)
    (exported.export_root / exported.index["documents_dir"] / store_entry["document"]).unlink()

    replay = rr.replay_graph(_load(exported))
    assert _URL_E in replay.corpus_readability
    assert peter not in set(replay.person_keys.values()), (
        "a rotted store file means nothing honest to replay for its pairs"
    )
    # The intact documents still replay.
    wilhelm = _key(export, "Wilhelm", "Gruneberg")
    assert any(j.owner == wilhelm and j.kind == rr.KIND_PARENT_CHILD_REJECTION
               for j in replay.rejections)


# ----------------------------------------------------------------------
# Parser pins (against the engine's exact producer formats)
# ----------------------------------------------------------------------


def test_parse_handles_every_producer_format(exported):
    """The five judgment kinds parse from the engine's exact note
    formats (the literals mirror crawl.py's producers)."""
    export = _load(exported)
    table = export.variant_table

    parsed = rr.parse_warning_note(
        "Not linked as parent-child to Gustav Gruneberg: parent/child birth-year gap of "
        "85y exceeds the plausible maximum (75y) -- likely a generation was skipped "
        "(e.g. a grandparent recorded as the parent) or a same-named-child row with "
        "no birth data of its own was merged into the wrong same-named identity "
        "(pattern family_sheet_parent_child_fact, source " + _URL_F + ")",
        table,
    )
    assert parsed.kind == rr.KIND_PARENT_CHILD_REJECTION
    assert parsed.rel_type == "parent-child"
    assert parsed.endpoints == (_key(export, "Gustav", "Gruneberg"),)
    assert parsed.url == _URL_F
    assert parsed.pattern == "family_sheet_parent_child_fact"
    assert "85y exceeds" in parsed.reason

    parsed = rr.parse_warning_note(
        "Not linked as spouse to Anna Brauer: marriage year 1905 is after "
        "Anna Brauer's death year 1899 (pattern family_sheet_spouse, source "
        + _URL_A + ")",
        table,
    )
    assert parsed.kind == rr.KIND_RELATIVE_REJECTION
    assert parsed.rel_type == "spouse"
    assert parsed.endpoints == (_key(export, "Anna", "Brauer"),)
    assert parsed.url == _URL_A
    assert parsed.pattern == "family_sheet_spouse"

    parsed = rr.parse_warning_note(
        "Marriage to Ludwig Fischer not recorded: Anna Brauer would have been 4 years "
        "old at marriage (min plausible: 12)",
        table,
    )
    assert parsed.kind == rr.KIND_MARRIAGE_REFUSAL
    assert parsed.rel_type is None
    assert parsed.endpoints == (_key(export, "Ludwig", "Fischer"),)
    assert parsed.url is None and parsed.pattern is None

    parsed = rr.parse_warning_note(
        "Relatives from " + _URL_G + " not linked to this person: Possible distinct "
        "person merged: conflicting birth year '15 Dec 1895' vs '1870' -- likely two "
        "different same-named people. -- likely a different same-named person's "
        "document.",
        table,
    )
    assert parsed.kind == rr.KIND_VISIT_CONFLICT
    assert parsed.endpoints == ()
    assert parsed.url == _URL_G
    assert parsed.pattern is None

    parsed = rr.parse_warning_note(
        "Sanity check: death year 1900 precedes birth year 1923",
        table,
    )
    assert parsed.kind == rr.KIND_LIFESPAN_FLAG
    assert parsed.endpoints == () and parsed.url is None and parsed.pattern is None
    assert parsed.reason == "death year 1900 precedes birth year 1923"


def test_identity_note_producers_parse_to_identity_note_kind():
    """The four identity-note prefixes are pinned against graph.py's own
    producers' output -- recognized, their own kind, never guessed."""
    variant_table = load_variant_table()

    # "Identity kept distinct ..." -- the split-node note.
    graph = PersonGraph()
    split_person = graph.get_or_create_person("Magdalene", "Gruneberg", variant_table, 1, identity_suffix="1899")
    identity_note = next(n for n in split_person.notes if n.startswith("Identity kept distinct"))
    parsed = rr.parse_warning_note(identity_note, variant_table)
    assert parsed.kind == rr.KIND_IDENTITY_NOTE
    assert parsed.reason == identity_note

    # "Possible distinct person merged: ..." -- a conflicting birth-year
    # merge (25y apart).
    other = PersonGraph()
    person = other.get_or_create_person("Ludwig", "Fischer", variant_table, 0)
    other.merge_person_attrs(person.id, birth_year="1890")
    other.merge_person_attrs(person.id, birth_year="1940")
    merged_note = next(n for n in person.notes if n.startswith("Possible distinct person merged:"))
    parsed = rr.parse_warning_note(merged_note, variant_table)
    assert parsed.kind == rr.KIND_IDENTITY_NOTE
    assert parsed.reason == merged_note

    # "Sources disagree on ..." -- a day-level date disagreement (new format
    # with citation counts and plurality verdict, T04).
    from odessa_tool.models import FactSource as _FS
    dates_graph = PersonGraph()
    dated = dates_graph.get_or_create_person("Wilhelm", "Gruneberg", variant_table, 0)
    src_a = _FS("https://example.invalid/a.txt", "row a")
    src_b = _FS("https://example.invalid/b.txt", "row b")
    src_c = _FS("https://example.invalid/c.txt", "row c")
    dates_graph.merge_person_attrs(dated.id, birth_year="1 Jan 1906", fact_sources={"birth_year": src_a})
    dates_graph.merge_person_attrs(dated.id, birth_year="18 Jan 1908", fact_sources={"birth_year": src_b})
    dates_graph.merge_person_attrs(dated.id, birth_year="18 Jan 1908", fact_sources={"birth_year": src_c})
    disagree_note = next(n for n in dated.notes if n.startswith("Sources disagree on"))
    # The new note carries citation counts and a plurality verdict; the
    # prefix is preserved so parse_warning_note still recognises it.
    assert "2 sources" in disagree_note
    assert "swapped to plurality value" in disagree_note
    parsed = rr.parse_warning_note(disagree_note, variant_table)
    assert parsed is not None
    assert parsed.kind == rr.KIND_IDENTITY_NOTE

    # "Place spellings merged: ..." -- one village under two spellings.
    place_graph = PersonGraph()
    placed = place_graph.get_or_create_person("Heinrich", "Gruneberg", variant_table, 0)
    place_graph.merge_person_attrs(placed.id, birth_place="Neu Arzis")
    place_graph.merge_person_attrs(placed.id, birth_place="Neu Arcis")
    merged_place_note = next(n for n in placed.notes if n.startswith("Place spellings merged:"))
    assert rr.parse_warning_note(merged_place_note, variant_table).kind == rr.KIND_IDENTITY_NOTE


def test_changed_reason_text_still_matches_the_same_judgment():
    """The reason substring is an opaque blob: two notes stating the same
    judgment under different rule texts parse to the same identity --
    a changed sanity rule cannot make a reproduced judgment look
    lifted."""
    note_a = (
        "Not linked as parent-child to Gustav Gruneberg: old rule reason text "
        "(pattern family_sheet_parent_child_fact, source " + _URL_F + ")"
    )
    note_b = (
        "Not linked as parent-child to Gustav Gruneberg: new rule says something else "
        "(pattern family_sheet_parent_child_fact, source " + _URL_F + ")"
    )
    parsed_a = rr.parse_warning_note(note_a, _table())
    parsed_b = rr.parse_warning_note(note_b, _table())
    assert parsed_a is not None and parsed_b is not None
    assert parsed_a.reason != parsed_b.reason
    assert (parsed_a.kind, parsed_a.rel_type, parsed_a.endpoints,
            parsed_a.url, parsed_a.pattern) == (
        parsed_b.kind, parsed_b.rel_type, parsed_b.endpoints,
        parsed_b.url, parsed_b.pattern,
    )


def test_sheet_rejection_kind_is_pinned_to_the_sheet_pattern():
    """A "Not linked as parent-child to ..." note with any OTHER pattern
    name is a relatives-loop rejection, not a sheet rejection."""
    parsed = rr.parse_warning_note(
        "Not linked as parent-child to Wilhelm Gruneberg: some reason "
        "(pattern en_father, source " + _URL_C + ")",
        _table(),
    )
    assert parsed.kind == rr.KIND_RELATIVE_REJECTION
    assert parsed.rel_type == "parent-child"
    assert parsed.pattern == "en_father"


def test_endpoint_keys_resolve_through_the_variant_table():
    """Names resolve through the export's variant table (INV-02): a
    variant spelling matches the default spelling's identity key."""
    table = _table()
    magdalene = person_identity_key("Magdalene", "Gruneberg", table)
    parsed = rr.parse_warning_note(
        "Not linked as spouse to Magdalena Gruneberg: some reason "
        "(pattern family_sheet_grandparent_spouse, source " + _URL_A + ")",
        table,
    )
    assert parsed.endpoints == (magdalene,)


def test_non_matchable_endpoint_name_yields_non_matchable_key():
    """A note endpoint with only one usable name part yields a
    non-matchable key (D-08): such a judgment can never win a match,
    which is exactly the honest answer."""
    parsed = rr.parse_warning_note(
        "Marriage to Brauer not recorded: some reason",
        _table(),
    )
    assert parsed.kind == rr.KIND_MARRIAGE_REFUSAL
    assert not parsed.endpoints[0].is_matchable


@pytest.mark.parametrize("text", [
    "",
    "Some other reviewer note",
    "Sanity checkmark: not a flag",
    "Not linked somewhere else entirely",
    "Marriage recorded: 1922",
    "Relatives from somewhere: not a visit conflict",
    "Not linked as cousin to Anna Brauer: some reason (pattern en_cousin, source x)",
])
def test_unrecognized_notes_parse_to_none(text):
    assert rr.parse_warning_note(text, _table()) is None


def test_module_source_import_discipline():
    """review_replay imports only stdlib plus crawl/graph/normalization
    (the import-cycle discipline): never review_harness, never the
    HTTP-serving explorer, never a network client. Import statements are
    checked, not prose -- the module's docstring names review_harness to
    document the cycle it deliberately avoids."""
    source = Path(rr.__file__).read_text(encoding="utf-8")
    for line in source.splitlines():
        stripped = line.strip()
        if not (stripped.startswith("import ") or stripped.startswith("from ")):
            continue
        for needle in (
            "review_harness", "review_explorer", "review_verdicts",
            "requests", "urllib", "http.client", "socket", "odessa_tool",
        ):
            assert needle not in stripped, f"forbidden import: {stripped!r}"
    assert "from . import crawl" in source
    assert "from .graph import PersonGraph" in source
    assert "from .normalization import" in source


@lru_cache(maxsize=1)
def _table():
    """The shipped variant table (memoized; identical to what the loader
    builds)."""
    return load_variant_table()


# ----------------------------------------------------------------------
# D050c pins: the same-sex spouse-edge guard's producer formats
# ----------------------------------------------------------------------


def test_same_sex_marriage_withhold_note_parses_to_marriage_refusal():
    """The same-sex guard reuses the engine's marriage-refusal format with
    its own reason text (D050c): parsed, its own kind, never guessed."""
    parsed = rr.parse_warning_note(
        "Marriage to Jakob Bergmann not recorded: both spouses carry the same recorded sex (M)",
        _table(),
    )
    assert parsed.kind == rr.KIND_MARRIAGE_REFUSAL
    assert parsed.rel_type is None
    assert parsed.endpoints == (person_identity_key("Jakob", "Bergmann", _table()),)
    assert parsed.url is None and parsed.pattern is None
    assert "same recorded sex" in parsed.reason


def test_same_sex_spouse_edge_withhold_note_parses_to_relative_rejection():
    """The spouse-edge withhold rides the engine's relatives-loop
    rejection format (note carrier = the relative, naming the subject)."""
    parsed = rr.parse_warning_note(
        "Not linked as spouse to Otto Weber: both spouses carry the same recorded sex (M) "
        "(pattern family_sheet_spouse, source " + _URL_A + ")",
        _table(),
    )
    assert parsed.kind == rr.KIND_RELATIVE_REJECTION
    assert parsed.rel_type == "spouse"
    assert parsed.endpoints == (person_identity_key("Otto", "Weber", _table()),)
    assert parsed.url == _URL_A
    assert parsed.pattern == "family_sheet_spouse"


def test_same_sex_spouse_withhold_from_the_prose_pattern_parses():
    """The en_wife_of prose variant of the incident parses with its own
    pattern name intact."""
    parsed = rr.parse_warning_note(
        "Not linked as spouse to Otto Weber: both spouses carry the same recorded sex (M) "
        "(pattern en_wife_of, source " + _URL_C + ")",
        _table(),
    )
    assert parsed.kind == rr.KIND_RELATIVE_REJECTION
    assert parsed.pattern == "en_wife_of"


def test_the_guard_reason_phrase_is_distinct_from_the_families_same_sex_note():
    """D050c: the guard's reason shares no leading phrase with
    graph.families()' two-parent same-sex note, so a reviewer can tell
    the two conditions apart by note text alone."""
    parsed = rr.parse_warning_note(
        "Marriage to Jakob Bergmann not recorded: both spouses carry the same recorded sex (M)",
        _table(),
    )
    assert parsed is not None
    assert parsed.reason.startswith("both spouses carry the same recorded sex")
    # graph.families()' note leads with a different phrase entirely.
    assert not parsed.reason.startswith("Both recorded parents have the same recorded sex")


# ----------------------------------------------------------------------
# M047/S01: the kept-with-conflict marriage note (D047)
# ----------------------------------------------------------------------


def test_kept_conflict_note_parses_to_its_own_kind():
    """The provenance-aware keep's note (crawl.py) parses as its own
    judgment kind, never as a marriage refusal: the refusal regex keys on
    "not recorded", this one on "kept with death/marriage conflict"."""
    parsed = rr.parse_warning_note(
        "Marriage to Anna Maria Dornbrunn kept with death/marriage conflict: "
        "marriage year 1900 is after Anna Maria Dornbrunn's death year 1890",
        _table(),
    )
    assert parsed is not None
    assert parsed.kind == rr.KIND_MARRIAGE_KEPT_CONFLICT
    assert parsed.rel_type is None
    assert parsed.endpoints == (
        person_identity_key("Anna Maria", "Dornbrunn", _table()),
    )
    assert parsed.url is None and parsed.pattern is None
    assert "marriage year 1900" in parsed.reason
    assert "death year 1890" in parsed.reason
    # The refusal format is a distinct judgment: same shape, other verb.
    refused = rr.parse_warning_note(
        "Marriage to Anna Maria Dornbrunn not recorded: some reason", _table(),
    )
    assert refused.kind == rr.KIND_MARRIAGE_REFUSAL


def test_replay_indexes_the_kept_conflict_note(conflict_exported):
    """The replayed corpus reproduces the kept-with-conflict note, so the
    per-kind index carries the unordered spouse pair; the marriage is
    recorded and the note is NOT a refusal."""
    export = _load(conflict_exported)
    replay = rr.replay_graph(export)

    gottlieb = _key(export, "Gottlieb", "Tannenfeld")
    anna = _key(export, "Anna Maria", "Dornbrunn")
    pair = frozenset((gottlieb, anna))

    conflict_judgments = [
        j for j in replay.rejections if j.kind == rr.KIND_MARRIAGE_KEPT_CONFLICT
    ]
    assert conflict_judgments, "the replay must reproduce the kept-conflict note"
    assert {j.owner for j in conflict_judgments} == {gottlieb, anna}
    assert pair in replay.marriage_conflicts
    assert pair not in replay.marriage_refusals
    assert _sorted_marriage_pair(gottlieb, anna) in replay.recorded_marriages


def _kept_conflict_fact(export):
    entries = [
        entry for entry in export.facts_by_id.values()
        if entry.kind == "warning"
        and "kept with death/marriage conflict" in (entry.entry.get("text") or "")
    ]
    assert entries, "the export must carry the kept-conflict warning"
    return next(
        entry for entry in entries
        if entry.owner.get("primary_given") == "Gottlieb"
    )


def test_kept_conflict_classifies_as_still_rejected_on_the_baseline(conflict_exported):
    """The conflict still arises on the replayed corpus: the reviewer's
    note is not a passive NOTE -- it is answered as still_rejected."""
    export = _load(conflict_exported)
    replay = rr.replay_graph(export)
    fact = _kept_conflict_fact(export)

    case = rh._classify_warning(
        export, replay, fact, {"verdict": "incorrect", "comment": ""}, {},
    )
    assert case.status == rh.STATUS_STILL_REJECTED
    assert case.reason is None


def test_kept_conflict_lifts_when_the_rule_change_records_it_cleanly(
    conflict_exported, monkeypatch,
):
    """A sanity rule change that no longer raises the chronology violation
    makes the replay record the marriage with no conflict note, so the
    reviewer's incorrect verdict moves to rejection_lifted."""
    from odessa_tool import sanity as _sanity

    export = _load(conflict_exported)
    fact = _kept_conflict_fact(export)

    monkeypatch.setattr(_sanity, "check_marriage", lambda *args, **kwargs: None)
    replay = rr.replay_graph(export)
    gottlieb = _key(export, "Gottlieb", "Tannenfeld")
    anna = _key(export, "Anna Maria", "Dornbrunn")
    assert frozenset((gottlieb, anna)) not in replay.marriage_conflicts

    case = rh._classify_warning(
        export, replay, fact, {"verdict": "incorrect", "comment": ""}, {},
    )
    assert case.status == rh.STATUS_REJECTION_LIFTED


def test_kept_conflict_classifies_not_derived_when_the_marriage_is_dropped(
    conflict_exported, monkeypatch,
):
    """When the conflict disappears because the marriage is no longer
    recorded at all (the provenance gate rejects it), the note is not a
    lift: no matching judgment and no withheld structure is not-derived."""
    export = _load(conflict_exported)
    fact = _kept_conflict_fact(export)

    monkeypatch.setattr(
        crawl, "_external_death_conflict_spouse", lambda *args, **kwargs: None,
    )
    replay = rr.replay_graph(export)
    gottlieb = _key(export, "Gottlieb", "Tannenfeld")
    anna = _key(export, "Anna Maria", "Dornbrunn")
    assert frozenset((gottlieb, anna)) not in replay.marriage_conflicts
    assert _sorted_marriage_pair(gottlieb, anna) not in replay.recorded_marriages

    case = rh._classify_warning(
        export, replay, fact, {"verdict": "incorrect", "comment": ""}, {},
    )
    assert case.status == rh.STATUS_NOT_DERIVED
