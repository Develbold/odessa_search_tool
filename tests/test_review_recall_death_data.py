"""Death-data fusion recall replay acceptance (M032/S03).

The review harness re-classifies the two still-missing recall reports the
death-data identity splits unblock, on an offline whole-graph replay of
synthetic corpora reproducing the two fusion cases:

- **Fused spouse** (S01 death-before-birth): a same-named infant's death
  year (1890) leaks onto the adult husband (b. 1 Jan 1907), so
  ``sanity.check_marriage`` rejects the adult's real 3 Jun 1928 marriage.
  The split (D132/D134) stops the leak, the marriage is accepted, and the
  reviewer's "missing spouse" report flips still_missing -> now_found.
- **Fused mother** (S02 parent-column): four same-named "Maria Mueller"
  death-register rows fused first-wins onto the d. 1867 row, losing the
  d. 1929 woman's death data.  The parent-pair split (D135) keeps the four
  apart, and the reviewer's "missing death year" fact recall flips
  still_missing -> now_found.

Every name is drawn from the committed synthetic pool (INV-05):
Weber/Mueller/Woltdammmann/Jakob/Sterbweiderich/Wilhelmine/Quellenfeld/Dornfeld/
Steinmark/Kessler.

The test files recall reports through the REAL ``VerdictStore`` API and
runs the REAL harness/replay (the ``test_review_harness`` precedent): the
export is hand-built because the fusion cases need a corpus the CLI's
single subject never produces, and the replay runs the current engine's
own ``crawl.process_search_hit`` seam -- the death-before-birth split is
exercised, never mocked.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from odessa_tool import review_harness as rh
from odessa_tool import review_replay
from odessa_tool.review_verdicts import VerdictStore


# The two family-sheet documents of the S01 death-before-birth case
# (verbatim from tests/test_death_data_identity_signal.py).  Two documents
# are essential: a single document would let extraction's same-document
# merge fuse them first-wins before resolve_identity_suffix ever sees two
# facts.  The infant's row states NO birth place so a matching place cannot
# gate the death-before-birth signal off as a same-person lifespan error.
_DEATH_BEFORE_BIRTH_ADULT_DOC = (
    "husband:   Weber           Sterbweiderich        1 Jan 1907 Arzis\n"
    "wife:      Mueller         Maria            1 Jan 1910 Arzis  m. 3 Jun 1928 in Arzis\n"
)
_DEATH_BEFORE_BIRTH_INFANT_DOC = (
    "husband:   Weber           Jakob            1 Jan 1860 Arzis\n"
    "wife:      Woltdammmann        Wilhelmine       1 Jan 1862 Arzis\n"
    "children:                  Sterbweiderich        1 Jan 1889             d. 1890 in Arzis\n"
)
_DEATH_BEFORE_BIRTH_ADULT_URL = "https://example.invalid/weber-adult.txt"
_DEATH_BEFORE_BIRTH_INFANT_URL = "https://example.invalid/weber-infant.txt"

# The S01 split's fixed note -- verbatim from graph.get_or_create_person.
# It embeds no name by construction (INV-05): the note is a fixed string,
# never a name dump.
_IDENTITY_KEPT_DISTINCT_NOTE = (
    "Identity kept distinct from another same-named person (disambiguated by birth/"
    "death data or register parent columns) -- verify this split is correct."
)

# The S02 parent-column death register (verbatim from
# tests/test_register_parent_disambiguation.py): four same-named
# "Mueller, Maria" rows, each a DIFFERENT father/mother pair and death
# year, plus one unrelated row to satisfy the parser's five-row minimum.
# A death-kind row states no birth data (its when-blob is the DEATH
# date), so only the Father/Mother columns separate the four women (S02).
_REGISTER_HEADER = (
    "Last, First                   Date   Year Place         Father          "
    "Mother                   Film/It   Pge"
)


def _register_row(name, date, year_place, father, mother, film, pge):
    """One fixed-width register row in the reviewed REG-FM column
    geometry (byte-identical to tests/test_registers.py's layout)."""
    return (
        f"{name:<29}{date:<7}{year_place:<19}{father:<16}{mother:<24}{film:<10}{pge}"
    )


_DEATH_REGISTER_URL = "https://example.invalid/maria-mueller-death-register.txt"
_DEATH_REGISTER_DOC = "\n".join([
    "Neu Arcis Death Records, 1850-1930 (R. Vennhaus)",
    "",
    _REGISTER_HEADER,
    _register_row("Mueller, Maria", "14 Feb", "1867 Arzis", "Johann", "Quellenfeld, Christina", "1766533/1", "14"),
    _register_row("Mueller, Maria", "2 Mar", "1871 Arzis", "Wilhelm", "Woltdammmann, Rosina", "1766533/1", "15"),
    _register_row("Mueller, Maria", "5 Apr", "1878 Arzis", "Georg", "Dornfeld, Justine", "1766533/1", "16"),
    _register_row("Mueller, Maria", "3 Jun", "1929 Arzis", "Sterbweiderich", "Steinmark, Anna", "1766533/1", "17"),
    _register_row("Kessler, Magdalene", "15 Jul", "1860 Arzis", "Sterbweiderich", "Weber, Christina", "2766533/1", "18"),
]) + "\n"

# The four death years the S02 split must keep apart; "3 Jun 1929" is the
# one the reviewer's fused-mother recall claims.
_FUSED_MOTHER_DEATH_YEARS = ("14 Feb 1867", "2 Mar 1871", "5 Apr 1878", "3 Jun 1929")


def _sha1_name(url: str) -> str:
    """The documents-store file key, sha1(url) + '.json' (the
    review_export._document_filename convention)."""
    return f"{hashlib.sha1(url.encode('utf-8')).hexdigest()}.json"


def _doc_entry(url: str, text: str) -> dict:
    return {
        "url": url, "kind": "document", "document": _sha1_name(url),
        "truncated": False, "stored_chars": len(text), "full_chars": len(text),
    }


def _hand_death_export(tmp_path: Path, *, documents: list[dict], texts: dict,
                       people: list[dict],
                       relationships: list[dict] | None = None,
                       subject: dict | None = None) -> dict:
    """A hand-built review export: index JSON plus a ``docs/`` store of
    sha1-named document files (the test_review_harness._hand_recall_index
    precedent).  The corpus reproduces the death-data fusion cases the
    CLI's single subject never produces.  ``subject`` is the export's one
    crawl subject (defaults to the S01 anchor Sterbweiderich Weber)."""
    index = {
        "schema_version": 1,
        "subject": subject or {"given": "Sterbweiderich", "surname": "Weber"},
        "documents_dir": "docs",
        "people": people,
        "relationships": relationships or [],
        "marriages": [],
        "documents": documents,
    }
    index_path = tmp_path / "death_recall_review.json"
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    if texts:
        docs_dir = tmp_path / "docs"
        docs_dir.mkdir(exist_ok=True)
        for url, text in texts.items():
            (docs_dir / _sha1_name(url)).write_text(
                json.dumps({
                    "url": url, "kind": "document", "text": text,
                    "truncated": False, "stored_chars": len(text),
                    "full_chars": len(text),
                }, ensure_ascii=False, sort_keys=True) + "\n",
                encoding="utf-8",
            )
    return {"index_path": index_path, "index": index}


def _case_by_fact_id(report: rh.HarnessReport, fact_id: str) -> rh.HarnessCase:
    matches = [case for case in report.cases if case.fact_id == fact_id]
    assert len(matches) == 1, f"expected exactly one case for {fact_id!r}"
    return matches[0]


def test_fused_spouse_recall_now_found(tmp_path: Path):
    """The reviewer's "fused spouse" recall -- Maria Mueller, Sterbweiderich
    Weber's wife, whose 3 Jun 1928 marriage the fused infant death (1890)
    refused -- flips still_missing -> now_found on an offline whole-graph
    replay.  The current engine's death-before-birth split keeps the
    infant's death off the adult, so check_marriage accepts the marriage
    and the replay records the previously-absent spouse edge."""
    hand = _hand_death_export(
        tmp_path,
        documents=[
            _doc_entry(_DEATH_BEFORE_BIRTH_ADULT_URL, _DEATH_BEFORE_BIRTH_ADULT_DOC),
            _doc_entry(_DEATH_BEFORE_BIRTH_INFANT_URL, _DEATH_BEFORE_BIRTH_INFANT_DOC),
        ],
        texts={
            _DEATH_BEFORE_BIRTH_ADULT_URL: _DEATH_BEFORE_BIRTH_ADULT_DOC,
            _DEATH_BEFORE_BIRTH_INFANT_URL: _DEATH_BEFORE_BIRTH_INFANT_DOC,
        },
        # The anchor only; the export deliberately carries NO spouse
        # relationship/marriage (the reviewer's report is exactly that the
        # export does not show it -- a stored edge would answer
        # already-present, never now_found).
        people=[
            {"id": "P1", "primary_given": "Sterbweiderich",
             "primary_surname": "Weber", "facts": []},
        ],
    )

    store = VerdictStore.for_index(hand["index_path"])
    rec = store.record_recall_person(
        given="Maria", surname="Mueller", relation="spouse",
        anchor_person_id="P1",
        comment="Sterbweiderich's wife Maria, whose marriage the fused infant death refused",
    )

    report = rh.run_harness(hand["index_path"])
    case = _case_by_fact_id(report, rec["fact_id"])
    assert case.status == rh.STATUS_NOW_FOUND, (case.status, case.reason)
    assert case.kind == "recall"
    assert case.verdict == "missing"
    assert case.reason is None, "a now-found answer needs no gate"
    assert case.field is None and case.value is None, (
        "the person-kind report's name parts never enter the case"
    )
    # Counts move: still_missing 0, now_found 1.
    assert report.counts["missing"] == 1
    assert report.counts["still_missing"] == 0
    assert report.counts["now_found"] == 1
    assert report.counts["unreplayable"] == 0

    # The replay itself: the spouse edge is a real stored relationship and
    # the name splits into adult + infant.
    export = rh.load_review_export(hand["index_path"])
    replay = review_replay.replay_graph(export)
    table = rh.load_variant_table()
    Sterbweiderich_key = rh.person_identity_key("Sterbweiderich", "Weber", table)
    maria_key = rh.person_identity_key("Maria", "Mueller", table)

    pair = frozenset((Sterbweiderich_key, maria_key))
    assert "spouse" in replay.edge_types_by_pair[pair], (
        "the replayed graph must carry the adult Sterbweiderich <-> Maria spouse edge"
    )
    assert replay.identity_key_counts[Sterbweiderich_key] == 2, (
        "the death-before-birth split must leave adult + infant as two distinct nodes"
    )

    # The split-off infant carries the fixed "Identity kept distinct" note,
    # and the note embeds no real name (INV-05: it is a fixed string).
    split_notes = [
        note
        for person in replay.graph.people()
        if replay.person_keys[person.id] == Sterbweiderich_key
        for note in person.notes
        if note.startswith("Identity kept distinct")
    ]
    assert len(split_notes) == 1, (
        f"exactly one split node must carry the identity note, got {split_notes!r}"
    )
    note = split_notes[0]
    assert _IDENTITY_KEPT_DISTINCT_NOTE in note
    for name in ("Sterbweiderich", "Weber", "Maria", "Mueller", "Jakob",
                 "Woltdammmann", "Wilhelmine"):
        assert name not in note, f"a split note must not embed a name, got: {note!r}"


def test_fused_mother_recall_now_found(tmp_path: Path):
    """The reviewer's "fused mother" recall -- the d. 1929 Maria Mueller
    whose death data first-wins fusion lost onto the d. 1867 row -- flips
    still_missing -> now_found on an offline replay.  The S02 parent-pair
    split keeps the four same-named women apart, so the d. 3 Jun 1929
    death is a real replayed node attribute (MEM402).  A fact recall for
    an absent death year (1888) stays still_missing: the now_found is not
    a false positive."""
    hand = _hand_death_export(
        tmp_path,
        documents=[_doc_entry(_DEATH_REGISTER_URL, _DEATH_REGISTER_DOC)],
        texts={_DEATH_REGISTER_URL: _DEATH_REGISTER_DOC},
        # The fused Maria Mueller carrying the first-wins death year
        # (14 Feb 1867); the export deliberately lists no other woman --
        # the four distinct women exist only in the replayed graph.
        people=[
            {"id": "P1", "primary_given": "Maria", "primary_surname": "Mueller",
             "facts": [
                 {"field": "death_year", "value": "14 Feb 1867",
                  "fact_id": "P1/death_year"},
             ]},
        ],
        subject={"given": "Maria", "surname": "Mueller"},
    )

    store = VerdictStore.for_index(hand["index_path"])
    pos = store.record_recall_fact(
        person_id="P1", field="death_year", value="3 Jun 1929",
        comment="the d. 1929 woman whose death data first-wins fusion lost",
    )
    neg = store.record_recall_fact(
        person_id="P1", field="death_year", value="1888",
        comment="an absent death year: must stay still_missing (no false positive)",
    )

    report = rh.run_harness(hand["index_path"])

    pos_case = _case_by_fact_id(report, pos["fact_id"])
    assert pos_case.status == rh.STATUS_NOW_FOUND, (pos_case.status, pos_case.reason)
    assert pos_case.kind == "recall"
    assert pos_case.verdict == "missing"
    assert pos_case.reason is None, "a now-found answer needs no gate"
    assert pos_case.field == "death_year" and pos_case.value == "3 Jun 1929"

    neg_case = _case_by_fact_id(report, neg["fact_id"])
    assert neg_case.status == rh.STATUS_STILL_MISSING, (neg_case.status, neg_case.reason)
    assert neg_case.kind == "recall"
    assert neg_case.verdict == "missing"
    assert neg_case.reason is None, "a still-missing answer needs no gate"
    assert neg_case.field == "death_year" and neg_case.value == "1888"

    # Counts move: one now-found (the d. 1929 woman) and one still-missing
    # (the absent 1888 guard).
    assert report.counts["missing"] == 2
    assert report.counts["still_missing"] == 1
    assert report.counts["now_found"] == 1
    assert report.counts["unreplayable"] == 0

    # The replay: four distinct Maria Mueller nodes carry the four death
    # years (the S02 parent-pair split), and the d. 3 Jun 1929 death is a
    # real replayed node attribute (MEM402).  The bare default subject
    # node carries no death data and is not one of the four women.
    export = rh.load_review_export(hand["index_path"])
    replay = review_replay.replay_graph(export)
    table = rh.load_variant_table()
    maria_key = rh.person_identity_key("Maria", "Mueller", table)

    maria_death_nodes = [
        person
        for person in replay.graph.people()
        if replay.person_keys[person.id] == maria_key and person.death_year is not None
    ]
    assert len(maria_death_nodes) == 4, (
        f"the parent-pair split must yield four distinct deceased women, "
        f"got {[p.death_year for p in maria_death_nodes]}"
    )
    assert {p.death_year for p in maria_death_nodes} == set(_FUSED_MOTHER_DEATH_YEARS), (
        f"each node must carry its own death year, got "
        f"{[p.death_year for p in maria_death_nodes]}"
    )
    assert len({p.id for p in maria_death_nodes}) == 4, (
        "the four women must be four distinct nodes"
    )
    # The d. 3 Jun 1929 death is a real replayed node attribute (MEM402).
    d1929 = [p for p in maria_death_nodes if p.death_year == "3 Jun 1929"]
    assert len(d1929) == 1, (
        f"exactly one replayed Maria Mueller must carry the 3 Jun 1929 death, "
        f"got {[p.death_year for p in maria_death_nodes]}"
    )

    # Every split node carries the fixed "Identity kept distinct" note,
    # which embeds no name at all (INV-05: the note is a fixed string,
    # never a name or parent dump).
    for node in maria_death_nodes:
        assert _IDENTITY_KEPT_DISTINCT_NOTE in node.notes, node.notes
        for note in node.notes:
            for name in ("Maria", "Mueller", "Johann", "Wilhelm", "Georg",
                         "Sterbweiderich", "Quellenfeld", "Woltdammmann", "Dornfeld",
                         "Steinmark"):
                assert name not in note, (
                    f"a split note must not embed a name, got: {note!r}"
                )
