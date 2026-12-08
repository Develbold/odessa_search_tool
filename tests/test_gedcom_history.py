"""GEDCOM history snapshots: dated, sha-tagged copies in <output_dir>/history/.

The CLI stamps every GEDCOM with the producing tool's SHA (in the header) and
copies each variant into a dated history directory so successive runs of the
tool can be diffed. These tests pin the pure filename derivation, the byte-
for-byte copy, and the end-to-end CLI behaviour (full + linked snapshots on a
default run, header stamp present, no kinship snapshot unless the flag is set).

All names are synthetic (Mustermann), matching tests/test_gedcom_kinship_cli.py
(INV-05).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from odessa_tool import cli
from odessa_tool.cli import _history_snapshot_name, _write_history_snapshot
from odessa_tool.graph import PersonGraph
from odessa_tool.models import Evidence, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.version import tool_sha

VARIANTS = load_variant_table()

_ROOT_GIVEN = "Karl"
_ROOT_SURNAME = "Mustermann"
_FULL_NAME = "Mustermann_Karl.ged"
_LINKED_NAME = "Mustermann_Karl_linked.ged"

_SNAPSHOT_RE = re.compile(
    r"^(?P<stem>\S+)_\d{4}-\d{2}-\d{2}-\d{4}_[0-9a-f]{12}\.ged$"
)


# --- pure filename derivation -------------------------------------------------
def test_history_snapshot_name_shape() -> None:
    assert _history_snapshot_name(
        "Stumpp_Karl", "2026-12-05-1432", "a" * 40,
    ) == "Stumpp_Karl_2026-12-05-1432_aaaaaaaaaaaa.ged"


def test_history_snapshot_name_shortens_sha_to_twelve() -> None:
    # A 40-char sha contributes only its first 12 chars to the filename.
    name = _history_snapshot_name("Stumpp_Karl", "2026-12-05-1432", "0" * 40)
    assert name.endswith("_" + "0" * 12 + ".ged")


# --- byte-for-byte copy ------------------------------------------------------
def test_write_history_snapshot_copies_into_history_subdir(tmp_path: Path) -> None:
    src = tmp_path / "x.ged"
    src.write_text("0 HEAD\n1 SOUR odessa_tool\n0 TRLR\n", encoding="utf-8")

    dest = _write_history_snapshot(tmp_path, src, "x_2026-12-05-1432_abcdef012345.ged")

    assert dest == tmp_path / "history" / "x_2026-12-05-1432_abcdef012345.ged"
    assert dest.read_bytes() == src.read_bytes()


# --- CLI end-to-end ----------------------------------------------------------
def _rel(rel_type: str, a, b) -> Relationship:
    return Relationship(
        type=rel_type, person_a=a.id, person_b=b.id, confidence=0.9,
        evidence=Evidence(
            document_url="https://example.invalid/sheet.txt", search_name="test",
            category="", snippet_text="synthetic fixture edge", pattern_name="test",
        ),
    )


def _graph() -> PersonGraph:
    g = PersonGraph()
    root = g.get_or_create_person(_ROOT_GIVEN, _ROOT_SURNAME, VARIANTS, 0)
    parent = g.get_or_create_person("Friedrich", "Mustermann", VARIANTS, 0)
    g.add_relationship(_rel("parent-child", parent, root))
    return g


def _stub_crawl(monkeypatch) -> None:
    monkeypatch.setattr(cli, "run_crawl", lambda *a, **k: _graph())
    monkeypatch.setattr(cli, "confirm_robots_disclosure", lambda *a, **k: None)


def _run(tmp_path: Path, *extra: str) -> int:
    exit_code = cli.main([
        "--given", _ROOT_GIVEN, "--surname", _ROOT_SURNAME,
        "--contact", "test@example.invalid",
        "--output-dir", str(tmp_path), "--formats", "gedcom", "--yes", *extra,
    ])
    for handler in list(logging.getLogger("odessa").handlers):
        handler.close()
        logging.getLogger("odessa").removeHandler(handler)
    return exit_code


def _snapshots(tmp_path: Path) -> list[Path]:
    history = tmp_path / "history"
    return sorted(history.iterdir()) if history.is_dir() else []


def test_cli_writes_dated_snapshots_for_full_and_linked(tmp_path, monkeypatch):
    _stub_crawl(monkeypatch)
    assert _run(tmp_path) == 0

    snaps = _snapshots(tmp_path)
    stems = sorted(_SNAPSHOT_RE.match(p.name).group("stem") for p in snaps)
    assert stems == ["Mustermann_Karl", "Mustermann_Karl_linked"]

    # Each snapshot is a byte-for-byte copy of its source (header stamp intact).
    full_snap = next(p for p in snaps if p.name.startswith("Mustermann_Karl_"))
    linked_snap = next(p for p in snaps if p.name.startswith("Mustermann_Karl_linked_"))
    assert full_snap.read_bytes() == (tmp_path / _FULL_NAME).read_bytes()
    assert linked_snap.read_bytes() == (tmp_path / _LINKED_NAME).read_bytes()


def test_cli_stamps_the_header_with_the_tool_sha(tmp_path, monkeypatch):
    _stub_crawl(monkeypatch)
    assert _run(tmp_path) == 0

    text = (tmp_path / _FULL_NAME).read_text(encoding="utf-8")
    assert f"1 NOTE tool-sha {tool_sha()}" in text
    # The snapshot filename carries the same sha (shortened to 12 chars).
    snaps = _snapshots(tmp_path)
    assert any(tool_sha()[:12] in p.name for p in snaps)


def test_cli_writes_no_kinship_snapshot_without_the_flag(tmp_path, monkeypatch):
    _stub_crawl(monkeypatch)
    assert _run(tmp_path) == 0

    assert not any("kinship" in p.name for p in _snapshots(tmp_path))
