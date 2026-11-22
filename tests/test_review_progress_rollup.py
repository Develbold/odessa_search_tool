"""M066/S02 T01: the person-level progress rollup.

A person's progress is the rollup of every *fact that touches them* --
person fields, marriage fields and relationship edges alike -- classified
by the one shared bucket helper the kind-view summary also calls (D204,
D203).  These pins hold the touching rule, the done definition, the scope
filter and the once-per-view cache:

- a person whose only open fact is a relationship edge is not done;
- a person is done only when no fact touching them is open or unsure;
- warnings are a debug metric: never judged, never in the denominator;
- the rollup's fact totals equal the summary's judged/unsure/open for the
  same scope (the person view and the kind view cannot disagree);
- the scope filter is the summary's (any endpoint stamped in the scope),
  and the scope's population is the denominator of the people-done count;
- the fixture closure scope reproduces the 16-of-165 people-done shape;
- the payload is computed once per session per scope and recomputed only
  when the verdict view changes.

All fixtures are synthetic (INV-05).
"""

from __future__ import annotations

import json

import pytest

from odessa_tool import review_explorer, review_verdicts
from odessa_tool.review_explorer import ReviewSession


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _build_progress_index() -> dict:
    """A synthetic export whose facts spread across three people.

    P1 and P2 are stamped ``blood-spouse-parents-closure``; P3 is stamped
    only ``full`` yet carries a relationship edge to P1, which is what
    pins the any-endpoint scope rule.  One warning rides P1 and must never
    enter a denominator.  Synthetic names only (INV-05).
    """

    def person(person_id, given, surname, facts, warnings=None, export_types=None):
        return {
            "id": person_id,
            "primary_given": given,
            "primary_surname": surname,
            "given_names": [],
            "surnames": [],
            "facts": [{"fact_id": fid, "field": field} for fid, field in facts],
            "warnings": [
                {"fact_id": fid, "message": text} for fid, text in (warnings or [])
            ],
            **({"export_types": export_types} if export_types is not None else {}),
        }

    return {
        "schema_version": 1,
        "subject": {"given": "Ann", "surname": "Bee"},
        "people": [
            person(
                "P1", "Ann", "Bee",
                [("P1/birth_year", "birth_year"), ("P1/death_year", "death_year")],
                warnings=[("P1/warn1", "odd gap")],
                export_types=["full", "blood-spouse-parents-closure"],
            ),
            person(
                "P2", "Bob", "Cee",
                [("P2/birth_year", "birth_year")],
                export_types=["full", "blood-spouse-parents-closure"],
            ),
            person(
                "P3", "Cid", "Dee",
                [("P3/birth_year", "birth_year")],
                export_types=["full"],
            ),
        ],
        "relationships": [
            {"type": "parent-child", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "fact_id": "rel/P1-P2", "confidence": 0.9,
             "evidence": {"evidence_text": "father: Bob Cee",
                          "document": None, "document_url": None}},
            {"type": "parent-child", "person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P3", "person_b_name": "Cid Dee",
             "fact_id": "rel/P1-P3", "confidence": 0.9,
             "evidence": {"evidence_text": "father: Cid Dee",
                          "document": None, "document_url": None}},
        ],
        "marriages": [
            {"person_a": "P1", "person_a_name": "Ann Bee",
             "person_b": "P2", "person_b_name": "Bob Cee",
             "facts": [{"field": "marriage_year",
                        "fact_id": "mar/P1-P2/year", "value": "1920"}]},
        ],
        "documents": [],
    }


def _progress_session(tmp_path, index=None):
    index = index if index is not None else _build_progress_index()
    index_path = tmp_path / "progress_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    session = ReviewSession(index, index_path, tmp_path)
    session.verdicts = review_verdicts.VerdictStore.for_index(index_path)
    return session


def _judge(session, fact_id, verdict="correct", person_id="P1", fact_kind="person"):
    session.verdicts.record(
        fact_id=fact_id,
        verdict=verdict,
        comment="",
        person_id=person_id,
        fact_kind=fact_kind,
    )


