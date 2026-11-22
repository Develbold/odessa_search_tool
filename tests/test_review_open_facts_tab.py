"""Source-pin battery + launch smoke for the Open facts tab (M013 S02).

The source-pin assertions grep the embedded shell string in
odessa_tool.review_explorer -- no server, no fixtures, no real personal data
(INV-05).  The launch smoke starts a real build_server thread against a seeded
synthetic export, mirroring the pattern used in tests/test_review_open_facts.py.
"""

from __future__ import annotations

import http.client
import json
import re
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from odessa_tool.review_explorer import _SHELL_HTML, build_server

from tests.test_review_open_facts import OPEN_ROW_STATES, _make_session, _store_for

SHELL = _SHELL_HTML


def _tab_zone():
    """Isolate the Open facts tab code region."""
    start = SHELL.index("function switchTab(name)")
    end = SHELL.index("/* Link-target contract", start)
    return SHELL[start:end]


def _shell_function(name: str) -> str:
    """Slice one top-level shell function (to the next top-level `function`
    declaration), wherever it sits in _SHELL_HTML."""
    start = SHELL.index("function " + name)
    end = SHELL.index("\nfunction ", start)
    return SHELL[start:end]


def test_shell_references_api_open_route_and_fetch():
    """The Open facts tab reads the assembled payload from GET /api/open."""
    assert "/api/open" in SHELL, "the tab must reference the /api/open route"
    # The route must actually be fetched by the pane renderer.
    assert 'getJSON("/api/open")' in SHELL, "renderOpenFacts must fetch /api/open"


def test_shell_tab_write_paths_reuse_existing_verdict_recall_routes():
    """The tab adds no new server route: its actions POST only to /api/verdicts
    and /api/recalls, and DELETE only those two collections."""
    write_refs = re.findall(r"/api/(verdicts|recalls)(?:/[^\"']*)?", SHELL)
    assert write_refs, "the tab must reference verdict/recall routes"
    for ref in write_refs:
        assert ref in {"verdicts", "recalls"}, f"unexpected write route: {ref}"
    assert "/api/verdicts/" in SHELL or '"/api/verdicts"' in SHELL
    assert "/api/recalls/" in SHELL or '"/api/recalls"' in SHELL


def test_shell_still_missing_posts_fact_kind_recall_with_row_fields():
    """The 'still missing' action on a person-vital row files a fact-kind recall
    carrying the row's person_id, field and value."""
    tab = _tab_zone()
    match = re.search(r"function postOpenRecallMissing\([^)]*\)\s*\{.*?\}", tab, re.DOTALL)
    assert match is not None, "postOpenRecallMissing must exist in the tab"
    zone = match.group(0)
    assert "recall_kind" in zone and '"fact"' in zone, (
        "the still-missing recall must set recall_kind to 'fact'"
    )
    assert "person_id" in zone and "row.person_id" in zone, (
        "the still-missing recall must carry the row's person_id"
    )
    assert "field" in zone and "row.field" in zone, (
        "the still-missing recall must carry the row's field"
    )
    assert "value" in zone and "row.value" in zone, (
        "the still-missing recall must carry the row's value"
    )


def test_shell_no_person_kind_recall_from_tab():
    """Person-kind recalls (given/surname) are person-page-only: the tab code
    never builds a body with recall_kind 'person' or given/surname fields."""
    tab = _tab_zone()
    assert "recall_kind: \"person\"" not in tab, (
        "the tab must never post a person-kind recall"
    )
    assert "recall_kind: 'person'" not in tab
    assert "given:" not in tab, "the tab must not build a given field"
    assert "surname:" not in tab, "the tab must not build a surname field"


