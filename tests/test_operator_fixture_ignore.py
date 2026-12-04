"""Pin the ignore rule for the operator verification fixture.

The operator's acceptance runs place ``verification-fixtures.json`` (real
personal data) in the repository root; INV-05 (N4) requires it to stay
untracked, so the closeout adds exactly one ``verification-fixtures.json``
line to ``.gitignore`` and touches nothing else -- in particular none of
the existing personal-data guard entries (E11). This file drives the real
``git check-ignore`` at the repository root, so it pins what git itself
will do at commit time rather than re-parsing the file, and it asserts the
guard entries the additive change must not disturb are still covered.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
FIXTURE_NAME = "verification-fixtures.json"

# Existing INV-05 guard entries the additive filing must not disturb: the
# operator watchlist and the generated relatives list, canonical location
# the repository root, never tracked.
GUARDED_PATHS = ("personal_data_watchlist.txt", "personal_relatives.txt")


def _check_ignored(*paths: str) -> list[str]:
    result = subprocess.run(
        ["git", "check-ignore", *paths],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    return result.stdout.splitlines()


def test_operator_fixture_is_ignored():
    """The operator verification fixture is ignored by git at the repo root."""
    assert _check_ignored(FIXTURE_NAME) == [FIXTURE_NAME]


def test_the_fixture_rule_is_the_only_verification_fixture_entry():
    """The filing is exactly one bare ``verification-fixtures.json`` line."""
    lines = [
        line
        for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if "verification-fixtures" in line
    ]
    assert lines == [FIXTURE_NAME]


def test_existing_inv05_guard_entries_still_ignored():
    """The additive filing leaves the existing INV-05 guard entries intact."""
    assert _check_ignored(*GUARDED_PATHS) == list(GUARDED_PATHS)
