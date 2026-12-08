"""The tool-version stamp: the git SHA of the checkout that produced a run.

The GEDCOM writer stamps this as a ``1 NOTE`` header line (``tool-sha <sha>``)
so an export can always be traced back to the exact code that made it. Resolved
at runtime from git (the normal dev-repo workflow); falls back to the declared
package version when there is no git checkout (e.g. after ``pip install``).
"""

from __future__ import annotations

import subprocess

from . import __version__


def tool_sha() -> str:
    """Return the full git commit id of HEAD, or ``version-<ver>`` as fallback.

    The fallback is deliberately not a 40-hex string, so a consumer can tell
    at a glance whether an export carries a real commit id or only the
    package version.
    """
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return f"version-{__version__}"