def test_shell_folded_recall_verdict_targets_export_fact_id_as_person():
    """A folded recall row (live report sitting on an export vital fact) posts a
    verdict to the export fact_id with fact_kind 'person'."""
    tab = _tab_zone()
    match = re.search(r"function submitOpenVerdictOnExportFact\([^)]*\)\s*\{.*?\}", tab, re.DOTALL)
    assert match is not None, "submitOpenVerdictOnExportFact must exist"
    zone = match.group(0)
    assert "row.export_fact_id" in zone, (
        "the folded-recall verdict must target the export fact id"
    )
    assert "fact_id: row.export_fact_id" in zone, (
        "the POST body must pass export_fact_id as fact_id"
    )
    assert '"person"' in zone, (
        "the folded-recall verdict must set fact_kind to 'person'"
    )


def test_shell_plain_verdict_row_targets_fact_id_with_row_kind():
    """An open verdict row posts to its own fact_id and preserves the row's
    kind (person / warning / relationship / marriage) as fact_kind."""
    tab = _tab_zone()
    match = re.search(r"function submitOpenVerdict\([^)]*\)\s*\{.*?\}", tab, re.DOTALL)
    assert match is not None, "submitOpenVerdict must exist"
    zone = match.group(0)
    assert "row.fact_id" in zone and "fact_id: row.fact_id" in zone, (
        "plain verdict rows must post to their own fact_id"
    )
    assert "openVerdictFactKind(row)" in zone, (
        "plain verdict rows must derive fact_kind via openVerdictFactKind"
    )


def test_open_verdict_fact_kind_uses_row_kind_for_non_folded():
    """openVerdictFactKind returns the row's kind except for folded recalls."""
    tab = _tab_zone()
    match = re.search(r"function openVerdictFactKind\(row\)\s*\{.*?\}", tab, re.DOTALL)
    assert match is not None, "openVerdictFactKind must exist"
    zone = match.group(0)
    assert 'row.kind === "recall_fact"' in zone or "row.kind === 'recall_fact'" in zone, (
        "openVerdictFactKind must special-case folded recall rows"
    )
    assert '"person"' in zone, "folded recalls must resolve to fact_kind 'person'"
    assert "row.kind" in zone, "non-folded rows must use their own kind"


def test_shell_recalls_cleared_with_encoded_uri():
    """Recall ids carry a slash ('missing/<hex>'); the tab must clear them
    via DELETE /api/recalls/<encodeURIComponent(id)>."""
    tab = _tab_zone()
    match = re.search(r"function clearOpenRecall\([^)]*\)\s*\{.*?\}", tab, re.DOTALL)
    assert match is not None, "clearOpenRecall must exist"
    zone = match.group(0)
    assert "encodeURIComponent" in zone, "recall clear must encode the id"
    assert '"/api/recalls/" + encodeURIComponent' in zone, (
        "recall clear must DELETE under /api/recalls/"
    )


def test_shell_verdicts_cleared_with_encoded_uri():
    """Verdict fact_ids can contain slashes; the tab clears them with
    encodeURIComponent too."""
    tab = _tab_zone()
    match = re.search(r"function clearOpenVerdict\([^)]*\)\s*\{.*?\}", tab, re.DOTALL)
    assert match is not None, "clearOpenVerdict must exist"
    zone = match.group(0)
    assert "encodeURIComponent" in zone, "verdict clear must encode the fact_id"
    assert '"/api/verdicts/" + encodeURIComponent' in zone, (
        "verdict clear must DELETE under /api/verdicts/"
    )


def test_shell_stale_rows_are_view_and_jump_only():
    """Stale rows keep the view/jump shape, except a stale VERDICT row,
    which Q17 makes clearable through the same DELETE route; a stale
    recall row stays action-free (recall deletion is a separate route)."""
    tab = _tab_zone()
    assert "function renderOpenActions(row, errSpan)" in tab
    zone = tab[tab.index("function renderOpenActions(row, errSpan)"):]
    zone = zone[:zone.index("function openVerdictFactKind(row)")]
    assert "row.stale" in zone, "renderOpenActions must consult row.stale"
    assert "return box" in zone, "the stale guard must return the action box"
    guard_pos = min(zone.index("row.stale"), zone.index("return box"))
    # The one action inside the stale guard is limited to verdict rows.
    assert 'if (row.store === "verdict" && row.fact_id)' in zone
    assert 'actionButton("clear stale"' in zone
    assert "clearOpenVerdict(row, errSpan);" in zone
    # The live action vocabulary still lives after the stale guard.
    for label in ("correct", "incorrect", "still missing"):
        if label in zone:
            assert zone.index(label) > guard_pos, (
                f"{label!r} button must sit after the stale guard"
            )


