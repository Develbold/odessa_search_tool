"""M056/S04: the two-order continuity proof, through the real surfaces.

M056's promise is that a re-crawl in a different traversal order (or under a
different ``--strategy``) keeps the same *person* and *fact* identity, so a
reviewer's verdicts reattach and their durable links keep resolving.  This
module proves that promise end to end rather than on a synthetic export:

1. two real ``cli.main`` crawl runs (transport stubbed at the same three
   seams ``tests/test_cross_strategy_stable_ids.py`` stubs) over one
   synthetic corpus -- crawl A under ``--strategy direct-first``, crawl B
   under ``--strategy bfs`` -- into the SAME ``--output-dir``, so B
   overwrites the review index in place;
2. verdicts filed on crawl A's person facts through
   ``VerdictStore.for_index(...).record`` carrying ``stable_key`` and
   ``stable_fact_id`` exactly as the explorer's POST route persists them,
   with crawl A's fact ids and fact map captured before B overwrote them;
3. the explorer (``ReviewSession.load`` + ``build_server``) re-opens crawl B
   and the verdicts reattach to B's fact ids, the stable-person URLs
   resolve, and a same-name residual duplicate still disambiguates;
4. a third real crawl into the same directory restates one fact: the crawl
   overwrites the index and is APPEND-ONLY on the verdict sidecar (M066:
   the export hook re-anchors the attachable judgments by appending; the
   original bytes are an untouched prefix and nothing is ever rewritten),
   and the verdict filed on the old content is never silently reattached --
   it stays visibly drifted/stale and clearable through the explorer's
   DELETE route.

INV-05: every name is from SYNTHETIC_POOL.  The synthetic Karl-family sheet
reveals Sophie/Gustav, which is what makes direct-first and bfs mint
different ``P<n>`` handles for the same people (MEM625).

Offline: only ``crawl.discover_form`` / ``crawl.search_all_categories`` /
``crawl.fetch_document`` are stubbed.  The orchestrator, extraction, graph,
stable-id accessors, review export, verdict store, session resolution and
the loopback HTTP explorer are all real code.
"""

from __future__ import annotations

import json
import shutil
import threading
import types
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

from odessa_tool import cli, crawl, review_explorer, review_verdicts
from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource, SearchHit
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_explorer import ReviewSession, build_server
from odessa_tool.review_export import export_review
from odessa_tool.review_verdicts import VerdictStore, store_path_for_index

# ---------------------------------------------------------------------------
# Synthetic fixture family (all names from SYNTHETIC_POOL -- INV-05).
# Copied in shape from tests/test_cross_strategy_stable_ids.py: the Karl
# family sheet reveals Sophie/Gustav, so the two strategies genuinely
# renumber P<n> handles for the same people.
# ---------------------------------------------------------------------------

_URL_NUCLEAR = "https://example.invalid/otto_nuclear.txt"
_URL_PARENTS = "https://example.invalid/otto_parents.txt"
_URL_GRANDPARENTS = "https://example.invalid/Sterbweiderich_grandparents.txt"
_URL_KARL = "https://example.invalid/karl_family.txt"

_TEXT_NUCLEAR = (
    "husband:   Brenner        Otto             1 Jan 1890 Arzis\n"
    "wife:      Weber          Anna             1 Jan 1892 Arzis\n"
    "children:                 Karl             1 Jan 1920 Arzis\n"
    "children:                 Emma             1 Jan 1922 Arzis\n"
)

_TEXT_PARENTS = (
    "husband:   Brenner        Sterbweiderich        1 Jan 1860 Arzis\n"
    "wife:      Keller         Marta            1 Jan 1862 Arzis\n"
    "children:                 Otto             1 Jan 1890 Arzis\n"
    "children:                 August           1 Jan 1893 Arzis\n"
)

