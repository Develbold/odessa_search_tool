"""INV-05 commit-message gate: the scanner's single-file modes and the hook.

The pre-commit hook scans the staged TREE; the commit-msg hook scans the
MESSAGE -- the one surface the tree gate can never see. These tests pin the
scanner machinery the hook drives (``--text-file`` watchlist scan,
``--full-names --scope text`` relatives gate including the trailing-plural
tolerance) and the hook itself end-to-end in a temp git repo, seeded
exclusively with the scanner's synthetic canary so no real identifier is
ever committed or printed here.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).parent.parent


def _load_scanner():
    scanner_path = _REPO_ROOT / "scripts" / "scan_personal_data.py"
    spec = importlib.util.spec_from_file_location("scan_personal_data", scanner_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered under its spec name before exec (Python 3.12 dataclass
    # resolution reads cls.__module__ through sys.modules).
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


scanner = _load_scanner()
CANARY = scanner.SELF_TEST_CANARY
PARTNER = scanner.SELF_TEST_CANARY_PARTNER


# ---------------------------------------------------------------------------
# Plural tolerance in the full-names pattern
# ---------------------------------------------------------------------------

def test_name_pattern_matches_a_pluralized_family_token():
    pattern = scanner._compile_name_pattern([f"{PARTNER} {CANARY}"])
    # The prose plural (surname plus a trailing "s") matches ...
    assert pattern.search(scanner.fold(f"the {PARTNER} {CANARY}s left")) is not None
    # ... the plain form still matches ...
    assert pattern.search(scanner.fold(f"the {PARTNER} {CANARY} left")) is not None
    # ... and a longer suffix never matches (the fences still reject it).
    assert pattern.search(scanner.fold(f"the {PARTNER} {CANARY}ssen left")) is None


def test_gated_scan_suppresses_a_pluralized_synthetic_family():
    # "Weber" is a pooled synthetic surname: its prose plural must stay
    # suppressed under the committed-lexicon filter, while a non-lexicon
    # family (the canary) still reports.
    pattern = scanner._compile_name_pattern(
        [f"{PARTNER} Weber", f"{PARTNER} {CANARY}"]
    )
    hits = scanner._scan_names_lines_gated(
        f"the {PARTNER} Webers and the {PARTNER} {CANARY} walked\n",
        pattern,
        "t",
    )
    assert len(hits) == 1


# ---------------------------------------------------------------------------
# --text-file mode (watchlist scan of one file)
# ---------------------------------------------------------------------------

def test_text_file_mode_flags_a_watchlisted_token(tmp_path):
    watchlist = tmp_path / "watchlist.txt"
    watchlist.write_text(f"uni:{CANARY}\n", encoding="utf-8")
    message = tmp_path / "msg.txt"
    message.write_text(f"subject: {CANARY.capitalize()} visited\n", encoding="utf-8")

    code = scanner.main(
        ["--text-file", str(message), "--watchlist", str(watchlist)]
    )
    assert code == 1

    message.write_text("subject: nothing here\n", encoding="utf-8")
    assert (
        scanner.main(
            ["--text-file", str(message), "--watchlist", str(watchlist)]
        )
        == 0
    )


def test_text_file_mode_skips_loudly_without_a_watchlist(tmp_path):
    message = tmp_path / "msg.txt"
    message.write_text(f"subject: {CANARY.capitalize()} visited\n", encoding="utf-8")
    code = scanner.main(
        [
            "--text-file", str(message),
            "--watchlist", str(tmp_path / "absent.txt"),
        ]
    )
    assert code == 0


# ---------------------------------------------------------------------------
# --full-names --scope text (relatives gate on one file)
# ---------------------------------------------------------------------------

def test_full_names_text_scope_flags_a_seeded_name(tmp_path):
    names = tmp_path / "names.txt"
    names.write_text(f"{PARTNER} {CANARY}\n", encoding="utf-8")
    message = tmp_path / "msg.txt"

    message.write_text(f"the {PARTNER} {CANARY} line\n", encoding="utf-8")
    assert (
        scanner.main(
            [
                "--full-names", "--names-file", str(names),
                "--scope", "text", "--text-file", str(message),
                "--strict",
            ]
        )
        == 1
    )

    # The pluralized family form still matches (the hook must catch it).
    message.write_text(f"the {PARTNER} {CANARY}s line\n", encoding="utf-8")
    assert (
        scanner.main(
            [
                "--full-names", "--names-file", str(names),
                "--scope", "text", "--text-file", str(message),
                "--strict",
            ]
        )
        == 1
    )

    message.write_text("nothing here\n", encoding="utf-8")
    assert (
        scanner.main(
            [
                "--full-names", "--names-file", str(names),
                "--scope", "text", "--text-file", str(message),
                "--strict",
            ]
        )
        == 0
    )


# ---------------------------------------------------------------------------
# Plural tolerance in the watchlist gate (unigrams and bigrams)
# ---------------------------------------------------------------------------

def test_watchlist_unigram_matches_a_pluralized_token():
    watchlist = scanner.parse_watchlist(f"uni:{CANARY}\n")
    text = f"the {CANARY}s left the village\n"
    hits = scanner.scan_text(text, watchlist, "t")
    assert len(hits) == 1
    assert hits[0].token_class == "uni"
    # A longer suffix never matches (the rule is one trailing plural "s").
    assert scanner.scan_text(f"the {CANARY}ssen left\n", watchlist, "t") == []


def test_watchlist_bigram_matches_a_pluralized_family_token():
    watchlist = scanner.parse_watchlist(f"bi:{PARTNER}|{CANARY}\n")
    hits = scanner.scan_text(f"{PARTNER} {CANARY}s arrived\n", watchlist, "t")
    assert len(hits) == 1
    assert hits[0].token_class == "bi"


def test_watchlist_plural_respects_the_sanctioned_allowlist():
    # "stumpp" is this project's sanctioned public figure (docs/test_subjects.md).
    watchlist = scanner.parse_watchlist("uni:stumpp\n")
    assert scanner.scan_text("the stumpps moved\n", watchlist, "t") == []


def test_watchlist_plural_never_matches_the_bare_singular_of_a_bigram_component():
    # A common-word surname watchlisted ONLY as a bigram component must not
    # match as a bare unigram, plural or not (the bigram rule).
    watchlist = scanner.parse_watchlist(f"bi:{PARTNER}|{CANARY}\n")
    assert scanner.scan_text(f"{CANARY}s alone\n", watchlist, "t") == []
    assert scanner.scan_text(f"{CANARY} alone\n", watchlist, "t") == []


# ---------------------------------------------------------------------------
# The tracked commit-msg hook itself
# ---------------------------------------------------------------------------

def test_commit_msg_hook_blocks_a_seeded_message_violation(tmp_path):
    hook = _REPO_ROOT / ".githooks" / "commit-msg"
    assert hook.is_file(), "the tracked commit-msg hook must exist"
    hook_text = hook.read_text(encoding="utf-8")
    assert hook_text.startswith("#!/bin/sh")
    assert hook.stat().st_mode & 0o111, "an unexecutable hook is ignored by git"
    assert "scripts/scan_personal_data.py" in hook_text
    assert "--text-file" in hook_text
    assert "personal_data_watchlist.txt" in hook_text

    env = os.environ.copy()
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    env["GIT_CEILING_DIRECTORIES"] = str(tmp_path)

    # No watchlist: loud skip, exit 0 (a fresh clone must not be blocked).
    bare = tmp_path / "no_watchlist"
    bare.mkdir()
    bare_msg = bare / "MSG"
    bare_msg.write_text(f"subject: {CANARY} here\n", encoding="utf-8")
    skipped = subprocess.run(
        [str(hook), str(bare_msg)], cwd=bare, env=env,
        capture_output=True, text=True,
    )
    assert skipped.returncode == 0
    assert "SKIPPED" in skipped.stderr

    # Temp repo with a copied watchlist plus the canary: refused.
    seeded = tmp_path / "seeded_repo"
    seeded.mkdir()
    subprocess.run(["git", "init", "-q", str(seeded)], check=True)
    copied = ""
    if scanner.DEFAULT_WATCHLIST.exists():
        copied = scanner.DEFAULT_WATCHLIST.read_text(encoding="utf-8")
        if copied and not copied.endswith("\n"):
            copied += "\n"
    (seeded / scanner.DEFAULT_WATCHLIST.name).write_text(
        copied + f"uni:{CANARY}\n", encoding="utf-8"
    )
    blocked_msg = seeded / "MSG"
    blocked_msg.write_text(
        f"subject: {CANARY.capitalize()} walked in\n", encoding="utf-8"
    )
    blocked = subprocess.run(
        [str(hook), str(blocked_msg)], cwd=seeded, env=env,
        capture_output=True, text=True,
    )
    assert blocked.returncode != 0, "a watchlisted token in the message must be refused"
    assert CANARY in blocked.stdout + blocked.stderr

    # A clean message passes.
    clean_msg = seeded / "MSG2"
    clean_msg.write_text("subject: clean\n\nbody line\n", encoding="utf-8")
    passed = subprocess.run(
        [str(hook), str(clean_msg)], cwd=seeded, env=env,
        capture_output=True, text=True,
    )
    assert passed.returncode == 0

    # A pluralized watchlisted token in the message is refused too.
    plural_msg = seeded / "MSG4"
    plural_msg.write_text(f"the {CANARY}s visited\n", encoding="utf-8")
    blocked_plural = subprocess.run(
        [str(hook), str(plural_msg)], cwd=seeded, env=env,
        capture_output=True, text=True,
    )
    assert blocked_plural.returncode != 0, (
        "a pluralized watchlisted token in the message must be refused"
    )

    # Comment lines are stripped before scanning (git drops them from the
    # saved message too).
    comment_msg = seeded / "MSG3"
    comment_msg.write_text(
        f"# {CANARY} in a comment\nsubject: clean\n", encoding="utf-8"
    )
    passed_comment = subprocess.run(
        [str(hook), str(comment_msg)], cwd=seeded, env=env,
        capture_output=True, text=True,
    )
    assert passed_comment.returncode == 0