def test_shell_header_count_sums_row_counted_flags():
    """The header count is computed client-side from the per-row counted
    boolean, not a hard-coded value."""
    tab = _tab_zone()
    match = re.search(
        r"var count = rows\.reduce\(function \(sum, row\) \{.*?\}, 0\);",
        tab, re.DOTALL,
    )
    assert match is not None, "header count must reduce over rows"
    zone = match.group(0)
    assert "row.counted" in zone, "header count must sum row.counted"


def test_shell_emits_stale_and_judged_badges_via_text_content():
    """The 'stale' and labelled-fact badges are rendered with el()/textContent
    only, never by concatenating into HTML strings; the judged badge names
    the row's own label so a selected correct/incorrect fact reads as such."""
    assert "badge-stale" in SHELL and "badge-judged" in SHELL
    assert 'el("span", "badge badge-stale", "stale")' in SHELL
    assert '"badge badge-judged"' in SHELL
    assert 'row.verdict ? "fact " + row.verdict : "fact judged"' in SHELL


def test_shell_badge_conditions_are_boolean_true():
    """Both badges are keyed on the row flags being exactly true."""
    tab = _tab_zone()
    assert "row.stale" in tab, "stale badge must key on row.stale"
    assert "row.judged" in tab, "judged badge must key on row.judged"


def test_shell_open_tab_has_no_inner_html_or_external_reference():
    """The new tab region keeps the shell-wide safety contract."""
    tab = _tab_zone()
    for needle in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert needle not in tab, f"markup-building marker in Open facts tab: {needle!r}"
    for needle in ("http://", "https://", "<script src", "<link ", "@import"):
        assert needle not in tab, f"external-reference marker in Open facts tab: {needle!r}"


def test_shell_open_tab_jump_reuses_show_person():
    """Clicking a person link in the Open facts tab jumps back to the person
    via the routed personLink anchor -- openPerson switches to the People tab
    and calls the existing showPerson, with no separate navigation path."""
    tab = _tab_zone()
    match = re.search(r"function buildOpenRow\(row\).*?\}", tab, re.DOTALL)
    assert match is not None, "buildOpenRow must exist"
    zone = match.group(0)
    assert 'personLink(row.person_id, name, "person-link")' in zone, (
        "person link must route through the personLink anchor"
    )


def test_shell_open_facts_tab_dom_has_expected_container_ids():
    """The markup exposes the tab bar, pane and list containers that the script
    drives."""
    assert 'id="tab-bar"' in SHELL
    assert 'id="tab-people"' in SHELL
    assert 'id="tab-open"' in SHELL
    assert 'id="open-facts-pane"' in SHELL
    assert 'id="open-count"' in SHELL
    assert 'id="open-rows"' in SHELL
    assert 'id="open-notes"' in SHELL
    assert 'id="open-empty"' in SHELL


# ---------------------------------------------------------------------------
# M016 S01 T02: the Open facts tab's client-side filter (name substring +
# seven state chips, ``unsure`` added by M066/S01).  These pins hold the
# filter to /api/open bytes only.


def test_open_state_chips_offer_the_two_polarity_labels():
    """The chip set exposes a correct and an incorrect selection -- the two
    labels the task requires selecting facts by -- and no longer lumps
    them into a single 'judged' chip.  Each chip's count is taken over the
    same payload rows openRowState() classifies, so a chip can only report
    facts it Siedkamp actually select."""
    labels = re.search(r"var OPEN_CHIP_LABELS = \{([^}]*)\};", SHELL)
    assert labels is not None, "the shell must declare OPEN_CHIP_LABELS"
    declared = dict(re.findall(r'([A-Za-z]+):\s*"([^"]*)"', labels.group(1)))
    assert declared["correct"] == "correct"
    assert declared["incorrect"] == "incorrect"
    assert "judged" not in declared, "the merged judged chip must be gone"
    assert set(declared) == set(OPEN_ROW_STATES)
    # the chips are rendered per state from that label map
    listing = _shell_function("renderOpenFactsList")
    assert "OPEN_CHIP_LABELS[state]" in listing
    assert "openRowState(row)" in listing


