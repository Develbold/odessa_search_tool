"""Tests for scripts/m059_rewrite_dry_run.py -- M059 gate 2, the dry-run map.

Gate 2 of ``docs/m059-purge-scope.md`` says the rewrite must print a map of
what it intends to remove -- the in-scope blob ids, the in-scope commit-message
ids, every ref that moves and the confirmed blob's add/replace commits -- and
that the map must equal the committed inventory before anything mutates. These
tests pin both halves of that claim against throwaway git repositories built in
``tmp_path`` (never the project's own history, never its ``.gsd`` state):

  * the inventory parser reads the two fenced id blocks, refuses a headline /
    block count disagreement, a malformed token, a duplicate and a missing
    marker, and the measured-count table parser refuses a missing row;
  * the scope anchor parser reads the confirmed blob and its two commits and
    refuses a document that omits either;
  * the object-id resolver checks both resolution and object type, so a
    committed "blob id" that is really a commit is a stop condition;
  * the ref map marks the blob carrier and the backup ref as moving, leaves a
    quiet branch alone, and peels an annotated tag (``show-ref`` names the tag
    object, the commits live behind it);
  * ``--find-object`` plus tree inspection classifies exactly one add commit
    and one replace commit for the confirmed blob;
  * a fully matching map exits 0 and prints counts, ids and ref names only --
    never a matched token, a path or blob content;
  * drift is a stop condition (exit 1): an extra inventory id, a carrier ref
    that no longer moves, a missing required ref, a malformed document and a
    wedged git (zero timeout) all fail loudly instead of rewriting;
  * a missing document path and a non-repository are usage errors (exit 2);
  * an absent or empty watchlist is the scanner's loud skip (exit 0), so a
    fresh clone is never silently treated as clean;
  * the run is read-only over refs;
  * a drift guard pins the confirmed blob and its two commits in the tracked
    scope document, and pins the tracked inventory to its 40/48 baseline.

The repositories here carry only the invented word "fixture" plus the
scanner's own synthetic canary; no real personal data appears in this file or
in anything it writes.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = REPO_ROOT / "scripts" / "m059_rewrite_dry_run.py"
INVENTORY_DOC = REPO_ROOT / "docs" / "m059-purge-inventory.md"
SCOPE_DOC = REPO_ROOT / "docs" / "m059-purge-scope.md"


def _load():
    spec = importlib.util.spec_from_file_location(
        "m059_rewrite_dry_run_under_test", _SCRIPT
    )
    assert spec is not None and spec.loader is not None, (
        f"the dry-run gate tool must exist at {_SCRIPT}"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load()

# The scanner's own synthetic canary: it is already part of the tracked scanner
# source, is not a real identifier, and is not in any operator watchlist.
CANARY = mod.load_scanner().SELF_TEST_CANARY

# --------------------------------------------------------------------- helpers

_IDENTITY = {
    "GIT_AUTHOR_NAME": "Fixture",
    "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
    "GIT_COMMITTER_NAME": "Fixture",
    "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
}

# Inherited repository-selecting variables would redirect the synthetic repos.
_DROP_ENV = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
)


def _env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in _DROP_ENV}
    env.update(_IDENTITY)
    # A developer's global config must not leak branch names, hooks, identity or
    # commit-message templates into the synthetic repositories.
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


@pytest.fixture(autouse=True)
def _sanitized_git_environment(monkeypatch):
    """In-process git calls must see the same clean environment as the CLI."""
    for key in _DROP_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")


def _git(cwd, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, env=_env()
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc


def _rev(repo: Path, rev: str) -> str:
    return _git(repo, "rev-parse", rev).stdout.strip()


@dataclass(frozen=True)
class Fixture:
    """One synthetic repository plus the ids its documents must quote."""

    root: Path
    watchlist: Path
    inventory: Path
    scope: Path
    seed_commit: str
    anchor_blob: str
    anchor_add: str
    anchor_remove: str
    backup_commit: str
    quiet_commit: str


def _inventory_text(
    blobs,
    commits,
    *,
    declared_blobs=None,
    declared_commits=None,
    history=(1, 1),
    messages=(3, 3),
    all_objects=(1, 1),
) -> str:
    """The inventory's shape: a counts table plus the two fenced id blocks."""
    if declared_blobs is None:
        declared_blobs = len(blobs)
    if declared_commits is None:
        declared_commits = len(commits)

    def wrap(ids) -> str:
        return "\n".join(
            " ".join(ids[index : index + 6]) for index in range(0, len(ids), 6)
        )

    lines = [
        "# M059 purge inventory (synthetic fixture)",
        "",
        "| surface | hits | distinct sources | matched directives | assertions |",
        "| --- | --- | --- | --- | --- |",
        "| `--tree` | 0 | 0 files | — | n/a |",
        f"| `--history` (reachable blobs) | {history[0]} | {history[1]} blobs "
        "| `FAM-1` | 0 failed |",
        f"| `--messages` (reachable commit messages) | {messages[0]} | "
        f"{messages[1]} commits | `FAM-1` | 0 failed |",
        f"| `--all-objects` (every object, report-only) | {all_objects[0]} | "
        f"{all_objects[1]} blobs | same as `--history` | n/a |",
        "",
        f"The {declared_blobs} in-scope blob ids:",
        "",
        "```",
        wrap(blobs),
        "```",
        "",
        f"The {declared_commits} in-scope commit ids:",
        "",
        "```",
        wrap(commits),
        "```",
        "",
    ]
    return "\n".join(lines)