# ---------------------------------------------------------------------------
# The touching rule
# ---------------------------------------------------------------------------


def test_person_total_counts_person_marriage_and_relationship_facts(tmp_path):
    """A person's total is every fact that names them: their own person
    fields, every marriage fact they are an endpoint of, and every
    relationship edge they sit on.  A warning never enters the total
    (D203: warnings are a debug metric, never in the denominator)."""
    session = _progress_session(tmp_path)

    payload = session.person_progress_payload()

    assert payload["scope"] == "all-facts"
    # P1: 2 person facts + 2 relationship edges + 1 marriage fact.
    assert payload["people"]["P1"] == {
        "total": 5, "reviewed": 0, "judged": 0, "unsure": 0, "open": 5,
        "done": False,
    }
    # P2: 1 person fact + the P1-P2 edge + the marriage fact.
    assert payload["people"]["P2"] == {
        "total": 3, "reviewed": 0, "judged": 0, "unsure": 0, "open": 3,
        "done": False,
    }
    # P3: 1 person fact + the P1-P3 edge.
    assert payload["people"]["P3"] == {
        "total": 2, "reviewed": 0, "judged": 0, "unsure": 0, "open": 2,
        "done": False,
    }
    # The warning fact is nowhere: the unscoped fact total is the 4 person
    # facts + 2 edges + 1 marriage fact, warning excluded.
    assert payload["totals"]["total"] == 7


def test_person_with_only_an_open_relationship_edge_is_not_done(tmp_path):
    """The T01 pin: judge every person and marriage fact touching P2, and
    the one remaining open fact is the P2-P1 relationship edge.  The edge
    touches P2, so P2 is not done -- and it is not done for P1 either."""
    session = _progress_session(tmp_path)

    # P2's own person fact and the marriage fact are judged...
    _judge(session, "P2/birth_year", person_id="P2")
    _judge(session, "mar/P1-P2/year", person_id="P1", fact_kind="marriage")

    payload = session.person_progress_payload()

    assert payload["people"]["P2"] == {
        "total": 3, "reviewed": 2, "judged": 2, "unsure": 0, "open": 1,
        "done": False,
    }
    # ...and the open edge is the only thing standing between P2 and done.
    _judge(session, "rel/P1-P2", person_id="P1", fact_kind="relationship")

    after = session.person_progress_payload()["people"]["P2"]
    assert after == {
        "total": 3, "reviewed": 3, "judged": 3, "unsure": 0, "open": 0,
        "done": True,
    }


def test_person_is_done_only_when_no_fact_is_open_or_unsure(tmp_path):
    """``done`` is ``open == 0 and unsure == 0``: an unsure fact blocks done
    exactly like an open one (D203/M066: unsure blocks person-done), while
    it never enters the judged/reviewed count.  Clearing the unsure record
    returns the fact to open and keeps the person not done."""
    session = _progress_session(tmp_path)

    # P2 has no facts left to review except its own person fact.
    for fid, kind in (
        ("rel/P1-P2", "relationship"),
        ("mar/P1-P2/year", "marriage"),
    ):
        _judge(session, fid, person_id="P1", fact_kind=kind)
    _judge(session, "P2/birth_year", verdict="unsure", person_id="P2")
    assert not session.person_progress_payload()["people"]["P2"]["done"]

    session.verdicts.clear(
        fact_id="P2/birth_year", person_id="P2", fact_kind="person"
    )
    cleared = session.person_progress_payload()["people"]["P2"]
    assert cleared["unsure"] == 0
    assert cleared["open"] == 1
    # The judged relationship edge and marriage fact still touch P2.
    assert cleared["judged"] == 2
    assert cleared["total"] == 3
    assert cleared["done"] is False