def test_shell_open_filter_is_client_side_over_api_open_bytes():
    """The filter renders from cached /api/open bytes: the tab zone keeps
    exactly one fetch (the /api/open read) and never joins a second
    payload -- each adjudicated fact's polarity label rides the same
    payload, so it is NOT fetched from /api/verdicts."""
    tab = _tab_zone()
    assert tab.count("getJSON(") == 1, (
        "the tab zone must own exactly one fetch: the /api/open read"
    )
    assert 'getJSON("/api/open")' in tab
    assert 'getJSON("/api/verdicts")' not in tab, (
        "judged polarity must not be joined from a second payload"
    )
    assert 'getJSON("/api/recalls")' not in tab


def test_open_filter_toggles_and_typing_never_refetch():
    """Chip toggles and name-box typing re-render from the cache only:
    neither path issues a request."""
    tab = _tab_zone()
    toggle = re.search(r"function toggleOpenState\(state\)\s*\{.*?\}", tab, re.DOTALL)
    assert toggle is not None, "toggleOpenState must exist in the tab"
    toggle_zone = toggle.group(0)
    assert "renderOpenFactsList()" in toggle_zone, (
        "a chip toggle must re-render from the cache"
    )
    assert "getJSON" not in toggle_zone, "a chip toggle must never refetch"
    search = re.search(
        r'openSearchBox\.addEventListener\("input", function \(\) \{.*?\}\);',
        tab, re.DOTALL,
    )
    assert search is not None, "the open-search input listener must exist"
    search_zone = search.group(0)
    assert "renderOpenFactsList()" in search_zone, (
        "typing must re-render from the cache"
    )
    assert "getJSON" not in search_zone, "typing must never refetch"


def test_open_filter_state_partition_keys_payload_fields_only():
    """openRowState classifies a row using only the payload fields the tab
    already renders, produces all seven state literals, and the shell's
    OPEN_ROW_STATES list matches the Python partition's list."""
    zone = _shell_function("openRowState")
    for field in ("row.stale", "row.verdict", "row.store", "row.recorded_at"):
        assert field in zone, f"the partition must key on {field}"
    row_fields = set(re.findall(r"row\.([A-Za-z_]+)", zone))
    assert row_fields <= {"stale", "verdict", "store", "recorded_at"}, (
        f"the partition must key only on rendered payload fields, got {row_fields}"
    )
    for literal in (
        '"stale"', '"correct"', '"incorrect"', '"unsure"',
        '"recall"', '"cleared"', '"open"',
    ):
        assert literal in zone, f"openRowState must produce the {literal} state"
    listed = re.search(r"var OPEN_ROW_STATES = \[([^\]]*)\];", SHELL)
    assert listed is not None, "the shell must declare OPEN_ROW_STATES"
    states = re.findall(r'"([^"]+)"', listed.group(1))
    assert states == list(OPEN_ROW_STATES), (
        "the shell's chip-state list must match the Python partition's list"
    )


def test_open_chip_labels_split_judged_into_the_two_polarities():
    """The merged `judged` chip is replaced by the two labels the reviewer
    actually uses: `correct` and `incorrect`, with `unsure` added as its
    own state (M066/S01).  The other four chip labels are unchanged."""
    for label in (
        'open: "open"',
        'recall: "still-missing recall"',
        'correct: "correct"',
        'incorrect: "incorrect"',
        'unsure: "unsure"',
        'stale: "stale"',
        'cleared: "cleared"',
    ):
        assert label in SHELL, f"the {label} chip label must be present"
    assert 'judged: "recall on judged fact"' not in SHELL
    assert 'judged: "fact judged"' not in SHELL
    # The row badge names the row's own polarity.
    assert '"badge badge-judged"' in SHELL
    assert 'row.verdict ? "fact " + row.verdict : "fact judged"' in SHELL