_TEXT_GRANDPARENTS = (
    "husband:   Brenner        Wilhelm          1 Jan 1835 Arzis\n"
    "wife:      Fischer        Martha           1 Jan 1837 Arzis\n"
    "children:                 Sterbweiderich        1 Jan 1860 Arzis\n"
)

_TEXT_KARL = (
    "husband:   Brenner        Karl             1 Jan 1920 Arzis\n"
    "wife:      Vogt           Sophie           1 Jan 1922 Arzis\n"
    "children:                 Gustav           1 Jan 1945 Arzis\n"
)

_DOCS = {
    _URL_NUCLEAR: _TEXT_NUCLEAR,
    _URL_PARENTS: _TEXT_PARENTS,
    _URL_GRANDPARENTS: _TEXT_GRANDPARENTS,
    _URL_KARL: _TEXT_KARL,
}

_HITS = {
    ("Otto", "Brenner"): [
        SearchHit(document_url=_URL_NUCLEAR, snippet=_TEXT_NUCLEAR),
        SearchHit(document_url=_URL_PARENTS, snippet=_TEXT_PARENTS),
    ],
    ("Sterbweiderich", "Brenner"): [
        SearchHit(document_url=_URL_GRANDPARENTS, snippet=_TEXT_GRANDPARENTS),
    ],
    ("Karl", "Brenner"): [
        SearchHit(document_url=_URL_KARL, snippet=_TEXT_KARL),
    ],
}

_INDEX_NAME = "Brenner_Otto_review.json"
_SUBJECT = "Otto Brenner"


# ---------------------------------------------------------------------------
# Real CLI crawl with only the transport seams stubbed
# ---------------------------------------------------------------------------


def _run_cli_crawl(
    monkeypatch: pytest.MonkeyPatch,
    out_dir: Path,
    strategy: str,
    *,
    docs: dict[str, str] | None = None,
) -> Path:
    """Run one real ``cli.main`` review-only crawl; return its index path.

    ``docs`` overrides single document texts, which drives the restated-fact
    case below without mutating module-level fixture state.
    """
    documents = _DOCS if docs is None else docs

    def fake_discover_form(session, logger):
        return {}

    def fake_search_all_categories(
        session, form_config, given, surname, logger, village_filter, max_hits, state=None
    ):
        return _HITS.get((given, surname), [])

    def fake_fetch_document(session, url, logger):
        return documents.get(url, "")

    monkeypatch.setattr(crawl, "discover_form", fake_discover_form)
    monkeypatch.setattr(crawl, "search_all_categories", fake_search_all_categories)
    monkeypatch.setattr(crawl, "fetch_document", fake_fetch_document)

    out_dir.mkdir(parents=True, exist_ok=True)
    exit_code = cli.main([
        "--given", "Otto", "--surname", "Brenner",
        "--contact", "test@example.invalid",
        "--output-dir", str(out_dir),
        "--strategy", strategy,
        "--max-tree-search-depth", "2",
        "--max-generations", "5",
        "--max-requests", "500",
        "--review-only",
        "--no-cache",
        "--cache-dir", str(out_dir / "cache"),
        "--yes",
    ])
    assert exit_code == 0, f"crawl {strategy!r} did not exit 0"
    index_path = out_dir / _INDEX_NAME
    assert index_path.is_file(), f"crawl {strategy!r} wrote no review index"
    return index_path


# ---------------------------------------------------------------------------
# Small readers over one review index / session
# ---------------------------------------------------------------------------


def _person_stable_ids(index: dict) -> dict[str, str]:
    """``stable_id -> P<n>`` for every person entry in one review index."""
    return {
        person["stable_id"]: person["id"]
        for person in index["people"]
        if isinstance(person.get("stable_id"), str) and person["stable_id"]
    }


def _person_names_by_stable(index: dict) -> dict[str, tuple[str, str]]:
    return {
        person["stable_id"]: (
            person.get("primary_given") or "",
            person.get("primary_surname") or "",
        )
        for person in index["people"]
        if isinstance(person.get("stable_id"), str) and person["stable_id"]
    }


