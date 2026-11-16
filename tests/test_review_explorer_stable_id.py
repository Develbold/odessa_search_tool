"""Tests for stable-person resolution in the review explorer (M056/S02).

The review index already stamps a path-independent ``stable_id`` (the
D150 content digest, M048/S04) on every person entry.  This module pins
the explorer's stable-person surface built on it: a stable id carried by
exactly one person resolves to that person's payload, a stable id shared
by two people returns a disambiguation list of the distinct in-run
``P<n>`` handles (INV-02's residual duplicate -- never an auto-pick), an
unknown stable id 404s honestly, and the pre-existing ``P<n>`` route is
unchanged.

Every test is offline and uses the same in-process demo rig as
``tests/test_review_explorer.py``: a real review export written by the
real exporter over a synthetic ``PersonGraph`` (synthetic-pool names
only, INV-05), then ``build_server`` on an ephemeral loopback port with
``urllib.request.urlopen`` playing the browser.
"""

from __future__ import annotations

import json
import re
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from odessa_tool import review_explorer
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_explorer import build_server
from odessa_tool.review_export import export_review

VARIANTS = load_variant_table()

# Synthetic document set (INV-05): one fetched family sheet carrying the
# unique person's stated birth data.
URL_FAMILY = "https://example.invalid/docs/stable-family-sheet.txt"
FAMILY_TEXT = "family sheet: Wilhelm Gruneberg b. 1891 Sarata\n"


def _build_graph() -> tuple[PersonGraph, dict[str, str]]:
    """One unique person plus two colliding same-name people.

    The colliding pair is created with different crawl-time identity
    suffixes (so the graph keeps them as two nodes, INV-02 never merging
    across a stated difference) but neither carries any exported birth or
    death data -- exactly the residual duplicate ``person_identity``
    documents: identical name, identical (absent) stated data, therefore
    one stable id.
    """
    g = PersonGraph()
    unique = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(
        unique.id,
        birth_year="1891",
        birth_place="Sarata",
        fact_sources={"birth_year": FactSource(URL_FAMILY, "b. 1891 Sarata")},
    )
    first = g.get_or_create_person("Adam", "Kessler", VARIANTS, 0, identity_suffix="1900")
    second = g.get_or_create_person("Adam", "Kessler", VARIANTS, 0, identity_suffix="1901")
    g.set_generation_root(unique.id)
    return g, {
        "unique": unique.id,
        "colliding": [first.id, second.id],
    }


@pytest.fixture(scope="module")
def rig(tmp_path_factory) -> types.SimpleNamespace:
    """A real export + the real explorer serving it over loopback HTTP."""
    root = tmp_path_factory.mktemp("review_stable")
    index_path = root / "gruneWoltdamm_review.json"
    documents_dir = root / "gruneWoltdamm_review_documents"
    graph, ids = _build_graph()
    export_review(
        graph,
        {URL_FAMILY: FAMILY_TEXT},
        {},
        index_path,
        documents_dir,
        subject_given="Wilhelm",
        subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    index = json.loads(index_path.read_text(encoding="utf-8"))
    stable_by_pid = {person["id"]: person["stable_id"] for person in index["people"]}
    unique_stable = stable_by_pid[ids["unique"]]
    colliding_stable = stable_by_pid[ids["colliding"][0]]
    # The fixture's whole point: the two split people share one digest.
    assert stable_by_pid[ids["colliding"][1]] == colliding_stable
    assert unique_stable != colliding_stable

    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="review-explorer-stable", daemon=True)
    worker.start()
    try:
        yield types.SimpleNamespace(
            base=f"http://127.0.0.1:{port}",
            ids=ids,
            unique_stable=unique_stable,
            colliding_stable=colliding_stable,
            index_path=index_path,
            export_root=index_path.parent,
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


def _json(url: str) -> tuple[int, dict, object]:
    request = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers.items()), json.loads(
                response.read().decode("utf-8")
            )
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), json.loads(exc.read().decode("utf-8"))


# -- backend route (T01) ---------------------------------------------------


def test_stable_url_resolves_the_unique_person(rig):
    status, _headers, payload = _json(f"{rig.base}/api/people/stable/{rig.unique_stable}")
    assert status == 200
    assert payload["id"] == rig.ids["unique"]
    assert payload["stable_id"] == rig.unique_stable
    assert payload["primary_given"] == "Wilhelm"
    assert payload["primary_surname"] == "Gruneberg"
    # A unique hit is the full person payload, not the disambiguation shape.
    assert "ambiguous" not in payload
    for key in ("family", "marriages", "graph"):
        assert key in payload


