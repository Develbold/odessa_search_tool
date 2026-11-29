"""Tests for scripts/m059_rewrite_apply.py -- M059 gate 3, the one-way rewrite.

Gate 3 of ``docs/m059-purge-scope.md`` is the destructive half of the INV-05
remediation: one ``--apply`` invocation must rewrite every reachable commit in
a mirror clone with the scanner's own matching rules, move the refs back, and
then prove five acceptance surfaces are clean. These tests pin that promise
against throwaway git repositories built in ``tmp_path`` -- never the project's
own history, never its ``.gsd`` state:

  * scrub semantics: a unigram becomes ``REDACTED`` and the line scans clean; an
    order-insensitive bigram redacts both words; a clean line stays
    byte-identical; place tokens and sanctioned names are not touched; a glued
    ``word_run`` is not a false positive; the placeholder's adjacency is
    re-scrubbed; newline structure survives;
  * ``.planning`` entries are dropped from a rewritten tree, and
    ``history_assertions()`` then reports zero failures -- while a tree that
    still carries ``.planning`` (or a configured remote) is reported;
  * the rewrite is one-way: every reachable commit id changes, every message
    carries the fixed name-free trailer and scans clean, and the trailer is
    appended exactly once;
  * the confirmed blob is scrubbed and its old id (and its old commits, and an
    old annotated-tag object) is absent from ``git rev-list --all --objects``;
    every branch moves; a lightweight tag re-points; an annotated tag is
    re-created as a tag whose message is scrubbed and whose target is a
    rewritten commit;
  * a clean pass exits 0 and prints counts, ids and ref names only -- never a
    matched token, a path content or a blob body; a survivor injected by
    monkeypatching turns the post-flight guard into exit 1 after mutation;
  * pre-flight stops (exit 1) on a dry-run map mismatch, a missing bundle and a
    wedged git; usage errors (exit 2) on a non-repository and a missing
    document; an absent or empty watchlist is the scanner's loud skip (exit 0);
    the default run is read-only over refs and never creates the mirror;
  * the tracked inventory still declares the re-measured M060 baseline (0
    blobs over 10 commit ids) and the tracked scope still declares the
    message-only contract with the anchor retired.

The repositories here carry only the invented word "fixture" plus the scanner's
own synthetic canary; no real personal data appears in this file or in anything
it writes.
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
_SCRIPT = REPO_ROOT / "scripts" / "m059_rewrite_apply.py"
INVENTORY_DOC = REPO_ROOT / "docs" / "m059-purge-inventory.md"
SCOPE_DOC = REPO_ROOT / "docs" / "m059-purge-scope.md"


def _load():
    spec = importlib.util.spec_from_file_location(
        "m059_rewrite_apply_under_test", _SCRIPT
    )
    assert spec is not None and spec.loader is not None, (
        f"the rewrite apply tool must exist at {_SCRIPT}"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


mod = _load()

# The scanner's own synthetic canary: it is already part of the tracked scanner
# source, is not a real identifier, and is not in any operator watchlist.
_scanner = mod.load_scanner()
CANARY = _scanner.SELF_TEST_CANARY
PARTNER = _scanner.SELF_TEST_CANARY_PARTNER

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
    for key, value in _IDENTITY.items():
        monkeypatch.setenv(key, value)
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


def _run_cli(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(_SCRIPT), *args],
        capture_output=True,
        text=True,
        env=_env(),
    )


@dataclass(frozen=True)
class Fixture:
    """One synthetic repository plus the ids its committed documents quote.

    main:   seed commit (no watchlist hit), the root of every other branch.
    M074:   add anchor.txt (blob + message hit), then remove it (message hit) --
            the blob stays reachable through the add commit's tree, which is
            the real confirmed-blob shape; a lightweight and an annotated tag
            ride on the tip.
    backup: one commit whose message carries the canary (no blob hit).
    """

    root: Path
    watchlist: Path
    inventory: Path
    scope: Path
    bundle: Path
    seed_commit: str
    anchor_blob: str
    anchor_add: str
    anchor_remove: str
    backup_commit: str
    tag_object: str
    blobs: tuple[str, ...]
    commits: tuple[str, ...]
    history_hits: int
    message_hits: int
    all_object_hits: int


def _wrap(ids) -> str:
    return "\n".join(
        " ".join(ids[index : index + 6]) for index in range(0, len(ids), 6)
    )


def _inventory_text(
    fixture: Fixture,
    blobs=None,
    commits=None,
    *,
    declared_blobs=None,
    declared_commits=None,
    history=None,
    messages=None,
    all_objects=None,
) -> str:
    """The inventory's shape: a counts table plus the two fenced id blocks."""
    blobs = list(fixture.blobs if blobs is None else blobs)
    commits = list(fixture.commits if commits is None else commits)
    if declared_blobs is None:
        declared_blobs = len(blobs)
    if declared_commits is None:
        declared_commits = len(commits)
    if history is None:
        history = (fixture.history_hits, len(blobs))
    if messages is None:
        messages = (fixture.message_hits, len(commits))
    if all_objects is None:
        all_objects = (fixture.all_object_hits, len(blobs))

    return "\n".join(
        [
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
            _wrap(blobs),
            "```",
            "",
            f"The {declared_commits} in-scope commit ids:",
            "",
            "```",
            _wrap(commits),
            "```",
            "",
        ]
    )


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