def _person_fact_ids_by_stable(session: ReviewSession) -> dict[str, str]:
    """``stable_fact_id -> fact_id`` for every person fact in one session."""
    out: dict[str, str] = {}
    for fact_id, info in session.fact_map().items():
        if info.get("kind") != "person":
            continue
        stable_fact_id = review_verdicts.stable_fact_id_for_fact(info)
        if stable_fact_id:
            out[stable_fact_id] = fact_id
    return out


def _get_json(url: str) -> tuple[int, dict]:
    request = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _delete_json(url: str) -> tuple[int, dict]:
    request = urllib.request.Request(url, method="DELETE")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _note_codes(payload: dict) -> list[str]:
    return [note.get("code") for note in payload.get("notes", [])]


def _row_by_fact_id(rows: list[dict], fact_id: str) -> dict | None:
    for row in rows:
        if row.get("fact_id") == fact_id:
            return row
    return None


# ---------------------------------------------------------------------------
# The two-order rig: real crawl A, filed verdicts, real re-crawl B, explorer
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def rig(tmp_path_factory) -> types.SimpleNamespace:
    """Crawl A (direct-first), file verdicts, re-crawl B (bfs), serve B.

    The same ``--output-dir`` is reused, so B overwrites the review index
    while the verdict sidecar (keyed on the index filename) survives.
    Crawl A's index bytes and fact map are captured in memory before B runs
    so the renumber proof compares the two real orders.
    """
    mp = pytest.MonkeyPatch()
    root = tmp_path_factory.mktemp("two_order_continuity")
    httpd = None
    try:
        index_path = _run_cli_crawl(mp, root, "direct-first")
        index_a_bytes = index_path.read_bytes()
        index_a = json.loads(index_a_bytes)
        session_a = ReviewSession.load(index_path)
        map_a_by_stable = _person_fact_ids_by_stable(session_a)

        index_path_b = _run_cli_crawl(mp, root, "bfs")
        assert index_path_b == index_path
        index_b_bytes = index_path.read_bytes()
        assert index_b_bytes != index_a_bytes, (
            "the second crawl must rewrite the review index in place; "
            "if the bytes are identical the two orders did not diverge"
        )
        index_b = json.loads(index_b_bytes)
        session_b = ReviewSession.load(index_path)
        map_b_by_stable = _person_fact_ids_by_stable(session_b)
        map_a = session_a.fact_map()

        # -- choose the two facts whose P<n> handle moved with the order ----
        otto_person_id = next(
            person["id"] for person in index_a["people"]
            if person.get("primary_given") == "Otto"
            and person.get("primary_surname") == "Brenner"
        )
        otto_stable_id = next(
            stable_id for stable_id, person_id in _person_stable_ids(index_a).items()
            if person_id == otto_person_id
        )
        otto_birth_sid = f"{otto_stable_id}/birth_year"

        moved: list[tuple[str, str, str]] = []
        used_people: set[str] = set()
        for stable_fact_id in sorted(map_a_by_stable):
            if stable_fact_id == otto_birth_sid:
                continue
            fact_id_a = map_a_by_stable[stable_fact_id]
            fact_id_b = map_b_by_stable.get(stable_fact_id)
            if fact_id_b is None or fact_id_a == fact_id_b:
                continue
            info = map_a[fact_id_a]
            if info["person_id"] in used_people or info["person_id"] == otto_person_id:
                continue
            used_people.add(info["person_id"])
            moved.append((stable_fact_id, fact_id_a, fact_id_b))
            if len(moved) == 2:
                break
        assert len(moved) == 2, (
            "the fixture must produce at least two person facts whose P<n> "
            f"handles differ between direct-first and bfs; got {moved!r}"
        )

        # -- file the verdicts exactly as the explorer's POST route does ----
        store = VerdictStore.for_index(index_path)
        recorded: list[dict] = []
        for verdict, (stable_fact_id, fact_id_a, fact_id_b) in zip(
            ("correct", "incorrect"), moved
        ):
            info = map_a[fact_id_a]
            record = store.record(
                fact_id=fact_id_a,
                verdict=verdict,
                comment=f"{verdict} in crawl A ({info['entry'].get('field')})",
                person_id=info["person_id"],
                fact_kind=info["kind"],
                # The two identities the explorer persists at write time
                # (review_explorer's POST /api/verdicts handler).
                stable_key=review_explorer._fact_stable_key(info),
                stable_fact_id=review_verdicts.stable_fact_id_for_fact(info),
            )
            recorded.append({
                "verdict": verdict,
                "stable_fact_id": stable_fact_id,
                "fact_id_a": fact_id_a,
                "fact_id_b": fact_id_b,
                "record": record,
            })

        # The restated-fact candidate: Otto's birth year, which the
        # restated-content crawl below changes from 1890 to 1891.  Filed now
        # on crawl A's fact.
        otto_info = map_a[map_a_by_stable[otto_birth_sid]]
        assert "1890" in str(otto_info["entry"].get("value"))
        otto_record = store.record(
            fact_id=map_a_by_stable[otto_birth_sid],
            verdict="correct",
            comment="birth year confirmed in crawl A",
            person_id=otto_info["person_id"],
            fact_kind=otto_info["kind"],
            stable_key=review_explorer._fact_stable_key(otto_info),
            stable_fact_id=review_verdicts.stable_fact_id_for_fact(otto_info),
        )

        # B was loaded before the records were appended: reload so the
        # session's verdict view is the fresh post-filing one.
        session_b = ReviewSession.load(index_path)
        assert session_b.verdicts is not None

        httpd = build_server(index_path, 0)
        port = httpd.server_address[1]
        worker = threading.Thread(
            target=httpd.serve_forever, name="two-order-continuity", daemon=True
        )
        worker.start()

        yield types.SimpleNamespace(
            index_path=index_path,
            index_a=index_a,
            index_a_bytes=index_a_bytes,
            index_b=index_b,
            session_b=session_b,
            recorded=recorded,
            otto_record=otto_record,
            base=f"http://127.0.0.1:{port}",
        )
    finally:
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        mp.undo()