def _scope_text(blob12: str, added: str, replaced: str) -> str:
    return "\n".join(
        [
            "# M059 purge scope (synthetic fixture)",
            "",
            "## 1. In scope",
            "",
            f"4. **The confirmed full-name blob `{blob12}`.** Path",
            "   `fixture/anchor.txt`: added by",
            f"   `{added}`, replaced by",
            f"   `{replaced}`.",
            "",
            "5. It is reachable only from `refs/heads/milestone/M074`.",
            "6. `refs/heads/pre-history-rewrite-backup` carries the message surface.",
            "",
        ]
    )


def _write_inventory(fixture: Fixture, text: str) -> Path:
    fixture.inventory.write_text(text, encoding="utf-8")
    return fixture.inventory


def _write_default_inventory(fixture: Fixture) -> None:
    _write_inventory(
        fixture,
        _inventory_text(
            [fixture.anchor_blob[:12]],
            [
                fixture.anchor_add[:12],
                fixture.anchor_remove[:12],
                fixture.backup_commit[:12],
            ],
        ),
    )


@pytest.fixture
def fixture(tmp_path: Path) -> Fixture:
    """A synthetic checkout whose map is green by construction.

    main:   seed commit (no watchlist hit)
    M074:   add anchor.txt (blob + message hit), then remove it (message hit) --
            the blob stays reachable through the add commit's tree, which is
            exactly the real confirmed-blob shape; an annotated tag rides on
            the tip so the ref map has to peel it.
    backup: one commit whose message carries the canary (no blob hit).
    quiet:  one commit with neither.
    """
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / ".gitignore").write_text("ignored/\n", encoding="utf-8")
    (root / "README.md").write_text("fixture content\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture seed")
    seed = _rev(root, "HEAD")

    _git(root, "checkout", "-q", "-b", "milestone/M074")
    (root / "anchor.txt").write_text(
        f"fixture canary payload {CANARY}\n", encoding="utf-8"
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"fixture add {CANARY}")
    anchor_add = _rev(root, "HEAD")
    anchor_blob = _rev(root, "HEAD:anchor.txt")
    _git(root, "rm", "-q", "anchor.txt")
    _git(root, "commit", "-q", "-m", f"fixture remove {CANARY}")
    anchor_remove = _rev(root, "HEAD")
    _git(root, "tag", "-a", "fixture-tag", "-m", "fixture tag", anchor_remove)

    _git(root, "checkout", "-q", "main")
    _git(root, "checkout", "-q", "-b", "pre-history-rewrite-backup")
    (root / "note.txt").write_text("fixture note\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"fixture backup note {CANARY}")
    backup_commit = _rev(root, "HEAD")

    _git(root, "checkout", "-q", "main")
    _git(root, "checkout", "-q", "-b", "quiet")
    (root / "other.txt").write_text("harmless fixture\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture quiet")
    quiet_commit = _rev(root, "HEAD")
    _git(root, "checkout", "-q", "main")

    watchlist = root / "watchlist.txt"
    watchlist.write_text(f"uni:{CANARY}\n", encoding="utf-8")
    inventory = root / "docs" / "m059-purge-inventory.md"
    scope = root / "docs" / "m059-purge-scope.md"
    inventory.parent.mkdir(parents=True, exist_ok=True)

    built = Fixture(
        root=root,
        watchlist=watchlist,
        inventory=inventory,
        scope=scope,
        seed_commit=seed,
        anchor_blob=anchor_blob,
        anchor_add=anchor_add,
        anchor_remove=anchor_remove,
        backup_commit=backup_commit,
        quiet_commit=quiet_commit,
    )
    _write_default_inventory(built)
    scope.write_text(
        _scope_text(anchor_blob[:12], anchor_add, anchor_remove), encoding="utf-8"
    )
    return built


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *args],
        capture_output=True,
        text=True,
        env=_env(),
    )