def test_stable_url_disambiguates_a_colliding_id(rig):
    status, _headers, payload = _json(
        f"{rig.base}/api/people/stable/{rig.colliding_stable}"
    )
    assert status == 200
    assert payload["stable_id"] == rig.colliding_stable
    assert payload["ambiguous"] is True
    assert [entry["id"] for entry in payload["people"]] == sorted(
        rig.ids["colliding"], key=lambda pid: int(pid[1:])
    )
    for entry in payload["people"]:
        assert entry["name"] == "Adam Kessler"
        assert set(entry) == {"id", "name", "generation", "depth_discovered"}
    # No auto-pick: the collision shape never masquerades as a person payload.
    assert "primary_given" not in payload


def test_stable_url_404s_on_an_unknown_id(rig):
    unknown = "f" * 40
    status, _headers, payload = _json(f"{rig.base}/api/people/stable/{unknown}")
    assert status == 404
    assert unknown in payload["error"]
    assert "stable id" in payload["error"]


def test_stable_url_404s_on_a_pn_handle(rig):
    """A P<n> handle addresses the old route only -- the stable route is a
    digest namespace and must not silently accept a discovery-order id."""
    status, _headers, _payload = _json(
        f"{rig.base}/api/people/stable/{rig.ids['unique']}"
    )
    assert status == 404


def test_pn_route_still_opens_the_same_person(rig):
    status, _headers, payload = _json(f"{rig.base}/api/people/{rig.ids['unique']}")
    assert status == 200
    assert payload["id"] == rig.ids["unique"]
    assert payload["stable_id"] == rig.unique_stable
    for pid in rig.ids["colliding"]:
        status, _headers, payload = _json(f"{rig.base}/api/people/{pid}")
        assert status == 200
        assert payload["id"] == pid
        assert payload["stable_id"] == rig.colliding_stable


def test_stable_url_404s_with_an_empty_id(rig):
    """A trailing-slash stable URL carries an empty digest -- it is not a
    wildcard and never lists everyone, it 404s honestly."""
    status, _headers, payload = _json(f"{rig.base}/api/people/stable/")
    assert status == 404
    assert "stable id" in payload["error"]


def test_unknown_route_lists_the_stable_route(rig):
    status, _headers, payload = _json(f"{rig.base}/api/nope")
    assert status == 404
    assert "/api/people/stable/<id>" in payload["error"]


def test_session_indexes_stable_ids_in_numeric_pn_order(rig):
    session = review_explorer.ReviewSession.load(rig.index_path)
    ids = session.people_by_stable_id[rig.colliding_stable]
    assert ids == sorted(ids, key=lambda pid: int(pid[1:]))
    assert session.stable_person_resolution("0" * 40) is None


def test_a_pre_m048_entry_is_not_keyed(rig, tmp_path):
    """A person entry carrying no ``stable_id`` (an index written before
    M048/S04) is simply absent from the stable index -- it stays reachable
    by its P<n> handle and its stable route 404s honestly."""
    index = json.loads(rig.index_path.read_text(encoding="utf-8"))
    legacy_pid = rig.ids["unique"]
    for person in index["people"]:
        if person["id"] == legacy_pid:
            person.pop("stable_id", None)
    legacy_path = tmp_path / "legacy_review.json"
    legacy_path.write_text(json.dumps(index), encoding="utf-8")

    session = review_explorer.ReviewSession.load(legacy_path)
    assert legacy_pid not in {
        pid for ids in session.people_by_stable_id.values() for pid in ids
    }
    assert session.stable_person_resolution(rig.unique_stable) is None
    assert session.person_payload(legacy_pid)["id"] == legacy_pid


def test_a_non_string_stable_id_is_not_keyed(rig, tmp_path):
    """A malformed non-string ``stable_id`` can never shadow the string
    lookup: it is skipped at index construction instead of raising."""
    index = json.loads(rig.index_path.read_text(encoding="utf-8"))
    for person in index["people"]:
        if person["id"] == rig.ids["unique"]:
            person["stable_id"] = None
        elif person["id"] in rig.ids["colliding"]:
            person["stable_id"] = 12345
    broken_path = tmp_path / "broken_review.json"
    broken_path.write_text(json.dumps(index), encoding="utf-8")

    session = review_explorer.ReviewSession.load(broken_path)
    assert session.people_by_stable_id == {}
    assert session.stable_person_resolution("0" * 40) is None


# -- shell stable-person routing (T02) -------------------------------------


def _shell_slice(start_marker: str, end_marker: str) -> str:
    """The shell source between two markers (function-boundary slices, the
    same style ``tests/test_review_explorer.py`` uses)."""
    shell = review_explorer._SHELL_HTML
    start = shell.index(start_marker)
    return shell[start:shell.index(end_marker, start)]


def test_shell_defines_the_stable_person_prefix():
    """The stable-person URL reuses the existing ``person`` param with a
    ``sid:`` prefix, so it cannot be confused with an in-run P<n> handle and
    ``serializeState``/``parseState`` need no new param."""
    shell = review_explorer._SHELL_HTML
    assert 'var STABLE_PERSON_PREFIX = "sid:";' in shell
    assert "params.set(PERSON_URL_PARAM, selectedId)" in shell