def _build_fixture(base: Path) -> Fixture:
    """A synthetic checkout whose pre-flight map is green by construction."""
    root = base / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    # The mirror clone must be writable inside the work tree but untrackable.
    (root / ".gitignore").write_text(".gsd/\n", encoding="utf-8")
    (root / "README.md").write_text("fixture content\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture seed")
    seed_commit = _rev(root, "HEAD")

    _git(root, "checkout", "-q", "-b", "milestone/M074")
    (root / "anchor.txt").write_text(
        f"fixture line {CANARY}\n"
        f"{PARTNER} {CANARY} together\n"
        "harmless tail\n",
        encoding="utf-8",
    )
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"fixture add {CANARY}")
    anchor_add = _rev(root, "HEAD")
    anchor_blob = _rev(root, "HEAD:anchor.txt")
    _git(root, "rm", "-q", "anchor.txt")
    _git(root, "commit", "-q", "-m", f"fixture remove {CANARY}")
    anchor_remove = _rev(root, "HEAD")
    _git(root, "tag", "fixture-light", anchor_remove)
    _git(root, "tag", "-a", "fixture-tag", "-m", f"fixture tag {CANARY}", anchor_remove)
    tag_object = _rev(root, "refs/tags/fixture-tag")

    _git(root, "checkout", "-q", "main")
    _git(root, "checkout", "-q", "-b", "pre-history-rewrite-backup")
    (root / "note.txt").write_text("fixture note\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", f"fixture backup {CANARY}")
    backup_commit = _rev(root, "HEAD")

    # Leave the checkout on the blob carrier, exactly as the real one is.
    _git(root, "checkout", "-q", "milestone/M074")

    watchlist = root / "watchlist.txt"
    watchlist.write_text(f"uni:{CANARY}\nbi:{PARTNER}|{CANARY}\n", encoding="utf-8")

    docs = root / "docs"
    docs.mkdir()
    inventory = docs / "m059-purge-inventory.md"
    scope = docs / "m059-purge-scope.md"

    parsed = _scanner.load_watchlist(watchlist)
    dry = mod.load_dry_run_module()
    measurement = dry.measure_surfaces(root, parsed, _scanner)

    fixture = Fixture(
        root=root,
        watchlist=watchlist,
        inventory=inventory,
        scope=scope,
        bundle=root / ".gsd" / "m059-pre-rewrite.bundle",
        seed_commit=seed_commit,
        anchor_blob=anchor_blob,
        anchor_add=anchor_add,
        anchor_remove=anchor_remove,
        backup_commit=backup_commit,
        tag_object=tag_object,
        blobs=tuple(measurement.history_blobs),
        commits=tuple(measurement.message_commits),
        history_hits=measurement.history_hits,
        message_hits=measurement.message_hits,
        all_object_hits=measurement.all_object_hits,
    )
    inventory.write_text(_inventory_text(fixture), encoding="utf-8")
    scope.write_text(
        _scope_text(anchor_blob[:12], anchor_add, anchor_remove), encoding="utf-8"
    )

    # The bundle is created last, so it records every branch and tag above; a
    # ref that appears afterwards is exactly the stale-backup stop condition.
    fixture.bundle.parent.mkdir(parents=True, exist_ok=True)
    _git(root, "bundle", "create", str(fixture.bundle), "--all")
    return fixture