def test_warning_only_person_is_done_vacuously(tmp_path):
    """D203 keeps warnings out of the denominator: a person whose only
    reviewable item is a warning has nothing to judge, so they are done
    (progress stays reachable) rather than blocked by a debug metric."""
    index = _build_progress_index()
    index["people"].append({
        "id": "P4",
        "primary_given": "Dot",
        "primary_surname": "Eff",
        "given_names": [],
        "surnames": [],
        "facts": [],
        "warnings": [{"fact_id": "P4/warn1", "message": "nothing else"}],
        "export_types": ["full"],
    })
    session = _progress_session(tmp_path, index)

    payload = session.person_progress_payload()

    assert payload["people"]["P4"] == {
        "total": 0, "reviewed": 0, "judged": 0, "unsure": 0, "open": 0,
        "done": True,
    }


# ---------------------------------------------------------------------------
# Agreement with the kind-view summary
# ---------------------------------------------------------------------------


def test_rollup_totals_agree_with_the_kind_summary_for_the_same_scope(tmp_path):
    """The integration closure: the person view and the kind view read the
    same fact_map and the same bucket helper, so their fact totals are the
    same number for the same scope -- unscoped and in a closure scope."""
    session = _progress_session(tmp_path)
    _judge(session, "P1/birth_year", verdict="correct", person_id="P1")
    _judge(session, "P2/birth_year", verdict="incorrect", person_id="P2")
    _judge(session, "rel/P1-P2", verdict="unsure", person_id="P1",
           fact_kind="relationship")
    _judge(session, "mar/P1-P2/year", verdict="correct", person_id="P1",
           fact_kind="marriage")

    for export_type in (None, "blood-spouse-parents-closure"):
        rollup = session.person_progress_payload(export_type)
        summary = session.verdict_summary_payload(export_type)
        assert rollup["totals"]["judged"] == (
            summary["totals"]["correct"] + summary["totals"]["incorrect"]
        )
        assert rollup["totals"]["unsure"] == summary["totals"]["unsure"]
        assert rollup["totals"]["open"] == summary["totals"]["still_open"]
        assert rollup["totals"]["total"] == (
            rollup["totals"]["judged"]
            + rollup["totals"]["unsure"]
            + rollup["totals"]["open"]
        )


def test_rollup_counts_a_stale_judged_record_like_the_kind_view(tmp_path):
    """A judged record whose fact the current export dropped is a stale
    judged entry in the kind view; the person view counts it for the person
    the record names, so the two payloads still agree.  A stale *unsure*
    record stays out of both (the kind view's unsure number is
    fact_map-only)."""
    session = _progress_session(tmp_path)
    _judge(session, "ghost/fact", verdict="correct", person_id="P1",
           fact_kind="person")
    _judge(session, "ghost/unsure", verdict="unsure", person_id="P1",
           fact_kind="person")

    rollup = session.person_progress_payload()
    summary = session.verdict_summary_payload()

    assert rollup["totals"]["judged"] == 1
    assert rollup["totals"]["unsure"] == 0
    assert rollup["people"]["P1"]["judged"] == 1
    assert rollup["people"]["P1"]["total"] == 6  # 5 current facts + 1 stale
    assert rollup["totals"]["judged"] == (
        summary["totals"]["correct"] + summary["totals"]["incorrect"]
    )
    assert rollup["totals"]["unsure"] == summary["totals"]["unsure"]


def test_rollup_a_folded_recall_fact_is_not_open_work(tmp_path):
    """A fact the reviewer reported missing is a recall row in the kind
    view, not still-open work, so it is not in the person denominator
    either -- the numbers still agree."""
    session = _progress_session(tmp_path)
    session.verdicts.record_recall_fact(
        person_id="P2", field="birth_year", value="1891"
    )

    rollup = session.person_progress_payload()
    summary = session.verdict_summary_payload()

    # P2/birth_year folds onto the recall, so P2's remaining total is the
    # relationship edge plus the marriage fact.
    assert rollup["people"]["P2"]["total"] == 2
    assert rollup["people"]["P2"]["open"] == 2
    assert rollup["totals"]["open"] == 6  # 7 facts - the folded recall
    assert summary["kinds"]["person"]["recall"] == 1
    assert rollup["totals"]["open"] == summary["totals"]["still_open"]


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------