# ---------------------------------------------------------------------------
# 1. The contrast the demo rests on: P<n> renumbers, stable ids do not
# ---------------------------------------------------------------------------


def test_p_handles_renumber_while_every_stable_id_is_unchanged(rig):
    handles_a = _person_stable_ids(rig.index_a)
    handles_b = _person_stable_ids(rig.index_b)

    assert len(handles_a) >= 10, f"fixture too sparse: {len(handles_a)} people"
    assert set(handles_a) == set(handles_b), (
        "the two crawl orders must search the same people for this fixture; "
        f"direct-first only: {set(handles_a) - set(handles_b)}, "
        f"bfs only: {set(handles_b) - set(handles_a)}"
    )
    # Same stable id -> same person's name in both orders.
    assert _person_names_by_stable(rig.index_a) == _person_names_by_stable(rig.index_b)

    moved = {
        stable_id: (handles_a[stable_id], handles_b[stable_id])
        for stable_id in handles_a
        if handles_a[stable_id] != handles_b[stable_id]
    }
    assert len(moved) >= 2, (
        "the fixture no longer exercises P<n> renumbering; the two-order "
        f"proof needs the orders to mint different handles (moved: {moved!r})"
    )


# ---------------------------------------------------------------------------
# 2. Verdicts reattach to the second crawl's fact ids
# ---------------------------------------------------------------------------


def test_verdicts_reattach_to_the_second_crawls_fact_ids(rig):
    resolved = rig.session_b.resolved_fact_verdicts()
    expected_targets = {entry["fact_id_b"] for entry in rig.recorded}
    expected_targets.add(rig.otto_record["fact_id"])

    assert set(resolved) == expected_targets, (
        "every filed verdict must be re-keyed onto exactly one current fact; "
        f"got {sorted(resolved)!r}, expected {sorted(expected_targets)!r}"
    )
    for entry in rig.recorded:
        effective = resolved[entry["fact_id_b"]]
        assert effective["verdict"] == entry["verdict"]
        assert effective["comment"] == entry["record"]["comment"]
        assert effective["stable_fact_id"] == entry["stable_fact_id"]