def _dry_run(fixture: Fixture):
    return mod.run_dry_run(
        fixture.root,
        watchlist=fixture.watchlist,
        inventory=fixture.inventory,
        scope=fixture.scope,
    )


# ------------------------------------------------------- inventory id parser


def test_parse_inventory_ids_reads_the_two_fenced_blocks():
    blobs = ["21273eb5ef3d", "4a3f2ce1dfa9"]
    commits = ["04eff7c664b1", "177753083251", "1bcccbe5d99f"]

    ids = mod.parse_inventory_ids(_inventory_text(blobs, commits))

    assert ids.blobs == tuple(sorted(blobs))
    assert ids.commits == tuple(sorted(commits))
    assert ids.declared_blobs == 2
    assert ids.declared_commits == 3


def test_parse_inventory_ids_wraps_many_ids_across_lines():
    blobs = [f"{index:012x}" for index in range(40)]
    commits = [f"{index:012x}" for index in range(100, 148)]

    ids = mod.parse_inventory_ids(_inventory_text(blobs, commits))

    assert len(ids.blobs) == 40
    assert len(ids.commits) == 48
    assert ids.declared_blobs == 40
    assert ids.declared_commits == 48


def test_parse_inventory_ids_rejects_headline_block_count_drift():
    with pytest.raises(mod.DocumentError, match="headline says 3"):
        mod.parse_inventory_ids(
            _inventory_text(
                ["21273eb5ef3d", "4a3f2ce1dfa9"],
                ["04eff7c664b1"],
                declared_blobs=3,
            )
        )


def test_parse_inventory_ids_rejects_malformed_tokens():
    with pytest.raises(mod.DocumentError, match="not a 12-hex object id"):
        mod.parse_inventory_ids(
            _inventory_text(["21273eb5ef3d", "zzzzzzzzzzzz"], ["04eff7c664b1"])
        )
    with pytest.raises(mod.DocumentError, match="not a 12-hex object id"):
        mod.parse_inventory_ids(
            _inventory_text(["21273eb5ef3d", "4a3f2ce1dfa9f"], ["04eff7c664b1"])
        )


def test_parse_inventory_ids_rejects_duplicates():
    with pytest.raises(mod.DocumentError, match="repeats an object id"):
        mod.parse_inventory_ids(
            _inventory_text(
                ["21273eb5ef3d", "21273eb5ef3d"],
                ["04eff7c664b1"],
                declared_blobs=1,
            )
        )


def test_parse_inventory_ids_rejects_missing_markers():
    with pytest.raises(mod.DocumentError, match="in-scope blob ids"):
        mod.parse_inventory_ids("no markers here\n")
    with pytest.raises(mod.DocumentError, match="in-scope commit ids"):
        mod.parse_inventory_ids(
            "The 1 in-scope blob ids:\n\n```\n21273eb5ef3d\n```\n"
        )