def test_scope_filters_facts_by_any_endpoint_and_names_its_population(tmp_path):
    """The summary's scope rule, shared: P3 is not stamped in the closure
    scope, so P3's own person fact is out -- yet the P1-P3 edge stays in
    because P1 is an endpoint (any endpoint).  The people map holds only
    the scope's stamped population, so P3's edge contribution is not
    counted for P3."""
    session = _progress_session(tmp_path)

    payload = session.person_progress_payload("blood-spouse-parents-closure")

    assert payload["scope"] == "blood-spouse-parents-closure"
    assert set(payload["people"]) == {"P1", "P2"}
    assert payload["totals"]["people_total"] == 2
    # P1 keeps the edge to the out-of-scope P3: the fact is in scope.
    assert payload["people"]["P1"]["total"] == 5
    # 3 person facts (P3's excluded) + 2 edges + 1 marriage fact.
    assert payload["totals"]["total"] == 6


def test_rollup_rejects_an_unknown_export_type(tmp_path):
    """The payload validates its scope the way the summary route does: an
    unknown name is a loud ValueError, never a silent empty payload."""
    session = _progress_session(tmp_path)
    with pytest.raises(ValueError, match="unknown export type"):
        session.person_progress_payload("no-such-scope")


def test_fixture_closure_scope_reproduces_the_16_of_165_people_done_shape(tmp_path):
    """The slice demo: a 165-person closure scope where 16 people have
    every touching fact judged answers ``people_done == 16`` of
    ``people_total == 165``, and the remaining 149 people are open."""
    people = []
    for number in range(1, 166):
        people.append({
            "id": f"P{number}",
            "primary_given": f"Given{number}",
            "primary_surname": "Synthetic",
            "given_names": [],
            "surnames": [],
            "facts": [{"fact_id": f"P{number}/birth_year",
                       "field": "birth_year"}],
            "warnings": [],
            "export_types": ["full", "blood-spouse-parents-closure"],
        })
    index = {
        "schema_version": 1,
        "subject": {"given": "Given1", "surname": "Synthetic"},
        "people": people,
        "relationships": [],
        "marriages": [],
        "documents": [],
    }
    session = _progress_session(tmp_path, index)
    for number in range(1, 17):
        _judge(session, f"P{number}/birth_year", person_id=f"P{number}")

    payload = session.person_progress_payload("blood-spouse-parents-closure")

    assert payload["totals"]["people_total"] == 165
    assert payload["totals"]["people_done"] == 16
    assert payload["totals"]["judged"] == 16
    assert payload["totals"]["open"] == 149
    assert payload["totals"]["total"] == 165


# ---------------------------------------------------------------------------
# Cache and determinism
# ---------------------------------------------------------------------------


def test_rollup_is_computed_once_per_scope_until_the_verdict_view_changes(tmp_path):
    """The payload is precomputed once per session and cached against the
    export and the verdict view: repeated requests for the same scope cost
    no second pass, a new verdict invalidates it, and each scope keeps its
    own entry for the same view."""
    session = _progress_session(tmp_path)
    calls = []
    original = session._compute_person_progress

    def counted(export_type):
        calls.append(export_type)
        return original(export_type)

    session._compute_person_progress = counted

    first = session.person_progress_payload()
    second = session.person_progress_payload()
    assert first is second
    assert calls == [None]

    # A second scope is its own entry under the same verdict view.
    session.person_progress_payload("blood-spouse-parents-closure")
    assert calls == [None, "blood-spouse-parents-closure"]

    # Recording a verdict changes the view, so the next request recomputes.
    _judge(session, "P1/birth_year")
    refreshed = session.person_progress_payload()
    assert refreshed is not first
    assert calls[-1] is None
    assert len(calls) == 3


def test_rollup_people_order_follows_the_index_discovery_order(tmp_path):
    """The people map is built in the index's own order (the discovery
    order the timeline uses), never a lexical sort that would put P10
    before P2 -- T02 sorts explicitly, so the source order must be
    deterministic."""
    people = []
    for number in range(1, 12):
        people.append({
            "id": f"P{number}",
            "primary_given": f"Given{number}",
            "primary_surname": "Synthetic",
            "given_names": [],
            "surnames": [],
            "facts": [],
            "warnings": [],
            "export_types": ["full"],
        })
    index = {
        "schema_version": 1,
        "subject": {"given": "Given1", "surname": "Synthetic"},
        "people": people,
        "relationships": [],
        "marriages": [],
        "documents": [],
    }
    session = _progress_session(tmp_path, index)

    payload = session.person_progress_payload()

    assert list(payload["people"]) == [f"P{number}" for number in range(1, 12)]