def test_reattached_verdicts_names_the_stale_source_ids(rig):
    reattached = rig.session_b.reattached_verdicts()
    expected = {
        entry["fact_id_a"]
        for entry in rig.recorded
        if entry["fact_id_a"] != entry["fact_id_b"]
    }
    assert expected, "no chosen fact renumbered; the reattachment claim is untested"
    assert set(reattached) == expected
    for entry in rig.recorded:
        if entry["fact_id_a"] in reattached:
            assert reattached[entry["fact_id_a"]]["stable_fact_id"] == entry["stable_fact_id"]
            assert reattached[entry["fact_id_a"]]["verdict"] == entry["verdict"]


def test_open_facts_payload_reports_reattachment_without_orphan_rows(rig):
    payload = rig.session_b.open_facts_payload()
    codes = _note_codes(payload)
    assert codes.count("reattached_verdict_records") == 1
    rows = payload["rows"]

    for entry in rig.recorded:
        target = _row_by_fact_id(rows, entry["fact_id_b"])
        assert target is not None, f"no row for reattached fact {entry['fact_id_b']!r}"
        assert target["judged"] is True
        assert target["verdict"] == entry["verdict"]

        # The stale source id either names a different current fact (an
        # ordinary open row) or no fact at all (no row) -- never an orphan
        # row still wearing the old handle's label.
        orphan = _row_by_fact_id(rows, entry["fact_id_a"])
        if orphan is not None:
            assert orphan["stale"] is False
            assert orphan["fact_id"] in rig.session_b.fact_map()
        assert entry["fact_id_a"] not in rig.session_b.drifted_verdicts()


# ---------------------------------------------------------------------------
# 3. Stable-person URLs: unique resolves, P<n> stays the unchanged alias
# ---------------------------------------------------------------------------


def test_unique_stable_person_url_resolves_the_second_crawl(rig):
    by_stable = rig.session_b.people_by_stable_id
    unique_stable = next(
        stable_id
        for stable_id, person_ids in by_stable.items()
        if len(person_ids) == 1 and person_ids[0] in rig.session_b.people_by_id
    )
    person_id = by_stable[unique_stable][0]

    status, payload = _get_json(f"{rig.base}/api/people/stable/{unique_stable}")
    assert status == 200
    assert payload["id"] == person_id
    assert payload["stable_id"] == unique_stable
    assert "ambiguous" not in payload
    for key in ("family", "marriages", "graph"):
        assert key in payload

    # The durable digest resolves while the in-run P<n> handle stays the
    # unchanged alias for the same person.
    status, alias = _get_json(f"{rig.base}/api/people/{person_id}")
    assert status == 200
    assert alias["id"] == person_id
    assert alias["stable_id"] == unique_stable


def test_stable_person_url_404s_on_an_unknown_digest(rig):
    status, payload = _get_json(f"{rig.base}/api/people/stable/{'f' * 40}")
    assert status == 404
    assert "stable id" in payload["error"]


# ---------------------------------------------------------------------------
# 4. A residual same-name duplicate stays a disambiguation list
# ---------------------------------------------------------------------------


_VARIANTS = load_variant_table()


