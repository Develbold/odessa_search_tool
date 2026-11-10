"""Cross-cycle E2E test for the "reviewed" marker (M022 S04 T04).

R082 needs a fact identity that survives a re-run's shifted person/fact
ids.  This test proves the whole feature end-to-end: a fact adjudicated
in cycle 1 (one set of person ids) is marked "reviewed" in cycle 2 (the
same semantic facts, shifted ids), because the reviewer's name+field+value
stable key survives the shift where the fact_id does not.

Offline and hermetic: two synthetic exports are built by the real
``export_review`` over a synthetic PersonGraph (INV-05 -- synthetic-pool
names only), the shared sidecar is seeded via ``VerdictStore`` with an
explicit ``stable_key`` per record (the exact key a prior cycle would have
persisted at write time), and the cycle-2 ``ReviewSession`` is asserted
across all three payloads (open facts, relationships, timeline).

The id shift is produced the honest way: cycle 2 adds a different
discovery-order leading person (Gustav Schmidt), so Wilhelm moves from
P1 to P2, Anna from P2 to P3 and Jakob from P3 to P4 -- every fact_id
changes, but every name+field+value the reviewer already saw is stable.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from odessa_tool import review_verdicts
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_explorer import ReviewSession
from odessa_tool.review_export import export_review

VARIANTS = load_variant_table()

URL_FAMILY = "https://example.invalid/docs/family-sheet.txt"
URL_REGISTER = "https://example.invalid/docs/register.txt"

FAMILY_TEXT = (
    "family sheet: Wilhelm Gruneberg b. 1891 Sarata, wife Anna Gruneberg\n"
    "child row: Jakob Brauer\n"
    "married 1920 at Sarata\n"
)
REGISTER_TEXT = "register rows: GRUNEBERG, Wilhelm -- father: JAKOB BRAUER\n"


def _build_graph(*, shift_ids: bool = False, birth_place: str = "Sarata") -> PersonGraph:
    """A synthetic graph: Wilhelm (subject), Anna (wife), Jakob (father), an
    optional leading person to shift every later id by one, a parent-child
    edge, a spouse edge and a recorded marriage with two fields.

    ``shift_ids=True`` inserts Gustav Schmidt first so Wilhelm becomes P2
    instead of P1 -- the cross-cycle id shift under test.  ``birth_place``
    lets cycle 2 re-export the same person with a changed fact value.
    """
    g = PersonGraph()
    if shift_ids:
        # A different discovery-order leading person: every later id shifts
        # by one, proving the marker keys on name+field+value, not the id.
        g.get_or_create_person("Gustav", "Schmidt", VARIANTS, 0)
    wilhelm = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    anna = g.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
    jakob = g.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)

    g.merge_person_attrs(
        wilhelm.id,
        birth_year="1891",
        birth_place=birth_place,
        fact_sources={
            "birth_year": FactSource(URL_FAMILY, "b. 1891"),
            "birth_place": FactSource(URL_FAMILY, "b. 1891 Sarata"),
        },
    )
    g.merge_person_attrs(
        anna.id,
        sex="F",
        fact_sources={"sex": FactSource(URL_FAMILY, "wife: Anna Gruneberg")},
    )
    g.merge_person_attrs(
        jakob.id,
        death_year="1972",
        notes=["Same-named person whose document never linked back to the subject -- verify separately."],
    )

    g.add_relationship(
        Relationship(
            type="parent-child",
            person_a=wilhelm.id,
            person_b=jakob.id,
            confidence=0.9,
            evidence=Evidence(
                document_url=URL_REGISTER,
                search_name="Wilhelm Gruneberg",
                category="Family Histories",
                snippet_text="father: Jakob Brauer",
                pattern_name="father_row",
            ),
        )
    )
    g.add_relationship(
        Relationship(
            type="spouse",
            person_a=wilhelm.id,
            person_b=anna.id,
            confidence=0.8,
            evidence=Evidence(
                document_url=URL_FAMILY,
                search_name="Wilhelm Gruneberg",
                category="",
                snippet_text="",
                pattern_name="spouse_row",
            ),
        )
    )
    g.record_marriage(
        wilhelm.id,
        anna.id,
        "1920",
        "Sarata",
        fact_sources={
            "marriage_year": FactSource(URL_FAMILY, "married 1920"),
            "marriage_place": FactSource(URL_FAMILY, "at Sarata"),
        },
    )

    g.set_generation_root(wilhelm.id)
    return g


def _make_export(root: Path, graph: PersonGraph) -> Path:
    """Write one review export into ``root`` under a fixed index name, so
    both cycles resolve ``store_path_for_index`` to the same shared sidecar
    (the index filename is what names the sidecar)."""
    index_path = root / "gruneWoltdamm_review.json"
    documents_dir = root / "gruneWoltdamm_review_documents"
    export_review(
        graph,
        {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        {},
        index_path,
        documents_dir,
        subject_given="Wilhelm",
        subject_surname="Gruneberg",
        review_graphs_dir=None,
        linked_ids=None,
    )
    return index_path


# ---------------------------------------------------------------------------
# The cross-cycle scenario, end to end.
# ---------------------------------------------------------------------------


def test_reviewed_marker_survives_shifted_ids(tmp_path: Path) -> None:
    # --- Cycle 1: Wilhelm is P1, Anna P2, Jakob P3. ----------------------
    root = tmp_path / "export"
    root.mkdir()
    index1 = _make_export(root, _build_graph(shift_ids=False, birth_place="Sarata"))
    session1 = ReviewSession.load(index1)
    assert session1.people_by_id["P1"]["primary_given"] == "Wilhelm"
    assert session1.people_by_id["P3"]["primary_given"] == "Jakob"

    store1 = review_verdicts.VerdictStore.for_index(index1)

    # Seed the prior cycle's adjudications.  Each record carries the explicit
    # stable_key the write path (T02) would have persisted in cycle 1, keyed on
    # name+field+value so it survives the id shift.  fact_ids use a "prior/"
    # prefix so they can never collide with a cycle-2 fact_id.
    birth_year_rec = store1.record(
        fact_id="prior/P1/birth_year",
        verdict="correct",
        comment="confirmed by reviewer",
        person_id="P1",
        fact_kind="person",
        stable_key=review_verdicts.stable_fact_key("Wilhelm Gruneberg", "birth_year", "1891"),
    )
    birth_place_rec = store1.record(
        fact_id="prior/P1/birth_place",
        verdict="correct",
        comment="birth place confirmed",
        person_id="P1",
        fact_kind="person",
        stable_key=review_verdicts.stable_fact_key("Wilhelm Gruneberg", "birth_place", "Sarata"),
    )
    rel_rec = store1.record(
        fact_id="prior/rel/parent-child",
        verdict="correct",
        comment="father link confirmed",
        person_id="P1",
        fact_kind="relationship",
        # case/whitespace variant of the pair name: stable_fact_key normalizes
        # it to the same key the read path computes.
        stable_key=review_verdicts.stable_fact_key(
            "  JAKOB   BRAUER / WILHELM GRUNEBERG ", "parent-child", ""
        ),
    )
    mar_rec = store1.record(
        fact_id="prior/marriage/year",
        verdict="incorrect",
        comment="year wrong",
        person_id="P1",
        fact_kind="marriage",
        stable_key=review_verdicts.stable_fact_key(
            "Anna Gruneberg / Wilhelm Gruneberg", "marriage_year", "1920"
        ),
    )
    prior_recall = store1.record_recall_fact(
        person_id="P3",  # Jakob in cycle 1
        field="death_year",
        value="1972",
        comment="prior recall tip",
        stable_key=review_verdicts.stable_fact_key("Jakob Brauer", "death_year", "1972"),
    )
    assert prior_recall["verdict"] == "missing"

    # --- Cycle 2: shifted ids (Wilhelm P2, Anna P3, Jakob P4), value change.
    # The same index filename in the same dir resolves to the SAME sidecar.
    index2 = _make_export(root, _build_graph(shift_ids=True, birth_place="Arcis"))
    session2 = ReviewSession.load(index2)
    assert session2.people_by_id["P2"]["primary_given"] == "Wilhelm"
    assert session2.people_by_id["P4"]["primary_given"] == "Jakob"

    # A live recall in cycle 2, re-filed with the SHIFTED person id.  Its
    # name+field+value produces the same stable key as the prior cycle's
    # recall report, so the folded row shows "reviewed" with verdict missing.
    store2 = review_verdicts.VerdictStore.for_index(index2)
    store2.record_recall_fact(
        person_id="P4",  # Jakob in cycle 2
        field="death_year",
        value="1972",
        comment="still checking",
    )

    # --- Open facts payload ---------------------------------------------
    open_payload = session2.open_facts_payload()
    open_rows = open_payload["rows"]

    def _person_row(field: str) -> dict:
        for row in open_rows:
            if row["kind"] == "person" and row.get("field") == field \
                    and row.get("person_name") == "Wilhelm Gruneberg":
                return row
        raise AssertionError(f"no open person row for Wilhelm {field!r}")

    # 1. Matching person fact (birth_year unchanged) shows the prior verdict.
    birth_year_row = _person_row("birth_year")
    assert birth_year_row["reviewed"] == {
        "verdict": "correct",
        "comment": "confirmed by reviewer",
        "recorded_at": birth_year_rec["recorded_at"],
    }

    # 2. The person fact whose VALUE changed does NOT show "reviewed".
    birth_place_row = _person_row("birth_place")
    assert birth_place_row["value"] == "Arcis"
    assert birth_place_row["reviewed"] is None
    # sanity: the unchanged-value key would have matched; the changed value
    # is what breaks the match (the stored key named "Sarata").
    assert birth_place_rec["stable_key"].endswith("|sarata")

    # 5. The recall_fact folded row shows "reviewed" with verdict "missing".
    folded_recall = [
        r for r in open_rows
        if r["kind"] == "recall_fact" and r["person_name"] == "Jakob Brauer"
    ]
    assert len(folded_recall) == 1
    assert folded_recall[0]["reviewed"] == {
        "verdict": "missing",
        "comment": "prior recall tip",
        "recorded_at": prior_recall["recorded_at"],
    }

    # --- Relationships payload ------------------------------------------
    rel_rows = session2.relationships_payload()

    # 3. Relationship row matches via case/whitespace-insensitive pair name.
    parent_child = [r for r in rel_rows if r["kind"] == "parent-child"]
    assert len(parent_child) == 1
    assert parent_child[0]["reviewed"] == {
        "verdict": "correct",
        "comment": "father link confirmed",
        "recorded_at": rel_rec["recorded_at"],
    }

    # 4. Marriage field shows the prior (incorrect) verdict.
    marriage = [r for r in rel_rows if r["kind"] == "marriage"]
    assert len(marriage) == 1
    year_field = [f for f in marriage[0]["fields"] if f["field"] == "marriage_year"]
    assert len(year_field) == 1
    assert year_field[0]["reviewed"] == {
        "verdict": "incorrect",
        "comment": "year wrong",
        "recorded_at": mar_rec["recorded_at"],
    }

    # --- Timeline payload -----------------------------------------------
    timeline = session2.timeline_payload()

    wilhelm = [p for p in timeline["people"] if p["name"] == "Wilhelm Gruneberg"]
    assert len(wilhelm) == 1
    timeline_birth_year = [f for f in wilhelm[0]["facts"] if f["field"] == "birth_year"]
    assert len(timeline_birth_year) == 1
    assert timeline_birth_year[0]["reviewed"] == {
        "verdict": "correct",
        "comment": "confirmed by reviewer",
        "recorded_at": birth_year_rec["recorded_at"],
    }
    timeline_birth_place = [f for f in wilhelm[0]["facts"] if f["field"] == "birth_place"]
    assert len(timeline_birth_place) == 1
    assert timeline_birth_place[0]["reviewed"] is None

    timeline_pc = [r for r in timeline["relationships"] if r["type"] == "parent-child"]
    assert len(timeline_pc) == 1
    assert timeline_pc[0]["reviewed"] == {
        "verdict": "correct",
        "comment": "father link confirmed",
        "recorded_at": rel_rec["recorded_at"],
    }


# ---------------------------------------------------------------------------
# Fail-closed effective-verdict view (M048 S01 T01).
# ---------------------------------------------------------------------------


def _serve(index_path: Path):
    """Context manager for the real explorer over loopback HTTP."""
    import contextlib
    import threading
    import types

    from odessa_tool.review_explorer import build_server

    @contextlib.contextmanager
    def _ctx():
        httpd = build_server(index_path, 0)
        port = httpd.server_address[1]
        worker = threading.Thread(
            target=httpd.serve_forever, name="cross-cycle-explorer", daemon=True
        )
        worker.start()
        try:
            yield types.SimpleNamespace(base=f"http://127.0.0.1:{port}", port=port)
        finally:
            httpd.shutdown()
            httpd.server_close()
            worker.join(timeout=5)

    return _ctx()


def _seed_fail_closed_store(index_path: Path) -> tuple[dict, dict, dict]:
    """Seed one cycle's sidecar with the three identity shapes the
    effective-verdict view must distinguish: a matching key, a keyless
    legacy record, and a record whose fact_id now names different content.
    """
    store = review_verdicts.VerdictStore.for_index(index_path)
    matching = store.record(
        fact_id="P1/birth_year",
        verdict="correct",
        comment="still the same fact",
        person_id="P1",
        fact_kind="person",
        stable_key=review_verdicts.stable_fact_key(
            "Wilhelm Gruneberg", "birth_year", "1891"
        ),
    )
    keyless = store.record(
        fact_id="P1/birth_place",
        verdict="incorrect",
        comment="legacy record with no key",
        person_id="P1",
        fact_kind="person",
    )
    drifted = store.record(
        fact_id="P2/sex",  # names Anna's sex fact now
        verdict="incorrect",
        comment="judgment of some earlier cycle's fact",
        person_id="P2",
        fact_kind="person",
        # A key for content this index's P2/sex does not hold (Anna is "F").
        stable_key=review_verdicts.stable_fact_key("Gustav Schmidt", "sex", "M"),
    )
    return matching, keyless, drifted


def test_effective_verdict_view_refuses_recycled_fact_id(tmp_path: Path) -> None:
    root = tmp_path / "export"
    root.mkdir()
    index = _make_export(root, _build_graph())
    session = ReviewSession.load(index)
    matching, keyless, drifted = _seed_fail_closed_store(index)

    # The fact join is computed once per session (the index is immutable).
    assert session.fact_map() is session.fact_map()

    # The effective view keeps only the records whose key still agrees.
    effective = session.resolved_fact_verdicts()
    assert effective["P1/birth_year"] == matching
    assert effective["P1/birth_place"] == keyless
    assert "P2/sex" not in effective

    # Exactly the refused record is reported, nothing else.
    assert session.drifted_verdicts() == {"P2/sex": drifted}

    # -- Person payload: the fact survives, with no judgment attached. --
    person = session.person_payload("P2")
    sex_facts = [f for f in person["facts"] if f["field"] == "sex"]
    assert len(sex_facts) == 1
    assert "verdict" not in sex_facts[0]

    # -- Timeline: the recycled id never carries the old judgment. ------
    timeline = session.timeline_payload()
    wilhelm = [p for p in timeline["people"] if p["name"] == "Wilhelm Gruneberg"]
    assert len(wilhelm) == 1
    wilhelm_facts = {f["field"]: f for f in wilhelm[0]["facts"]}
    assert wilhelm_facts["birth_year"]["verdict"] == matching
    assert wilhelm_facts["birth_place"]["verdict"] == keyless

    anna = [p for p in timeline["people"] if p["name"] == "Anna Gruneberg"]
    assert len(anna) == 1
    anna_sex = {f["field"]: f for f in anna[0]["facts"]}["sex"]
    assert anna_sex["verdict"] is None

    # -- Relationships: nothing drifted lands there either. -------------
    rel_rows = session.relationships_payload()
    marriage = [r for r in rel_rows if r["kind"] == "marriage"]
    assert len(marriage) == 1
    for field in marriage[0]["fields"]:
        assert field["verdict"] is None

    # -- Open facts: the refused fact is visible as still open. ---------
    open_payload = session.open_facts_payload()
    sex_rows = [
        row for row in open_payload["rows"]
        if row.get("kind") == "person" and row.get("fact_id") == "P2/sex"
    ]
    assert len(sex_rows) == 1
    assert sex_rows[0]["judged"] is False
    # The fact is not silently judged by the drifted record anywhere.
    assert all(
        row.get("verdict") != drifted.get("verdict")
        for row in open_payload["rows"]
        if row.get("fact_id") == "P2/sex"
    )

    # The drift is surfaced once, with the right count, so it is never
    # dropped silently (INV-03: reject the verdict, never the fact).
    drift_notes = [
        note for note in open_payload["notes"]
        if note.get("code") == "drifted_verdict_records"
    ]
    assert len(drift_notes) == 1
    assert "1 verdict records" in drift_notes[0]["message"]
    assert list(session.drifted_verdicts()) == ["P2/sex"]

    # -- Verdict summary: the drifted polarity is not counted. ----------
    summary = session.verdict_summary_payload()
    assert summary["kinds"]["person"]["correct"] == 1  # matching only
    assert summary["kinds"]["person"]["incorrect"] == 1  # keyless legacy only

    # -- GET /api/verdicts: the route applies the same effective view. --
    import json
    import urllib.request

    with _serve(index) as served:
        with urllib.request.urlopen(served.base + "/api/verdicts", timeout=10) as response:
            served_view = json.loads(response.read().decode("utf-8"))
    assert served_view["P1/birth_year"]["stable_key"] == matching["stable_key"]
    assert served_view["P1/birth_place"]["verdict"] == "incorrect"
    assert "P2/sex" not in served_view