def test_parse_inventory_ids_rejects_unterminated_block():
    with pytest.raises(mod.DocumentError, match="unterminated"):
        mod.parse_inventory_ids(
            "The 1 in-scope blob ids:\n\n```\n21273eb5ef3d\n```\n"
            "The 1 in-scope commit ids:\n\n```\n04eff7c664b1\n"
        )


def test_parse_inventory_counts_reads_the_three_rows():
    counts = mod.parse_inventory_counts(
        _inventory_text(
            ["21273eb5ef3d"],
            ["04eff7c664b1"],
            history=(125, 40),
            messages=(123, 48),
            all_objects=(125, 40),
        )
    )

    assert (counts.history_hits, counts.history_sources) == (125, 40)
    assert (counts.message_hits, counts.message_sources) == (123, 48)
    assert (counts.all_object_hits, counts.all_object_sources) == (125, 40)


@pytest.mark.parametrize("dropped", ["--history", "--messages", "--all-objects"])
def test_parse_inventory_counts_rejects_a_missing_row(dropped):
    text = "\n".join(
        line
        for line in _inventory_text(["21273eb5ef3d"], ["04eff7c664b1"]).splitlines()
        if dropped not in line
    )

    with pytest.raises(mod.DocumentError, match="inventory table has no"):
        mod.parse_inventory_counts(text)


# ---------------------------------------------------------- scope anchor parser


def test_parse_scope_anchor_reads_the_blob_and_two_commits():
    added = "c1684aa80724916d99fc4b9e5f215a1781612194"
    replaced = "2fb2eda6582e0878f46a3e019bf85107dfdf06f9"

    anchor = mod.parse_scope_anchor(_scope_text("32145bd3cedd", added, replaced))

    assert anchor.blob == "32145bd3cedd"
    assert anchor.added == added
    assert anchor.replaced == replaced


def test_parse_scope_anchor_rejects_a_document_that_omits_a_commit():
    text = _scope_text(
        "32145bd3cedd",
        "c1684aa80724916d99fc4b9e5f215a1781612194",
        "2fb2eda6582e0878f46a3e019bf85107dfdf06f9",
    )
    without_replaced = "\n".join(
        line for line in text.splitlines() if "replaced by" not in line
    )

    with pytest.raises(mod.DocumentError, match="replaced by"):
        mod.parse_scope_anchor(without_replaced)
    with pytest.raises(mod.DocumentError, match="confirmed blob id"):
        mod.parse_scope_anchor("## 1. In scope\n\nnothing to see\n")


# ------------------------------------------------------------- object ids


def test_resolve_object_ids_checks_resolution_and_type(fixture):
    resolved, problems = mod.resolve_object_ids(
        fixture.root, [fixture.anchor_blob[:12]], "blob", "in-scope blob"
    )
    assert problems == []
    assert resolved == {fixture.anchor_blob[:12]: fixture.anchor_blob}

    wrong_type, problems = mod.resolve_object_ids(
        fixture.root, [fixture.anchor_add[:12]], "blob", "in-scope blob"
    )
    assert wrong_type == {}
    assert problems and "expected blob" in problems[0]

    missing, problems = mod.resolve_object_ids(
        fixture.root, ["0123456789ab"], "blob", "in-scope blob"
    )
    assert missing == {}
    assert problems and "does not resolve" in problems[0]


# ---------------------------------------------------------------- ref movement


def test_refs_that_move_marks_carrier_backup_and_peels_the_tag(fixture):
    movements, failures = mod.refs_that_move(
        fixture.root,
        [fixture.anchor_blob],
        [fixture.anchor_add, fixture.anchor_remove, fixture.backup_commit],
    )

    assert failures == []
    by_name = {movement.refname: movement for movement in movements}
    carrier = by_name["refs/heads/milestone/M074"]
    assert (carrier.commit_hits, carrier.blob_hits) == (2, 1)
    assert carrier.moves is True
    backup = by_name["refs/heads/pre-history-rewrite-backup"]
    assert (backup.commit_hits, backup.blob_hits) == (1, 0)
    assert backup.moves is True
    quiet = by_name["refs/heads/quiet"]
    assert (quiet.commit_hits, quiet.blob_hits) == (0, 0)
    assert quiet.moves is False
    assert by_name["refs/heads/main"].moves is False
    # show-ref names the annotated tag object; rev-list peels it to the commits.
    assert by_name["refs/tags/fixture-tag"].commit_hits == 2


