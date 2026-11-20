"""M065/S02 T03: the durable proof for the schema-2 review export (D193).

Five properties the slice success criteria name, proven here rather than in
the schema pins T01/T02 edited:

1. ``statements`` shape -- every person entry carries the additive list, a
   two-document birth-year disagreement keeps BOTH stated values with the
   document that stated each, and exactly one of them is the ``winner``
   whose raw text equals the derived ``facts`` scalar (never a normalized
   year -- MEM990).
2. a hand-written schema_version 1 index still loads through the harness
   AND the explorer.
3. a real schema_version 2 export round-trips through both loaders with
   ``facts`` unchanged.
4. setting ``schema_version`` back to 1 and dropping ``statements`` yields
   a structurally identical index -- the only diffs are those two.
5. the coverage audit's winner-based ``build_covered_pairs`` output is
   identical for the v2 export and its v1 equivalent (and still excludes
   the LOSING birth-year document, because coverage reads derived facts,
   not statements).

Graphs are hand-built through the real PersonGraph API against synthetic
pool names and ``example.invalid`` URLs only (INV-05). Everything runs
offline: no network, no ``.odessa_cache``, no ``odessa_results/``."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path

from odessa_tool.graph import PersonGraph
from odessa_tool.models import FactSource
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_explorer import ReviewSession
from odessa_tool.review_export import export_review
from odessa_tool.review_harness import load_review_export

VARIANTS = load_variant_table()

SUBJECT = {"subject_given": "Wilhelm", "subject_surname": "Gruneberg"}

URL_FAMILY_A = "https://example.invalid/docs/family-a.txt"
URL_FAMILY_B = "https://example.invalid/docs/family-b.txt"
# The two documents disagree on the birth year; A is stated more precisely.
# Both keep the raw stated text -- 1891 is never normalized out of
# "15 Dec 1891" (MEM990).
TEXT_FAMILY_A = "family sheet A: Wilhelm Gruneberg b. 15 Dec 1891 Waldheim\n"
TEXT_FAMILY_B = "family sheet B: Wilhelm Gruneberg b. 1895 Waldheim\n"

STATED_A = "15 Dec 1891"
STATED_B = "1895"


def _build_graph() -> PersonGraph:
    """One subject whose birth year two documents disagree on (A wins on
    arrival), a source-less death-year vital, and two bystanders: one with
    a sourced vital and one with no vitals at all (the empty-statements
    boundary)."""
    g = PersonGraph()
    wilhelm = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    anna = g.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
    jakob = g.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)

    g.merge_person_attrs(
        wilhelm.id,
        birth_year=STATED_A,
        fact_sources={"birth_year": FactSource(URL_FAMILY_A, "b. 15 Dec 1891 Waldheim")},
    )
    g.merge_person_attrs(
        wilhelm.id,
        birth_year=STATED_B,
        fact_sources={"birth_year": FactSource(URL_FAMILY_B, "b. 1895 Waldheim")},
    )
    # A vital merged WITHOUT provenance: its statement is source-less.
    g.merge_person_attrs(wilhelm.id, death_year="1972")

    g.merge_person_attrs(
        anna.id, sex="F", fact_sources={"sex": FactSource(URL_FAMILY_A, "wife: Anna Gruneberg")}
    )
    # Jakob carries no vital at all -- his entry still gets `statements: []`.
    g.merge_person_attrs(jakob.id, notes=["Unlinked same-name candidate -- verify separately."])

    g.set_generation_root(wilhelm.id)
    return g


def _export(graph: PersonGraph, root: Path) -> tuple[Path, Path]:
    index_path = root / "subject_review.json"
    documents_dir = root / "subject_review_documents"
    export_review(
        graph,
        {URL_FAMILY_A: TEXT_FAMILY_A, URL_FAMILY_B: TEXT_FAMILY_B},
        {},
        index_path,
        documents_dir,
        **SUBJECT,
        linked_ids=None,
        review_graphs_dir=None,
    )
    return index_path, documents_dir


def _read_index(index_path: Path) -> dict:
    return json.loads(index_path.read_text(encoding="utf-8"))


def _person(index: dict, person_id: str) -> dict:
    return next(p for p in index["people"] if p["id"] == person_id)


def _fact(person: dict, field: str) -> dict:
    return next(f for f in person["facts"] if f["field"] == field)


def _statements(person: dict, field: str) -> list[dict]:
    return [s for s in person["statements"] if s["field"] == field]


def _store_filename(url: str) -> str:
    return f"{hashlib.sha1(url.encode()).hexdigest()}.json"


def _load_coverage_module():
    """Load scripts/non_bessarabian_coverage.py from its repo path -- the
    same importlib pattern tests/test_non_bessarabian_coverage.py uses."""
    path = Path(__file__).parent.parent / "scripts" / "non_bessarabian_coverage.py"
    spec = importlib.util.spec_from_file_location("non_bessarabian_coverage", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_COVERAGE = _load_coverage_module()


def _v1_equivalent(index: dict) -> dict:
    """The same export expressed as a schema-1 index: only the schema
    number moves and the additive per-person ``statements`` key goes."""
    equivalent = copy.deepcopy(index)
    equivalent["schema_version"] = 1
    for person in equivalent["people"]:
        person.pop("statements")
    return equivalent


def _write_index(index: dict, root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    index_path = root / "subject_review.json"
    index_path.write_text(json.dumps(index, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return index_path


# ----------------------------------------------------------------------
# 1. statements shape
# ----------------------------------------------------------------------


def test_every_person_carries_the_additive_statements_list(tmp_path: Path):
    index_path, _ = _export(_build_graph(), tmp_path)
    index = _read_index(index_path)

    for person in index["people"]:
        assert "statements" in person, f"{person['id']} entry lacks the additive key"
        assert isinstance(person["statements"], list)

    # A person with no vital at all keeps the key, empty -- exactly how
    # `facts` is always present.
    assert _person(index, "P3")["statements"] == []


def test_disagreeing_documents_keep_both_statements_and_one_winner(tmp_path: Path):
    index_path, _ = _export(_build_graph(), tmp_path)
    index = _read_index(index_path)
    wilhelm = _person(index, "P1")

    birth_statements = _statements(wilhelm, "birth_year")
    assert [s["value"] for s in birth_statements] == [STATED_A, STATED_B], (
        "arrival order, and the raw stated text -- not a normalized year (MEM990)"
    )

    by_value = {s["value"]: s for s in birth_statements}
    first, second = by_value[STATED_A], by_value[STATED_B]

    # Each statement names the document that stated it, with the stored
    # filename the documents store actually holds.
    assert first["document_url"] == URL_FAMILY_A
    assert first["document"] == _store_filename(URL_FAMILY_A)
    assert second["document_url"] == URL_FAMILY_B
    assert second["document"] == _store_filename(URL_FAMILY_B)

    # Separate in-run handles and run-independent claim ids.
    assert first["statement_id"] != second["statement_id"]
    assert first["statement_id"].startswith("P1:")
    assert second["statement_id"].startswith("P1:")
    assert first["stable_id"] != second["stable_id"]
    assert all(len(s["stable_id"]) == 17 and s["stable_id"].startswith("F")
               for s in birth_statements)

    # Evidence rows are the matched FactSource payloads, one per claim.
    assert first["evidence"] == [{"evidence_text": "b. 15 Dec 1891 Waldheim", "note": ""}]
    assert second["evidence"] == [{"evidence_text": "b. 1895 Waldheim", "note": ""}]

    # Exactly one winner, and its value is the derived scalar's value --
    # the only link between `statements` and `facts`.
    winners = [s for s in birth_statements if s["winner"]]
    assert len(winners) == 1
    assert winners[0]["value"] == _fact(wilhelm, "birth_year")["value"] == STATED_A
    assert _fact(wilhelm, "birth_year")["document_url"] == winners[0]["document_url"]


def test_source_less_statement_is_honest_absence(tmp_path: Path):
    index_path, _ = _export(_build_graph(), tmp_path)
    wilhelm = _person(_read_index(index_path), "P1")

    (death,) = _statements(wilhelm, "death_year")
    assert death["value"] == "1972"
    # The model's source-less claim carries the empty URL, and with no
    # citation there is no stored filename and no evidence row.
    assert death["document_url"] == ""
    assert death["document"] is None
    assert death["evidence"] == []
    assert death["winner"] is True
    assert _fact(wilhelm, "death_year")["document_url"] is None


# ----------------------------------------------------------------------
# 2. v1 still loads through both loaders
# ----------------------------------------------------------------------


def _hand_written_v1_index(root: Path) -> Path:
    index = {
        "schema_version": 1,
        "subject": {"given": "Wilhelm", "surname": "Gruneberg"},
        "documents_dir": "docs",
        "people": [
            {
                "id": "P1",
                "primary_given": "Wilhelm",
                "primary_surname": "Gruneberg",
                "facts": [
                    {
                        "field": "birth_year",
                        "fact_id": "P1/birth_year",
                        "value": "1895",
                        "document_url": None,
                    },
                ],
            },
        ],
        "relationships": [],
        "marriages": [],
        "documents": [],
    }
    return _write_index(index, root)


def test_schema_1_index_still_loads_through_both_loaders(tmp_path: Path):
    path = _hand_written_v1_index(tmp_path)

    export = load_review_export(path)
    assert export.index["schema_version"] == 1
    assert export.people_by_id["P1"]["facts"][0]["value"] == "1895"

    session = ReviewSession.load(path)
    assert session.schema_version == 1
    assert session.people_by_id["P1"]["primary_surname"] == "Gruneberg"


# ----------------------------------------------------------------------
# 3. the real schema-2 export round-trips
# ----------------------------------------------------------------------


def test_schema_2_export_round_trips_through_both_loaders(tmp_path: Path):
    index_path, _ = _export(_build_graph(), tmp_path)
    index = _read_index(index_path)
    assert index["schema_version"] == 2

    export = load_review_export(index_path)
    assert export.index["schema_version"] == 2
    for person in index["people"]:
        assert export.people_by_id[person["id"]]["facts"] == person["facts"]
        assert export.people_by_id[person["id"]]["statements"] == person["statements"]

    session = ReviewSession.load(index_path)
    assert session.schema_version == 2
    assert session.people == index["people"]
    # The winner pointer survives the trip: the loader ignores the key, so
    # it must be inert, not load-bearing.
    wilhelm = session.people_by_id["P1"]
    assert sum(1 for s in _statements(wilhelm, "birth_year") if s["winner"]) == 1


# ----------------------------------------------------------------------
# 4. facts (and everything else) are unchanged
# ----------------------------------------------------------------------


def test_v1_equivalent_differs_only_by_schema_and_statements(tmp_path: Path):
    index_path, _ = _export(_build_graph(), tmp_path)
    v2 = _read_index(index_path)
    v1 = _v1_equivalent(v2)

    # Named comparisons the task calls out, then the whole-document
    # proof: normalize away the two intentional diffs and the indexes
    # must be identical.
    for key in ("subject", "relationships", "marriages", "documents", "documents_dir"):
        assert v1[key] == v2[key], f"v1 equivalent diverged on {key!r}"
    assert v1.get("graphs_dir") == v2.get("graphs_dir")
    for person_v1, person_v2 in zip(v1["people"], v2["people"], strict=True):
        assert person_v1["facts"] == person_v2["facts"]
        assert set(person_v2) - set(person_v1) == {"statements"}

    normalized_v2 = copy.deepcopy(v2)
    normalized_v2.pop("schema_version")
    for person in normalized_v2["people"]:
        person.pop("statements")
    normalized_v1 = copy.deepcopy(v1)
    normalized_v1.pop("schema_version")
    assert normalized_v1 == normalized_v2


# ----------------------------------------------------------------------
# 5. the coverage audit's winner numbers are unchanged
# ----------------------------------------------------------------------


def test_coverage_winner_pairs_identical_for_v1_and_v2(tmp_path: Path):
    index_path, documents_dir = _export(_build_graph(), tmp_path)
    v2 = _read_index(index_path)

    # The v1 equivalent needs a real sibling documents store so the
    # harness loader accepts it (the index lists documents).
    v1_root = tmp_path / "v1_equivalent"
    v1_root.mkdir()
    shutil.copytree(documents_dir, v1_root / documents_dir.name)
    v1_path = _write_index(_v1_equivalent(v2), v1_root)

    pairs_v2 = _COVERAGE.build_covered_pairs(load_review_export(index_path))
    pairs_v1 = _COVERAGE.build_covered_pairs(load_review_export(v1_path))

    assert pairs_v1 == pairs_v2
    # Winner provenance, not statement provenance: only the surviving
    # birth-year document covers the subject; the losing one is uncovered.
    assert pairs_v2 == {
        ("P1", URL_FAMILY_A),
        ("P2", URL_FAMILY_A),
    }
    assert ("P1", URL_FAMILY_B) not in pairs_v2
    # And the counts the audit's covered/uncovered split derives from are
    # identical by construction.
    assert len(pairs_v1) == len(pairs_v2) == 2
