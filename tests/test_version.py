"""The tool-version stamp: ``odessa_tool.version.tool_sha``.

``tool_sha`` resolves the git SHA of the checkout that produced a run, so an
export can be traced to the exact code that made it. In a git checkout it
returns the full 40-hex commit id; outside one (e.g. ``pip install``) it
falls back to ``version-<__version__>``, deliberately not 40-hex so a
consumer can tell the two apart at a glance.
"""

from __future__ import annotations

import subprocess

from odessa_tool import __version__


def test_tool_sha_matches_git_head() -> None:
    """In a git checkout (this repo), tool_sha is HEAD's full 40-hex id."""
    expected = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True,
    ).strip()

    from odessa_tool.version import tool_sha

    assert tool_sha() == expected
    assert len(tool_sha()) == 40
    assert all(c in "0123456789abcdef" for c in tool_sha())


def test_tool_sha_falls_back_when_git_missing(monkeypatch) -> None:
    """No git on PATH (FileNotFoundError) -> version-<__version__> fallback."""

    def _raise(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr("subprocess.check_output", _raise)

    from odessa_tool.version import tool_sha

    assert tool_sha() == f"version-{__version__}"


def test_tool_sha_falls_back_on_failed_git(monkeypatch) -> None:
    """git present but the command fails (CalledProcessError) -> same fallback."""

    def _raise(*args, **kwargs):
        raise subprocess.CalledProcessError(128, "git")

    monkeypatch.setattr("subprocess.check_output", _raise)

    from odessa_tool.version import tool_sha

    assert tool_sha() == f"version-{__version__}"