def _build_colliding_graph() -> tuple[PersonGraph, dict[str, str]]:
    """One unique person plus two same-named people with no vital data.

    The pair is kept as two nodes by distinct crawl-time identity suffixes
    (INV-02 never merges across a stated difference) but neither exports any
    birth/death data, so they share one ``stable_id`` -- the residual
    duplicate ``odessa_tool/person_identity.py`` documents.  Because the
    stable id is a pure function of exported content, the collision is
    reproduced by every re-export of the same corpus.
    """
    graph = PersonGraph()
    unique = graph.get_or_create_person("Wilhelm", "Gruneberg", _VARIANTS, 0)
    graph.merge_person_attrs(
        unique.id,
        birth_year="1891",
        birth_place="Sarata",
        fact_sources={"birth_year": FactSource("https://example.invalid/family.txt", "b. 1891 Sarata")},
    )
    first = graph.get_or_create_person("Adam", "Kessler", _VARIANTS, 0, identity_suffix="1900")
    second = graph.get_or_create_person("Adam", "Kessler", _VARIANTS, 0, identity_suffix="1901")
    graph.set_generation_root(unique.id)
    return graph, {"unique": unique.id, "colliding": [first.id, second.id]}


def _export_colliding(root: Path) -> Path:
    """Export the colliding graph once into ``root``; return the index path.

    Called twice by the test to model the second crawl's export: the second
    write overwrites the index in place.
    """
    index_path = root / "Kessler_Adam_review.json"
    documents_dir = root / "Kessler_Adam_review_documents"
    graph, _ids = _build_colliding_graph()
    export_review(
        graph,
        {"https://example.invalid/family.txt": "family sheet: Wilhelm Gruneberg b. 1891 Sarata\n"},
        {},
        index_path,
        documents_dir,
        subject_given="Adam",
        subject_surname="Kessler",
        review_graphs_dir=None,
        linked_ids=None,
    )
    return index_path


def _stable_to_handles(index_path: Path) -> dict[str, list[str]]:
    index = json.loads(index_path.read_text(encoding="utf-8"))
    by_stable: dict[str, list[str]] = {}
    for person in index["people"]:
        by_stable.setdefault(person["stable_id"], []).append(person["id"])
    return by_stable


def test_colliding_stable_person_url_lists_both_handles_and_never_auto_picks(tmp_path):
    index_path = _export_colliding(tmp_path)
    first = _stable_to_handles(index_path)
    # A second export (the re-crawl's write) reproduces the same collision:
    # the stable id is a pure function of exported content, not of order.
    _export_colliding(tmp_path)
    by_stable = _stable_to_handles(index_path)
    assert by_stable == first

    colliding_stable = next(sid for sid, ids in by_stable.items() if len(ids) == 2)
    expected_handles = sorted(by_stable[colliding_stable], key=lambda pid: int(pid[1:]))

    httpd = build_server(index_path, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="collision", daemon=True)
    worker.start()
    try:
        status, payload = _get_json(
            f"http://127.0.0.1:{port}/api/people/stable/{colliding_stable}"
        )
        assert status == 200
        assert payload["stable_id"] == colliding_stable
        assert payload["ambiguous"] is True
        assert [entry["id"] for entry in payload["people"]] == expected_handles
        for entry in payload["people"]:
            assert entry["name"] == "Adam Kessler"
        # Never an auto-pick: the collision shape is not a person payload.
        assert "primary_given" not in payload
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)


# ---------------------------------------------------------------------------
# 5. A restated fact leaves its verdict visibly stale/drifted and clearable
# ---------------------------------------------------------------------------