def test_shell_defines_the_stable_person_entry_points():
    shell = review_explorer._SHELL_HTML
    for name in (
        "showStablePerson",
        "renderStableDisambiguation",
        "stablePersonLink",
        "openStablePerson",
    ):
        assert re.search(r"function %s\(" % name, shell), f"missing {name}"


def test_shell_stable_person_opens_through_the_digest_route():
    """The stable entry point is the T01 route: the resolved payload (unique
    or disambiguation) comes from /api/people/stable/<id>, percent-encoded."""
    body = _shell_slice("function showStablePerson(stableId) {", "function renderStableDisambiguation")
    assert 'getJSON("/api/people/stable/" + encodeURIComponent(stableId))' in body
    # The sid: handle is written to the URL synchronously, before the fetch.
    assert "selectedId = STABLE_PERSON_PREFIX + stableId;" in body


def test_shell_unique_stable_person_resolves_to_the_pn_alias():
    """A unique hit re-points selection at the resolved P<n> and rewrites the
    URL to the canonical ?person=P<n>, so the P<n> handle stays the in-run
    alias while the stable URL was only the lookup key (D150)."""
    body = _shell_slice("function showStablePerson(stableId) {", "function renderStableDisambiguation")
    assert "selectedId = payload.id;" in body
    assert "renderPerson(payload);" in body
    assert 'history.replaceState(null, "", serializeState())' in body


def test_shell_stable_disambiguation_links_people_never_auto_picks():
    """A colliding digest renders the list of P<n> person-links: the branch
    never falls through to renderPerson, so there is no auto-pick."""
    dispatch = _shell_slice(
        "function showStablePerson(stableId) {", "function renderStableDisambiguation"
    )
    ambiguous_at = dispatch.index("payload.ambiguous")
    assert "renderStableDisambiguation(payload);" in dispatch[ambiguous_at:]
    # The ambiguous branch returns before any person render can happen.
    assert "return;" in dispatch[ambiguous_at:]
    body = _shell_slice("function renderStableDisambiguation(payload) {", "function openPerson")
    assert 'personLink(p.id, p.name + " (" + p.id + ")", null)' in body
    assert "payload.people" in body
    assert "stable-people" in body


def test_shell_stable_person_errors_land_on_the_honest_404():
    """An unknown digest or a failed fetch still surfaces renderPersonError
    with the requested id -- no thrown error, no blank pane."""
    body = _shell_slice("function showStablePerson(stableId) {", "function renderStableDisambiguation")
    assert "renderPersonError(stableId, result.payload);" in body
    assert "renderPersonError(stableId, null);" in body


def test_shell_apply_state_dispatches_on_the_stable_prefix():
    """The boot/back-forward path reads ?person=sid:<hex> as a stable lookup
    and leaves the existing P<n> dispatch beside it unchanged."""
    shell = review_explorer._SHELL_HTML
    assert "state.person.indexOf(STABLE_PERSON_PREFIX) === 0" in shell
    assert "showStablePerson(state.person.slice(STABLE_PERSON_PREFIX.length))" in shell
    # The P<n> path is the pre-existing call, still the else branch.
    assert "if (state.person) { showPerson(state.person); }" in shell


def test_shell_person_page_surfaces_the_stable_id_link():
    """The person page shows the stable id as a clickable stable-link; a
    payload without stable_id (a pre-M048 index) omits the line."""
    body = _shell_slice("function renderPerson(person) {", "function closeDocumentView")
    assert "person.stable_id" in body
    assert 'stablePersonLink(person.stable_id, person.stable_id, "stable-link")' in body
    assert '"stable id "' in body
    assert "a.stable-link" in review_explorer._SHELL_HTML  # the class is styled


def test_shell_stable_anchor_href_is_a_native_person_url():
    """The stable anchor is a plain href carrying the sid:-prefixed id, so a
    middle-click/new-tab is a native shell load the boot restores."""
    body = _shell_slice("function stablePersonLink(stableId, label, cls) {", "function evidenceCell")
    assert '"?tab=people&person=" +' in body
    assert "encodeURIComponent(STABLE_PERSON_PREFIX + stableId)" in body
    click = body[body.index('addEventListener("click"'):]
    assert "openStablePerson(stableId);" in click


def test_shell_stable_click_pushes_a_history_step():
    """A stable-person click is a real navigation step back/forward restores:
    it switches to the People tab, opens the digest and pushes the state."""
    body = _shell_slice("function openStablePerson(stableId) {", "function stablePersonLink")
    assert 'switchTab("people");' in body
    assert "showStablePerson(stableId);" in body
    assert 'history.pushState(null, "", serializeState())' in body