def test_rollup_without_a_verdict_store_is_all_open_and_read_only(tmp_path):
    """A review-only session (no store attached) still answers a coherent
    rollup: every fact open, nobody done, and no file written."""
    index = _build_progress_index()
    index_path = tmp_path / "progress_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    session = ReviewSession(index, index_path, tmp_path)
    assert session.verdicts is None

    payload = session.person_progress_payload()

    assert payload["totals"]["total"] == 7
    assert payload["totals"]["judged"] == 0
    assert payload["totals"]["unsure"] == 0
    assert payload["totals"]["open"] == 7
    assert payload["totals"]["people_done"] == 0
    assert not (tmp_path / "progress_review_verdicts.jsonl").exists()


# ---------------------------------------------------------------------------
# Negative surface: the sidecar degrades loudly, never into a wrong progress
# ---------------------------------------------------------------------------


def test_rollup_skips_a_malformed_sidecar_line_loudly(tmp_path, capsys):
    """A torn sidecar line is skipped with the store's pre-existing stderr
    warning (naming the line and the path, never the content), the good
    records still count, and the torn line never fabricates a person or a
    judgment."""
    session = _progress_session(tmp_path)
    _judge(session, "P1/birth_year")
    with open(session.verdicts.path, "a", encoding="utf-8") as fh:
        fh.write("{not json\n")

    payload = session.person_progress_payload()

    assert payload["people"]["P1"]["judged"] == 1
    assert payload["totals"]["judged"] == 1
    err = capsys.readouterr().err
    assert "skipping malformed line" in err


def test_rollup_reads_an_out_of_vocabulary_verdict_as_open(tmp_path, capsys):
    """Store drift (a hand-edited verdict value) never becomes a judgment:
    the fact stays open in both the person view and the kind view, and the
    drop is reported on stderr by the store, never silent."""
    session = _progress_session(tmp_path)
    _judge(session, "P1/birth_year")
    store_path = session.verdicts.path
    records = [json.loads(line) for line in store_path.read_text().splitlines()]
    records[0]["verdict"] = "maybe"
    store_path.write_text(
        "".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
    )

    payload = session.person_progress_payload()
    summary = session.verdict_summary_payload()

    assert payload["totals"]["judged"] == 0
    assert payload["people"]["P1"]["open"] == 5
    assert payload["totals"]["open"] == summary["totals"]["still_open"] == 7
    assert "unsupported verdict" in capsys.readouterr().err



# ---------------------------------------------------------------------------
# T02: the people list surfaces the rollup and gets the least-reviewed sort
# ---------------------------------------------------------------------------


def test_people_payload_carries_each_persons_rollup_and_its_scope(tmp_path):
    """The people-list payload gains reviewed/total/done per person (plus
    open/unsure) and names the scope those numbers were counted in.  Every
    per-person number equals the rollup's own number for the same scope --
    the list is a projection of the one rollup, never a second calculation."""
    session = _progress_session(tmp_path)
    _judge(session, "P1/birth_year", person_id="P1")

    unscoped = session.people_payload(None, None, None)
    progress = session.person_progress_payload(None)

    assert unscoped["scope"] == "all-facts"
    assert unscoped["sort"] == "id"
    assert unscoped["totals"] == progress["totals"]
    by_id = {person["id"]: person for person in unscoped["people"]}
    assert set(by_id) == set(progress["people"])
    for person_id, counts in progress["people"].items():
        stub = by_id[person_id]
        for key in ("reviewed", "total", "done", "open", "unsure"):
            assert stub[key] == counts[key], (person_id, key)
        assert stub["progress_scope"] == "all-facts"

    scoped = session.people_payload(None, "blood-spouse-parents-closure")
    scoped_progress = session.person_progress_payload(
        "blood-spouse-parents-closure"
    )
    assert scoped["scope"] == "blood-spouse-parents-closure"
    assert scoped["totals"] == scoped_progress["totals"]
    # The scope's stamped population only -- P3 is not in the closure scope.
    assert set(person["id"] for person in scoped["people"]) == {"P1", "P2"}
    assert all(
        person["progress_scope"] == "blood-spouse-parents-closure"
        for person in scoped["people"]
    )