def test_refs_that_move_with_no_commit_ids_keeps_the_blob_surface(fixture):
    """The blob set stands alone: the carrier still moves with no message hits."""
    movements, failures = mod.refs_that_move(
        fixture.root, [fixture.anchor_blob], []
    )

    assert failures == []
    by_name = {movement.refname: movement for movement in movements}
    assert by_name["refs/heads/milestone/M074"].blob_hits == 1
    assert all(movement.commit_hits == 0 for movement in movements)


def test_refs_that_move_records_an_unwalkable_ref(fixture, monkeypatch):
    """A ref that cannot be walked is a recorded failure, not a traceback."""
    real_reachable_objects = mod.reachable_objects

    def failing_reachable_objects(repo, refname):
        if refname == "refs/heads/quiet":
            raise RuntimeError("fixture walk failure")
        return real_reachable_objects(repo, refname)

    monkeypatch.setattr(mod, "reachable_objects", failing_reachable_objects)

    movements, failures = mod.refs_that_move(
        fixture.root, [fixture.anchor_blob], []
    )

    assert len(failures) == 1
    assert "cannot walk refs/heads/quiet: fixture walk failure" in failures[0]
    by_name = {movement.refname: movement for movement in movements}
    assert by_name["refs/heads/quiet"].moves is False
    # The other refs are still mapped; one broken ref does not truncate the map.
    assert by_name["refs/heads/milestone/M074"].blob_hits == 1


# ------------------------------------------------------- confirmed-blob probe


def test_find_object_commits_classifies_the_add_and_the_replace(fixture):
    anchor = mod.Anchor(
        fixture.anchor_blob[:12], fixture.anchor_add, fixture.anchor_remove
    )

    resolution = mod.resolve_anchor(fixture.root, anchor)

    assert resolution.blob == fixture.anchor_blob
    assert resolution.added == fixture.anchor_add
    assert resolution.removed == fixture.anchor_remove
    assert {entry.role for entry in resolution.commits} == {"add", "remove"}
    assert len(resolution.commits) == 2


def test_find_object_commits_is_empty_for_an_untouched_object(fixture):
    # The README blob is added once by the seed commit: one add, no remove.
    readme_blob = _rev(fixture.root, f"{fixture.seed_commit}:README.md")
    anchor = mod.Anchor(readme_blob[:12], fixture.anchor_add, fixture.anchor_remove)

    resolution = mod.resolve_anchor(fixture.root, anchor)

    assert resolution.added == fixture.seed_commit
    assert resolution.removed is None


# ------------------------------------------------------------- measurement


def test_measure_surfaces_matches_the_scanner_gates(fixture, monkeypatch):
    """Our plumbing must select the same objects the scanner's own modes do."""
    scanner = mod.load_scanner()
    watchlist = scanner.load_watchlist(fixture.watchlist)
    assert watchlist is not None

    ours = mod.measure_surfaces(fixture.root, watchlist, scanner)

    monkeypatch.chdir(fixture.root)
    history = scanner.scan_history(watchlist)
    messages = scanner.scan_messages(watchlist)
    all_objects = scanner.scan_all_objects(watchlist)

    assert ours.history_hits == len(history)
    assert set(ours.history_blobs) == {hit.source.split(":", 1)[1] for hit in history}
    assert ours.message_hits == len(messages)
    assert set(ours.message_commits) == {
        hit.source.split(":", 1)[1] for hit in messages
    }
    assert ours.all_object_hits == len(all_objects)
    assert set(ours.all_object_blobs) == {
        hit.source.split(":", 1)[1] for hit in all_objects
    }
    assert ours.unreachable_residue == ()


# ------------------------------------------------------------ the whole gate


