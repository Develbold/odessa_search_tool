from pathlib import Path

import pytest

from odessa_tool import registers
from odessa_tool.normalization import normalize_name

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR


def load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def clear_memos():
    """Clear every module-level parse memo before and after each test, so
    one test's parsing never leaks into another's cache_info() counts and
    the suite stays deterministic regardless of run order (D-07). Extended
    with one more `.cache_clear()` line per memo as later plans in this
    phase add `registers._parse_rows` and
    `extraction._segment_family_group_sheets`."""
    normalize_name.cache_clear()
    registers._parse_rows.cache_clear()
    yield
    normalize_name.cache_clear()
    registers._parse_rows.cache_clear()