def _build_people_sort_index() -> dict:
    """Six synthetic people whose only facts are person facts, chosen to
    exercise every branch of the least-reviewed order: people with no
    judged fact, a person with one judged of two, and two kinds of done
    person (all judged, and no fact at all)."""

    def person(person_id, fact_ids):
        return {
            "id": person_id,
            "primary_given": person_id,
            "primary_surname": "Synthetic",
            "given_names": [],
            "surnames": [],
            "facts": [{"fact_id": fid, "field": "birth_year"} for fid in fact_ids],
            "warnings": [],
            "export_types": ["full"],
        }

    return {
        "schema_version": 1,
        "subject": {"given": "P1", "surname": "Synthetic"},
        "people": [
            person("P1", ["P1/birth_year"]),
            person("P2", ["P2/birth_year"]),
            person("P3", ["P3/birth_year", "P3/death_year"]),
            person("P4", ["P4/birth_year", "P4/death_year"]),
            person("P5", []),
            person("P6", ["P6/birth_year"]),
        ],
        "relationships": [],
        "marriages": [],
        "documents": [],
    }


def test_people_list_least_reviewed_sort_is_deterministic(tmp_path):
    """``least-reviewed`` puts the next person to work on first: not-done
    people precede done people, then fewest judged facts first, then the
    most open/unsure facts, then numeric person id.  It is a total order,
    so repeated requests never reshuffle equal-progress people, and the
    default ``id`` order is unchanged."""
    session = _progress_session(tmp_path, _build_people_sort_index())
    _judge(session, "P2/birth_year", person_id="P2")   # P2 done
    _judge(session, "P4/birth_year", person_id="P4")   # P4 1 of 2

    default = session.people_payload(None, None, None)
    assert default["sort"] == "id"
    assert [p["id"] for p in default["people"]] == [
        "P1", "P2", "P3", "P4", "P5", "P6",
    ]

    least = session.people_payload(None, None, "least-reviewed")
    assert least["sort"] == "least-reviewed"
    assert [p["id"] for p in least["people"]] == [
        # not done, 0 reviewed: most outstanding first (P3 has 2 open)
        "P3", "P1", "P6",
        # not done, 1 reviewed
        "P4",
        # done: the vacuous no-fact person before the all-judged one
        "P5", "P2",
    ]
    assert least["people"][0]["done"] is False
    assert least["people"][0]["reviewed"] == 0
    assert least["people"][0]["open"] == 2

    again = session.people_payload(None, None, "least-reviewed")
    assert [p["id"] for p in again["people"]] == [
        p["id"] for p in least["people"]
    ]
    # Same list, same people-done count in both orders.
    assert least["totals"] == default["totals"]


def test_people_list_totals_agree_with_the_summary_for_the_same_scope(tmp_path):
    """The people payload's totals block is the rollup's distinct-fact
    counts, so its judged/open numbers equal the kind-view summary's for
    the same scope.  (Per-person totals deliberately count a shared edge
    once per endpoint and are not summed here.)"""
    session = _progress_session(tmp_path)
    _judge(session, "P1/birth_year", verdict="correct", person_id="P1")
    _judge(session, "P2/birth_year", verdict="incorrect", person_id="P2")
    _judge(session, "rel/P1-P2", verdict="unsure", person_id="P1",
           fact_kind="relationship")

    for export_type in (None, "blood-spouse-parents-closure"):
        payload = session.people_payload(None, export_type, None)
        summary = session.verdict_summary_payload(export_type)
        assert payload["totals"]["judged"] == (
            summary["totals"]["correct"] + summary["totals"]["incorrect"]
        )
        assert payload["totals"]["unsure"] == summary["totals"]["unsure"]
        assert payload["totals"]["open"] == summary["totals"]["still_open"]
        assert payload["totals"]["people_total"] == len(payload["people"])