def test_dry_run_is_green_on_a_matching_fixture(fixture):
    report = _dry_run(fixture)

    assert report.ok, report.failures
    assert report.skipped is False
    assert report.history_counts_match is True
    assert report.message_counts_match is True
    assert report.all_object_counts_match is True
    assert report.blob_ids_match is True
    assert report.commit_ids_match is True
    assert report.measurement is not None
    assert report.measurement.unreachable_residue == ()
    assert report.anchor_resolution is not None
    assert report.anchor_resolution.added == fixture.anchor_add
    assert report.anchor_resolution.removed == fixture.anchor_remove
    assert report.refs_total == 5  # main, M074, backup, quiet, annotated tag
    carrier = report.movement("refs/heads/milestone/M074")
    assert carrier is not None and (carrier.commit_hits, carrier.blob_hits) == (2, 1)

    summary = "\n".join(mod.format_report(report))
    assert CANARY not in summary
    assert "fixture content" not in summary
    assert "anchor.txt" not in summary


def test_dry_run_is_read_only_over_refs(fixture):
    before = _git(fixture.root, "show-ref").stdout

    report = _dry_run(fixture)

    assert report.ok, report.failures
    assert _git(fixture.root, "show-ref").stdout == before


def test_inventory_blob_drift_is_a_stop_condition(fixture):
    _write_inventory(
        fixture,
        _inventory_text(
            [fixture.anchor_blob[:12], fixture.seed_commit[:12]],
            [
                fixture.anchor_add[:12],
                fixture.anchor_remove[:12],
                fixture.backup_commit[:12],
            ],
            declared_blobs=2,
            history=(1, 2),
        ),
    )

    report = _dry_run(fixture)

    assert report.ok is False
    assert any(
        "recorded in the inventory is not a live hit" in failure
        and fixture.seed_commit[:12] in failure
        for failure in report.failures
    )
    assert mod.main(
        [
            "--repo",
            str(fixture.root),
            "--watchlist",
            str(fixture.watchlist),
            "--inventory",
            str(fixture.inventory),
            "--scope",
            str(fixture.scope),
        ]
    ) == 1


def test_inventory_count_drift_is_a_stop_condition(fixture):
    _write_inventory(
        fixture,
        _inventory_text(
            [fixture.anchor_blob[:12]],
            [
                fixture.anchor_add[:12],
                fixture.anchor_remove[:12],
                fixture.backup_commit[:12],
            ],
            history=(7, 1),
        ),
    )

    report = _dry_run(fixture)

    assert report.ok is False
    assert report.history_counts_match is False
    assert any("--history measured" in failure for failure in report.failures)


def test_carrier_ref_that_does_not_move_is_a_stop_condition(fixture):
    _git(fixture.root, "branch", "-f", "milestone/M074", "main")

    report = _dry_run(fixture)

    assert report.ok is False
    assert any(
        "required ref does not move under the rewrite: refs/heads/milestone/M074"
        in failure
        for failure in report.failures
    )


def test_missing_required_ref_is_a_stop_condition(fixture):
    _git(fixture.root, "branch", "-D", "pre-history-rewrite-backup")

    report = _dry_run(fixture)

    assert report.ok is False
    assert any(
        "required ref is not present in show-ref: "
        "refs/heads/pre-history-rewrite-backup" in failure
        for failure in report.failures
    )


def test_anchor_with_a_different_add_commit_is_a_stop_condition(fixture):
    """The scope must name the commit that actually adds the confirmed blob."""
    readme_blob = _rev(fixture.root, f"{fixture.seed_commit}:README.md")
    _write_inventory(
        fixture,
        _inventory_text(
            [fixture.anchor_blob[:12], readme_blob[:12]],
            [
                fixture.anchor_add[:12],
                fixture.anchor_remove[:12],
                fixture.backup_commit[:12],
            ],
            history=(2, 2),
        ),
    )
    fixture.scope.write_text(
        _scope_text(readme_blob[:12], fixture.anchor_add, fixture.anchor_remove),
        encoding="utf-8",
    )

    report = _dry_run(fixture)

    assert report.ok is False
    assert any(
        f"confirmed blob {readme_blob[:12]} is added by"
        in failure
        for failure in report.failures
    )


