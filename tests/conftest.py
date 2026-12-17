from pathlib import Path

import pytest

from odessa_tool import extraction, non_bessarabian, registers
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
    the suite stays deterministic regardless of run order (D-07)."""
    normalize_name.cache_clear()
    registers._parse_rows.cache_clear()
    registers._parse_marr_rows.cache_clear()
    registers._refusal_reason.cache_clear()
    registers._identity_index.cache_clear()
    registers._row_name_groups.cache_clear()
    registers._relationship_index.cache_clear()
    registers._stated_child_birth_data.cache_clear()
    registers._pair_scope_places.cache_clear()
    registers._fusing_pairs.cache_clear()
    extraction._segment_family_group_sheets.cache_clear()
    extraction._parsed_family_sheets.cache_clear()
    extraction._record_context_birth_data.cache_clear()
    extraction._scan_blocks.cache_clear()
    extraction.reset_extraction_cache_stats()
    non_bessarabian._detect_registry_core_details.cache_clear()
    non_bessarabian._detect_with_satellite_parsers.cache_clear()
    yield
    normalize_name.cache_clear()
    registers._parse_rows.cache_clear()
    registers._parse_marr_rows.cache_clear()
    registers._refusal_reason.cache_clear()
    registers._identity_index.cache_clear()
    registers._row_name_groups.cache_clear()
    registers._relationship_index.cache_clear()
    registers._stated_child_birth_data.cache_clear()
    registers._pair_scope_places.cache_clear()
    registers._fusing_pairs.cache_clear()
    extraction._segment_family_group_sheets.cache_clear()
    extraction._parsed_family_sheets.cache_clear()
    extraction._record_context_birth_data.cache_clear()
    extraction._scan_blocks.cache_clear()
    extraction.reset_extraction_cache_stats()
    non_bessarabian._detect_registry_core_details.cache_clear()
    non_bessarabian._detect_with_satellite_parsers.cache_clear()