def test_open_chip_explanations_cover_every_state_and_drive_the_title():
    """M049 S01: every state in OPEN_ROW_STATES has a one-sentence
    explanation, and renderOpenFactsList sets each state chip's title from
    that map (mirroring driftedChip.title)."""
    assert "var OPEN_CHIP_EXPLANATIONS = {" in SHELL
    start = SHELL.index("var OPEN_CHIP_EXPLANATIONS = {")
    end = SHELL.index("};", start)
    zone = SHELL[start:end]
    for state in OPEN_ROW_STATES:
        assert state + ":" in zone, (
            f"state {state!r} must have a chip explanation"
        )
    listing = _shell_function("renderOpenFactsList")
    assert "chip.title = OPEN_CHIP_EXPLANATIONS[state]" in listing, (
        "each state chip must expose its explanation on hover"
    )


def test_open_name_filter_is_case_insensitive_substring():
    """The name filter matches the exact label the row renders
    (person_name || person_id || 'unanchored'), case-folded on both sides,
    as a substring."""
    zone = _shell_function("openPersonLabel")
    assert 'row.person_name || row.person_id || "unanchored"' in zone, (
        "openPersonLabel must reuse exactly the label buildOpenRow renders"
    )
    assert "toLowerCase()" in zone, "the label must be case-folded"
    tab = _tab_zone()
    search = re.search(
        r'openSearchBox\.addEventListener\("input", function \(\) \{.*?\}\);',
        tab, re.DOTALL,
    )
    assert search is not None
    assert "toLowerCase()" in search.group(0), (
        "the typed query must be lowercased"
    )
    listing = _shell_function("renderOpenFactsList")
    assert "openPersonLabel(row).indexOf(openNameQuery)" in listing, (
        "the list filter must substring-match the rendered label"
    )


def test_open_list_renderer_never_touches_header_count():
    """The filtered list renderer draws from the cache only and never
    references the header count: #open-count is the fetch path's alone, so
    filtering can never move it."""
    zone = _shell_function("renderOpenFactsList")
    assert "open-count" not in zone, (
        "renderOpenFactsList must never reference the header count"
    )
    assert "openRowsCache" in zone, (
        "the list renderer must read the cached payload"
    )


def test_open_filter_rows_use_the_unchanged_row_builder():
    """Filtered rows still render through the M013 person-grouping loop and
    the unchanged buildOpenRow: stale guard, badges, jump and actions all
    behave exactly as before."""
    zone = _shell_function("renderOpenFactsList")
    assert "currentKey" in zone, "the person-grouping loop must survive filtering"
    assert '"open-group"' in zone
    assert "buildOpenRow(row)" in zone, (
        "rows must render through the unchanged buildOpenRow builder"
    )


def test_open_filter_shown_hint_and_honest_empty_message():
    """#open-shown exists in the markup; the list renderer writes the
    'showing k of n' hint only while a filter is active, and the empty
    message is honest about which of the two empty states it is."""
    assert 'id="open-shown"' in SHELL
    zone = _shell_function("renderOpenFactsList")
    assert '"showing "' in zone, "the shown hint must be a textContent literal"
    assert 'openNameQuery !== ""' in zone, (
        "the hint gate must account the name filter"
    )
    assert "if (filterActive)" in zone, (
        "the hint must be written only under an active filter"
    )
    assert '"no rows match the current filters"' in zone, (
        "a non-empty payload with an empty filtered set must say so"
    )
    assert '"no facts"' in zone, (
        "an empty payload must keep an honest empty message"
    )