def test_malformed_inventory_is_a_stop_not_a_traceback(fixture):
    _write_inventory(fixture, "# fixture inventory with no markers\n")

    assert mod.main(
        [
            "--repo",
            str(fixture.root),
            "--watchlist",
            str(fixture.watchlist),
            "--inventory",
            str(fixture.inventory),
            "--scope",
            str(fixture.scope),
        ]
    ) == 1


def test_unresolvable_inventory_id_is_a_stop_condition(fixture):
    _write_inventory(
        fixture,
        _inventory_text(
            [fixture.anchor_blob[:12], "0123456789ab"],
            [
                fixture.anchor_add[:12],
                fixture.anchor_remove[:12],
                fixture.backup_commit[:12],
            ],
            declared_blobs=2,
            history=(1, 2),
        ),
    )

    report = _dry_run(fixture)

    assert report.ok is False
    assert any("does not resolve uniquely: 0123456789ab" in f for f in report.failures)


# ------------------------------------------------------------ usage errors (2)


def test_missing_inventory_document_is_a_usage_error(fixture):
    proc = _run_cli(
        "--repo",
        str(fixture.root),
        "--watchlist",
        str(fixture.watchlist),
        "--inventory",
        "docs/absent-inventory.md",
        "--scope",
        str(fixture.scope),
    )

    assert proc.returncode == 2
    assert "usage error" in proc.stderr
    assert "cannot read the inventory document" in proc.stderr


