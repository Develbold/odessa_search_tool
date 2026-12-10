"""Measure the M090/S03 persistent extraction cache: a cold pass writes both
per-document artifacts, a fresh process loads them from disk instead of
recomputing them, and the two passes are byte-identical.

The two subject-independent extraction artifacts -- the per-document scan
blocks (``extraction._scan_blocks``) and the parsed family-group sheets
(``extraction._parsed_family_sheets``) -- are ``@lru_cache`` memos in a
process; S03 persists them under ``<cache_dir>/extraction_cache/`` keyed on
``(document_url, EXTRACTION_CACHE_VERSION, sha256(document_text))``. This
script answers the slice demo's question with a measured number: how many
artifacts a cold pass computes, how many a warm (new-process) pass loads
from disk, and whether the warm artifact is byte-identical to the cold one.

It is OFFLINE and RESPONSE-CACHE-FREE by construction: it never touches
``.odessa_cache``, never constructs ``PoliteSession`` or any HTTP session,
and never opens a network connection (``tests/test_measure_extraction_cache.py``
pins that by poisoning socket and by asserting the source imports no cache/
http module). The only filesystem it touches is a fresh
``tempfile.mkdtemp`` cache root it removes at exit -- the extraction cache
under test, nothing else.

It reuses the fully-offline in-process measurement pattern of
``scripts/measure_normalize_translate.py``, so it needs no warm response
cache: MEM1481 (no committed subject has warm response coverage) does not
block it.

The load is synthetic and name-free by construction (INV-05): every person
token is a base-26, four-letter, DIGIT-FREE numbered token
(``Givenaaaa``/``Surnameaaaa`` -- digits are rejected by extraction's own
name-shape check, which is why this script uses letters, the sibling
``scripts/measure_extraction_cost.py`` convention), place tokens come from
the reviewed place lexicon the fixtures use, and nothing is read from disk
or printed beyond integer counts. The corpus mixes the two document shapes
the two artifacts see: multi-role and multi-couple family-group-sheet blocks
(children/father/mother rows, a blanked parent surname cell, a whole-cell
migration remark, a dated migration fragment) and plain multi-paragraph
narrative/register-shaped text that parses to no family sheet.

Two passes over the SAME cache root, seeded identically:

1. cold -- empty temp cache root; every document computes both artifacts
   (``extraction_cache_stats()["miss"]`` counts one miss per artifact).
2. a fresh process is simulated by clearing ONLY the in-process memos, never
   the disk, and the corpus is replayed over the same root; every artifact
   must load from disk (``hit == 2 x documents``, ``miss == 0``) and its
   canonical serialization must match the cold pass byte-for-byte.

Output is exactly one name-free line::

    extraction_cache misses=<m> hits=<h> currsize=<c> byte_identical=<0|1>

``misses`` is the cold pass's disk-miss count, ``hits`` the warm pass's
disk-hit count, ``currsize`` the two artifact memos' combined live entry
count after the warm pass (2 per document), and ``byte_identical`` the
cold-vs-warm artifact comparison. The exit status is 0 only when the passes
are byte-identical, the cold pass missed exactly one entry per artifact, and
the warm pass hit every one of them with no misses and no corruption; an
empty corpus is an honest non-measurement (exit 1), never a vacuous pass.

Run:  python scripts/measure_extraction_cache.py
      python scripts/measure_extraction_cache.py --documents 8 --seed 90

Recorded measurement (M090/S03 T03) on this checkout's synthetic corpus --
48 documents at the default scale (24 family-group-sheet blocks across the
three shapes, 24 multi-paragraph narrative documents) over a fresh temp
cache root::

    extraction_cache misses=96 hits=96 currsize=96 byte_identical=1

That is 2 x 48 artifacts computed on the cold pass, all 96 loaded from disk
on the warm pass, zero misses and zero corrupt entries, and every warm
artifact byte-identical to its cold counterpart. The corpus is
deterministic, so these counts are stable across runs; no wall time is
recorded because this harness measures hit/miss accounting and byte
identity, not speed.

Known warm-run-only gap (observability, not correctness): the per-document
DEBUG counts emitted by ``_parsed_family_sheets``' compute path (emigration
remarks, blanked parent cells, remark-blanked name cells) are not re-emitted
on a disk hit, because the parse they count is skipped. The artifacts
themselves are byte-identical either way.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import NamedTuple

# Always import the odessa_tool that ships next to this script.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import odessa_tool.extraction as extraction

#: The two persisted artifacts, one disk entry each per document.
CACHE_ARTIFACTS = ("scan_blocks", "family_sheets")

#: Marker prefix for the temp cache root, so a leaked directory is greppable
#: and the cleanup test can assert nothing survives a run.
CACHE_DIR_PREFIX = "odessa_extraction_cache_measure_"

#: The reviewed place lexicon the fixtures use -- keeps the synthetic corpus
#: inside the same vocabulary as every other measurement/test fixture (INV-05).
_PLACES = ("Neu Arcis", "Friedenstal", "Arzis", "Kulm", "Sarata", "Kandel")

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _num(k: int) -> str:
    """Base-26 zero-padded four-letter rendering of a person index: 0 =
    'aaaa'. Deterministic, digit-free (extraction's name-shape check rejects
    digits) and unique across the whole index range."""
    out = ""
    for _ in range(4):
        out = chr(97 + (k % 26)) + out
        k //= 26
    return out


def _sn(k: int) -> str:
    return f"Surname{_num(k)}"


def _gv(k: int) -> str:
    return f"Given{_num(k)}"


def _date(day_index: int, year: int) -> str:
    """A deterministic day/month/year triple from one integer."""
    return (
        f"{(day_index % 28) + 1} "
        f"{_MONTHS[(day_index // 28) % 12]} {year}"
    )


def _sheet_document(index: int) -> str:
    """One synthetic family-group-sheet block, cycling three shapes:

    0. a single couple with two children (one carrying the whole-cell
       migration remark ``to <place>``), plus both grandparent rows;
    1. two couples in one block (a second ``husband:`` opens the next
       couple), each with a child, a dated migration fragment on the
       second child, and the second couple's parent rows;
    2. a single couple whose mother row has a blanked (placeholder)
       surname -- the ``blanked_parent_cells`` observability shape -- plus
       an ordinal-2 grandfather (``extra_grandparents``).
    """
    variant = index % 3
    place = _PLACES[index % len(_PLACES)]
    other = _PLACES[(index + 2) % len(_PLACES)]
    base = 10_000 + index * 100
    h, w = base, base + 1
    c1, c2 = base + 2, base + 3
    f, m = base + 4, base + 5
    h2, w2, c3, f2 = base + 6, base + 7, base + 8, base + 9
    born_h, born_w = 1840 + (index % 30), 1845 + (index % 25)
    born_c = 1870 + (index % 20)
    born_f, born_m = 1810 + (index % 20), 1815 + (index % 20)

    if variant == 0:
        return (
            f"husband:   {_sn(h)}  {_gv(h)}  {_date(index, born_h)} {place}\n"
            f"wife:      {_sn(w)}  {_gv(w)}  {_date(index + 1, born_w)} {place}"
            f"  m. {_date(index + 2, born_w + 20)} in {place}\n"
            f"children:                 {_gv(c1)}  {_date(index + 3, born_c)} {place}\n"
            f"children:                 {_gv(c2)}  to {other}\n"
            f"father:    {_sn(h)}  {_gv(f)}  {_date(index + 4, born_f)} {place}\n"
            f"mother:    {_sn(m)}  {_gv(m)}  {_date(index + 5, born_m)} {place}\n"
        )
    if variant == 1:
        return (
            f"husband:   {_sn(h)}  {_gv(h)}  {_date(index, born_h)} {place}\n"
            f"wife:      {_sn(w)}  {_gv(w)}  {_date(index + 1, born_w)} {place}\n"
            f"children:                 {_gv(c1)}  {_date(index + 3, born_c)} {place}\n"
            f"husband:   {_sn(h2)}  {_gv(h2)}  {_date(index + 6, born_h + 1)} {other}\n"
            f"wife:      {_sn(w2)}  {_gv(w2)}  {_date(index + 7, born_w + 1)} {other}\n"
            # Separate remarks field, so the birth cell parses and the DATED
            # migration fragment is read from the remarks column (M062/S01).
            f"children:                 {_gv(c3)}  "
            f"{_date(index + 8, born_c + 2)} {other}"
            f"   {born_c + 40} to {place}\n"
            f"father:    {_sn(h2)}  {_gv(f2)}  {_date(index + 9, born_f)} {other}\n"
            f"mother:    {_sn(m)}  {_gv(m)}  {_date(index + 5, born_m)} {other}\n"
        )
    return (
        f"husband:   {_sn(h)}  {_gv(h)}  {_date(index, born_h)} {place}\n"
        f"wife:      {_sn(w)}  {_gv(w)}  {_date(index + 1, born_w)} {place}\n"
        f"children:                 {_gv(c1)}  {_date(index + 3, born_c)} {place}\n"
        f"father:    {_sn(h)}  {_gv(f)}  {_date(index + 4, born_f)} {place}\n"
        f"father 2:  {_sn(f2)}  {_gv(f2)}  {_date(index + 6, born_f + 5)} {place}\n"
        # A blanked (placeholder) surname beside a usable given name: the
        # M075 ``blanked_parent_cells`` count the warm pass cannot re-emit.
        f"mother:    ___  {_gv(m)}  {_date(index + 5, born_m)} {place}\n"
    )


def _narrative_document(index: int) -> str:
    """Multi-paragraph narrative/register-shaped text: a parish header and
    two paragraphs of ``Surname, Given, born <date> in <place>`` lines. It
    parses to no family-group-sheet block (so the family-sheets artifact is
    a legitimate empty parse), but it is real multi-paragraph text for the
    scan-blocks artifact."""
    place = _PLACES[(index + 1) % len(_PLACES)]
    base = 60_000 + index * 50
    paragraphs: list[str] = [f"Parish register excerpt, {place}"]
    for paragraph in range(2):
        lines = []
        for offset in range(4):
            k = base + paragraph * 10 + offset
            lines.append(
                f"{_sn(k)}, {_gv(k)}, born "
                f"{_date(index + paragraph + offset, 1830 + (k % 60))} in {place}"
            )
        paragraphs.append("\n".join(lines))
    return "\n\n".join(paragraphs) + "\n"


def build_corpus(n_documents: int = 48, seed: int = 90) -> list[tuple[str, str]]:
    """A deterministic, name-free corpus of ``(document_url, document_text)``
    pairs: even ordinals are family-group-sheet blocks (all three shapes,
    seeded by ``seed`` so a different seed offsets the shape cycle), odd
    ordinals are multi-paragraph narrative text. Every document is distinct
    (its person-index base is its ordinal), so each one is a real cold miss.
    """
    documents: list[tuple[str, str]] = []
    for ordinal in range(n_documents):
        index = ordinal + (seed % 3)
        if ordinal % 2 == 0:
            text = _sheet_document(index)
        else:
            text = _narrative_document(index)
        documents.append((f"https://example.invalid/synth-doc-{ordinal:04d}.txt", text))
    return documents


class _Snapshot(NamedTuple):
    """One document's canonical artifacts plus the two shape counts the
    corpus-meaningfulness guard needs (a corpus that parses to nothing must
    not report a vacuous byte-identity pass)."""

    scan_blocks_json: str
    family_sheets_json: str
    parsed_sheets: int
    scan_lines: int


def _snapshot(
    document_text: str, document_url: str, cache_dir: Path | str
) -> _Snapshot:
    """Load (or compute) both artifacts for one document and freeze them in
    a canonical, name-free JSON form -- the form compared byte-for-byte
    between passes."""
    blocks = extraction._scan_blocks(document_text, document_url, cache_dir)
    parsed = extraction._parsed_family_sheets(document_text, document_url, cache_dir)
    return _Snapshot(
        scan_blocks_json=json.dumps(
            extraction._scan_blocks_to_dict(blocks), sort_keys=True
        ),
        family_sheets_json=json.dumps(
            extraction._parsed_family_sheets_to_dict(parsed), sort_keys=True
        ),
        parsed_sheets=sum(1 for _lines, sheet in parsed if sheet is not None),
        scan_lines=len(blocks[2]),
    )


def _artifacts_identical(cold: list[_Snapshot], warm: list[_Snapshot]) -> bool:
    """Byte-for-byte artifact comparison across the two passes."""
    if len(cold) != len(warm):
        return False
    return all(
        cold_snapshot.scan_blocks_json == warm_snapshot.scan_blocks_json
        and cold_snapshot.family_sheets_json == warm_snapshot.family_sheets_json
        for cold_snapshot, warm_snapshot in zip(cold, warm)
    )


def _clear_artifact_memos() -> None:
    """Drop the in-process memos only: the disk cache is what the warm pass
    must be served from, so it is deliberately left untouched."""
    extraction._segment_family_group_sheets.cache_clear()
    extraction._record_context_birth_data.cache_clear()
    extraction._parsed_family_sheets.cache_clear()
    extraction._scan_blocks.cache_clear()


def _memo_currsize() -> int:
    """Combined live entry count of the two artifact memos."""
    return (
        extraction._scan_blocks.cache_info().currsize
        + extraction._parsed_family_sheets.cache_info().currsize
    )


def _corpus_is_meaningful(cold: list[_Snapshot]) -> bool:
    """At least one family sheet really parsed and every document scanned to
    a non-empty line set -- so a byte-identity pass is a real measurement and
    not two passes over empty artifacts."""
    return bool(cold) and all(
        snapshot.scan_lines > 0 for snapshot in cold
    ) and sum(snapshot.parsed_sheets for snapshot in cold) > 0


def _exit_code(
    byte_identical: bool,
    meaningful: bool,
    cold_misses: int,
    warm_stats: dict[str, int],
    expected_artifacts: int,
) -> int:
    """0 only for a real, fully-warm, uncorrupted, byte-identical replay."""
    passed = (
        byte_identical
        and meaningful
        and expected_artifacts > 0
        and cold_misses == expected_artifacts
        and warm_stats.get("miss") == 0
        and warm_stats.get("corrupt") == 0
        and warm_stats.get("hit") == expected_artifacts
    )
    return 0 if passed else 1


def _measure(
    n_documents: int = 48,
    seed: int = 90,
    cache_dir: Path | str | None = None,
) -> dict:
    """Run the cold and warm passes and return the name-free record.

    ``cache_dir`` is for tests (an unusable root must fail loudly); by
    default a fresh temp root is created and removed here.
    """
    documents = build_corpus(n_documents, seed)
    created_root = cache_dir is None
    root = (
        Path(tempfile.mkdtemp(prefix=CACHE_DIR_PREFIX))
        if created_root
        else Path(cache_dir)
    )
    try:
        _clear_artifact_memos()
        extraction.reset_extraction_cache_stats()
        cold = [_snapshot(text, url, root) for url, text in documents]
        cold_stats = extraction.extraction_cache_stats()

        # A new process: drop the in-process memos, keep the disk entries.
        _clear_artifact_memos()
        extraction.reset_extraction_cache_stats()
        warm = [_snapshot(text, url, root) for url, text in documents]
        warm_stats = extraction.extraction_cache_stats()
        currsize = _memo_currsize()

        byte_identical = _artifacts_identical(cold, warm)
        meaningful = _corpus_is_meaningful(cold)
        expected_artifacts = len(documents) * len(CACHE_ARTIFACTS)
        return {
            "documents": len(documents),
            "expected_artifacts": expected_artifacts,
            "misses": cold_stats["miss"],
            "hits": warm_stats["hit"],
            "warm_misses": warm_stats["miss"],
            "corrupt": cold_stats["corrupt"] + warm_stats["corrupt"],
            "currsize": currsize,
            "parsed_sheets": sum(snapshot.parsed_sheets for snapshot in cold),
            "byte_identical": byte_identical,
            "meaningful": meaningful,
            "exit_code": _exit_code(
                byte_identical, meaningful, cold_stats["miss"], warm_stats,
                expected_artifacts,
            ),
        }
    finally:
        if created_root:
            shutil.rmtree(root, ignore_errors=True)
        _clear_artifact_memos()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--documents", type=int, default=48,
        help="synthetic documents in the corpus (default 48; the plan's "
             "30-60 range)",
    )
    parser.add_argument("--seed", type=int, default=90)
    args = parser.parse_args(argv)

    record = _measure(n_documents=args.documents, seed=args.seed)
    # Exactly one label+number line: name-free and paste-safe (INV-05).
    print(
        f"extraction_cache misses={record['misses']} "
        f"hits={record['hits']} "
        f"currsize={record['currsize']} "
        f"byte_identical={1 if record['byte_identical'] else 0}"
    )
    return record["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