def test_open_facts_tab_visible_label_is_facts_route_unchanged():
    """S04: the visible tab is named 'Facts' while the route and every
    internal name stay byte-identical.  The pane lists cleared/closed and
    stale rows too, so 'Open facts' misled readers; the rename is
    presentation-only."""
    # Renamed user-visible strings.
    assert '>Facts</a>' in SHELL, "the tab bar must read Facts"
    assert '>Open facts<' not in SHELL, "the old tab label must be gone"
    assert 'id="open-count">0 facts</strong>' in SHELL, (
        "the static header count must read '0 facts'"
    )
    assert "0 open facts" not in SHELL
    assert 'count + " fact" +' in SHELL, (
        "the dynamic count template must render 'N facts' / '1 fact'"
    )
    assert 'count + " open fact"' not in SHELL
    # Empty state: markup and JS agree on the same honest message.
    assert '<p id="open-empty" class="open-hint" hidden>no facts</p>' in SHELL
    assert 'emptyEl.textContent = "no facts";' in SHELL
    assert "no open facts" not in SHELL
    # The two fetch-error strings and the summary cross-reference.
    assert SHELL.count('"could not load facts"') == 2
    assert "could not load open facts" not in SHELL
    assert "the Facts tab</span>" in SHELL, (
        "the summary pane hint must point at the renamed tab"
    )
    assert "the Open facts tab</span>" not in SHELL
    # Unchanged: route, DOM ids and internal vocabulary.
    assert 'href="?tab=open"' in SHELL
    assert 'id="tab-open"' in SHELL
    assert 'id="open-count"' in SHELL
    assert 'id="open-empty"' in SHELL
    assert 'id="open-facts-pane"' in SHELL
    assert 'id="open-rows"' in SHELL
    assert 'id="open-notes"' in SHELL
    assert 'var KNOWN_TABS = ["people", "open", ' \
        '"documents", "relationships", "candidates", "summary", "discovery"];' in SHELL
    assert "var OPEN_ROW_STATES" in SHELL
    assert "function openRowState(row)" in SHELL
    assert '"badge badge-judged"' in SHELL


def test_open_filter_dom_has_expected_container_ids():
    """The filter's DOM contract: the name box, the chip row and the
    shown-hint span all exist in the pane markup."""
    assert 'id="open-search"' in SHELL
    assert 'id="open-chips"' in SHELL
    assert 'id="open-shown"' in SHELL


def _route_get(url: str) -> tuple[int, dict, bytes]:
    """urllib.request stand-in; error statuses still return their body."""
    request = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers.items()), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def _route_json(url: str) -> tuple[int, dict, object]:
    status, headers, body = _route_get(url)
    return status, headers, json.loads(body.decode("utf-8"))


def test_launch_smoke_serves_seeded_open_facts(tmp_path: Path) -> None:
    """A real build_server thread serves /api/open with open verdict + recall
    rows, and the person-page routes remain intact.  The server binds the
    loopback interface only."""
    session = _make_session(tmp_path)
    store = _store_for(session)
    # Seed a fact-kind recall so /api/open contains both verdict and recall rows.
    store.record_recall_fact(
        person_id="P1",
        field="birth_place",
        value="Sarata",
        comment="launch smoke recall",
    )

    httpd = build_server(session.index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="launch-smoke", daemon=True)
    worker.start()
    try:
        # build_server binds 127.0.0.1 only (it accepts no host parameter).
        assert httpd.server_address[0] == "127.0.0.1"

        base = f"http://127.0.0.1:{port}"
        status, headers, payload = _route_json(base + "/api/open")
        assert status == 200
        assert headers["Content-Type"] == "application/json; charset=utf-8"
        rows = payload["rows"]
        assert rows, "expected non-empty open-facts rows"
        assert any(r.get("store") == "verdict" for r in rows), "expected open verdict rows"
        assert any(r.get("store") == "recall" for r in rows), "expected live recall rows"

        status, _, session_payload = _route_json(base + "/api/session")
        assert status == 200
        assert session_payload["subject"]["given"] == "Wilhelm"

        status, _, people_payload = _route_json(base + "/api/people")
        assert status == 200
        assert people_payload["people"], "expected non-empty people list"
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)