def test_restated_fact_keeps_its_verdict_unmatched_and_clearable(rig, tmp_path):
    """Re-crawl the same corpus with Otto's birth year restated.

    The crawl overwrites the index and is append-only on the sidecar: M066's
    export hook re-anchors the judgments whose content identity still names
    a fact by APPENDING new lines, so the original bytes are an exact
    prefix and no existing line is ever rewritten or deleted.  The verdict
    filed on the old birth year must not silently reattach to the restated
    fact: it stays visible as a drifted/stale row and can be cleared through
    the real DELETE route.
    """
    changed_dir = tmp_path / "restated"
    changed_dir.mkdir()
    changed_index = changed_dir / _INDEX_NAME
    changed_index.write_bytes(rig.index_a_bytes)
    sidecar = store_path_for_index(changed_index)
    shutil.copyfile(store_path_for_index(rig.index_path), sidecar)
    sidecar_before = sidecar.read_bytes()
    assert sidecar_before, "the verdict sidecar must exist before the re-crawl"

    changed_docs = dict(_DOCS)
    changed_docs[_URL_NUCLEAR] = _TEXT_NUCLEAR.replace(
        "Otto             1 Jan 1890", "Otto             1 Jan 1891"
    )
    changed_docs[_URL_PARENTS] = _TEXT_PARENTS.replace(
        "Otto             1 Jan 1890", "Otto             1 Jan 1891"
    )

    mp = pytest.MonkeyPatch()
    try:
        _run_cli_crawl(mp, changed_dir, "bfs", docs=changed_docs)
    finally:
        mp.undo()

    # The index was overwritten; the sidecar only ever grew (M066's export
    # hook appends re-anchored judgments, never rewrites a line).
    assert changed_index.read_bytes() != rig.index_a_bytes
    sidecar_after = sidecar.read_bytes()
    assert sidecar_after.startswith(sidecar_before), (
        "the crawl must never rewrite the verdict sidecar: the migration is "
        "append-only, so the pre-crawl bytes stay an exact prefix"
    )

    session = ReviewSession.load(changed_index)
    map_c = session.fact_map()
    otto_birth = next(
        (fact_id, info)
        for fact_id, info in map_c.items()
        if info.get("kind") == "person"
        and info.get("person_name") == _SUBJECT
        and info["entry"].get("field") == "birth_year"
    )
    otto_birth_fact_id, otto_birth_info = otto_birth
    assert "1891" in str(otto_birth_info["entry"].get("value"))

    stored_fact_id = rig.otto_record["fact_id"]
    payload = session.open_facts_payload()
    codes = _note_codes(payload)
    rows = payload["rows"]

    # The verdict never lands on the restated fact ...
    assert otto_birth_fact_id not in session.resolved_fact_verdicts()
    new_row = _row_by_fact_id(rows, otto_birth_fact_id)
    assert new_row is not None
    assert new_row["judged"] is False
    assert new_row["verdict"] is None

    drifted = session.drifted_verdicts()
    stale_row = _row_by_fact_id(rows, stored_fact_id)
    if stored_fact_id in drifted:
        # The id was recycled for different content: refused, note visible.
        assert drifted[stored_fact_id]["verdict"] == "correct"
        assert codes.count("drifted_verdict_records") == 1
    else:
        # The old id is gone: it stays a visible, counted=false stale row.
        assert stale_row is not None, "a gone fact's verdict vanished from the tab"
        assert stale_row["stale"] is True
        assert stale_row["counted"] is False
        assert stale_row["verdict"] == "correct"

    # Clearable through the explorer's real DELETE route, served from the
    # re-crawled index.
    httpd = build_server(changed_index, 0)
    port = httpd.server_address[1]
    worker = threading.Thread(target=httpd.serve_forever, name="restated", daemon=True)
    worker.start()
    try:
        encoded = urllib.parse.quote(stored_fact_id, safe="")
        status, body = _delete_json(
            f"http://127.0.0.1:{port}/api/verdicts/{encoded}"
        )
        assert status == 200
        assert body["verdict"] is None
    finally:
        httpd.shutdown()
        httpd.server_close()
        worker.join(timeout=5)

    cleared = ReviewSession.load(changed_index)
    assert stored_fact_id not in cleared.drifted_verdicts()
    cleared_rows = cleared.open_facts_payload()["rows"]
    cleared_row = _row_by_fact_id(cleared_rows, stored_fact_id)
    assert cleared_row is None or cleared_row["stale"] is False
    # The restated fact is open work again, not silently judged.
    final_row = _row_by_fact_id(cleared_rows, otto_birth_fact_id)
    assert final_row is not None
    assert final_row["judged"] is False
    assert final_row["verdict"] is None