def _options(fixture: Fixture) -> dict[str, object]:
    return dict(
        watchlist=fixture.watchlist,
        inventory=fixture.inventory,
        scope=fixture.scope,
        bundle=fixture.bundle,
    )


def _cli_args(fixture: Fixture, *extra: str) -> list[str]:
    return [
        "--repo",
        str(fixture.root),
        "--watchlist",
        str(fixture.watchlist),
        "--inventory",
        str(fixture.inventory),
        "--scope",
        str(fixture.scope),
        "--bundle",
        str(fixture.bundle),
        *extra,
    ]


@pytest.fixture
def fixture(tmp_path: Path) -> Fixture:
    return _build_fixture(tmp_path)


@dataclass(frozen=True)
class Applied:
    """A green apply plus the state its post-conditions are judged against."""

    fixture: Fixture
    report: object
    preflight: object
    pre_refs: dict[str, str]
    pre_commits: frozenset[str]


@pytest.fixture(scope="module")
def applied(tmp_path_factory) -> Applied:
    """Run exactly one full rewrite; the post-conditions are read-only after."""
    base = tmp_path_factory.mktemp("m059-apply")
    fixture = _build_fixture(base)
    pre_refs = mod.read_refs(fixture.root)
    pre_commits = frozenset(mod.rev_list_all(fixture.root))
    preflight = mod.run_preflight(fixture.root, **_options(fixture))
    assert preflight.ok, preflight.failures
    report = mod.run_apply(fixture.root, **_options(fixture))
    assert report.ok, report.failures
    return Applied(
        fixture=fixture,
        report=report,
        preflight=preflight,
        pre_refs=pre_refs,
        pre_commits=pre_commits,
    )


# ------------------------------------------------------------------ scrub rules


def test_scrub_line_redacts_a_matched_unigram():
    watchlist = _scanner.parse_watchlist(f"uni:{CANARY}\n")
    line = f"{CANARY.capitalize()}  3 Jan 1901"

    scrubbed = mod.scrub_line(line, watchlist, _scanner)

    assert scrubbed == "REDACTED  3 Jan 1901"
    assert _scanner.scan_text(scrubbed, watchlist) == []


def test_scrub_line_redacts_an_order_insensitive_bigram_pair():
    watchlist = _scanner.parse_watchlist(f"bi:{PARTNER}|{CANARY}\n")

    forward = mod.scrub_line(
        f"{PARTNER.capitalize()} {CANARY.capitalize()}  12 Mai 1904",
        watchlist,
        _scanner,
    )
    reversed_pair = mod.scrub_line(
        f"{CANARY.capitalize()} {PARTNER.capitalize()}  x", watchlist, _scanner
    )

    assert forward == "REDACTED REDACTED  12 Mai 1904"
    assert reversed_pair == "REDACTED REDACTED  x"
    assert _scanner.scan_text(forward, watchlist) == []
    assert _scanner.scan_text(reversed_pair, watchlist) == []