def test_non_repository_is_a_usage_error(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()

    proc = _run_cli("--repo", str(plain))

    assert proc.returncode == 2
    assert "usage error" in proc.stderr


# ------------------------------------------------------ watchlist-absent skip


def test_absent_watchlist_skips_loudly_with_exit_zero(fixture):
    proc = _run_cli(
        "--repo", str(fixture.root), "--watchlist", "docs/absent-watchlist.txt"
    )

    assert proc.returncode == 0
    assert "SKIPPED (loud)" in proc.stderr
    assert "result skipped-watchlist-absent" in proc.stdout
    assert CANARY not in proc.stdout + proc.stderr


def test_empty_watchlist_skips_loudly(fixture):
    empty = fixture.root / "empty-watchlist.txt"
    empty.write_text("", encoding="utf-8")

    report = mod.run_dry_run(
        fixture.root,
        watchlist=empty,
        inventory=fixture.inventory,
        scope=fixture.scope,
    )

    assert report.skipped is True
    assert report.ok is True
    assert report.measurement is None


def test_skip_does_not_need_the_documents_to_exist(fixture):
    """A fresh clone has no watchlist; the skip must not require operator state."""
    report = mod.run_dry_run(
        fixture.root,
        watchlist=fixture.root / "absent-watchlist.txt",
        inventory=fixture.inventory,
        scope=fixture.scope,
    )

    assert report.skipped is True
    assert report.ok is True


# ------------------------------------------------------------- CLI surface


def test_cli_success_is_name_free_and_exits_zero(fixture):
    proc = _run_cli(
        "--repo",
        str(fixture.root),
        "--watchlist",
        str(fixture.watchlist),
        "--inventory",
        str(fixture.inventory),
        "--scope",
        str(fixture.scope),
    )

    assert proc.returncode == 0, proc.stderr
    assert "m059-dry-run: result ok" in proc.stdout
    assert "m059-dry-run: history hits 1 blobs 1 baseline 1/1 match yes" in proc.stdout
    assert "m059-dry-run: messages hits 3 commits 3 baseline 3/3 match yes" in proc.stdout
    assert "m059-dry-run: all-objects hits 1 blobs 1 baseline 1/1 match yes" in proc.stdout
    assert "unreachable-residue 0" in proc.stdout
    assert f"m059-dry-run: blob {fixture.anchor_blob[:12]}" in proc.stdout
    for commit in (
        fixture.anchor_add,
        fixture.anchor_remove,
        fixture.backup_commit,
    ):
        assert f"m059-dry-run: commit {commit[:12]}" in proc.stdout
    assert (
        f"m059-dry-run: ref {fixture.anchor_remove} refs/heads/milestone/M074 "
        "commits 2 blobs 1"
    ) in proc.stdout
    assert (
        f"m059-dry-run: ref {fixture.backup_commit} "
        "refs/heads/pre-history-rewrite-backup commits 1 blobs 0"
    ) in proc.stdout
    # Name-free: no matched token, no blob content, no path content.
    assert CANARY not in proc.stdout
    assert CANARY not in proc.stderr
    assert "fixture content" not in proc.stdout
    assert "anchor.txt" not in proc.stdout


def test_cli_can_omit_the_id_listing(fixture):
    proc = _run_cli(
        "--repo",
        str(fixture.root),
        "--watchlist",
        str(fixture.watchlist),
        "--inventory",
        str(fixture.inventory),
        "--scope",
        str(fixture.scope),
        "--no-ids",
    )

    assert proc.returncode == 0, proc.stderr
    assert "m059-dry-run: blob " not in proc.stdout
    assert "m059-dry-run: commit " not in proc.stdout
    assert "m059-dry-run: result ok" in proc.stdout


def test_cli_reports_failures_on_stderr(fixture):
    _write_inventory(fixture, "# fixture inventory with no markers\n")

    proc = _run_cli(
        "--repo",
        str(fixture.root),
        "--watchlist",
        str(fixture.watchlist),
        "--inventory",
        str(fixture.inventory),
        "--scope",
        str(fixture.scope),
    )

    assert proc.returncode == 1
    assert "m059-dry-run: FAIL" in proc.stderr
    assert "stop condition; do not rewrite" in proc.stderr
    assert "m059-dry-run: result stop" in proc.stdout


def test_git_timeout_is_a_stop_condition_not_a_traceback(fixture, monkeypatch):
    monkeypatch.setattr(mod, "GIT_TIMEOUT_SECONDS", 0)

    assert mod.main(
        [
            "--repo",
            str(fixture.root),
            "--watchlist",
            str(fixture.watchlist),
            "--inventory",
            str(fixture.inventory),
            "--scope",
            str(fixture.scope),
        ]
    ) == 1


# ------------------------------------------------------------- drift guards


def test_real_inventory_declares_the_m060_message_only_baseline():
    assert INVENTORY_DOC.is_file(), f"missing tracked inventory at {INVENTORY_DOC}"
    text = INVENTORY_DOC.read_text(encoding="utf-8")

    # The M059 parser cannot read a zero-blob baseline by construction; the
    # M060 shape is pinned with the same grammar as the driver's parser.
    assert "The 0 in-scope blob ids:\n\n```\n```" in text
    start = text.find("The 10 in-scope commit ids:\n\n```\n")
    assert start >= 0
    block_start = start + len("The 10 in-scope commit ids:\n\n```\n")
    block_end = text.find("\n```", block_start)
    tokens = text[block_start:block_end].split()
    assert len(tokens) == 10, f"expected 10 commit ids, found {len(tokens)}"
    for object_id in tokens:
        assert mod.SHA12_RE.match(object_id), object_id


def test_real_inventory_records_the_measured_surface_counts():
    counts = mod.parse_inventory_counts(INVENTORY_DOC.read_text(encoding="utf-8"))

    assert (counts.history_hits, counts.history_sources) == (0, 0)
    assert (counts.message_hits, counts.message_sources) == (13, 10)
    assert (counts.all_object_hits, counts.all_object_sources) == (0, 0)


def test_real_scope_names_the_m060_message_only_contract():
    """Drift guard: the message-only contract must stay in the scope."""
    scope_text = SCOPE_DOC.read_text(encoding="utf-8")

    assert "The anchor at this baseline: none." in scope_text
    assert "message-only" in scope_text
    # The M059 anchor text must be gone: a scope that still names a confirmed
    # blob describes a different pass and would drive the wrong one.
    assert "The confirmed full-name blob `32145bd3cedd`" not in scope_text
    assert "message-only" in scope_text.split("## 1. In scope")[1].split("## 2.")[0]
