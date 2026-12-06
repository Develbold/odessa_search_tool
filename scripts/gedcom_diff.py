"""Thin wrapper over ``odessa_tool.gedcom_diff_cli.main``.

The real command surface (argparse, rendering, exit codes) lives in the
package module so it is installed as the ``odessa-diff`` console command.
This script exists so the command can also be run straight from a checkout
without an install -- same preamble and role as scripts/validate_gedcom.py:

    python scripts/gedcom_diff.py before.ged after.ged

See ``odessa_tool.gedcom_diff_cli`` for usage and exit codes.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as scripts/validate_gedcom.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.gedcom_diff_cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