def test_scrub_line_leaves_a_clean_line_byte_identical():
    watchlist = _scanner.parse_watchlist(f"uni:{CANARY}\n")
    line = "harmless fixture line  1901"

    assert mod.scrub_line(line, watchlist, _scanner) == line


def test_scrub_line_leaves_place_tokens_and_sanctioned_names_alone():
    place = sorted(_scanner.PLACE_TOKENS)[0]
    watchlist = _scanner.parse_watchlist(
        f"uni:{CANARY}\nuni:stumpp\nuni:{place}\n"
    )

    assert mod.scrub_line("Karl Stumpp", watchlist, _scanner) == "Karl Stumpp"
    place_line = f"place {place} here"
    assert mod.scrub_line(place_line, watchlist, _scanner) == place_line


def test_scrub_line_does_not_false_positive_a_glued_word_run():
    watchlist = _scanner.parse_watchlist(f"uni:{CANARY}\n")
    glued = f"{CANARY}heimer  2 Jan 1900"

    assert mod.scrub_line(glued, watchlist, _scanner) == glued
    assert _scanner.scan_text(glued, watchlist) == []


def test_scrub_text_keeps_the_newline_structure():
    watchlist = _scanner.parse_watchlist(f"uni:{CANARY}\n")
    payload = f"first {CANARY}\n\nharmless third\nfourth {CANARY} tail\n"

    scrubbed = mod.scrub_text(payload, watchlist, _scanner)

    assert scrubbed == "first REDACTED\n\nharmless third\nfourth REDACTED tail\n"
    assert [line for line in scrubbed.split("\n") if line] and _scanner.scan_text(
        scrubbed, watchlist
    ) == []


def test_scrub_refuses_a_watchlist_that_names_the_placeholder():
    watchlist = _scanner.parse_watchlist("uni:redacted\n")

    with pytest.raises(mod.ScrubError, match="placeholder"):
        mod.scrub_line("harmless fixture line", watchlist, _scanner)


def test_rewrite_message_appends_the_trailer_exactly_once():
    watchlist = _scanner.parse_watchlist(f"uni:{CANARY}\n")

    once = mod.rewrite_message(f"fixture message {CANARY}\n", watchlist, _scanner)
    twice = mod.rewrite_message(once, watchlist, _scanner)

    assert once.splitlines()[-1] == mod.ONE_WAY_TRAILER
    assert once == twice
    assert CANARY not in once
    assert _scanner.scan_text(once, watchlist) == []


# ------------------------------------------------------------- .planning removal


def test_tree_rewriter_drops_planning_and_history_assertions_pass(
    tmp_path: Path, monkeypatch
):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "keep.txt").write_text("harmless keep\n", encoding="utf-8")
    planned = repo / ".planning"
    planned.mkdir()
    (planned / "notes.md").write_text("harmless note\n", encoding="utf-8")
    _git(repo, "add", "-f", "-A")
    _git(repo, "commit", "-q", "-m", "fixture planning")
    old_tree = _rev(repo, "HEAD^{tree}")
    assert any(
        path.startswith(".planning/")
        for path in _git(repo, "ls-tree", "-r", "--name-only", old_tree).stdout.split()
    )

    watchlist = _scanner.parse_watchlist(f"uni:{CANARY}\n")
    rewriter = mod.TreeRewriter(repo, watchlist, _scanner)
    rewriter.collect(old_tree)
    rewriter.rewrite_blobs(
        mod.read_text_blobs(repo, rewriter.blob_shas, _scanner)
    )
    new_tree = rewriter.rebuild(old_tree)

    assert new_tree != old_tree
    assert _git(repo, "ls-tree", "-r", "--name-only", new_tree).stdout.split() == [
        "keep.txt"
    ]

    # Commit the rewritten tree as a root so the repository's whole reachable
    # history is planning-free, then run the scanner's own structural assertion.
    new_commit = _git(
        repo, "commit-tree", new_tree, "-m", "fixture rewritten"
    ).stdout.strip()
    _git(repo, "update-ref", "refs/heads/main", new_commit)
    assert _rev(repo, "HEAD") == new_commit

    monkeypatch.chdir(repo)
    assert _scanner.history_assertions() == []
    assert mod.live_assertions(repo) == []