def test_people_list_reuses_the_cached_rollup_once_per_scope(tmp_path):
    """The list's progress comes from the rollup cache: two requests for the
    same session and scope pay for one fact pass, a second scope is its own
    cached entry, and a new verdict invalidates the view once."""
    session = _progress_session(tmp_path)
    calls = []
    original = session._compute_person_progress

    def counted(export_type):
        calls.append(export_type)
        return original(export_type)

    session._compute_person_progress = counted

    session.people_payload(None, None, None)
    session.people_payload("Ann", None, "least-reviewed")
    assert calls == [None]

    session.people_payload(None, "blood-spouse-parents-closure", None)
    assert calls == [None, "blood-spouse-parents-closure"]

    _judge(session, "P1/birth_year")
    session.people_payload(None, None, None)
    assert calls[-1] is None
    assert len(calls) == 3


def test_people_list_rejects_an_unknown_sort(tmp_path):
    """An unknown sort is a loud ValueError, never a silently different
    order -- the default stays ``id`` and only the named orders exist."""
    session = _progress_session(tmp_path)
    with pytest.raises(ValueError, match="unknown sort"):
        session.people_payload(None, None, "most-reviewed")


# ---------------------------------------------------------------------------
# T02: the shell surfaces the payload (source pins, the suite's UI-proof
# precedent for the one embedded shell)
# ---------------------------------------------------------------------------


def test_people_shell_exposes_the_sort_control_and_scope_progress_line():
    """The People pane carries a sort control offering the least-reviewed
    order, a progress line naming the scope and the people-done count, and
    a per-row judged/total badge with a done mark -- the payload's fields
    are visible, not dead JSON."""
    shell = review_explorer._SHELL_HTML
    assert '<select id="people-sort">' in shell
    assert '<option value="least-reviewed">least reviewed first</option>' in shell
    assert '<p id="people-progress" class="hint"></p>' in shell
    assert 'id="people-sort"' in shell

    render = shell[shell.index("function renderPeople() {"):shell.index("function clearPerson() {")]
    assert 'p.reviewed + "/" + p.total' in render
    assert '"badge-done"' in render
    assert "peopleProgress.totals" in render
    assert "people_done" in render
    assert '"scope: all facts"' in render
    # The name filter and the export-type filter keep their existing rules.
    assert "wanted.every(" in render
    assert "(p.export_types || []).indexOf(wantedType) !== -1" in render


def test_people_shell_requests_the_sort_and_reads_the_payload_wrapper():
    """The list request carries the chosen sort, the response wrapper's
    people list feeds the existing peopleById index, and a sort change
    re-fetches (the server owns the total order)."""
    shell = review_explorer._SHELL_HTML
    assert 'params.push("sort=" + encodeURIComponent(sort));' in shell
    assert "people = payload.people || [];" in shell
    assert "peopleProgress = {" in shell
    assert 'peopleSortSelect.addEventListener("change"' in shell
    assert "loadPeople(null);" in shell
    # The export-type filter stays a client-side re-render (no fetch).
    listener = shell.index('document.getElementById("export-type-filter");')
    zone = shell[listener:listener + 300]
    assert "renderPeople();" in zone
    assert "getJSON" not in zone


def test_people_list_answers_an_empty_scope_with_zero_done(tmp_path):
    """A scope no person is stamped in (the fixture's people are full/closure
    only) answers an honest empty list and a zero denominators pair -- never
    the unscoped list wearing a scope's name."""
    session = _progress_session(tmp_path)

    payload = session.people_payload(None, "kinship", "least-reviewed")

    assert payload["scope"] == "kinship"
    assert payload["people"] == []
    assert payload["totals"]["people_total"] == 0
    assert payload["totals"]["people_done"] == 0