def test_live_assertions_report_planning_entries_and_remotes(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    planned = repo / ".planning"
    planned.mkdir()
    (planned / "notes.md").write_text("harmless note\n", encoding="utf-8")
    _git(repo, "add", "-f", "-A")
    _git(repo, "commit", "-q", "-m", "fixture planning")
    _git(repo, "remote", "add", "origin", "https://example.invalid/x.git")

    failures = mod.live_assertions(repo)

    assert any(".planning" in failure for failure in failures)
    assert any("configured remotes" in failure for failure in failures)


# ------------------------------------------------------- the full rewrite (green)


def test_apply_reports_a_green_pass(applied: Applied):
    report = applied.report

    assert report.applied is True
    assert report.ok is True
    assert report.preflight is not None and report.preflight.ok is True
    assert report.preflight.skipped is False
    assert report.mirrored_commits_match is True
    assert report.blobs_rewritten >= 1
    assert report.trees_rewritten >= 1
    assert report.commits_rewritten == len(applied.pre_commits)
    assert report.tags_recreated == 1
    assert report.refs_updated == len(applied.pre_refs)
    assert report.pre_commit_count == len(applied.pre_commits)
    assert report.post_commit_count == len(applied.pre_commits)
    assert report.history is not None and report.history.clean
    assert report.messages is not None and report.messages.clean
    assert report.tree is not None and report.tree.clean
    assert report.assertions == []
    assert report.anchor_gone is True
    assert report.in_scope_gone is True
    assert report.one_way is True
    assert report.failures == []


def test_every_reachable_commit_id_changes(applied: Applied):
    post_commits = frozenset(mod.rev_list_all(applied.fixture.root))

    assert post_commits
    assert post_commits.isdisjoint(applied.pre_commits)
    assert len(post_commits) == len(applied.pre_commits)


def test_every_message_carries_the_trailer_and_scans_clean(applied: Applied):
    watchlist = _scanner.load_watchlist(applied.fixture.watchlist)
    commits = mod.rev_list_all(applied.fixture.root)

    assert len(commits) == len(applied.pre_commits)
    for sha in commits:
        message = _git(
            applied.fixture.root, "log", "-1", "--format=%B", sha
        ).stdout
        assert mod.ONE_WAY_TRAILER in message.splitlines()
        assert _scanner.scan_text(message, watchlist) == []


def test_confirmed_blob_and_its_commits_are_no_longer_reachable(applied: Applied):
    fixture = applied.fixture
    reachable = mod.reachable_object_shas(fixture.root)

    assert fixture.anchor_blob not in reachable
    assert fixture.anchor_add not in reachable
    assert fixture.anchor_remove not in reachable
    # The old tag object must not stay reachable either.
    assert fixture.tag_object not in reachable


def test_rewritten_anchor_blob_body_is_clean(applied: Applied):
    fixture = applied.fixture
    watchlist = _scanner.load_watchlist(fixture.watchlist)

    for sha in mod.rev_list_all(fixture.root):
        listing = _git(
            fixture.root, "ls-tree", "-r", "--name-only", sha, "--", "anchor.txt"
        ).stdout.split()
        if not listing:
            continue
        body = _git(fixture.root, "cat-file", "blob", f"{sha}:anchor.txt").stdout
        assert _scanner.scan_text(body, watchlist) == []
        assert "harmless tail" in body
        return
    pytest.fail("the rewritten history lost the anchor file")


def test_every_branch_moves_to_a_rewritten_commit(applied: Applied):
    post_refs = mod.read_refs(applied.fixture.root)
    post_commits = frozenset(mod.rev_list_all(applied.fixture.root))

    assert set(post_refs) == set(applied.pre_refs)
    branches = [
        name for name in applied.pre_refs if name.startswith("refs/heads/")
    ]
    assert branches
    for name in branches:
        assert post_refs[name] != applied.pre_refs[name], name
        assert post_refs[name] in post_commits, name


def test_lightweight_tag_repoints_to_the_rewritten_commit(applied: Applied):
    fixture = applied.fixture

    assert _git(
        fixture.root, "cat-file", "-t", "refs/tags/fixture-light"
    ).stdout.strip() == "commit"
    target = _rev(fixture.root, "refs/tags/fixture-light")
    assert target != fixture.anchor_remove
    assert target == _rev(fixture.root, "refs/heads/milestone/M074")


def test_annotated_tag_is_recreated_with_its_message_preserved(applied: Applied):
    fixture = applied.fixture
    watchlist = _scanner.load_watchlist(fixture.watchlist)

    assert _git(
        fixture.root, "cat-file", "-t", "refs/tags/fixture-tag"
    ).stdout.strip() == "tag"
    raw = _git(fixture.root, "cat-file", "tag", "refs/tags/fixture-tag").stdout
    message = raw.partition("\n\n")[2]
    assert "fixture tag" in message
    assert CANARY not in message
    assert _scanner.scan_text(message, watchlist) == []

    target = _rev(fixture.root, "refs/tags/fixture-tag^{commit}")
    assert target != fixture.anchor_remove
    assert target in mod.rev_list_all(fixture.root)
    assert fixture.tag_object not in mod.reachable_object_shas(fixture.root)


def test_no_temporary_rewrite_namespace_survives(applied: Applied):
    listing = _git(
        applied.fixture.root, "for-each-ref", "--format=%(refname)", "refs/rewrite"
    ).stdout.strip()

    assert listing == ""


def test_green_pass_removes_the_mirror_clone(applied: Applied):
    assert applied.report.mirror_kept is False
    assert not (applied.fixture.root / ".gsd" / "rewrite-mirror").exists()


def test_summary_output_is_name_free(applied: Applied):
    text = "\n".join(
        mod.format_preflight(applied.preflight) + mod.format_apply(applied.report)
    )

    for needle in (CANARY, PARTNER, "anchor.txt", "fixture line", "fixture tag"):
        assert needle not in text
    assert "one-way yes" in text
    assert "confirmed-blob absent yes" in text
    assert "in-scope-blobs absent yes" in text


def test_a_second_apply_is_a_stop_condition(applied: Applied):
    """After a green pass the bundle no longer matches the moved refs."""
    before = mod.read_refs(applied.fixture.root)

    code = mod.main(_cli_args(applied.fixture, "--apply"))

    assert code == 1
    assert mod.read_refs(applied.fixture.root) == before


# ------------------------------------------------------------- CLI apply contract


def test_cli_apply_exits_zero_and_prints_name_free_counts(tmp_path: Path):
    fixture = _build_fixture(tmp_path)

    proc = _run_cli(*_cli_args(fixture, "--apply"))

    assert proc.returncode == 0, proc.stderr
    assert "m059-apply: result ok" in proc.stdout
    assert "m059-apply: rewrote blobs" in proc.stdout
    assert "m059-apply: one-way yes" in proc.stdout
    assert "m059-apply: post-flight --history exit 0 hits 0" in proc.stdout
    assert "m059-apply: post-flight --messages exit 0 hits 0" in proc.stdout
    assert "m059-apply: post-flight --tree exit 0 hits 0" in proc.stdout
    assert "m059-apply: confirmed-blob absent yes" in proc.stdout
    assert "m059-apply: in-scope-blobs absent yes" in proc.stdout
    assert "rewrite applied and every guard is green" in proc.stdout
    combined = proc.stdout + proc.stderr
    for needle in (CANARY, PARTNER, "anchor.txt", "fixture content"):
        assert needle not in combined
    assert not (fixture.root / ".gsd" / "rewrite-mirror").exists()


# ------------------------------------------------------------- post-flight guard


def test_postflight_fails_closed_when_a_match_survives(
    fixture: Fixture, monkeypatch
):
    """An engine that leaves a hit behind must turn the guard into exit 1."""
    monkeypatch.setattr(
        mod, "scrub_text", lambda text, watchlist, scanner=None: text
    )

    def passthrough_message(text, watchlist, scanner=None):
        return text.rstrip("\n") + "\n\n" + mod.ONE_WAY_TRAILER + "\n"

    monkeypatch.setattr(mod, "rewrite_message", passthrough_message)
    before = mod.read_refs(fixture.root)

    code = mod.main(_cli_args(fixture, "--apply"))

    assert code == 1
    after = mod.read_refs(fixture.root)
    # The pass mutated before failing: the guard is post-rewrite, not pre.
    assert after != before
    # A failed pass keeps its scratch clone for diagnosis (documented shape).
    assert (fixture.root / ".gsd" / "rewrite-mirror").is_dir()


def test_postflight_failure_prints_the_restore_instruction(
    fixture: Fixture, monkeypatch, capsys
):
    monkeypatch.setattr(
        mod, "scrub_text", lambda text, watchlist, scanner=None: text
    )
    monkeypatch.setattr(
        mod,
        "rewrite_message",
        lambda text, watchlist, scanner=None: text.rstrip("\n")
        + "\n\n"
        + mod.ONE_WAY_TRAILER
        + "\n",
    )

    code = mod.main(_cli_args(fixture, "--apply"))

    captured = capsys.readouterr()
    assert code == 1
    # The scanner CLI exits 1 when it has hits, so the guard reports the exit
    # code; either wording must be loud and must name the restore path.
    assert "post-flight --history exited 1" in captured.err
    assert "post-flight --messages exited 1" in captured.err
    assert "restore from" in captured.err
    assert "no auto-restore" in captured.err


# ------------------------------------------------------------------- pre-flight


def test_default_mode_is_read_only_and_never_creates_the_mirror(fixture: Fixture):
    before = mod.read_refs(fixture.root)

    proc = _run_cli(*_cli_args(fixture))

    assert proc.returncode == 0, proc.stderr
    assert "m059-apply: bundle" in proc.stdout
    assert "verify ok" in proc.stdout
    assert "m059-apply: dry-run ok" in proc.stdout
    assert "m059-apply: structural-assertions 0 failure(s)" in proc.stdout
    assert "m059-apply: rewrite not started (no --apply)" in proc.stdout
    assert mod.read_refs(fixture.root) == before
    assert not (fixture.root / ".gsd" / "rewrite-mirror").exists()
    assert CANARY not in proc.stdout + proc.stderr


def test_dry_run_map_mismatch_is_a_stop_condition(fixture: Fixture):
    extra = "0123456789ab"
    fixture.inventory.write_text(
        _inventory_text(
            fixture,
            [*fixture.blobs, extra],
            fixture.commits,
            declared_blobs=len(fixture.blobs) + 1,
            history=(fixture.history_hits, len(fixture.blobs) + 1),
        ),
        encoding="utf-8",
    )

    report = mod.run_preflight(fixture.root, **_options(fixture))
    proc = _run_cli(*_cli_args(fixture))

    assert report.ok is False
    assert any("0123456789ab" in failure for failure in report.failures)
    assert proc.returncode == 1
    assert "stop condition; do not rewrite" in proc.stderr


def test_missing_bundle_is_a_stop_condition(fixture: Fixture):
    proc = _run_cli(
        "--repo",
        str(fixture.root),
        "--watchlist",
        str(fixture.watchlist),
        "--inventory",
        str(fixture.inventory),
        "--scope",
        str(fixture.scope),
        "--bundle",
        str(fixture.root / ".gsd" / "absent.bundle"),
    )

    assert proc.returncode == 1
    assert "bundle not found" in proc.stderr
    assert "stop condition; do not rewrite" in proc.stderr
    assert not (fixture.root / ".gsd" / "rewrite-mirror").exists()


def test_non_repository_is_a_usage_error(tmp_path: Path):
    plain = tmp_path / "plain"
    plain.mkdir()

    proc = _run_cli("--repo", str(plain))

    assert proc.returncode == 2
    assert "usage error" in proc.stderr


def test_missing_document_is_a_usage_error(fixture: Fixture):
    proc = _run_cli(
        "--repo",
        str(fixture.root),
        "--watchlist",
        str(fixture.watchlist),
        "--inventory",
        "docs/absent-inventory.md",
        "--scope",
        str(fixture.scope),
        "--bundle",
        str(fixture.bundle),
    )

    assert proc.returncode == 2
    assert "usage error" in proc.stderr
    assert "cannot read the inventory document" in proc.stderr


def test_absent_watchlist_skips_loudly_with_exit_zero(fixture: Fixture):
    before = mod.read_refs(fixture.root)

    proc = _run_cli(
        "--repo",
        str(fixture.root),
        "--watchlist",
        "docs/absent-watchlist.txt",
    )

    assert proc.returncode == 0
    assert "SKIPPED (loud)" in proc.stderr
    assert "m059-apply: result skipped-watchlist-absent" in proc.stdout
    assert CANARY not in proc.stdout + proc.stderr
    assert mod.read_refs(fixture.root) == before
    assert not (fixture.root / ".gsd" / "rewrite-mirror").exists()


def test_empty_watchlist_skips_loudly(fixture: Fixture):
    empty = fixture.root / "empty-watchlist.txt"
    empty.write_text("", encoding="utf-8")

    report = mod.run_preflight(
        fixture.root,
        watchlist=empty,
        inventory=fixture.inventory,
        scope=fixture.scope,
        bundle=fixture.bundle,
    )

    assert report.skipped is True
    assert report.ok is True


def test_git_timeout_is_a_stop_condition_not_a_traceback(fixture: Fixture, monkeypatch):
    monkeypatch.setattr(mod, "GIT_TIMEOUT_SECONDS", 0)

    code = mod.main(_cli_args(fixture))

    assert code == 1


# ------------------------------------------------------------------ drift guards


def test_tracked_inventory_declares_the_m060_message_only_baseline():
    """The tracked inventory carries the re-measured M060 baseline: 0/10."""
    assert INVENTORY_DOC.is_file(), f"missing tracked inventory at {INVENTORY_DOC}"
    text = INVENTORY_DOC.read_text(encoding="utf-8")

    assert "The 0 in-scope blob ids:\n\n```\n```" in text, (
        "the inventory must declare the 0-blob headline over an empty block"
    )
    start = text.find("The 10 in-scope commit ids:\n\n```\n")
    assert start >= 0, "the inventory must declare the 10-commit list"
    block_start = start + len("The 10 in-scope commit ids:\n\n```\n")
    block_end = text.find("\n```", block_start)
    tokens = text[block_start:block_end].split()
    assert len(tokens) == 10, f"expected 10 commit ids, found {len(tokens)}"
    assert all(len(t) == 12 and all(c in "0123456789abcdef" for c in t) for t in tokens)
    assert len(set(tokens)) == 10


def test_tracked_scope_declares_the_m060_message_only_contract():
    """The tracked scope retires the anchor and declares the message-only pass."""
    assert SCOPE_DOC.is_file(), f"missing tracked scope at {SCOPE_DOC}"
    text = SCOPE_DOC.read_text(encoding="utf-8")

    assert "The anchor at this baseline: none." in text, (
        "the scope must declare that the confirmed-blob anchor is retired"
    )
    assert "message-only" in text, (
        "the scope must declare the message-only contract"
    )
    # The M059 anchor text must be gone: a scope that still names a confirmed
    # blob describes a different pass and would drive the wrong one.
    assert "The confirmed full-name blob `32145bd3cedd`" not in text
